//! `tpcloud` alone on a computer signed in to a network: the network in a terminal app. Overview,
//! your files (browse, download, upload, share), the folders synced here, your share links, the
//! house (blinds, lights and scenes), personal shortcuts, and for admins the accounts, everyone's
//! sessions and the host's version with its update. A worker thread does every request (in parallel
//! when appropriate), so opening is instant and keys never wait for the network.

use super::net::{query_value, Remote};
use super::shortcuts::{self, Shortcut, ShortcutAction};
use super::sync;
use anyhow::Result;
use crossterm::event::{self, Event, KeyCode, KeyEventKind};
use ratatui::layout::{Constraint, Direction, Layout, Rect};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, BorderType, Borders, List, ListItem, ListState, Paragraph, Wrap};
use ratatui::Frame;
use serde_json::Value;
use std::collections::HashMap;
use std::sync::mpsc;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const ACCENT: Color = Color::Rgb(106, 175, 255);
const GREEN: Color = Color::Rgb(120, 200, 120);
const YELLOW: Color = Color::Rgb(245, 205, 95);
const ORANGE: Color = Color::Rgb(255, 170, 90);
const DIM: Color = Color::DarkGray;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Section {
    Overview,
    Files,
    Sync,
    Shares,
    Home,
    Shortcuts,
    Users,
    Sessions,
    Server,
}

impl Section {
    fn title(self) -> &'static str {
        match self {
            Section::Overview => "Overview",
            Section::Files => "Files",
            Section::Sync => "Sync",
            Section::Shares => "Shares",
            Section::Home => "Home",
            Section::Shortcuts => "Shortcuts",
            Section::Users => "Accounts",
            Section::Sessions => "Sessions",
            Section::Server => "Server",
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum HomeTab {
    Blinds,
    Lights,
    Scenes,
}

impl HomeTab {
    fn next(self) -> Self {
        match self {
            Self::Blinds => Self::Lights,
            Self::Lights => Self::Scenes,
            Self::Scenes => Self::Blinds,
        }
    }

    fn prev(self) -> Self {
        match self {
            Self::Blinds => Self::Scenes,
            Self::Lights => Self::Blinds,
            Self::Scenes => Self::Lights,
        }
    }
}

struct Data {
    me: Value,
    me_loaded: bool,
    card: Value,
    blinds: Vec<Value>,
    lights: Vec<Value>,
    scenes: Vec<Value>,
    home_loaded: bool,
    users: Vec<Value>,
    users_loaded: bool,
    sessions: Vec<Value>,
    sessions_loaded: bool,
    host: Value,
    host_loaded: bool,
    network: Value,
    /// The folder shown in Files ("" = the two roots: yours and shared) and what's in it.
    cwd: String,
    files: Vec<Value>,
    files_loading: bool,
    shares: Vec<Value>,
    shares_loaded: bool,
    /// Cached local sync state (refreshed by worker, never read on disk inside `draw`).
    sync_pairs: Vec<sync::Pair>,
    sync_running: bool,
    sync_statuses: HashMap<String, Value>,
    sync_loaded: bool,
    /// Local shortcuts (`shortcuts.json`).
    shortcuts: Vec<Shortcut>,
    /// Currently visible section, so background polling only touches what's on screen.
    active_section: Section,
    message: Option<(String, Color, Instant)>,
    /// A change the server wants a recent sign-in for: asked in the footer, then done again.
    reauth: Option<(Job, bool)>,
}

impl Default for Data {
    fn default() -> Self {
        Self {
            me: Value::Null,
            me_loaded: false,
            card: Value::Null,
            blinds: Vec::new(),
            lights: Vec::new(),
            scenes: Vec::new(),
            home_loaded: false,
            users: Vec::new(),
            users_loaded: false,
            sessions: Vec::new(),
            sessions_loaded: false,
            host: Value::Null,
            host_loaded: false,
            network: Value::Null,
            cwd: String::new(),
            files: Vec::new(),
            files_loading: false,
            shares: Vec::new(),
            shares_loaded: false,
            sync_pairs: Vec::new(),
            sync_running: false,
            sync_statuses: HashMap::new(),
            sync_loaded: false,
            shortcuts: Vec::new(),
            active_section: Section::Overview,
            message: None,
            reauth: None,
        }
    }
}

/// Something typed or confirmed in the footer.
#[derive(Clone)]
enum Prompt {
    Mkdir,
    Rename(String),
    Upload,
    AddSync,
    Delete(String, String),
    Revoke(String),
    Unsync(String, String),
    ShortcutKey,
    ShortcutName(String),
    DeleteShortcut(String),
    /// Prove it's you (a code, or the password when `true`), then do the job again.
    Reauth(Box<Job>, bool),
}

/// Interactive shortcut action builder displayed inside the Shortcuts panel.
struct ShortcutDraft {
    key: String,
    name: String,
    actions: Vec<ShortcutAction>,
    picker: ListState,
}

#[derive(Clone)]
enum DraftRow {
    Save,
    Scene { id: String, name: String },
    Light { id: String, name: String },
    Blind { id: String, name: String },
}

#[derive(Clone)]
enum Job {
    List(String),
    Download(String, String),
    Delete(String),
    Mkdir(String),
    Rename(String, String),
    Upload(String, std::path::PathBuf),
    Share(String),
    Unshare(String),
    SyncAdd(String),
    SyncNow,
    SyncPause(bool),
    SyncRemove(String),
    SyncMode(std::path::PathBuf, bool),
    SyncFree(std::path::PathBuf),
    SyncKeep(std::path::PathBuf, bool),
    Blind(String, String),
    Light(String, String),
    Scene(i64, String),
    RunShortcut(Shortcut),
    Revoke(i64, bool),
    ToggleAdmin(i64, String),
    HostCheck,
    HostUpdate,
    RefreshSection(Section),
    Reauth(String, bool, Box<Job>),
}

struct App {
    sections: Vec<Section>,
    menu: ListState,
    focused: bool,
    item: ListState,
    home_tab: HomeTab,
    prompt: Option<(Prompt, String)>,
    draft: Option<ShortcutDraft>,
    data: Arc<Mutex<Data>>,
    jobs: mpsc::Sender<Job>,
}

fn build_sections(card: &Value, me: &Value) -> Vec<Section> {
    let modules = me["modules"].as_array().or_else(|| card["modules"].as_array());
    let has = |name: &str| modules.is_some_and(|m| m.iter().any(|x| x == name));
    let mut sections = vec![Section::Overview];
    if has("store") {
        sections.extend([Section::Files, Section::Sync, Section::Shares]);
    }
    if has("home") {
        sections.push(Section::Home);
    }
    sections.push(Section::Shortcuts);
    if me["is_admin"] == true {
        sections.extend([Section::Users, Section::Sessions, Section::Server]);
    } else {
        sections.push(Section::Sessions);
    }
    sections
}

pub fn run(remote: Remote, network: Value) -> Result<()> {
    let initial_card = remote.card.clone();
    let initial_sections = build_sections(&initial_card, &Value::Null);
    let data = Arc::new(Mutex::new(Data {
        network: network.clone(),
        card: initial_card,
        shortcuts: shortcuts::load(),
        ..Data::default()
    }));
    let (tx, rx) = mpsc::channel::<Job>();
    {
        let data = data.clone();
        let mut remote = remote;
        // Never a question on the terminal under the full-screen app: it asks in its footer.
        remote.ask_reauth = false;
        std::thread::spawn(move || worker(remote, data, rx));
    }

    let mut app = App {
        sections: initial_sections,
        menu: ListState::default().with_selected(Some(0)),
        focused: false,
        item: ListState::default().with_selected(Some(0)),
        home_tab: HomeTab::Blinds,
        prompt: None,
        draft: None,
        data,
        jobs: tx,
    };

    // Open the TUI immediately — no 5 s startup stall. Sections update dynamically once `/me` lands.
    let mut terminal = ratatui::init();
    let mut synced_sections = false;
    let result = (|| -> Result<()> {
        loop {
            {
                let mut d = app.data.lock().unwrap();
                if !synced_sections && d.me_loaded {
                    synced_sections = true;
                    let cur = current(&app);
                    app.sections = build_sections(&d.card, &d.me);
                    let pos = app.sections.iter().position(|s| *s == cur).unwrap_or(0);
                    app.menu.select(Some(pos));
                }
                if app.prompt.is_none() {
                    if let Some((job, password)) = d.reauth.take() {
                        app.prompt = Some((Prompt::Reauth(Box::new(job), password), String::new()));
                    }
                }
                d.active_section = current(&app);
            }
            terminal.draw(|f| draw(f, &mut app, &network))?;
            if !event::poll(Duration::from_millis(120))? {
                continue;
            }
            // Drain every queued key before redrawing so held arrows never lag behind.
            loop {
                if let Event::Key(key) = event::read()? {
                    if key.kind == KeyEventKind::Press && !handle(&mut app, key.code) {
                        return Ok(());
                    }
                }
                if !event::poll(Duration::ZERO)? {
                    break;
                }
            }
        }
    })();
    ratatui::restore();
    result
}

fn refresh_sync_cache(data: &Arc<Mutex<Data>>) {
    let pairs = sync::load_pairs();
    let running = if pairs.is_empty() { false } else { sync::service_running() };
    let statuses: HashMap<String, Value> = pairs.iter().map(|p| (p.id.clone(), sync::status_of(&p.id))).collect();
    let mut d = data.lock().unwrap();
    d.sync_pairs = pairs;
    d.sync_running = running;
    d.sync_statuses = statuses;
    d.sync_loaded = true;
}

fn fetch_home(remote: &Remote, data: &Arc<Mutex<Data>>) {
    let (blinds, lights, scenes) = std::thread::scope(|s| {
        let r1 = remote.clone();
        let r2 = remote.clone();
        let r3 = remote.clone();
        let t1 = s.spawn(move || r1.get("/home/api/devices/blinds").ok().and_then(|v| v.as_array().cloned()));
        let t2 = s.spawn(move || r2.get("/home/api/devices/lights").ok().and_then(|v| v.as_array().cloned()));
        let t3 = s.spawn(move || r3.get("/home/api/scenes").ok().and_then(|v| v.as_array().cloned()));
        (t1.join().ok().flatten(), t2.join().ok().flatten(), t3.join().ok().flatten())
    });
    let mut d = data.lock().unwrap();
    if let Some(b) = blinds {
        d.blinds = b;
    }
    if let Some(l) = lights {
        d.lights = l;
    }
    if let Some(sc) = scenes {
        d.scenes = sc;
    }
    d.home_loaded = true;
}

fn fetch_files(remote: &Remote, data: &Arc<Mutex<Data>>, expected_cwd: Option<&str>) {
    let cwd = expected_cwd.map(str::to_string).unwrap_or_else(|| data.lock().unwrap().cwd.clone());
    if cwd.is_empty() {
        let mut d = data.lock().unwrap();
        if d.cwd.is_empty() {
            d.files.clear();
            d.files_loading = false;
        }
        return;
    }
    let res = remote
        .get(&format!("/store/api/files/list?path={}", query_value(&cwd)))
        .ok()
        .and_then(|v| v["entries"].as_array().cloned());
    let mut d = data.lock().unwrap();
    // Only apply if the user is still viewing the same folder.
    if d.cwd == cwd {
        if let Some(files) = res {
            d.files = files.into_iter().filter(|e| e["type"] == "file" || e["type"] == "directory").collect();
        }
        d.files_loading = false;
    }
}

fn fetch_shares(remote: &Remote, data: &Arc<Mutex<Data>>) {
    let res = remote.get("/store/api/shares").ok().and_then(|v| v.as_array().cloned());
    let mut d = data.lock().unwrap();
    if let Some(shares) = res {
        d.shares = shares;
    }
    d.shares_loaded = true;
}

fn fetch_users(remote: &Remote, data: &Arc<Mutex<Data>>) {
    let res = remote.get("/auth/admin/users").ok().and_then(|v| v.as_array().cloned());
    let mut d = data.lock().unwrap();
    if let Some(users) = res {
        d.users = users;
    }
    d.users_loaded = true;
}

fn fetch_sessions(remote: &Remote, data: &Arc<Mutex<Data>>, admin: bool) {
    let res = if admin {
        remote.get("/auth/admin/sessions")
    } else {
        remote.get("/auth/account/profile").map(|p| p["sessions"].clone())
    }
    .ok()
    .and_then(|v| v.as_array().cloned());
    let mut d = data.lock().unwrap();
    if let Some(sessions) = res {
        d.sessions = sessions;
    }
    d.sessions_loaded = true;
}

fn fetch_host(remote: &Remote, data: &Arc<Mutex<Data>>) {
    let res = remote.get("/auth/admin/host").ok();
    let mut d = data.lock().unwrap();
    // While the host restarts after an update it doesn't answer: keep what was there.
    if let Some(host) = res.filter(|v| !v.is_null()) {
        d.host = host;
    }
    d.host_loaded = true;
}

fn initial_load(remote: &Remote, data: &Arc<Mutex<Data>>) {
    // 1. Fetch `/me` and local sync state in parallel so the menu and Overview populate immediately.
    let (me, card_extra) = std::thread::scope(|s| {
        let r1 = remote.clone();
        let need_card = data.lock().unwrap().card.is_null();
        let r2 = remote.clone();
        let d_sync = data.clone();
        let t_me = s.spawn(move || r1.get("/auth/passkey/me").unwrap_or(Value::Null));
        let t_card = s.spawn(move || if need_card { r2.get("/.well-known/tpcloud").unwrap_or(Value::Null) } else { Value::Null });
        let t_sync = s.spawn(move || refresh_sync_cache(&d_sync));
        let _ = t_sync.join();
        (t_me.join().unwrap_or(Value::Null), t_card.join().unwrap_or(Value::Null))
    });

    let (admin, home_on, store_on) = {
        let mut d = data.lock().unwrap();
        if !me.is_null() {
            d.me = me;
        }
        if !card_extra.is_null() {
            d.card = card_extra;
        }
        d.me_loaded = true;
        let mods = d.me["modules"].as_array().or_else(|| d.card["modules"].as_array());
        let has = |m: &str| mods.is_some_and(|list| list.iter().any(|x| x == m));
        (d.me["is_admin"] == true, has("home"), has("store"))
    };

    // 2. Fetch every enabled tab's initial data in parallel (~1 RTT total instead of 7 sequential).
    std::thread::scope(|s| {
        if home_on {
            let r = remote.clone();
            let d = data.clone();
            s.spawn(move || fetch_home(&r, &d));
        }
        if store_on {
            let r = remote.clone();
            let d = data.clone();
            s.spawn(move || fetch_shares(&r, &d));
        }
        if admin {
            let r = remote.clone();
            let d = data.clone();
            s.spawn(move || fetch_users(&r, &d));

            let r = remote.clone();
            let d = data.clone();
            s.spawn(move || fetch_host(&r, &d));
        }
        let r = remote.clone();
        let d = data.clone();
        s.spawn(move || fetch_sessions(&r, &d, admin));
    });
}

fn refresh_section(remote: &Remote, data: &Arc<Mutex<Data>>, section: Section) {
    let (admin, home_on, store_on) = {
        let d = data.lock().unwrap();
        let mods = d.me["modules"].as_array().or_else(|| d.card["modules"].as_array());
        let has = |m: &str| mods.is_some_and(|list| list.iter().any(|x| x == m));
        (d.me["is_admin"] == true, has("home"), has("store"))
    };
    match section {
        Section::Overview => {
            refresh_sync_cache(data);
            if admin {
                fetch_host(remote, data);
            }
        }
        Section::Files if store_on => fetch_files(remote, data, None),
        Section::Sync => refresh_sync_cache(data),
        Section::Shares if store_on => fetch_shares(remote, data),
        Section::Home if home_on => fetch_home(remote, data),
        Section::Shortcuts => {
            data.lock().unwrap().shortcuts = shortcuts::load();
        }
        Section::Users if admin => fetch_users(remote, data),
        Section::Sessions => fetch_sessions(remote, data, admin),
        Section::Server if admin => fetch_host(remote, data),
        _ => {}
    }
}

fn worker(remote: Remote, data: Arc<Mutex<Data>>, jobs: mpsc::Receiver<Job>) {
    initial_load(&remote, &data);
    let mut last_poll = Instant::now();
    let mut again: Option<Job> = None;
    loop {
        let next = match again.take() {
            Some(job) => Ok(job),
            None => jobs.recv_timeout(Duration::from_millis(250)),
        };
        match next {
            Ok(job) => {
                let retry = job.clone();
                enum PostRefresh {
                    None,
                    Files(String),
                    Shares,
                    Sync,
                    Home,
                    Users,
                    Sessions,
                    Host,
                    Section(Section),
                }
                let mut post = PostRefresh::None;
                let said: Result<(String, Color)> = match job {
                    Job::Reauth(secret, password, job) => {
                        let proved = if password { remote.reauth_password(&secret) } else { remote.reauth_totp(&secret) };
                        match proved {
                            Ok(()) => {
                                again = Some(*job);
                                Ok((String::new(), DIM))
                            }
                            Err(e) => Err(e),
                        }
                    }
                    Job::RefreshSection(sec) => {
                        post = PostRefresh::Section(sec);
                        Ok((String::new(), DIM))
                    }
                    Job::List(path) => {
                        post = PostRefresh::Files(path);
                        Ok((String::new(), DIM))
                    }
                    Job::Download(path, name) => {
                        let dir = super::sync::downloads_dir();
                        let dest = dir.join(&name);
                        std::fs::create_dir_all(&dir)
                            .map_err(anyhow::Error::from)
                            .and_then(|_| remote.download_to(&format!("/store/api/files/download?path={}", query_value(&path)), &dest))
                            .map(|_| (format!("Downloaded to {}", sync::pretty(&dest)), GREEN))
                    }
                    Job::Delete(path) => {
                        let cwd = data.lock().unwrap().cwd.clone();
                        post = PostRefresh::Files(cwd);
                        remote.send("DELETE", &format!("/store/api/files?path={}", query_value(&path)), None).map(|_| ("Deleted.".to_string(), GREEN))
                    }
                    Job::Mkdir(path) => {
                        let cwd = data.lock().unwrap().cwd.clone();
                        post = PostRefresh::Files(cwd);
                        remote.send("POST", "/store/api/files/mkdir", Some(serde_json::json!({ "path": path }))).map(|_| ("Folder made.".to_string(), GREEN))
                    }
                    Job::Rename(path, name) => {
                        let cwd = data.lock().unwrap().cwd.clone();
                        post = PostRefresh::Files(cwd);
                        remote
                            .send("POST", "/store/api/files/rename", Some(serde_json::json!({ "path": path, "new_name": name })))
                            .map(|_| ("Renamed.".to_string(), GREEN))
                    }
                    Job::Upload(dir, file) => {
                        post = PostRefresh::Files(dir.clone());
                        remote
                            .upload_file(&format!("/store/api/files/upload?path={}", query_value(&dir)), "files", &file)
                            .map(|_| (format!("Sent {}", file.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default()), GREEN))
                    }
                    Job::Share(path) => {
                        post = PostRefresh::Shares;
                        remote
                            .send("POST", "/store/api/shares", Some(serde_json::json!({ "location": "external", "path": path })))
                            .map(|v| {
                                let url = full_url(&remote.base, v["url"].as_str().unwrap_or(""));
                                let copied = copy_to_clipboard(&url);
                                (format!("{url}{}", if copied { "  (copied)" } else { "" }), GREEN)
                            })
                    }
                    Job::Unshare(token) => {
                        post = PostRefresh::Shares;
                        remote.send("DELETE", &format!("/store/api/shares/{token}"), None).map(|_| ("Link revoked: it doesn't open any more.".to_string(), GREEN))
                    }
                    Job::SyncAdd(_) if cfg!(target_os = "macos") => Ok((sync::MAC_FINDER.to_string(), ACCENT)),
                    Job::SyncAdd(folder) => {
                        post = PostRefresh::Sync;
                        let folder = if folder.trim().is_empty() { None } else { Some(std::path::PathBuf::from(folder.trim())) };
                        data.lock().unwrap().message = Some(("Syncing for the first time…".into(), ACCENT, Instant::now()));
                        let network = data.lock().unwrap().network.clone();
                        sync::new_pair(&remote, &network, folder, None)
                            .and_then(|pair| sync::start_folder(pair, &remote).map(|said| (said, GREEN)))
                    }
                    Job::SyncNow => {
                        post = PostRefresh::Sync;
                        let results = sync::sync_all_now();
                        let failed: Vec<String> = results.iter().filter_map(|(p, r)| r.as_ref().err().map(|e| format!("{}: {e:#}", sync::pretty(&p.local)))).collect();
                        if failed.is_empty() { Ok(("Every folder is up to date.".to_string(), GREEN)) } else { Err(anyhow::anyhow!(failed.join("; "))) }
                    }
                    Job::SyncPause(paused) => {
                        post = PostRefresh::Sync;
                        sync::pause_all(paused).map(|_| ((if paused { "Paused." } else { "Syncing again." }).to_string(), GREEN))
                    }
                    Job::SyncRemove(id) => {
                        post = PostRefresh::Sync;
                        sync::drop_pair(&id).map(|p| (format!("{} isn't synced any more (its files stay).", sync::pretty(&p.local)), GREEN))
                    }
                    Job::SyncMode(folder, on_demand) => {
                        post = PostRefresh::Sync;
                        data.lock().unwrap().message = Some((if on_demand { "Making it on demand…".into() } else { "Making it a full copy…".into() }, ACCENT, Instant::now()));
                        sync::change_mode(&folder, on_demand, false).map(|said| (said, GREEN))
                    }
                    Job::SyncFree(folder) => {
                        post = PostRefresh::Sync;
                        let before = sync::load_pairs().iter().find(|p| p.local == folder).map(sync::cached_here).unwrap_or(0);
                        sync::set_kept(&folder, false).map(|shown| {
                            let after = sync::load_pairs().iter().find(|p| p.local == folder).map(sync::cached_here).unwrap_or(0);
                            (format!("{shown}: {} given back", sync::human(before.saturating_sub(after))), GREEN)
                        })
                    }
                    Job::SyncKeep(path, keep) => {
                        post = PostRefresh::Sync;
                        sync::set_kept(&path, keep).map(|shown| (if keep { format!("{shown} is kept here from now on.") } else { format!("{shown} is fetched when opened again.") }, GREEN))
                    }
                    Job::Blind(id, cmd) => {
                        post = PostRefresh::Home;
                        remote.send("POST", &format!("/home/api/commands/{id}/{cmd}"), None).map(|_| (format!("{id}: {cmd}"), GREEN))
                    }
                    Job::Light(id, cmd) => {
                        post = PostRefresh::Home;
                        remote.send("POST", &format!("/home/api/commands/{id}/{cmd}"), None).map(|_| (format!("{id}: {cmd}"), GREEN))
                    }
                    Job::Scene(id, name) => {
                        post = PostRefresh::Home;
                        remote.send("POST", &format!("/home/api/scenes/{id}/run"), None).map(|_| (format!("Scene «{name}» ran."), GREEN))
                    }
                    Job::RunShortcut(sc) => {
                        if sc.actions.iter().any(ShortcutAction::is_home) {
                            post = PostRefresh::Home;
                        }
                        let title = if sc.name.is_empty() { sc.key.clone() } else { sc.name.clone() };
                        shortcuts::run_with_remote(&sc, Some(&remote)).map(|notes| (format!("{title}: {}", notes.join(" · ")), GREEN))
                    }
                    Job::Revoke(id, all) => {
                        post = PostRefresh::Sessions;
                        remote
                            .send("DELETE", &if all { format!("/auth/admin/sessions/{id}") } else { format!("/auth/account/session/{id}") }, None)
                            .map(|_| (format!("Session {id} closed."), GREEN))
                    }
                    Job::ToggleAdmin(id, email) => {
                        post = PostRefresh::Users;
                        remote
                            .send("PATCH", &format!("/auth/admin/users/{id}"), None)
                            .map(|v| (format!("{email} is {}.", if v["is_admin"] == true { "an admin now" } else { "no longer an admin" }), GREEN))
                    }
                    Job::HostCheck => {
                        post = PostRefresh::Host;
                        remote.send("POST", "/auth/admin/host/check", None).map(|_| ("Looking for a newer TPCloud…".to_string(), ACCENT))
                    }
                    Job::HostUpdate => {
                        post = PostRefresh::Host;
                        remote.send("POST", "/auth/admin/host/update", None).map(|_| ("Updating the host: it restarts by itself.".to_string(), ACCENT))
                    }
                };
                let said = match said {
                    Err(e) if super::net::is_reauth(&e) => match remote.reauth_methods() {
                        Ok(m) if m["totp"] == true || m["password"] == true => {
                            data.lock().unwrap().reauth = Some((retry, m["totp"] != true));
                            post = PostRefresh::None;
                            Ok(("Confirm it's you to do that.".to_string(), ACCENT))
                        }
                        _ => Err(anyhow::anyhow!("That needs a passkey to confirm it's you: do it on the web or in the app.")),
                    },
                    other => other,
                };
                let (text, color) = match said {
                    Ok(m) => m,
                    Err(e) => (format!("{e:#}"), ORANGE),
                };
                if !text.is_empty() {
                    data.lock().unwrap().message = Some((text, color, Instant::now()));
                }
                match post {
                    PostRefresh::None => {}
                    PostRefresh::Files(cwd) => fetch_files(&remote, &data, Some(&cwd)),
                    PostRefresh::Shares => fetch_shares(&remote, &data),
                    PostRefresh::Sync => refresh_sync_cache(&data),
                    PostRefresh::Home => fetch_home(&remote, &data),
                    PostRefresh::Users => fetch_users(&remote, &data),
                    PostRefresh::Sessions => {
                        let admin = data.lock().unwrap().me["is_admin"] == true;
                        fetch_sessions(&remote, &data, admin);
                    }
                    PostRefresh::Host => fetch_host(&remote, &data),
                    PostRefresh::Section(sec) => refresh_section(&remote, &data, sec),
                }
                last_poll = Instant::now();
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {
                let sec = data.lock().unwrap().active_section;
                let interval = match sec {
                    Section::Home | Section::Server | Section::Sync => Duration::from_secs(4),
                    Section::Overview => Duration::from_secs(8),
                    Section::Shortcuts => Duration::from_secs(60),
                    _ => Duration::from_secs(15),
                };
                if last_poll.elapsed() >= interval {
                    refresh_section(&remote, &data, sec);
                    last_poll = Instant::now();
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => return,
        }
    }
}

fn current(app: &App) -> Section {
    app.sections[app.menu.selected().unwrap_or(0)]
}

/// What Files shows: the two roots, or the folder's entries, each with its full path.
fn file_rows(d: &Data) -> Vec<Value> {
    if d.cwd.is_empty() {
        let email = d.me["email"].as_str().or(d.network["email"].as_str()).unwrap_or("");
        return vec![
            serde_json::json!({"name": "Your files", "type": "directory", "path": format!("users/{email}")}),
            serde_json::json!({"name": "Shared", "type": "directory", "path": "shared"}),
        ];
    }
    d.files
        .iter()
        .map(|e| {
            let mut e = e.clone();
            e["path"] = Value::String(format!("{}/{}", d.cwd, e["name"].as_str().unwrap_or("")));
            e
        })
        .collect()
}

/// Where a file in the cloud shows on this computer, inside a folder on demand, and whether
/// it's kept here for good (uses cached `d.sync_pairs` — never touches disk in `draw`).
fn local_of(pairs: &[sync::Pair], remote: &str) -> Option<(std::path::PathBuf, bool)> {
    pairs.iter().filter(|p| p.on_demand).find_map(|p| {
        let rel = if remote == p.remote { String::new() } else { remote.strip_prefix(&format!("{}/", p.remote))?.to_string() };
        let kept = p.pinned.iter().any(|k| k.is_empty() || rel == *k || rel.starts_with(&format!("{k}/")));
        Some((if rel.is_empty() { p.local.clone() } else { p.local.join(&rel) }, kept))
    })
}

/// Up a folder from Files' current one ("" from a root).
fn parent_folder(d: &Data) -> String {
    let email = d.me["email"].as_str().or(d.network["email"].as_str()).unwrap_or("");
    if d.cwd == "shared" || d.cwd == format!("users/{email}") {
        return String::new();
    }
    d.cwd.rsplit_once('/').map(|(p, _)| p.to_string()).unwrap_or_default()
}

fn items_len(app: &App) -> usize {
    let d = app.data.lock().unwrap();
    match current(app) {
        Section::Files => file_rows(&d).len(),
        Section::Sync => d.sync_pairs.len(),
        Section::Shares => d.shares.len(),
        Section::Home => match app.home_tab {
            HomeTab::Blinds => d.blinds.len(),
            HomeTab::Lights => d.lights.len(),
            HomeTab::Scenes => d.scenes.len(),
        },
        Section::Shortcuts => d.shortcuts.len(),
        Section::Users => d.users.len(),
        Section::Sessions => d.sessions.len(),
        _ => 0,
    }
}

fn draft_rows(d: &Data, draft: &ShortcutDraft) -> Vec<DraftRow> {
    let mut rows = Vec::new();
    if !draft.actions.is_empty() {
        rows.push(DraftRow::Save);
    }
    for s in &d.scenes {
        let id = s["id"].as_i64().map(|n| n.to_string()).unwrap_or_default();
        let name = s["name"].as_str().unwrap_or("?").to_string();
        if !id.is_empty() {
            rows.push(DraftRow::Scene { id, name });
        }
    }
    for l in &d.lights {
        let id = l["id"].as_str().unwrap_or("").to_string();
        let name = l["name"].as_str().unwrap_or(&id).to_string();
        if !id.is_empty() {
            rows.push(DraftRow::Light { id, name });
        }
    }
    for b in &d.blinds {
        let id = b["id"].as_str().unwrap_or("").to_string();
        let name = b["name"].as_str().unwrap_or(&id).to_string();
        if !id.is_empty() {
            rows.push(DraftRow::Blind { id, name });
        }
    }
    rows
}

fn say(app: &App, text: &str, color: Color) {
    app.data.lock().unwrap().message = Some((text.to_string(), color, Instant::now()));
}

/// Sets `cwd` + `files_loading = true` synchronously BEFORE sending `Job::List` so the UI
/// transitions straight to `Loading…` and never flashes `Nothing here yet.`.
fn navigate_files(app: &mut App, target: String) {
    {
        let mut d = app.data.lock().unwrap();
        d.cwd = target.clone();
        d.files.clear();
        d.files_loading = !target.is_empty();
    }
    app.item.select(Some(0));
    if !target.is_empty() {
        let _ = app.jobs.send(Job::List(target));
    }
}

/// A key while something is being typed or confirmed in the footer.
fn handle_prompt(app: &mut App, key: KeyCode) {
    let Some((prompt, mut typed)) = app.prompt.take() else { return };
    let confirm = matches!(prompt, Prompt::Delete(..) | Prompt::Revoke(_) | Prompt::Unsync(..) | Prompt::DeleteShortcut(_));
    if confirm {
        if matches!(key, KeyCode::Char('y') | KeyCode::Char('Y')) {
            match prompt {
                Prompt::Delete(path, _) => {
                    let _ = app.jobs.send(Job::Delete(path));
                }
                Prompt::Revoke(token) => {
                    let _ = app.jobs.send(Job::Unshare(token));
                }
                Prompt::Unsync(id, _) => {
                    let _ = app.jobs.send(Job::SyncRemove(id));
                }
                Prompt::DeleteShortcut(key) => {
                    match shortcuts::remove(&key) {
                        Ok(true) => {
                            app.data.lock().unwrap().shortcuts = shortcuts::load();
                            say(app, &format!("Shortcut `{key}` deleted."), GREEN);
                        }
                        Ok(false) => say(app, "Shortcut not found.", ORANGE),
                        Err(e) => say(app, &format!("{e:#}"), ORANGE),
                    }
                }
                _ => unreachable!(),
            }
        }
        return;
    }
    match key {
        KeyCode::Esc => return,
        KeyCode::Backspace => {
            typed.pop();
        }
        KeyCode::Char(c) => typed.push(c),
        KeyCode::Enter => {
            let cwd = app.data.lock().unwrap().cwd.clone();
            let text = typed.trim().to_string();
            match prompt {
                Prompt::ShortcutKey => match shortcuts::validate_key(&text) {
                    Ok(valid_key) => {
                        app.prompt = Some((Prompt::ShortcutName(valid_key), String::new()));
                        return;
                    }
                    Err(e) => {
                        say(app, &format!("{e:#}"), ORANGE);
                        app.prompt = Some((Prompt::ShortcutKey, typed));
                        return;
                    }
                },
                Prompt::ShortcutName(key) => {
                    app.draft = Some(ShortcutDraft {
                        key,
                        name: text,
                        actions: Vec::new(),
                        picker: ListState::default().with_selected(Some(0)),
                    });
                    return;
                }
                Prompt::Mkdir if !text.is_empty() => {
                    let _ = app.jobs.send(Job::Mkdir(format!("{cwd}/{text}")));
                }
                Prompt::Rename(path) if !text.is_empty() => {
                    let _ = app.jobs.send(Job::Rename(path, text));
                }
                Prompt::Upload if !text.is_empty() => {
                    let file = std::path::PathBuf::from(match text.strip_prefix("~/") {
                        Some(rest) => format!("{}/{rest}", std::env::var("HOME").unwrap_or_default()),
                        None => text,
                    });
                    if file.is_file() {
                        let _ = app.jobs.send(Job::Upload(cwd, file));
                    } else {
                        say(app, "That isn't a file here.", ORANGE);
                    }
                }
                Prompt::AddSync => {
                    let _ = app.jobs.send(Job::SyncAdd(text));
                }
                Prompt::Reauth(job, password) if !text.is_empty() => {
                    let _ = app.jobs.send(Job::Reauth(typed.clone(), password, job));
                }
                _ => {}
            }
            return;
        }
        _ => {}
    }
    app.prompt = Some((prompt, typed));
}

/// Keys while building a new shortcut inside the Shortcuts tab.
fn handle_draft(app: &mut App, key: KeyCode) {
    let Some(mut draft) = app.draft.take() else { return };
    let rows = {
        let d = app.data.lock().unwrap();
        draft_rows(&d, &draft)
    };
    let n = rows.len().max(1);
    let i = draft.picker.selected().unwrap_or(0).min(n - 1);

    let save_draft = |app: &mut App, draft: ShortcutDraft| {
        if draft.actions.is_empty() {
            say(app, "Pick at least one action first.", ORANGE);
            app.draft = Some(draft);
            return;
        }
        let key_str = draft.key.clone();
        let sc = Shortcut { key: draft.key, name: draft.name, actions: draft.actions };
        match shortcuts::upsert(sc) {
            Ok(()) => {
                app.data.lock().unwrap().shortcuts = shortcuts::load();
                say(app, &format!("Shortcut `{key_str}` saved. Run with `tpcloud {key_str}`."), GREEN);
            }
            Err(e) => say(app, &format!("{e:#}"), ORANGE),
        }
    };

    match key {
        KeyCode::Esc => return,
        KeyCode::Up | KeyCode::Char('k') => draft.picker.select(Some((i + n - 1) % n)),
        KeyCode::Down | KeyCode::Char('j') => draft.picker.select(Some((i + 1) % n)),
        KeyCode::Backspace => {
            if draft.actions.pop().is_some() {
                say(app, "Removed last action.", DIM);
            }
        }
        KeyCode::Char('w') => {
            save_draft(app, draft);
            return;
        }
        _ => {
            if let Some(row) = rows.get(i).cloned() {
                match (row, key) {
                    (DraftRow::Save, KeyCode::Enter | KeyCode::Char(' ')) => {
                        save_draft(app, draft);
                        return;
                    }
                    (DraftRow::Scene { id, name }, KeyCode::Enter | KeyCode::Char(' ')) => {
                        draft.actions.push(ShortcutAction::Scene { id, label: Some(name.clone()) });
                        say(app, &format!("Added scene «{name}» (press w or Save to finish)."), GREEN);
                    }
                    (DraftRow::Light { id, name }, KeyCode::Enter | KeyCode::Char(' ') | KeyCode::Char('t')) => {
                        draft.actions.push(ShortcutAction::Light { id, op: "toggle".into(), label: Some(name.clone()) });
                        say(app, &format!("Added {name}: toggle."), GREEN);
                    }
                    (DraftRow::Light { id, name }, KeyCode::Char('o')) => {
                        draft.actions.push(ShortcutAction::Light { id, op: "on".into(), label: Some(name.clone()) });
                        say(app, &format!("Added {name}: on."), GREEN);
                    }
                    (DraftRow::Light { id, name }, KeyCode::Char('f')) => {
                        draft.actions.push(ShortcutAction::Light { id, op: "off".into(), label: Some(name.clone()) });
                        say(app, &format!("Added {name}: off."), GREEN);
                    }
                    (DraftRow::Blind { id, name }, KeyCode::Char('u')) => {
                        draft.actions.push(ShortcutAction::Blind { id, op: "up".into(), value: None, label: Some(name.clone()) });
                        say(app, &format!("Added {name}: up."), GREEN);
                    }
                    (DraftRow::Blind { id, name }, KeyCode::Char('d') | KeyCode::Enter) => {
                        draft.actions.push(ShortcutAction::Blind { id, op: "down".into(), value: None, label: Some(name.clone()) });
                        say(app, &format!("Added {name}: down."), GREEN);
                    }
                    (DraftRow::Blind { id, name }, KeyCode::Char('s')) => {
                        draft.actions.push(ShortcutAction::Blind { id, op: "stop".into(), value: None, label: Some(name.clone()) });
                        say(app, &format!("Added {name}: stop."), GREEN);
                    }
                    (DraftRow::Blind { id, name }, KeyCode::Char(c)) if c.is_ascii_digit() => {
                        let v = (c.to_digit(10).unwrap() * 10) as u8;
                        draft.actions.push(ShortcutAction::Blind { id, op: "set".into(), value: Some(v), label: Some(name.clone()) });
                        say(app, &format!("Added {name}: {v}%."), GREEN);
                    }
                    _ => {}
                }
            }
        }
    }
    app.draft = Some(draft);
}

/// false: quit.
fn handle(app: &mut App, key: KeyCode) -> bool {
    if app.prompt.is_some() {
        handle_prompt(app, key);
        return true;
    }
    if app.draft.is_some() {
        handle_draft(app, key);
        return true;
    }
    if matches!(key, KeyCode::Char('q')) {
        return false;
    }
    if !app.focused {
        let n = app.sections.len();
        let i = app.menu.selected().unwrap_or(0);
        match key {
            KeyCode::Up | KeyCode::Char('k') => app.menu.select(Some((i + n - 1) % n)),
            KeyCode::Down | KeyCode::Char('j') => app.menu.select(Some((i + 1) % n)),
            KeyCode::Enter | KeyCode::Right | KeyCode::Char('l') if current(app) != Section::Overview => {
                app.focused = true;
                app.item.select(Some(0));
            }
            KeyCode::Esc => return false,
            _ => {}
        }
        return true;
    }
    let section = current(app);
    // Home: Tab / BackTab / [ / ] switches between Blinds, Lights and Scenes.
    if section == Section::Home {
        match key {
            KeyCode::Tab | KeyCode::Char(']') => {
                app.home_tab = app.home_tab.next();
                app.item.select(Some(0));
                return true;
            }
            KeyCode::BackTab | KeyCode::Char('[') => {
                app.home_tab = app.home_tab.prev();
                app.item.select(Some(0));
                return true;
            }
            _ => {}
        }
    }
    let n = items_len(app).max(1);
    let i = app.item.selected().unwrap_or(0).min(n - 1);
    let selected = |app: &App| -> Value {
        let d = app.data.lock().unwrap();
        match current(app) {
            Section::Files => file_rows(&d).get(i).cloned(),
            Section::Shares => d.shares.get(i).cloned(),
            Section::Home => match app.home_tab {
                HomeTab::Blinds => d.blinds.get(i).cloned(),
                HomeTab::Lights => d.lights.get(i).cloned(),
                HomeTab::Scenes => d.scenes.get(i).cloned(),
            },
            Section::Users => d.users.get(i).cloned(),
            Section::Sessions => d.sessions.get(i).cloned(),
            _ => None,
        }
        .unwrap_or(Value::Null)
    };
    // Files: left/backspace goes up a folder before it leaves the section.
    if section == Section::Files && matches!(key, KeyCode::Left | KeyCode::Char('h') | KeyCode::Backspace) {
        let (cwd, parent) = {
            let d = app.data.lock().unwrap();
            (d.cwd.clone(), parent_folder(&d))
        };
        if cwd.is_empty() {
            app.focused = false;
        } else {
            navigate_files(app, parent);
        }
        return true;
    }
    match (section, key) {
        (_, KeyCode::Esc | KeyCode::Left | KeyCode::Char('h')) => app.focused = false,
        (_, KeyCode::Up | KeyCode::Char('k')) => app.item.select(Some((i + n - 1) % n)),
        (_, KeyCode::Down | KeyCode::Char('j')) => app.item.select(Some((i + 1) % n)),
        (Section::Files, KeyCode::Enter | KeyCode::Right | KeyCode::Char('l')) => {
            let e = selected(app);
            let path = e["path"].as_str().unwrap_or("").to_string();
            if e["type"] == "directory" {
                navigate_files(app, path);
            } else if !path.is_empty() {
                let _ = app.jobs.send(Job::Download(path, e["name"].as_str().unwrap_or("file").to_string()));
            }
        }
        (Section::Files, KeyCode::Char('d')) => {
            let e = selected(app);
            if e["type"] == "file" {
                let _ = app.jobs.send(Job::Download(e["path"].as_str().unwrap_or("").to_string(), e["name"].as_str().unwrap_or("file").to_string()));
            } else {
                say(app, "Folders: sync them (Sync → a) or download them from the web.", ORANGE);
            }
        }
        (Section::Files, KeyCode::Char(c @ ('x' | 'r' | 's'))) => {
            let in_root = app.data.lock().unwrap().cwd.is_empty();
            let e = selected(app);
            let (path, name) = (e["path"].as_str().unwrap_or("").to_string(), e["name"].as_str().unwrap_or("").to_string());
            if in_root || path.is_empty() {
                say(app, "Open a folder first.", ORANGE);
            } else {
                match c {
                    'x' => app.prompt = Some((Prompt::Delete(path, name), String::new())),
                    'r' => app.prompt = Some((Prompt::Rename(path), name)),
                    _ => {
                        let _ = app.jobs.send(Job::Share(path));
                    }
                }
            }
        }
        (Section::Files, KeyCode::Char('o')) => {
            let path = selected(app)["path"].as_str().unwrap_or("").to_string();
            let found = {
                let d = app.data.lock().unwrap();
                local_of(&d.sync_pairs, &path)
            };
            match found {
                Some((local, kept)) => {
                    let _ = app.jobs.send(Job::SyncKeep(local, !kept));
                }
                None => say(app, "Only inside a folder on demand (Sync → a, then m).", ORANGE),
            }
        }
        (Section::Files, KeyCode::Char(c @ ('n' | 'u'))) => {
            if app.data.lock().unwrap().cwd.is_empty() {
                say(app, "Open a folder first.", ORANGE);
            } else {
                app.prompt = Some((if c == 'n' { Prompt::Mkdir } else { Prompt::Upload }, String::new()));
            }
        }
        (Section::Sync, KeyCode::Char('a')) => app.prompt = Some((Prompt::AddSync, "~/TPCloud".into())),
        (Section::Sync, KeyCode::Char('n')) => {
            say(app, "Syncing every folder…", ACCENT);
            let _ = app.jobs.send(Job::SyncNow);
        }
        (Section::Sync, KeyCode::Char('p')) => {
            let paused = app.data.lock().unwrap().sync_pairs.iter().any(|p| p.paused);
            let _ = app.jobs.send(Job::SyncPause(!paused));
        }
        (Section::Sync, KeyCode::Char('m')) => {
            let pair = app.data.lock().unwrap().sync_pairs.get(i).cloned();
            if let Some(p) = pair {
                if !p.on_demand && !sync::demand_possible() {
                    say(app, "This computer can't mount folders on demand.", ORANGE);
                } else {
                    let _ = app.jobs.send(Job::SyncMode(p.local, !p.on_demand));
                }
            }
        }
        (Section::Sync, KeyCode::Char('f')) => {
            let pair = app.data.lock().unwrap().sync_pairs.get(i).cloned();
            if let Some(p) = pair {
                if p.on_demand {
                    let _ = app.jobs.send(Job::SyncFree(p.local));
                } else {
                    say(app, "A full copy keeps everything here: m makes it on demand.", ORANGE);
                }
            }
        }
        (Section::Sync, KeyCode::Char('x')) => {
            let pair = app.data.lock().unwrap().sync_pairs.get(i).cloned();
            if let Some(p) = pair {
                app.prompt = Some((Prompt::Unsync(p.id, sync::pretty(&p.local)), String::new()));
            }
        }
        (Section::Shares, KeyCode::Char('x')) => {
            if let Some(token) = selected(app)["token"].as_str() {
                app.prompt = Some((Prompt::Revoke(token.to_string()), String::new()));
            }
        }
        (Section::Shares, KeyCode::Char('c') | KeyCode::Enter) => {
            if let Some(url) = selected(app)["url"].as_str() {
                let url = &full_url(&app.data.lock().unwrap().network["last_address"].as_str().unwrap_or("").to_string(), url);
                let copied = copy_to_clipboard(url);
                say(app, &format!("{url}{}", if copied { "  (copied)" } else { "" }), GREEN);
            }
        }
        (Section::Home, key) => match app.home_tab {
            HomeTab::Blinds => match key {
                KeyCode::Char(c @ ('u' | 'd' | 's')) => {
                    if let Some(id) = selected(app)["id"].as_str() {
                        let cmd = match c {
                            'u' => "up",
                            'd' => "down",
                            _ => "stop",
                        };
                        let _ = app.jobs.send(Job::Blind(id.to_string(), cmd.into()));
                    }
                }
                KeyCode::Char(c) if c.is_ascii_digit() => {
                    if let Some(id) = selected(app)["id"].as_str() {
                        let pos = c.to_digit(10).unwrap() * 10;
                        let _ = app.jobs.send(Job::Blind(id.to_string(), format!("set/{}", if c == '0' { 0 } else { pos })));
                    }
                }
                _ => {}
            },
            HomeTab::Lights => {
                let op = match key {
                    KeyCode::Enter | KeyCode::Char(' ') | KeyCode::Char('t') => Some("toggle"),
                    KeyCode::Char('o') => Some("on"),
                    KeyCode::Char('f') => Some("off"),
                    _ => None,
                };
                if let Some(op) = op {
                    if let Some(id) = selected(app)["id"].as_str().map(str::to_string) {
                        // Optimistically reflect the new state right away while the command flies.
                        {
                            let mut d = app.data.lock().unwrap();
                            if let Some(l) = d.lights.iter_mut().find(|l| l["id"].as_str() == Some(&id)) {
                                let next_on = match op {
                                    "on" => true,
                                    "off" => false,
                                    _ => !(l["state"]["on"] == true),
                                };
                                if l["state"].is_object() {
                                    l["state"]["on"] = Value::Bool(next_on);
                                }
                            }
                        }
                        let _ = app.jobs.send(Job::Light(id, op.into()));
                    }
                }
            }
            HomeTab::Scenes => {
                if matches!(key, KeyCode::Enter | KeyCode::Char(' ')) {
                    let s = selected(app);
                    if let Some(id) = s["id"].as_i64() {
                        let name = s["name"].as_str().unwrap_or("scene").to_string();
                        say(app, &format!("Running «{name}»…"), ACCENT);
                        let _ = app.jobs.send(Job::Scene(id, name));
                    }
                }
            }
        },
        (Section::Shortcuts, KeyCode::Enter | KeyCode::Char(' ')) => {
            let sc = app.data.lock().unwrap().shortcuts.get(i).cloned();
            if let Some(sc) = sc {
                let label = if sc.name.is_empty() { sc.key.clone() } else { sc.name.clone() };
                say(app, &format!("Running «{label}»…"), ACCENT);
                let _ = app.jobs.send(Job::RunShortcut(sc));
            }
        }
        (Section::Shortcuts, KeyCode::Char('a') | KeyCode::Char('n')) => {
            // Make sure we have fresh Home devices/scenes for the picker.
            let _ = app.jobs.send(Job::RefreshSection(Section::Home));
            app.prompt = Some((Prompt::ShortcutKey, String::new()));
        }
        (Section::Shortcuts, KeyCode::Char('x')) => {
            let key_opt = app.data.lock().unwrap().shortcuts.get(i).map(|s| s.key.clone());
            if let Some(k) = key_opt {
                app.prompt = Some((Prompt::DeleteShortcut(k), String::new()));
            }
        }
        (Section::Users, KeyCode::Char('a')) => {
            let u = selected(app);
            if let (Some(id), Some(email)) = (u["id"].as_i64(), u["email"].as_str()) {
                let _ = app.jobs.send(Job::ToggleAdmin(id, email.to_string()));
            }
        }
        (Section::Sessions, KeyCode::Char('r')) => {
            let s = selected(app);
            let all = app.data.lock().unwrap().me["is_admin"] == true;
            if s["current"] == true {
                app.data.lock().unwrap().message = Some(("That's this one: `tpcloud logout` instead.".into(), ORANGE, Instant::now()));
            } else if let Some(id) = s["id"].as_i64() {
                let _ = app.jobs.send(Job::Revoke(id, all));
            }
        }
        (Section::Server, KeyCode::Char('c')) => {
            let _ = app.jobs.send(Job::HostCheck);
        }
        (Section::Server, KeyCode::Char('u')) => {
            let _ = app.jobs.send(Job::HostUpdate);
        }
        _ => {}
    }
    true
}

fn draw(f: &mut Frame, app: &mut App, network: &Value) {
    let rows = Layout::default().direction(Direction::Vertical).constraints([Constraint::Length(3), Constraint::Min(5), Constraint::Length(1)]).split(f.area());
    let cols = Layout::default().direction(Direction::Horizontal).constraints([Constraint::Length(20), Constraint::Min(30)]).split(rows[1]);
    let d = app.data.lock().unwrap();
    // Header.
    let header = Line::from(vec![
        Span::styled(" TPCloud ", Style::default().fg(ACCENT).add_modifier(Modifier::BOLD)),
        Span::styled(network["name"].as_str().unwrap_or("").to_string(), Style::default().add_modifier(Modifier::BOLD)),
        Span::styled(format!("  {}", d.card["version"].as_str().unwrap_or("")), Style::default().fg(DIM)),
        Span::styled(format!("  {}", d.me["email"].as_str().or(network["email"].as_str()).unwrap_or("")), Style::default().fg(DIM)),
    ]);
    f.render_widget(Paragraph::new(header).block(Block::default().borders(Borders::BOTTOM).border_style(Style::default().fg(DIM))), rows[0]);
    // Menu.
    let items: Vec<ListItem> = app.sections.iter().map(|s| ListItem::new(format!(" {}", s.title()))).collect();
    let menu = List::new(items).block(frame("Menu", !app.focused)).highlight_style(Style::default().fg(Color::Black).bg(ACCENT).add_modifier(Modifier::BOLD));
    f.render_stateful_widget(menu, cols[0], &mut app.menu);
    // Content.
    let section = current(app);
    let area = cols[1];
    match section {
        Section::Overview => {
            let modules: Vec<&str> = d.me["modules"]
                .as_array()
                .or_else(|| d.card["modules"].as_array())
                .into_iter()
                .flatten()
                .filter_map(|m| m.as_str())
                .collect();
            let account = if d.me_loaded {
                format!("{}{}", d.me["email"].as_str().unwrap_or(""), if d.me["is_admin"] == true { "  (admin)" } else { "" })
            } else {
                network["email"].as_str().map(|e| format!("{e}  (loading…)")).unwrap_or_else(|| "Loading…".into())
            };
            let mut lines = vec![
                kv("Network   ", network["name"].as_str().unwrap_or("")),
                kv("Address   ", network["last_address"].as_str().unwrap_or("")),
                kv("Account   ", &account),
                kv("Modules   ", &if modules.is_empty() { "none".into() } else { modules.join(", ") }),
                kv("Version   ", d.card["version"].as_str().unwrap_or("")),
                kv("Shortcuts ", &if d.shortcuts.is_empty() { "none (Shortcuts → a)".into() } else { format!("{} saved (`tpcloud <key>`)", d.shortcuts.len()) }),
            ];
            if modules.contains(&"store") {
                let synced = if !d.sync_loaded {
                    "Loading…".to_string()
                } else if d.sync_pairs.is_empty() {
                    "no folder yet (Sync → a)".to_string()
                } else {
                    d.sync_pairs.iter().map(|p| sync::pretty(&p.local)).collect::<Vec<_>>().join(", ")
                };
                lines.push(kv("Synced    ", &synced));
            }
            if d.host["available"] == true {
                lines.push(Line::styled(format!("TPCloud {} is out: Server → u", d.host["latest"].as_str().unwrap_or("")), Style::default().fg(ACCENT)));
            }
            f.render_widget(Paragraph::new(lines).block(frame("Overview", false)).wrap(Wrap { trim: true }), area);
        }
        Section::Files => {
            let rows = file_rows(&d);
            let title = if d.cwd.is_empty() { "Files".to_string() } else { format!("Files · {}", sync::remote_label(&d.cwd)) };
            let loading = !d.cwd.is_empty() && d.files_loading;
            let lines: Vec<Line<'static>> = if loading {
                Vec::new()
            } else {
                rows.iter()
                    .map(|e| {
                        let dir = e["type"] == "directory";
                        let size = e["size"].as_u64().map(human).unwrap_or_default();
                        let kept = local_of(&d.sync_pairs, e["path"].as_str().unwrap_or("")).is_some_and(|(_, k)| k);
                        Line::from(vec![
                            Span::styled(if kept { " ↓ " } else if dir { " ▸ " } else { "   " }, Style::default().fg(if kept { GREEN } else { ACCENT })),
                            Span::styled(format!("{:<40}", fit(e["name"].as_str().unwrap_or(""), 39)), if dir { Style::default().add_modifier(Modifier::BOLD) } else { Style::default() }),
                            Span::styled(format!("{size:>9}"), Style::default().fg(DIM)),
                        ])
                    })
                    .collect()
            };
            list(f, area, &title, app.focused, &mut app.item, lines, loading);
        }
        Section::Sync => {
            let pairs = &d.sync_pairs;
            let title = if d.sync_running || pairs.is_empty() || !d.sync_loaded { "Synced folders" } else { "Synced folders · service stopped" };
            let lines = pairs
                .iter()
                .map(|p| {
                    let st = d.sync_statuses.get(&p.id).cloned().unwrap_or(Value::Null);
                    let (dot, color, state) = if p.paused {
                        ("○", DIM, "paused".to_string())
                    } else if p.on_demand {
                        let kept = if p.pinned.is_empty() { String::new() } else { format!(" · {} kept", p.pinned.len()) };
                        match sync::demand_problem(p, &st) {
                            Some(problem) => ("●", ORANGE, format!("on demand · {problem}")),
                            None => ("●", GREEN, format!("on demand · {} here{kept}", sync::human(st["cached"].as_u64().unwrap_or(0)))),
                        }
                    } else if let Some(busy) = sync::progress_of(&st) {
                        ("●", ACCENT, busy)
                    } else if st["ok"] == false {
                        ("●", ORANGE, st["error"].as_str().unwrap_or("failed").to_string())
                    } else if let Some(at) = st["at"].as_i64() {
                        ("●", GREEN, format!("up to date · {}", sync::ago(at)))
                    } else {
                        ("●", ACCENT, "waiting for its first sync".to_string())
                    };
                    Line::from(vec![
                        Span::styled(format!(" {dot} "), Style::default().fg(color)),
                        Span::styled(format!("{:<22}", sync::pretty(&p.local)), Style::default().add_modifier(Modifier::BOLD)),
                        Span::styled(format!("⇄ {} · {:<14}", p.network_name, sync::remote_label(&p.remote)), Style::default().fg(DIM)),
                        Span::styled(format!("  {state}"), Style::default().fg(color)),
                    ])
                })
                .collect();
            list(f, area, title, app.focused, &mut app.item, lines, !d.sync_loaded);
        }
        Section::Shares => {
            let lines = d
                .shares
                .iter()
                .map(|sh| {
                    let mut flags = Vec::new();
                    if sh["has_password"] == true {
                        flags.push("password");
                    }
                    if sh["editable"] == true {
                        flags.push("editable");
                    }
                    Line::from(vec![
                        Span::styled(if sh["is_file"] == true { "   " } else { " ▸ " }, Style::default().fg(ACCENT)),
                        Span::raw(format!("{:<36}", fit(&sync::remote_label(sh["path"].as_str().unwrap_or("")), 35))),
                        Span::styled(full_url(d.network["last_address"].as_str().unwrap_or(""), sh["url"].as_str().unwrap_or("")), Style::default().fg(ACCENT)),
                        Span::styled(if flags.is_empty() { String::new() } else { format!("  {}", flags.join(" · ")) }, Style::default().fg(DIM)),
                    ])
                })
                .collect();
            list(f, area, "Share links", app.focused, &mut app.item, lines, !d.shares_loaded);
        }
        Section::Home => {
            let title = match app.home_tab {
                HomeTab::Blinds => format!("Home · [Blinds ({})]  Lights ({})  Scenes ({})", d.blinds.len(), d.lights.len(), d.scenes.len()),
                HomeTab::Lights => format!("Home · Blinds ({})  [Lights ({})]  Scenes ({})", d.blinds.len(), d.lights.len(), d.scenes.len()),
                HomeTab::Scenes => format!("Home · Blinds ({})  Lights ({})  [Scenes ({})]", d.blinds.len(), d.lights.len(), d.scenes.len()),
            };
            let lines = match app.home_tab {
                HomeTab::Blinds => d
                    .blinds
                    .iter()
                    .map(|b| {
                        let pos = b["state"]["position"].as_i64().map(|p| format!("{p:>3}%")).unwrap_or_else(|| "  —".into());
                        let online = b["connection"]["online"] == true;
                        let locked = if b["locked"] == true { "  locked" } else { "" };
                        Line::from(vec![
                            Span::styled(if online { " ● " } else { " ○ " }, Style::default().fg(if online { GREEN } else { DIM })),
                            Span::styled(format!("{:<8}", b["id"].as_str().unwrap_or("")), Style::default().fg(DIM)),
                            Span::raw(format!("{:<24}", fit(b["name"].as_str().unwrap_or(""), 23))),
                            Span::styled(pos, Style::default().fg(ACCENT)),
                            Span::styled(locked, Style::default().fg(ORANGE)),
                        ])
                    })
                    .collect(),
                HomeTab::Lights => d
                    .lights
                    .iter()
                    .map(|l| {
                        let online = l["connection"]["online"] == true;
                        let is_on = l["state"]["on"].as_bool();
                        let (dot, dot_color) = match (online, is_on) {
                            (false, _) => (" ○ ", DIM),
                            (true, Some(true)) => (" ● ", YELLOW),
                            (true, _) => (" ● ", GREEN),
                        };
                        let (state_text, state_color) = match is_on {
                            Some(true) => ("on ", YELLOW),
                            Some(false) => ("off", DIM),
                            None => ("—  ", DIM),
                        };
                        let locked = if l["locked"] == true { "  locked" } else { "" };
                        Line::from(vec![
                            Span::styled(dot, Style::default().fg(dot_color)),
                            Span::styled(format!("{:<8}", l["id"].as_str().unwrap_or("")), Style::default().fg(DIM)),
                            Span::raw(format!("{:<24}", fit(l["name"].as_str().unwrap_or(""), 23))),
                            Span::styled(state_text, Style::default().fg(state_color)),
                            Span::styled(locked, Style::default().fg(ORANGE)),
                        ])
                    })
                    .collect(),
                HomeTab::Scenes => d
                    .scenes
                    .iter()
                    .map(|s| {
                        let id = s["id"].as_i64().map(|n| n.to_string()).unwrap_or_else(|| "?".into());
                        let name = s["name"].as_str().unwrap_or("?");
                        let count = s["actions"].as_array().map(|a| a.len()).unwrap_or(0);
                        Line::from(vec![
                            Span::styled(" ✦ ", Style::default().fg(ACCENT)),
                            Span::styled(format!("{id:<5}"), Style::default().fg(DIM)),
                            Span::raw(format!("{:<28}", fit(name, 27))),
                            Span::styled(format!("{count} {}", if count == 1 { "action" } else { "actions" }), Style::default().fg(DIM)),
                        ])
                    })
                    .collect(),
            };
            list(f, area, &title, app.focused, &mut app.item, lines, !d.home_loaded);
        }
        Section::Shortcuts => {
            if let Some(draft) = app.draft.as_mut() {
                let inner = Layout::default().direction(Direction::Vertical).constraints([Constraint::Length(4), Constraint::Min(4)]).split(area);
                let steps = if draft.actions.is_empty() {
                    "None yet — pick scenes, lights or blinds below.".to_string()
                } else {
                    draft.actions.iter().map(ShortcutAction::summary).collect::<Vec<_>>().join(" · ")
                };
                let label = if draft.name.is_empty() { String::new() } else { format!("  {}", draft.name) };
                let header_lines = vec![
                    Line::from(vec![
                        Span::styled(" Key: ", Style::default().fg(DIM)),
                        Span::styled(format!("tpcloud {}", draft.key), Style::default().fg(ACCENT).add_modifier(Modifier::BOLD)),
                        Span::raw(label),
                    ]),
                    Line::from(vec![Span::styled(" Steps: ", Style::default().fg(DIM)), Span::raw(steps)]),
                ];
                f.render_widget(Paragraph::new(header_lines).block(frame("New shortcut", false)), inner[0]);
                let rows = draft_rows(&d, draft);
                let picker_lines: Vec<Line<'static>> = rows
                    .iter()
                    .map(|r| match r {
                        DraftRow::Save => Line::from(Span::styled(
                            format!(" ✓ Save shortcut `tpcloud {}` ({} step{})", draft.key, draft.actions.len(), if draft.actions.len() == 1 { "" } else { "s" }),
                            Style::default().fg(GREEN).add_modifier(Modifier::BOLD),
                        )),
                        DraftRow::Scene { id, name } => Line::from(vec![
                            Span::styled(" ✦ Scene  ", Style::default().fg(ACCENT)),
                            Span::raw(format!("{name} ")),
                            Span::styled(format!("#{id}"), Style::default().fg(DIM)),
                        ]),
                        DraftRow::Light { id, name } => Line::from(vec![
                            Span::styled(" ● Light  ", Style::default().fg(YELLOW)),
                            Span::styled(format!("{id:<7} "), Style::default().fg(DIM)),
                            Span::raw(name.clone()),
                            Span::styled("   (⏎ toggle · o on · f off)", Style::default().fg(DIM)),
                        ]),
                        DraftRow::Blind { id, name } => Line::from(vec![
                            Span::styled(" ▬ Blind  ", Style::default().fg(GREEN)),
                            Span::styled(format!("{id:<7} "), Style::default().fg(DIM)),
                            Span::raw(name.clone()),
                            Span::styled("   (u up · d down · s stop · 0–9 %)", Style::default().fg(DIM)),
                        ]),
                    })
                    .collect();
                list(f, inner[1], "Add actions", true, &mut draft.picker, picker_lines, !d.home_loaded && rows.is_empty());
            } else {
                let key_w = d.shortcuts.iter().map(|s| s.key.chars().count()).max().unwrap_or(2).max(2);
                let lines = d
                    .shortcuts
                    .iter()
                    .map(|s| {
                        let name = if s.name.is_empty() { String::new() } else { format!("{:<18} ", fit(&s.name, 17)) };
                        Line::from(vec![
                            Span::styled(format!(" {:<key_w$}  ", s.key), Style::default().fg(ACCENT).add_modifier(Modifier::BOLD)),
                            Span::raw(name),
                            Span::styled(s.summary(), Style::default().fg(DIM)),
                        ])
                    })
                    .collect();
                list(f, area, "Shortcuts · `tpcloud <key>`", app.focused, &mut app.item, lines, false);
            }
        }
        Section::Users => {
            let lines = d
                .users
                .iter()
                .map(|u| {
                    Line::from(vec![
                        Span::styled(if u["is_admin"] == true { " ● " } else { " ○ " }, Style::default().fg(if u["is_admin"] == true { ACCENT } else { DIM })),
                        Span::raw(format!("{:<34}", u["email"].as_str().unwrap_or(""))),
                        Span::styled(format!("{}{}", if u["is_admin"] == true { "admin  " } else { "" }, if u["totp_enabled"] == true { "2FA" } else { "" }), Style::default().fg(DIM)),
                    ])
                })
                .collect();
            list(f, area, "Accounts", app.focused, &mut app.item, lines, !d.users_loaded);
        }
        Section::Sessions => {
            let lines = d
                .sessions
                .iter()
                .map(|s| {
                    let who = s["user_email"].as_str().map(|e| format!("{e}  ")).unwrap_or_default();
                    Line::from(vec![
                        Span::raw(format!(" {who}{}", s["device"]["label"].as_str().or(s["device_info"].as_str()).unwrap_or("?"))),
                        Span::styled(format!("  {}", s["last_ip"].as_str().unwrap_or("")), Style::default().fg(DIM)),
                        Span::styled(if s["current"] == true { "  this one" } else { "" }, Style::default().fg(ACCENT)),
                    ])
                })
                .collect();
            list(f, area, "Sessions", app.focused, &mut app.item, lines, !d.sessions_loaded);
        }
        Section::Server => {
            if !d.host_loaded {
                f.render_widget(Paragraph::new(Line::styled(" Loading…", Style::default().fg(DIM))).block(frame("Server", app.focused)), area);
            } else {
                let h = &d.host;
                let state = match h["update"]["state"].as_str() {
                    Some(s @ ("checking" | "downloading" | "installing")) => Line::styled(format!("Updating ({s})…"), Style::default().fg(ACCENT)),
                    Some("failed") => Line::styled(format!("The last update failed: {}", h["update"]["detail"].as_str().unwrap_or("")), Style::default().fg(ORANGE)),
                    _ if h["available"] == true => Line::styled(format!("TPCloud {} is out: press u to update", h["latest"].as_str().unwrap_or("")), Style::default().fg(ACCENT)),
                    _ => Line::styled("This is the latest version.", Style::default().fg(DIM)),
                };
                let lines = vec![kv("Version ", h["version"].as_str().unwrap_or("")), kv("Newest  ", h["latest"].as_str().unwrap_or("—")), Line::raw(""), state];
                f.render_widget(Paragraph::new(lines).block(frame("Server", app.focused)), area);
            }
        }
    }
    // Footer: prompt, draft hint, last action message, or section keys.
    let hint = if app.draft.is_some() {
        "↑↓ jk pick  ⏎/o/f/u/d/0–9 add step  ⌫ undo  w save  esc cancel"
    } else {
        match (app.focused, section) {
            (false, _) => "↑↓ jk choose  ⏎ l open  q quit",
            (true, Section::Files) => "jk move  l open  h up  d download  u upload  n folder  r rename  s share  o keep here  x delete",
            (true, Section::Sync) => "jk folder  a add  m on demand/full copy  f free up space  n sync now  p pause  x stop syncing  ← h",
            (true, Section::Shares) => "jk link  c copy  x revoke  ← h back   (new ones: Files → s)",
            (true, Section::Home) => match app.home_tab {
                HomeTab::Blinds => "↑↓ blind  u up  d down  s stop  0–9 position  Tab lights/scenes  ← h back",
                HomeTab::Lights => "↑↓ light  ⏎/space toggle  o on  f off  Tab scenes/blinds  ← h back",
                HomeTab::Scenes => "↑↓ scene  ⏎/space run  Tab blinds/lights  ← h back",
            },
            (true, Section::Shortcuts) => "↑↓ shortcut  ⏎/space run  a new  x delete  ← h back",
            (true, Section::Users) => "↑↓ account  a admin on/off  ← h back   (add/remove: tpcloud users)",
            (true, Section::Sessions) => "↑↓ session  r close it  ← h back",
            (true, Section::Server) => "c look for updates  u update the host  ← h back",
            (true, Section::Overview) => "← h back",
        }
    };
    let prompt = app.prompt.as_ref().map(|(p, typed)| match p {
        Prompt::Mkdir => format!(" New folder's name: {typed}▏  (⏎ make it, esc cancel)"),
        Prompt::Rename(_) => format!(" New name: {typed}▏  (⏎ rename, esc cancel)"),
        Prompt::Upload => format!(" File to send here: {typed}▏  (⏎ send, esc cancel)"),
        Prompt::AddSync => format!(" Folder to show your files in: {typed}▏  (⏎ start, esc cancel)"),
        Prompt::Delete(_, name) => format!(" Delete {name} for good? y / anything else keeps it"),
        Prompt::Revoke(_) => " Revoke this link (it stops opening)? y / anything else keeps it".to_string(),
        Prompt::Unsync(_, folder) => format!(" Stop syncing {folder} (its files stay)? y / anything else keeps it"),
        Prompt::ShortcutKey => format!(" Shortcut key (e.g. 1, dormir): {typed}▏  (⏎ next, esc cancel)"),
        Prompt::ShortcutName(k) => format!(" Label for `{k}` (optional): {typed}▏  (⏎ pick actions, esc cancel)"),
        Prompt::DeleteShortcut(k) => format!(" Delete shortcut `{k}`? y / anything else keeps it"),
        Prompt::Reauth(_, password) => format!(
            " Confirm it's you. {}: {}▏  (⏎ confirm, esc cancel)",
            if *password { "Your password" } else { "Code from your authenticator" },
            "•".repeat(typed.chars().count())
        ),
    });
    let footer = match (prompt, d.message.as_ref().filter(|m| m.2.elapsed() < Duration::from_secs(5))) {
        (Some(text), _) => Line::from(Span::styled(text, Style::default().fg(ACCENT).add_modifier(Modifier::BOLD))),
        (None, m) => match m {
            Some((text, color, _)) => Line::from(Span::styled(format!(" {text}"), Style::default().fg(*color))),
            None => Line::from(Span::styled(format!(" {hint}"), Style::default().fg(DIM))),
        },
    };
    f.render_widget(Paragraph::new(footer), rows[2]);
}

/// Puts a link on the clipboard, with whichever tool this computer has.
fn copy_to_clipboard(text: &str) -> bool {
    let tools: &[(&str, &[&str])] = &[("pbcopy", &[]), ("wl-copy", &[]), ("xclip", &["-selection", "clipboard"]), ("xsel", &["--clipboard", "--input"])];
    tools.iter().any(|(tool, args)| {
        std::process::Command::new(tool)
            .args(*args)
            .stdin(std::process::Stdio::piped())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
            .and_then(|mut child| {
                if let Some(mut stdin) = child.stdin.take() {
                    std::io::Write::write_all(&mut stdin, text.as_bytes())?;
                }
                child.wait()
            })
            .is_ok_and(|s| s.success())
    })
}

fn frame(title: &str, focused: bool) -> Block<'_> {
    Block::default()
        .borders(Borders::ALL)
        .border_type(BorderType::Rounded)
        .border_style(Style::default().fg(if focused { ACCENT } else { DIM }))
        .title(Span::styled(format!(" {title} "), Style::default().add_modifier(Modifier::BOLD)))
}

/// A server without its public address set answers share links as a path: made whole here.
fn full_url(base: &str, url: &str) -> String {
    if url.starts_with('/') {
        format!("{}{url}", base.trim_end_matches('/'))
    } else {
        url.to_string()
    }
}

/// At most `width` characters, «…» in the middle of what doesn't fit.
fn fit(text: &str, width: usize) -> String {
    let chars: Vec<char> = text.chars().collect();
    if chars.len() <= width {
        return text.to_string();
    }
    let keep = width.saturating_sub(1);
    let head: String = chars[..keep / 2 + keep % 2].iter().collect();
    let tail: String = chars[chars.len() - keep / 2..].iter().collect();
    format!("{head}…{tail}")
}

fn human(bytes: u64) -> String {
    match bytes {
        0..=1023 => format!("{bytes} B"),
        1024..=1_048_575 => format!("{:.0} KB", bytes as f64 / 1024.0),
        1_048_576..=1_073_741_823 => format!("{:.1} MB", bytes as f64 / 1_048_576.0),
        _ => format!("{:.1} GB", bytes as f64 / 1_073_741_824.0),
    }
}

fn kv<'a>(k: &'a str, v: &str) -> Line<'a> {
    Line::from(vec![Span::styled(k, Style::default().fg(DIM)), Span::raw(v.to_string())])
}

fn list(f: &mut Frame, area: Rect, title: &str, focused: bool, state: &mut ListState, lines: Vec<Line<'static>>, loading: bool) {
    let empty = lines.is_empty();
    let items: Vec<ListItem> = if loading && empty {
        vec![ListItem::new(Line::styled(" Loading…", Style::default().fg(DIM)))]
    } else if empty {
        vec![ListItem::new(Line::styled(" Nothing here yet.", Style::default().fg(DIM)))]
    } else {
        lines.into_iter().map(ListItem::new).collect()
    };
    let widget = List::new(items).block(frame(title, focused)).highlight_style(if focused && !empty { Style::default().fg(Color::Black).bg(ACCENT) } else { Style::default() });
    f.render_stateful_widget(widget, area, state);
}
