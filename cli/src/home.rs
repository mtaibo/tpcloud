//! `tphome`: the house from the terminal. On the server itself it talks to home-api on its local
//! port (whoever runs commands there owns the server, so no session); anywhere else, to the
//! network you're signed in to (`tpcloud login`), with your session.

use crate::ui;
use anyhow::{bail, Context, Result};
use clap::{Parser, Subcommand};
use serde_json::Value;
use std::io::{IsTerminal, Write};
use std::path::{Path, PathBuf};

#[derive(Parser)]
#[command(name = "tphome", version, about = "Control the house's blinds, lights and scenes from the terminal.", styles = crate::help::styles())]
#[command(after_help = "Examples:\n  tphome                                  every blind and its state\n  tphome lights                           every light and its state\n  tphome --blind B0301 up                 raise it (also: down, stop, 0–100)\n  tphome --light L0502 toggle             toggle it (also: on, off)\n  tphome scenes                           every scene\n  tphome scene \"Buenas noches\"            run a scene (by id or name)\n  tphome firmware upload fw.uf2           interactive firmware upload wizard\n  tphome firmware ota lights              update every light switch, a few at a time")]
pub struct HomeCli {
    /// The blind to act on (e.g. B0301); alone, shows its state.
    #[arg(short, long, value_name = "ID", conflicts_with = "light")]
    blind: Option<String>,

    /// The light to act on (e.g. L0502); alone, shows its state.
    #[arg(short, long, value_name = "ID", conflicts_with = "blind")]
    light: Option<String>,

    /// What to do: for a blind (up, down, stop, 0–100) or a light (on, off, toggle).
    #[arg(value_name = "ACTION")]
    action: Option<String>,

    #[command(subcommand)]
    command: Option<HomeCommand>,
}

#[derive(Subcommand)]
enum HomeCommand {
    /// Every blind, with its position and whether it's connected.
    Blinds,
    /// Control or inspect one blind: `tphome blind B0301 [up|down|stop|0-100]`.
    Blind {
        id: String,
        action: Option<String>,
    },
    /// Every light, with its on/off state and whether it's connected.
    Lights,
    /// Control or inspect one light: `tphome light L0502 [on|off|toggle]`.
    Light {
        id: String,
        action: Option<String>,
    },
    /// Every scene.
    Scenes,
    /// Run a scene by id or name: `tphome scene <id|name>`.
    Scene {
        which: String,
    },
    /// Ask every switch to say it's there (marks the ones that answer as connected).
    Ping,
    /// List, upload, activate and flash switch firmwares (admins).
    Firmware {
        #[command(subcommand)]
        action: Option<FirmwareCommand>,
    },
}

#[derive(Subcommand)]
enum FirmwareCommand {
    /// List uploaded firmwares.
    List,
    /// Upload a .uf2 or .bin firmware (interactive when run without --version).
    Upload {
        /// Path to the .uf2 (lights) or .bin (blinds) binary.
        file: PathBuf,
        /// Firmware version in major.minor.patch format (e.g. 2.0.4). Omit for interactive prompts.
        #[arg(short = 'v', long)]
        version: Option<String>,
        /// Friendly name (defaults to Lights or Blinds).
        #[arg(short = 'n', long)]
        name: Option<String>,
        /// Target group: lights or blinds (auto-detected from extension).
        #[arg(short = 't', long)]
        target: Option<String>,
        /// Hardware chip: BK7231N or ESP8266 (auto-detected from extension).
        #[arg(short = 'c', long)]
        chip: Option<String>,
        /// Release notes or changelog.
        #[arg(long)]
        notes: Option<String>,
        /// Comma-separated list of features/characteristics (e.g. "1G/2G, UDP+BLE, zero-cross").
        #[arg(short = 'f', long)]
        features: Option<String>,
        /// Ask for metadata interactively even when --version is given.
        #[arg(short = 'i', long)]
        interactive: bool,
        /// Upload without marking it as the active firmware for its target.
        #[arg(long)]
        no_activate: bool,
        /// Keep an existing row with the same target and version instead of replacing it.
        #[arg(long)]
        no_replace: bool,
    },
    /// Mark a firmware ID as active for its target.
    Activate {
        id: i64,
    },
    /// Update switches over the air with the active firmware, a few at a time.
    #[command(after_help = "Examples:\n  tphome firmware ota lights              every light switch not on the active version\n  tphome firmware ota blinds --dry-run    what would be updated, without touching anything\n  tphome firmware ota lights -v 2.1.2     only if the active lights firmware is 2.1.2\n  tphome firmware ota S0501 S0302         just these switches (a light id like L0502 means its switch)\n  tphome firmware ota status              progress of the running update\n  tphome firmware ota cancel              stop queueing more switches")]
    Ota {
        /// lights, blinds, all, device ids (S0501, B0101, L0502), or status / cancel.
        #[arg(required = true, value_name = "WHAT")]
        targets: Vec<String>,
        /// Only go ahead if the active firmware is this version (a version among WHAT works too).
        #[arg(short = 'v', long)]
        version: Option<String>,
        /// Also update switches that already run that version.
        #[arg(long)]
        force: bool,
        /// Also send it to switches marked offline.
        #[arg(long)]
        offline: bool,
        /// Show the plan without updating anything.
        #[arg(short = 'n', long)]
        dry_run: bool,
        /// Switches downloading at the same time.
        #[arg(short = 'j', long, default_value_t = 2)]
        concurrency: u32,
        /// Seconds to wait for each switch to come back on the new version.
        #[arg(long, default_value_t = 180)]
        timeout: u32,
        /// Start it and return instead of following its progress.
        #[arg(short = 'd', long)]
        detach: bool,
    },
}

pub fn run(args: impl IntoIterator<Item = String>) -> Result<()> {
    let cli: HomeCli = crate::help::parse(args);
    let api = Api::connect()?;
    match (cli.blind, cli.light, cli.action, cli.command) {
        (Some(id), _, Some(action), _) => blind_action(&api, &id, &action),
        (Some(id), _, None, _) => show_blind(&api, &id),
        (_, Some(id), Some(action), _) => light_action(&api, &id, &action),
        (_, Some(id), None, _) => show_light(&api, &id),
        (None, None, _, Some(HomeCommand::Blind { id, action: Some(a) })) => blind_action(&api, &id, &a),
        (None, None, _, Some(HomeCommand::Blind { id, action: None })) => show_blind(&api, &id),
        (None, None, _, Some(HomeCommand::Lights)) => list_lights(&api),
        (None, None, _, Some(HomeCommand::Light { id, action: Some(a) })) => light_action(&api, &id, &a),
        (None, None, _, Some(HomeCommand::Light { id, action: None })) => show_light(&api, &id),
        (None, None, _, Some(HomeCommand::Scenes)) => list_scenes(&api),
        (None, None, _, Some(HomeCommand::Scene { which })) => scene_action(&api, &which),
        (None, None, _, Some(HomeCommand::Ping)) => ping_all(&api),
        (None, None, _, Some(HomeCommand::Firmware { action })) => run_firmware(&api, action),
        (None, None, Some(other), None) => bail!("unexpected argument {other:?}: use `--blind <id> <action>`, `--light <id> <action>` or `tphome --help`"),
        _ => list_blinds(&api),
    }
}

pub enum Api {
    /// home-api on this server.
    #[cfg_attr(not(feature = "host"), allow(dead_code))]
    Local(String),
    /// The network signed in to, its home-api under /home/api.
    Remote(crate::client::net::Remote),
}

impl Api {
    pub fn connect() -> Result<Self> {
        #[cfg(feature = "host")]
        if crate::paths::env_file().exists() && !crate::client::signed_in() {
            if !crate::install::home_enabled() {
                bail!("Home is off on this server: turn it on with `sudo tpcloud module enable home`");
            }
            return Ok(Api::Local(format!("http://127.0.0.1:{}", crate::services::HOME_PORT)));
        }
        let (remote, _) = crate::client::connect()?;
        let modules = if let Some(m) = remote.card["modules"].as_array() {
            m.clone()
        } else {
            remote.get("/auth/passkey/me")?["modules"].as_array().cloned().unwrap_or_default()
        };
        if !modules.iter().any(|x| x == "home") {
            bail!("Home isn't on in this network");
        }
        Ok(Api::Remote(remote))
    }

    fn get(&self, path: &str) -> Result<Value> {
        let base = match self {
            Api::Remote(r) => return r.get(&format!("/home/api{path}")).map_err(friendly),
            Api::Local(base) => base,
        };
        let body = ureq::get(&format!("{base}{path}"))
            .timeout(std::time::Duration::from_secs(5))
            .call()
            .map_err(api_error)?
            .into_string()?;
        Ok(serde_json::from_str(&body)?)
    }

    fn post(&self, path: &str) -> Result<()> {
        let base = match self {
            Api::Remote(r) => return r.send("POST", &format!("/home/api{path}"), None).map(|_| ()).map_err(friendly),
            Api::Local(base) => base,
        };
        ureq::post(&format!("{base}{path}"))
            .timeout(std::time::Duration::from_secs(5))
            .call()
            .map_err(api_error)?;
        Ok(())
    }

    /// A JSON request to an admin route: those need a session, so only through `tpcloud login`.
    fn send_json(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value> {
        match self {
            Api::Remote(r) => r.send(method, &format!("/home/api{path}"), body).map_err(friendly),
            Api::Local(_) => bail!("firmware admin actions require signing in with `tpcloud login` first"),
        }
    }

    fn post_multipart(&self, path: &str, fields: &[(&str, &str)], file_field: &str, file: &std::path::Path) -> Result<Value> {
        match self {
            Api::Remote(r) => r.post_multipart(&format!("/home/api{path}"), fields, file_field, file).map_err(friendly),
            Api::Local(_) => bail!("firmware admin actions require signing in with `tpcloud login` first"),
        }
    }
}

fn api_error(err: ureq::Error) -> anyhow::Error {
    match err {
        ureq::Error::Status(code, resp) => {
            let detail = resp
                .into_string()
                .ok()
                .and_then(|b| serde_json::from_str::<Value>(&b).ok())
                .and_then(|v| v["detail"].as_str().map(str::to_string))
                .unwrap_or_default();
            match code {
                404 => anyhow::anyhow!("there's no device with that id{}", suffix(&detail)),
                423 | 409 => anyhow::anyhow!("it's locked{}", suffix(&detail)),
                _ => anyhow::anyhow!("home-api answered {code}{}", suffix(&detail)),
            }
        }
        ureq::Error::Transport(_) => anyhow::anyhow!("home-api isn't answering (is TPCloud running? `tpcloud status`)"),
    }
}

/// The network's answers in tphome's words.
fn friendly(err: anyhow::Error) -> anyhow::Error {
    let text = err.to_string();
    if text.contains("404") || text.to_lowercase().contains("not found") {
        anyhow::anyhow!("there's no device with that id")
    } else if text.contains("423") || text.contains("409") || text.to_lowercase().contains("lock") {
        anyhow::anyhow!("it's locked ({text})")
    } else {
        err
    }
}

fn suffix(detail: &str) -> String {
    if detail.is_empty() { String::new() } else { format!(" ({detail})") }
}

pub enum Action {
    Up,
    Down,
    Stop,
    Set(u8),
}

pub fn parse_action(text: &str) -> Result<Action> {
    match text.to_ascii_lowercase().as_str() {
        "up" | "open" | "subir" => Ok(Action::Up),
        "down" | "close" | "bajar" => Ok(Action::Down),
        "stop" | "parar" => Ok(Action::Stop),
        other => match other.trim_end_matches('%').parse::<u8>() {
            Ok(n) if n <= 100 => Ok(Action::Set(n)),
            _ => bail!("{text:?} isn't an action: use up, down, stop or a position from 0 to 100"),
        },
    }
}

pub fn blinds(api: &Api) -> Result<Vec<Value>> {
    Ok(api.get("/devices/blinds")?.as_array().cloned().unwrap_or_default())
}

fn find_blind(api: &Api, id: &str) -> Result<Value> {
    let id = id.to_ascii_uppercase();
    blinds(api)?
        .into_iter()
        .find(|b| b["id"].as_str() == Some(id.as_str()))
        .with_context(|| format!("there's no blind {id} (`tphome` lists them)"))
}

pub fn blind_action(api: &Api, id: &str, action: &str) -> Result<()> {
    let (name, said) = send(api, id, parse_action(action)?)?;
    ui::done(&format!("{name} ({}): {said}", id.to_ascii_uppercase()));
    Ok(())
}

/// Sends an action to a blind; returns its name and what it's doing, for a message.
pub fn send(api: &Api, id: &str, action: Action) -> Result<(String, String)> {
    let blind = find_blind(api, id)?;
    let id = blind["id"].as_str().unwrap_or_default().to_string();
    let name = blind["name"].as_str().unwrap_or(&id).to_string();
    if blind["locked"].as_bool() == Some(true) {
        bail!("{name} ({id}) is locked: unlock it from Home first");
    }

    let (path, said) = match action {
        Action::Up => ("up".to_string(), "raising".to_string()),
        Action::Down => ("down".to_string(), "lowering".to_string()),
        Action::Stop => ("stop".to_string(), "stopped".to_string()),
        Action::Set(n) => (format!("set/{n}"), format!("moving to {n} % open")),
    };
    api.post(&format!("/commands/{id}/{path}"))?;
    Ok((name, said))
}

fn show_blind(api: &Api, id: &str) -> Result<()> {
    let blind = find_blind(api, id)?;
    print_blinds(&[blind]);
    Ok(())
}

fn list_blinds(api: &Api) -> Result<()> {
    let list = blinds(api)?;
    if list.is_empty() {
        println!("No blinds set up yet.");
        return Ok(());
    }
    print_blinds(&list);
    Ok(())
}

fn print_blinds(list: &[Value]) {
    let width = list.iter().map(|b| b["name"].as_str().unwrap_or("").chars().count()).max().unwrap_or(4).max(4);
    for b in list {
        let id = b["id"].as_str().unwrap_or("?");
        let name = b["name"].as_str().unwrap_or(id);
        let online = b["connection"]["online"].as_bool() == Some(true);
        let position = match b["state"]["position"].as_i64() {
            Some(p) => format!("{p:>3} %"),
            None => "  —  ".into(),
        };
        let motion = match b["state"]["motor_state"].as_i64() {
            Some(1) => " waiting",
            Some(2) => " moving",
            Some(3) => " stopping",
            _ => "",
        };
        let lock = if b["locked"].as_bool() == Some(true) { " · locked" } else { "" };
        println!(
            "  {} {id:<6} {name:<width$}  {position}{motion}{lock}",
            if online { ui::green("●") } else { ui::dim("○") },
        );
    }
}

pub fn parse_light_action(text: &str) -> Result<&'static str> {
    match text.to_ascii_lowercase().as_str() {
        "on" | "encender" | "1" => Ok("on"),
        "off" | "apagar" | "0" => Ok("off"),
        "toggle" | "alternar" | "t" => Ok("toggle"),
        _ => bail!("{text:?} isn't a light action: use on, off or toggle"),
    }
}

pub fn lights(api: &Api) -> Result<Vec<Value>> {
    Ok(api.get("/devices/lights")?.as_array().cloned().unwrap_or_default())
}

pub fn scenes(api: &Api) -> Result<Vec<Value>> {
    Ok(api.get("/scenes")?.as_array().cloned().unwrap_or_default())
}

fn find_light(api: &Api, id: &str) -> Result<Value> {
    let q = id.to_ascii_lowercase();
    lights(api)?
        .into_iter()
        .find(|l| {
            l["id"].as_str().is_some_and(|s| s.eq_ignore_ascii_case(id))
                || l["name"].as_str().is_some_and(|n| n.to_ascii_lowercase() == q)
        })
        .with_context(|| format!("there's no light {id} (`tphome lights` lists them)"))
}

pub fn send_light(api: &Api, id: &str, op: &str) -> Result<(String, String)> {
    let light = find_light(api, id)?;
    let id = light["id"].as_str().unwrap_or_default().to_string();
    let name = light["name"].as_str().unwrap_or(&id).to_string();
    api.post(&format!("/commands/{id}/{op}"))?;
    let said = match op {
        "on" => "turned on",
        "off" => "turned off",
        _ => "toggled",
    };
    Ok((name, said.to_string()))
}

fn light_action(api: &Api, id: &str, action: &str) -> Result<()> {
    let op = parse_light_action(action)?;
    let (name, said) = send_light(api, id, op)?;
    ui::done(&format!("{name}: {said}"));
    Ok(())
}

fn show_light(api: &Api, id: &str) -> Result<()> {
    let light = find_light(api, id)?;
    print_lights(&[light]);
    Ok(())
}

fn list_lights(api: &Api) -> Result<()> {
    let list = lights(api)?;
    if list.is_empty() {
        println!("No lights set up yet.");
        return Ok(());
    }
    print_lights(&list);
    Ok(())
}

fn print_lights(list: &[Value]) {
    let width = list.iter().map(|l| l["name"].as_str().unwrap_or("").chars().count()).max().unwrap_or(4).max(4);
    for l in list {
        let id = l["id"].as_str().unwrap_or("?");
        let name = l["name"].as_str().unwrap_or(id);
        let online = l["connection"]["online"].as_bool() == Some(true);
        let state = match l["state"]["on"].as_bool() {
            Some(true) => ui::green("on "),
            Some(false) => ui::dim("off"),
            None => ui::dim("—  "),
        };
        let lock = if l["locked"].as_bool() == Some(true) { " · locked" } else { "" };
        println!(
            "  {} {id:<6} {name:<width$}  {state}{lock}",
            if online { ui::green("●") } else { ui::dim("○") },
        );
    }
}

fn list_scenes(api: &Api) -> Result<()> {
    let list = scenes(api)?;
    if list.is_empty() {
        println!("No scenes set up yet.");
        return Ok(());
    }
    let width = list.iter().map(|s| s["name"].as_str().unwrap_or("").chars().count()).max().unwrap_or(4).max(4);
    for s in &list {
        let id = s["id"].as_i64().map(|n| n.to_string()).unwrap_or_else(|| "?".into());
        let name = s["name"].as_str().unwrap_or("?");
        let count = s["actions"].as_array().map(|a| a.len()).unwrap_or(0);
        println!("  {} {id:<4} {name:<width$}  {}", ui::accent("✦"), ui::dim(&format!("{count} {}", if count == 1 { "action" } else { "actions" })));
    }
    Ok(())
}

pub fn run_scene(api: &Api, which: &str) -> Result<String> {
    let list = scenes(api)?;
    let q = which.trim().to_ascii_lowercase();
    let scene = list
        .iter()
        .find(|s| {
            s["id"].as_i64().is_some_and(|n| n.to_string() == q)
                || s["name"].as_str().is_some_and(|n| n.to_ascii_lowercase() == q)
        })
        .or_else(|| {
            list.iter().find(|s| {
                s["name"].as_str().is_some_and(|n| n.to_ascii_lowercase().starts_with(&q))
            })
        })
        .cloned()
        .with_context(|| format!("there's no scene {which:?} (`tphome scenes` lists them)"))?;
    let id = scene["id"].as_i64().context("scene has no id")?;
    let name = scene["name"].as_str().unwrap_or("scene").to_string();
    api.post(&format!("/scenes/{id}/run"))?;
    Ok(name)
}

fn scene_action(api: &Api, which: &str) -> Result<()> {
    let name = run_scene(api, which)?;
    ui::done(&format!("Scene «{name}» ran."));
    Ok(())
}

fn ping_all(api: &Api) -> Result<()> {
    let list = blinds(api)?;
    for b in &list {
        if let Some(id) = b["id"].as_str() {
            if b["connection"].is_object() {
                api.post(&format!("/commands/{id}/ping"))?;
            }
        }
    }
    std::thread::sleep(std::time::Duration::from_millis(1500));
    list_blinds(api)
}

fn valid_version(v: &str) -> bool {
    let parts: Vec<&str> = v.trim().trim_start_matches(['v', 'V']).split('.').collect();
    parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.parse::<u8>().is_ok())
}

fn normalize_version(v: &str) -> String {
    v.trim().trim_start_matches(['v', 'V']).to_string()
}

fn detect_version_from_name(path: &Path) -> Option<String> {
    let name = path.file_name()?.to_string_lossy();
    let bytes = name.as_bytes();
    for start in 0..bytes.len() {
        if !bytes[start].is_ascii_digit() {
            continue;
        }
        if start > 0 && bytes[start - 1].is_ascii_digit() {
            continue;
        }
        let rest = &name[start..];
        let mut end = 0;
        for b in rest.bytes() {
            if b.is_ascii_digit() || b == b'.' {
                end += 1;
            } else {
                break;
            }
        }
        let candidate = rest[..end].trim_end_matches('.');
        if valid_version(candidate) {
            return Some(candidate.to_string());
        }
    }
    None
}

fn ask_line(label: &str, default: Option<&str>) -> Result<String> {
    match default {
        Some(d) if !d.is_empty() => print!("  {label} {}: ", ui::dim(&format!("[{d}]"))),
        _ => print!("  {label}: "),
    }
    std::io::stdout().flush()?;
    let mut line = String::new();
    if std::io::stdin().read_line(&mut line)? == 0 {
        bail!("cancelled");
    }
    let trimmed = line.trim();
    if trimmed.is_empty() {
        Ok(default.unwrap_or("").to_string())
    } else {
        Ok(trimmed.to_string())
    }
}

fn run_firmware(api: &Api, action: Option<FirmwareCommand>) -> Result<()> {
    match action.unwrap_or(FirmwareCommand::List) {
        FirmwareCommand::List => list_firmwares(api),
        FirmwareCommand::Upload { file, version, name, target, chip, notes, features, interactive, no_activate, no_replace } => {
            if !file.is_file() {
                bail!("file not found: {}", file.display());
            }
            let is_uf2 = file.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("uf2"));
            let is_bin = file.extension().and_then(|e| e.to_str()).is_some_and(|e| e.eq_ignore_ascii_case("bin"));
            if !is_uf2 && !is_bin {
                bail!("only .uf2 (lights) or .bin (blinds) files are supported");
            }

            let prompt_mode = interactive || version.is_none();
            if prompt_mode && !std::io::stdin().is_terminal() {
                bail!("missing --version (e.g. -v 2.0.4)");
            }

            let (final_version, final_name, final_target, final_chip, final_features, final_notes, activate_now) = if prompt_mode {
                let size_kb = file.metadata().map(|m| (m.len() + 1023) / 1024).unwrap_or(0);
                let fname = file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
                println!();
                ui::step(&format!("Upload {} {}", ui::bold(&fname), ui::dim(&format!("({size_kb} KiB)"))));
                println!();

                let chosen_target = match target {
                    Some(t) => t,
                    None => {
                        println!("  {} Lights {}", ui::accent("1"), ui::dim("(.uf2 · BK7231N)"));
                        println!("  {} Blinds {}", ui::accent("2"), ui::dim("(.bin · ESP8266)"));
                        let idx = ui::key("  Target", 2, if is_uf2 { 0 } else { 1 })?;
                        if idx == 0 { "lights".to_string() } else { "blinds".to_string() }
                    }
                };
                let target_is_lights = chosen_target.eq_ignore_ascii_case("lights");

                let suggested_ver = version.or_else(|| detect_version_from_name(&file));
                let chosen_version = loop {
                    let answer = ask_line("Version (x.y.z)", suggested_ver.as_deref())?;
                    if valid_version(&answer) {
                        break normalize_version(&answer);
                    }
                    ui::warn("Enter a version as major.minor.patch (e.g. 2.0.4)");
                };

                let default_name = if target_is_lights { "Lights" } else { "Blinds" };
                let chosen_name = match name {
                    Some(n) => n,
                    None => ask_line("Name", Some(default_name))?,
                };

                let default_chip = if target_is_lights || is_uf2 { "BK7231N" } else { "ESP8266" };
                let chosen_chip = match chip {
                    Some(c) => c,
                    None => ask_line("Chip", Some(default_chip))?,
                };

                let chosen_features = match features {
                    Some(f) => f,
                    None => ask_line("Features (comma-separated, optional)", None)?,
                };

                let chosen_notes = match notes {
                    Some(n) => n,
                    None => ask_line("Notes (optional)", None)?,
                };

                let chosen_activate = if no_activate {
                    false
                } else {
                    println!();
                    println!("  {} Yes, mark as active", ui::accent("1"));
                    println!("  {} No, keep inactive", ui::accent("2"));
                    ui::key("  Activate now", 2, 0)? == 0
                };

                println!();
                println!(
                    "  {}  {} v{} {}",
                    ui::dim("Summary:"),
                    ui::bold(&chosen_name),
                    chosen_version,
                    ui::dim(&format!("({chosen_target} · {chosen_chip}{})", if chosen_activate { " · active" } else { "" })),
                );
                if !chosen_features.is_empty() {
                    println!("  {} {}", ui::dim("Features:"), chosen_features);
                }
                if !chosen_notes.is_empty() {
                    println!("  {}    {}", ui::dim("Notes:"), chosen_notes);
                }
                println!();
                println!("  {} Upload   {} Cancel", ui::accent("1"), ui::accent("2"));
                if ui::key("  Continue", 2, 0)? != 0 {
                    println!("  Cancelled.");
                    return Ok(());
                }
                println!();

                (
                    chosen_version,
                    Some(chosen_name),
                    Some(chosen_target),
                    Some(chosen_chip),
                    if chosen_features.is_empty() { None } else { Some(chosen_features) },
                    if chosen_notes.is_empty() { None } else { Some(chosen_notes) },
                    chosen_activate,
                )
            } else {
                let v = version.unwrap();
                if !valid_version(&v) {
                    bail!("invalid version {v:?}: expected major.minor.patch (e.g. 2.0.4)");
                }
                (normalize_version(&v), name, target, chip, features, notes, !no_activate)
            };

            let activate_str = if activate_now { "true" } else { "false" };
            let replace_str = if no_replace { "false" } else { "true" };
            let mut fields: Vec<(&str, &str)> = vec![
                ("version", &final_version),
                ("activate", activate_str),
                ("replace", replace_str),
            ];
            if let Some(v) = final_name.as_deref() { fields.push(("name", v)); }
            if let Some(v) = final_target.as_deref() { fields.push(("target", v)); }
            if let Some(v) = final_chip.as_deref() { fields.push(("chip", v)); }
            if let Some(v) = final_notes.as_deref() { fields.push(("notes", v)); }
            if let Some(v) = final_features.as_deref() { fields.push(("features", v)); }

            let res = api.post_multipart("/firmware/publish", &fields, "file", &file)?;
            let id = res["id"].as_i64().unwrap_or(0);
            let fw_name = res["name"].as_str().unwrap_or("Firmware");
            let fw_ver = res["version"].as_str().unwrap_or(&final_version);
            let fw_target = res["target"].as_str().unwrap_or("?");
            let fw_chip = res["chip"].as_str().unwrap_or("?");
            let active = res["active"].as_bool() == Some(true);
            let replaced = res["replaced"].as_bool() == Some(true);
            ui::done(&format!(
                "{} {fw_name} v{fw_ver} (#{id} · {fw_target} · {fw_chip}{})",
                if replaced { "Updated" } else { "Uploaded" },
                if active { " · active" } else { "" },
            ));
            Ok(())
        }
        FirmwareCommand::Activate { id } => {
            api.post(&format!("/firmware/{id}/activate"))?;
            ui::done(&format!("Firmware #{id} is now active"));
            Ok(())
        }
        FirmwareCommand::Ota { targets, version, force, offline, dry_run, concurrency, timeout, detach } => {
            bulk_ota(api, targets, version, force, offline, dry_run, concurrency, timeout, detach)
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn bulk_ota(
    api: &Api,
    targets: Vec<String>,
    version: Option<String>,
    force: bool,
    offline: bool,
    dry_run: bool,
    concurrency: u32,
    timeout: u32,
    detach: bool,
) -> Result<()> {
    let words: Vec<String> = targets.iter().map(|t| t.trim().to_ascii_lowercase()).collect();
    match words.as_slice() {
        [w] if w == "status" => {
            let job = api.send_json("GET", "/admin/ota", None)?;
            if job["state"] == "idle" {
                println!("No OTA update has run since home-api started.");
                return Ok(());
            }
            print_ota_plan(&job);
            return if job["state"] == "running" && !detach { follow_ota(api, job) } else { print_ota_summary(&job) };
        }
        [w] if w == "cancel" => {
            api.send_json("DELETE", "/admin/ota", None)?;
            ui::done("Cancelled: no more switches will be sent the update (the ones downloading finish on their own)");
            return Ok(());
        }
        _ => {}
    }

    let mut version = version;
    let mut target: Option<String> = None;
    let mut ids: Vec<String> = Vec::new();
    for w in &words {
        if valid_version(w) {
            if version.as_deref().is_some_and(|v| normalize_version(v) != normalize_version(w)) {
                bail!("two different versions given");
            }
            version = Some(w.clone());
        } else if matches!(w.as_str(), "lights" | "light" | "luces" | "blinds" | "blind" | "persianas" | "all" | "todo") {
            if target.is_some() {
                bail!("give one of lights, blinds or all");
            }
            target = Some(match w.as_str() {
                "lights" | "light" | "luces" => "lights",
                "blinds" | "blind" | "persianas" => "blinds",
                _ => "all",
            }.to_string());
        } else {
            ids.push(w.to_ascii_uppercase());
        }
    }
    if target.is_some() && !ids.is_empty() {
        bail!("give either a kind (lights, blinds, all) or device ids, not both");
    }
    if let Some(v) = &version {
        if !valid_version(v) {
            bail!("invalid version {v:?}: expected major.minor.patch (e.g. 2.1.2)");
        }
    }

    let body = serde_json::json!({
        "target": target,
        "ids": if ids.is_empty() { Value::Null } else { serde_json::json!(ids) },
        "version": version.as_deref().map(normalize_version),
        "force": force,
        "include_offline": offline,
        "concurrency": concurrency,
        "timeout": timeout,
        "dry_run": dry_run,
    });
    let job = api.send_json("POST", "/admin/ota", Some(body))?;
    print_ota_plan(&job);
    match job["state"].as_str() {
        Some("dry_run") => {
            let n = count_status(&job, "queued");
            println!();
            println!("  {}", ui::dim(&format!("Dry run: {n} switch(es) would be updated. Run it again without --dry-run to go ahead.")));
            Ok(())
        }
        Some("nothing_to_do") => {
            println!();
            ui::done("Nothing to update: every switch is up to date, offline or skipped");
            Ok(())
        }
        _ if detach => {
            println!();
            ui::done("Update started on the server; follow it with `tphome firmware ota status`");
            Ok(())
        }
        _ => follow_ota(api, job),
    }
}

fn count_status(job: &Value, status: &str) -> usize {
    job["devices"].as_array().map_or(0, |d| d.iter().filter(|x| x["status"] == status).count())
}

fn ota_line(d: &Value) -> String {
    let id = d["id"].as_str().unwrap_or("?");
    let from = d["from"].as_str().unwrap_or("?");
    let to = d["to"].as_str().unwrap_or("?");
    let status = d["status"].as_str().unwrap_or("?");
    let detail = d["detail"].as_str().filter(|s| !s.is_empty()).map(|s| format!(" · {s}")).unwrap_or_default();
    let mark = match status {
        "updated" => ui::green("●"),
        "failed" => ui::warn_dot(),
        "updating" => ui::accent("↻"),
        "queued" => ui::dim("○"),
        _ => ui::dim("–"),
    };
    let text = format!("{id:<6} {from:>7} → {to:<7} {status}{detail}");
    let text = if matches!(status, "skipped" | "cancelled") { ui::dim(&text) } else { text };
    format!("  {mark} {text}")
}

fn print_ota_plan(job: &Value) {
    for d in job["devices"].as_array().into_iter().flatten() {
        println!("{}", ota_line(d));
    }
}

fn follow_ota(api: &Api, mut job: Value) -> Result<()> {
    println!();
    println!("  {}", ui::dim("Following the update (Ctrl-C stops watching, not the update)…"));
    let mut seen: std::collections::HashMap<String, String> = job["devices"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|d| (d["id"].as_str().unwrap_or("").to_string(), d["status"].as_str().unwrap_or("").to_string()))
        .collect();
    loop {
        std::thread::sleep(std::time::Duration::from_secs(2));
        job = api.send_json("GET", "/admin/ota", None)?;
        for d in job["devices"].as_array().into_iter().flatten() {
            let id = d["id"].as_str().unwrap_or("").to_string();
            let status = d["status"].as_str().unwrap_or("").to_string();
            if seen.get(&id) != Some(&status) {
                println!("{}", ota_line(d));
                seen.insert(id, status);
            }
        }
        if !matches!(job["state"].as_str(), Some("running") | Some("cancelling")) {
            break;
        }
    }
    print_ota_summary(&job)
}

fn print_ota_summary(job: &Value) -> Result<()> {
    let updated = count_status(job, "updated");
    let failed = count_status(job, "failed");
    let skipped = count_status(job, "skipped");
    println!();
    let line = format!("{updated} updated, {failed} failed, {skipped} skipped");
    match job["state"].as_str() {
        Some("cancelled") => ui::warn(&format!("Update cancelled: {line}")),
        Some("running") | Some("cancelling") => println!("  {}", ui::dim(&format!("Still running: {line}"))),
        _ if failed > 0 => ui::warn(&format!("Update finished: {line}")),
        _ => ui::done(&format!("Update finished: {line}")),
    }
    Ok(())
}

fn list_firmwares(api: &Api) -> Result<()> {
    let list = api.get("/firmware/list")?.as_array().cloned().unwrap_or_default();
    if list.is_empty() {
        println!("No firmwares uploaded yet.");
        return Ok(());
    }
    for fw in &list {
        let id = fw["id"].as_i64().unwrap_or(0);
        let name = fw["name"].as_str().unwrap_or("?");
        let ver = fw["version"].as_str().unwrap_or("?");
        let chip = fw["chip"].as_str().unwrap_or("?");
        let target = fw["target"].as_str().unwrap_or("?");
        let active = fw["active"].as_bool() == Some(true);
        let mark = if active { ui::green("●") } else { ui::dim("○") };
        println!("  {mark} #{id:<3} {name} v{ver}  ({target} · {chip})");
        if let Some(feats) = fw["features"].as_array() {
            let tags: Vec<&str> = feats.iter().filter_map(|x| x.as_str()).collect();
            if !tags.is_empty() {
                println!("        {}", ui::dim(&tags.join(" · ")));
            }
        }
        if let Some(notes) = fw["notes"].as_str().filter(|s| !s.is_empty()) {
            println!("        {}", ui::dim(notes));
        }
    }
    Ok(())
}
