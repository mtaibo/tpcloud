//! Managing a running host from the web and the apps: a Unix socket (`run/control.sock`) the
//! supervisor (root) answers, through which auth — which runs as the unprivileged `tpcloud` user
//! and only for admins — reads the host's state and changes its settings.
//!
//! The changes go through the same engine as the setup (`engine::check`, `engine::apply`), so the
//! web can't write anything the terminal setup wouldn't. What a running host can't change from
//! here: where the files are (that would mean moving them) and the owner account.
//!
//! Protocol: one JSON line in (`{"op": …}`), one JSON line out. Only root and the `tpcloud`
//! user may connect (checked with SO_PEERCRED on every connection, not just by the file's mode).

use crate::{backup, engine, envfile, network, paths, runtime, setup_server, storage, update};
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

const MAX_ACTIVE_CONNS: usize = 16;
const MAX_CONTROL_LINE: u64 = 64 * 1024;
static ACTIVE_CONNS: AtomicUsize = AtomicUsize::new(0);

pub fn socket_path() -> PathBuf {
    paths::state_dir().join("run/control.sock")
}

/// Where an apply tells how it's going, across the restart at its end.
fn apply_file() -> PathBuf {
    paths::state_dir().join("run/apply.json")
}

static APPLYING: AtomicBool = AtomicBool::new(false);

/// Started by the supervisor: answers on the socket until the process ends.
pub fn serve() {
    finish_restart();
    let path = socket_path();
    let _ = std::fs::remove_file(&path);
    let listener = match UnixListener::bind(&path) {
        Ok(l) => l,
        Err(err) => {
            eprintln!("tpcloud: no control socket ({err}): the host can't be managed from the web");
            return;
        }
    };
    {
        use std::os::unix::fs::PermissionsExt;
        // Anyone on the machine may connect; who may ask what is checked per request (`allowed`), so
        // services in groups of their own (Brain) reach it too.
        let _ = std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o666));
        if let Some((_, gid)) = crate::harden::service_ids() {
            if let Ok(c) = std::ffi::CString::new(path.to_string_lossy().as_bytes()) {
                unsafe { libc::chown(c.as_ptr(), 0, gid) };
            }
        }
    }
    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            if ACTIVE_CONNS.fetch_add(1, Ordering::AcqRel) >= MAX_ACTIVE_CONNS {
                ACTIVE_CONNS.fetch_sub(1, Ordering::AcqRel);
                drop(stream);
                continue;
            }
            std::thread::spawn(move || {
                struct Guard;
                impl Drop for Guard {
                    fn drop(&mut self) {
                        ACTIVE_CONNS.fetch_sub(1, Ordering::AcqRel);
                    }
                }
                let _guard = Guard;
                if let Err(err) = handle(stream) {
                    eprintln!("tpcloud: control: {err:#}");
                }
            });
        }
    });
}

/// The uid on the other end of the socket.
fn peer_uid(stream: &UnixStream) -> Option<u32> {
    use std::os::unix::io::AsRawFd;
    let mut cred: libc::ucred = unsafe { std::mem::zeroed() };
    let mut len = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let ok = unsafe { libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED, &mut cred as *mut _ as *mut libc::c_void, &mut len) } == 0;
    ok.then_some(cred.uid)
}

fn is_user(uid: u32, name: &str) -> bool {
    crate::harden::ids_of(name).is_some_and(|(u, _)| u == uid)
}

fn is_control_peer(uid: u32) -> bool {
    if cfg!(test) && uid == unsafe { libc::getuid() } {
        return true;
    }
    uid == 0
        || crate::harden::auth_ids().is_some_and(|(u, _)| u == uid)
        || is_user(uid, crate::harden::BRAIN)
        || is_user(uid, crate::harden::MACHINES)
}

/// What each one on the other end may ask: root and auth (`tpcloud-auth`, for admins) anything;
/// Brain (its own user) only what its owner-approved actions need (brain/app/host.py);
/// Machines (its own user) only how this machine is; nobody else anything. Checked on every request with SO_PEERCRED, whatever the socket file's mode.
fn allowed(uid: u32, op: &str) -> bool {
    // Tests run the socket as whoever runs them.
    if cfg!(test) && uid == unsafe { libc::getuid() } {
        return true;
    }
    if uid == 0 || crate::harden::auth_ids().is_some_and(|(u, _)| u == uid) {
        return true;
    }
    (BRAIN_OPS.contains(&op) && is_user(uid, crate::harden::BRAIN)) || (op == "machine" && is_user(uid, crate::harden::MACHINES))
}

const BRAIN_OPS: [&str; 3] = ["overview", "backup", "renew_ca"];

fn handle(stream: UnixStream) -> Result<()> {
    stream.set_read_timeout(Some(std::time::Duration::from_secs(5)))?;
    let Some(uid) = peer_uid(&stream) else { bail!("couldn't tell who connected") };
    // Reject unauthorized local peers BEFORE allocating or reading anything from the socket.
    if !is_control_peer(uid) {
        return Ok(());
    }
    let mut writer = stream.try_clone()?;
    let mut line = String::new();
    // A request is a few KB at most.
    BufReader::new(std::io::Read::take(stream, MAX_CONTROL_LINE)).read_line(&mut line)?;
    let request: Value = serde_json::from_str(&line).context("not JSON")?;
    if !allowed(uid, request["op"].as_str().unwrap_or("")) {
        writeln!(writer, "{}", json!({"error": "not allowed"}))?;
        return Ok(());
    }
    let answer = match dispatch(&request) {
        Ok(v) => v,
        Err(err) => json!({"error": format!("{err:#}")}),
    };
    writeln!(writer, "{answer}")?;
    Ok(())
}

fn dispatch(r: &Value) -> Result<Value> {
    match r["op"].as_str().unwrap_or("") {
        "overview" => Ok(overview()),
        "machine" => {
            static SAMPLER: std::sync::Mutex<crate::machine::Sampler> = std::sync::Mutex::new(crate::machine::Sampler::new());
            Ok(SAMPLER.lock().unwrap_or_else(|e| e.into_inner()).sample())
        }
        "settings" => {
            let f = engine::facts();
            Ok(json!({ "answers": setup_server::answers_json(&engine::current(&f)), "facts": setup_server::facts_json(&f) }))
        }
        "check" => {
            let a = answers_from(&r["answers"])?;
            Ok(json!({ "problems": setup_server::problems_json(&engine::check(&a, &engine::facts())) }))
        }
        "apply" => start_apply(&r["answers"]),
        "progress" => Ok(progress()),
        "backup" => start_backup(),
        "renew_ca" => renew_ca(),
        other => bail!("{other}? overview, settings, check, apply, progress, backup or renew_ca"),
    }
}

/// The answers the web sent, with what a running host can't change from there kept as it is.
fn answers_from(v: &Value) -> Result<engine::Answers> {
    let mut a = setup_server::parse_answers(v.to_string().as_bytes())?;
    let now = engine::current(&engine::facts());
    a.files = now.files;
    a.owner = None;
    Ok(a)
}

// ── What the host is like ──

fn kind_of(url: &str, locals: &[String], tailscale: Option<&str>) -> &'static str {
    let host = url.split_once("://").map_or(url, |(_, r)| r).split(['/', ':']).next().unwrap_or("");
    if locals.iter().any(|l| l == host) {
        "local"
    } else if tailscale == Some(host) || host.ends_with(".ts.net") {
        "tailscale"
    } else {
        "public"
    }
}

fn overview() -> Value {
    let settings = crate::services::Settings::load();
    let env = paths::env_file();
    let s = crate::status::read();
    let locals = network::local_names(&settings);
    let addresses: Vec<Value> = network::addresses(&settings)
        .into_iter()
        .map(|url| {
            let kind = kind_of(&url, &locals, settings.get(network::TAILSCALE));
            json!({ "url": url, "kind": kind })
        })
        .collect();
    let files = envfile::get(&env, "EXTERNAL_DISK_PATH").unwrap_or_default();
    let space = storage::space(std::path::Path::new(&files)).map(|(free, total)| json!({ "free": free, "total": total }));
    let last = backup::last();
    json!({
        "version": runtime::installed_version(),
        "name": settings.get(network::NAME).unwrap_or(""),
        "url": s.url,
        "addresses": addresses,
        "local_host": network::local_host(),
        "modules": s.modules,
        "processes": s.processes.iter().map(|p| json!({
            "name": p.name, "running": p.running || p.done, "done": p.done, "since": p.since, "restarts": p.restarts, "last_exit": p.last_exit,
        })).collect::<Vec<_>>(),
        "files": { "path": files, "space": space, "pool": storage::status_line(&env).map(|(line, ok)| json!({ "line": line, "ok": ok })) },
        "backup": {
            "dir": backup::dir().map(|d| d.display().to_string()),
            "copy": backup::copy_dir().map(|d| d.display().to_string()),
            "last": last.map(|l| json!({ "at": l.at, "ok": l.ok, "detail": l.detail })),
            "running": paths::state_dir().join("run/backup.lock").exists(),
        },
        "latest": update::available(),
        "applying": APPLYING.load(Ordering::Relaxed),
        "local_ca": local_ca(&locals),
    })
}

// ── Changing it ──

fn write_apply(v: &Value) {
    let _ = std::fs::write(apply_file(), v.to_string());
}

fn progress() -> Value {
    std::fs::read_to_string(apply_file()).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_else(|| json!({ "state": "idle" }))
}

/// An apply that ended with the service's restart: done once the service is back.
fn finish_restart() {
    let mut p = progress();
    if p["state"] == "restarting" {
        p["state"] = json!("done");
        p["at"] = json!(backup::now_secs());
        write_apply(&p);
    }
}

struct ApplyProgress {
    log: Vec<Value>,
    sign_in: Option<String>,
    overwrite: bool,
    dns_taken: Option<String>,
}

impl ApplyProgress {
    fn save(&self, state: &str) {
        write_apply(&json!({
            "state": state, "log": self.log, "sign_in": self.sign_in, "dns_taken": self.dns_taken, "at": backup::now_secs(),
        }));
    }
}

impl engine::Progress for ApplyProgress {
    fn step(&mut self, text: &str) {
        self.log.push(json!(["step", text]));
        self.save("running");
    }
    fn done(&mut self, text: &str) {
        self.log.push(json!(["done", text]));
        self.save("running");
    }
    fn sign_in(&mut self, url: &str) {
        self.sign_in = Some(url.to_string());
        self.save("running");
    }
    fn recovery_key(&mut self, _key: &str) {
        // No pool is made from here.
    }
    fn replace_dns(&mut self, hostname: &str) -> bool {
        if !self.overwrite {
            self.dns_taken = Some(hostname.to_string());
        }
        self.overwrite
    }
}

fn start_apply(v: &Value) -> Result<Value> {
    let answers = answers_from(v)?;
    let problems = engine::check(&answers, &engine::facts());
    if !problems.is_empty() {
        return Ok(json!({ "problems": setup_server::problems_json(&problems) }));
    }
    if APPLYING.swap(true, Ordering::SeqCst) {
        bail!("It's applying other changes already.");
    }
    let mut p = ApplyProgress { log: Vec::new(), sign_in: None, overwrite: answers.overwrite_dns, dns_taken: None };
    p.save("running");
    std::thread::spawn(move || {
        let result = engine::apply(&answers, &mut p);
        match result {
            Ok(outcome) => {
                p.log.push(json!(["done", "Settings saved; restarting with them."]));
                write_apply(&json!({
                    "state": "restarting", "log": p.log, "url": outcome.url, "others": outcome.others, "at": backup::now_secs(),
                }));
                // A moment for the web to read that, then the service restarts from a unit of its
                // own (restarting from inside would stop this thread halfway).
                std::thread::sleep(std::time::Duration::from_secs(2));
                let bin = paths::bin_dir().join("tpcloud");
                if let Err(err) = crate::platform::service::run_detached("tpcloud-restart", &bin, &["restart"]) {
                    write_apply(&json!({ "state": "failed", "log": p.log, "error": format!("saved, but the restart didn't start: {err:#}"), "at": backup::now_secs() }));
                }
            }
            Err(err) => {
                write_apply(&json!({ "state": "failed", "log": p.log, "error": format!("{err:#}"), "dns_taken": p.dns_taken, "sign_in": p.sign_in, "at": backup::now_secs() }));
            }
        }
        APPLYING.store(false, Ordering::SeqCst);
    });
    Ok(json!({ "state": "running" }))
}

/// The authority for the names at home: whether there is one, whether it's limited to local names
/// (our own) or can vouch for anything (Caddy's, on hosts set up before 0.6.3), and its fingerprint.
fn local_ca(locals: &[String]) -> Value {
    let state = paths::state_dir();
    if locals.is_empty() {
        return Value::Null;
    }
    let pem = std::fs::read_to_string(crate::localca::dir(&state).join("root.crt")).unwrap_or_default();
    json!({ "present": pem.contains("BEGIN CERTIFICATE"), "limited": crate::localca::constrained_names(&state).is_some() })
}

/// A new authority limited to local names in place of the current one, then a restart so Caddy
/// issues the local sites' certificates under it.
fn renew_ca() -> Result<Value> {
    if APPLYING.swap(true, Ordering::SeqCst) {
        bail!("It's applying other changes already.");
    }
    let settings = crate::services::Settings::load();
    let locals = network::local_names(&settings);
    let result = (|| -> Result<Value> {
        if locals.is_empty() {
            bail!("The server doesn't answer at home, so it has no certificate of its own to renew.");
        }
        crate::localca::renew(&paths::state_dir(), settings.get(network::NAME).unwrap_or(""), &locals)?;
        write_apply(&json!({ "state": "restarting", "log": [["done", "New certificate made; restarting with it."]], "at": backup::now_secs() }));
        let bin = paths::bin_dir().join("tpcloud");
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_secs(2));
            if let Err(err) = crate::platform::service::run_detached("tpcloud-restart", &bin, &["restart"]) {
                write_apply(&json!({ "state": "failed", "error": format!("made, but the restart didn't start: {err:#}"), "at": backup::now_secs() }));
            }
        });
        Ok(json!({ "state": "restarting" }))
    })();
    APPLYING.store(false, Ordering::SeqCst);
    result
}

fn start_backup() -> Result<Value> {
    if backup::dir().is_none() {
        bail!("Backups are off: choose a folder for them first.");
    }
    if paths::state_dir().join("run/backup.lock").exists() {
        bail!("A backup is running already.");
    }
    std::thread::spawn(|| match backup::run() {
        Ok(path) => println!("tpcloud: backed up to {}", path.display()),
        Err(err) => eprintln!("tpcloud: backup failed: {err:#}"),
    });
    Ok(json!({ "state": "running" }))
}

/// For tests and the terminal: one request to a running host's socket.
#[allow(dead_code)]
pub fn ask(request: &Value) -> Result<Value> {
    let mut s = UnixStream::connect(socket_path()).context("the host isn't running")?;
    writeln!(s, "{request}")?;
    let mut line = String::new();
    BufReader::new(s).read_line(&mut line)?;
    Ok(serde_json::from_str(&line)?)
}

#[cfg(test)]
mod tests {
    use super::kind_of;

    #[test]
    fn tells_address_kinds() {
        let locals = vec!["cloud.local".to_string(), "nube.casa".to_string()];
        assert_eq!(kind_of("https://cloud.local", &locals, None), "local");
        assert_eq!(kind_of("https://nube.casa/", &locals, None), "local");
        assert_eq!(kind_of("https://pi.tail1234.ts.net", &locals, None), "tailscale");
        assert_eq!(kind_of("https://cloud.example.com", &locals, None), "public");
    }

    #[test]
    fn answers_over_the_socket() {
        let dir = std::env::temp_dir().join(format!("tpcloud-control-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("run")).unwrap();
        std::fs::write(dir.join("tpcloud.env"), "TPCLOUD_URL=https://cloud.example.org\nTPCLOUD_NETWORK_NAME=Casa\nTPCLOUD_LOCAL=on\nTPCLOUD_LOCAL_HOST=tpcloud\nTPCLOUD_MODULES=store\nEXTERNAL_DISK_PATH=/tmp\n").unwrap();
        let dir = crate::paths::TEST_STATE_DIR.get_or_init(|| dir.clone()).clone();
        super::serve();
        std::thread::sleep(std::time::Duration::from_millis(200));
        let o = super::ask(&serde_json::json!({"op": "overview"})).unwrap();
        assert_eq!(o["name"], "Casa");
        let urls: Vec<&str> = o["addresses"].as_array().unwrap().iter().map(|a| a["url"].as_str().unwrap()).collect();
        assert_eq!(urls, vec!["https://cloud.example.org", "https://tpcloud.local"]);
        assert_eq!(o["addresses"][1]["kind"], "local");
        let s = super::ask(&serde_json::json!({"op": "settings"})).unwrap();
        assert_eq!(s["answers"]["local_host"], "tpcloud");
        let mut a = s["answers"].clone();
        a["local_host"] = serde_json::json!("cloud");
        let c = super::ask(&serde_json::json!({"op": "check", "answers": a})).unwrap();
        // No accounts database here: the owner problem is this test's, a real host has its owner.
        let real: Vec<&serde_json::Value> = c["problems"].as_array().unwrap().iter().filter(|p| p["field"] != "owner_email").collect();
        assert!(real.is_empty(), "{c}");
        a["local_host"] = serde_json::json!("no good!");
        a["local_names"] = serde_json::json!(["nodot"]);
        let c = super::ask(&serde_json::json!({"op": "check", "answers": a})).unwrap();
        let fields: Vec<&str> = c["problems"].as_array().unwrap().iter().map(|p| p["field"].as_str().unwrap()).collect();
        assert!(fields.contains(&"local_names"), "{c}");
        assert_eq!(super::ask(&serde_json::json!({"op": "progress"})).unwrap()["state"], "idle");
        assert!(super::ask(&serde_json::json!({"op": "machine"})).unwrap()["memory"]["total"].as_u64().unwrap() > 0);
        assert!(super::ask(&serde_json::json!({"op": "nope"})).unwrap()["error"].is_string());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn root_is_allowed() {
        assert!(super::allowed(0, "apply"));
    }

    #[test]
    fn strangers_may_ask_nothing() {
        // A uid no service has (and not the one running the tests).
        let stranger = 54_321;
        assert_ne!(stranger, unsafe { libc::getuid() });
        for op in ["overview", "apply", "backup", "renew_ca", "settings"] {
            assert!(!super::allowed(stranger, op), "{op}");
        }
    }
}
