//! `tpcloud machines`: the computers in the network, whether they're on and how they're doing; and
//! the agent that tells the network about this one.
//!
//! The agent is a system service (it has to report at the login screen too, with nobody signed in),
//! run by a user of its own that can't write anywhere. Its settings hold the machine's own token,
//! which can only send this machine's reports, and are root's: systemd hands them to it. On a Mac
//! launchd runs it, in two parts (machines/mac.rs).

#[cfg(target_os = "macos")]
mod mac;

use super::{connect, connect_to, net::Remote, read_line};
use crate::{machine, ui};
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

#[cfg(not(target_os = "macos"))]
const CONFIG: &str = "/var/lib/tpcloud-machine/config.json";
#[cfg(target_os = "macos")]
const CONFIG: &str = "/Library/Application Support/tpcloud-machine/config.json";
#[cfg(not(target_os = "macos"))]
const UNITS: &str = "/etc/systemd/system";
#[cfg(not(target_os = "macos"))]
const UNIT: &str = "tpcloud-machine.service";
#[cfg(not(target_os = "macos"))]
const SLEEP_UNIT: &str = "tpcloud-machine-sleep.service";

pub fn command(verb: Option<&str>, name: Option<&str>) -> Result<()> {
    match (verb, name) {
        (None, _) => list(),
        (Some("add"), name) => add(name),
        (Some("remove"), Some(name)) => remove(name),
        (Some("remove"), None) => bail!("`tpcloud machines remove <name>`"),
        // What the system services and `add`/`remove` (through sudo) run.
        #[cfg(target_os = "macos")]
        (Some("run"), None) => mac::run(),
        #[cfg(target_os = "macos")]
        (Some("send"), None) => mac::send(),
        #[cfg(not(target_os = "macos"))]
        (Some("run"), None) => run(),
        #[cfg(not(target_os = "macos"))]
        (Some("bye"), Some("sleep")) => bye_to_sleep(),
        (Some("install"), None) => install(),
        (Some("forget"), None) => forget(),
        (Some(name), None) => show(name),
        _ => bail!("`tpcloud machines`, `tpcloud machines <name>`, `tpcloud machines add [name]` or `tpcloud machines remove <name>`"),
    }
}

// ── Looking ──

fn api_error(e: anyhow::Error) -> anyhow::Error {
    let text = e.to_string();
    if ["404", "502", "Not Found"].iter().any(|t| text.contains(t)) {
        anyhow::anyhow!("this network doesn't have Machines on (`sudo tpcloud module enable machines` on the host, from version 0.14)")
    } else {
        e
    }
}

fn machines(remote: &Remote) -> Result<Vec<Value>> {
    let list = remote.get("/machines/api/machines").map_err(api_error)?;
    list.as_array().cloned().context("this network doesn't have Machines on (`sudo tpcloud module enable machines` on the host)")
}

/// Text another computer wrote, safe to print: no escape sequences.
fn clean(v: &Value) -> String {
    v.as_str().unwrap_or("").chars().filter(|c| !c.is_control()).collect()
}

fn state_words(m: &Value) -> (bool, String) {
    let since = || m["since"].as_f64().map(|t| format!(" · {}", super::sync::ago(t as i64))).unwrap_or_default();
    match m["state"].as_str().unwrap_or("") {
        "on" => (true, m["since"].as_f64().map(|t| format!("on for {}", span(machine::now().saturating_sub(t as u64)))).unwrap_or_else(|| "on".into())),
        "off" => (false, format!("off{}", since())),
        "asleep" => (false, format!("asleep{}", since())),
        "restarting" => (false, "restarting".into()),
        "silent" => (true, format!("on, but its agent isn't reporting{}", since())),
        "new" => (false, "hasn't reported yet".into()),
        _ => (false, format!("no answer: off without warning, or with no network{}", since())),
    }
}

fn span(secs: u64) -> String {
    match secs {
        s if s < 3600 => format!("{} min", s / 60),
        s if s < 86400 => format!("{} h {} min", s / 3600, s % 3600 / 60),
        s => format!("{} d {} h", s / 86400, s % 86400 / 3600),
    }
}

fn mode_words(report: &Value) -> Option<String> {
    let user = clean(&report["mode"]["user"]);
    match report["mode"]["name"].as_str()? {
        "remote" if user.is_empty() => Some("remote mode".into()),
        "remote" => Some(format!("remote mode ({user})")),
        _ => Some("local mode".into()),
    }
}

fn use_words(report: &Value) -> Vec<String> {
    let u = &report["use"];
    let screen = clean(&u["screen"]);
    let ssh = u["ssh"].as_array().map_or(0, Vec::len);
    let mut words = Vec::new();
    if u["streaming"] == true {
        words.push("streaming".to_string());
    }
    if ssh > 0 {
        words.push(format!("{ssh} SSH connection{}", if ssh == 1 { "" } else { "s" }));
    }
    if !screen.is_empty() {
        words.push(format!("{screen} signed in"));
    } else if u["login_screen"] == true {
        words.push("at the login screen".into());
    }
    words
}

fn dot(on: bool) -> String {
    if on { ui::green("●") } else { ui::dim("○") }
}

fn list() -> Result<()> {
    let (remote, _) = connect()?;
    let list = machines(&remote)?;
    println!();
    let width = list.iter().map(|m| clean(&m["name"]).chars().count()).max().unwrap_or(0);
    for m in &list {
        let (on, state) = state_words(m);
        let name = clean(&m["name"]);
        // What a machine that's off was doing isn't what it's doing.
        let now = m["state"] == "on";
        let extra: Vec<String> = if now { mode_words(&m["report"]).into_iter().chain(use_words(&m["report"])).collect() } else { vec![] };
        println!("  {} {}{}  {state}{}", dot(on), ui::bold(&name), " ".repeat(width - name.chars().count()), if extra.is_empty() { String::new() } else { ui::dim(&format!(" · {}", extra.join(" · "))) });
    }
    if !list.iter().any(|m| m["host"] != true) {
        println!();
        println!("  {}", ui::dim("`tpcloud machines add` on a computer puts it here."));
    }
    println!();
    Ok(())
}

fn find<'a>(list: &'a [Value], which: &str) -> Result<&'a Value> {
    let w = which.to_lowercase();
    let named = |m: &&Value| clean(&m["name"]).to_lowercase() == w || m["id"].as_str() == Some(which);
    if let Some(m) = list.iter().find(named) {
        return Ok(m);
    }
    let starting: Vec<&Value> = list.iter().filter(|m| clean(&m["name"]).to_lowercase().starts_with(&w)).collect();
    match starting.as_slice() {
        [one] => Ok(one),
        [] => bail!("there's no machine called {which} (`tpcloud machines` lists them)"),
        _ => bail!("more than one machine starts with {which}"),
    }
}

fn gib(v: &Value) -> f64 {
    v.as_f64().unwrap_or(0.0) / 1073741824.0
}

fn show(which: &str) -> Result<()> {
    let (remote, _) = connect()?;
    let list = machines(&remote)?;
    let m = find(&list, which)?;
    let r = &m["report"];
    let (on, state) = state_words(m);
    println!();
    println!("  {} {}  {state}", dot(on), ui::bold(&clean(&m["name"])));
    println!();
    if r.is_null() {
        return Ok(());
    }
    let row = |name: &str, text: String| {
        if !text.is_empty() {
            println!("  {} {text}", ui::dim(&format!("{name:<10}")));
        }
    };
    let joined = |parts: Vec<Option<String>>| parts.into_iter().flatten().filter(|p| !p.is_empty()).collect::<Vec<_>>().join(" · ");
    let percent = |v: &Value| v.as_f64().map(|v| format!("{v:.0}%"));
    let temp = |v: &Value| v.as_f64().map(|v| format!("{v:.0} °C"));
    row("System", joined(vec![Some(clean(&r["os"])), Some(clean(&r["hostname"]))]));
    if m["state"] == "on" {
        row("Mode", mode_words(r).unwrap_or_default());
        row("In use", use_words(r).join(" · "));
    } else {
        println!("  {}", ui::dim("The last it said:"));
    }
    row("CPU", joined(vec![percent(&r["cpu"]["load"]), temp(&r["cpu"]["temp"]), Some(clean(&r["cpu"]["name"]))]));
    if r["gpu"].is_object() {
        row("GPU", joined(vec![percent(&r["gpu"]["load"]), temp(&r["gpu"]["temp"]), r["gpu"]["watts"].as_f64().map(|w| format!("{w:.0} W")), Some(clean(&r["gpu"]["name"]))]));
    }
    row("Memory", format!("{:.1} of {:.1} GB", gib(&r["memory"]["used"]), gib(&r["memory"]["total"])));
    for d in r["disks"].as_array().into_iter().flatten() {
        row("Disk", format!("{:.0} of {:.0} GB  {}", gib(&d["used"]), gib(&d["total"]), ui::dim(&clean(&d["mount"]))));
    }
    row("Network", joined(vec![Some(clean(&r["network"]["ip"])), Some(clean(&r["network"]["tailscale"])), Some(clean(&r["network"]["interface"]))]));
    if r["battery"].is_object() {
        row("Battery", joined(vec![percent(&r["battery"]["level"]), (r["battery"]["charging"] == true).then(|| "charging".into())]));
    }
    if r["undervoltage"] == true {
        ui::warn("Its power supply isn't giving enough voltage.");
    }
    println!();
    Ok(())
}

// ── Adding and removing ──

#[cfg(not(target_os = "macos"))]
fn on_nixos() -> bool {
    Path::new("/etc/NIXOS").exists()
}

/// The command where the service (which can't see people's homes as they do) will find it.
fn program() -> Result<PathBuf> {
    let installed = PathBuf::from("/usr/local/bin/tpcloud");
    if installed.is_file() {
        return Ok(installed);
    }
    let me = std::env::current_exe()?.canonicalize()?;
    if me.starts_with("/home") || me.starts_with("/Users") || me.starts_with("/root") || me.starts_with("/tmp") {
        bail!("tpcloud has to be installed for everyone (in /usr/local/bin) for the system to run it");
    }
    Ok(me)
}

fn as_root(verb: &str, input: Option<&str>) -> Result<()> {
    use std::io::Write;
    let me = std::env::current_exe()?.canonicalize()?;
    let mut cmd = if unsafe { libc::geteuid() } == 0 {
        Command::new(&me)
    } else {
        let mut c = Command::new("sudo");
        c.args(["-p", ui::SUDO_PROMPT, "--"]).arg(&me);
        c
    };
    let mut child = cmd.args(["machines", verb]).stdin(if input.is_some() { Stdio::piped() } else { Stdio::inherit() }).spawn().context("couldn't run sudo")?;
    if let (Some(text), Some(mut stdin)) = (input, child.stdin.take()) {
        // A refused password closes it early: its exit code says so.
        let _ = stdin.write_all(text.as_bytes());
    }
    if !child.wait()?.success() {
        bail!("it wasn't done: it needs your password on this computer");
    }
    Ok(())
}

fn add(name: Option<&str>) -> Result<()> {
    if !cfg!(any(target_os = "linux", target_os = "macos")) {
        bail!("only Linux computers and Macs can be added for now");
    }
    if crate::host_here() {
        bail!("this is the server: it's in Machines by itself, with nothing to add");
    }
    program()?;
    let (remote, n) = connect()?;
    let host = machine::hostname();
    let name = name.map(str::to_string).filter(|n| !n.trim().is_empty()).unwrap_or_else(|| host.clone());
    let there = machines(&remote)?;
    if there.iter().any(|m| m["host"] != true && (clean(&m["name"]).eq_ignore_ascii_case(&name) || (!host.is_empty() && m["report"]["hostname"].as_str() == Some(&host)))) {
        bail!("{name} is already there: `tpcloud machines remove {name}` first, to add it again");
    }
    let added = remote.send("POST", "/machines/api/machines", Some(json!({ "name": name })))?;
    let (id, token) = (clean(&added["id"]), added["token"].as_str().context("the server gave no token")?);
    let config = json!({
        "id": n["id"], "name": n["name"], "addresses": n["addresses"], "anchor": n["anchor"], "last_address": remote.base,
        "machine": id, "token": token,
        // This copy of the network's addresses is only read: never ask for newer ones to save.
        "home_checked": u64::MAX,
    });
    println!();
    println!("  {}", ui::dim("The system runs it, so it reports with nobody signed in too: your password."));
    if let Err(err) = as_root("install", Some(&config.to_string())) {
        let _ = remote.send("DELETE", &format!("/machines/api/machines/{id}"), None);
        return Err(err);
    }
    ui::done(&format!("{name} is in Machines."));
    Ok(())
}

fn remove(which: &str) -> Result<()> {
    let (remote, _) = connect()?;
    let list = machines(&remote)?;
    let m = find(&list, which)?;
    let name = clean(&m["name"]);
    if m["host"] == true {
        bail!("{name} is the server: it can't be removed");
    }
    if read_line(&format!("  Remove {name} from Machines? (yes/no)"), "no")?.to_lowercase() != "yes" {
        println!("  Nothing was changed.");
        return Ok(());
    }
    remote.send("DELETE", &format!("/machines/api/machines/{}", clean(&m["id"])), None)?;
    if installed() && m["report"]["hostname"].as_str() == Some(&machine::hostname()) {
        as_root("forget", None)?;
    }
    ui::done(&format!("{name} was removed: its token no longer works."));
    Ok(())
}

pub fn installed() -> bool {
    Path::new(CONFIG).exists()
}

/// Forgets this computer as part of deleting TPCloud from it.
pub fn uninstall() -> Result<()> {
    as_root("forget", None)
}

#[cfg(not(target_os = "macos"))]
fn systemctl(args: &[&str]) -> bool {
    Command::new("systemctl").args(args).stdout(Stdio::null()).stderr(Stdio::null()).status().is_ok_and(|s| s.success())
}

/// After an update: the agent goes on as the new version.
pub fn restart_service_if_running() {
    #[cfg(target_os = "macos")]
    let (running, args) = (mac::running(), mac::restart_command());
    #[cfg(not(target_os = "macos"))]
    let (running, args) = (systemctl(&["is-active", "--quiet", UNIT]), ["systemctl", "restart", UNIT].map(String::from));
    if installed() && running {
        let root = unsafe { libc::geteuid() } == 0;
        let ok = if root { Command::new(&args[0]).args(&args[1..]).status().is_ok_and(|s| s.success()) } else { Command::new("sudo").args(["-p", ui::SUDO_PROMPT]).args(&args).status().is_ok_and(|s| s.success()) };
        if !ok {
            ui::warn(&format!("Its Machines agent still runs the old version: `sudo {}`.", args.join(" ")));
        }
    }
}

#[cfg(not(target_os = "macos"))]
const SERVICE: &str = "[Unit]
Description=Tells the TPCloud network how this computer is
ConditionPathExists=/var/lib/tpcloud-machine/config.json
Wants=network-online.target
After=network.target network-online.target nss-lookup.target dbus.service tailscaled.service
StartLimitIntervalSec=0

[Service]
ExecStart=PROGRAM machines run
DynamicUser=yes
LoadCredential=config:/var/lib/tpcloud-machine/config.json
Restart=always
RestartSec=15
TimeoutStopSec=8
NoNewPrivileges=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
";

#[cfg(not(target_os = "macos"))]
const SLEEP_SERVICE: &str = "[Unit]
Description=Tells the TPCloud network this computer is going to sleep
ConditionPathExists=/var/lib/tpcloud-machine/config.json
Before=sleep.target

[Service]
Type=oneshot
ExecStart=-PROGRAM machines bye sleep
DynamicUser=yes
LoadCredential=config:/var/lib/tpcloud-machine/config.json
TimeoutStartSec=5

[Install]
WantedBy=sleep.target
";

#[cfg(not(target_os = "macos"))]
const NIXOS_SNIPPET: &str = r#"  systemd.services.tpcloud-machine = {
    description = "Tells the TPCloud network how this computer is";
    wantedBy = [ "multi-user.target" ];
    wants = [ "network-online.target" ];
    after = [ "network.target" "network-online.target" "nss-lookup.target" "dbus.service" "tailscaled.service" ];
    unitConfig.ConditionPathExists = "/var/lib/tpcloud-machine/config.json";
    startLimitIntervalSec = 0;
    serviceConfig = {
      ExecStart = "/usr/local/bin/tpcloud machines run";
      DynamicUser = true;
      LoadCredential = "config:/var/lib/tpcloud-machine/config.json";
      Restart = "always";
      RestartSec = 15;
      TimeoutStopSec = 8;
    };
  };"#;

fn require_root() -> Result<()> {
    if unsafe { libc::geteuid() } != 0 {
        bail!("this is part of `tpcloud machines add`: run that");
    }
    Ok(())
}

/// As root, from `add`: keeps the settings it's given and starts the agent.
fn install() -> Result<()> {
    use std::io::{Read, Write};
    use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
    require_root()?;
    let mut text = String::new();
    std::io::stdin().take(64 * 1024).read_to_string(&mut text)?;
    let config: Value = serde_json::from_str(&text).context("those aren't an agent's settings")?;
    if !config["token"].is_string() {
        bail!("those aren't an agent's settings");
    }
    let path = Path::new(CONFIG);
    std::fs::DirBuilder::new().recursive(true).mode(0o755).create(path.parent().expect("it has one"))?;
    let tmp = path.with_extension("tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
    f.write_all(config.to_string().as_bytes())?;
    f.sync_all()?;
    std::fs::rename(&tmp, path)?;

    #[cfg(target_os = "macos")]
    return mac::start(&program()?);
    #[cfg(not(target_os = "macos"))]
    start()
}

#[cfg(not(target_os = "macos"))]
fn start() -> Result<()> {
    if on_nixos() {
        if !systemctl(&["cat", UNIT]) {
            println!("  On NixOS its service goes in your configuration; add this and rebuild:");
            println!();
            println!("{NIXOS_SNIPPET}");
            println!();
            return Ok(());
        }
    } else {
        let program = program()?.display().to_string();
        std::fs::write(Path::new(UNITS).join(UNIT), SERVICE.replace("PROGRAM", &program))?;
        std::fs::write(Path::new(UNITS).join(SLEEP_UNIT), SLEEP_SERVICE.replace("PROGRAM", &program))?;
        systemctl(&["daemon-reload"]);
        systemctl(&["enable", UNIT, SLEEP_UNIT]);
    }
    if !systemctl(&["restart", UNIT]) {
        bail!("systemd didn't start the agent (`systemctl status {UNIT}` says why)");
    }
    Ok(())
}

/// As root, from `remove`: stops the agent and forgets its token.
fn forget() -> Result<()> {
    require_root()?;
    #[cfg(target_os = "macos")]
    mac::stop();
    #[cfg(not(target_os = "macos"))]
    stop();
    std::fs::remove_dir_all(Path::new(CONFIG).parent().expect("it has one")).ok();
    Ok(())
}

#[cfg(not(target_os = "macos"))]
fn stop() {
    systemctl(&["stop", UNIT]);
    if !on_nixos() {
        systemctl(&["disable", UNIT, SLEEP_UNIT]);
        for unit in [UNIT, SLEEP_UNIT] {
            let _ = std::fs::remove_file(Path::new(UNITS).join(unit));
        }
        systemctl(&["daemon-reload"]);
    }
}

// ── The agent ──

const TIMEOUT: Duration = Duration::from_secs(10);
/// After a failure, and after being told this machine isn't registered any more.
const RETRY: Duration = Duration::from_secs(15);
const RETRY_REFUSED: Duration = Duration::from_secs(300);

#[cfg(not(target_os = "macos"))]
fn load_config() -> Result<Value> {
    let path = std::env::var_os("CREDENTIALS_DIRECTORY").map(|d| PathBuf::from(d).join("config")).unwrap_or_else(|| PathBuf::from(CONFIG));
    let text = std::fs::read_to_string(&path).with_context(|| format!("this computer isn't in Machines (no {})", path.display()))?;
    Ok(serde_json::from_str(&text)?)
}

/// The address in use, for the goodbye (sent from another thread than the reports).
static REMOTE: Mutex<Option<Remote>> = Mutex::new(None);

/// Waited for by one thread (`wait_for`); blocked before any other starts, so none of them gets it.
fn block_stop_signals() -> libc::sigset_t {
    let mut stop: libc::sigset_t = unsafe { std::mem::zeroed() };
    unsafe {
        libc::sigemptyset(&mut stop);
        libc::sigaddset(&mut stop, libc::SIGTERM);
        libc::sigaddset(&mut stop, libc::SIGINT);
        libc::pthread_sigmask(libc::SIG_BLOCK, &stop, std::ptr::null_mut());
    }
    stop
}

fn wait_for(signals: &libc::sigset_t) {
    let mut signal = 0;
    unsafe { libc::sigwait(signals, &mut signal) };
}

#[cfg(not(target_os = "macos"))]
fn run() -> Result<()> {
    let config = load_config()?;
    let stop = block_stop_signals();
    std::thread::spawn(move || {
        let mut sampler = machine::Sampler::new();
        let mut trouble = String::new();
        loop {
            std::thread::sleep(send_report(&config, sampler.sample(), &mut trouble));
        }
    });
    wait_for(&stop);
    if let Some(reason) = going_down() {
        goodbye(reason);
    }
    std::process::exit(0)
}

fn goodbye(reason: &str) {
    let remote = REMOTE.lock().unwrap_or_else(|e| e.into_inner()).clone();
    if let Some(remote) = remote {
        let _ = remote.post_quickly("/machines/agent/bye", json!({ "reason": reason }), Duration::from_secs(5));
    }
}

/// Sends a report and gives how long to wait for the next. What goes wrong is said once, not every time.
fn send_report(config: &Value, sample: Value, trouble: &mut String) -> Duration {
    let (wait, now) = match report(config, sample) {
        Ok(Some(next)) => (next, String::new()),
        Ok(None) => (RETRY_REFUSED, "this machine isn't registered in the network any more".into()),
        Err(err) => (RETRY, format!("{err:#}")),
    };
    if now != *trouble {
        eprintln!("tpcloud: {}", if now.is_empty() { "reporting" } else { &now });
        *trouble = now;
    }
    wait
}

/// One report: when to send the next, or nothing if the machine isn't registered any more.
fn report(config: &Value, sample: Value) -> Result<Option<Duration>> {
    let known = REMOTE.lock().unwrap_or_else(|e| e.into_inner()).clone();
    let remote = match known {
        Some(r) => r,
        None => {
            let (r, _) = connect_to(config.clone())?;
            *REMOTE.lock().unwrap_or_else(|e| e.into_inner()) = Some(r.clone());
            r
        }
    };
    match remote.post_quickly("/machines/agent/report", sample, TIMEOUT) {
        Ok(Some(answer)) => Ok(Some(Duration::from_secs(answer["next"].as_u64().unwrap_or(15).clamp(1, 300)))),
        Ok(None) => Ok(None),
        Err(err) => {
            // Maybe it moved to another network: next time, whichever address answers.
            *REMOTE.lock().unwrap_or_else(|e| e.into_inner()) = None;
            Err(err)
        }
    }
}

#[cfg(not(target_os = "macos"))]
/// Whether the agent is being stopped because the whole computer is (and how), or only itself.
fn going_down() -> Option<&'static str> {
    let out = Command::new("systemctl").args(["list-jobs", "--no-legend", "--plain"]).stdin(Stdio::null()).stderr(Stdio::null()).output().ok()?;
    shutdown_kind(&String::from_utf8_lossy(&out.stdout))
}

#[cfg(any(test, not(target_os = "macos")))]
fn shutdown_kind(jobs: &str) -> Option<&'static str> {
    let starting = |unit: &str| jobs.lines().any(|l| {
        let f: Vec<&str> = l.split_whitespace().collect();
        f.get(1) == Some(&unit) && f.get(2) == Some(&"start")
    });
    if ["reboot.target", "kexec.target", "soft-reboot.target"].iter().any(|t| starting(t)) {
        Some("restart")
    } else if ["poweroff.target", "halt.target", "shutdown.target"].iter().any(|t| starting(t)) {
        Some("off")
    } else {
        None
    }
}

#[cfg(not(target_os = "macos"))]
fn bye_to_sleep() -> Result<()> {
    let (remote, _) = connect_to(load_config()?)?;
    remote.post_quickly("/machines/agent/bye", json!({ "reason": "sleep" }), Duration::from_secs(3))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tells_a_shutdown_from_a_service_restart() {
        assert_eq!(shutdown_kind("12 tpcloud-machine.service restart running\n"), None);
        assert_eq!(shutdown_kind("1 poweroff.target start waiting\n2 shutdown.target start waiting\n3 sshd.service stop running\n"), Some("off"));
        assert_eq!(shutdown_kind("1 reboot.target start waiting\n2 shutdown.target start waiting\n"), Some("restart"));
        assert_eq!(shutdown_kind("1 reboot.target stop waiting\n"), None);
    }

    #[test]
    fn finds_a_machine_by_its_name_or_its_start() {
        let list = vec![json!({"id": "a", "name": "desktop"}), json!({"id": "b", "name": "desk"}), json!({"id": "c", "name": "pi"})];
        assert_eq!(find(&list, "desk").unwrap()["id"], "b");
        assert_eq!(find(&list, "P").unwrap()["id"], "c");
        assert!(find(&list, "des").is_err());
        assert!(find(&list, "mac").is_err());
    }

    #[test]
    fn what_a_machine_says_prints_safely() {
        assert_eq!(clean(&json!("a\u{1b}[31mb\n")), "a[31mb");
        assert_eq!(state_words(&json!({"state": "lost"})).0, false);
        assert_eq!(mode_words(&json!({"mode": {"name": "remote", "user": "ana"}})).as_deref(), Some("remote mode (ana)"));
        assert_eq!(use_words(&json!({"use": {"screen": "ana", "ssh": ["1.1.1.1"], "streaming": true}})), ["streaming", "1 SSH connection", "ana signed in"]);
    }
}
