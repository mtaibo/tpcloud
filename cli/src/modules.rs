//! External modules: apps that live in a repository of their own and plug into this server, served
//! on the same address under `/<name>`, behind the same sign-in, run by the same supervisor.
//!
//! A module is a GitHub release with `tpcloud-module.tar.gz` (its own files and its manifest,
//! `tpcloud-module.json`) and `SHA256SUMS`, or a folder on this machine while it's being made.
//! The manifest says what to download from elsewhere (upstream builds, checked by sha256), which
//! processes to run, which paths the gateway sends to them and with which sign-in, which folders it
//! keeps things in, and a setup command run after every start.
//!
//! - Code: /opt/tpcloud/modules/<name> (root's, readable). Replaced whole on an update.
//! - Data: /var/lib/tpcloud/modules/<name>, owned by the module's own system user
//!   (`tpcloud-<name>`), in the nightly backup minus what the manifest leaves out.
//! - Storage: big folders it asks for (a media library), by default on the files disk.
//! - What's installed, its ports and secrets: /var/lib/tpcloud/modules.json (root's only).
//!
//! The gateway learns who's asking from auth (`X-TPCloud-User`, `-User-Id`, `-Admin`, set by
//! `forward_auth` and stripped from what clients send), and a module asks auth for the list of
//! accounts with its own key (`X-TPCloud-Module-Key`, only on 127.0.0.1). One with `mcp` in its
//! manifest can also be used by the owner's AIs: Brain calls it with that same key.

use crate::client::releases;
use crate::rollback::{self, Scope};
use crate::services::{Service, Settings};
use crate::{envfile, harden, install, paths, platform, ui};
use anyhow::{bail, Context, Result};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::io::{Read, Write};
use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::process::Command;

pub const MANIFEST: &str = "tpcloud-module.json";
/// The release file a module's repository publishes.
pub const PACKAGE: &str = "tpcloud-module.tar.gz";
const SCHEMA: u64 = 1;
/// Where modules' processes listen (127.0.0.1 only), away from TPCloud's own 84xx.
const PORTS: std::ops::Range<u16> = 8500..9000;
/// Paths of TPCloud itself, and names that would read as part of it.
const RESERVED: [&str; 24] = [
    "auth", "login", "accounts", "store", "share", "photos", "home", "brain", "cloud", "trust", "setup", "ui", "api", "assets",
    "firmware", "modules", "module", "tpcloud", "well-known", "static", "admin", "server", "machines", "machine",
];
const TINTS: [&str; 10] = ["blue", "pink", "teal", "orange", "purple", "gray", "green", "red", "yellow", "indigo"];

// ── The manifest ────────────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, PartialEq)]
pub enum Auth {
    /// Anyone signed in.
    Session,
    /// Signed in and an admin.
    Admin,
    /// No sign-in at the gateway: the module checks (an app with its own accounts, a public link).
    Public,
}

#[derive(Debug, Clone)]
pub struct Artifact {
    pub name: String,
    pub url: String,
    pub sha256: String,
    /// `arm64`, `amd64` or none (any).
    pub arch: Option<String>,
    /// `tar` (any compression `tar` reads), `zip`, `deb` (a Debian package's files, for a system
    /// library an app needs, used through LD_LIBRARY_PATH without installing anything) or `file`
    /// (kept as it is, made executable, as `artifacts/<name>/<name>`).
    pub format: String,
    pub strip: u32,
}

#[derive(Debug, Clone)]
pub struct Storage {
    pub name: String,
    pub default: String,
    pub backup: bool,
    pub dirs: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct ModService {
    pub name: String,
    pub command: String,
    pub args: Vec<String>,
    pub env: BTreeMap<String, String>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Strip {
    Nothing,
    Module,
    Route,
}

#[derive(Debug, Clone)]
pub struct Route {
    /// Under the module's own prefix: `/api` is `/<name>/api`.
    pub path: String,
    pub service: String,
    pub auth: Auth,
    /// Whether it's reachable through the Cloudflare tunnel (streaming video isn't allowed there).
    pub tunnel: bool,
    /// What's taken off the path before passing it on: the module's prefix (`true`, the default),
    /// nothing (`false`: apps with a URL base of their own) or the whole route (`"route"`: apps
    /// that only work at the root, like qBittorrent's web UI).
    pub strip: Strip,
    /// A Content-Security-Policy of its own, for apps TPCloud's default would break.
    pub csp: Option<String>,
    /// Also at `http://<this server's IP>/<name><path>` with no TPCloud sign-in, for screens that
    /// can't do one (a TV's app): only from the home network and Tailscale, never the tunnel. The
    /// app behind it needs a sign-in of its own.
    pub lan: bool,
    /// The policy there, when it isn't `csp`.
    pub lan_csp: Option<String>,
}

/// Where a module answers what an AI asks it through Brain's `module` tool.
#[derive(Debug, Clone)]
pub struct Mcp {
    pub service: String,
    pub path: String,
}

#[derive(Debug, Clone)]
pub struct Manifest {
    pub name: String,
    pub title: String,
    pub description: String,
    pub version: String,
    /// `owner/repo` on GitHub, for one with no releases there: a computer with its checkout offers
    /// it in `tpcloud update` (see `client::checkouts`).
    pub repo: Option<String>,
    pub icon: String,
    pub tint: String,
    pub min_tpcloud: Option<String>,
    pub artifacts: Vec<Artifact>,
    pub storage: Vec<Storage>,
    pub services: Vec<ModService>,
    pub routes: Vec<Route>,
    /// A folder of the package served at `/<name>/` (to anyone signed in), its index.html for any
    /// path that isn't a file.
    pub web: Option<String>,
    pub web_auth: Auth,
    pub setup: Option<ModService>,
    pub mcp: Option<Mcp>,
    /// Folders of its data left out of the nightly backup (caches, transcodes).
    pub backup_exclude: Vec<String>,
    /// Served at an origin of its own, this port on the network's addresses (never through the
    /// tunnel), instead of /<name>/ on TPCloud's: what a page there does (a passkey's signature
    /// for one of the owner's computers) names that origin, so a script on TPCloud's origin (any
    /// other module's page) can't do it in its place.
    pub origin_port: Option<u16>,
}

/// The ports a module's own origin may take: none of TPCloud's (80, 443, 8080, 8081, 84xx) or the
/// modules' services (PORTS).
pub const ORIGIN_PORTS: std::ops::RangeInclusive<u16> = 8440..=8499;

fn is_name(s: &str) -> bool {
    (2..=24).contains(&s.len())
        && s.starts_with(|c: char| c.is_ascii_lowercase())
        && s.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
        && !s.ends_with('-')
}

/// A relative path inside something: no `..`, no leading `/`, plain characters.
fn is_rel_path(s: &str) -> bool {
    !s.is_empty()
        && !s.starts_with('/')
        && s.split('/').all(|p| !p.is_empty() && p != "." && p != "..")
        && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_./ ".contains(c))
}

/// Store's own folders on the files disk: everyone's files, shared ones and photos.
const STORE_ROOTS: [&str; 3] = ["users", "shared", "photos"];

/// `{files}/media`, `{data}/files` or `/srv/media`: a plain path, never onto Store's folders or out
/// of where it says (root gives that folder to the module's user on every start).
fn storage_default_ok(d: &str) -> bool {
    if let Some(rest) = d.strip_prefix("{files}/") {
        is_rel_path(rest) && rest.split('/').next().is_some_and(|top| !STORE_ROOTS.contains(&top) && !top.starts_with('.'))
    } else if let Some(rest) = d.strip_prefix("{data}/") {
        is_rel_path(rest)
    } else if let Some(rest) = d.strip_prefix('/') {
        is_rel_path(rest)
    } else {
        false
    }
}

fn is_route_path(s: &str) -> bool {
    s.starts_with('/') && s.len() > 1 && !s.ends_with('/') && s[1..].split('/').all(|p| !p.is_empty() && p != "." && p != "..") && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_./".contains(c))
}

fn text(v: &Value, key: &str) -> Result<String> {
    v.get(key).and_then(Value::as_str).map(str::to_string).with_context(|| format!("the manifest needs \"{key}\""))
}

fn opt_text(v: &Value, key: &str) -> Option<String> {
    v.get(key).and_then(Value::as_str).map(str::to_string).filter(|s| !s.is_empty())
}

fn list<'a>(v: &'a Value, key: &str) -> Result<Vec<&'a Value>> {
    match v.get(key) {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(Value::Array(items)) => Ok(items.iter().collect()),
        Some(_) => bail!("\"{key}\" must be a list"),
    }
}

fn strings(v: &Value, key: &str) -> Result<Vec<String>> {
    list(v, key)?.into_iter().map(|s| s.as_str().map(str::to_string).with_context(|| format!("\"{key}\" must be a list of strings"))).collect()
}

fn auth_of(v: &Value, key: &str, default: Auth) -> Result<Auth> {
    Ok(match v.get(key).and_then(Value::as_str) {
        None => default,
        Some("session") => Auth::Session,
        Some("admin") => Auth::Admin,
        Some("public") => Auth::Public,
        Some(other) => bail!("\"{key}\" is session, admin or public, not {other}"),
    })
}

fn service_of(v: &Value, what: &str) -> Result<ModService> {
    let name = text(v, "name").or_else(|_| if what == "setup" { Ok("setup".into()) } else { bail!("every service needs a \"name\"") })?;
    if !is_name(&name) {
        bail!("service name {name:?}: 2-24 lowercase letters, digits and -");
    }
    let mut env = BTreeMap::new();
    if let Some(map) = v.get("env").and_then(Value::as_object) {
        for (k, val) in map {
            if k.is_empty() || !k.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                bail!("{what} {name}: environment variable {k:?} has a strange name");
            }
            env.insert(k.clone(), val.as_str().with_context(|| format!("{what} {name}: {k} must be a string"))?.to_string());
        }
    }
    Ok(ModService { name, command: text(v, "command")?, args: strings(v, "args")?, env })
}

impl Manifest {
    pub fn parse(body: &str) -> Result<Manifest> {
        let v: Value = serde_json::from_str(body).context("the manifest isn't valid JSON")?;
        let schema = v.get("schema").and_then(Value::as_u64).unwrap_or(0);
        if schema != SCHEMA {
            bail!("the manifest is schema {schema}; this TPCloud reads schema {SCHEMA}");
        }
        let name = text(&v, "name")?;
        if !is_name(&name) || RESERVED.contains(&name.as_str()) {
            bail!("module name {name:?}: 2-24 lowercase letters, digits and -, and not one of TPCloud's own paths");
        }
        let version = text(&v, "version")?;
        if !crate::update::is_valid_version(&version) {
            bail!("version {version:?} isn't like 1.2.3");
        }
        let tint = opt_text(&v, "tint").unwrap_or_else(|| "gray".into());
        if !TINTS.contains(&tint.as_str()) {
            bail!("tint {tint:?} is one of {}", TINTS.join(", "));
        }
        let icon = opt_text(&v, "icon").unwrap_or_else(|| "app".into());
        if !icon.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-') {
            bail!("icon {icon:?}: a name of TPCloud's icons, like film or app");
        }

        let mut artifacts = Vec::new();
        for a in list(&v, "artifacts")? {
            let art = Artifact {
                name: text(a, "name")?,
                url: text(a, "url")?,
                sha256: text(a, "sha256")?.to_ascii_lowercase(),
                arch: opt_text(a, "arch"),
                format: opt_text(a, "format").unwrap_or_else(|| "tar".into()),
                strip: a.get("strip").and_then(Value::as_u64).unwrap_or(0) as u32,
            };
            if !is_name(&art.name) {
                bail!("artifact name {:?}: 2-24 lowercase letters, digits and -", art.name);
            }
            if !art.url.starts_with("https://") {
                bail!("artifact {}: only https downloads", art.name);
            }
            if art.sha256.len() != 64 || !art.sha256.bytes().all(|b| b.is_ascii_hexdigit()) {
                bail!("artifact {}: sha256 must be 64 hex characters", art.name);
            }
            if !["tar", "zip", "file", "deb"].contains(&art.format.as_str()) {
                bail!("artifact {}: format is tar, zip, deb or file", art.name);
            }
            if let Some(arch) = &art.arch {
                if !["arm64", "amd64"].contains(&arch.as_str()) {
                    bail!("artifact {}: arch is arm64 or amd64", art.name);
                }
            }
            artifacts.push(art);
        }

        let mut storage = Vec::new();
        for s in list(&v, "storage")? {
            let st = Storage {
                name: text(s, "name")?,
                default: opt_text(s, "default").unwrap_or_else(|| format!("{{files}}/{name}")),
                backup: s.get("backup").and_then(Value::as_bool).unwrap_or(true),
                dirs: strings(s, "dirs")?,
            };
            if !is_name(&st.name) {
                bail!("storage name {:?}: 2-24 lowercase letters, digits and -", st.name);
            }
            if let Some(bad) = st.dirs.iter().find(|d| !is_rel_path(d)) {
                bail!("storage {}: folder {bad:?} must be a plain relative path", st.name);
            }
            if !storage_default_ok(&st.default) {
                bail!(
                    "storage {}: default is {{files}}/<folder> (not Store's users, shared or photos), {{data}}/<folder> or an absolute path, with no . or ..",
                    st.name
                );
            }
            storage.push(st);
        }

        let services = list(&v, "services")?.into_iter().map(|s| service_of(s, "service")).collect::<Result<Vec<_>>>()?;
        let mut seen = std::collections::BTreeSet::new();
        for s in &services {
            if s.name == "setup" || !seen.insert(s.name.clone()) {
                bail!("service {:?} is there twice (or is named setup)", s.name);
            }
        }

        let web = opt_text(&v, "web");
        if let Some(w) = &web {
            if !is_rel_path(w) {
                bail!("web {w:?} must be a folder of the package");
            }
        }
        let web_auth = auth_of(&v, "web_auth", Auth::Session)?;

        let mut routes = Vec::new();
        for r in list(&v, "routes")? {
            let route = Route {
                path: text(r, "path")?,
                service: text(r, "service")?,
                auth: auth_of(r, "auth", Auth::Session)?,
                tunnel: r.get("tunnel").and_then(Value::as_bool).unwrap_or(true),
                strip: match r.get("strip") {
                    None | Some(Value::Bool(true)) => Strip::Module,
                    Some(Value::Bool(false)) => Strip::Nothing,
                    Some(Value::String(s)) if s == "route" => Strip::Route,
                    Some(other) => bail!("route strip is true, false or \"route\", not {other}"),
                },
                csp: opt_text(r, "csp"),
                lan: match r.get("lan") {
                    None => false,
                    Some(Value::Bool(b)) => *b,
                    Some(other) => bail!("route lan is true or false, not {other}"),
                },
                lan_csp: opt_text(r, "lan_csp"),
            };
            if !is_route_path(&route.path) {
                bail!("route {:?}: a path like /api (under /{name}), no trailing /", route.path);
            }
            if !services.iter().any(|s| s.name == route.service) {
                bail!("route {} goes to service {:?}, which isn't in \"services\"", route.path, route.service);
            }
            if route.lan && route.auth == Auth::Admin {
                bail!("route {}: one for admins can't be on the network with no sign-in", route.path);
            }
            for csp in route.csp.iter().chain(&route.lan_csp) {
                // Inside a quoted Caddyfile value: a quote ends it, a backslash escapes the closing
                // one (the policy would swallow the lines after it), `}` ends a block or completes a
                // placeholder (`{env.…}`), and control characters have no place in a header.
                if csp.chars().any(|c| matches!(c, '"' | '\\' | '}') || c.is_control()) {
                    bail!("route {}: csp can't have quotes, backslashes, braces or control characters", route.path);
                }
            }
            routes.push(route);
        }
        // Longest first: the gateway tries them in this order.
        routes.sort_by(|a, b| b.path.len().cmp(&a.path.len()));
        if routes.windows(2).any(|w| w[0].path == w[1].path) {
            bail!("two routes with the same path");
        }

        let setup = match v.get("setup") {
            None | Some(Value::Null) => None,
            Some(s) => Some(service_of(s, "setup")?),
        };
        let mcp = match v.get("mcp") {
            None | Some(Value::Null) => None,
            Some(m) => {
                let mcp = Mcp { service: text(m, "service")?, path: opt_text(m, "path").unwrap_or_else(|| "/mcp".into()) };
                if !services.iter().any(|s| s.name == mcp.service) {
                    bail!("mcp goes to service {:?}, which isn't in \"services\"", mcp.service);
                }
                if !is_route_path(&mcp.path) {
                    bail!("mcp path {:?}: a path like /mcp, no trailing /", mcp.path);
                }
                Some(mcp)
            }
        };
        let backup_exclude = match v.get("backup") {
            Some(b) => strings(b, "exclude")?,
            None => Vec::new(),
        };
        if let Some(bad) = backup_exclude.iter().find(|d| !is_rel_path(d)) {
            bail!("backup exclude {bad:?} must be a plain relative path inside the module's data");
        }

        let origin_port = match v.get("origin_port") {
            None | Some(Value::Null) => None,
            Some(p) => match p.as_u64().and_then(|p| u16::try_from(p).ok()).filter(|p| ORIGIN_PORTS.contains(p)) {
                Some(p) => Some(p),
                None => bail!("origin_port is a port from {} to {}, not {p}", ORIGIN_PORTS.start(), ORIGIN_PORTS.end()),
            },
        };
        if origin_port.is_some() && routes.iter().any(|r| r.lan) {
            bail!("a module at an origin of its own has no routes for the network with no sign-in");
        }

        let repo = opt_text(&v, "repo");
        if let Some(r) = &repo {
            let ok = |s: &str| !s.is_empty() && !s.starts_with(['.', '-']) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b));
            if !r.split_once('/').is_some_and(|(owner, name)| ok(owner) && ok(name)) {
                bail!("repo {r:?}: owner/repo on GitHub");
            }
        }

        Ok(Manifest {
            repo,
            title: opt_text(&v, "title").unwrap_or_else(|| name.clone()),
            description: opt_text(&v, "description").unwrap_or_default(),
            min_tpcloud: opt_text(&v, "min_tpcloud"),
            name,
            version,
            icon,
            tint,
            artifacts,
            storage,
            services,
            routes,
            web,
            web_auth,
            setup,
            mcp,
            backup_exclude,
            origin_port,
        })
    }

    pub fn read(dir: &Path) -> Result<Manifest> {
        let body = std::fs::read_to_string(dir.join(MANIFEST)).with_context(|| format!("no {MANIFEST} in {}", dir.display()))?;
        Manifest::parse(&body)
    }

    /// Its artifacts for this machine.
    fn artifacts_here(&self) -> Vec<&Artifact> {
        let arch = arch();
        self.artifacts.iter().filter(|a| a.arch.as_deref().map_or(true, |x| Some(x) == arch)).collect()
    }
}

fn arch() -> Option<&'static str> {
    match std::env::consts::ARCH {
        "aarch64" => Some("arm64"),
        "x86_64" => Some("amd64"),
        _ => None,
    }
}

// ── What's installed ────────────────────────────────────────────────────────────────────────

/// One installed module: where it came from and what this server gave it.
#[derive(Debug, Clone, Default)]
pub struct Installed {
    pub name: String,
    /// Where what's here came from: `owner/repo`, or a folder or .tar.gz on this machine.
    pub source: String,
    /// The repository its releases are looked for in, kept when a local build takes a release's
    /// place, so a newer release still finds its way in. Empty: only ever installed from here.
    pub upstream: String,
    /// Which local build this is (the start of its files' sha256); empty for a release.
    pub build: String,
    pub version: String,
    pub ports: BTreeMap<String, u16>,
    pub storage: BTreeMap<String, String>,
    pub secrets: BTreeMap<String, String>,
    /// Its key for auth's list of accounts.
    pub key: String,
}

impl Installed {
    /// `0.3.1`, or `0.3.1 (local build 1a2b3c4d5e6f)`.
    pub fn label(&self) -> String {
        crate::update::label(&self.version, &self.build)
    }
}

pub fn registry_file() -> PathBuf {
    paths::state_dir().join("modules.json")
}

pub fn code_root() -> PathBuf {
    paths::app_dir().join("modules")
}

pub fn code_dir(name: &str) -> PathBuf {
    code_root().join(name)
}

pub fn data_dir(name: &str) -> PathBuf {
    paths::state_dir().join("modules").join(name)
}

pub fn user_of(name: &str) -> String {
    format!("tpcloud-{name}")
}

fn map_of<T: Clone>(v: &Value, f: impl Fn(&Value) -> Option<T>) -> BTreeMap<String, T> {
    v.as_object().map(|m| m.iter().filter_map(|(k, x)| f(x).map(|x| (k.clone(), x))).collect()).unwrap_or_default()
}

pub fn installed() -> Vec<Installed> {
    let Ok(body) = std::fs::read_to_string(registry_file()) else { return Vec::new() };
    let Ok(v) = serde_json::from_str::<Value>(&body) else {
        eprintln!("tpcloud: {} is unreadable; no external modules", registry_file().display());
        return Vec::new();
    };
    v["modules"]
        .as_object()
        .map(|m| {
            m.iter()
                .filter(|(name, _)| is_name(name))
                .map(|(name, x)| entry_from(name, x))
                .collect()
        })
        .unwrap_or_default()
}

fn entry_json(m: &Installed) -> Value {
    json!({ "source": m.source, "upstream": m.upstream, "build": m.build, "version": m.version, "ports": m.ports, "storage": m.storage, "secrets": m.secrets, "key": m.key })
}

fn entry_from(name: &str, x: &Value) -> Installed {
    let source = x["source"].as_str().unwrap_or("").to_string();
    // Before 0.12 only the source was kept: a repository, or an absolute path.
    let upstream = x["upstream"].as_str().map(str::to_string).unwrap_or_else(|| if source.starts_with('/') { String::new() } else { source.clone() });
    Installed {
        name: name.to_string(),
        upstream,
        build: x["build"].as_str().unwrap_or("").to_string(),
        source,
        version: x["version"].as_str().unwrap_or("").to_string(),
        ports: map_of(&x["ports"], |p| p.as_u64().and_then(|p| u16::try_from(p).ok())),
        storage: map_of(&x["storage"], |s| s.as_str().map(str::to_string)),
        secrets: map_of(&x["secrets"], |s| s.as_str().map(str::to_string)),
        key: x["key"].as_str().unwrap_or("").to_string(),
    }
}

/// One module's entry as it was in `from`, a copy of the registry (gone, if it wasn't there).
pub fn put_entry_back(name: &str, from: &Path) -> Result<()> {
    let old: Value = std::fs::read_to_string(from).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
    let mut list = installed();
    list.retain(|m| m.name != name);
    if old["modules"][name].is_object() {
        list.push(entry_from(name, &old["modules"][name]));
    }
    save(&list)
}

/// Root's only, written whole.
fn write_private(path: &Path, value: &Value) -> Result<()> {
    let tmp = path.with_extension("tmp");
    {
        let mut f = std::fs::OpenOptions::new().create(true).write(true).truncate(true).mode_0600().open(&tmp)?;
        f.write_all(serde_json::to_string_pretty(value)?.as_bytes())?;
    }
    std::fs::rename(&tmp, path)?;
    Ok(())
}

fn save(list: &[Installed]) -> Result<()> {
    let mut modules = Map::new();
    for m in list {
        modules.insert(m.name.clone(), entry_json(m));
    }
    write_private(&registry_file(), &json!({ "modules": modules }))
}

/// What a module removed without --purge was given (its secrets match the data it left), so adding
/// it again picks up where it was.
fn removed_file(name: &str) -> PathBuf {
    paths::state_dir().join("modules-removed").join(format!("{name}.json"))
}

trait Mode0600 {
    fn mode_0600(&mut self) -> &mut Self;
}
impl Mode0600 for std::fs::OpenOptions {
    fn mode_0600(&mut self) -> &mut Self {
        use std::os::unix::fs::OpenOptionsExt;
        self.mode(0o600)
    }
}

fn random_hex(bytes: usize) -> Result<String> {
    let mut buf = vec![0u8; bytes];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut buf)?;
    Ok(buf.iter().map(|b| format!("{b:02x}")).collect())
}

/// A module with its manifest, as it's installed now.
pub struct Loaded {
    pub installed: Installed,
    pub manifest: Manifest,
}

pub fn loaded() -> Vec<Loaded> {
    installed()
        .into_iter()
        .filter_map(|i| match Manifest::read(&code_dir(&i.name)) {
            Ok(manifest) if manifest.name == i.name => Some(Loaded { installed: i, manifest }),
            Ok(_) => {
                eprintln!("tpcloud: module {}: its manifest names another module; skipped", i.name);
                None
            }
            Err(err) => {
                eprintln!("tpcloud: module {}: {err:#}; skipped", i.name);
                None
            }
        })
        .collect()
}

// ── Placeholders ────────────────────────────────────────────────────────────────────────────

/// What `{…}` in a manifest's commands, arguments and environment stand for.
pub struct Placeholders {
    pub values: BTreeMap<String, String>,
}

impl Placeholders {
    fn for_module(m: &Loaded, settings: &Settings, service: Option<&str>) -> Placeholders {
        let name = &m.installed.name;
        let mut values = BTreeMap::new();
        let code = code_dir(name);
        values.insert("code".into(), code.display().to_string());
        values.insert("artifacts".into(), code.join("artifacts").display().to_string());
        values.insert("data".into(), data_dir(name).display().to_string());
        values.insert("python".into(), paths::runtime_dir().join("python/bin/python3").display().to_string());
        values.insert("url".into(), settings.get("TPCLOUD_URL").unwrap_or("").trim_end_matches('/').to_string());
        values.insert("prefix".into(), format!("/{name}"));
        values.insert("auth".into(), format!("http://127.0.0.1:{}", crate::services::AUTH_PORT));
        values.insert("module_key".into(), m.installed.key.clone());
        for (svc, port) in &m.installed.ports {
            values.insert(format!("port:{svc}"), port.to_string());
        }
        if let Some(port) = service.and_then(|s| m.installed.ports.get(s)) {
            values.insert("port".into(), port.to_string());
        }
        for (st, path) in &m.installed.storage {
            values.insert(format!("storage:{st}"), path.clone());
        }
        for (k, v) in &m.installed.secrets {
            values.insert(format!("secret:{k}"), v.clone());
        }
        Placeholders { values }
    }

    /// `{name}` replaced; `{{` and `}}` are plain braces; anything unknown is an error.
    pub fn expand(&self, s: &str) -> Result<String> {
        let mut out = String::new();
        let mut rest = s;
        while let Some(i) = rest.find(['{', '}']) {
            out.push_str(&rest[..i]);
            let tail = &rest[i..];
            if tail.starts_with("{{") || tail.starts_with("}}") {
                out.push_str(&tail[..1]);
                rest = &tail[2..];
                continue;
            }
            if tail.starts_with('}') {
                bail!("a lone }} in {s:?} (write }}}} for a brace)");
            }
            let end = tail.find('}').with_context(|| format!("an unclosed {{ in {s:?}"))?;
            let key = &tail[1..end];
            let value = self.values.get(key).with_context(|| format!("{{{key}}} in {s:?} means nothing here"))?;
            out.push_str(value);
            rest = &tail[end + 1..];
        }
        out.push_str(rest);
        Ok(out)
    }
}

/// Secrets a manifest names as `{secret:x}`, made once at install and kept.
fn secrets_named(manifest: &Manifest) -> Vec<String> {
    let mut texts: Vec<&str> = Vec::new();
    for s in manifest.services.iter().chain(manifest.setup.iter()) {
        texts.push(&s.command);
        texts.extend(s.args.iter().map(String::as_str));
        texts.extend(s.env.values().map(String::as_str));
    }
    let mut names = std::collections::BTreeSet::new();
    for t in texts {
        let mut rest = t;
        while let Some(i) = rest.find("{secret:") {
            let tail = &rest[i + 8..];
            if let Some(end) = tail.find('}') {
                names.insert(tail[..end].to_string());
                rest = &tail[end..];
            } else {
                break;
            }
        }
    }
    names.into_iter().collect()
}

// ── The supervisor's side ───────────────────────────────────────────────────────────────────

/// Every module's processes, for `services::plan`. A module whose user can't be found doesn't run:
/// its processes never run as root or as TPCloud's own users.
pub fn services(settings: &Settings) -> Vec<Service> {
    let mut out = Vec::new();
    for m in loaded() {
        let name = m.installed.name.clone();
        let Some(ids) = harden::ids_of(&user_of(&name)) else {
            eprintln!("tpcloud: module {name}: system user {} missing; not started", user_of(&name));
            continue;
        };
        let runs: Vec<(&ModService, bool)> = m.manifest.services.iter().map(|s| (s, false)).chain(m.manifest.setup.iter().map(|s| (s, true))).collect();
        for (svc, oneshot) in runs {
            let ctx = Placeholders::for_module(&m, settings, Some(&svc.name));
            match service_for(&m, svc, &ctx, ids, oneshot) {
                Ok(s) => out.push(s),
                Err(err) => eprintln!("tpcloud: module {name}, {}: {err:#}; not started", svc.name),
            }
        }
    }
    out
}

fn service_for(m: &Loaded, svc: &ModService, ctx: &Placeholders, ids: (u32, u32), oneshot: bool) -> Result<Service> {
    let name = &m.installed.name;
    let data = data_dir(name);
    let mut env = BTreeMap::new();
    env.insert("PATH".into(), format!("{}:/usr/local/bin:/usr/bin:/bin", paths::runtime_dir().join("bin").display()));
    env.insert("HOME".into(), data.display().to_string());
    env.insert("LANG".into(), "C.UTF-8".into());
    env.insert("TPCLOUD_MODULE".into(), name.clone());
    env.insert("TPCLOUD_URL".into(), ctx.values["url"].clone());
    env.insert("TPCLOUD_PREFIX".into(), format!("/{name}"));
    env.insert("TPCLOUD_DATA".into(), data.display().to_string());
    env.insert("TPCLOUD_CODE".into(), code_dir(name).display().to_string());
    env.insert("TPCLOUD_AUTH_URL".into(), ctx.values["auth"].clone());
    env.insert("TPCLOUD_MODULE_KEY".into(), m.installed.key.clone());
    for (svc_name, port) in &m.installed.ports {
        env.insert(format!("TPCLOUD_PORT_{}", svc_name.to_ascii_uppercase().replace('-', "_")), port.to_string());
    }
    if let Some(port) = m.installed.ports.get(&svc.name) {
        env.insert("TPCLOUD_PORT".into(), port.to_string());
    }
    for (st, path) in &m.installed.storage {
        env.insert(format!("TPCLOUD_STORAGE_{}", st.to_ascii_uppercase().replace('-', "_")), path.clone());
    }
    for (k, v) in &svc.env {
        env.insert(k.clone(), ctx.expand(v)?);
    }
    Ok(Service {
        name: format!("{name}-{}", svc.name),
        program: PathBuf::from(ctx.expand(&svc.command)?),
        args: svc.args.iter().map(|a| ctx.expand(a)).collect::<Result<_>>()?,
        env,
        cwd: data,
        user: Some(ids),
        bind_low_ports: false,
        oneshot,
    })
}

/// Before the processes start: each module's user, folders and owners, the gateway's routes, the
/// card auth shows and the keys it checks. Run as root by the supervisor on every start.
pub fn prepare(settings: &Settings) -> Result<()> {
    let state = paths::state_dir();
    let (routes_dir, lan_dir) = (routes_dir(), lan_routes_dir());
    for dir in [&routes_dir, &lan_dir] {
        std::fs::create_dir_all(dir)?;
        for entry in std::fs::read_dir(dir)? {
            let path = entry?.path();
            if path.extension().is_some_and(|e| e == "caddy") {
                std::fs::remove_file(path)?;
            }
        }
    }
    std::fs::create_dir_all(state.join("modules"))?;
    set_mode(&state.join("modules"), 0o711);

    let mut cards = Vec::new();
    let mut keys = Map::new();
    let mut mcp = Map::new();
    let tunnel_host = tunnel_host(settings);
    let own = crate::network::own_origin_hosts(settings);
    let mut origin_ports = std::collections::BTreeSet::new();
    let mut sites = String::from("# Modules at origins of their own (written by the supervisor on every start)\n");
    for m in loaded() {
        let name = m.installed.name.clone();
        let user = user_of(&name);
        platform::accounts::ensure_group_and_user(&user, harden::ids_of(&user).is_some());
        let Some(ids) = harden::ids_of(&user) else {
            eprintln!("tpcloud: module {name}: couldn't make system user {user}");
            continue;
        };
        let data = data_dir(&name);
        std::fs::create_dir_all(&data)?;
        set_mode(&data, 0o700);
        harden::chown_tree(&data, ids);
        let places = Places::here(settings.get("EXTERNAL_DISK_PATH").map(str::to_string), &name);
        for st in &m.manifest.storage {
            let Some(path) = m.installed.storage.get(&st.name).map(PathBuf::from) else { continue };
            // What it says and where that really is (a link on the way could lead anywhere).
            let checked = storage_allowed(&path, &name, &places)
                .and_then(|_| resolved(&path))
                .and_then(|real| storage_allowed(&real, &name, &places))
                .and_then(|_| match path.symlink_metadata() {
                    Ok(meta) if meta.file_type().is_symlink() => bail!("{} is a link", path.display()),
                    _ => Ok(()),
                });
            if let Err(err) = checked {
                eprintln!("tpcloud: module {name}: storage {} left alone: {err:#}", st.name);
                continue;
            }
            // Backed up: readable (755, and the apps write 644/755), so a mirror of the files disk
            // copies it, also Store's, which runs as Store. Not backed up: the module's alone (750).
            // No setgid group trick: the service runs with RestrictSUIDSGID, which refuses it.
            let owner = ids;
            let mode = if st.backup { 0o755 } else { 0o750 };
            std::fs::create_dir_all(&path)?;
            harden::chown_tree_once(&path, owner, &[]);
            // On the folder itself, never through a link put there meanwhile.
            let top = std::fs::OpenOptions::new().read(true).custom_flags(libc::O_NOFOLLOW | libc::O_DIRECTORY).open(&path);
            if let Err(err) = top.and_then(|f| f.set_permissions(std::fs::Permissions::from_mode(mode))) {
                eprintln!("tpcloud: module {name}: storage {}: {err}", st.name);
            }
            // Every folder on the way is the module's too (not their contents: a library can be
            // big, and the module owns what it writes there).
            for dir in &st.dirs {
                if let Err(err) = own_dirs_under(&path, dir, owner, mode) {
                    eprintln!("tpcloud: module {name}: storage {}, folder {dir}: {err}", st.name);
                }
            }
        }
        let routes = match m.manifest.origin_port {
            Some(port) if origin_ports.insert(port) => {
                sites.push_str(&origin_sites(&m, port, &own));
                to_own_origin(&m, port, &own, tunnel_host.as_deref())
            }
            Some(port) => {
                eprintln!("tpcloud: module {name}: port {port} is another module's origin already, so it isn't served");
                format!("# Module {name}: port {port} is another module's origin\nhandle /{name}/* {{\n\trespond 404\n}}\n")
            }
            None => caddy_routes(&m, tunnel_host.as_deref()),
        };
        std::fs::write(routes_dir.join(format!("{name}.caddy")), routes)?;
        if let Some(lan) = lan_routes(&m) {
            std::fs::write(lan_dir.join(format!("{name}.caddy")), lan)?;
        }
        keys.insert(name.clone(), Value::String(m.installed.key.clone()));
        if let Some(entry) = mcp_entry(&m) {
            mcp.insert(name.clone(), entry);
        }
        if m.manifest.web.is_some() {
            cards.push(json!({
                "name": name,
                "title": m.manifest.title,
                "description": m.manifest.description,
                "icon": m.manifest.icon,
                "tint": m.manifest.tint,
                "version": m.installed.version,
                "path": format!("/{name}/"),
                "admin": m.manifest.web_auth == Auth::Admin,
            }));
        }
    }
    // What the dashboard and the apps list (auth reads it on every request): no secrets in it.
    let cards_file = cards_file();
    std::fs::write(&cards_file, Value::Array(cards).to_string())?;
    set_mode(&cards_file, 0o644);
    // Only auth (its group) and root read the modules' keys.
    let keys_file = keys_file();
    std::fs::write(&keys_file, Value::Object(keys).to_string())?;
    let auth_gid = harden::user_for(harden::AUTH).map(|(_, g)| g).unwrap_or(0);
    let _ = std::os::unix::fs::chown(&keys_file, Some(0), Some(auth_gid));
    set_mode(&keys_file, 0o640);
    // And only Brain (its group) and root, where each module answers AIs and with which key.
    let mcp_file = mcp_file();
    std::fs::write(&mcp_file, "{}")?;
    let brain_gid = harden::user_for(harden::BRAIN).map(|(_, g)| g).unwrap_or(0);
    let _ = std::os::unix::fs::chown(&mcp_file, Some(0), Some(brain_gid));
    set_mode(&mcp_file, 0o640);
    std::fs::write(&mcp_file, Value::Object(mcp).to_string())?;
    std::fs::write(crate::network::caddy_sites_dir().join("modules.caddy"), sites)?;
    guard_loopback(&loaded());
    Ok(())
}

/// Who may connect to a module's ports. They listen on 127.0.0.1, where any program of any user
/// could reach them: apps that trust local callers (Sonarr's and qBittorrent's "no sign-in from this
/// machine", which the gateway needs) and the modules' own APIs, which trust the gateway's
/// X-TPCloud-User headers. Only root, the gateway, the module's own user (on its own ports) and
/// Brain (on the port a module answers AIs at) get through; anyone else gets a reset.
pub fn loopback_rules(modules: &[(u32, Vec<u16>, Option<u16>)], gateway: Option<u32>, brain: Option<u32>) -> String {
    let (start, end) = (PORTS.start, PORTS.end - 1);
    let mut out = format!(
        "table inet {TABLE}\ndelete table inet {TABLE}\ntable inet {TABLE} {{\n\tchain output {{\n\t\ttype filter hook output priority filter; policy accept;\n\t\toifname \"lo\" tcp dport {start}-{end} ct state new jump guard\n\t}}\n\tchain guard {{\n\t\tmeta skuid 0 accept\n"
    );
    if let Some(uid) = gateway {
        out.push_str(&format!("\t\tmeta skuid {uid} accept\n"));
    }
    let set = |ports: &[u16]| ports.iter().map(u16::to_string).collect::<Vec<_>>().join(", ");
    for (uid, ports, mcp) in modules {
        if !ports.is_empty() {
            out.push_str(&format!("\t\ttcp dport {{ {} }} meta skuid {uid} accept\n", set(ports)));
        }
        if let (Some(port), Some(brain)) = (mcp, brain) {
            out.push_str(&format!("\t\ttcp dport {port} meta skuid {brain} accept\n"));
        }
    }
    out.push_str("\t\treject with tcp reset\n\t}\n}\n");
    out
}

const TABLE: &str = "tpcloud_modules";

fn nft() -> Option<PathBuf> {
    ["/usr/sbin/nft", "/sbin/nft", "/run/current-system/sw/bin/nft", "/usr/bin/nft"].iter().map(PathBuf::from).find(|p| p.exists())
}

fn guard_loopback(list: &[Loaded]) {
    let modules: Vec<(u32, Vec<u16>, Option<u16>)> = list
        .iter()
        .filter_map(|m| {
            let (uid, _) = harden::ids_of(&user_of(&m.installed.name))?;
            let mcp = m.manifest.mcp.as_ref().and_then(|x| m.installed.ports.get(&x.service).copied());
            Some((uid, m.installed.ports.values().copied().collect(), mcp))
        })
        .collect();
    let rules = loopback_rules(&modules, harden::user_for(harden::GATEWAY).map(|i| i.0), harden::user_for(harden::BRAIN).map(|i| i.0));
    let Some(nft) = nft() else {
        eprintln!("tpcloud: warning: no nft here, so any program on this machine can reach the modules' ports");
        return;
    };
    let file = paths::state_dir().join("run/modules.nft");
    let done = std::fs::write(&file, &rules).map_err(anyhow::Error::from).and_then(|_| run(Command::new(&nft).arg("-f").arg(&file), "nft"));
    if let Err(err) = done {
        eprintln!("tpcloud: warning: the modules' loopback firewall isn't set ({err:#}): any program on this machine can reach their ports");
    }
}

/// Takes the modules' loopback firewall away (uninstall).
pub fn unguard_loopback() {
    if let Some(nft) = nft() {
        let _ = Command::new(nft).args(["delete", "table", "inet", TABLE]).stderr(std::process::Stdio::null()).status();
    }
}

/// What Brain needs to call a module that answers AIs.
fn mcp_entry(m: &Loaded) -> Option<Value> {
    let mcp = m.manifest.mcp.as_ref()?;
    let port = m.installed.ports.get(&mcp.service)?;
    Some(json!({
        "title": m.manifest.title,
        "description": m.manifest.description,
        "icon": m.manifest.icon,
        "tint": m.manifest.tint,
        "admin": m.manifest.web_auth == Auth::Admin,
        "url": format!("http://127.0.0.1:{port}{}", mcp.path),
        "key": m.installed.key,
    }))
}

pub fn routes_dir() -> PathBuf {
    paths::state_dir().join("run/module-routes")
}

/// The routes on the plain http site, with no TPCloud sign-in (see `Route::lan`).
pub fn lan_routes_dir() -> PathBuf {
    paths::state_dir().join("run/module-lan")
}

pub fn cards_file() -> PathBuf {
    paths::state_dir().join("run/modules.json")
}

pub fn keys_file() -> PathBuf {
    paths::state_dir().join("run/module-keys.json")
}

pub fn mcp_file() -> PathBuf {
    paths::state_dir().join("run/module-mcp.json")
}

fn set_mode(path: &Path, mode: u32) {
    if let Err(err) = std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode)) {
        if path.exists() {
            eprintln!("tpcloud: couldn't set {:o} on {}: {err}", mode, path.display());
        }
    }
}

/// What a module's storage must stay clear of.
pub struct Places {
    pub state: PathBuf,
    pub app: PathBuf,
    pub files: PathBuf,
    pub backup: Option<PathBuf>,
    /// Other modules' storage.
    pub others: Vec<PathBuf>,
}

impl Places {
    fn here(settings_files: Option<String>, skip: &str) -> Places {
        let files = settings_files.filter(|f| !f.is_empty()).unwrap_or_else(|| "/mnt/external".into());
        Places {
            state: paths::state_dir(),
            app: paths::app_dir(),
            files: PathBuf::from(files),
            backup: crate::backup::dir(),
            // The second copy of the backups, like the backups themselves.
            others: installed()
                .into_iter()
                .filter(|i| i.name != skip)
                .flat_map(|i| i.storage.into_values().map(PathBuf::from))
                .chain(crate::backup::copy_dir())
                .collect(),
        }
    }
}

/// Whether root may give `path` to module `name`'s user: a plain absolute folder of its own, inside
/// its data or out of everything TPCloud keeps (its state, its program, the backups, Store's folders
/// on the files disk, other modules' storage), and holding none of those.
fn storage_allowed(path: &Path, name: &str, p: &Places) -> Result<()> {
    use std::path::Component;
    if !path.is_absolute() || path.components().any(|c| matches!(c, Component::ParentDir | Component::CurDir)) {
        bail!("{} isn't a plain absolute path", path.display());
    }
    if !harden::dedicated(path) {
        bail!("{} is a system folder", path.display());
    }
    let overlap = |a: &Path, b: &Path| a.starts_with(b) || b.starts_with(a);
    if path.starts_with(p.state.join("modules").join(name)) {
        return Ok(());
    }
    for (what, place) in [("TPCloud's state", Some(&p.state)), ("TPCloud's program", Some(&p.app)), ("the backups", p.backup.as_ref())] {
        if let Some(place) = place {
            if overlap(path, place) {
                bail!("{} would take {what} ({})", path.display(), place.display());
            }
        }
    }
    if p.files.starts_with(path) {
        bail!("{} would take the whole files disk", path.display());
    }
    if let Ok(rel) = path.strip_prefix(&p.files) {
        let top = rel.components().next().map(|c| c.as_os_str().to_string_lossy().into_owned()).unwrap_or_default();
        if STORE_ROOTS.contains(&top.as_str()) || top.starts_with('.') {
            bail!("{} is Store's", path.display());
        }
    }
    if let Some(other) = p.others.iter().find(|o| overlap(path, o)) {
        bail!("{} overlaps another module's storage ({})", path.display(), other.display());
    }
    Ok(())
}

/// The real place `path` stands for: its nearest existing folder with every link resolved, and
/// the rest of it as written.
fn resolved(path: &Path) -> Result<PathBuf> {
    let mut existing = path.to_path_buf();
    let mut rest = Vec::new();
    while existing.symlink_metadata().is_err() {
        rest.push(existing.file_name().context("no folder of it exists")?.to_owned());
        existing.pop();
    }
    let mut real = std::fs::canonicalize(&existing)?;
    real.extend(rest.iter().rev());
    Ok(real)
}

/// `dirs` inside a storage folder, made and given to the module (owner and mode), every step opened
/// without following links: the module owns that folder and could swap a step for a link to
/// anywhere, which root would then chmod and chown.
fn own_dirs_under(root: &Path, rel: &str, owner: (u32, u32), mode: u32) -> std::io::Result<()> {
    use std::ffi::CString;
    let c_root = CString::new(root.as_os_str().as_encoded_bytes()).map_err(|_| std::io::Error::other("NUL in path"))?;
    let mut fd = unsafe { libc::open(c_root.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    let result = (|| {
        for step in rel.split('/') {
            let c = CString::new(step).map_err(|_| std::io::Error::other("NUL in path"))?;
            if unsafe { libc::mkdirat(fd, c.as_ptr(), mode as libc::mode_t) } != 0 {
                let err = std::io::Error::last_os_error();
                if err.kind() != std::io::ErrorKind::AlreadyExists {
                    return Err(err);
                }
            }
            let next = harden::open_nofollow_under(fd, step, true)?;
            unsafe { libc::close(fd) };
            fd = next;
            unsafe {
                libc::fchown(fd, owner.0, owner.1);
                libc::fchmod(fd, mode as libc::mode_t);
            }
        }
        Ok(())
    })();
    unsafe { libc::close(fd) };
    result
}

/// The address the tunnel brings requests for, when there's a tunnel: routes kept off it answer
/// 404 there.
fn tunnel_host(settings: &Settings) -> Option<String> {
    settings.tunnel()?;
    let host = settings
        .get(crate::network::TUNNEL_HOSTNAME)
        .map(str::to_string)
        .or_else(|| settings.get("TPCLOUD_URL").and_then(|u| u.split_once("://")).map(|(_, rest)| rest.split(['/', ':']).next().unwrap_or("").to_string()))?;
    (!host.is_empty() && host.chars().all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '-')).then_some(host)
}

/// The origins of the modules served at one of their own, for WebAuthn's related origins (their
/// pages use the network's passkeys).
pub fn own_origins(settings: &Settings) -> Vec<String> {
    let own = crate::network::own_origin_hosts(settings);
    let mut ports: Vec<u16> = loaded().iter().filter_map(|m| m.manifest.origin_port).collect();
    ports.sort_unstable();
    ports.dedup();
    ports.into_iter().flat_map(|p| own.origins(p)).collect()
}

/// On TPCloud's own addresses, a module at an origin of its own is only a way there: the same
/// path at that port, on the same name (its cookie goes there too: cookies don't mind ports).
/// From where it doesn't open, whoever visits it goes to the dashboard, which says so
/// (web/ui/reach.js); anything else that asks gets a 404.
pub fn to_own_origin(m: &Loaded, port: u16, own: &crate::network::OwnHosts, tunnel_host: Option<&str>) -> String {
    let name = &m.installed.name;
    let id = name.replace('-', "_");
    let mut out = format!("# Module {name} {}: at its own origin, port {port} (written by the supervisor on every start)\n", m.installed.version);
    out.push_str(&format!("redir /{name} /{name}/ 308\nhandle /{name}/* {{\n\troute {{\n"));
    if let Some(host) = tunnel_host {
        out.push_str(&format!("\t\t@m_{id}_tunnel {{\n\t\t\thost {host}\n\t\t\tnot remote_ip {NEARBY}\n\t\t}}\n"));
        out.push_str(&format!("\t\t@m_{id}_visit {{\n\t\t\thost {host}\n\t\t\tnot remote_ip {NEARBY}\n\t\t\theader Sec-Fetch-Mode navigate\n\t\t}}\n\t\tredir @m_{id}_visit /?away={name} 302\n"));
        out.push_str(&format!("\t\trespond @m_{id}_tunnel 404\n"));
    }
    let hosts = own.all();
    if !hosts.is_empty() {
        out.push_str(&format!("\t\t@m_{id}_own host {}\n\t\tredir @m_{id}_own https://{{host}}:{port}{{uri}} 302\n", hosts.join(" ")));
    }
    out.push_str(&format!("\t\t@m_{id}_astray header Sec-Fetch-Mode navigate\n\t\tredir @m_{id}_astray /?away={name} 302\n"));
    out.push_str(&format!("\t\trespond \"{} opens at its own address, on the home network or Tailscale\" 404\n\t}}\n}}\n", m.manifest.title.replace(['"', '\\', '{', '}', '\n'], "")));
    out
}

/// The gateway's sites for a module's own origin: the module's routes and page (as on TPCloud's
/// origin) and what its page reads of the account; anything else goes back to TPCloud's origin.
/// Never the tunnel's: cloudflared only delivers to the plain-HTTP site.
pub fn origin_sites(m: &Loaded, port: u16, own: &crate::network::OwnHosts) -> String {
    let routes = caddy_routes(m, None);
    let block = |hosts: &[String], tls: &str| {
        let list: Vec<String> = hosts.iter().map(|h| format!("https://{h}:{port}")).collect();
        let body: String = routes.lines().map(|l| format!("\t{l}\n")).collect();
        format!("\n{} {{\n\tbind 0.0.0.0\n{tls}\timport module_origin\n{body}}}\n", list.join(", "))
    };
    let mut out = String::new();
    if !own.local.is_empty() {
        out.push_str(&block(&own.local, "\ttls internal\n"));
    }
    if let Some(host) = &own.tailscale {
        out.push_str(&block(std::slice::from_ref(host), ""));
    }
    if let Some(host) = &own.public {
        out.push_str(&block(std::slice::from_ref(host), "\ttls {\n\t\tissuer acme {\n\t\t\tdisable_tlsalpn_challenge\n\t\t}\n\t}\n"));
    }
    out
}

/// The gateway's routes for a module, imported inside `(tpcloud)` so every address has them.
pub fn caddy_routes(m: &Loaded, tunnel_host: Option<&str>) -> String {
    let name = &m.installed.name;
    let id = name.replace('-', "_");
    let mut out = format!("# Module {name} {} (written by the supervisor on every start)\n", m.installed.version);
    out.push_str(&format!("redir /{name} /{name}/ 308\n"));
    out.push_str(&format!("handle /{name}/* {{\n"));
    for (i, r) in m.manifest.routes.iter().enumerate() {
        let Some(port) = m.installed.ports.get(&r.service) else { continue };
        let path = format!("/{name}{}", r.path);
        out.push_str(&format!("\t@m_{id}_{i} path {path} {path}/*\n"));
        out.push_str(&format!("\thandle @m_{id}_{i} {{\n\t\troute {{\n"));
        if let (false, Some(host)) = (r.tunnel, tunnel_host) {
            // The same name also answers over Tailscale (network::extra_sites): what tells them
            // apart is who's connected, cloudflared (loopback) or a device of the owner's.
            out.push_str(&format!("\t\t\t@m_{id}_{i}_tunnel {{\n\t\t\t\thost {host}\n\t\t\t\tnot remote_ip {NEARBY}\n\t\t\t}}\n\t\t\trespond @m_{id}_{i}_tunnel 404\n"));
        }
        guard(&mut out, &r.auth, &format!("m_{id}_{i}"));
        no_credentials(&mut out, "\t\t\t", &format!("m_{id}_{i}"));
        if let Some(csp) = &r.csp {
            out.push_str(&format!("\t\t\theader Content-Security-Policy \"{csp}\"\n"));
        }
        strip(&mut out, r, name, &format!("m_{id}_{i}"));
        out.push_str(&format!("\t\t\treverse_proxy 127.0.0.1:{port}\n\t\t}}\n\t}}\n"));
    }
    out.push_str("\thandle {\n\t\troute {\n");
    match &m.manifest.web {
        Some(web) => {
            guard(&mut out, &m.manifest.web_auth, &format!("m_{id}_web"));
            out.push_str(&format!("\t\t\turi strip_prefix /{name}\n"));
            // Quoted: a folder may have a space, which would split it into two arguments.
            out.push_str(&format!("\t\t\troot * \"{}\"\n", code_dir(name).join(web).display()));
            out.push_str("\t\t\timport caching\n\t\t\ttry_files {path} {path}/ /index.html\n\t\t\tfile_server\n");
        }
        None => out.push_str("\t\t\trespond 404\n"),
    }
    out.push_str("\t\t}\n\t}\n}\n");
    out
}

fn strip(out: &mut String, r: &Route, name: &str, id: &str) {
    let path = format!("/{name}{}", r.path);
    match r.strip {
        Strip::Nothing => {}
        Strip::Module => out.push_str(&format!("\t\t\turi strip_prefix /{name}\n")),
        Strip::Route => {
            // Served at the root behind it: its relative links need the trailing slash.
            out.push_str(&format!("\t\t\t@{id}_bare path {path}\n\t\t\tredir @{id}_bare {path}/ 308\n"));
            out.push_str(&format!("\t\t\turi strip_prefix {path}\n"));
        }
    }
}

/// The home network, link-local and Tailscale. Not loopback: cloudflared comes from there.
const NEARBY: &str = "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10";

/// A module's routes on the plain http site (imported in the Caddyfile's OTA one), if it has any.
/// `remote_ip` is who's really connected, whatever its headers say.
pub fn lan_routes(m: &Loaded) -> Option<String> {
    let name = &m.installed.name;
    let id = name.replace('-', "_");
    let mut out = String::new();
    for (i, r) in m.manifest.routes.iter().enumerate().filter(|(_, r)| r.lan) {
        let Some(port) = m.installed.ports.get(&r.service) else { continue };
        let (path, id) = (format!("/{name}{}", r.path), format!("l_{id}_{i}"));
        out.push_str(&format!("@{id} path {path} {path}/*\nhandle @{id} {{\n\troute {{\n"));
        out.push_str(&format!("\t\t@{id}_far not remote_ip {NEARBY}\n\t\trespond @{id}_far 404\n"));
        for header in ["User", "User-Id", "Admin", "Module-Key", "Internal-Key", "Internal-User"] {
            out.push_str(&format!("\t\trequest_header -X-TPCloud-{header}\n"));
        }
        no_credentials(&mut out, "\t\t", &id);
        if let Some(csp) = r.lan_csp.as_ref().or(r.csp.as_ref()) {
            out.push_str(&format!("\t\theader Content-Security-Policy \"{csp}\"\n"));
        }
        out.push_str("\t\theader X-Content-Type-Options nosniff\n");
        strip(&mut out, r, name, &id);
        out.push_str(&format!("\t\treverse_proxy 127.0.0.1:{port}\n\t}}\n}}\n"));
    }
    (!out.is_empty()).then(|| format!("# Module {name} {} (written by the supervisor on every start)\n{out}", m.installed.version))
}

/// What proves who someone is to TPCloud never reaches a module (an app like Jellyfin or qBittorrent
/// would get every user's session): the session cookie (its own cookies stay), a native client's
/// bearer token, and the renewed cookie `forward_auth` copies onto the request. The module hears who
/// it is from the X-TPCloud-User headers instead.
fn no_credentials(out: &mut String, tabs: &str, id: &str) {
    out.push_str(&format!("{tabs}request_header -Set-Cookie\n{tabs}request_header -X-TP-Session\n"));
    out.push_str(&format!("{tabs}request_header Cookie \"(^|;\\s*)(__Host-)?tpcloud_[a-z_]+=[^;]*\" \"\"\n"));
    out.push_str(&format!("{tabs}@{id}_bearer header_regexp Authorization \"(?i)^\\s*bearer(\\s|$)\"\n{tabs}request_header @{id}_bearer -Authorization\n"));
}

fn guard(out: &mut String, auth: &Auth, id: &str) {
    match auth {
        Auth::Public => {}
        Auth::Session => out.push_str("\t\t\timport protected\n"),
        Auth::Admin => {
            out.push_str("\t\t\timport protected\n");
            out.push_str(&format!("\t\t\t@{id}_not_admin not header X-TPCloud-Admin 1\n\t\t\trespond @{id}_not_admin \"Only admins can open this\" 403\n"));
        }
    }
}

/// Folders of the state the nightly backup leaves out (relative to it).
pub fn backup_skips() -> Vec<PathBuf> {
    let mut out = Vec::new();
    for m in loaded() {
        for ex in &m.manifest.backup_exclude {
            out.push(Path::new("modules").join(&m.installed.name).join(ex));
        }
    }
    out
}

/// Storage folders kept out of Store's mirror of the files disk (`backup: false`), as rsync
/// excludes relative to `source` (the mirror's source folder).
pub fn mirror_excludes(source: &Path) -> Vec<String> {
    let mut out = Vec::new();
    for m in loaded() {
        for st in m.manifest.storage.iter().filter(|s| !s.backup) {
            if let Some(rel) = m.installed.storage.get(&st.name).and_then(|p| Path::new(p).strip_prefix(source).ok().map(Path::to_path_buf)) {
                if !rel.as_os_str().is_empty() {
                    out.push(format!("/{}/", rel.display()));
                }
            }
        }
    }
    out
}

/// Storage folders of modules, which the files disk's owner (Store) must leave alone.
pub fn storage_paths() -> Vec<PathBuf> {
    installed().into_iter().flat_map(|i| i.storage.into_values().map(PathBuf::from)).collect()
}

/// Names of every module's processes, for `tpcloud logs`.
pub fn process_names() -> Vec<String> {
    loaded()
        .into_iter()
        .flat_map(|m| {
            let name = m.installed.name.clone();
            m.manifest.services.iter().chain(m.manifest.setup.iter()).map(move |s| format!("{name}-{}", s.name)).collect::<Vec<_>>()
        })
        .collect()
}

// ── Installing ──────────────────────────────────────────────────────────────────────────────

fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(std::time::Duration::from_secs(10))
        .timeout_read(std::time::Duration::from_secs(60))
        .redirects(8)
        .user_agent(&format!("tpcloud/{}", env!("CARGO_PKG_VERSION")))
        .build()
}

/// Downloads to `dest`, checking the sha256 as it goes; a few tries for mirrors that come and go.
fn download(url: &str, sha256: &str, dest: &Path) -> Result<()> {
    let mut last = None;
    for attempt in 0..4 {
        if attempt > 0 {
            std::thread::sleep(std::time::Duration::from_secs(3 * attempt));
        }
        match download_once(url, sha256, dest) {
            Ok(()) => return Ok(()),
            // A wrong file stays wrong: no point in trying again.
            Err(err) if format!("{err:#}").contains("isn't what the manifest says") => return Err(err),
            Err(err) => last = Some(err),
        }
    }
    Err(last.unwrap())
}

fn download_once(url: &str, sha256: &str, dest: &Path) -> Result<()> {
    use sha2::{Digest, Sha256};
    let answer = agent().get(url).call().with_context(|| format!("downloading {url}"))?;
    let total: Option<u64> = answer.header("Content-Length").and_then(|l| l.parse().ok());
    let mut reader = answer.into_reader();
    let mut file = std::fs::File::create(dest)?;
    let mut hasher = Sha256::new();
    let mut buf = vec![0u8; 256 * 1024];
    let mut got: u64 = 0;
    let mut shown = 0u64;
    loop {
        let n = reader.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
        file.write_all(&buf[..n])?;
        got += n as u64;
        if got - shown > 50 * 1024 * 1024 {
            shown = got;
            match total {
                Some(t) => println!("    {} of {}", crate::backup::human(got), crate::backup::human(t)),
                None => println!("    {}", crate::backup::human(got)),
            }
        }
    }
    let sum: String = hasher.finalize().iter().map(|b| format!("{b:02x}")).collect();
    if sum != sha256 {
        let _ = std::fs::remove_file(dest);
        bail!("{url} isn't what the manifest says (sha256 {sum}, expected {sha256})");
    }
    Ok(())
}

fn run(cmd: &mut Command, what: &str) -> Result<()> {
    let out = cmd.output().with_context(|| format!("{what}: couldn't run it"))?;
    if !out.status.success() {
        bail!("{what} failed: {}", String::from_utf8_lossy(&out.stderr).trim());
    }
    Ok(())
}

/// Unpacks one artifact into `dir` (made empty first) and leaves its checksum beside it, so an
/// update with the same one reuses it.
fn unpack(art: &Artifact, file: &Path, dir: &Path) -> Result<()> {
    if dir.exists() {
        std::fs::remove_dir_all(dir)?;
    }
    std::fs::create_dir_all(dir)?;
    match art.format.as_str() {
        "tar" => {
            let mut cmd = Command::new("tar");
            cmd.arg("-xf").arg(file).arg("-C").arg(dir).arg("--no-same-owner");
            if art.strip > 0 {
                cmd.arg(format!("--strip-components={}", art.strip));
            }
            run(&mut cmd, &format!("unpacking {}", art.name))?;
        }
        "zip" => {
            let python = paths::runtime_dir().join("python/bin/python3");
            let python = if python.exists() { python } else { PathBuf::from("python3") };
            run(Command::new(python).args(["-I", "-m", "zipfile", "-e"]).arg(file).arg(dir), &format!("unpacking {}", art.name))?;
            if art.strip > 0 {
                strip_dirs(dir, art.strip)?;
            }
        }
        "deb" => {
            let data = dir.join(".data.tar");
            deb_data(file, &data)?;
            let mut cmd = Command::new("tar");
            cmd.arg("-xf").arg(&data).arg("-C").arg(dir).arg("--no-same-owner");
            if art.strip > 0 {
                cmd.arg(format!("--strip-components={}", art.strip));
            }
            let result = run(&mut cmd, &format!("unpacking {}", art.name));
            let _ = std::fs::remove_file(&data);
            result?;
        }
        _ => {
            // Named after the artifact, so a command works the same on every arch.
            let target = dir.join(&art.name);
            std::fs::copy(file, &target)?;
            set_mode(&target, 0o755);
        }
    }
    std::fs::write(dir.join(".tpcloud-sha256"), &art.sha256)?;
    Ok(())
}

/// A .deb is an `ar` archive: «!<arch>\n», then members with a 60-byte header each (name, …, size
/// in decimal at 48..58), padded to an even length. Its files are in the `data.tar.*` member.
fn deb_data(deb: &Path, out: &Path) -> Result<()> {
    let bytes = std::fs::read(deb)?;
    if !bytes.starts_with(b"!<arch>\n") {
        bail!("{} isn't a Debian package", deb.display());
    }
    let mut at = 8;
    while at + 60 <= bytes.len() {
        let header = &bytes[at..at + 60];
        let name = String::from_utf8_lossy(&header[..16]).trim().trim_end_matches('/').to_string();
        let size: usize = String::from_utf8_lossy(&header[48..58]).trim().parse().context("a broken Debian package")?;
        let start = at + 60;
        let end = start.checked_add(size).filter(|e| *e <= bytes.len()).context("a truncated Debian package")?;
        if name.starts_with("data.tar") {
            std::fs::write(out, &bytes[start..end])?;
            return Ok(());
        }
        at = end + (size % 2);
    }
    bail!("{} has no data.tar", deb.display())
}

/// Like tar's --strip-components for a zip: moves what's inside the single top folder(s) up.
fn strip_dirs(dir: &Path, levels: u32) -> Result<()> {
    for _ in 0..levels {
        let entries: Vec<_> = std::fs::read_dir(dir)?.collect::<std::io::Result<_>>()?;
        if entries.len() != 1 || !entries[0].file_type()?.is_dir() {
            bail!("strip: {} doesn't hold a single folder", dir.display());
        }
        let top = entries[0].path();
        let tmp = dir.with_extension("strip");
        std::fs::rename(&top, &tmp)?;
        for e in std::fs::read_dir(&tmp)? {
            let e = e?;
            std::fs::rename(e.path(), dir.join(e.file_name()))?;
        }
        std::fs::remove_dir(&tmp)?;
    }
    Ok(())
}

fn copy_dir(src: &Path, dst: &Path) -> Result<()> {
    run(Command::new("cp").arg("-a").arg(src).arg(dst), &format!("copying {}", src.display()))
}

/// Where a module comes from: `owner/repo`, `owner/repo@1.2.0`, a folder or a .tar.gz here.
enum Source {
    Repo { repo: String, tag: Option<String> },
    Local(PathBuf),
}

fn source_of(text: &str) -> Result<Source> {
    let path = Path::new(text);
    if path.exists() {
        return Ok(Source::Local(std::fs::canonicalize(path)?));
    }
    let (repo, tag) = match text.split_once('@') {
        Some((r, t)) => (r, Some(t.to_string())),
        None => (text, None),
    };
    let ok = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c)) && s != "." && s != "..";
    match repo.split_once('/') {
        Some((owner, name)) if ok(owner) && ok(name) => Ok(Source::Repo { repo: repo.to_string(), tag }),
        _ => bail!("{text} is neither a folder here nor a GitHub repository like owner/repo"),
    }
}

/// Puts the module's package (manifest and files) in `staging`, and says its source and version.
fn fetch(source: &Source, staging: &Path) -> Result<()> {
    match source {
        Source::Local(path) if path.is_dir() => {
            run(Command::new("cp").arg("-a").arg(format!("{}/.", path.display())).arg(staging), "copying the module")?;
            let _ = std::fs::remove_dir_all(staging.join("artifacts"));
        }
        Source::Local(path) => run(Command::new("tar").arg("-xzf").arg(path).arg("-C").arg(staging).arg("--no-same-owner"), "unpacking the module")?,
        Source::Repo { repo, tag } => {
            let release = releases::release(repo, tag.as_deref())?;
            let asset = release.asset(PACKAGE).with_context(|| format!("{repo} {} has no {PACKAGE}", release.version))?;
            let sum = asset.sha256.clone().with_context(|| format!("{repo} {}: {PACKAGE} has no checksum", release.version))?;
            ui::step(&format!("Downloading {repo} {}", release.version));
            let file = staging.with_extension("tar.gz");
            download(&asset.url, &sum, &file)?;
            let result = run(Command::new("tar").arg("-xzf").arg(&file).arg("-C").arg(staging).arg("--no-same-owner"), "unpacking the module");
            let _ = std::fs::remove_file(&file);
            result?;
        }
    }
    Ok(())
}

/// What a package's files are, as one short id: the same files give the same one, in a folder or
/// in a .tar.gz.
fn tree_id(dir: &Path) -> Result<String> {
    use sha2::{Digest, Sha256};
    fn walk(base: &Path, dir: &Path, out: &mut Vec<PathBuf>) -> Result<()> {
        for e in std::fs::read_dir(dir)? {
            let path = e?.path();
            // Neither git's files nor a folder's own artifacts/, which `fetch` leaves behind.
            if path.strip_prefix(base).is_ok_and(|r| r == Path::new(".git") || r == Path::new("artifacts")) {
                continue;
            }
            if path.symlink_metadata()?.is_dir() {
                walk(base, &path, out)?;
            } else {
                out.push(path);
            }
        }
        Ok(())
    }
    let mut files = Vec::new();
    walk(dir, dir, &mut files)?;
    files.sort();
    let mut all = Sha256::new();
    for path in files {
        let meta = path.symlink_metadata()?;
        let body = if meta.file_type().is_symlink() {
            Sha256::digest(std::fs::read_link(&path)?.as_os_str().as_encoded_bytes())
        } else if meta.is_file() {
            let mut hash = Sha256::new();
            std::io::copy(&mut std::fs::File::open(&path)?, &mut hash)?;
            hash.finalize()
        } else {
            bail!("{} is neither a file nor a folder", path.display());
        };
        all.update(path.strip_prefix(dir)?.as_os_str().as_encoded_bytes());
        all.update([0]);
        all.update(body);
    }
    Ok(crate::update::short_id(&all.finalize()))
}

/// Installs or updates a module from `text` (see `Source`).
pub fn add(text: &str) -> Result<()> {
    install::require_root("Installing a module")?;
    if !paths::runtime_dir().exists() {
        bail!("TPCloud isn't installed here (sudo tpcloud install first)");
    }
    let source = source_of(text)?;
    rollback::watched(Scope::Modules, || {
        let name = install_from(&source, text, false)?;
        restart_and_tell(&name)
    })
}

fn install_from(source: &Source, text: &str, updating: bool) -> Result<String> {
    let root = code_root();
    std::fs::create_dir_all(&root)?;
    set_mode(&root, 0o755);
    let staging = root.join(".staging");
    if staging.exists() {
        std::fs::remove_dir_all(&staging)?;
    }
    std::fs::create_dir_all(&staging)?;
    let result = install_staged(source, text, &staging, updating);
    if staging.exists() {
        let _ = std::fs::remove_dir_all(&staging);
    }
    result
}

fn install_staged(source: &Source, text: &str, staging: &Path, updating: bool) -> Result<String> {
    fetch(source, staging)?;
    // Before the artifacts come in: they have their own checksums in the manifest.
    let build = tree_id(staging)?;
    let manifest = Manifest::read(staging)?;
    let name = manifest.name.clone();
    if let Some(min) = &manifest.min_tpcloud {
        if crate::update::newer(min, env!("CARGO_PKG_VERSION")) {
            bail!("{name} {} needs TPCloud {min} or newer (this is {}): `tpcloud update` first", manifest.version, env!("CARGO_PKG_VERSION"));
        }
    }
    let mut list = installed();
    let existing = list.iter().position(|i| i.name == name);
    if let (Some(i), false) = (existing, updating) {
        // A release takes the place of a local build with its same number.
        if list[i].version == manifest.version && list[i].build.is_empty() && !matches!(source, Source::Local(_)) {
            ui::done(&format!("{name} {} is already installed.", manifest.version));
            return Ok(name);
        }
    }
    let current = code_dir(&name);

    // Upstream builds, reused from the installed version when they're the same file.
    for art in manifest.artifacts_here() {
        let dir = staging.join("artifacts").join(&art.name);
        let old = current.join("artifacts").join(&art.name);
        if std::fs::read_to_string(old.join(".tpcloud-sha256")).is_ok_and(|s| s.trim() == art.sha256) {
            std::fs::create_dir_all(staging.join("artifacts"))?;
            copy_dir(&old, &dir)?;
            continue;
        }
        ui::step(&format!("Downloading {} for {name}", art.name));
        let file = staging.join(format!(".download-{}", art.name));
        download(&art.url, &art.sha256, &file)?;
        unpack(art, &file, &dir)?;
        std::fs::remove_file(&file)?;
    }
    if manifest.artifacts.iter().any(|a| a.arch.is_some()) && arch().is_none() {
        bail!("{name} has no builds for {}", std::env::consts::ARCH);
    }

    // What this server gives it: ports, folders, secrets and its key (kept on updates).
    let kept = std::fs::read_to_string(removed_file(&name)).ok().and_then(|b| serde_json::from_str::<Value>(&b).ok()).map(|v| entry_from(&name, &v));
    let mut entry = existing.map(|i| list[i].clone()).or(kept).unwrap_or_else(|| Installed { name: name.clone(), ..Default::default() });
    entry.source = match source {
        Source::Local(p) => p.display().to_string(),
        Source::Repo { repo, .. } => repo.clone(),
    };
    match source {
        Source::Repo { repo, .. } => {
            entry.upstream = repo.clone();
            entry.build = String::new();
        }
        Source::Local(_) => entry.build = build,
    }
    entry.version = manifest.version.clone();
    let taken: Vec<u16> = list.iter().filter(|i| i.name != name).flat_map(|i| i.ports.values().copied()).collect();
    entry.ports.retain(|svc, _| manifest.services.iter().any(|s| &s.name == svc));
    for svc in &manifest.services {
        if !entry.ports.contains_key(&svc.name) {
            let mine: Vec<u16> = entry.ports.values().copied().collect();
            let port = PORTS
                .clone()
                .find(|p| !taken.contains(p) && !mine.contains(p) && std::net::TcpListener::bind(("127.0.0.1", *p)).is_ok())
                .context("no free port left for modules")?;
            entry.ports.insert(svc.name.clone(), port);
        }
    }
    let files = envfile::get(&paths::env_file(), "EXTERNAL_DISK_PATH").filter(|f| !f.is_empty()).unwrap_or_else(|| "/mnt/external".into());
    let places = Places::here(Some(files.clone()), &name);
    for st in &manifest.storage {
        if !entry.storage.contains_key(&st.name) {
            let path = st
                .default
                .replace("{files}", files.trim_end_matches('/'))
                .replace("{data}", &data_dir(&name).display().to_string());
            storage_allowed(Path::new(&path), &name, &places).with_context(|| format!("storage {}", st.name))?;
            entry.storage.insert(st.name.clone(), path);
        }
    }
    for secret in secrets_named(&manifest) {
        if !entry.secrets.contains_key(&secret) {
            entry.secrets.insert(secret, random_hex(24)?);
        }
    }
    if entry.key.is_empty() {
        entry.key = random_hex(32)?;
    }

    // The new code in place of the old, whole.
    run(Command::new("chown").arg("-R").arg("0:0").arg(staging), "giving the module's files to root")?;
    run(Command::new("chmod").arg("-R").arg("go-w,a+rX").arg(staging), "making the module's files readable")?;
    let old = code_root().join(format!(".old-{name}"));
    if old.exists() {
        std::fs::remove_dir_all(&old)?;
    }
    if current.exists() {
        std::fs::rename(&current, &old)?;
    }
    std::fs::rename(staging, &current)?;
    if old.exists() {
        std::fs::remove_dir_all(&old)?;
    }

    match existing {
        Some(i) => list[i] = entry.clone(),
        None => list.push(entry.clone()),
    }
    save(&list)?;
    let _ = std::fs::remove_file(removed_file(&name));
    crate::update::forget_module(&name);
    ui::done(&match existing {
        Some(_) => format!("{} updated to {} (from {text}).", manifest.title, entry.label()),
        None => format!("{} {} installed (from {text}).", manifest.title, entry.label()),
    });
    for (st, path) in &entry.storage {
        println!("  {} {st}: {path}", ui::dim("storage"));
    }
    Ok(name)
}

fn restart_and_tell(name: &str) -> Result<()> {
    if platform::service::running() {
        ui::step("Restarting TPCloud");
        platform::service::restart()?;
    }
    let url = envfile::get(&paths::env_file(), "TPCLOUD_URL").unwrap_or_default();
    if let Ok(m) = Manifest::read(&code_dir(name)) {
        if m.web.is_some() && !url.is_empty() {
            println!("  {} {}/{name}/", ui::dim("open"), url.trim_end_matches('/'));
        }
    }
    Ok(())
}

/// A module with a newer release, or other files in the folder it came from, than what's here.
pub struct Outdated {
    pub installed: Installed,
    pub title: String,
    pub latest: String,
}

/// The version waiting in the folder or .tar.gz this module was installed from, if its files aren't
/// the ones here. An older version is never offered; one with the same number says which build it is.
fn waiting_in_source(m: &Installed) -> Result<Option<String>> {
    let path = Path::new(&m.source);
    if !path.is_absolute() || !path.exists() {
        bail!("{} isn't there any more", m.source);
    }
    if path.is_dir() {
        return waiting_in(m, path);
    }
    let dir = code_root().join(format!(".look-{}-{}", m.name, std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir)?;
    let found = fetch(&Source::Local(path.to_path_buf()), &dir).and_then(|_| waiting_in(m, &dir));
    let _ = std::fs::remove_dir_all(&dir);
    found
}

fn waiting_in(m: &Installed, dir: &Path) -> Result<Option<String>> {
    let manifest = Manifest::read(dir)?;
    if manifest.name != m.name {
        bail!("{} holds another module now ({})", m.source, manifest.name);
    }
    let build = tree_id(dir)?;
    if build == m.build || crate::update::newer(&m.version, &manifest.version) {
        return Ok(None);
    }
    Ok(Some(if manifest.version == m.version { crate::update::label(&manifest.version, &build) } else { manifest.version }))
}

/// The installed modules with something newer in their repository or, for one only ever installed
/// from this machine, in the folder it came from (one that can't be looked at is left out).
pub fn outdated() -> Vec<Outdated> {
    installed()
        .into_iter()
        .filter_map(|m| {
            if m.upstream.is_empty() {
                return match waiting_in_source(&m) {
                    Ok(found) => found.map(|latest| Outdated { title: title_of(&m.name), latest, installed: m }),
                    Err(err) => {
                        eprintln!("tpcloud: module {}: {err:#}", m.name);
                        None
                    }
                };
            }
            let latest = match releases::release(&m.upstream, None) {
                Ok(r) => r.version,
                Err(err) => {
                    eprintln!("tpcloud: module {}: {err:#}", m.name);
                    return None;
                }
            };
            crate::update::wants(&latest, &m.version, &m.build).then(|| Outdated { title: title_of(&m.name), latest, installed: m })
        })
        .collect()
}

/// The modules installed from a folder here that say which repository they're from: what a computer
/// with that repository's checkout needs to bring a newer one (kept in run/latest.json).
pub fn from_folders() -> Vec<Value> {
    loaded()
        .into_iter()
        .filter(|m| m.installed.upstream.is_empty() && Path::new(&m.installed.source).is_dir())
        .filter_map(|m| {
            let repo = m.manifest.repo?;
            Some(json!({ "name": m.installed.name, "title": m.manifest.title, "version": m.installed.version, "repo": repo, "folder": m.installed.source }))
        })
        .collect()
}

fn title_of(name: &str) -> String {
    Manifest::read(&code_dir(name)).map(|m| m.title).unwrap_or_else(|_| name.to_string())
}

/// Puts the newest of each of these in place (its release, or what its folder has now), without restarting: whoever calls it does,
/// once. One that fails stays as it was and doesn't stop the others. Says how many changed and
/// what went wrong.
pub fn update_these(list: &[Outdated]) -> (usize, Vec<String>) {
    let (mut changed, mut failed) = (0, Vec::new());
    for m in list {
        crate::update::module_started(&m.title, &m.latest);
        let repo = &m.installed.upstream;
        let result = if repo.is_empty() {
            let from = &m.installed.source;
            source_of(from).and_then(|s| install_from(&s, from, true))
        } else {
            install_from(&Source::Repo { repo: repo.clone(), tag: None }, repo, true)
        };
        crate::update::module_finished(&m.installed.name, &m.title, &m.latest, result.as_ref().err().map(|e| format!("{e:#}")));
        match result {
            Ok(_) => changed += 1,
            Err(err) => {
                ui::warn(&format!("{} stays on {}: {err:#}", m.title, m.installed.label()));
                failed.push(format!("{}: {err:#}", m.title));
            }
        }
    }
    (changed, failed)
}

/// `tpcloud module update [name]`: to the newest release. One only ever installed from this
/// machine is installed again from there; a local build ahead of the releases is left alone.
pub fn update(name: Option<&str>) -> Result<()> {
    install::require_root("Updating modules")?;
    let list = installed();
    let targets: Vec<&Installed> = match name {
        Some(n) => vec![list.iter().find(|i| i.name == n).with_context(|| format!("no module {n} installed"))?],
        None => list.iter().collect(),
    };
    if targets.is_empty() {
        ui::done("No modules installed.");
        return Ok(());
    }
    // What there is to do first, so nothing is kept or stopped when it's nothing.
    let (mut todo, mut folders, mut failed) = (Vec::new(), Vec::new(), Vec::new());
    for m in targets {
        let title = title_of(&m.name);
        if m.upstream.is_empty() {
            folders.push((title, m));
            continue;
        }
        match releases::release(&m.upstream, None) {
            Ok(r) if crate::update::wants(&r.version, &m.version, &m.build) => todo.push(Outdated { installed: m.clone(), title, latest: r.version }),
            Ok(r) if !m.build.is_empty() => ui::done(&format!("{title} {} is ahead of the newest release ({}).", m.label(), r.version)),
            Ok(_) => ui::done(&format!("{title} {} is the newest.", m.version)),
            Err(err) => failed.push(format!("{title}: {err:#}")),
        }
    }
    if !todo.is_empty() || !folders.is_empty() {
        rollback::watched(Scope::Modules, || {
            let (mut changed, bad) = update_these(&todo);
            failed.extend(bad);
            for (title, m) in &folders {
                match source_of(&m.source).and_then(|s| install_from(&s, &m.source, true)) {
                    Ok(_) => changed += 1,
                    Err(err) => failed.push(format!("{title}: {err:#}")),
                }
            }
            // Also when another one failed: what changed on disk has to be what's running.
            if changed > 0 && platform::service::running() {
                ui::step("Restarting TPCloud");
                platform::service::restart()?;
            }
            Ok(())
        })?;
    }
    if !failed.is_empty() {
        bail!("not updated: {}", failed.join("; "));
    }
    Ok(())
}

/// Takes a module off: its code and processes; its data too with `purge`. Storage folders (a media
/// library) are never deleted here.
pub fn remove(name: &str, purge: bool) -> Result<()> {
    install::require_root("Removing a module")?;
    let mut list = installed();
    let i = list.iter().position(|m| m.name == name).with_context(|| format!("no module {name} installed"))?;
    let entry = list.remove(i);
    if !purge {
        std::fs::create_dir_all(removed_file(name).parent().unwrap())?;
        write_private(&removed_file(name), &entry_json(&entry))?;
    }
    save(&list)?;
    if platform::service::running() {
        ui::step("Restarting TPCloud");
        platform::service::restart()?;
    }
    let code = code_dir(name);
    if code.exists() {
        std::fs::remove_dir_all(&code)?;
    }
    if purge {
        let data = data_dir(name);
        if data.exists() {
            std::fs::remove_dir_all(&data)?;
        }
        platform::accounts::remove_group_and_user(&user_of(name));
        let _ = std::fs::remove_file(removed_file(name));
        ui::done(&format!("{name} is gone, with its data."));
    } else {
        ui::done(&format!("{name} is off. Its data stays in {} (--purge deletes it).", data_dir(name).display()));
    }
    for (st, path) in &entry.storage {
        if !Path::new(path).exists() {
            continue;
        }
        println!("  {} {st} is still in {path}", ui::dim("kept"));
    }
    Ok(())
}

/// `tpcloud module list`: external ones after the built-in ones.
pub fn print_list() {
    let list = installed();
    if list.is_empty() {
        // Without sudo the registry (with secrets) can't be read: the public cards say what's there.
        let cards: Vec<Value> = std::fs::read_to_string(cards_file()).ok().and_then(|b| serde_json::from_str(&b).ok()).unwrap_or_default();
        if !cards.is_empty() {
            println!();
        }
        for c in cards {
            let field = |k: &str| c[k].as_str().unwrap_or("").to_string();
            println!("  {} {:<6} {}", ui::green("●"), field("name"), ui::dim(&format!("{} {} · {}", field("title"), field("version"), field("description"))));
        }
        return;
    }
    println!();
    for i in list {
        match Manifest::read(&code_dir(&i.name)) {
            Ok(m) => println!("  {} {:<6} {} {}", ui::green("●"), i.name, ui::dim(&format!("{} {} · {}", m.title, i.label(), m.description)), ui::dim(&format!("({})", i.source))),
            Err(err) => println!("  {} {:<6} {}", ui::warn_dot(), i.name, ui::warn_text(&format!("{err:#}"))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HELLO: &str = r#"{
        "schema": 1, "name": "hello", "title": "Hello", "version": "0.1.0", "icon": "hand.wave", "tint": "teal",
        "artifacts": [{"name": "tool", "url": "https://example.com/tool.tar.gz", "sha256": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "arch": "arm64", "strip": 1}],
        "storage": [{"name": "files", "dirs": ["in", "out/done"]}],
        "services": [
            {"name": "api", "command": "{python}", "args": ["{code}/api.py", "--port", "{port}", "--secret", "{secret:token}"]},
            {"name": "player", "command": "{artifacts}/tool/run", "args": ["--base", "{prefix}/player", "--media", "{storage:files}"], "env": {"API": "http://127.0.0.1:{port:api}"}}
        ],
        "routes": [
            {"path": "/api", "service": "api"},
            {"path": "/player", "service": "player", "auth": "public", "tunnel": false, "strip": false},
            {"path": "/api/admin", "service": "api", "auth": "admin"}
        ],
        "web": "web",
        "setup": {"command": "{python}", "args": ["{code}/setup.py"]},
        "backup": {"exclude": ["cache"]}
    }"#;

    fn loaded_hello() -> Loaded {
        let manifest = Manifest::parse(HELLO).unwrap();
        let installed = Installed {
            name: "hello".into(),
            source: "mtaibo/hello".into(),
            upstream: "mtaibo/hello".into(),
            build: String::new(),
            version: "0.1.0".into(),
            ports: [("api".to_string(), 8500), ("player".to_string(), 8501)].into(),
            storage: [("files".to_string(), "/mnt/files/hello".to_string())].into(),
            secrets: [("token".to_string(), "s3cret".to_string())].into(),
            key: "k".into(),
        };
        Loaded { installed, manifest }
    }

    #[test]
    fn storage_stays_in_a_folder_of_its_own() {
        let with = |d: &str| Manifest::parse(&HELLO.replace(r#""storage": [{"name": "files", "dirs": ["in", "out/done"]}]"#, &format!(r#""storage": [{{"name": "files", "default": "{d}"}}]"#)));
        // Out of the files disk, onto Store's own folders, or anything but a plain path: root gives
        // what's there to the module's user on every start.
        for bad in [
            "{files}/../../etc", "{files}/..", "{files}/media/../../etc", "{files}/users", "{files}/users/a@b.c", "{files}/shared",
            "{files}/photos/x", "{files}/", "{files}/.trash", "{files}/a//b", "{data}/../auth", "{data}/..", "/var/lib/../../etc",
            "/srv/./media", "/srv/media/..", "/", "relative/path", "{files}/a\nb",
        ] {
            assert!(with(bad).is_err(), "{bad:?} was accepted");
        }
        for good in ["{files}/media", "{files}/media-cache/x", "{data}/files", "/srv/media"] {
            assert!(with(good).is_ok(), "{good:?} was refused");
        }
    }

    #[test]
    fn storage_is_checked_again_before_root_owns_it() {
        let places = |files: &str, backup: Option<&str>, others: &[&str]| Places {
            state: "/var/lib/tpcloud".into(),
            app: "/opt/tpcloud".into(),
            files: files.into(),
            backup: backup.map(PathBuf::from),
            others: others.iter().map(PathBuf::from).collect(),
        };
        let here = places("/mnt/files", None, &["/mnt/files/media"]);
        let ok = |p: &str| storage_allowed(Path::new(p), "hello", &here).is_ok();
        // What an old registry, or a manifest from before the check, could still hold.
        for bad in [
            "/etc", "/", "/mnt", "/mnt/files", "/mnt/files/users", "/mnt/files/users/a@b.c", "/mnt/files/shared/x", "/mnt/files/photos",
            "/mnt/files/../../etc", "/mnt/files/media", "/mnt/files/media/movies", "/var/lib/tpcloud", "/var/lib/tpcloud/data/auth",
            "/var/lib/tpcloud/modules/other/files", "/opt/tpcloud/runtime", "/var", "relative",
        ] {
            assert!(!ok(bad), "{bad} was accepted");
        }
        // A folder that holds the files disk, or TPCloud's own, would take them along.
        assert!(storage_allowed(Path::new("/srv"), "hello", &places("/srv/files", None, &[])).is_err());
        assert!(storage_allowed(Path::new("/srv/backups/x"), "hello", &places("/mnt/files", Some("/srv/backups"), &[])).is_err());
        assert!(storage_allowed(Path::new("/srv"), "hello", &places("/mnt/files", Some("/srv/backups"), &[])).is_err());
        for good in ["/mnt/files/hello", "/mnt/files/media-cache", "/srv/hello", "/var/lib/tpcloud/modules/hello/files"] {
            assert!(ok(good), "{good} was refused");
        }
    }

    #[test]
    fn storage_folders_never_follow_a_link() {
        use std::os::unix::fs::MetadataExt;
        let tmp = std::env::temp_dir().join(format!("tpcloud-own-dirs-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        let (root, outside) = (tmp.join("storage"), tmp.join("outside"));
        std::fs::create_dir_all(&root).unwrap();
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::set_permissions(&outside, std::fs::Permissions::from_mode(0o700)).unwrap();
        let me = (unsafe { libc::getuid() }, unsafe { libc::getgid() });
        own_dirs_under(&root, "library/movies", me, 0o755).unwrap();
        assert!(root.join("library/movies").is_dir());
        assert_eq!(std::fs::metadata(root.join("library/movies")).unwrap().mode() & 0o777, 0o755);
        // The module swaps a step for a link to somewhere else: nothing is made, owned or opened there.
        std::os::unix::fs::symlink(&outside, root.join("downloads")).unwrap();
        assert!(own_dirs_under(&root, "downloads/incomplete", me, 0o755).is_err());
        assert!(!outside.join("incomplete").exists());
        assert_eq!(std::fs::metadata(&outside).unwrap().mode() & 0o777, 0o700);
        std::os::unix::fs::symlink(&outside, root.join("library/series")).unwrap();
        assert!(own_dirs_under(&root, "library/series", me, 0o755).is_err());
        assert_eq!(std::fs::metadata(&outside).unwrap().mode() & 0o777, 0o700);
        std::fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn reads_a_manifest() {
        let m = Manifest::parse(HELLO).unwrap();
        assert_eq!(m.name, "hello");
        assert_eq!(m.artifacts[0].sha256, "a".repeat(64));
        assert_eq!(m.storage[0].default, "{files}/hello");
        // Longest path first, whatever the order written.
        let paths: Vec<_> = m.routes.iter().map(|r| r.path.as_str()).collect();
        assert_eq!(paths, ["/api/admin", "/player", "/api"]);
        assert_eq!(m.routes[1].auth, Auth::Public);
        assert!(!m.routes[1].tunnel && m.routes[1].strip == Strip::Nothing);
        assert_eq!(m.routes[0].strip, Strip::Module);
        let route = Manifest::parse(&HELLO.replace("\"strip\": false", "\"strip\": \"route\"")).unwrap();
        assert_eq!(route.routes[1].strip, Strip::Route);
        assert!(Manifest::parse(&HELLO.replace("\"strip\": false", "\"strip\": \"all\"")).is_err());
        assert_eq!(m.setup.as_ref().unwrap().name, "setup");
        assert_eq!(secrets_named(&m), ["token"]);
    }

    #[test]
    fn answers_ais_only_when_it_says_so() {
        assert!(mcp_entry(&loaded_hello()).is_none());
        let with = |mcp: &str| Manifest::parse(&HELLO.replace("\"web\": \"web\",", &format!("\"web\": \"web\", \"web_auth\": \"admin\", \"mcp\": {mcp},")));
        let m = Loaded { manifest: with(r#"{"service": "api"}"#).unwrap(), ..loaded_hello() };
        let entry = mcp_entry(&m).unwrap();
        assert_eq!(entry["url"], "http://127.0.0.1:8500/mcp");
        assert!(entry["key"] == "k" && entry["admin"] == true);
        assert!(!caddy_routes(&m, None).contains("/hello/mcp"), "never through the gateway");
        assert!(with(r#"{"service": "nope"}"#).is_err() && with(r#"{"service": "api", "path": "mcp"}"#).is_err());
    }

    #[test]
    fn refuses_bad_manifests() {
        let with = |from: &str, to: &str| Manifest::parse(&HELLO.replace(from, to));
        assert!(with("\"name\": \"hello\"", "\"name\": \"store\"").is_err(), "a TPCloud path");
        assert!(with("\"name\": \"hello\"", "\"name\": \"Hello\"").is_err(), "uppercase");
        assert!(with("https://example.com/tool", "http://example.com/tool").is_err(), "plain http");
        assert!(with("\"path\": \"/api\",", "\"path\": \"/../api\",").is_err(), "dots in a route");
        assert!(with("\"service\": \"api\"}", "\"service\": \"nope\"}").is_err(), "unknown service");
        assert!(with("\"out/done\"", "\"../out\"").is_err(), "storage outside");
        assert!(with("\"schema\": 1", "\"schema\": 2").is_err(), "newer schema");
        assert_eq!(with("\"schema\": 1", "\"schema\": 1, \"repo\": \"ana/hello\"").unwrap().repo.as_deref(), Some("ana/hello"));
        assert!(with("\"schema\": 1", "\"schema\": 1, \"repo\": \"https://github.com/ana/hello\"").is_err(), "an address as repo");
        assert!(with("\"exclude\": [\"cache\"]", "\"exclude\": [\"/etc\"]").is_err(), "absolute exclude");
    }

    #[test]
    fn expands_placeholders() {
        let m = loaded_hello();
        let settings = Settings { cloud: [("TPCLOUD_URL".to_string(), "https://cloud.example.com/".to_string())].into(), home: BTreeMap::new() };
        let ctx = Placeholders::for_module(&m, &settings, Some("player"));
        assert_eq!(ctx.expand("{prefix}/player on {port}").unwrap(), "/hello/player on 8501");
        assert_eq!(ctx.expand("http://127.0.0.1:{port:api}").unwrap(), "http://127.0.0.1:8500");
        assert_eq!(ctx.expand("{url}").unwrap(), "https://cloud.example.com");
        assert_eq!(ctx.expand("{storage:files} {secret:token}").unwrap(), "/mnt/files/hello s3cret");
        assert_eq!(ctx.expand("{{\"json\": 1}}").unwrap(), "{\"json\": 1}");
        assert!(ctx.expand("{nope}").is_err());
        assert!(ctx.expand("{port").is_err());
    }

    #[test]
    fn lan_routes_are_only_for_the_network() {
        // Nothing unless the manifest asks for it.
        assert!(lan_routes(&loaded_hello()).is_none());
        let asks = HELLO.replace("\"auth\": \"public\", \"tunnel\": false", "\"csp\": \"a\", \"lan\": true, \"lan_csp\": \"b\"");
        let m = Loaded { manifest: Manifest::parse(&asks).unwrap(), ..loaded_hello() };
        let lan = lan_routes(&m).unwrap();
        assert!(lan.contains("path /hello/player /hello/player/*") && lan.contains("reverse_proxy 127.0.0.1:8501"));
        assert!(lan.contains("not remote_ip 10.0.0.0/8") && !lan.contains("127.0.0.0"), "not from the tunnel");
        assert!(lan.contains("request_header -X-TPCloud-Admin") && lan.contains("Content-Security-Policy \"b\""));
        assert!(!lan.contains("8500"), "only the route that asked");
        // On TPCloud's own addresses that same route still needs the session.
        let main = caddy_routes(&m, None);
        let player = &main[main.find("@m_hello_1 path").unwrap()..main.find("@m_hello_2 path").unwrap()];
        assert!(player.contains("import protected") && player.contains("Content-Security-Policy \"a\""));
        // One for admins can't be opened to the network, nor anything but true or false.
        assert!(Manifest::parse(&HELLO.replace("\"auth\": \"admin\"", "\"auth\": \"admin\", \"lan\": true")).is_err());
        assert!(Manifest::parse(&HELLO.replace("\"tunnel\": false", "\"lan\": \"yes\"")).is_err());
    }

    #[test]
    fn writes_gateway_routes() {
        let m = loaded_hello();
        let text = caddy_routes(&m, Some("cloud.example.com"));
        assert!(text.contains("redir /hello /hello/ 308"));
        assert!(text.contains("@m_hello_0 path /hello/api/admin /hello/api/admin/*"));
        // The admin route checks the session, then the header auth set.
        let admin = &text[text.find("@m_hello_0 path").unwrap()..text.find("@m_hello_1 path").unwrap()];
        assert!(admin.contains("import protected") && admin.contains("not header X-TPCloud-Admin 1"));
        // The public, tunnel-less player: no sign-in, 404 through the tunnel, prefix kept.
        let player = &text[text.find("@m_hello_1 path").unwrap()..text.find("@m_hello_2 path").unwrap()];
        assert!(!player.contains("import protected"));
        assert!(player.contains("host cloud.example.com\n\t\t\t\tnot remote_ip 10.0.0.0/8") && player.contains("respond @m_hello_1_tunnel 404"));
        assert!(!player.contains("strip_prefix") && player.contains("reverse_proxy 127.0.0.1:8501"));
        // A route served at its app's root: the bare path gets its slash, then the route goes.
        let mut whole = loaded_hello();
        whole.manifest.routes[1].strip = Strip::Route;
        let text2 = caddy_routes(&whole, None);
        assert!(text2.contains("redir @m_hello_1_bare /hello/player/ 308") && text2.contains("uri strip_prefix /hello/player\n"));
        // Without a tunnel there's nothing to keep it off.
        assert!(!caddy_routes(&m, None).contains("_tunnel"));
        // The web page last, behind the session.
        let web = &text[text.rfind("\thandle {").unwrap()..];
        assert!(web.contains("import protected") && web.contains("try_files {path} {path}/ /index.html"));
    }

    #[test]
    fn a_module_at_its_own_origin_is_never_served_on_tpclouds() {
        let asks = HELLO.replace("\"web\": \"web\",", "\"web\": \"web\", \"origin_port\": 8444,");
        let m = Loaded { manifest: Manifest::parse(&asks).unwrap(), ..loaded_hello() };
        assert_eq!(m.manifest.origin_port, Some(8444));
        for bad in ["443", "8080", "8500", "70000", "\"8444\""] {
            assert!(Manifest::parse(&HELLO.replace("\"web\": \"web\",", &format!("\"web\": \"web\", \"origin_port\": {bad},"))).is_err(), "{bad}");
        }
        let own = crate::network::OwnHosts { local: vec!["cloud.local".into(), "tpcloud.local".into()], tailscale: Some("box.tail1.ts.net".into()), public: Some("cloud.example.com".into()) };
        // On TPCloud's origin: only the way there, and nothing through the tunnel.
        let main = to_own_origin(&m, 8444, &own, Some("cloud.example.com"));
        assert!(!main.contains("reverse_proxy") && !main.contains("file_server"), "{main}");
        assert!(main.contains("host cloud.local tpcloud.local box.tail1.ts.net cloud.example.com\n"));
        assert!(main.contains("redir @m_hello_own https://{host}:8444{uri} 302"));
        let tunnel = main.find("respond @m_hello_tunnel 404").unwrap();
        assert!(tunnel < main.find("redir @m_hello_own").unwrap(), "the tunnel's 404 first");
        // Someone visiting it from there is told on the dashboard instead, never sent to the module.
        let visit = main.find("redir @m_hello_visit /?away=hello 302").unwrap();
        assert!(visit < tunnel && main.contains("not remote_ip 10.0.0.0/8") && main.contains("header Sec-Fetch-Mode navigate"), "{main}");
        // Its own origin: each kind of name with its certificate, the module's routes as before.
        let sites = origin_sites(&m, 8444, &own);
        assert!(sites.contains("https://cloud.local:8444, https://tpcloud.local:8444 {\n\tbind 0.0.0.0\n\ttls internal\n\timport module_origin\n"));
        assert!(sites.contains("https://box.tail1.ts.net:8444 {\n\tbind 0.0.0.0\n\timport module_origin\n"));
        assert!(sites.contains("https://cloud.example.com:8444 {\n\tbind 0.0.0.0\n\ttls {\n\t\tissuer acme"));
        assert_eq!(sites.matches("reverse_proxy 127.0.0.1:8500").count(), 6, "two api routes on three sites");
        assert!(!sites.contains("_tunnel"), "never the tunnel's site");
        assert!(sites.contains("request_header -X-TP-Session"), "the module still never hears a credential");
        assert_eq!(own.origins(8444)[0], "https://cloud.local:8444");
        // Its routes for the network with no sign-in would be another way in.
        assert!(Manifest::parse(&asks.replace("\"strip\": false", "\"strip\": false, \"lan\": true")).is_err());
    }

    #[test]
    fn a_manifest_never_reshapes_the_gateways_config() {
        // A backslash before the closing quote escapes it in a Caddyfile: the policy would run on
        // and swallow the lines after it (another module's site in modules.caddy), or stop the gateway.
        for csp in ["default-src 'self' \\\\", "a\\\\b", "a\\rb", "a\\tb", "a\u{7f}b"] {
            let text = HELLO.replace("\"auth\": \"public\", \"tunnel\": false", &format!("\"auth\": \"public\", \"tunnel\": false, \"csp\": \"{csp}\""));
            assert!(Manifest::parse(&text).is_err(), "{csp:?} was accepted");
        }
        // A folder with a space stays one argument of `root`.
        let spaced = Loaded { manifest: Manifest::parse(&HELLO.replace("\"web\": \"web\",", "\"web\": \"my web\",")).unwrap(), ..loaded_hello() };
        let routes = caddy_routes(&spaced, None);
        assert!(routes.contains("\t\t\troot * \"") && routes.contains("/my web\"\n"), "{routes}");
    }

    #[test]
    fn only_the_gateway_the_module_and_brain_reach_its_ports() {
        let rules = loopback_rules(&[(990, vec![8500, 8501], None), (991, vec![8506], Some(8506))], Some(997), Some(993));
        assert!(rules.starts_with("table inet tpcloud_modules\ndelete table inet tpcloud_modules\n"), "replaced whole, in one go");
        assert!(rules.contains("oifname \"lo\" tcp dport 8500-8999 ct state new jump guard"));
        let guard = &rules[rules.find("chain guard").unwrap()..];
        let lines: Vec<&str> = guard.lines().map(str::trim).collect();
        assert_eq!(
            &lines[1..8],
            [
                "meta skuid 0 accept",
                "meta skuid 997 accept",
                "tcp dport { 8500, 8501 } meta skuid 990 accept",
                "tcp dport { 8506 } meta skuid 991 accept",
                "tcp dport 8506 meta skuid 993 accept",
                "reject with tcp reset",
                "}",
            ]
        );
        // Without a gateway user (it fell back to root) or modules, still root only.
        let bare = loopback_rules(&[], None, None);
        assert!(bare.contains("meta skuid 0 accept\n\t\treject with tcp reset"));
    }

    #[test]
    fn no_module_hears_a_tpcloud_credential() {
        let m = loaded_hello();
        let text = caddy_routes(&m, Some("cloud.example.com"));
        let mut lan = loaded_hello();
        lan.manifest.routes[1].lan = true;
        let lan_text = lan_routes(&lan).unwrap();
        // Every route that reaches a module's process, whatever its sign-in: the session cookie, a
        // bearer token and the renewed cookie are gone before it (checked against a real Caddy in the
        // audit's log: `SID=` and Jellyfin's `MediaBrowser` Authorization stay).
        let before_proxy = |t: &'static str| -> Vec<&'static str> {
            let parts: Vec<&str> = t.split("reverse_proxy 127.0.0.1:").collect();
            parts[..parts.len() - 1].to_vec()
        };
        let (text, lan_text): (&'static str, &'static str) = (Box::leak(text.into_boxed_str()), Box::leak(lan_text.into_boxed_str()));
        let blocks: Vec<&str> = before_proxy(text).into_iter().chain(before_proxy(lan_text)).collect();
        for block in &blocks {
            let tail = &block[block.rfind("route {").unwrap()..];
            assert!(tail.contains("request_header -Set-Cookie\n"), "{tail}");
            assert!(tail.contains("request_header -X-TP-Session\n"), "{tail}");
            assert!(tail.contains("request_header Cookie \"(^|;\\s*)(__Host-)?tpcloud_[a-z_]+=[^;]*\" \"\"\n"), "{tail}");
            // Auth takes the scheme in any case ("bearer", "BEARER"), so the gateway strips it so too.
            assert!(tail.contains("_bearer header_regexp Authorization \"(?i)^\\s*bearer(\\s|$)\"\n") && tail.contains("_bearer -Authorization\n"), "{tail}");
            // After the session check, which needs them.
            if let Some(at) = tail.find("import protected") {
                assert!(at < tail.find("request_header -Set-Cookie").unwrap());
            }
        }
        assert_eq!(blocks.len(), 4, "three routes and the network one");
    }

    #[test]
    fn the_example_module_is_valid() {
        // modules/hello, the template for new modules (not there when only cli/ is mounted, as in CI).
        let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("../modules/hello");
        if path.exists() {
            let m = Manifest::read(&path).unwrap();
            assert_eq!(m.name, "hello");
            assert!(m.web.is_some() && m.setup.is_some());
        }
    }

    #[test]
    fn reads_a_debian_packages_files() {
        let dir = std::env::temp_dir().join(format!("tpcloud-deb-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let member = |name: &str, body: &[u8]| {
            let mut m = format!("{:<16}{:<12}{:<6}{:<6}{:<8}{:<10}`\n", name, 0, 0, 0, 100644, body.len()).into_bytes();
            m.extend_from_slice(body);
            if body.len() % 2 == 1 {
                m.push(b'\n');
            }
            m
        };
        let mut deb = b"!<arch>\n".to_vec();
        deb.extend(member("debian-binary", b"2.0\n"));
        deb.extend(member("control.tar.xz", b"odd"));
        deb.extend(member("data.tar.xz", b"the files"));
        std::fs::write(dir.join("p.deb"), &deb).unwrap();
        deb_data(&dir.join("p.deb"), &dir.join("data")).unwrap();
        assert_eq!(std::fs::read(dir.join("data")).unwrap(), b"the files");
        std::fs::write(dir.join("bad.deb"), b"not an archive").unwrap();
        assert!(deb_data(&dir.join("bad.deb"), &dir.join("x")).is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn remembers_where_releases_come_from() {
        // Written before `upstream` and `build` existed.
        let repo = entry_from("media", &json!({ "source": "mtaibo/tpmedia", "version": "0.3.1" }));
        assert_eq!((repo.upstream.as_str(), repo.build.as_str()), ("mtaibo/tpmedia", ""));
        assert_eq!(entry_from("hello", &json!({ "source": "/home/me/hello", "version": "0.1.0" })).upstream, "");
        // A local build over a release: both are kept.
        let mut local = repo.clone();
        local.source = "/home/me/tpmedia".into();
        local.build = "1a2b3c4d5e6f".into();
        let back = entry_from("media", &entry_json(&local));
        assert_eq!((back.upstream.as_str(), back.build.as_str()), ("mtaibo/tpmedia", "1a2b3c4d5e6f"));
        assert_eq!(back.label(), "0.3.1 (local build 1a2b3c4d5e6f)");
    }

    #[test]
    fn the_same_files_are_the_same_build() {
        let dir = std::env::temp_dir().join(format!("tpcloud-tree-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("web")).unwrap();
        std::fs::write(dir.join("a"), "1").unwrap();
        std::fs::write(dir.join("web/b"), "2").unwrap();
        let id = tree_id(&dir).unwrap();
        assert_eq!(id.len(), 12);
        std::fs::create_dir_all(dir.join(".git")).unwrap();
        std::fs::write(dir.join(".git/HEAD"), "x").unwrap();
        assert_eq!(tree_id(&dir).unwrap(), id, "git's own files don't count");
        std::fs::write(dir.join("web/b"), "3").unwrap();
        assert_ne!(tree_id(&dir).unwrap(), id);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn offers_what_its_folder_has_now() {
        let dir = std::env::temp_dir().join(format!("tpcloud-waiting-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let version = "0.1.0".to_string();
        let manifest = json!({ "schema": 1, "name": "hello", "title": "Hello", "description": "An example", "version": version, "icon": "app" });
        std::fs::write(dir.join("tpcloud-module.json"), manifest.to_string()).unwrap();
        let mut m = Installed { name: "hello".into(), source: dir.display().to_string(), version: version.clone(), build: tree_id(&dir).unwrap(), ..Default::default() };
        assert_eq!(waiting_in_source(&m).unwrap(), None, "the same files");
        std::fs::create_dir_all(dir.join("artifacts")).unwrap();
        std::fs::write(dir.join("artifacts/x"), "1").unwrap();
        assert_eq!(waiting_in_source(&m).unwrap(), None, "artifacts aren't installed from a folder");
        std::fs::write(dir.join("new"), "1").unwrap();
        let same = waiting_in_source(&m).unwrap().unwrap();
        assert!(same.starts_with(&format!("{version} (local build ")), "{same}");
        m.version = "0.0.1".into();
        assert_eq!(waiting_in_source(&m).unwrap(), Some(version));
        m.version = "99.0.0".into();
        assert_eq!(waiting_in_source(&m).unwrap(), None, "an older one isn't offered");
        std::fs::remove_dir_all(&dir).unwrap();
        assert!(waiting_in_source(&m).is_err(), "the folder is gone");
    }

    #[test]
    fn reads_sources() {
        assert!(matches!(source_of("mtaibo/tpcloud-media").unwrap(), Source::Repo { tag: None, .. }));
        assert!(matches!(source_of("mtaibo/tpcloud-media@1.2.0").unwrap(), Source::Repo { tag: Some(_), .. }));
        assert!(source_of("not a repo").is_err());
        assert!(source_of("../x/y/z").is_err());
    }
}
