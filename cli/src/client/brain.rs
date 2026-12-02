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
