//! What's running: the supervisor's own report (run/status.json) and systemd's view of it.

use crate::{backup, envfile, install, paths, runtime, ui, update};
use anyhow::Result;

#[derive(Clone)]
pub struct ProcessState {
    pub name: String,
    pub running: bool,
    pub since: u64,
    pub restarts: u64,
    pub last_exit: Option<String>,
    /// A oneshot (a module's setup) that ran to the end: fine, not down.
    pub done: bool,
    /// It runs to the end and tries again until it can (a module's setup): never "down".
    pub oneshot: bool,
}

#[derive(Clone)]
pub struct Status {
    pub installed: bool,
    pub active: bool,
    pub version: Option<String>,
    pub url: String,
    pub modules: Vec<String>,
    pub files: String,
    pub processes: Vec<ProcessState>,
    /// Where backups go and how the last one went, as one line.
    pub backup: String,
    pub backup_ok: bool,
    /// A newer release the service found on GitHub.
    pub update: Option<String>,
}

pub fn read() -> Status {
    let env = paths::env_file();
    let active = crate::platform::service::running();
    let report: serde_json::Value = std::fs::read_to_string(paths::status_file())
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or_default();
    let processes = report["services"]
        .as_array()
        .map(|list| {
            list.iter()
                .map(|p| ProcessState {
                    name: p["name"].as_str().unwrap_or("?").to_string(),
                    running: active && p["running"].as_bool().unwrap_or(false),
                    since: p["since"].as_u64().unwrap_or(0),
                    restarts: p["restarts"].as_u64().unwrap_or(0),
                    last_exit: p["last_exit"].as_str().map(str::to_string),
                    done: p["done"].as_bool().unwrap_or(false),
                    oneshot: p["oneshot"].as_bool().unwrap_or(false),
                })
                .collect()
        })
        .unwrap_or_default();
    let (backup, backup_ok) = backup_line();
    Status {
        installed: env.exists() || paths::runtime_dir().exists(),
        active,
        version: runtime::installed_version(),
        url: envfile::get(&env, "TPCLOUD_URL").unwrap_or_default(),
        modules: install::modules(),
        files: envfile::get(&env, "EXTERNAL_DISK_PATH").unwrap_or_default(),
        processes,
        backup,
        backup_ok,
        update: update::available(),
    }
}

fn backup_line() -> (String, bool) {
    let Some(dir) = backup::dir() else { return ("off (`sudo tpcloud backup --to <folder>`)".into(), false) };
    match backup::last() {
        Some(l) if l.ok => match backup::copy_dir() {
            Some(copy) => (format!("{} ago → {} + {}", ago(l.at), dir.display(), copy.display()), true),
            None => (format!("{} ago → {}", ago(l.at), dir.display()), true),
        },
        Some(l) => (format!("failed {} ago: {}", ago(l.at), l.detail), false),
        None => (format!("none yet → {}", dir.display()), true),
    }
}

pub fn ago(since: u64) -> String {
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
    let s = now.saturating_sub(since);
    match s {
        0..=59 => format!("{s} s"),
        60..=3599 => format!("{} min", s / 60),
        3600..=86399 => format!("{} h {} min", s / 3600, s % 3600 / 60),
        _ => format!("{} d {} h", s / 86400, s % 86400 / 3600),
    }
}

pub fn print() -> Result<()> {
    let st = read();
    if !st.installed {
        println!("TPCloud isn't installed here yet: `sudo ./tpcloud install`.");
        return Ok(());
    }
    println!(
        "{} {}  {}  {}",
        ui::bold("TPCloud"),
        update::label(st.version.as_deref().unwrap_or("?"), &runtime::local_build()),
        ui::accent(if st.url.is_empty() { "(no address set)" } else { &st.url }),
        if st.active { ui::green("running") } else { ui::dim("stopped") }
    );
    if envfile::get(&paths::env_file(), "TPCLOUD_SETUP").as_deref() == Some("pending") {
        let code = std::fs::read_to_string(crate::setup_server::code_file()).map(|c| c.trim().to_string()).unwrap_or_else(|_| "(sudo tpcloud status shows it)".into());
        println!("{}  {} · pairing code {}", ui::dim("Setup  "), ui::accent(&crate::setup_server::address()), ui::bold(&code));
        println!("{}", ui::dim("         waiting to be set up from the TPCloud app or a browser; or `sudo tpcloud setup` here"));
        return Ok(());
    }
    println!("{}  {}", ui::dim("Modules"), if st.modules.is_empty() { "none".into() } else { st.modules.join(", ") });
    if !st.files.is_empty() {
        println!("{}  {}", ui::dim("Files  "), st.files);
    }
    if let Some((line, ok)) = crate::storage::status_line(&paths::env_file()) {
        println!("{}  {}", ui::dim("Pool   "), if ok { line } else { ui::warn_text(&line) });
    }
    println!("{}  {}", ui::dim("Data   "), paths::state_dir().display());
    println!("{}  {}", ui::dim("Backup "), if st.backup_ok { st.backup.clone() } else { ui::warn_text(&st.backup) });
    if let Some(v) = &st.update {
        println!("{}  {}", ui::dim("Update "), ui::accent(&format!("TPCloud {v} is out: `sudo tpcloud update`")));
    }
    for m in update::available_modules() {
        println!("{}  {}", ui::dim("Update "), ui::accent(&format!("{m} is out: `sudo tpcloud update`")));
    }
    println!();
    if st.processes.is_empty() || !st.active {
        println!("  Nothing is running: `sudo tpcloud start`.");
        return Ok(());
    }
    for p in &st.processes {
        let dot = if p.running || p.done { ui::green("●") } else { ui::warn_dot() };
        let detail = if p.running {
            format!("up {}{}", ago(p.since), if p.restarts > 0 { format!(", restarted {}×", p.restarts) } else { String::new() })
        } else if p.done {
            format!("finished {}", ago(p.since))
        } else {
            format!("down{}", p.last_exit.as_deref().map(|e| format!(" ({e})")).unwrap_or_default())
        };
        println!("  {dot} {:<12} {}", p.name, ui::dim(&detail));
    }
    Ok(())
}
