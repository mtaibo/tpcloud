//! `tpcloud brain`: the second brain from the command line. `install` connects every AI tool on this
//! computer in one go; `connect` gives any other AI a token at one of three levels (full, read,
//! inbox); `doctor` checks this computer; and the brain can be listed, revoked, copied and imported.

use super::{connect, net::Remote};
use crate::ui;
use anyhow::{bail, Result};
use serde_json::{json, Value};
use std::path::Path;

pub struct Connect {
    pub name: String,
    /// full, read or inbox; the flags below, when given, make a custom access instead.
    pub level: Option<String>,
    pub allow: Vec<String>,
    pub deny: Vec<String>,
    pub write: Option<String>,
    pub private: bool,
    pub system: bool,
    pub kind: String,
}

/// The three levels of access, in words people read (Miguel, 2026-12-07: «los permisos ni los entiendo»).
/// (allow, write, private, what it means)
fn level(name: &str) -> Option<(Vec<String>, &'static str, bool, &'static str)> {
    match name {
        "full" => Some((vec!["**".into()], "write", true, "reads everything but secret notes, and writes (the manual only with your OK)")),
        "read" => Some((vec!["**".into()], "none", false, "reads everything but private and secret notes; writes nothing")),
        "inbox" => Some((vec![], "append", false, "only leaves things in the inbox for you to sort; reads nothing but the manual")),
        _ => None,
    }
}

/// The address an AI in the cloud can reach: the network's public one, not home's.
fn public_base(remote: &Remote, n: &Value) -> String {
    n["addresses"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|a| !matches!(a["kind"].as_str(), Some("local") | Some("tailscale")))
        .find_map(|a| a["url"].as_str())
        .unwrap_or(&remote.base)
        .trim_end_matches('/')
        .to_string()
}

fn brain_error(e: anyhow::Error) -> anyhow::Error {
    let text = e.to_string();
    if text.contains("404") || text.contains("502") {
        anyhow::anyhow!("this network doesn't have Brain on (an admin turns it on with `sudo tpcloud module enable brain` on the host)")
    } else {
        e
    }
}

pub fn list() -> Result<()> {
    let (remote, _) = connect()?;
    let grants = remote.get("/brain/api/grants").map_err(brain_error)?;
    let grants: Vec<&Value> = grants.as_array().into_iter().flatten().filter(|g| g["active"] == true).collect();
    if grants.is_empty() {
        println!("  No AI is connected. `tpcloud brain connect <name>` connects one.");
        return Ok(());
    }
    for g in grants {
        let allow: Vec<&str> = g["allow"].as_array().into_iter().flatten().filter_map(|v| v.as_str()).collect();
        let last = g["last_used"].as_f64().map(|t| super::sync::ago(t as i64)).unwrap_or_else(|| "never used".into());
        println!(
            "  {}  {}  {}",
            ui::bold(g["name"].as_str().unwrap_or("?")),
            ui::dim(g["id"].as_str().unwrap_or("")),
            ui::dim(&format!(
                "{} · writes: {} · {}{} · {}",
                allow.join(", "),
                g["write"].as_str().unwrap_or("none"),
                if g["ceiling"] == "private" { "sees private notes" } else { "no private notes" },
                if g["system"] == true { " · may edit the manual" } else { "" },
                last
            ))
        );
    }
    Ok(())
}

pub fn connect_ai(c: Connect) -> Result<()> {
    let custom = !c.allow.is_empty() || !c.deny.is_empty() || c.write.is_some() || c.private || c.system;
    let (allow, write, private, meaning) = if custom {
        let write = c.write.clone().unwrap_or_else(|| "none".into());
        if !["none", "append", "propose", "write"].contains(&write.as_str()) {
            bail!("--write is none, append, propose or write");
        }
        let allow = if c.allow.is_empty() { vec!["**".to_string()] } else { c.allow.clone() };
        (allow, write, c.private, "a custom access")
    } else {
        let name = c.level.clone().unwrap_or_else(|| "read".into());
        let Some((allow, write, private, meaning)) = level(&name) else { bail!("--level is full, read or inbox") };
        (allow, write.to_string(), private, meaning)
    };
    let (remote, n) = connect()?;
    let g = remote
        .send(
            "POST",
            "/brain/api/grants",
            Some(json!({
                "name": c.name, "kind": c.kind, "allow": allow, "deny": c.deny, "write": write,
                "ceiling": if private { "private" } else { "normal" }, "system": c.system,
            })),
        )
        .map_err(brain_error)?;
    let token = g["token"].as_str().unwrap_or_default();
    let url = format!("{}/brain/mcp", public_base(&remote, &n));
    println!();
    ui::done(&format!("{} is connected to your brain: it {meaning}.", c.name));
    println!("  {}", ui::dim(&format!("Grant {} · change or revoke it in the panel or with `tpcloud brain revoke`.", g["id"].as_str().unwrap_or(""))));
    println!();
    println!("  Address  {url}");
    println!("  Token    {token}");
    println!("  {}", ui::dim("The token is shown only now. Anyone with it gets this access: keep it like a password."));
    println!();
    println!("  {}", ui::bold("Claude Code"));
    println!("    claude mcp add --scope user --transport http brain {url} --header \"Authorization: Bearer {token}\"");
    println!("  {}", ui::bold("Codex") );
    println!("    ~/.codex/config.toml:  [mcp_servers.brain] url = \"{url}\"  bearer_token_env_var = \"BRAIN_TOKEN\"");
    println!("  {}", ui::bold("Gemini CLI"));
    println!("    ~/.gemini/settings.json:  \"mcpServers\": {{ \"brain\": {{ \"httpUrl\": \"{url}\", \"headers\": {{ \"Authorization\": \"Bearer {token}\" }} }} }}");
    println!();
    println!("  {}", ui::dim("For the AI tools on this computer, `tpcloud brain install` does all of this by itself."));
    println!("  {}", ui::dim("Apps like claude.ai or ChatGPT connect with a sign-in instead: add the address above as a connector."));
    println!();
    Ok(())
}

pub fn revoke(id: &str) -> Result<()> {
    let (remote, _) = connect()?;
    remote.send("DELETE", &format!("/brain/api/grants/{id}"), None).map_err(brain_error)?;
    ui::done(&format!("{id} revoked: its tokens stop working now."));
    Ok(())
}

pub fn import(file: &Path) -> Result<()> {
    if !file.is_file() {
        bail!("{} isn't a file (make one with `git bundle create history.bundle --all`)", file.display());
    }
    let (remote, _) = connect()?;
    let r = remote.upload_file("/brain/api/import", "file", file).map_err(brain_error)?;
    ui::done(&format!(
        "History imported: {} commits, {} notes.",
        r["commits"].as_i64().unwrap_or(0),
        r["notes"].as_i64().unwrap_or(0)
    ));
    Ok(())
}

// ── the brain on this computer: a local copy, an MCP for local tools, and the AI tools set up ──

/// `~/.config/tpcloud/brain.json` (0600): this computer's grant token, the local copy's folder
/// and what was last copied.
fn config_path() -> std::path::PathBuf {
    super::config_dir().join("brain.json")
}

fn load_config() -> Value {
    std::fs::read_to_string(config_path()).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_else(|| json!({}))
}

fn save_config(v: &Value) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let path = config_path();
    std::fs::create_dir_all(path.parent().unwrap())?;
    std::fs::write(&path, serde_json::to_string_pretty(v)?)?;
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600))?;
    Ok(())
}

fn home() -> std::path::PathBuf {
    std::env::var_os("HOME").map(std::path::PathBuf::from).unwrap_or_else(|| "/".into())
}

pub fn mirror_on() -> bool {
    load_config()["mirror"].as_str().is_some()
}

const MARKER: &str = ".tpcloud-brain";

/// `tpcloud brain sync [--to folder]`: the brain as plain Markdown files here (never secret
/// notes). A copy: changes made here aren't sent back; the brain is changed through its AIs and
/// panel. The sync service keeps it up every 10 minutes afterwards.
pub fn sync(to: Option<&Path>) -> Result<()> {
    let (folder, written, removed) = sync_now(to)?;
    ui::done(&format!("Brain copied to {} ({written} notes written, {removed} removed).", folder.display()));
    if !super::sync::service_running() {
        super::sync::start_service().ok();
    }
    println!("  {}", ui::dim("The sync service keeps it up to date every 10 minutes. It's a copy: change the brain through its panel or an AI."));
    Ok(())
}

fn sync_now(to: Option<&Path>) -> Result<(std::path::PathBuf, usize, usize)> {
    let mut cfg = load_config();
    let folder = match to {
        Some(p) => if p.is_absolute() { p.to_path_buf() } else { std::env::current_dir()?.join(p) },
        None => cfg["mirror"].as_str().map(std::path::PathBuf::from).unwrap_or_else(|| home().join("Brain")),
    };
    if folder.exists() && std::fs::read_dir(&folder)?.next().is_some() && !folder.join(MARKER).exists() {
        bail!("{} has other files in it: pick an empty folder (or one made by this command)", folder.display());
    }
    let (remote, _) = connect()?;
    let export = remote.get("/brain/api/export").map_err(brain_error)?;
    std::fs::create_dir_all(&folder)?;
    std::fs::write(folder.join(MARKER), "A read-only copy of your TPCloud brain, kept by `tpcloud brain sync`. Files here are replaced on every copy.\n")?;
    let mut now: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    let mut written = 0;
    for n in export["notes"].as_array().into_iter().flatten() {
        let (Some(path), Some(text)) = (n["path"].as_str(), n["text"].as_str()) else { continue };
        if path.split('/').any(|p| p.is_empty() || p == ".." || p.starts_with('.')) {
            continue;
        }
        let file = folder.join(path);
        if std::fs::read_to_string(&file).ok().as_deref() != Some(text) {
            std::fs::create_dir_all(file.parent().unwrap())?;
            std::fs::write(&file, text)?;
            written += 1;
        }
        now.insert(path.to_string());
    }
    let mut removed = 0;
    for old in cfg["files"].as_array().into_iter().flatten().filter_map(|v| v.as_str()) {
        if !now.contains(old) {
            let file = folder.join(old);
            if std::fs::remove_file(&file).is_ok() {
                removed += 1;
                let mut dir = file.parent().map(|p| p.to_path_buf());
                while let Some(d) = dir {
                    if d == folder || std::fs::remove_dir(&d).is_err() {
                        break;
                    }
                    dir = d.parent().map(|p| p.to_path_buf());
                }
            }
        }
    }
    cfg["mirror"] = json!(folder.display().to_string());
    cfg["files"] = json!(now.into_iter().collect::<Vec<_>>());
    cfg["head"] = export["head"].clone();
    cfg["synced"] = json!(super::sync::now_secs());
    save_config(&cfg)?;
    Ok((folder, written, removed))
}

/// Called by the sync service on every turn: copies again when 10 minutes have passed.
pub fn sync_quietly() {
    let cfg = load_config();
    if cfg["mirror"].as_str().is_none() {
        return;
    }
    let last = cfg["synced"].as_i64().unwrap_or(0);
    if super::sync::now_secs() - last < 600 {
        return;
    }
    if let Err(e) = sync_now(None) {
        let mut cfg = load_config();
        cfg["synced"] = json!(super::sync::now_secs()); // try again in 10 minutes, not every turn
        cfg["error"] = json!(e.to_string());
        let _ = save_config(&cfg);
    }
}

/// `tpcloud brain download <store path> [folder]`: Store files saved here, with this computer's
/// brain access (the same one its AIs use, so the same folders and the same audit), never asking
/// for a token. A folder comes down whole, keeping its layout, into `folder` (here when left out);
/// a file lands in it by its name. Every file is checked against the server's SHA-256.
pub fn download(path: &str, to: Option<&Path>) -> Result<()> {
    let cfg = load_config();
    let Some(token) = cfg["token"].as_str().map(str::to_string) else {
        bail!("this computer has no brain access yet: `tpcloud brain install`")
    };
    let (mut remote, _) = connect()?;
    remote.token = Some(token);
    let access_error = |e: anyhow::Error| {
        if e.to_string().contains("signed out") {
            anyhow::anyhow!("this computer's brain access doesn't work any more: `tpcloud brain install`")
        } else {
            brain_error(e)
        }
    };
    let listing = remote
        .get(&format!("/brain/files/list?path={}", super::net::query_value(path)))
        .map_err(access_error)?;
    let folder = match to {
        Some(p) if p.is_absolute() => p.to_path_buf(),
        Some(p) => std::env::current_dir()?.join(p),
        None => std::env::current_dir()?,
    };
    let max = listing["max_size"].as_u64().unwrap_or(u64::MAX);
    let files = listing["files"].as_array().cloned().unwrap_or_default();
    if files.is_empty() {
        ui::done(&format!("Nothing to download in store:{} (or nothing your access can read).", listing["path"].as_str().unwrap_or(path)));
        return Ok(());
    }
    let (mut saved, mut bytes, mut failed) = (0usize, 0u64, Vec::new());
    for f in &files {
        let (Some(store), Some(rel)) = (f["path"].as_str(), f["rel"].as_str()) else { continue };
        if rel.split('/').any(|p| p.is_empty() || p == "." || p == "..") {
            failed.push(format!("{store}: unsafe path"));
            continue;
        }
        if f["size"].as_u64().is_some_and(|s| s > max) {
            failed.push(format!("{store}: too big ({} MB, max {} MB)", f["size"].as_u64().unwrap_or(0) >> 20, max >> 20));
            continue;
        }
        let dest = folder.join(rel);
        let result = std::fs::create_dir_all(dest.parent().unwrap_or(&folder)).map_err(anyhow::Error::from).and_then(|_| {
            remote.download_checked(&format!("/brain/files/download?path={}", super::net::query_value(store)), &dest)
        });
        match result {
            Ok((size, sha)) => {
                saved += 1;
                bytes += size;
                println!("  {} {}  {}", ui::dim(&format!("{:>9}", human(size))), dest.display(), ui::dim(&sha[..12]));
            }
            Err(e) => failed.push(format!("{store}: {}", access_error(e))),
        }
    }
    if listing["truncated"] == true {
        failed.push("the folder has more files than one download takes: download its subfolders one by one".into());
    }
    ui::done(&format!("{saved} of {} files saved to {} ({}), SHA-256 checked.", files.len(), folder.display(), human(bytes)));
    if !failed.is_empty() {
        for f in &failed {
            eprintln!("  {f}");
        }
        bail!("{} couldn't be downloaded", if failed.len() == 1 { "1 file".to_string() } else { format!("{} files", failed.len()) });
    }
    Ok(())
}

/// `tpcloud brain upload <local> <store path> [--overwrite]`: local files into Store with this
/// computer's brain access, never asking for a token. A folder goes up whole, keeping its layout;
/// a Store path ending in '/' means "into this folder". Every file is checked against the SHA-256
/// the server computed of what it stored.
pub fn upload(local: &Path, dest: &str, overwrite: bool) -> Result<()> {
    use sha2::{Digest, Sha256};
    const MAX: u64 = 50 << 20;
    let cfg = load_config();
    let Some(token) = cfg["token"].as_str().map(str::to_string) else {
        bail!("this computer has no brain access yet: `tpcloud brain install`")
    };
    if !local.exists() {
        bail!("{} doesn't exist", local.display());
    }
    let dest = dest.trim().trim_start_matches("store:").trim_start_matches('/');
    let name = local.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    // Where the file or the folder itself lands in Store.
    let base = if dest.ends_with('/') || dest.is_empty() { format!("{dest}{name}") } else { dest.to_string() };
    let base = base.trim_matches('/').to_string();
    let mut files: Vec<(std::path::PathBuf, String)> = Vec::new();
    if local.is_dir() {
        let mut todo = vec![(local.to_path_buf(), base.clone())];
        while let Some((dir, store)) = todo.pop() {
            for entry in std::fs::read_dir(&dir)? {
                let entry = entry?;
                let n = entry.file_name().to_string_lossy().into_owned();
                if n.starts_with('.') {
                    continue; // Store hides dot files, and they're usually not meant to travel
                }
                let kind = entry.file_type()?;
                if kind.is_dir() {
                    todo.push((entry.path(), format!("{store}/{n}")));
                } else if kind.is_file() {
                    files.push((entry.path(), format!("{store}/{n}")));
                }
            }
        }
        files.sort_by(|a, b| a.1.cmp(&b.1));
    } else {
        files.push((local.to_path_buf(), base.clone()));
    }
    if files.is_empty() {
        ui::done(&format!("Nothing to upload in {}.", local.display()));
        return Ok(());
    }
    let (mut remote, _) = connect()?;
    remote.token = Some(token);
    let (mut sent, mut bytes, mut failed) = (0usize, 0u64, Vec::new());
    for (file, store) in &files {
        let size = std::fs::metadata(file)?.len();
        if size > MAX {
            failed.push(format!("{}: too big ({} MB, max {} MB)", file.display(), size >> 20, MAX >> 20));
            continue;
        }
        let result = (|| -> Result<String> {
            let mut hasher = Sha256::new();
            std::io::copy(&mut std::fs::File::open(file)?, &mut hasher)?;
            let local_sha: String = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect();
            let res = remote.post_multipart(
                "/brain/files/upload",
                &[("path", store.as_str()), ("overwrite", if overwrite { "true" } else { "false" })],
                "file",
                file,
            )?;
            match res["sha256"].as_str() {
                Some(got) if got == local_sha => Ok(local_sha),
                Some(got) => bail!("Store's copy doesn't match (SHA-256 {got}, expected {local_sha})"),
                None => bail!("the server didn't confirm the upload (update the host: `tpcloud update`)"),
            }
        })();
        match result {
            Ok(sha) => {
                sent += 1;
                bytes += size;
                println!("  {} store:{store}  {}", ui::dim(&format!("{:>9}", human(size))), ui::dim(&sha[..12]));
            }
            Err(e) => failed.push(format!("{}: {}", file.display(), brain_error(e))),
        }
    }
    ui::done(&format!("{sent} of {} files uploaded to store:{base} ({}), SHA-256 checked.", files.len(), human(bytes)));
    if !failed.is_empty() {
        for f in &failed {
            eprintln!("  {f}");
        }
        bail!("{} couldn't be uploaded", if failed.len() == 1 { "1 file".to_string() } else { format!("{} files", failed.len()) });
    }
    Ok(())
}

fn human(bytes: u64) -> String {
    match bytes {
        b if b >= 1 << 20 => format!("{:.1} MB", b as f64 / (1u64 << 20) as f64),
        b if b >= 1 << 10 => format!("{:.0} KB", b as f64 / 1024.0),
        b => format!("{b} B"),
    }
}

/// `tpcloud brain mcp`: the brain as an MCP server over stdio, for local tools (Claude Code,
/// Codex, Gemini CLI, local models). Each message goes to the network's /brain/mcp with this
/// computer's grant token (made by `setup-agents`), so the AI gets that grant's access.
pub fn mcp() -> Result<()> {
    use std::io::{BufRead, Write};
    let cfg = load_config();
    let Some(token) = cfg["token"].as_str().map(str::to_string) else {
        bail!("this computer has no brain access yet: `tpcloud brain setup-agents`")
    };
    let (mut remote, _) = connect()?;
    remote.token = Some(token);
    let stdin = std::io::stdin();
    let mut out = std::io::stdout();
    for line in stdin.lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let id = serde_json::from_str::<Value>(&line).ok().and_then(|v| v.get("id").cloned());
        match remote.mcp_post("/brain/mcp", &line) {
            Ok(Some(answer)) => {
                // One JSON message per line, as the stdio transport wants.
                let compact = serde_json::from_str::<Value>(&answer).map(|v| v.to_string()).unwrap_or(answer.replace('\n', " "));
                writeln!(out, "{compact}")?;
            }
            Ok(None) => {}
            Err(e) => {
                if let Some(id) = id {
                    writeln!(out, "{}", json!({"jsonrpc": "2.0", "id": id, "error": {"code": -32000, "message": format!("The brain isn't reachable right now: {e}")}}))?;
                }
            }
        }
        out.flush()?;
    }
    Ok(())
}

fn hostname() -> String {
    std::fs::read_to_string("/etc/hostname")
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .or_else(|| {
            // macOS: the name people gave the Mac ("MacBook de Miguel"), else the network name.
            std::process::Command::new("scutil").args(["--get", "ComputerName"]).output().ok()
                .filter(|o| o.status.success())
                .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string())
                .filter(|s| !s.is_empty())
        })
        .or_else(|| std::process::Command::new("hostname").output().ok().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()))
        .unwrap_or_else(|| "this computer".into())
}

fn which(cmd: &str) -> Option<std::path::PathBuf> {
    std::env::var_os("PATH").and_then(|paths| std::env::split_paths(&paths).map(|p| p.join(cmd)).find(|p| p.is_file()))
}

/// How AI tools start this program: the `tpcloud` on the PATH as it's named there (a Nix profile or
/// /usr/local/bin link survives updates; the resolved store path wouldn't), else this very binary.
fn stable_exe() -> Result<String> {
    if let Some(p) = which("tpcloud") {
        return Ok(p.display().to_string());
    }
    Ok(std::env::current_exe()?.display().to_string())
}

fn shell_quote(s: &str) -> String {
    if s.chars().all(|c| c.is_ascii_alphanumeric() || "/._-+:@".contains(c)) {
        s.to_string()
    } else {
        format!("'{}'", s.replace('\'', r"'\''"))
    }
}

// ── instruction files: one block of ours, between markers, the rest left as it was ──

const BLOCK_START: &str = "<!-- tpcloud-brain: start · kept by `tpcloud brain install`; change the brain, not this -->";
const BLOCK_END: &str = "<!-- tpcloud-brain: end -->";

/// Whether a whole file is the pointer written by hand or by setup-agents before brain 2.
fn is_old_pointer(text: &str) -> bool {
    text.trim_start().starts_with("# Agent context") && (text.contains("lives in his brain") || text.contains("lives in their brain") || text.contains("their brain"))
}

fn with_block(old: &str, text: &str) -> String {
    let block = format!("{BLOCK_START}\n{}\n{BLOCK_END}\n", text.trim_end());
    if let (Some(a), Some(b)) = (old.find(BLOCK_START), old.find(BLOCK_END)) {
        if a < b {
            let rest = &old[b + BLOCK_END.len()..];
            return format!("{}{}{}", &old[..a], block, rest.strip_prefix('\n').unwrap_or(rest));
        }
    }
    if old.trim().is_empty() || is_old_pointer(old) {
        return block;
    }
    format!("{block}\n{old}")
}

fn without_block(old: &str) -> String {
    match (old.find(BLOCK_START), old.find(BLOCK_END)) {
        (Some(a), Some(b)) if a < b => {
            let rest = &old[b + BLOCK_END.len()..];
            format!("{}{}", &old[..a], rest.trim_start_matches('\n'))
        }
        _ => old.to_string(),
    }
}

fn set_block(file: &Path, text: &str) -> Result<()> {
    let old = std::fs::read_to_string(file).unwrap_or_default();
    let new = with_block(&old, text);
    if new != old {
        std::fs::create_dir_all(file.parent().unwrap())?;
        std::fs::write(file, new)?;
    }
    Ok(())
}

fn remove_block(file: &Path) -> Result<()> {
    let Ok(old) = std::fs::read_to_string(file) else { return Ok(()) };
    let new = without_block(&old);
    if new.trim().is_empty() {
        std::fs::remove_file(file)?;
    } else if new != old {
        std::fs::write(file, new)?;
    }
    Ok(())
}

fn has_block(file: &Path) -> bool {
    std::fs::read_to_string(file).is_ok_and(|t| t.contains(BLOCK_START))
}

// ── Claude Code's SessionStart hook: the overview is in the context before the first message ──

const HOOK_ARGS: &str = "brain overview --hook";

fn read_json(file: &Path) -> Value {
    std::fs::read_to_string(file).ok().and_then(|t| serde_json::from_str(&t).ok()).filter(Value::is_object).unwrap_or_else(|| json!({}))
}

fn write_json(file: &Path, v: &Value) -> Result<()> {
    std::fs::create_dir_all(file.parent().unwrap())?;
    std::fs::write(file, serde_json::to_string_pretty(v)? + "\n")?;
    Ok(())
}

/// The SessionStart entries without ours.
fn hooks_without_ours(v: &Value) -> Vec<Value> {
    v["hooks"]["SessionStart"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|entry| {
            !entry["hooks"].as_array().into_iter().flatten().any(|h| h["command"].as_str().is_some_and(|c| c.contains(HOOK_ARGS)))
        })
        .cloned()
        .collect()
}

fn set_claude_hook(file: &Path, exe: &str) -> Result<()> {
    let mut v = read_json(file);
    let mut entries = hooks_without_ours(&v);
    entries.push(json!({
        "matcher": "startup|clear|compact",
        "hooks": [{"type": "command", "command": format!("{} {HOOK_ARGS}", shell_quote(exe)), "timeout": 20}],
    }));
    if !v["hooks"].is_object() {
        v["hooks"] = json!({});
    }
    v["hooks"]["SessionStart"] = json!(entries);
    write_json(file, &v)
}

fn remove_claude_hook(file: &Path) -> Result<()> {
    if !file.exists() {
        return Ok(());
    }
    let mut v = read_json(file);
    let entries = hooks_without_ours(&v);
    if entries.is_empty() {
        if let Some(h) = v["hooks"].as_object_mut() {
            h.remove("SessionStart");
        }
        if v["hooks"].as_object().is_some_and(|h| h.is_empty()) {
            v.as_object_mut().unwrap().remove("hooks");
        }
    } else {
        v["hooks"]["SessionStart"] = json!(entries);
    }
    write_json(file, &v)
}

fn has_claude_hook(file: &Path) -> bool {
    let v = read_json(file);
    hooks_without_ours(&v).len() != v["hooks"]["SessionStart"].as_array().map_or(0, |a| a.len())
}

// ── Codex's config.toml ──

fn codex_without_brain(old: &str) -> String {
    let mut kept = String::new();
    let mut skip = false;
    for line in old.lines() {
        let t = line.trim();
        if t.starts_with('[') {
            skip = t == "[mcp_servers.brain]" || t.starts_with("[mcp_servers.brain.");
        }
        if !skip {
            kept.push_str(line);
            kept.push('\n');
        }
    }
    kept.trim_end().to_string()
}

// ── the AI tools this command knows ──

struct Tool {
    name: &'static str,
    found: bool,
    dir: std::path::PathBuf,
    instructions: std::path::PathBuf,
}

fn tools() -> Vec<Tool> {
    let h = home();
    let tool = |name, cmd, dir: &str, file: &str| Tool {
        name,
        found: which(cmd).is_some() || h.join(dir).exists(),
        dir: h.join(dir),
        instructions: h.join(dir).join(file),
    };
    vec![
        tool("Claude Code", "claude", ".claude", "CLAUDE.md"),
        tool("Codex", "codex", ".codex", "AGENTS.md"),
        tool("Gemini CLI", "gemini", ".gemini", "GEMINI.md"),
        // Antigravity CLI (`agy`) shares ~/.gemini and its GEMINI.md, but keeps its MCP servers apart.
        Tool { name: "Antigravity", found: which("agy").is_some() || h.join(".gemini/config").exists(),
               dir: h.join(".gemini/config"), instructions: h.join(".gemini/GEMINI.md") },
    ]
}

fn mcp_call_with(remote: &Remote, token: &str, tool: &str) -> Result<String> {
    let mut remote = remote.clone();
    remote.token = Some(token.to_string());
    let body = json!({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {}}}).to_string();
    let answer = remote.mcp_post("/brain/mcp", &body)?.ok_or_else(|| anyhow::anyhow!("the brain didn't answer"))?;
    let v: Value = serde_json::from_str(&answer)?;
    if let Some(e) = v.get("error") {
        bail!("{}", e["message"].as_str().unwrap_or("the brain refused the call"));
    }
    let text: String = v["result"]["content"].as_array().into_iter().flatten().filter_map(|c| c["text"].as_str()).collect::<Vec<_>>().join("\n");
    if v["result"]["isError"] == true {
        bail!("{text}");
    }
    Ok(text)
}

fn mcp_call(token: &str, tool: &str) -> Result<String> {
    let (remote, _) = connect()?;
    mcp_call_with(&remote, token, tool)
}

fn token_works_with(remote: &Remote, token: &str) -> Option<usize> {
    let mut remote = remote.clone();
    remote.token = Some(token.to_string());
    let answer = remote.mcp_post("/brain/mcp", r#"{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}"#).ok()??;
    let v: Value = serde_json::from_str(&answer).ok()?;
    v["result"]["tools"].as_array().map(|t| t.len())
}

/// `tpcloud brain overview [--hook]`: the brain's root (manual, guides, how notes are built, the
/// tree), as this computer's access sees it. With `--hook`, as Claude Code's SessionStart hook
/// wants it: the text goes into the session's context before the first message, and a brain that
/// doesn't answer never blocks the session.
pub fn overview(hook: bool) -> Result<()> {
    let cfg = load_config();
    let result = match cfg["token"].as_str() {
        Some(token) => mcp_call(token, "overview"),
        None => Err(anyhow::anyhow!("this computer has no brain access yet: `tpcloud brain install`")),
    };
    if !hook {
        println!("{}", result?);
        return Ok(());
    }
    let context = match result {
        Ok(text) => format!("The user's brain (MCP server `brain`): its overview, loaded when this session started. Follow its manual; `open` the guides it lists for the work at hand.\n\n{text}"),
        Err(e) => format!("The user's brain (MCP server `brain`) couldn't be reached when this session started ({e}). Call its `overview` tool before working on anything about the user or their projects."),
    };
    println!("{}", json!({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}));
    Ok(())
}

/// `tpcloud brain install`: everything an AI on this computer needs, in one go. Signs in if needed
/// (in the browser), gives this computer its own brain access, connects Claude Code, Codex and Gemini
/// CLI to it through `tpcloud brain mcp` (so no tool keeps a token, and home or the public address is
/// picked by itself), puts a short block in each one's instruction file, and in Claude Code a
/// SessionStart hook so every session starts with the brain's overview already loaded.
pub fn install(copy: bool) -> Result<()> {
    let (remote, _) = match connect() {
        Ok(c) => c,
        Err(_) => {
            println!("  {}", ui::dim("First, sign in to your TPCloud: the brain is part of it."));
            super::login(None, None, false)?;
            connect()?
        }
    };
    let mut cfg = load_config();
    let host = hostname();
    let kept = cfg["token"].as_str().and_then(|t| token_works_with(&remote, t)).is_some();
    if kept {
        ui::done("This computer's brain access works: kept.");
    } else {
        let g = remote
            .send("POST", "/brain/api/grants", Some(json!({
                "name": format!("AI tools ({host})"), "kind": "local", "allow": ["**"], "write": "write", "ceiling": "private",
            })))
            .map_err(brain_error)?;
        cfg["token"] = g["token"].clone();
        cfg["grant"] = g["id"].clone();
        save_config(&cfg)?;
        ui::done(&format!("This computer has its own brain access: «AI tools ({host})», full (reads everything but secret notes, writes; the manual only with your OK)."));
    }
    let instructions = remote.get_text("/brain/api/agent-instructions").map_err(brain_error)?;
    let exe = stable_exe()?;
    let mut done = vec![];
    for t in tools().into_iter().filter(|t| t.found) {
        match t.name {
            "Claude Code" => {
                if which("claude").is_some() {
                    let _ = std::process::Command::new("claude").args(["mcp", "remove", "brain", "-s", "user"]).output();
                    let ok = std::process::Command::new("claude")
                        .args(["mcp", "add", "--scope", "user", "brain", "--", &exe, "brain", "mcp"])
                        .output()
                        .is_ok_and(|o| o.status.success());
                    if !ok {
                        ui::warn(&format!("Couldn't add the MCP to Claude Code: run `claude mcp add --scope user brain -- {exe} brain mcp`."));
                    }
                } else {
                    ui::warn("Claude Code's folder is here but not the `claude` command: the MCP is added when it's on the PATH (run this again).");
                }
                set_claude_hook(&t.dir.join("settings.json"), &exe)?;
            }
            "Codex" => {
                let file = t.dir.join("config.toml");
                let old = std::fs::read_to_string(&file).unwrap_or_default();
                let block = format!("[mcp_servers.brain]\ncommand = {exe:?}\nargs = [\"brain\", \"mcp\"]\n");
                let kept = codex_without_brain(&old);
                std::fs::create_dir_all(&t.dir)?;
                std::fs::write(&file, if kept.is_empty() { block } else { format!("{kept}\n\n{block}") })?;
            }
            "Gemini CLI" => {
                let file = t.dir.join("settings.json");
                let mut settings = read_json(&file);
                if !settings["mcpServers"].is_object() {
                    settings["mcpServers"] = json!({});
                }
                settings["mcpServers"]["brain"] = json!({"command": exe, "args": ["brain", "mcp"]});
                write_json(&file, &settings)?;
            }
            "Antigravity" => {
                let file = t.dir.join("mcp_config.json");
                let mut config = read_json(&file);
                if !config["mcpServers"].is_object() {
                    config["mcpServers"] = json!({});
                }
                config["mcpServers"]["brain"] = json!({"command": exe, "args": ["brain", "mcp"], "disabled": false});
                write_json(&file, &config)?;
            }
            _ => {}
        }
        set_block(&t.instructions, &instructions)?;
        done.push(t.name);
    }
    if done.is_empty() {
        println!("  {}", ui::dim("No AI tool found here (Claude Code, Codex, Gemini CLI, Antigravity). Install one and run this again."));
    } else {
        ui::done(&format!("Connected: {}.", done.join(", ")));
        println!("  {}", ui::dim("Each one uses `tpcloud brain mcp` and has a short block in its instruction file."));
        if done.contains(&"Claude Code") {
            println!("  {}", ui::dim("Claude Code loads the brain's overview at the start of every session (a SessionStart hook)."));
        }
        println!("  {}", ui::dim("Open a new session of your AI to start with it. `tpcloud brain doctor` checks it all."));
    }
    if copy {
        sync(None)?;
    }
    Ok(())
}

/// `tpcloud brain setup-agents`: the name `install` had before brain 2.
pub fn setup_agents(mirror: bool) -> Result<()> {
    install(mirror)
}

/// `tpcloud brain uninstall [--revoke]`: undoes `install` on this computer: the MCP entries, the
/// blocks in the instruction files and the hook go; with `--revoke`, this computer's access too.
pub fn uninstall(revoke: bool) -> Result<()> {
    for t in tools() {
        match t.name {
            "Claude Code" => {
                if which("claude").is_some() {
                    let _ = std::process::Command::new("claude").args(["mcp", "remove", "brain", "-s", "user"]).output();
                }
                remove_claude_hook(&t.dir.join("settings.json"))?;
            }
            "Codex" => {
                let file = t.dir.join("config.toml");
                if let Ok(old) = std::fs::read_to_string(&file) {
                    std::fs::write(&file, codex_without_brain(&old) + "\n")?;
                }
            }
            "Gemini CLI" | "Antigravity" => {
                let file = t.dir.join(if t.name == "Antigravity" { "mcp_config.json" } else { "settings.json" });
                if file.exists() {
                    let mut settings = read_json(&file);
                    if let Some(m) = settings["mcpServers"].as_object_mut() {
                        m.remove("brain");
                    }
                    write_json(&file, &settings)?;
                }
            }
            _ => {}
        }
        remove_block(&t.instructions)?;
    }
    ui::done("The AI tools here no longer use the brain.");
    if revoke {
        let mut cfg = load_config();
        if let Some(id) = cfg["grant"].as_str().map(str::to_string) {
            let (remote, _) = connect()?;
            remote.send("DELETE", &format!("/brain/api/grants/{id}"), None).map_err(brain_error)?;
            ui::done("This computer's brain access is revoked.");
        }
        if let Some(o) = cfg.as_object_mut() {
            o.remove("token");
            o.remove("grant");
        }
        save_config(&cfg)?;
    }
    Ok(())
}

/// `tpcloud brain doctor`: is every piece in place on this computer?
pub fn doctor() -> Result<()> {
    let mut ok = true;
    let mut line = |good: bool, text: &str, fix: &str| {
        if good {
            println!("  {} {text}", ui::green("✓"));
        } else {
            ok = false;
            println!("  {} {text}  {}", ui::warn_text("✗"), ui::dim(fix));
        }
    };
    let net = connect();
    line(net.is_ok(), "Signed in, and the network answers", &net.as_ref().err().map(|e| e.to_string()).unwrap_or_default());
    let remote = net.ok().map(|(r, _)| r);
    let cfg = load_config();
    let tools_count = remote.as_ref().and_then(|r| cfg["token"].as_str().and_then(|t| token_works_with(r, t)));
    line(tools_count.is_some(), &format!("This computer's brain access works{}", tools_count.map(|n| format!(" ({n} tools)")).unwrap_or_default()),
         "run `tpcloud brain install`");
    let exe = stable_exe().unwrap_or_default();
    for t in tools().into_iter().filter(|t| t.found) {
        let (mcp, hook) = match t.name {
            "Claude Code" => {
                let listed = which("claude").is_some_and(|_| {
                    std::process::Command::new("claude").args(["mcp", "get", "brain"]).output()
                        .is_ok_and(|o| o.status.success() && String::from_utf8_lossy(&o.stdout).contains("brain mcp"))
                });
                (listed, Some(has_claude_hook(&t.dir.join("settings.json"))))
            }
            "Codex" => (std::fs::read_to_string(t.dir.join("config.toml")).is_ok_and(|c| c.contains("[mcp_servers.brain]") && c.contains("\"brain\", \"mcp\"")), None),
            "Gemini CLI" => (read_json(&t.dir.join("settings.json"))["mcpServers"]["brain"]["args"] == json!(["brain", "mcp"]), None),
            "Antigravity" => (read_json(&t.dir.join("mcp_config.json"))["mcpServers"]["brain"]["args"] == json!(["brain", "mcp"]), None),
            _ => (false, None),
        };
        line(mcp, &format!("{}: MCP server `brain` → `{exe} brain mcp`", t.name), "run `tpcloud brain install`");
        line(has_block(&t.instructions), &format!("{}: block in {}", t.name, t.instructions.display()), "run `tpcloud brain install`");
        if let Some(h) = hook {
            line(h, &format!("{}: the overview loads at session start (hook)", t.name), "run `tpcloud brain install`");
        }
    }
    if let (Some(r), Some(token)) = (remote.as_ref(), cfg["token"].as_str()) {
        if let Ok(text) = mcp_call_with(r, token, "overview") {
            println!("  {}", ui::dim(&format!("The overview is about {} tokens.", text.len() / 4)));
        }
    }
    if ok {
        ui::done("Everything's in place.");
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blocks_are_ours_alone() {
        let mine = "# My notes\n\nKeep this.\n";
        let once = with_block(mine, "# Brain\n\nUse it.");
        assert!(once.starts_with(BLOCK_START) && once.ends_with(mine));
        let twice = with_block(&once, "# Brain\n\nUse it more.");
        assert_eq!(twice.matches(BLOCK_START).count(), 1);
        assert!(twice.contains("Use it more.") && !twice.contains("Use it.\n") && twice.ends_with(mine));
        assert_eq!(without_block(&twice), mine);
        // The old hand-written pointer is replaced whole.
        let old = "# Agent context\n\nMiguel's context lives in his brain: the `brain` MCP server.\n";
        assert!(with_block(old, "x").starts_with(BLOCK_START) && !with_block(old, "x").contains("Agent context"));
    }

    #[test]
    fn the_hook_is_added_once_and_removed_cleanly() {
        let dir = std::env::temp_dir().join(format!("tpcloud-brain-hook-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("settings.json");
        let theirs = json!({"model": "opus", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "echo hi"}]}]}});
        write_json(&file, &theirs).unwrap();
        set_claude_hook(&file, "/usr/local/bin/tpcloud").unwrap();
        set_claude_hook(&file, "/usr/local/bin/tpcloud").unwrap();
        let v = read_json(&file);
        assert_eq!(v["hooks"]["SessionStart"].as_array().unwrap().len(), 2);
        assert!(has_claude_hook(&file) && v["model"] == "opus");
        remove_claude_hook(&file).unwrap();
        assert_eq!(read_json(&file), theirs);
        std::fs::remove_dir_all(&dir).ok();
    }
}
