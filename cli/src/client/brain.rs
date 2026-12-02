//! `tpcloud brain`: the second brain from the command line, until its panel arrives. Connect an
//! AI (a grant and its token, with the line that adds it to Claude Code, Codex or Gemini), see
//! and revoke what's connected, and bring an old history in.

use super::{connect, net::Remote};
use crate::ui;
use anyhow::{bail, Result};
use serde_json::{json, Value};
use std::path::Path;

pub struct Connect {
    pub name: String,
    pub allow: Vec<String>,
    pub deny: Vec<String>,
    pub write: String,
    pub private: bool,
    pub system: bool,
    pub kind: String,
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
                if g["system"] == true { " · may edit _system" } else { "" },
                last
            ))
        );
    }
    Ok(())
}

pub fn connect_ai(c: Connect) -> Result<()> {
    if !["none", "append", "propose", "write"].contains(&c.write.as_str()) {
        bail!("--write is none, append, propose or write");
    }
    let (remote, n) = connect()?;
    // By default: projects, topics and university, so «save progress» works on any of them; never
    // `me/` (the owner's own notes) unless asked.
    let allow = if c.allow.is_empty() { ["projects/**", "topics/**", "udc/**"].map(String::from).to_vec() } else { c.allow };
    let g = remote
        .send(
            "POST",
            "/brain/api/grants",
            Some(json!({
                "name": c.name, "kind": c.kind, "allow": allow, "deny": c.deny, "write": c.write,
                "ceiling": if c.private { "private" } else { "normal" }, "system": c.system,
            })),
        )
        .map_err(brain_error)?;
    let token = g["token"].as_str().unwrap_or_default();
    let url = format!("{}/brain/mcp", public_base(&remote, &n));
    println!();
    ui::done(&format!("{} is connected to your brain.", c.name));
    println!("  {}", ui::dim(&format!("Branches: {} · writes: {} · grant {}", allow.join(", "), c.write, g["id"].as_str().unwrap_or(""))));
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
    println!("  {}", ui::dim("Apps like claude.ai or ChatGPT connect with a sign-in instead of a token: that comes in the next phase."));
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
        .or_else(|| std::process::Command::new("hostname").output().ok().map(|o| String::from_utf8_lossy(&o.stdout).trim().to_string()))
        .unwrap_or_else(|| "this computer".into())
}

fn which(cmd: &str) -> bool {
    std::env::var_os("PATH").is_some_and(|paths| std::env::split_paths(&paths).any(|p| p.join(cmd).is_file()))
}

/// Writes an instruction file, keeping a copy of what was there if it wasn't ours.
fn write_instructions(file: &Path, text: &str) -> Result<()> {
    if let Ok(old) = std::fs::read_to_string(file) {
        if old == text {
            return Ok(());
        }
        if !old.contains("lives in his brain") && !old.contains("their brain") && !old.contains("# Agent context") {
            std::fs::write(file.with_extension("md.before-brain"), old)?;
        }
    }
    std::fs::create_dir_all(file.parent().unwrap())?;
    std::fs::write(file, text)?;
    Ok(())
}

/// `tpcloud brain setup-agents`: gives this computer its own brain access and connects every AI
/// tool found here to it (through `tpcloud brain mcp`, so no tool keeps a token), writes each
/// one's instruction file, and turns the local copy on.
pub fn setup_agents(mirror: bool) -> Result<()> {
    let (remote, _) = connect()?;
    let mut cfg = load_config();
    let host = hostname();
    // This computer's grant: reused while it works, made again otherwise.
    let usable = cfg["token"].as_str().is_some_and(|t| {
        let mut r = connect().map(|(r, _)| r).ok();
        if let Some(r) = r.as_mut() {
            r.token = Some(t.to_string());
            r.mcp_post("/brain/mcp", r#"{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}"#).is_ok()
        } else {
            false
        }
    });
    if !usable {
        let g = remote
            .send("POST", "/brain/api/grants", Some(json!({
                "name": format!("AI tools ({host})"), "kind": "local", "allow": ["**"], "write": "write",
            })))
            .map_err(brain_error)?;
        cfg["token"] = g["token"].clone();
        cfg["grant"] = g["id"].clone();
        save_config(&cfg)?;
        ui::done(&format!("This computer has its own brain access: «AI tools ({host})», every branch, writes (not _system, never secret)."));
    } else {
        ui::done("This computer's brain access still works: kept.");
    }
    let instructions = remote.get_text("/brain/api/agent-instructions").map_err(brain_error)?;
    let exe = std::env::current_exe()?.canonicalize()?.display().to_string();
    let h = home();
    let mut done = vec![];

    if which("claude") || h.join(".claude").exists() {
        if which("claude") {
            let _ = std::process::Command::new("claude").args(["mcp", "remove", "brain", "-s", "user"]).output();
            let ok = std::process::Command::new("claude")
                .args(["mcp", "add", "--scope", "user", "brain", "--", &exe, "brain", "mcp"])
                .output()
                .is_ok_and(|o| o.status.success());
            if !ok {
                ui::warn("Couldn't add the MCP to Claude Code: run `claude mcp add --scope user brain -- tpcloud brain mcp` yourself.");
            }
        }
        write_instructions(&h.join(".claude/CLAUDE.md"), &instructions)?;
        done.push("Claude Code");
    }
    if which("codex") || h.join(".codex").exists() {
        let file = h.join(".codex/config.toml");
        let old = std::fs::read_to_string(&file).unwrap_or_default();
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
        let block = format!("\n[mcp_servers.brain]\ncommand = {exe:?}\nargs = [\"brain\", \"mcp\"]\n");
        std::fs::create_dir_all(file.parent().unwrap())?;
        std::fs::write(&file, kept.trim_end().to_string() + "\n" + &block)?;
        write_instructions(&h.join(".codex/AGENTS.md"), &instructions)?;
        done.push("Codex");
    }
    if which("gemini") || h.join(".gemini").exists() {
        let file = h.join(".gemini/settings.json");
        let mut settings: Value = std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_else(|| json!({}));
        if !settings.is_object() {
            settings = json!({});
        }
        if !settings["mcpServers"].is_object() {
            settings["mcpServers"] = json!({});
        }
        settings["mcpServers"]["brain"] = json!({"command": exe, "args": ["brain", "mcp"]});
        std::fs::create_dir_all(file.parent().unwrap())?;
        std::fs::write(&file, serde_json::to_string_pretty(&settings)?)?;
        write_instructions(&h.join(".gemini/GEMINI.md"), &instructions)?;
        done.push("Gemini CLI");
    }
    if done.is_empty() {
        println!("  {}", ui::dim("No AI tool found here (Claude Code, Codex, Gemini CLI). Install one and run this again."));
    } else {
        ui::done(&format!("Connected to the brain: {}. Each one reads its instructions and uses `tpcloud brain mcp`.", done.join(", ")));
    }
    if mirror {
        sync(None)?;
    }
    Ok(())
}
