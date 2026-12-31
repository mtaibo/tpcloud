//! What runs, read from the settings: the same pieces the compose files ran, as plain processes on
//! local ports. Each one gets only the settings it used to get from its container.

use crate::{envfile, harden, paths};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub const AUTH_PORT: u16 = 8401;
pub const STORE_PORT: u16 = 8402;
pub const HOME_PORT: u16 = 8403;
pub const BRAIN_PORT: u16 = 8404;
pub const MACHINES_PORT: u16 = 8405;

/// A key made once per start of the supervisor, given only to auth, store-api and brain-api: Brain
/// reads its owner's files through Store as that owner with it (see store's `auth.py`), and asks
/// auth who has an account (auth's `require_internal_service`), which no other program on the
/// machine may.
fn internal_key() -> &'static str {
    static KEY: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    KEY.get_or_init(|| {
        let mut bytes = [0u8; 32];
        let mut f = std::fs::File::open("/dev/urandom").expect("failed to open /dev/urandom for internal key");
        std::io::Read::read_exact(&mut f, &mut bytes).expect("failed to read 32 bytes from /dev/urandom");
        bytes.iter().map(|b| format!("{b:02x}")).collect()
    })
}

pub struct Service {
    pub name: String,
    pub program: PathBuf,
    pub args: Vec<String>,
    pub env: BTreeMap<String, String>,
    pub cwd: PathBuf,
    /// Who it runs as (uid, gid); None = root.
    pub user: Option<(u32, u32)>,
    /// Keeps, as its user, the right to listen on ports below 1024 (the gateway's 80 and 443) and no
    /// other root power.
    pub bind_low_ports: bool,
    /// Runs to the end once per start (a module's setup), started again only if it fails.
    pub oneshot: bool,
}

pub struct Settings {
    pub cloud: BTreeMap<String, String>,
    pub home: BTreeMap<String, String>,
}

impl Settings {
    pub fn load() -> Self {
        let mut cloud = read_all(&paths::env_file());
        secrets_into(&mut cloud);
        Settings { cloud, home: read_all(&paths::home_env_file()) }
    }

    pub fn get(&self, key: &str) -> Option<&str> {
        self.cloud.get(key).map(String::as_str).filter(|v| !v.is_empty())
    }

    pub fn list(&self, key: &str) -> Vec<String> {
        self.get(key).unwrap_or("").split(',').map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).collect()
    }

    pub fn modules(&self) -> Vec<String> {
        self.list("TPCLOUD_MODULES")
    }

    pub fn has_module(&self, module: &str) -> bool {
        self.modules().iter().any(|m| m == module)
    }

    /// The tunnel runs when its profile is on (the compose files' name for it) and there's a
    /// tunnel made by the setup (its credentials on disk) or a token.
    pub fn tunnel(&self) -> Option<Tunnel> {
        if !self.list("COMPOSE_PROFILES").iter().any(|p| p == "tunnel") {
            return None;
        }
        if let (Some(id), Some(hostname)) = (self.get(crate::network::TUNNEL_ID), self.get(crate::network::TUNNEL_HOSTNAME)) {
            if crate::cloudflare::credentials().exists() {
                return Some(Tunnel::Managed { id: id.to_string(), hostname: hostname.to_string() });
            }
        }
        self.get("TUNNEL_TOKEN").map(|t| Tunnel::Token(t.to_string()))
    }
}

/// The tunnel's token: out of tpcloud.env, which the `tpcloud` group (people on this machine) reads,
/// and in a file only root reads (backed up with the other keys, beside the copies).
pub fn tunnel_token_file() -> PathBuf {
    paths::state_dir().join("keys/tunnel/token")
}

/// Puts the secrets the settings hold in their place: a token still in tpcloud.env (written by
/// hand, or by a version before this one) moves to its file the first time root reads them.
fn secrets_into(cloud: &mut BTreeMap<String, String>) {
    secrets_at(cloud, &paths::env_file(), &tunnel_token_file(), unsafe { libc::geteuid() } == 0);
}

fn secrets_at(cloud: &mut BTreeMap<String, String>, env: &Path, token_file: &Path, root: bool) {
    if root {
        if let Some(token) = cloud.get("TUNNEL_TOKEN").filter(|t| !t.trim().is_empty()).cloned() {
            match save_secret(token_file, token.trim()).and_then(|_| crate::envfile::set(env, "TUNNEL_TOKEN", "")) {
                Ok(()) => println!("tpcloud: the tunnel's token is now only root's ({})", token_file.display()),
                Err(err) => eprintln!("tpcloud: couldn't move the tunnel's token out of tpcloud.env: {err:#}"),
            }
        }
    }
    match std::fs::read_to_string(token_file) {
        Ok(token) if !token.trim().is_empty() => {
            cloud.insert("TUNNEL_TOKEN".into(), token.trim().to_string());
        }
        _ => {}
    }
}

/// `value` in `path`, root's alone (its folder 700, the file 600), replaced whole.
pub fn save_secret(path: &Path, value: &str) -> anyhow::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
    let dir = path.parent().ok_or_else(|| anyhow::anyhow!("{} has no folder", path.display()))?;
    std::fs::DirBuilder::new().recursive(true).mode(0o700).create(dir)?;
    std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700))?;
    let tmp = dir.join(format!(".{}.tmp", path.file_name().unwrap_or_default().to_string_lossy()));
    let _ = std::fs::remove_file(&tmp);
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(&tmp)?;
    f.write_all(value.as_bytes())?;
    f.sync_all()?;
    std::fs::rename(&tmp, path)?;
    Ok(())
}

fn read_all(path: &Path) -> BTreeMap<String, String> {
    let mut map = BTreeMap::new();
    let Ok(text) = std::fs::read_to_string(path) else { return map };
    for line in text.lines() {
        let line = line.trim_start();
        if line.starts_with('#') {
            continue;
        }
        if let Some((key, value)) = line.split_once('=') {
            if !key.is_empty() && key.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
                map.insert(key.to_string(), envfile::strip_comment(value).trim_matches('"').to_string());
            }
        }
    }
    map
}

/// "127.0.0.1:8080" → ("127.0.0.1", 8080); "80" → ("0.0.0.0", 80).
fn split_publish(value: &str, default: (&str, u16)) -> (String, u16) {
    let value = value.trim();
    if value.is_empty() {
        return (default.0.to_string(), default.1);
    }
    match value.rsplit_once(':') {
        Some((host, port)) => (host.to_string(), port.parse().unwrap_or(default.1)),
        None => ("0.0.0.0".to_string(), value.parse().unwrap_or(default.1)),
    }
}

/// The gateway's site address and bind host. A plain-HTTP site (behind a tunnel) listened on
/// port 80 inside its container, published on the host as TPCLOUD_HTTP_PUBLISH; here Caddy
/// listens there directly, for whatever name the request carries (only the tunnel and other
/// local proxies reach it, and a network has several names). An HTTPS site binds 80 and 443.
pub fn gateway_site(settings: &Settings) -> (String, String) {
    let site = settings.get("TPCLOUD_SITE").unwrap_or(":80").to_string();
    let (bind, port) = split_publish(settings.get("TPCLOUD_HTTP_PUBLISH").unwrap_or(""), ("127.0.0.1", 8080));
    let plain = site.starts_with("http://") || site.starts_with(':');
    if !plain {
        return (site, "0.0.0.0".into());
    }
    (format!(":{port}"), bind)
}

/// Where a proxy on this machine (the tunnel) reaches the gateway's plain-HTTP site.
pub fn http_origin(settings: &Settings) -> String {
    let (bind, port) = split_publish(settings.get("TPCLOUD_HTTP_PUBLISH").unwrap_or(""), ("127.0.0.1", 8080));
    let host = if bind == "0.0.0.0" || bind.is_empty() { "127.0.0.1".to_string() } else { bind };
    format!("http://{host}:{port}")
}

/// How the Cloudflare tunnel runs, if it does.
pub enum Tunnel {
    /// One made by hand in Cloudflare's dashboard (its ingress lives there): just its token.
    Token(String),
    /// One the setup made in the owner's account, run from its credentials with our own ingress.
    Managed { id: String, hostname: String },
}

/// The settings auth reads (services/auth/app/config.py), out of a file that also holds secrets it
/// has no use for.
const AUTH_SETTINGS: [&str; 7] = ["TPCLOUD_URL", "RP_ID", "RP_NAME", "TPCLOUD_MODULES", "TPCLOUD_GEOIP", "TPCLOUD_NETWORK_ID", "TPCLOUD_NETWORK_NAME"];

pub fn plan(settings: &Settings) -> Vec<Service> {
    let rt = paths::runtime_dir();
    let state = paths::state_dir();
    let python = rt.join("python/bin/python3");
    let path_var = format!("{}:/usr/local/bin:/usr/bin:/bin", rt.join("bin").display());
    let url = settings.get("TPCLOUD_URL").unwrap_or("").to_string();
    let mut services = Vec::new();

    let base = |pythonpath: PathBuf| -> BTreeMap<String, String> {
        let mut env = BTreeMap::new();
        env.insert("PATH".into(), path_var.clone());
        env.insert("PYTHONPATH".into(), pythonpath.display().to_string());
        env.insert("PYTHONDONTWRITEBYTECODE".into(), "1".into());
        env.insert("PYTHONUNBUFFERED".into(), "1".into());
        env.insert("LANG".into(), "C.UTF-8".into());
        env
    };
    let uvicorn = |module: &str, port: u16, app_dir: &Path| -> Vec<String> {
        ["-m", "uvicorn", module, "--host", "127.0.0.1", "--port", &port.to_string(), "--app-dir"]
            .iter()
            .map(|s| s.to_string())
            .chain([app_dir.display().to_string()])
            .collect()
    };

    let home_on = settings.has_module("home");
    if home_on {
        services.push(Service {
            name: "mqtt-broker".into(),
            program: rt.join("bin/mosquitto"),
            args: vec!["-c".into(), state.join("run/mosquitto.conf").display().to_string()],
            env: BTreeMap::new(),
            cwd: state.join("home/mosquitto"),
            // Straight as nobody (its folder's owner): it never needs root, not even to start.
            user: Some(harden::NOBODY),
            bind_low_ports: false,
            oneshot: false,
        });
    }

    // Only the settings auth reads: never the whole file, which holds the tunnel's token.
    let mut env = base(rt.join("py/auth"));
    for (k, v) in harden::filtered(&settings.cloud).filter(|(k, _)| AUTH_SETTINGS.contains(&k.as_str())) {
        env.insert(k.clone(), v.clone());
    }
    env.insert("DATABASE_URL".into(), format!("sqlite:///{}", state.join("data/auth/tpauth.db").display()));
    // Two-step verification secrets are encrypted with this, kept out of the database's folder.
    env.insert("TPCLOUD_TOTP_KEY_FILE".into(), state.join("keys/auth/totp.key").display().to_string());
    env.insert("TPCLOUD_VERSION".into(), env!("CARGO_PKG_VERSION").into());
    env.insert("TPCLOUD_BUILD".into(), crate::runtime::local_build());
    // Where the host's update state and admins' requests live (the Server screen).
    env.insert("TPCLOUD_STATE_DIR".into(), state.display().to_string());
    env.insert("TPCLOUD_ADDRESSES".into(), crate::network::addresses(settings).join(","));
    let local: Vec<String> = crate::network::local_names(settings).iter().map(|n| format!("https://{n}")).collect();
    env.insert("TPCLOUD_LOCAL_ADDRESSES".into(), local.join(","));
    // Modules' own origins, which use the network's passkeys too (WebAuthn's related origins).
    env.insert("TPCLOUD_MODULE_ORIGINS".into(), crate::modules::own_origins(settings).join(","));
    // Only a site served with the host's own authority has a certificate for apps to pin.
    if settings.get("TPCLOUD_TLS") == Some("internal") || !crate::network::local_names(settings).is_empty() {
        env.insert("TPCLOUD_CA_CERT".into(), crate::network::published_ca().display().to_string());
    }
    // External modules: their cards for the dashboard and their keys for the list of accounts.
    env.insert("TPCLOUD_EXTERNAL_MODULES_FILE".into(), crate::modules::cards_file().display().to_string());
    env.insert("TPCLOUD_MODULE_KEYS_FILE".into(), crate::modules::keys_file().display().to_string());
    env.insert("TPCLOUD_INTERNAL_KEY".into(), internal_key().to_string());
    services.push(Service {
        name: "auth".into(),
        program: python.clone(),
        args: uvicorn("main:app", AUTH_PORT, &rt.join("code/auth")),
        env,
        cwd: state.join("data/auth"),
        user: harden::auth_ids(),
        bind_low_ports: false,
        oneshot: false,
    });

    if settings.has_module("store") {
        let mut env = base(rt.join("py/store"));
        env.insert("TPCLOUD_URL".into(), url.clone());
        env.insert("AUTH_SERVICE_URL".into(), format!("http://127.0.0.1:{AUTH_PORT}"));
        env.insert("EXTERNAL_DISK_PATH".into(), settings.get("EXTERNAL_DISK_PATH").unwrap_or("/mnt/external").to_string());
        env.insert("DATA_DIR".into(), state.join("data/store").display().to_string());
        // Previews take gigabytes: on the files disk, not on the system's (often an SD card).
        let cache = settings.get("EXTERNAL_DISK_PATH").filter(|f| !f.is_empty()).map(|f| std::path::Path::new(f).join(".tpcloud-cache"));
        if let Some(cache) = &cache {
            env.insert("CACHE_DIR".into(), cache.display().to_string());
        }
        env.insert("TPCLOUD_INTERNAL_KEY".into(), internal_key().to_string());
        if let Some(tz) = settings.get("PHOTO_TIMEZONE") {
            env.insert("PHOTO_TIMEZONE".into(), tz.to_string());
        }
        if let Some(mount) = settings.get("TPSTORE_BACKUP_MOUNT") {
            let mount = mount.trim_end_matches('/');
            env.insert("BACKUP_SOURCE".into(), format!("{mount}/storage/"));
            env.insert("BACKUP_DEST".into(), format!("{mount}/backup/"));
            // TPCloud's own backups kept on that disk must survive the files' mirror (--delete).
            let mut exclude = Vec::new();
            if let Some(dir) = settings.get("TPCLOUD_BACKUP_DIR").filter(|d| !d.is_empty()) {
                if let Some(rel) = std::path::Path::new(dir).strip_prefix(format!("{mount}/backup")).ok().filter(|r| r.components().next().is_some()) {
                    exclude.push(format!("/{}/", rel.display()));
                }
            }
            // Previews can be made again: not worth a place in the mirror.
            if let Some(rel) = cache.as_ref().and_then(|c| c.strip_prefix(format!("{mount}/storage")).ok()) {
                exclude.push(format!("/{}/", rel.display()));
            }
            // External modules' storage that isn't to be backed up (modules.rs).
            exclude.extend(crate::modules::mirror_excludes(Path::new(&format!("{mount}/storage"))));
            if !exclude.is_empty() {
                env.insert("BACKUP_EXCLUDE".into(), exclude.join(","));
            }
        }
        services.push(Service {
            name: "store-api".into(),
            program: python.clone(),
            args: uvicorn("app.main:app", STORE_PORT, &rt.join("code/store")),
            env,
            cwd: state.join("data/store"),
            user: harden::user_for(harden::STORE),
            bind_low_ports: false,
            oneshot: false,
        });
    }

    if home_on {
        let mut env = base(rt.join("py/home"));
        for (k, v) in harden::filtered(&settings.home) {
            env.entry(k.clone()).or_insert_with(|| v.clone());
        }
        env.insert("DATABASE_URL".into(), format!("sqlite:///{}", state.join("home/db/tphome.db").display()));
        env.insert("FIRMWARE_DIR".into(), state.join("home/db/firmwares").display().to_string());
        env.insert("MQTT_BROKER".into(), "127.0.0.1".into());
        env.insert("AUTH_URL".into(), format!("http://127.0.0.1:{AUTH_PORT}"));
        services.push(Service {
            name: "home-api".into(),
            program: python.clone(),
            args: uvicorn("main:app", HOME_PORT, &rt.join("code/home")),
            env,
            cwd: state.join("home/db"),
            user: harden::user_for(harden::HOME),
            bind_low_ports: false,
            oneshot: false,
        });
    }

    // Brain: the vault (git), its index and the grants live in data/brain, owned by the service
    // user like auth's data; it needs nothing else on the machine (git is done in Python).
    if settings.has_module("brain") {
        let mut env = base(rt.join("py/brain"));
        env.insert("TPCLOUD_URL".into(), url.clone());
        env.insert("TPCLOUD_STATE_DIR".into(), state.display().to_string());
        env.insert("AUTH_SERVICE_URL".into(), format!("http://127.0.0.1:{AUTH_PORT}"));
        env.insert("DATA_DIR".into(), state.join("data/brain").display().to_string());
        env.insert("TPCLOUD_INTERNAL_KEY".into(), internal_key().to_string());
        if settings.has_module("store") {
            env.insert("STORE_SERVICE_URL".into(), format!("http://127.0.0.1:{STORE_PORT}"));
        }
        if settings.has_module("home") {
            env.insert("HOME_SERVICE_URL".into(), format!("http://127.0.0.1:{HOME_PORT}"));
        }
        // External modules that answer the owner's AIs through it.
        env.insert("TPCLOUD_MODULE_MCP_FILE".into(), crate::modules::mcp_file().display().to_string());
        // The panel shows whether the brain is backed up, and where.
        env.insert("BRAIN_BACKUP_STATUS".into(), state.join("run/backup.json").display().to_string());
        if let Some(dir) = settings.get("TPCLOUD_BACKUP_DIR") {
            env.insert("BRAIN_BACKUP_DIR".into(), dir.to_string());
        }
        if let Some(dir) = settings.get("TPCLOUD_BACKUP_COPY") {
            env.insert("BRAIN_BACKUP_COPY".into(), dir.to_string());
        }
        services.push(Service {
            name: "brain-api".into(),
            program: python.clone(),
            args: uvicorn("app.main:app", BRAIN_PORT, &rt.join("code/brain")),
            env,
            cwd: state.join("data/brain"),
            user: harden::user_for(harden::BRAIN),
            bind_low_ports: false,
            oneshot: false,
        });
    }

    // Machines: how this server is, it asks the supervisor (it can't see it all as its own user).
    if settings.has_module("machines") {
        let mut env = base(rt.join("py/machines"));
        env.insert("TPCLOUD_URL".into(), url.clone());
        env.insert("TPCLOUD_STATE_DIR".into(), state.display().to_string());
        env.insert("AUTH_SERVICE_URL".into(), format!("http://127.0.0.1:{AUTH_PORT}"));
        env.insert("DATA_DIR".into(), state.join("data/machines").display().to_string());
        services.push(Service {
            name: "machines-api".into(),
            program: python.clone(),
            args: uvicorn("app.main:app", MACHINES_PORT, &rt.join("code/machines")),
            env,
            cwd: state.join("data/machines"),
            user: harden::user_for(harden::MACHINES),
            bind_low_ports: false,
            oneshot: false,
        });
    }

    // External modules' processes, started before the gateway that sends requests to them.
    services.extend(crate::modules::services(settings));

    let (site, bind) = gateway_site(settings);
    let (ota_bind, ota_port) = split_publish(settings.get("TPCLOUD_OTA_PUBLISH").unwrap_or(""), ("127.0.0.1", 8081));
    let mut env = BTreeMap::new();
    env.insert("PATH".into(), path_var.clone());
    env.insert("HOME".into(), state.join("caddy").display().to_string());
    env.insert("XDG_DATA_HOME".into(), state.join("caddy/data").display().to_string());
    env.insert("XDG_CONFIG_HOME".into(), state.join("caddy/config").display().to_string());
    env.insert("TPCLOUD_SITE".into(), site);
    env.insert("TPCLOUD_BIND".into(), bind);
    env.insert("TPCLOUD_TLS".into(), settings.get("TPCLOUD_TLS").unwrap_or("none").to_string());
    env.insert("TPCLOUD_OTA_SITE".into(), format!(":{ota_port}"));
    env.insert("TPCLOUD_OTA_BIND".into(), ota_bind);
    env.insert("TPCLOUD_AUTH_UPSTREAM".into(), format!("127.0.0.1:{AUTH_PORT}"));
    env.insert("TPCLOUD_STORE_UPSTREAM".into(), format!("127.0.0.1:{STORE_PORT}"));
    env.insert("TPCLOUD_HOME_UPSTREAM".into(), format!("127.0.0.1:{HOME_PORT}"));
    env.insert("TPCLOUD_BRAIN_UPSTREAM".into(), format!("127.0.0.1:{BRAIN_PORT}"));
    env.insert("TPCLOUD_MACHINES_UPSTREAM".into(), format!("127.0.0.1:{MACHINES_PORT}"));
    env.insert("TPCLOUD_WEB_ROOT".into(), rt.join("web").display().to_string());
    // The main address's origin: the local sites let its pages read what they fetch there (the
    // home route, see the Caddyfile's `home_route`).
    let url = settings.get("TPCLOUD_URL").unwrap_or("").trim_end_matches('/');
    let origin = url.split_once("://").map(|(scheme, rest)| format!("{scheme}://{}", rest.split('/').next().unwrap_or(""))).unwrap_or_default();
    env.insert("TPCLOUD_PUBLIC_ORIGIN".into(), origin);
    // The only proxy in front of Caddy here is cloudflared, on this machine: the client's address is
    // taken from its headers only when the request comes from loopback. A device on the home network
    // reaches Caddy directly and can't claim another address (to dodge the sign-in limits, say).
    env.insert("TPCLOUD_TRUSTED_PROXIES".into(), "127.0.0.1/32 ::1/128".into());
    env.insert("TPCLOUD_CADDY_EXTRA".into(), state.join("gateway-extra").display().to_string());
    env.insert("TPCLOUD_CADDY_SITES".into(), crate::network::caddy_sites_dir().display().to_string());
    env.insert("TPCLOUD_MODULE_ROUTES".into(), crate::modules::routes_dir().display().to_string());
    env.insert("TPCLOUD_MODULE_LAN_ROUTES".into(), crate::modules::lan_routes_dir().display().to_string());
    services.push(Service {
        name: "gateway".into(),
        program: rt.join("bin/caddy"),
        args: ["run", "--adapter", "caddyfile", "--config"].iter().map(|s| s.to_string()).chain([rt.join("Caddyfile").display().to_string()]).collect(),
        env,
        cwd: state.join("caddy"),
        user: harden::user_for(harden::GATEWAY),
        bind_low_ports: true,
        oneshot: false,
    });

    if let Some(tunnel) = settings.tunnel() {
        let mut env = BTreeMap::new();
        env.insert("HOME".into(), state.join("cloudflared").display().to_string());
        let mut args: Vec<String> = ["tunnel", "--no-autoupdate"].iter().map(|s| s.to_string()).collect();
        match tunnel {
            Tunnel::Token(token) => {
                env.insert("TUNNEL_TOKEN".into(), token);
            }
            Tunnel::Managed { .. } => {
                args.extend(["--config".into(), crate::cloudflare::config_path().display().to_string()]);
            }
        }
        args.push("run".into());
        services.push(Service {
            name: "cloudflared".into(),
            program: rt.join("bin/cloudflared"),
            args,
            env,
            cwd: state.join("cloudflared"),
            user: harden::user_for(harden::TUNNEL),
            bind_low_ports: false,
            oneshot: false,
        });
    }
    services
}

/// Mosquitto's settings, written next to the other runtime files on every start.
pub fn mosquitto_conf() -> String {
    format!(
        "listener 1883\nallow_anonymous true\npersistence true\npersistence_location {}/\nlog_dest stdout\n",
        paths::state_dir().join("home/mosquitto").display()
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_tunnels_token_leaves_the_settings_file() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let dir = std::env::temp_dir().join(format!("tpcloud-secrets-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let (env, token) = (dir.join("tpcloud.env"), dir.join("keys/tunnel/token"));
        std::fs::write(&env, "TPCLOUD_URL=https://x\nTUNNEL_TOKEN=eyJsecret\nCOMPOSE_PROFILES=tunnel\n").unwrap();
        std::fs::set_permissions(&env, std::fs::Permissions::from_mode(0o640)).unwrap();
        // Someone who isn't root reads the settings: nothing moves, and there's no token to read.
        let mut cloud = read_all(&env);
        secrets_at(&mut cloud, &env, &token, false);
        assert!(!token.exists() && std::fs::read_to_string(&env).unwrap().contains("eyJsecret"));
        // Root: it moves, and still reads as the setting it was.
        let mut cloud = read_all(&env);
        secrets_at(&mut cloud, &env, &token, true);
        assert_eq!(cloud.get("TUNNEL_TOKEN").map(String::as_str), Some("eyJsecret"));
        let text = std::fs::read_to_string(&env).unwrap();
        assert!(!text.contains("eyJsecret") && text.contains("TUNNEL_TOKEN=\n") && text.contains("COMPOSE_PROFILES=tunnel"), "{text}");
        assert_eq!(std::fs::metadata(&token).unwrap().mode() & 0o777, 0o600);
        assert_eq!(std::fs::metadata(token.parent().unwrap()).unwrap().mode() & 0o777, 0o700);
        // Read again later, from the file only.
        let mut again = read_all(&env);
        secrets_at(&mut again, &env, &token, true);
        assert_eq!(again.get("TUNNEL_TOKEN").map(String::as_str), Some("eyJsecret"));
        // Never written through a link left where the copy is made.
        std::os::unix::fs::symlink(dir.join("elsewhere"), dir.join("keys/tunnel/.token.tmp")).unwrap();
        save_secret(&token, "new").unwrap();
        assert!(!dir.join("elsewhere").exists());
        assert_eq!(std::fs::read_to_string(&token).unwrap(), "new");
        std::fs::remove_dir_all(&dir).unwrap();
    }

    fn settings(pairs: &[(&str, &str)]) -> Settings {
        Settings { cloud: pairs.iter().map(|(k, v)| (k.to_string(), v.to_string())).collect(), home: BTreeMap::new() }
    }

    #[test]
    fn plain_sites_listen_where_the_container_was_published() {
        assert_eq!(gateway_site(&settings(&[("TPCLOUD_SITE", "http://cloud.example.com")])), (":8080".into(), "127.0.0.1".into()));
        assert_eq!(gateway_site(&settings(&[("TPCLOUD_SITE", ":80")])), (":8080".into(), "127.0.0.1".into()));
        assert_eq!(gateway_site(&settings(&[("TPCLOUD_SITE", ":80"), ("TPCLOUD_HTTP_PUBLISH", "0.0.0.0:80")])), (":80".into(), "0.0.0.0".into()));
        assert_eq!(gateway_site(&settings(&[("TPCLOUD_SITE", "cloud.example.com")])), ("cloud.example.com".into(), "0.0.0.0".into()));
    }

    #[test]
    fn publish_values() {
        assert_eq!(split_publish("80", ("127.0.0.1", 8081)), ("0.0.0.0".into(), 80));
        assert_eq!(split_publish("", ("127.0.0.1", 8081)), ("127.0.0.1".into(), 8081));
        assert_eq!(split_publish("127.0.0.1:8080", ("x", 1)), ("127.0.0.1".into(), 8080));
    }
}
