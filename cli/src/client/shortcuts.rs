//! Personal CLI shortcuts (`tpcloud 1`, `tpcloud dormir`, …): run a TPHome scene, adjust one or
//! more lights and blinds in parallel, or invoke any `tpcloud` subcommand with a single short key.
//! Stored locally beside `networks.json` (`shortcuts.json`, mode 0600) so looking up a key is
//! instant (<1 ms) and needs no server changes.

use super::net::Remote;
use crate::{home, ui};
use anyhow::{bail, Context, Result};
use serde_json::{json, Value};
use std::io::{IsTerminal, Write};
use std::path::PathBuf;

/// Built-in top-level `tpcloud` subcommands and flags that a shortcut key must never shadow.
const RESERVED: &[&str] = &[
    "status", "login", "logout", "networks", "whoami", "sessions", "brain", "host", "install",
    "update", "backup", "restore", "setup", "start", "stop", "restart", "logs", "module", "users",
    "storage", "delete", "uninstall", "sync", "home", "serve", "shortcuts", "shortcut", "help",
    "version", "machines", "machine",
];

#[derive(Clone, Debug, PartialEq)]
pub enum ShortcutAction {
    Scene { id: String, label: Option<String> },
    Light { id: String, op: String, label: Option<String> },
    Blind { id: String, op: String, value: Option<u8>, label: Option<String> },
    Command { args: Vec<String> },
}

#[derive(Clone, Debug, PartialEq)]
pub struct Shortcut {
    pub key: String,
    pub name: String,
    pub actions: Vec<ShortcutAction>,
}

impl ShortcutAction {
    pub fn is_home(&self) -> bool {
        matches!(self, Self::Scene { .. } | Self::Light { .. } | Self::Blind { .. })
    }

    pub fn summary(&self) -> String {
        match self {
            Self::Scene { id, label } => {
                let name = label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id);
                format!("scene {name}")
            }
            Self::Light { id, op, label } => {
                let who = label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id);
                format!("{who} {op}")
            }
            Self::Blind { id, op, value, label } => {
                let who = label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id);
                match (op.as_str(), value) {
                    ("set", Some(v)) => format!("{who} {v}%"),
                    _ => format!("{who} {op}"),
                }
            }
            Self::Command { args } => format!("tpcloud {}", args.join(" ")),
        }
    }

    fn to_json(&self) -> Value {
        match self {
            Self::Scene { id, label } => json!({ "kind": "scene", "id": id, "label": label }),
            Self::Light { id, op, label } => json!({ "kind": "light", "id": id, "op": op, "label": label }),
            Self::Blind { id, op, value, label } => json!({ "kind": "blind", "id": id, "op": op, "value": value, "label": label }),
            Self::Command { args } => json!({ "kind": "command", "args": args }),
        }
    }

    fn from_json(v: &Value) -> Option<Self> {
        let label = v["label"].as_str().map(str::to_string);
        match v["kind"].as_str()? {
            "scene" => {
                let id = v["id"].as_str().map(str::to_string).or_else(|| v["id"].as_i64().map(|n| n.to_string()))?;
                Some(Self::Scene { id, label })
            }
            "light" => Some(Self::Light {
                id: v["id"].as_str()?.to_string(),
                op: v["op"].as_str()?.to_string(),
                label,
            }),
            "blind" => Some(Self::Blind {
                id: v["id"].as_str()?.to_string(),
                op: v["op"].as_str()?.to_string(),
                value: v["value"].as_u64().and_then(|n| u8::try_from(n).ok()),
                label,
            }),
            "command" => {
                let args: Vec<String> = v["args"].as_array()?.iter().filter_map(|x| x.as_str().map(str::to_string)).collect();
                if args.is_empty() { None } else { Some(Self::Command { args }) }
            }
            _ => None,
        }
    }
}

impl Shortcut {
    pub fn summary(&self) -> String {
        self.actions.iter().map(ShortcutAction::summary).collect::<Vec<_>>().join(" · ")
    }

    fn to_json(&self) -> Value {
        json!({
            "key": self.key,
            "name": self.name,
            "actions": self.actions.iter().map(ShortcutAction::to_json).collect::<Vec<_>>(),
        })
    }

    fn from_json(v: &Value) -> Option<Self> {
        let key = v["key"].as_str()?.trim().to_string();
        if key.is_empty() {
            return None;
        }
        let name = v["name"].as_str().unwrap_or("").to_string();
        let actions: Vec<ShortcutAction> = v["actions"].as_array()?.iter().filter_map(ShortcutAction::from_json).collect();
        if actions.is_empty() {
            return None;
        }
        Some(Self { key, name, actions })
    }
}

pub fn is_reserved(key: &str) -> bool {
    let k = key.trim().to_ascii_lowercase();
    k.is_empty() || k.starts_with('-') || k.starts_with("__") || RESERVED.contains(&k.as_str())
}

pub fn validate_key(key: &str) -> Result<String> {
    let k = key.trim();
    if k.is_empty() {
        bail!("the shortcut key can't be empty");
    }
    if k.chars().any(char::is_whitespace) {
        bail!("shortcut keys can't contain spaces (e.g. `1`, `dormir`, `cine`)");
    }
    if is_reserved(k) {
        bail!("{k:?} is a built-in command name: pick a different key");
    }
    Ok(k.to_string())
}

fn file_path() -> PathBuf {
    super::config_dir().join("shortcuts.json")
}

fn load_from(path: &std::path::Path) -> Vec<Shortcut> {
    let v: Value = std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
    v["shortcuts"].as_array().into_iter().flatten().filter_map(Shortcut::from_json).collect()
}

fn save_to(path: &std::path::Path, list: &[Shortcut]) -> Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let body = serde_json::to_string_pretty(&json!({
        "shortcuts": list.iter().map(Shortcut::to_json).collect::<Vec<_>>(),
    }))?;
    let tmp = path.with_extension("tmp");
    let _ = std::fs::remove_file(&tmp);
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
    f.write_all(body.as_bytes())?;
    f.sync_all()?;
    drop(f);
    std::fs::rename(tmp, path)?;
    Ok(())
}

pub fn load() -> Vec<Shortcut> {
    load_from(&file_path())
}

pub fn save(list: &[Shortcut]) -> Result<()> {
    save_to(&file_path(), list)
}

pub fn find(key: &str) -> Option<Shortcut> {
    let q = key.trim();
    load().into_iter().find(|s| s.key.eq_ignore_ascii_case(q))
}

pub fn upsert(sc: Shortcut) -> Result<()> {
    validate_key(&sc.key)?;
    if sc.actions.is_empty() {
        bail!("a shortcut needs at least one action");
    }
    let mut list = load();
    if let Some(existing) = list.iter_mut().find(|s| s.key.eq_ignore_ascii_case(&sc.key)) {
        *existing = sc;
    } else {
        list.push(sc);
    }
    save(&list)
}

pub fn remove(key: &str) -> Result<bool> {
    let mut list = load();
    let before = list.len();
    list.retain(|s| !s.key.eq_ignore_ascii_case(key.trim()));
    if list.len() == before {
        return Ok(false);
    }
    save(&list)?;
    Ok(true)
}

/// Runs a shortcut's actions using an already-connected `Remote` (Home actions execute in parallel
/// for minimum latency; command actions run after). Returns a short summary per executed action.
pub fn run_with_remote(sc: &Shortcut, remote: Option<&Remote>) -> Result<Vec<String>> {
    let home_actions: Vec<&ShortcutAction> = sc.actions.iter().filter(|a| a.is_home()).collect();
    let cmd_actions: Vec<&ShortcutAction> = sc.actions.iter().filter(|a| !a.is_home()).collect();
    let mut notes: Vec<String> = Vec::new();

    if !home_actions.is_empty() {
        let remote = remote.context("not connected to a TPCloud network")?;
        // Resolve any non-numeric scene names once up front if needed.
        let needs_scene_lookup = home_actions.iter().any(|a| matches!(a, ShortcutAction::Scene { id, .. } if id.parse::<i64>().is_err()));
        let scene_list = if needs_scene_lookup {
            remote.get("/home/api/scenes")?.as_array().cloned().unwrap_or_default()
        } else {
            Vec::new()
        };

        let results: Vec<Result<String>> = std::thread::scope(|s| {
            let handles: Vec<_> = home_actions
                .iter()
                .map(|action| {
                    let r = remote.clone();
                    let scene_list = &scene_list;
                    s.spawn(move || exec_home_action(&r, action, scene_list))
                })
                .collect();
            handles
                .into_iter()
                .map(|h| h.join().unwrap_or_else(|_| Err(anyhow::anyhow!("shortcut action panicked"))))
                .collect()
        });

        let mut errors: Vec<String> = Vec::new();
        for res in results {
            match res {
                Ok(msg) => notes.push(msg),
                Err(e) => errors.push(format!("{e:#}")),
            }
        }
        if !errors.is_empty() {
            bail!("{}", errors.join("; "));
        }
    }

    for action in cmd_actions {
        if let ShortcutAction::Command { args } = action {
            if std::env::var_os("TPCLOUD_IN_SHORTCUT").is_some() {
                bail!("nested shortcut command blocked to prevent recursion");
            }
            let exe = std::env::current_exe()?;
            let status = std::process::Command::new(exe)
                .args(args)
                .env("TPCLOUD_IN_SHORTCUT", "1")
                .status()
                .with_context(|| format!("running `tpcloud {}`", args.join(" ")))?;
            if !status.success() {
                bail!("`tpcloud {}` exited with {status}", args.join(" "));
            }
            notes.push(format!("tpcloud {}", args.join(" ")));
        }
    }

    Ok(notes)
}

fn exec_home_action(remote: &Remote, action: &ShortcutAction, scenes: &[Value]) -> Result<String> {
    match action {
        ShortcutAction::Scene { id, label } => {
            let numeric_id = if let Ok(n) = id.parse::<i64>() {
                n
            } else {
                let q = id.to_ascii_lowercase();
                scenes
                    .iter()
                    .find(|s| s["name"].as_str().is_some_and(|n| n.to_ascii_lowercase() == q))
                    .or_else(|| scenes.iter().find(|s| s["name"].as_str().is_some_and(|n| n.to_ascii_lowercase().starts_with(&q))))
                    .and_then(|s| s["id"].as_i64())
                    .with_context(|| format!("scene {id:?} not found"))?
            };
            remote.send("POST", &format!("/home/api/scenes/{numeric_id}/run"), None)?;
            Ok(format!("scene {}", label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id)))
        }
        ShortcutAction::Light { id, op, label } => {
            let clean = home::parse_light_action(op)?;
            remote.send("POST", &format!("/home/api/commands/{}/{clean}", id.to_ascii_uppercase()), None)?;
            Ok(format!("{} {clean}", label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id)))
        }
        ShortcutAction::Blind { id, op, value, label } => {
            let path = match (op.as_str(), value) {
                ("set", Some(v)) => format!("set/{}", (*v).min(100)),
                ("up" | "down" | "stop", _) => op.clone(),
                _ => match home::parse_action(op)? {
                    home::Action::Up => "up".into(),
                    home::Action::Down => "down".into(),
                    home::Action::Stop => "stop".into(),
                    home::Action::Set(v) => format!("set/{v}"),
                },
            };
            remote.send("POST", &format!("/home/api/commands/{}/{path}", id.to_ascii_uppercase()), None)?;
            let shown = match (op.as_str(), value) {
                ("set", Some(v)) => format!("{v}%"),
                _ => op.clone(),
            };
            Ok(format!("{} {shown}", label.as_deref().filter(|s| !s.is_empty()).unwrap_or(id)))
        }
        ShortcutAction::Command { .. } => unreachable!(),
    }
}

/// Runs a shortcut from the terminal (`tpcloud <key>` or `tpcloud shortcuts run <key>`).
pub fn run_cli(sc: &Shortcut) -> Result<()> {
    let remote = if sc.actions.iter().any(ShortcutAction::is_home) {
        let (r, _) = super::connect()?;
        Some(r)
    } else {
        None
    };
    let notes = run_with_remote(sc, remote.as_ref())?;
    let title = if sc.name.is_empty() { sc.key.clone() } else { format!("{} ({})", sc.name, sc.key) };
    ui::done(&format!("{title}: {}", notes.join(" · ")));
    Ok(())
}

pub fn run_by_key_cli(key: &str) -> Result<()> {
    let Some(sc) = find(key) else {
        bail!("no shortcut called {key:?} (`tpcloud shortcuts` lists them)");
    };
    run_cli(&sc)
}

pub fn list_cli() -> Result<()> {
    let list = load();
    if list.is_empty() {
        println!("  No shortcuts yet. Create one with `tpcloud shortcuts add` or inside `tpcloud` → Shortcuts.");
        return Ok(());
    }
    let key_w = list.iter().map(|s| s.key.chars().count()).max().unwrap_or(2).max(2);
    let name_w = list.iter().map(|s| s.name.chars().count()).max().unwrap_or(0);
    for s in &list {
        if name_w > 0 {
            println!(
                "  {}  {:<name_w$}  {}",
                ui::accent(&format!("{:<key_w$}", s.key)),
                ui::bold(&s.name),
                ui::dim(&s.summary())
            );
        } else {
            println!("  {}  {}", ui::accent(&format!("{:<key_w$}", s.key)), ui::dim(&s.summary()));
        }
    }
    println!();
    println!("  {}", ui::dim("Run any shortcut directly: `tpcloud <key>`"));
    Ok(())
}

pub fn remove_cli(key: &str) -> Result<()> {
    if remove(key)? {
        ui::done(&format!("Shortcut {key} removed."));
        Ok(())
    } else {
        bail!("no shortcut called {key:?} (`tpcloud shortcuts` lists them)")
    }
}

/// Parses `L0502:off` or `L0502=toggle` into a `ShortcutAction::Light`.
pub fn parse_light_spec(spec: &str) -> Result<ShortcutAction> {
    let (id, op) = spec
        .split_once(':')
        .or_else(|| spec.split_once('='))
        .with_context(|| format!("expected `<id>:<on|off|toggle>`, got {spec:?}"))?;
    let id = id.trim().to_ascii_uppercase();
    if id.is_empty() {
        bail!("missing light id in {spec:?}");
    }
    let clean = home::parse_light_action(op.trim())?;
    Ok(ShortcutAction::Light { id, op: clean.to_string(), label: None })
}

/// Parses `B0301:50` or `B0301:down` into a `ShortcutAction::Blind`.
pub fn parse_blind_spec(spec: &str) -> Result<ShortcutAction> {
    let (id, act) = spec
        .split_once(':')
        .or_else(|| spec.split_once('='))
        .with_context(|| format!("expected `<id>:<up|down|stop|0-100>`, got {spec:?}"))?;
    let id = id.trim().to_ascii_uppercase();
    if id.is_empty() {
        bail!("missing blind id in {spec:?}");
    }
    let (op, value) = match home::parse_action(act.trim())? {
        home::Action::Up => ("up".to_string(), None),
        home::Action::Down => ("down".to_string(), None),
        home::Action::Stop => ("stop".to_string(), None),
        home::Action::Set(v) => ("set".to_string(), Some(v)),
    };
    Ok(ShortcutAction::Blind { id, op, value, label: None })
}

/// `tpcloud shortcuts add [key] [--name …] [--scene …] [--light ID:OP] [--blind ID:ACT] [--cmd "…"]`
/// When no action flags are given on a TTY, opens a guided wizard listing real scenes, lights and blinds.
pub fn add_cli(
    key: Option<String>,
    name: Option<String>,
    scenes: Vec<String>,
    lights: Vec<String>,
    blinds: Vec<String>,
    cmds: Vec<String>,
) -> Result<()> {
    let has_flags = !scenes.is_empty() || !lights.is_empty() || !blinds.is_empty() || !cmds.is_empty();
    if has_flags {
        let key = validate_key(&key.context("give a shortcut key, e.g. `tpcloud shortcuts add 1 --scene 3`")?)?;
        let mut actions = Vec::new();
        for s in scenes {
            let s = s.trim().to_string();
            if !s.is_empty() {
                actions.push(ShortcutAction::Scene { id: s, label: None });
            }
        }
        for l in lights {
            actions.push(parse_light_spec(&l)?);
        }
        for b in blinds {
            actions.push(parse_blind_spec(&b)?);
        }
        for c in cmds {
            let args: Vec<String> = c.split_whitespace().map(str::to_string).collect();
            if args.is_empty() {
                bail!("empty --cmd");
            }
            actions.push(ShortcutAction::Command { args });
        }
        let sc = Shortcut { key: key.clone(), name: name.unwrap_or_default(), actions };
        let summary = sc.summary();
        upsert(sc)?;
        ui::done(&format!("Shortcut `{key}` saved ({summary}). Run it with `tpcloud {key}`."));
        return Ok(());
    }

    if !std::io::stdin().is_terminal() {
        bail!("pass at least one action flag (--scene, --light, --blind, --cmd) when not in a terminal");
    }

    println!();
    println!("  {}", ui::bold("New shortcut"));
    println!();
    let key = loop {
        let raw = match &key {
            Some(k) => k.clone(),
            None => prompt_line("  Key (e.g. 1, dormir)", "")?,
        };
        match validate_key(&raw) {
            Ok(k) => break k,
            Err(e) => {
                ui::warn(&format!("{e:#}"));
                if key.is_some() {
                    bail!("{e:#}");
                }
            }
        }
    };
    let name = match name {
        Some(n) => n,
        None => prompt_line("  Label (optional)", "")?,
    };

    // Fetch live scenes, lights and blinds in parallel if connected to a network with Home.
    let (live_scenes, live_lights, live_blinds) = fetch_home_catalog();

    let mut actions: Vec<ShortcutAction> = Vec::new();
    loop {
        println!();
        if !actions.is_empty() {
            println!("  {} {}", ui::dim("Steps so far:"), actions.iter().map(ShortcutAction::summary).collect::<Vec<_>>().join(" · "));
            println!();
        }
        println!("  {}", ui::bold("Add an action:"));
        println!("    {}  Scene {}", ui::accent("1"), ui::dim(&format!("({} available)", live_scenes.len())));
        println!("    {}  Light {}", ui::accent("2"), ui::dim(&format!("({} available)", live_lights.len())));
        println!("    {}  Blind {}", ui::accent("3"), ui::dim(&format!("({} available)", live_blinds.len())));
        println!("    {}  TPCloud command {}", ui::accent("4"), ui::dim("(e.g. sync now)"));
        if !actions.is_empty() {
            println!("    {}  {}", ui::green("5"), ui::bold("Save shortcut"));
        }
        println!();
        let max_choice = if actions.is_empty() { 4 } else { 5 };
        let pick = ui::key("  Choose", max_choice, if actions.is_empty() { 0 } else { 4 })?;
        match pick {
            0 => {
                if live_scenes.is_empty() {
                    let id = prompt_line("  Scene id or name", "")?;
                    if !id.is_empty() {
                        actions.push(ShortcutAction::Scene { id, label: None });
                    }
                } else {
                    for (i, s) in live_scenes.iter().enumerate() {
                        println!("    {}  {}", ui::accent(&(i + 1).to_string()), s["name"].as_str().unwrap_or("?"));
                    }
                    let idx_s = prompt_line("  Scene number", "1")?;
                    if let Ok(idx) = idx_s.parse::<usize>() {
                        if let Some(s) = idx.checked_sub(1).and_then(|i| live_scenes.get(i)) {
                            let id = s["id"].as_i64().map(|n| n.to_string()).unwrap_or_default();
                            let label = s["name"].as_str().map(str::to_string);
                            if !id.is_empty() {
                                actions.push(ShortcutAction::Scene { id, label });
                            }
                        }
                    }
                }
            }
            1 => {
                let (id, label) = if live_lights.is_empty() {
                    (prompt_line("  Light id (e.g. L0502)", "")?.to_ascii_uppercase(), None)
                } else {
                    for (i, l) in live_lights.iter().enumerate() {
                        println!("    {}  {:<6} {}", ui::accent(&(i + 1).to_string()), l["id"].as_str().unwrap_or(""), l["name"].as_str().unwrap_or("?"));
                    }
                    let idx_s = prompt_line("  Light number", "1")?;
                    match idx_s.parse::<usize>().ok().and_then(|i| i.checked_sub(1)).and_then(|i| live_lights.get(i)) {
                        Some(l) => (l["id"].as_str().unwrap_or("").to_string(), l["name"].as_str().map(str::to_string)),
                        None => continue,
                    }
                };
                if id.is_empty() {
                    continue;
                }
                let op_raw = prompt_line("  Action (on / off / toggle)", "toggle")?;
                match home::parse_light_action(&op_raw) {
                    Ok(op) => actions.push(ShortcutAction::Light { id, op: op.to_string(), label }),
                    Err(e) => ui::warn(&format!("{e:#}")),
                }
            }
            2 => {
                let (id, label) = if live_blinds.is_empty() {
                    (prompt_line("  Blind id (e.g. B0301)", "")?.to_ascii_uppercase(), None)
                } else {
                    for (i, b) in live_blinds.iter().enumerate() {
                        println!("    {}  {:<6} {}", ui::accent(&(i + 1).to_string()), b["id"].as_str().unwrap_or(""), b["name"].as_str().unwrap_or("?"));
                    }
                    let idx_s = prompt_line("  Blind number", "1")?;
                    match idx_s.parse::<usize>().ok().and_then(|i| i.checked_sub(1)).and_then(|i| live_blinds.get(i)) {
                        Some(b) => (b["id"].as_str().unwrap_or("").to_string(), b["name"].as_str().map(str::to_string)),
                        None => continue,
                    }
                };
                if id.is_empty() {
                    continue;
                }
                let act_raw = prompt_line("  Action (up / down / stop / 0-100)", "down")?;
                match home::parse_action(&act_raw) {
                    Ok(home::Action::Up) => actions.push(ShortcutAction::Blind { id, op: "up".into(), value: None, label }),
                    Ok(home::Action::Down) => actions.push(ShortcutAction::Blind { id, op: "down".into(), value: None, label }),
                    Ok(home::Action::Stop) => actions.push(ShortcutAction::Blind { id, op: "stop".into(), value: None, label }),
                    Ok(home::Action::Set(v)) => actions.push(ShortcutAction::Blind { id, op: "set".into(), value: Some(v), label }),
                    Err(e) => ui::warn(&format!("{e:#}")),
                }
            }
            3 => {
                let raw = prompt_line("  Command after `tpcloud` (e.g. sync now)", "")?;
                let args: Vec<String> = raw.split_whitespace().map(str::to_string).collect();
                if !args.is_empty() {
                    actions.push(ShortcutAction::Command { args });
                }
            }
            _ => break,
        }
    }

    let sc = Shortcut { key: key.clone(), name, actions };
    let summary = sc.summary();
    upsert(sc)?;
    println!();
    ui::done(&format!("Shortcut `{key}` saved ({summary}). Run it with `tpcloud {key}`."));
    Ok(())
}

fn fetch_home_catalog() -> (Vec<Value>, Vec<Value>, Vec<Value>) {
    let Ok((remote, _)) = super::connect() else { return (vec![], vec![], vec![]) };
    std::thread::scope(|s| {
        let r1 = remote.clone();
        let r2 = remote.clone();
        let r3 = remote;
        let t1 = s.spawn(move || r1.get("/home/api/scenes").ok().and_then(|v| v.as_array().cloned()).unwrap_or_default());
        let t2 = s.spawn(move || r2.get("/home/api/devices/lights").ok().and_then(|v| v.as_array().cloned()).unwrap_or_default());
        let t3 = s.spawn(move || r3.get("/home/api/devices/blinds").ok().and_then(|v| v.as_array().cloned()).unwrap_or_default());
        (t1.join().unwrap_or_default(), t2.join().unwrap_or_default(), t3.join().unwrap_or_default())
    })
}

fn prompt_line(question: &str, default: &str) -> Result<String> {
    if default.is_empty() {
        print!("{question}: ");
    } else {
        print!("{question} {}: ", ui::dim(&format!("[{default}]")));
    }
    std::io::stdout().flush()?;
    let mut line = String::new();
    if std::io::stdin().read_line(&mut line)? == 0 {
        bail!("cancelled");
    }
    let trimmed = line.trim();
    Ok(if trimmed.is_empty() { default.to_string() } else { trimmed.to_string() })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reserved_keys_rejected() {
        assert!(validate_key("1").is_ok());
        assert!(validate_key("dormir").is_ok());
        assert!(validate_key("status").is_err());
        assert!(validate_key("Login").is_err());
        assert!(validate_key("shortcuts").is_err());
        assert!(validate_key("-h").is_err());
        assert!(validate_key("two words").is_err());
        assert!(validate_key("").is_err());
    }

    #[test]
    fn specs_parse() {
        assert_eq!(
            parse_light_spec("l0502:off").unwrap(),
            ShortcutAction::Light { id: "L0502".into(), op: "off".into(), label: None }
        );
        assert_eq!(
            parse_blind_spec("b0301:50").unwrap(),
            ShortcutAction::Blind { id: "B0301".into(), op: "set".into(), value: Some(50), label: None }
        );
        assert_eq!(
            parse_blind_spec("B0301=down").unwrap(),
            ShortcutAction::Blind { id: "B0301".into(), op: "down".into(), value: None, label: None }
        );
        assert!(parse_light_spec("L0502:invalid").is_err());
        assert!(parse_blind_spec("B0301:150").is_err());
    }

    #[test]
    fn round_trip_storage() {
        let dir = std::env::temp_dir().join(format!("tpcloud-shortcuts-test-{}", std::process::id()));
        let file = dir.join("shortcuts.json");
        let list = vec![Shortcut {
            key: "1".into(),
            name: "Dormir".into(),
            actions: vec![
                ShortcutAction::Scene { id: "3".into(), label: Some("Buenas noches".into()) },
                ShortcutAction::Light { id: "L0501".into(), op: "off".into(), label: Some("Despacho".into()) },
                ShortcutAction::Blind { id: "B0301".into(), op: "set".into(), value: Some(0), label: Some("Ventana".into()) },
                ShortcutAction::Command { args: vec!["sync".into(), "now".into()] },
            ],
        }];
        save_to(&file, &list).unwrap();
        let loaded = load_from(&file);
        assert_eq!(loaded, list);
        assert_eq!(loaded[0].summary(), "scene Buenas noches · Despacho off · Ventana 0% · tpcloud sync now");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
