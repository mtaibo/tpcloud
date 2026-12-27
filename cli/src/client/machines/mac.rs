//! The agent on a Mac. launchd can't hand a secret to a user of its own as systemd does, and only
//! root can measure everyone's processes, so it's two: this one, root's, reads the settings and
//! measures, and never touches the network; another with no permissions (`nobody`) sends what it's
//! told through a pipe, and ends with it.

use super::{goodbye, send_report, CONFIG};
use crate::machine;
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::ffi::c_void;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

const LABEL: &str = "com.migueltaibo.tpcloud.machine";
const PLIST: &str = "/Library/LaunchDaemons/com.migueltaibo.tpcloud.machine.plist";
const NOBODY: u32 = -2i32 as u32;

const DAEMON: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\"?>
<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">
<plist version=\"1.0\"><dict>
<key>Label</key><string>com.migueltaibo.tpcloud.machine</string>
<key>ProgramArguments</key><array><string>PROGRAM</string><string>machines</string><string>run</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>ThrottleInterval</key><integer>15</integer>
<key>ExitTimeOut</key><integer>10</integer>
<key>StandardErrorPath</key><string>/var/log/tpcloud-machine.log</string>
</dict></plist>
";

// ── Its service ──

fn quiet(program: &str, args: &[&str]) -> bool {
    Command::new(program).args(args).stdout(Stdio::null()).stderr(Stdio::null()).status().is_ok_and(|s| s.success())
}

fn target() -> String {
    format!("system/{LABEL}")
}

pub fn running() -> bool {
    quiet("launchctl", &["print", &target()])
}

/// As root: puts the service in place and starts it, or starts it again.
pub fn start(program: &Path) -> Result<()> {
    std::fs::write(PLIST, DAEMON.replace("PROGRAM", &program.display().to_string()))?;
    quiet("launchctl", &["bootout", &target()]);
    // What was running may take a moment to go, and until then launchd refuses the new one.
    for _ in 0..24 {
        if quiet("launchctl", &["bootstrap", "system", PLIST]) {
            return Ok(());
        }
        std::thread::sleep(Duration::from_millis(500));
    }
    bail!("launchd didn't start the agent (/var/log/tpcloud-machine.log may say why)")
}

pub fn stop() {
    quiet("launchctl", &["bootout", &target()]);
    let _ = std::fs::remove_file(PLIST);
    let _ = std::fs::remove_file("/var/log/tpcloud-machine.log");
}

/// What `tpcloud update` runs (through sudo) so the agent goes on as the new version.
pub fn restart_command() -> [String; 4] {
    ["launchctl".into(), "kickstart".into(), "-k".into(), target()]
}

// ── The one that measures ──

struct Link {
    to: ChildStdin,
    from: BufReader<ChildStdout>,
    /// Since when it's going to sleep. A Mac asleep wakes for moments on its own, with the screen
    /// off: that isn't being on, so nothing is said until it really wakes.
    asleep: Option<Instant>,
}

static LINK: Mutex<Option<Link>> = Mutex::new(None);
static AWAKE: Condvar = Condvar::new();
/// Time awake (this clock stops while it sleeps) after which it can't be one of those moments.
const REALLY_AWAKE: Duration = Duration::from_secs(600);

fn link() -> MutexGuard<'static, Option<Link>> {
    LINK.lock().unwrap_or_else(|e| e.into_inner())
}

impl Link {
    fn tell(&mut self, what: &Value) -> Result<String> {
        writeln!(self.to, "{what}")?;
        self.to.flush()?;
        let mut answer = String::new();
        if self.from.read_line(&mut answer)? == 0 {
            bail!("the part that talks to the network stopped");
        }
        Ok(answer.trim().to_string())
    }
}

pub fn run() -> Result<()> {
    super::require_root()?;
    let config = std::fs::read_to_string(CONFIG).with_context(|| format!("this computer isn't in Machines (no {CONFIG})"))?;
    let config: Value = serde_json::from_str(&config)?;
    let stop = super::block_stop_signals();
    // If the other part dies, writing to it fails and says so, instead of ending this one in silence.
    unsafe { libc::signal(libc::SIGPIPE, libc::SIG_IGN) };

    let mut child = Command::new(std::env::current_exe()?)
        .args(["machines", "send"])
        .env_clear()
        .env("HOME", "/var/empty")
        .env("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        .current_dir("/")
        .gid(NOBODY)
        .uid(NOBODY)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .context("couldn't start the part that talks to the network")?;
    let mut to = child.stdin.take().context("no way to talk to it")?;
    let from = BufReader::new(child.stdout.take().context("no way to hear it")?);
    writeln!(to, "{config}")?;
    *link() = Some(Link { to, from, asleep: None });

    std::thread::spawn(watch_power);
    std::thread::spawn(|| {
        let mut sampler = machine::Sampler::new();
        loop {
            let sample = sampler.sample();
            let mut guard = link();
            let Some(l) = guard.as_mut() else { return };
            if l.asleep.is_some_and(|since| since.elapsed() > REALLY_AWAKE) {
                l.asleep = None;
            }
            let mut wait = Duration::from_secs(15);
            if l.asleep.is_none() {
                match l.tell(&json!({ "report": sample })) {
                    Ok(next) => wait = Duration::from_secs(next.parse().unwrap_or(15)),
                    Err(err) => {
                        // launchd starts both again.
                        eprintln!("tpcloud: {err:#}");
                        std::process::exit(1);
                    }
                }
            }
            drop(AWAKE.wait_timeout(guard, wait));
        }
    });
    super::wait_for(&stop);
    if machine::mac::shutting_down() {
        leave("off");
    }
    std::process::exit(0)
}

fn leave(reason: &str) {
    if let Some(l) = link().as_mut() {
        l.asleep = Some(Instant::now());
        let _ = l.tell(&json!({ "bye": reason }));
    }
}

// ── Sleeping and waking ──

type Ref = *const c_void;

#[link(name = "IOKit", kind = "framework")]
extern "C" {
    fn IORegisterForSystemPower(context: *mut c_void, port: *mut *mut c_void, heard: extern "C" fn(*mut c_void, u32, u32, *mut c_void), notifier: *mut u32) -> u32;
    fn IONotificationPortGetRunLoopSource(port: *mut c_void) -> Ref;
    fn IOAllowPowerChange(connection: u32, id: isize) -> i32;
}

#[link(name = "CoreFoundation", kind = "framework")]
extern "C" {
    static kCFRunLoopDefaultMode: Ref;
    fn CFRunLoopGetCurrent() -> Ref;
    fn CFRunLoopAddSource(run_loop: Ref, source: Ref, mode: Ref);
    fn CFRunLoopRun();
}

const CAN_SLEEP: u32 = 0xe000_0270;
const WILL_SLEEP: u32 = 0xe000_0280;
const WILL_NOT_SLEEP: u32 = 0xe000_0290;
const HAS_POWERED_ON: u32 = 0xe000_0300;

static POWER: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);

fn watch_power() {
    unsafe {
        let (mut port, mut notifier) = (std::ptr::null_mut(), 0);
        let connection = IORegisterForSystemPower(std::ptr::null_mut(), &mut port, power_changed, &mut notifier);
        if connection == 0 {
            eprintln!("tpcloud: macOS won't say when it sleeps: it will show as not answering");
            return;
        }
        POWER.store(connection, std::sync::atomic::Ordering::SeqCst);
        CFRunLoopAddSource(CFRunLoopGetCurrent(), IONotificationPortGetRunLoopSource(port), kCFRunLoopDefaultMode);
        CFRunLoopRun();
    }
}

extern "C" fn power_changed(_context: *mut c_void, _service: u32, what: u32, id: *mut c_void) {
    match what {
        WILL_SLEEP => leave("sleep"),
        WILL_NOT_SLEEP | HAS_POWERED_ON => {
            if let Some(l) = link().as_mut() {
                l.asleep = None;
            }
            AWAKE.notify_all();
        }
        _ => {}
    }
    // macOS waits for this answer before it sleeps.
    if matches!(what, CAN_SLEEP | WILL_SLEEP) {
        unsafe { IOAllowPowerChange(POWER.load(std::sync::atomic::Ordering::SeqCst), id as isize) };
    }
}

// ── The one that talks to the network ──

/// Hears the settings first and then what to say, a line each; answers each when it's said.
pub fn send() -> Result<()> {
    // It ends when the other does, after the goodbye.
    unsafe {
        libc::signal(libc::SIGTERM, libc::SIG_IGN);
        libc::signal(libc::SIGINT, libc::SIG_IGN);
    }
    let mut lines = std::io::stdin().lock().lines();
    let config: Value = serde_json::from_str(&lines.next().context("this is part of `tpcloud machines run`")??)?;
    let mut trouble = String::new();
    for line in lines {
        let mut said: Value = serde_json::from_str(&line?)?;
        let answer = if let Some(reason) = said["bye"].as_str() {
            goodbye(reason);
            "bye".to_string()
        } else {
            send_report(&config, said["report"].take(), &mut trouble).as_secs().to_string()
        };
        let mut out = std::io::stdout();
        writeln!(out, "{answer}")?;
        out.flush()?;
    }
    Ok(())
}
