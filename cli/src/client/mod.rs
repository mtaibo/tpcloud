//! `tpcloud` as a client of a TPCloud network, from any computer: sign in, see who you are, and
//! (admins) run the network: accounts, sessions, updating the host. The networks and their
//! sessions live in the same file as the Linux app's (~/.config/tpcloud/networks.json; on a Mac
//! ~/Library/Application Support/tpcloud/), so signing in once is signing in for both.

#[cfg(target_os = "linux")]
pub mod drive;
pub mod brain;
pub mod checkouts;
pub mod machines;
pub mod net;
pub mod releases;
pub mod shortcuts;
pub mod sync;
mod tui;

use crate::ui;
use anyhow::{bail, Context, Result};
use net::Remote;
use serde_json::{json, Value};
use std::io::Write;
use std::path::PathBuf;

// ── The saved networks ──

fn config_file() -> PathBuf {
    if let Some(group) = app_group_dir() {
        return group.join("tpcloud/networks.json");
    }
    let home = std::env::var_os("HOME").map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."));
    config_file_in(&home, std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from))
}

/// The Mac app's shared folder (its App Group), when this is the command inside TPCloud.app: the
/// sandbox gives the command a home of its own, and the app's group folder is where it can keep
/// sign-ins that outlast it and the app can read.
fn app_group_dir() -> Option<PathBuf> {
    if !cfg!(target_os = "macos") || std::env::var_os("APP_SANDBOX_CONTAINER_ID").is_none() {
        return None;
    }
    let pw = unsafe { libc::getpwuid(libc::getuid()) };
    if pw.is_null() {
        return None;
    }
    let home = unsafe { std::ffi::CStr::from_ptr((*pw).pw_dir) }.to_string_lossy().into_owned();
    Some(PathBuf::from(home).join("Library/Group Containers/G3YVULBVD2.com.migueltaibo.tpcloud"))
}

/// The command inside the Mac app (TPCloud.app/Contents/Helpers/tpcloud): the App Store updates
/// and removes it with the app.
pub fn inside_mac_app() -> bool {
    cfg!(target_os = "macos")
        && std::env::current_exe().ok().and_then(|p| p.canonicalize().ok()).is_some_and(|p| p.to_string_lossy().contains(".app/Contents/"))
}

fn config_file_in(home: &std::path::Path, xdg: Option<PathBuf>) -> PathBuf {
    let dir = if cfg!(target_os = "macos") {
        home.join("Library/Application Support")
    } else {
        xdg.unwrap_or_else(|| home.join(".config"))
    };
    dir.join("tpcloud/networks.json")
}

/// The folder with this computer's sign-ins (and the synced folders' settings).
pub fn config_dir() -> PathBuf {
    config_file().parent().map(PathBuf::from).unwrap_or_else(|| PathBuf::from("."))
}

/// Signed in to a network by its id, at the fastest address that answers.
pub fn connect_network(id: &str) -> Result<(Remote, Value)> {
    let Some(n) = Store::load().find(id) else { bail!("this computer isn't signed in to that network any more: `tpcloud login`") };
    connect_to(n)
}

struct Store(Value);

impl Store {
    fn load() -> Store {
        let v = std::fs::read_to_string(config_file()).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_else(|| json!({}));
        Store(v)
    }

    fn load_from(path: &std::path::Path) -> Store {
        Store(std::fs::read_to_string(path).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_else(|| json!({})))
    }

    fn save(&self) -> Result<()> {
        use std::os::unix::fs::OpenOptionsExt;
        let path = config_file();
        std::fs::create_dir_all(path.parent().unwrap())?;
        let tmp = path.with_extension("tmp");
        let _ = std::fs::remove_file(&tmp);
        let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(&tmp)?;
        f.write_all(serde_json::to_string_pretty(&self.0)?.as_bytes())?;
        f.sync_all()?;
        drop(f);
        std::fs::rename(tmp, path)?;
        Ok(())
    }

    fn networks(&self) -> Vec<Value> {
        self.0["networks"].as_array().cloned().unwrap_or_default()
    }

    fn current_id(&self) -> Option<String> {
        self.0["current"].as_str().map(str::to_string)
    }

    fn current(&self) -> Option<Value> {
        let id = self.current_id()?;
        self.networks().into_iter().find(|n| n["id"].as_str() == Some(&id))
    }

    fn put(&mut self, network: Value) {
        let id = network["id"].as_str().unwrap_or("").to_string();
        let mut list = self.networks();
        match list.iter_mut().find(|n| n["id"].as_str() == Some(&id)) {
            Some(n) => {
                for (k, v) in network.as_object().unwrap() {
                    n[k] = v.clone();
                }
            }
            None => list.push(network),
        }
        self.0["networks"] = Value::Array(list);
        self.0["current"] = json!(id);
    }

    /// A network by id, or by (the start of) its name.
    fn find(&self, which: &str) -> Option<Value> {
        let w = which.to_lowercase();
        self.networks()
            .into_iter()
            .find(|n| n["id"].as_str() == Some(which) || n["name"].as_str().is_some_and(|name| name.to_lowercase().starts_with(&w)))
    }
}

fn anchor_of(n: &Value) -> Option<Vec<u8>> {
    n["anchor"].as_str().and_then(net::base64_decode)
}

fn local_hosts(n: &Value) -> Vec<String> {
    n["addresses"].as_array().into_iter().flatten().filter(|a| a["kind"] == "local").filter_map(|a| a["url"].as_str()).map(net::host_of).collect()
}

/// The network's addresses with priority rank (0 = local, 1 = tailscale, 2 = public / last used),
/// deduplicated keeping the highest priority per URL.
fn candidates_ranked(n: &Value) -> Vec<(u8, String)> {
    let rank = |k: &str| match k {
        "local" => 0u8,
        "tailscale" => 1u8,
        _ => 2u8,
    };
    let mut list: Vec<(u8, String)> = n["addresses"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|a| Some((rank(a["kind"].as_str().unwrap_or("")), a["url"].as_str()?.to_string())))
        .collect();
    list.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
    let mut out: Vec<(u8, String)> = Vec::new();
    for (r, u) in list {
        if !out.iter().any(|(_, existing)| existing == &u) {
            out.push((r, u));
        }
    }
    if let Some(last) = n["last_address"].as_str() {
        if !last.is_empty() && !out.iter().any(|(_, existing)| existing == last) {
            out.push((2, last.to_string()));
        }
    }
    out
}

/// The network's addresses, home's first, then Tailscale's, then public ones (and the last used).
fn candidates(n: &Value) -> Vec<String> {
    candidates_ranked(n).into_iter().map(|(_, u)| u).collect()
}

/// Signed in to the network in use, at the fastest address that answers.
pub fn connect() -> Result<(Remote, Value)> {
    let store = Store::load();
    let Some(n) = store.current() else { bail!("not signed in to any network: `tpcloud login`") };
    connect_to(n)
}

fn connect_to(n: Value) -> Result<(Remote, Value)> {
    if n["token"].as_str().is_none() {
        bail!("signed out of {}: `tpcloud login`", n["name"].as_str().unwrap_or("it"));
    }
    let ranked = candidates_ranked(&n);
    if ranked.is_empty() {
        bail!("{} has no saved addresses: `tpcloud login`", n["name"].as_str().unwrap_or("the network"));
    }
    let token = n["token"].as_str().map(str::to_string);
    let anchor = anchor_of(&n);
    let hosts = local_hosts(&n);
    let id = n["id"].as_str().unwrap_or("").to_string();

    // Race every address in parallel in detached threads so an unreachable `.local` name
    // (whose OS mDNS lookup blocks for 5 s on macOS) never stalls the public fallback.
    let (tx, rx) = std::sync::mpsc::channel::<(u8, Option<Remote>)>();
    let mut pending_by_rank = [0usize; 3];
    for (rank, url) in &ranked {
        pending_by_rank[(*rank as usize).min(2)] += 1;
        let tx = tx.clone();
        let rank = *rank;
        let url = url.clone();
        let anchor = anchor.clone();
        let hosts = hosts.clone();
        let token = token.clone();
        let id = id.clone();
        std::thread::spawn(move || {
            let mut remote = Remote::new(&url, anchor.as_deref(), &hosts, token);
            let res = remote.probe_card(&id).map(|card| {
                remote.card = card;
                remote
            });
            let _ = tx.send((rank, res));
        });
    }
    drop(tx);

    // If a lower-priority address (e.g. public) answers first while a higher-priority one
    // (local / tailscale) is still in flight, give the higher-priority one up to 350 ms total
    // from start to win — plenty for LAN mDNS+TLS, zero noticeable delay away from home.
    const PREFER_WINDOW: std::time::Duration = std::time::Duration::from_millis(350);
    const OVERALL_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(8);
    let started = std::time::Instant::now();
    let mut remaining = ranked.len();
    let mut best: Option<(u8, Remote)> = None;
    let mut grace_deadline: Option<std::time::Instant> = None;

    let has_better_pending = |pending: &[usize; 3], rank: u8| -> bool {
        (0..rank as usize).any(|r| pending[r] > 0)
    };

    while remaining > 0 {
        if let Some((best_rank, _)) = &best {
            if *best_rank == 0 || !has_better_pending(&pending_by_rank, *best_rank) {
                break;
            }
        }
        let wait = match grace_deadline {
            Some(dl) => match dl.checked_duration_since(std::time::Instant::now()) {
                Some(d) => d,
                None => break,
            },
            None => match (started + OVERALL_TIMEOUT).checked_duration_since(std::time::Instant::now()) {
                Some(d) => d,
                None => break,
            },
        };
        match rx.recv_timeout(wait) {
            Ok((rank, found)) => {
                remaining -= 1;
                let idx = (rank as usize).min(2);
                pending_by_rank[idx] = pending_by_rank[idx].saturating_sub(1);
                if let Some(remote) = found {
                    if best.as_ref().is_none_or(|(b, _)| rank < *b) {
                        best = Some((rank, remote));
                    }
                    if rank == 0 {
                        break;
                    }
                    if grace_deadline.is_none() {
                        grace_deadline = Some(started + PREFER_WINDOW);
                    }
                }
            }
            Err(_) => break,
        }
    }

    if let Some((rank, remote)) = best {
        // Away from home (or if local CA rotated), refresh local addresses/CA in the background at
        // most once an hour without blocking the command.
        if rank > 0 && !hosts.is_empty() && !hosts.contains(&net::host_of(&remote.base)) {
            let n_bg = n.clone();
            let url_bg = remote.base.clone();
            std::thread::spawn(move || {
                let _ = relearn_home(&n_bg, &url_bg);
            });
        }
        return Ok((remote, n));
    }
    bail!("none of {}'s addresses answer right now", n["name"].as_str().unwrap_or("the network's"))
}

/// Home didn't answer but an address with a public certificate did: maybe the host renewed its
/// authority or renamed its local name (the card at sign-in is what was saved). The card read
/// there is the host's own word, so its addresses and authority replace the saved ones. At most
/// once an hour per network (away from home, home never answers).
fn relearn_home(n: &Value, public: &str) -> Option<Value> {
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).ok()?.as_secs();
    if n["home_checked"].as_u64().is_some_and(|t| now.saturating_sub(t) < 3600) {
        return None;
    }
    let id = n["id"].as_str()?.to_string();
    let mut store = Store::load();
    let current = store.current_id();
    let (card, anchor) = match net::relearn(public) {
        Ok(found) if found.0.id == id => found,
        _ => {
            store.put(json!({ "id": id, "home_checked": now }));
            store.0["current"] = json!(current);
            let _ = store.save();
            return None;
        }
    };
    let saved_anchor = anchor_of(n).map(|d| net::fingerprint(&d));
    let new_anchor = anchor.as_ref().map(|d| net::fingerprint(d));
    let addresses: Vec<Value> = card.addresses.iter().map(|(url, kind)| json!({ "url": url, "kind": kind })).collect();
    let changed = saved_anchor != new_anchor || n["addresses"] != json!(addresses);
    let mut update = json!({ "id": id, "home_checked": now });
    if changed {
        update["addresses"] = json!(addresses);
        update["anchor"] = json!(anchor.map(|d| net::base64_encode(&d)));
    }
    store.put(update);
    // `put` makes it the network in use: keep whichever was.
    store.0["current"] = json!(current);
    let _ = store.save();
    if !changed {
        return None;
    }
    store.networks().into_iter().find(|x| x["id"].as_str() == Some(&id))
}

/// `tpcloud` alone, signed in: the network in a terminal app.
pub fn open() -> Result<()> {
    let (remote, n) = connect()?;
    tui::run(remote, n)
}

/// Whether this computer is signed in to a network (for choosing local or remote commands).
pub fn signed_in() -> bool {
    Store::load().current().is_some_and(|n| n["token"].is_string())
}

// ── Signing in ──

fn read_line(question: &str, default: &str) -> Result<String> {
    if default.is_empty() {
        print!("{question}: ");
    } else {
        print!("{question} {}: ", ui::dim(&format!("[{default}]")));
    }
    std::io::stdout().flush()?;
    let mut line = String::new();
    if std::io::stdin().read_line(&mut line)? == 0 {
        bail!("no answer");
    }
    let line = line.trim().to_string();
    Ok(if line.is_empty() { default.to_string() } else { line })
}

/// TPCloud networks announcing themselves here (Bonjour): (name, address).
fn discover() -> Vec<(String, String)> {
    let Ok(daemon) = mdns_sd::ServiceDaemon::new() else { return vec![] };
    let Ok(rx) = daemon.browse("_tpcloud._tcp.local.") else { return vec![] };
    let mut found: Vec<(String, String)> = Vec::new();
    let until = std::time::Instant::now() + std::time::Duration::from_millis(2500);
    while let Some(left) = until.checked_duration_since(std::time::Instant::now()) {
        let Ok(event) = rx.recv_timeout(left) else { break };
        if let mdns_sd::ServiceEvent::ServiceResolved(info) = event {
            let host = info.get_properties().get_property_val_str("host").map(str::to_string).unwrap_or_else(|| info.get_hostname().trim_end_matches('.').to_string());
            let name = info.get_fullname().split("._tpcloud").next().unwrap_or("").replace("\\032", " ");
            net::remember_local(&host, info.get_addresses().iter().map(|ip| ip.to_ip_addr()).filter(|ip| ip.is_ipv4()).collect());
            let item = (name, format!("https://{host}"));
            if !found.contains(&item) {
                found.push(item);
            }
        }
    }
    let _ = daemon.shutdown();
    found
}

/// A QR code drawn with half blocks, two rows of modules per line.
fn print_qr(text: &str) {
    let Ok(code) = qrcode::QrCode::new(text.as_bytes()) else { return };
    let width = code.width();
    let colors = code.to_colors();
    let dark = |x: isize, y: isize| x >= 0 && y >= 0 && (x as usize) < width && (y as usize) < width && colors[y as usize * width + x as usize] == qrcode::Color::Dark;
    let quiet = 2isize;
    let mut y = -quiet;
    while y < width as isize + quiet {
        let mut line = String::from("  ");
        for x in -quiet..width as isize + quiet {
            // Light modules drawn, dark ones left as the terminal's background: reads on dark themes.
            line.push(match (dark(x, y), dark(x, y + 1)) {
                (false, false) => '█',
                (false, true) => '▀',
                (true, false) => '▄',
                (true, true) => ' ',
            });
        }
        println!("{line}");
        y += 2;
    }
}

fn open_in_browser(url: &str) {
    if std::env::var_os("TPCLOUD_NO_BROWSER").is_some() {
        return;
    }
    let opener = if cfg!(target_os = "macos") { "open" } else { "xdg-open" };
    let _ = std::process::Command::new(opener).arg(url).stdout(std::process::Stdio::null()).stderr(std::process::Stdio::null()).spawn();
}

/// Signs in by approving it elsewhere: in this computer's browser (where passkeys work), or by
/// scanning a QR code with a phone already signed in.
fn approve_in_browser(remote: &mut Remote, qr: bool) -> Result<()> {
    let (url, cookie, number) = remote.start_approval()?;
    if !url.starts_with("https://") || net::host_of(&url) != net::host_of(&remote.base) {
        bail!("the server returned an unexpected approval URL");
    }
    println!();
    if qr {
        println!("  Scan this with a phone already signed in to TPCloud:");
        println!();
        print_qr(&url);
    } else {
        println!("  Approve it in the browser: with a passkey, or where you're already signed in.");
        println!("  {}", ui::dim("If it didn't open, this is the page:"));
        println!("  {}", ui::accent(&url));
        open_in_browser(&url);
    }
    if let Some(n) = number {
        println!();
        println!("  {} {}", ui::dim("When asked, pick this number:"), ui::bold(&n.to_string()));
    }
    println!();
    println!("  {} {}", ui::accent("›"), ui::dim("Waiting for the approval…"));
    let mut said_scanned = false;
    for _ in 0..90 {
        std::thread::sleep(std::time::Duration::from_millis(1500));
        match remote.poll_approval(&cookie)?.as_str() {
            "approved" => return Ok(()),
            "scanned" if !said_scanned => {
                println!("  {} {}", ui::accent("›"), ui::dim("Opened: approve it there"));
                said_scanned = true;
            }
            "denied" => bail!("the sign-in was declined"),
            "expired" => bail!("the code expired: `tpcloud login` again"),
            _ => {}
        }
    }
    bail!("nobody approved it in time: `tpcloud login` again")
}

fn sign_in_later() -> Result<()> {
    println!();
    println!("  {}", ui::dim(&format!("Whenever you like: {}", ui::accent("tpcloud login"))));
    println!();
    Ok(())
}

/// One line of a numbered choice: the number, the option in bold, what it means dimmed, aligned.
fn option(key: &str, title: &str, detail: &str) {
    let pad = 22usize.saturating_sub(title.chars().count());
    println!("    {}  {}{}{}", ui::accent(key), ui::bold(title), " ".repeat(pad), ui::dim(detail));
}

/// `tpcloud login [address]`.
pub fn login(address: Option<String>, email: Option<String>, later: bool) -> Result<()> {
    let mut store = Store::load();
    let address = match address {
        Some(a) => a,
        None => match store.current() {
            Some(n) => candidates(&n).last().cloned().unwrap_or_default(),
            None => {
                println!();
                println!("  {} {}", ui::accent("›"), ui::dim("Looking for TPCloud on this network…"));
                let found = discover();
                match found.len() {
                    0 => {
                        println!("  {}", ui::dim("None answered here."));
                        println!();
                        let hint = if later { "  Its address (e.g. tpcloud.local or cloud.example.com; empty: later)" } else { "  Its address (e.g. tpcloud.local or cloud.example.com)" };
                        let typed = read_line(hint, "")?;
                        if typed.is_empty() && later {
                            return sign_in_later();
                        }
                        typed
                    }
                    1 => {
                        println!("  {} Found {}  {}", ui::green("✓"), ui::bold(&found[0].0), ui::dim(&found[0].1));
                        found[0].1.clone()
                    }
                    _ => {
                        println!("  {} Found {} networks:", ui::green("✓"), found.len());
                        println!();
                        for (i, (name, url)) in found.iter().enumerate() {
                            option(&(i + 1).to_string(), name, url);
                        }
                        println!();
                        let pick = ui::key("  Which one", found.len(), 0)?;
                        found.get(pick).context("not on the list")?.1.clone()
                    }
                }
            }
        },
    };
    let (card, new_anchor) = net::load_card(&address)?;
    let base = net::normalize(&address).context("that isn't an HTTPS address")?;
    let previous = store.find(&card.id);
    let prev_anchor = previous.as_ref().and_then(anchor_of);
    if let (Some(prev), Some(curr)) = (&prev_anchor, &new_anchor) {
        if net::fingerprint(prev) != net::fingerprint(curr) {
            bail!(
                "the local certificate authority for {} changed unexpectedly; if you renewed it, run `tpcloud networks forget {}` first or sign in via a public address",
                card.name,
                card.name
            );
        }
    }
    let hosts: Vec<String> = card.addresses.iter().filter(|(_, k)| k == "local").map(|(u, _)| net::host_of(u)).collect();
    let anchor = new_anchor.or(prev_anchor);
    let mut remote = Remote::new(&base, anchor.as_deref(), &hosts, None);
    println!();
    println!("  {} {}", ui::bold("Signing in to"), ui::bold(&ui::accent(&card.name)));
    println!("  {}", ui::dim(&format!("TPCloud {} · {base}", card.version)));
    println!();
    let default_email = email.clone().or_else(|| previous.as_ref().and_then(|p| p["email"].as_str().map(str::to_string))).unwrap_or_default();
    let how = if email.is_some() {
        "3".to_string()
    } else {
        println!("  {}", ui::bold("How do you want to sign in?"));
        println!();
        option("1", "In the browser", "opens it here: a passkey, or a session you already have");
        option("2", "With your phone", "a QR code to scan from one already signed in");
        option("3", "Email and password", "here, in the terminal");
        if later {
            option("4", "Later", "whenever you like: tpcloud login");
        }
        println!();
        let prompt = if later {
            format!("  Choose {}, {}, {} or {}", ui::accent("1"), ui::accent("2"), ui::accent("3"), ui::accent("4"))
        } else {
            format!("  Choose {}, {} or {}", ui::accent("1"), ui::accent("2"), ui::accent("3"))
        };
        (ui::key(&prompt, if later { 4 } else { 3 }, 0)? + 1).to_string()
    };
    if how == "4" {
        return sign_in_later();
    }
    if how != "3" {
        approve_in_browser(&mut remote, how == "2")?;
    } else {
        println!();
        let email = read_line("  Email", &default_email)?.to_lowercase();
        let password = ui::secret("  Password")?;
        if remote.login(&email, &password)? {
            let code = read_line("  Code from your authenticator app", "")?;
            remote.send("POST", "/auth/password/totp/verify", Some(json!({ "code": code })))?;
        }
    }
    println!();
    let me = remote.get("/auth/passkey/me")?;
    let email = me["email"].as_str().unwrap_or(&default_email).to_string();
    store.put(json!({
        "id": card.id,
        "name": card.name,
        "addresses": card.addresses.iter().map(|(u, k)| json!({"url": u, "kind": k})).collect::<Vec<_>>(),
        "anchor": anchor.map(|d| net::base64_encode(&d)),
        "last_address": base,
        "token": remote.token,
        "email": email,
    }));
    store.save()?;
    println!(
        "  {} Signed in to {} as {}{}",
        ui::green("✓"),
        ui::bold(&card.name),
        ui::bold(me["email"].as_str().unwrap_or(&email)),
        if me["is_admin"] == true { ui::dim("  admin") } else { String::new() }
    );
    sync_tphome(me["modules"].as_array().is_some_and(|m| m.iter().any(|x| x == "home")));
    println!();
    println!("  {} opens everything; {} lists the rest.", ui::accent("tpcloud"), ui::accent("tpcloud --help"));
    if me["modules"].as_array().is_some_and(|m| m.iter().any(|x| x == "store")) && sync::load_pairs().is_empty() {
        println!("  {} keeps a folder here the same as your files.", ui::accent("tpcloud sync add ~/TPCloud"));
    }
    println!();
    Ok(())
}

/// `tphome` beside `tpcloud` while the network has Home (where this user may put it).
fn sync_tphome(home: bool) {
    let Ok(me) = std::env::current_exe() else { return };
    let Some(dir) = me.parent() else { return };
    let link = dir.join("tphome");
    let present = link.symlink_metadata().is_ok();
    // The installer usually made it already (it had the password); otherwise, where we may.
    if home && !present && std::os::unix::fs::symlink(&me, &link).is_err() {
        println!("  {}", ui::dim(&format!("Home is on in this network. For `tphome`: sudo ln -s {} {}", me.display(), link.display())));
    }
    if home {
        println!("  {} {}", ui::green("✓"), ui::dim("Home is on: `tphome` controls the house"));
    }
}

/// `tpcloud logout`.
pub fn logout() -> Result<()> {
    let mut store = Store::load();
    let Some(mut n) = store.current() else { bail!("not signed in to any network") };
    if let Ok((remote, _)) = connect() {
        let _ = remote.send("POST", "/auth/passkey/logout", None);
    }
    n["token"] = Value::Null;
    let name = n["name"].as_str().unwrap_or("").to_string();
    store.put(n);
    store.save()?;
    ui::done(&format!("Signed out of {name}."));
    Ok(())
}

/// `tpcloud networks`.
pub fn networks(action: Option<(String, String)>) -> Result<()> {
    let mut store = Store::load();
    match action {
        None => {
            let current = store.current_id();
            if store.networks().is_empty() {
                println!("No networks yet: `tpcloud login`.");
            }
            for n in store.networks() {
                let here = n["id"].as_str() == current.as_deref();
                println!(
                    "  {} {}  {}{}",
                    if here { ui::accent("●") } else { ui::dim("○") },
                    ui::bold(n["name"].as_str().unwrap_or("")),
                    ui::dim(n["last_address"].as_str().unwrap_or("")),
                    ui::dim(&if n["token"].is_string() { format!("  {}", n["email"].as_str().unwrap_or("")) } else { "  signed out".into() })
                );
            }
        }
        Some((verb, which)) => {
            let n = store.find(&which).with_context(|| format!("no network called {which} (`tpcloud networks` lists them)"))?;
            let id = n["id"].as_str().unwrap_or("").to_string();
            let name = n["name"].as_str().unwrap_or("").to_string();
            if verb == "use" {
                store.0["current"] = json!(id);
                ui::done(&format!("Using {name}."));
            } else {
                let rest: Vec<Value> = store.networks().into_iter().filter(|x| x["id"].as_str() != Some(&id)).collect();
                if store.current_id().as_deref() == Some(&id) {
                    store.0["current"] = rest.first().map(|x| x["id"].clone()).unwrap_or(Value::Null);
                }
                store.0["networks"] = Value::Array(rest);
                ui::done(&format!("Forgot {name}."));
            }
            store.save()?;
        }
    }
    Ok(())
}

/// `tpcloud whoami` (and `tpcloud status` on a computer that isn't a host).
pub fn whoami() -> Result<()> {
    let (remote, n) = connect()?;
    let me = remote.get("/auth/passkey/me")?;
    let card = if !remote.card.is_null() { remote.card.clone() } else { remote.get("/.well-known/tpcloud").unwrap_or(Value::Null) };
    println!("{} {}  {}", ui::bold(n["name"].as_str().unwrap_or("")), ui::dim(card["version"].as_str().unwrap_or("")), ui::accent(&remote.base));
    println!("{}  {}{}", ui::dim("Signed in as"), me["email"].as_str().unwrap_or(""), if me["is_admin"] == true { ui::dim("  admin") } else { String::new() });
    let modules: Vec<&str> = me["modules"].as_array().into_iter().flatten().filter_map(|m| m.as_str()).collect();
    println!("{}  {}", ui::dim("Modules     "), if modules.is_empty() { "none".into() } else { modules.join(", ") });
    Ok(())
}

// ── Admin ──

fn user_id(remote: &Remote, email: &str) -> Result<(i64, Value)> {
    let users = remote.get("/auth/admin/users")?;
    let u = users.as_array().into_iter().flatten().find(|u| u["email"].as_str() == Some(&email.to_lowercase())).cloned().with_context(|| format!("there's no account {email}"))?;
    Ok((u["id"].as_i64().unwrap_or(0), u))
}

pub enum UsersRemote {
    List,
    Add { email: String, admin: bool },
    Remove { email: String },
    Admin { email: String },
}

/// `tpcloud users …` against the network (admins).
pub fn users(action: UsersRemote) -> Result<()> {
    let (remote, _) = connect()?;
    match action {
        UsersRemote::List => {
            for u in remote.get("/auth/admin/users")?.as_array().into_iter().flatten() {
                let mut tags = Vec::new();
                if u["is_admin"] == true {
                    tags.push("admin".to_string());
                }
                if u["totp_enabled"] == true {
                    tags.push("2FA".into());
                }
                if let Some(n) = u["active_session_count"].as_i64().filter(|n| *n > 0) {
                    tags.push(format!("{n} session(s)"));
                }
                println!("  {} {}  {}", if u["is_admin"] == true { ui::accent("●") } else { ui::dim("●") }, u["email"].as_str().unwrap_or(""), ui::dim(&tags.join("  ")));
            }
        }
        UsersRemote::Add { email, admin } => {
            let password = ui::secret("Password for the new account (12 characters or more)")?;
            let made = remote.send("POST", "/auth/admin/users", Some(json!({ "email": email, "password": password })))?;
            if admin {
                remote.send("PATCH", &format!("/auth/admin/users/{}", made["id"].as_i64().unwrap_or(0)), None)?;
            }
            ui::done(&format!("Account {email} made{}.", if admin { ", admin" } else { "" }));
        }
        UsersRemote::Remove { email } => {
            let (id, _) = user_id(&remote, &email)?;
            let answer = read_line(&format!("Delete {email} and everything of theirs? Type the email to confirm"), "")?;
            if answer.to_lowercase() != email.to_lowercase() {
                bail!("nothing was deleted");
            }
            remote.send("DELETE", &format!("/auth/admin/users/{id}"), None)?;
            ui::done(&format!("{email} deleted."));
        }
        UsersRemote::Admin { email } => {
            let (id, _) = user_id(&remote, &email)?;
            let v = remote.send("PATCH", &format!("/auth/admin/users/{id}"), None)?;
            ui::done(&format!("{email} is {}.", if v["is_admin"] == true { "an admin now" } else { "no longer an admin" }));
        }
    }
    Ok(())
}

/// `tpcloud sessions [--all] [revoke ID]`.
pub fn sessions(all: bool, revoke: Option<i64>) -> Result<()> {
    let (remote, _) = connect()?;
    if let Some(id) = revoke {
        if all {
            remote.send("DELETE", &format!("/auth/admin/sessions/{id}"), None)?;
        } else {
            remote.send("DELETE", &format!("/auth/account/session/{id}"), None)?;
        }
        ui::done(&format!("Session {id} closed."));
        return Ok(());
    }
    let list = if all { remote.get("/auth/admin/sessions")? } else { remote.get("/auth/account/profile")?["sessions"].clone() };
    for s in list.as_array().into_iter().flatten() {
        let who = s["user_email"].as_str().map(|e| format!("{e}  ")).unwrap_or_default();
        let device = s["device"]["label"].as_str().or(s["device_info"].as_str()).unwrap_or("?");
        println!(
            "  {:>5}  {}{}  {}{}",
            s["id"].as_i64().unwrap_or(0),
            who,
            ui::bold(device),
            ui::dim(&format!("{} · last seen {}", s["last_ip"].as_str().unwrap_or(""), s["last_seen_at"].as_str().unwrap_or("").get(..16).unwrap_or(""))),
            if s["current"] == true { ui::accent("  this one") } else { String::new() }
        );
    }
    Ok(())
}

/// `tpcloud host [check|update]` (admins): the host's version, and updating it from here.
pub fn host(action: Option<&str>) -> Result<()> {
    let (remote, n) = connect()?;
    let name = n["name"].as_str().unwrap_or("Host").to_string();
    if action == Some("update") {
        let h = remote.get("/auth/admin/host")?;
        println!();
        println!("  {} {}", ui::bold(&name), ui::dim(&format!("the host · TPCloud {}", h["version"].as_str().unwrap_or(""))));
        println!();
        update_host(&remote, &n, false)?;
        println!();
        return Ok(());
    }
    let mut live = Live::new();
    if action == Some("check") {
        remote.send("POST", "/auth/admin/host/check", None)?;
        live.show(&ui::accent("›"), "Checking", "asking GitHub for the newest TPCloud…");
        std::thread::sleep(std::time::Duration::from_millis(3000));
        live.clear();
    }
    let h = remote.get("/auth/admin/host")?;
    println!();
    println!("  {} {}", ui::bold(&name), ui::dim(&format!("the host · TPCloud {}", h["version"].as_str().unwrap_or(""))));
    println!();
    match h["update"]["state"].as_str() {
        Some(s @ ("checking" | "downloading" | "installing")) => println!("  {} {}", ui::accent("›"), ui::accent(&format!("updating ({s})…"))),
        Some("failed") => println!("  {} {}", ui::warn_dot(), ui::warn_text(&format!("the last update failed: {}", h["update"]["detail"].as_str().unwrap_or("")))),
        _ if h["available"] == true => println!("  {} {}  {}", ui::accent("↑"), format!("TPCloud {} is out", h["latest"].as_str().unwrap_or("")), ui::dim("tpcloud host update")),
        _ => println!("  {} {}", ui::green("✓"), ui::dim("the latest version")),
    }
    println!();
    Ok(())
}

/// One line that changes in place on a terminal (`  ↓ Label      detail`), like `tpcloud update`'s
/// rows; elsewhere each change is its own line.
struct Live {
    tty: bool,
    shown: bool,
}

impl Live {
    fn new() -> Live {
        Live { tty: std::io::IsTerminal::is_terminal(&std::io::stdout()), shown: false }
    }

    fn show(&mut self, icon: &str, label: &str, detail: &str) {
        if self.tty {
            print!("\r\x1b[2K  {icon} {label:<10} {}", ui::dim(detail));
            let _ = std::io::stdout().flush();
        } else {
            println!("  {icon} {label:<10} {}", ui::dim(detail));
        }
        self.shown = true;
    }

    /// The last state, kept on screen.
    fn finish(&mut self, icon: &str, label: &str, detail: &str) {
        self.show(icon, label, detail);
        if self.tty {
            println!();
        }
        self.shown = false;
    }

    fn clear(&mut self) {
        if self.tty && self.shown {
            print!("\r\x1b[2K");
            let _ = std::io::stdout().flush();
        }
        self.shown = false;
    }
}

/// Updates the network's host and follows it until it runs the new version, on one line that
/// changes in place. It doesn't trust the host's last look at GitHub (once a day, so a release
/// from this morning looked like «the latest»): the host asks GitHub itself and says `latest`
/// only if there's really nothing newer. With `modules`, its external modules go in the same
/// update, and how each went is told at the end.
fn update_host(remote: &Remote, n: &Value, modules: bool) -> Result<()> {
    let name = n["name"].as_str().unwrap_or("the host").to_string();
    let before = remote.get("/auth/admin/host")?;
    let from = before["version"].as_str().unwrap_or("").to_string();
    // Only what the host writes after this request counts: update.json may still hold the
    // previous update's «latest» or «done».
    let since = before["update"]["at"].as_i64().unwrap_or(0);
    remote.send("POST", if modules { "/auth/admin/host/update?modules=true" } else { "/auth/admin/host/update" }, None)?;
    let started = std::time::Instant::now();
    let mut live = Live::new();
    live.show(&ui::accent("›"), "Host", "asking GitHub for the newest TPCloud…");
    let mut installing = false;
    let mut target = String::new();
    // A module can bring hundreds of megabytes of its own.
    for _ in 0..if modules { 1200 } else { 480 } {
        std::thread::sleep(std::time::Duration::from_millis(1500));
        let Ok(h) = remote.get("/auth/admin/host") else {
            // While it restarts it doesn't answer: keep asking.
            if installing {
                live.show(&ui::accent("⟳"), "Host", &format!("{name} is restarting with TPCloud {target}…"));
            }
            continue;
        };
        let version = h["version"].as_str().unwrap_or("").to_string();
        // Running the new version isn't the end: it goes back by itself if it doesn't work.
        if h["update"]["checking"] == true && h["update"]["at"].as_i64().unwrap_or(0) > since {
            installing = true;
            live.show(&ui::accent("⟳"), "Host", "checking that everything still works…");
            continue;
        }
        if version != from && !version.is_empty() {
            live.finish(&ui::green("✓"), "Host", &format!("{name} runs TPCloud {version} · {} s", started.elapsed().as_secs()));
            return module_results(&h);
        }
        if h["update"]["at"].as_i64().unwrap_or(0) <= since {
            continue;
        }
        let detail = h["update"]["detail"].as_str().unwrap_or("").to_string();
        match h["update"]["state"].as_str().unwrap_or("") {
            "downloading" => {
                target = detail.clone();
                live.show(&ui::accent("↓"), "Host", &format!("downloading TPCloud {detail}…"));
            }
            "installing" if h["update"]["module"].is_string() => {
                live.show(&ui::accent("↓"), "Modules", &format!("updating {detail}…"));
            }
            "installing" => {
                installing = true;
                if !detail.is_empty() {
                    target = detail.clone();
                }
                live.show(&ui::accent("⟳"), "Host", &format!("installing TPCloud {target} and restarting…"));
            }
            "latest" => {
                live.finish(&ui::green("✓"), "Host", &format!("{name} has the latest TPCloud ({version})"));
                return Ok(());
            }
            "done" => {
                live.finish(&ui::green("✓"), "Host", &format!("{name} runs TPCloud {version} · {} s", started.elapsed().as_secs()));
                return module_results(&h);
            }
            "failed" => {
                live.finish(&ui::warn_dot(), "Host", &format!("the update failed: {detail}"));
                let _ = module_results(&h);
                bail!("{name} is on TPCloud {version}");
            }
            _ => {}
        }
    }
    live.clear();
    bail!("it's taking long: `tpcloud host` shows how it's going")
}

/// A line for each module the update touched; an error if any stayed as it was.
fn module_results(h: &Value) -> Result<()> {
    let mut failed = 0;
    for m in h["update"]["modules"].as_array().into_iter().flatten() {
        let title = m["title"].as_str().unwrap_or("?");
        match m["error"].as_str() {
            None => println!("  {} {title:<10} {}", ui::green("✓"), ui::dim(m["version"].as_str().unwrap_or(""))),
            Some(err) => {
                failed += 1;
                println!("  {} {title:<10} {}", ui::warn_dot(), ui::warn_text(&format!("not updated: {err}")));
            }
        }
    }
    if failed > 0 {
        bail!("{failed} module{} stayed on the version before", if failed == 1 { "" } else { "s" });
    }
    Ok(())
}

/// Has the host look at GitHub now and waits a moment for what it finds: its own look is once a
/// day. What it had before, if it takes too long.
fn fresh_host(remote: &Remote, h: Value) -> Value {
    let before = h["checked"].clone();
    if remote.send("POST", "/auth/admin/host/check", None).is_err() {
        return h;
    }
    let mut live = Live::new();
    live.show(&ui::accent("›"), "Modules", "looking for newer ones…");
    let mut last = h;
    for _ in 0..12 {
        std::thread::sleep(std::time::Duration::from_millis(1000));
        if let Ok(now) = remote.get("/auth/admin/host") {
            last = now;
            if last["checked"] != before {
                break;
            }
        }
    }
    live.clear();
    last
}

/// The hidden argument `tpcloud update` runs its replacement with to offer the host's update.
pub const OFFER_HOST: &str = "__offer-host";

/// After this computer is up to date: if it's signed in as an admin to a host that runs an older
/// TPCloud than `newest`, or has external modules with something newer, offers to bring them along
/// (Enter = everything), so one `tpcloud update` leaves it all up to date.
pub fn offer_host_update(newest: &str) {
    if !signed_in() || !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
        return;
    }
    let Ok((remote, n)) = connect() else { return };
    // Not an admin (403) or an old host: nothing to offer.
    let Ok(mut h) = remote.get("/auth/admin/host") else { return };
    if h["has_modules"] == true {
        h = fresh_host(&remote, h);
    }
    let running = h["version"].as_str().unwrap_or("").to_string();
    let build = h["build"].as_str().unwrap_or("");
    // A local build gives way to the release with its same number.
    let host = !running.is_empty() && (newer(newest, &running) || (!build.is_empty() && !newer(&running, newest)));
    let local = |build: &str| if build.is_empty() { String::new() } else { " (local build)".to_string() };
    // Newer ones in their checkouts on this computer (never as root: it would run their builds).
    let (mut made_here, mut blocked) = (Vec::new(), Vec::new());
    let hosted = checkouts::hosted(&h);
    if !hosted.is_empty() && unsafe { libc::geteuid() } != 0 {
        let nearby = checkouts::nearby();
        for m in &hosted {
            match checkouts::look(m, &nearby, if newer(newest, &running) { newest } else { &running }) {
                Some(checkouts::Found::Ready(c)) => made_here.push(c),
                Some(checkouts::Found::Blocked(why)) => blocked.push(format!("  {:<10} {}", m.title, ui::dim(&why))),
                None => {}
            }
        }
    }
    let from_here = |name: &Value| made_here.iter().any(|c| *name == c.module.name.as_str());
    // Hosts before 0.12 don't list them and can't update them from here.
    let mut modules: Vec<String> = h["modules"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|m| !from_here(&m["name"]))
        .map(|m| {
            let field = |k: &str| m[k].as_str().unwrap_or("");
            format!("  {:<10} {}", field("title"), ui::dim(&format!("{}{} → {}", field("version"), local(field("build")), field("latest"))))
        })
        .collect();
    let on_host = !modules.is_empty();
    modules.extend(made_here.iter().map(|c| {
        let running = h["folder_modules"].as_array().into_iter().flatten().find(|m| m["name"] == c.module.name.as_str()).and_then(|m| m["version"].as_str());
        format!("  {:<10} {}", c.module.title, ui::dim(&format!("{} → {}  from {}", running.unwrap_or(&c.module.version), c.version, checkouts::tilde(&c.path))))
    }));
    if !host && modules.is_empty() {
        for b in &blocked {
            println!("{b}");
        }
        if !blocked.is_empty() {
            println!();
        }
        return;
    }
    let name = n["name"].as_str().unwrap_or("The host");
    println!("  {} {}", ui::bold(name), ui::dim("the host has updates"));
    println!();
    if host {
        println!("  {:<10} {}", "TPCloud", ui::dim(&format!("{running}{} → {newest}", local(build))));
    }
    for m in &modules {
        println!("{m}");
    }
    if !blocked.is_empty() {
        println!();
        println!("  {}", ui::dim("Not ready:"));
        for b in &blocked {
            println!("{b}");
        }
    }
    println!();
    let options: &[&str] = match (host, modules.is_empty()) {
        (true, false) => &["Update everything", "Only TPCloud", "Not now"],
        (true, true) => &["Update it too", "Not now"],
        _ => &["Update the modules", "Not now"],
    };
    for (i, o) in options.iter().enumerate() {
        println!("    {}  {o}", ui::accent(&(i + 1).to_string()));
    }
    println!();
    let last = options.len() - 1;
    let pick = ui::key("  Choose", options.len(), 0).unwrap_or(last);
    println!();
    if pick == last {
        return;
    }
    let mut with_modules = pick == 0 && !modules.is_empty();
    if with_modules && !made_here.is_empty() {
        let sent = send_checkouts(&made_here, n["name"].as_str().unwrap_or(""));
        // None got there and the host had nothing of its own: there's nothing to restart it for.
        if sent == 0 && !on_host {
            with_modules = false;
            if !host {
                println!();
                return;
            }
        }
    }
    if let Err(e) = update_host(&remote, &n, with_modules) {
        ui::warn(&format!("{e:#}"));
    }
    println!();
}

/// Builds each of these and leaves it in the folder the host installs it from. One that fails
/// doesn't stop the others. How many got there.
fn send_checkouts(list: &[checkouts::Checkout], network: &str) -> usize {
    let mut sent = 0;
    for c in list {
        let mut live = Live::new();
        let title = &c.module.title;
        let result = checkouts::ssh_name(network).and_then(|ssh| {
            live.show(&ui::accent("⟳"), title, &format!("building {} from {}…", c.version, checkouts::tilde(&c.path)));
            let dist = c.build()?;
            live.show(&ui::accent("↑"), title, &format!("copying it to {ssh}…"));
            c.send(&dist, &ssh)
        });
        live.clear();
        match result {
            Ok(()) => sent += 1,
            Err(err) => println!("  {} {title:<10} {}", ui::warn_dot(), ui::warn_text(&format!("not updated: {err:#}"))),
        }
    }
    sent
}

/// Whether version `a` is later than `b` (`0.10.0` > `0.9.9`).
pub fn newer(a: &str, b: &str) -> bool {
    let p = |v: &str| v.trim_start_matches('v').split(['.', '-']).map(|x| x.parse::<u64>().unwrap_or(0)).collect::<Vec<_>>();
    p(a) > p(b)
}

// ── Keeping this program up to date where it isn't a host ──

/// `tpcloud update` on a computer that isn't a host: the newest `tpcloud` for this system and,
/// on Linux with the app installed, the newest app, each checked against GitHub's checksum and put
/// where `/get` put it (asking for the password once, only if a file needs it).
pub fn self_update() -> Result<()> {
    if inside_mac_app() {
        println!();
        println!("  {} {}", ui::bold("TPCloud"), ui::dim("for this Mac"));
        println!();
        println!("  This command comes with the TPCloud app, and the App Store keeps both up to date.");
        println!();
        return Ok(());
    }
    let arch = match std::env::consts::ARCH {
        "aarch64" => "arm64",
        "x86_64" => "amd64",
        other => other,
    };
    let me = std::env::current_exe()?.canonicalize()?;
    let mut wanted: Vec<(String, PathBuf, &str)> = vec![(if cfg!(target_os = "macos") { "tpcloud-cli-macos".to_string() } else { format!("tpcloud-cli-linux-{arch}") }, me.clone(), "Command")];
    let app = PathBuf::from("/usr/local/bin/tpcloud-app");
    if cfg!(target_os = "linux") && app.exists() {
        wanted.push((format!("tpcloud-app-linux-{arch}"), app, "App"));
    }

    println!();
    println!("  {} {}", ui::bold("TPCloud"), ui::dim("for this computer"));
    println!();
    let agent = ureq::AgentBuilder::new().timeout(std::time::Duration::from_secs(600)).user_agent(&format!("tpcloud/{}", env!("CARGO_PKG_VERSION"))).build();
    let release = releases::latest()?;
    let version = release.version.clone();
    if version.is_empty() || version.contains('/') || version.contains("..") || version.chars().any(char::is_control) {
        bail!("invalid release version {:?}; refusing to update", version);
    }
    if !newer(&version, env!("CARGO_PKG_VERSION")) {
        println!("  {} {}", ui::green("✓"), format!("tpcloud {} is the latest.", env!("CARGO_PKG_VERSION")));
        println!();
        offer_host_update(&version);
        return Ok(());
    }

    // Everything downloaded and checked first; nothing replaced unless all of it is good.
    // Stage in a private 0700 directory inside the user's config dir rather than shared /tmp.
    let mut ready: Vec<(PathBuf, PathBuf, &str)> = Vec::new();
    let base_dir = config_dir();
    std::fs::create_dir_all(&base_dir)?;
    let tmp_dir = base_dir.join(format!(".update-{}", std::process::id()));
    if tmp_dir.symlink_metadata().is_ok() {
        std::fs::remove_dir_all(&tmp_dir)?;
    }
    {
        use std::os::unix::fs::DirBuilderExt;
        std::fs::DirBuilder::new().mode(0o700).create(&tmp_dir)?;
    }
    for (asset, dest, label) in &wanted {
        let a = release.asset(asset).with_context(|| format!("the release has no {asset}"))?;
        let expected = a.sha256.as_deref().with_context(|| {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            format!("the release has no checksum for {asset}; refusing to update")
        })?;
        if !a.url.starts_with("https://") {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            bail!("release download URL must use https://");
        }
        print!("  {} {label:<10} {}", ui::accent("↓"), ui::dim(&format!("downloading {version}…")));
        let _ = std::io::stdout().flush();
        let mut bytes = Vec::new();
        std::io::Read::read_to_end(&mut agent.get(&a.url).call()?.into_reader(), &mut bytes)?;
        if net::fingerprint(&bytes) != expected {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            println!();
            bail!("the {} download doesn't match GitHub's checksum; nothing was changed", label.to_lowercase());
        }
        let file = tmp_dir.join(asset);
        {
            use std::os::unix::fs::OpenOptionsExt;
            let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o755).open(&file)?;
            f.write_all(&bytes)?;
        }
        print!("\r\x1b[2K");
        let _ = std::io::stdout().flush();
        ready.push((file, dest.clone(), label));
    }

    let writable = |p: &PathBuf| p.parent().and_then(|d| std::ffi::CString::new(d.as_os_str().as_encoded_bytes()).ok()).is_some_and(|d| unsafe { libc::access(d.as_ptr(), libc::W_OK) } == 0);
    let root = unsafe { libc::geteuid() } == 0;
    if !root && ready.iter().any(|(_, dest, _)| !writable(dest)) {
        println!("  {}", ui::dim("Updating it for everyone on this computer needs your password."));
        println!();
        if !std::process::Command::new("sudo").args(["-v", "-p", ui::SUDO_PROMPT]).status().is_ok_and(|s| s.success()) {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            bail!("without it nothing was changed");
        }
        println!();
    }
    for (file, dest, label) in &ready {
        let placed = if writable(dest) || root {
            std::fs::copy(file, dest.with_extension("new")).and_then(|_| std::fs::rename(dest.with_extension("new"), dest)).is_ok()
        } else {
            std::process::Command::new("sudo").args(["-p", ui::SUDO_PROMPT, "install", "-m", "755"]).arg(file).arg(dest).status().is_ok_and(|s| s.success())
        };
        if !placed {
            let _ = std::fs::remove_dir_all(&tmp_dir);
            bail!("couldn't put the new {} in {}", label.to_lowercase(), dest.display());
        }
        println!("  {} {label:<10} {}", ui::green("✓"), ui::dim(&format!("tpcloud {version}")));
    }
    let _ = std::fs::remove_dir_all(&tmp_dir);
    // The synced folders' service still runs the old program until it's restarted.
    sync::restart_service_if_running();
    machines::restart_service_if_running();
    println!();
    println!("  {} {}", ui::bold("Up to date."), ui::dim("An open TPCloud app picks it up the next time it starts."));
    println!();
    // The host's part by the new program, which has the newest way of showing it.
    let ran = std::process::Command::new(&me).args([OFFER_HOST, &version]).status().is_ok_and(|s| s.success());
    if !ran {
        offer_host_update(&version);
    }
    Ok(())
}

// ── Deleting ──

/// What the installer puts on a Linux computer besides the command: the app and its menu entry.
pub const APP_FILES: [&str; 3] = [
    "/usr/local/bin/tpcloud-app",
    "/usr/local/share/applications/tpcloud.desktop",
    "/usr/local/share/icons/hicolor/scalable/apps/tpcloud.svg",
];

/// Whoever is using the terminal: under sudo, the person who ran it, not root.
pub fn person_home() -> Option<PathBuf> {
    if unsafe { libc::geteuid() } == 0 {
        if let Some(user) = std::env::var("SUDO_USER").ok().filter(|u| !u.is_empty() && u != "root") {
            let name = std::ffi::CString::new(user).ok()?;
            let pw = unsafe { libc::getpwnam(name.as_ptr()) };
            if !pw.is_null() {
                let dir = unsafe { std::ffi::CStr::from_ptr((*pw).pw_dir) };
                return Some(PathBuf::from(dir.to_string_lossy().into_owned()));
            }
        }
    }
    std::env::var_os("HOME").map(PathBuf::from)
}

/// Every place this computer's sign-ins can be (this user's, and under sudo the person's).
fn signin_files() -> Vec<PathBuf> {
    let mut files = vec![config_file()];
    if let Some(home) = person_home() {
        let theirs = config_file_in(&home, None);
        if !files.contains(&theirs) {
            files.push(theirs);
        }
    }
    files
}

/// Forgets every network this computer signed in to (the folder, which the Linux app shares).
pub fn forget_signins() {
    for file in signin_files() {
        if let Some(dir) = file.parent() {
            let _ = std::fs::remove_dir_all(dir);
        }
    }
}

/// The folders TPCloud's files went in, once they're empty (`rmdir` leaves any that aren't).
/// `/usr/local` itself only on NixOS, where nothing but TPCloud made it; elsewhere it's the system's.
pub fn remove_empty_dirs(rmdir: &dyn Fn(&str) -> bool) {
    let mut dirs = vec![
        "/usr/local/share/icons/hicolor/scalable/apps",
        "/usr/local/share/icons/hicolor/scalable",
        "/usr/local/share/icons/hicolor",
        "/usr/local/share/icons",
        "/usr/local/share/applications",
    ];
    if std::path::Path::new("/etc/NIXOS").exists() {
        dirs.extend(["/usr/local/bin", "/usr/local/share", "/usr/local"]);
    }
    for dir in dirs {
        let empty = std::fs::read_dir(dir).is_ok_and(|mut d| d.next().is_none());
        if empty && std::fs::remove_dir(dir).is_err() {
            rmdir(dir);
        }
    }
}

/// `tpcloud delete` on a computer that isn't a host: everything TPCloud put here goes, with
/// no questions. It signs out of every network (so the sessions don't stay open on them), then
/// removes the sign-ins, this command, `tphome`, on Linux the TPCloud app, and whatever an old
/// server left behind without its program (settings, databases, its system user). The only thing
/// it asks about is people's files and photos, if such leftovers hold any. Nothing on the networks
/// themselves changes.
pub fn uninstall() -> Result<()> {
    if inside_mac_app() {
        println!();
        println!("  This command comes with the TPCloud app: drag TPCloud from Applications to the Bin,");
        println!("  then remove the link with `sudo rm /usr/local/bin/tpcloud /usr/local/bin/tphome`.");
        println!();
        return Ok(());
    }
    const STATE: &str = "/var/lib/tpcloud";
    println!();
    println!("  {}", ui::bold("Deleting TPCloud"));
    println!();

    // What goes, all worked out first, so the password (if any) is asked once, before anything.
    let me = std::env::current_exe().ok().and_then(|p| p.canonicalize().ok());
    let mut command: Vec<PathBuf> = Vec::new();
    if let Some(me) = &me {
        command.push(me.clone());
        let home = me.with_file_name("tphome");
        if std::fs::read_link(&home).is_ok() {
            command.push(home);
        }
    }
    for dir in ["/usr/local/bin", "/opt/homebrew/bin"] {
        let link = std::path::Path::new(dir).join("tphome");
        if !command.contains(&link) && std::fs::read_link(&link).is_ok_and(|t| t.file_name().is_some_and(|n| n == "tpcloud")) {
            command.push(link);
        }
    }
    let app: Vec<PathBuf> = if cfg!(target_os = "linux") {
        // On NixOS /get puts the menu entry and icon in the person's own share folder.
        let share = std::env::var_os("XDG_DATA_HOME").map(PathBuf::from).or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".local/share")));
        let mine = share.into_iter().flat_map(|s| [s.join("applications/tpcloud.desktop"), s.join("icons/hicolor/scalable/apps/tpcloud.svg")]);
        APP_FILES.iter().map(PathBuf::from).chain(mine).filter(|p| p.symlink_metadata().is_ok()).collect()
    } else {
        Vec::new()
    };
    let in_db = |db: &str| std::fs::read_to_string(db).is_ok_and(|t| t.lines().any(|l| l.starts_with("tpcloud:")));
    let old_server = !std::path::Path::new("/opt/tpcloud").exists();
    let mut state = old_server && std::path::Path::new(STATE).exists();
    let (user, group) = (old_server && in_db("/etc/passwd"), old_server && in_db("/etc/group"));
    let photos = std::path::Path::new(STATE).join("files");
    if state && std::fs::read_dir(&photos).is_ok_and(|mut d| d.next().is_some()) {
        ui::warn(&format!("An old TPCloud server left people's files and photos here, in {}.", photos.display()));
        let answer = if std::io::IsTerminal::is_terminal(&std::io::stdin()) {
            read_line("  Type delete to remove them too, anything else keeps them", "").unwrap_or_default()
        } else {
            String::new()
        };
        state = answer == "delete";
        println!();
    }

    let machine = machines::installed();
    let root = unsafe { libc::geteuid() } == 0;
    let writable = |p: &PathBuf| {
        p.parent().and_then(|d| std::ffi::CString::new(d.as_os_str().as_encoded_bytes()).ok()).is_some_and(|d| unsafe { libc::access(d.as_ptr(), libc::W_OK) } == 0)
    };
    let needs_sudo = !root && (machine || state || user || group || command.iter().chain(&app).any(|p| !writable(p)));
    if needs_sudo {
        println!("  {}", ui::dim("Your password, to remove it for everyone on this computer:"));
        println!();
        if !std::process::Command::new("sudo").args(["-v", "-p", ui::SUDO_PROMPT]).status().is_ok_and(|s| s.success()) {
            bail!("without it nothing was removed");
        }
        println!();
    }
    let as_root = |args: &[&str]| {
        let mut cmd = std::process::Command::new(if root { args[0] } else { "sudo" });
        if !root {
            cmd.args(["-p", ui::SUDO_PROMPT]);
        }
        cmd.args(if root { &args[1..] } else { args });
        cmd.status().is_ok_and(|s| s.success())
    };
    let remove = |files: &[PathBuf]| -> Result<()> {
        for file in files {
            match std::fs::remove_file(file) {
                Ok(()) => {}
                Err(err) if err.kind() == std::io::ErrorKind::NotFound => {}
                Err(err) if err.kind() == std::io::ErrorKind::PermissionDenied => {
                    let path = file.to_string_lossy();
                    if !as_root(&["rm", "-f", "--", &path]) {
                        bail!("couldn't remove {path}");
                    }
                }
                Err(err) => bail!("removing {}: {err}", file.display()),
            }
        }
        Ok(())
    };
    let row = |what: &str, detail: &str| println!("  {} {what:<11} {}", ui::green("✓"), ui::dim(detail));

    if machine {
        machines::uninstall()?;
        row("Machines", "it no longer reports; `tpcloud machines remove` elsewhere takes it off the list");
    }
    let synced = sync::load_pairs();
    if !synced.is_empty() {
        sync::remove_service();
        for p in synced.iter().filter(|p| p.on_demand) {
            let _ = sync::release_demand(p);
        }
        row("Sync", "stopped; the synced folders' files stay where they are");
    }
    if let Some(cache) = std::env::var_os("XDG_CACHE_HOME").map(PathBuf::from).or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".cache"))) {
        let _ = std::fs::remove_dir_all(cache.join("tpcloud"));
    }
    for file in signin_files() {
        for n in Store::load_from(&file).networks().into_iter().filter(|n| n["token"].is_string()) {
            let name = n["name"].as_str().unwrap_or("a network").to_string();
            match connect_to(n) {
                Ok((remote, _)) if remote.send("POST", "/auth/passkey/logout", None).is_ok() => row("Signed out", &format!("of {name}")),
                _ => ui::warn(&format!("{name} didn't answer: its session stays open there (an admin can close it from Sessions).")),
            }
        }
    }
    forget_signins();
    row("Sign-ins", "this computer's, for every network");
    remove(&command)?;
    row("Command", "tpcloud and tphome");
    if !app.is_empty() {
        remove(&app)?;
        row("App", "and its place in the applications menu");
    }
    if state || user || group {
        if state && !as_root(&["rm", "-rf", "--", STATE]) {
            bail!("couldn't remove {STATE}");
        }
        if user {
            as_root(&["userdel", "tpcloud"]);
        }
        if in_db("/etc/group") {
            as_root(&["groupdel", "tpcloud"]);
        }
        row("Old server", "what an earlier TPCloud server left: settings, databases, its system user");
    }

    remove_empty_dirs(&|dir| as_root(&["rmdir", "--", dir]));
    println!();
    println!("  {}", ui::bold("TPCloud is gone from this computer."));
    if cfg!(target_os = "macos") {
        println!("  {}", ui::dim("The TPCloud app, if you have it, goes like any other: drag it from Applications to the Bin."));
    }
    println!();
    Ok(())
}
