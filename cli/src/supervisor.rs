//! `tpcloud serve`, run by systemd: starts every process the settings call for, restarts any that
//! stops, keeps their output in logs/<name>.log and their state in run/status.json, and stops them
//! all on SIGTERM.

use crate::services::{self, Service, Settings};
use crate::paths;
use anyhow::{Context, Result};
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

static STOPPING: AtomicBool = AtomicBool::new(false);
const LOG_LIMIT: u64 = 10 * 1024 * 1024;

pub fn stopping() -> bool {
    STOPPING.load(Ordering::SeqCst)
}

extern "C" fn on_signal(_: libc::c_int) {
    STOPPING.store(true, Ordering::SeqCst);
}

struct Running {
    service: Service,
    child: Option<Child>,
    started: Instant,
    started_at: u64,
    restarts: u32,
    /// When to start it again after it stopped.
    retry_at: Option<Instant>,
    backoff: Duration,
    last_exit: Option<String>,
    /// A oneshot that finished well: not started again until the next start of TPCloud.
    done: bool,
}

fn now_secs() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

fn log_file(name: &str) -> Result<File> {
    let dir = paths::logs_dir();
    std::fs::create_dir_all(&dir)?;
    let path = dir.join(format!("{name}.log"));
    if std::fs::metadata(&path).map(|m| m.len() > LOG_LIMIT).unwrap_or(false) {
        let _ = std::fs::rename(&path, dir.join(format!("{name}.log.1")));
    }
    Ok(OpenOptions::new().create(true).append(true).open(path)?)
}

fn spawn(service: &Service) -> Result<Child> {
    std::fs::create_dir_all(&service.cwd)?;
    let mut log = log_file(&service.name)?;
    let _ = writeln!(log, "── tpcloud: starting {} ──", service.name);
    let err = log.try_clone()?;
    let mut cmd = Command::new(&service.program);
    cmd.args(&service.args)
        .current_dir(&service.cwd)
        .env_clear()
        .envs(&service.env)
        .stdin(Stdio::null())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(err));
    // Its own process group, so stopping it also stops whatever it started (ffmpeg, rsync), its
    // own user where it has one, and never more rights than that: nothing it runs can gain any
    // (no setuid programs, no file capabilities).
    let user = service.user;
    let low_ports = service.bind_low_ports;
    unsafe {
        use std::os::unix::process::CommandExt;
        cmd.pre_exec(move || {
            libc::setpgid(0, 0);
            match user {
                Some(owner) if low_ports => crate::harden::drop_to_keeping_low_ports(owner)?,
                Some(owner) => crate::harden::drop_to(owner)?,
                None => {}
            }
            if libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong) != 0 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        });
    }
    cmd.spawn().with_context(|| format!("starting {}", service.name))
}

fn prepare(settings: &Settings) -> Result<()> {
    let state = paths::state_dir();
    for dir in ["data/auth", "data/store", "data/brain", "data/machines", "home/db/firmwares", "home/mosquitto", "gateway-extra", "caddy", "logs", "run"] {
        std::fs::create_dir_all(state.join(dir))?;
    }
    std::fs::write(state.join("run/mosquitto.conf"), services::mosquitto_conf())?;
    // The gateway's other addresses and the tunnel's ingress come from the settings too.
    crate::network::write_sites(settings)?;
    crate::cloudflare::write_config(settings)?;
    // A host answering at home for the first time: its own authority, limited to local names,
    // before Caddy would make an unlimited one (see localca.rs).
    let locals = crate::network::local_names(settings);
    if !locals.is_empty() {
        match crate::localca::ensure(&state, settings.get(crate::network::NAME).unwrap_or(""), &locals) {
            Ok(true) => println!("tpcloud: made the certificate authority for {}", locals.join(", ")),
            Ok(false) => {}
            Err(err) => eprintln!("tpcloud: couldn't make the local certificate authority ({err:#}); Caddy makes its own"),
        }
    }
    // Each service's own user (made here too, so a host updated from an older version gets them),
    // then owners and permissions (see harden.rs).
    crate::harden::ensure_accounts();
    crate::harden::secure_state();
    // External modules: their users, folders, gateway routes and cards (see modules.rs). A broken
    // module must not keep TPCloud itself from starting.
    if let Err(err) = crate::modules::prepare(settings) {
        eprintln!("tpcloud: preparing external modules: {err:#}");
    }
    Ok(())
}

fn write_status(running: &[Running]) {
    let list: Vec<serde_json::Value> = running
        .iter()
        .map(|r| {
            serde_json::json!({
                "name": r.service.name,
                "running": r.child.is_some(),
                "done": r.done,
                "oneshot": r.service.oneshot,
                "pid": r.child.as_ref().map(|c| c.id()),
                "since": r.started_at,
                "restarts": r.restarts,
                "last_exit": r.last_exit,
            })
        })
        .collect();
    let body = serde_json::json!({ "pid": std::process::id(), "updated": now_secs(), "services": list });
    let path = paths::status_file();
    let tmp = path.with_extension("tmp");
    if std::fs::write(&tmp, body.to_string()).is_ok() {
        let _ = std::fs::rename(tmp, path);
    }
}

fn stop_child(child: &mut Child) {
    let pid = child.id() as i32;
    unsafe { libc::kill(-pid, libc::SIGTERM) };
    let deadline = Instant::now() + Duration::from_secs(10);
    while Instant::now() < deadline {
        if let Ok(Some(_)) = child.try_wait() {
            return;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    unsafe { libc::kill(-pid, libc::SIGKILL) };
    let _ = child.wait();
}

pub fn serve() -> Result<()> {
    unsafe {
        libc::signal(libc::SIGTERM, on_signal as libc::sighandler_t);
        libc::signal(libc::SIGINT, on_signal as libc::sighandler_t);
    }
    let settings = Settings::load();
    if settings.get("TPCLOUD_SETUP") == Some("pending") {
        // Nothing set up yet: the setup page instead of TPCloud, until it's done. A tunnel made in
        // Cloudflare's dashboard keeps running meanwhile: it may carry other sites of the owner's.
        let mut tunnel = services::plan(&settings).into_iter().find(|s| s.name == "cloudflared" && s.env.contains_key("TUNNEL_TOKEN")).and_then(|s| spawn(&s).ok());
        let result = crate::setup_server::serve();
        if let Some(child) = tunnel.as_mut() {
            stop_child(child);
        }
        result?;
        if stopping() {
            return Ok(());
        }
        // Set up: systemd starts the service again, now as TPCloud.
        std::process::exit(0);
    }
    prepare(&settings)?;
    let mut running: Vec<Running> = services::plan(&settings)
        .into_iter()
        .map(|service| Running {
            service,
            child: None,
            started: Instant::now(),
            started_at: 0,
            restarts: 0,
            retry_at: Some(Instant::now()),
            backoff: Duration::from_secs(1),
            last_exit: None,
            done: false,
        })
        .collect();
    println!("tpcloud {}: supervising {}", env!("CARGO_PKG_VERSION"), running.iter().map(|r| r.service.name.as_str()).collect::<Vec<_>>().join(", "));

    // The nightly backup and a daily look for a newer release, beside the processes. Checked every
    // ten minutes, the first time ten minutes after starting, so a restart loop can't run them.
    std::thread::spawn(|| {
        let mut looked: Option<Instant> = None;
        loop {
            std::thread::sleep(Duration::from_secs(600));
            if crate::backup::due() {
                match crate::backup::run() {
                    Ok(path) => println!("tpcloud: backed up to {}", path.display()),
                    Err(err) => eprintln!("tpcloud: backup failed: {err:#}"),
                }
            }
            crate::storage::scrub_if_due();
            if looked.map_or(true, |t| t.elapsed() > Duration::from_secs(24 * 3600)) {
                crate::update::check_quietly();
                looked = Some(Instant::now());
            }
        }
    });

    let announcement = crate::discovery::announce(&settings);
    // Admins manage the host from the web and the apps through this (auth asks, root acts).
    crate::control::serve();

    let mut last_status = Instant::now() - Duration::from_secs(60);
    while !STOPPING.load(Ordering::SeqCst) {
        let mut changed = false;
        for r in running.iter_mut() {
            if let Some(child) = r.child.as_mut() {
                if let Ok(Some(status)) = child.try_wait() {
                    if r.service.oneshot && status.success() {
                        println!("{} finished", r.service.name);
                        r.last_exit = Some(status.to_string());
                        r.child = None;
                        r.done = true;
                        r.retry_at = None;
                        changed = true;
                        continue;
                    }
                    let ran = r.started.elapsed();
                    // A process that ran a while starts again at once; one that keeps failing waits longer each time.
                    r.backoff = if ran > Duration::from_secs(60) { Duration::from_secs(1) } else { (r.backoff * 2).min(Duration::from_secs(30)) };
                    r.last_exit = Some(status.to_string());
                    r.child = None;
                    r.retry_at = Some(Instant::now() + r.backoff);
                    eprintln!("{} stopped ({status}); starting again in {:?}", r.service.name, r.backoff);
                    changed = true;
                }
            }
            if r.child.is_none() && r.retry_at.is_some_and(|t| Instant::now() >= t) {
                match spawn(&r.service) {
                    Ok(child) => {
                        if r.started_at != 0 {
                            r.restarts += 1;
                        }
                        r.child = Some(child);
                        r.started = Instant::now();
                        r.started_at = now_secs();
                        r.retry_at = None;
                    }
                    Err(err) => {
                        eprintln!("{err:#}");
                        r.last_exit = Some(format!("{err:#}"));
                        r.retry_at = Some(Instant::now() + Duration::from_secs(30));
                    }
                }
                changed = true;
            }
        }
        if changed || last_status.elapsed() > Duration::from_secs(5) {
            write_status(&running);
            crate::network::publish_ca();
            crate::update::serve_requests();
            last_status = Instant::now();
        }
        std::thread::sleep(Duration::from_millis(250));
    }

    println!("tpcloud: stopping");
    // Gone from the local network first, so no app tries it while it stops.
    drop(announcement);
    // The gateway and tunnel first, so nothing new comes in while the rest stops.
    for r in running.iter_mut().rev() {
        if let Some(child) = r.child.as_mut() {
            stop_child(child);
        }
        r.child = None;
    }
    write_status(&running);
    Ok(())
}
