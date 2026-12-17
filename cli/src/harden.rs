//! Who owns what, and as whom things run. Applied on every start, so a server set up by an older
//! version (or adopted from Docker with the clones' owners) ends up the same as a fresh one.
//!
//! - Every service runs as a system user of its own (no shell, no home), owning only its own folders,
//!   so a flaw in one can't read another's data nor reach root: auth as `tpcloud`, store-api as
//!   `tpcloud-store` (it owns the users' files), brain-api as `tpcloud-brain`, home-api as
//!   `tpcloud-home`, cloudflared as `tpcloud-tunnel` and Caddy as `tpcloud-gateway` (with only the
//!   right to listen on ports 80 and 443). Only the supervisor is root. A machine where those users
//!   can't be made falls back to how older versions ran (store and the gateway as root, the rest as
//!   `tpcloud`).
//! - Databases and caches are readable by their owner only. Settings, logs and the supervisor's
//!   state are readable by the `tpcloud` group (the people who use `tpcloud status`), never by
//!   other users of the machine.
//! - Settings files can't smuggle loader or interpreter variables into the processes.

use crate::{envfile, paths};
use std::collections::BTreeMap;
use std::ffi::CString;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};

pub const USER: &str = "tpcloud";
pub const STORE: &str = "tpcloud-store";
pub const BRAIN: &str = "tpcloud-brain";
pub const HOME: &str = "tpcloud-home";
pub const TUNNEL: &str = "tpcloud-tunnel";
pub const GATEWAY: &str = "tpcloud-gateway";
/// The services' own users, each in a group of its own (never the `tpcloud` group, which reads the
/// settings and their secrets).
pub const SERVICE_USERS: [&str; 5] = [STORE, BRAIN, HOME, TUNNEL, GATEWAY];
pub const NOBODY: (u32, u32) = (65534, 65534);

/// uid and gid of the `tpcloud` system user (auth's), if it exists.
pub fn service_ids() -> Option<(u32, u32)> {
    ids_of(USER)
}

/// uid and gid of a system user, if it exists (never root).
pub fn ids_of(user: &str) -> Option<(u32, u32)> {
    let name = CString::new(user).ok()?;
    let pw = unsafe { libc::getpwnam(name.as_ptr()) };
    if pw.is_null() {
        return None;
    }
    let (uid, gid) = unsafe { ((*pw).pw_uid, (*pw).pw_gid) };
    (uid != 0).then_some((uid, gid))
}

fn group_gid() -> Option<u32> {
    let name = CString::new(USER).ok()?;
    let gr = unsafe { libc::getgrnam(name.as_ptr()) };
    (!gr.is_null()).then(|| unsafe { (*gr).gr_gid })
}

/// The `tpcloud` group (people allowed to read status and logs) and the `tpcloud` system user
/// the services run as, in that group.
pub fn ensure_accounts() {
    crate::platform::accounts::ensure_group_and_user(USER, service_ids().is_some());
    for user in SERVICE_USERS {
        crate::platform::accounts::ensure_group_and_user(user, ids_of(user).is_some());
    }
}

/// Who a service runs as: its own user, or, where it couldn't be made, what older versions used.
pub fn user_for(user: &str) -> Option<(u32, u32)> {
    ids_of(user).or_else(|| match user {
        STORE | GATEWAY => None,
        _ => service_ids(),
    })
}

/// Whether a folder can be given whole to a service: never a system folder or the place people's
/// homes or disks hang from (a files folder set to /mnt or /home by mistake would hand over far more).
pub fn dedicated(path: &Path) -> bool {
    const SYSTEM: [&str; 16] = ["/", "/bin", "/boot", "/dev", "/etc", "/home", "/lib", "/media", "/mnt", "/opt", "/proc", "/root", "/run", "/srv", "/sys", "/usr"];
    let text = path.to_string_lossy();
    let text = text.trim_end_matches('/');
    let text = if text.is_empty() { "/" } else { text };
    if SYSTEM.contains(&text) || text == "/tmp" || text == "/var" || text == "/var/lib" {
        return false;
    }
    // A person's home itself (/home/ana), not a folder inside it.
    !(path.parent() == Some(Path::new("/home")))
}

/// Gives a whole tree to `owner` once: children first and the top folder last, so a top folder
/// already owned by it means it was all done (a large files disk isn't walked again on every
/// start, and an interrupted pass starts over). `skip` are folders inside left as they are.
pub fn chown_tree_once(path: &Path, owner: (u32, u32), skip: &[PathBuf]) {
    use std::os::unix::fs::MetadataExt;
    let Ok(meta) = path.symlink_metadata() else { return };
    if (meta.uid(), meta.gid()) == owner {
        return;
    }
    println!("tpcloud: giving {} to its service (once; it may take a while)", path.display());
    chown_post_order(path, owner, skip);
}

fn chown_post_order(path: &Path, owner: (u32, u32), skip: &[PathBuf]) {
    if skip.iter().any(|s| s == path) {
        return;
    }
    let Ok(meta) = path.symlink_metadata() else { return };
    if meta.is_dir() {
        if let Ok(entries) = std::fs::read_dir(path) {
            for entry in entries.flatten() {
                chown_post_order(&entry.path(), owner, skip);
            }
        }
    }
    chown(path, owner);
}

fn set(path: &Path, mode: u32, owner: (u32, u32)) {
    if !path.exists() {
        return;
    }
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(mode));
    chown(path, owner);
}

fn chown(path: &Path, (uid, gid): (u32, u32)) {
    use std::os::unix::ffi::OsStrExt;
    if let Ok(c) = CString::new(path.as_os_str().as_bytes()) {
        unsafe { libc::lchown(c.as_ptr(), uid, gid) };
    }
}

pub fn chown_tree(path: &Path, owner: (u32, u32)) {
    if path.symlink_metadata().is_err() {
        return;
    }
    chown(path, owner);
    if path.is_dir() && !path.symlink_metadata().map(|m| m.file_type().is_symlink()).unwrap_or(false) {
        if let Ok(entries) = std::fs::read_dir(path) {
            for entry in entries.flatten() {
                chown_tree(&entry.path(), owner);
            }
        }
    }
}

/// Owners and permissions of the state folder and the files disk's top folders.
pub fn secure_state() {
    let state = paths::state_dir();
    let root = (0, 0);
    let group = (0, group_gid().unwrap_or(0));
    let svc = service_ids().unwrap_or(root);
    let store = user_for(STORE).unwrap_or(root);
    let brain = user_for(BRAIN).unwrap_or(svc);
    let home = user_for(HOME).unwrap_or(svc);
    let tunnel = user_for(TUNNEL).unwrap_or(svc);
    let gateway = user_for(GATEWAY).unwrap_or(root);

    std::fs::create_dir_all(state.join("cloudflared")).ok();
    // Others may only pass through (Mosquitto, as nobody, needs its folder under home/).
    set(&state, 0o751, group);
    set(&state.join("tpcloud.env"), 0o640, group);
    // Old addresses' redirects and the extra sites the gateway reads: no secrets in them.
    set(&state.join("gateway-extra"), 0o755, root);
    set(&state.join("logs"), 0o750, group);
    // The supervisor's state: the `tpcloud` group (auth, people running `tpcloud status`) reads it;
    // the others may only reach what's theirs in it by name (the gateway's sites, the CA
    // certificate, the backups' status for Brain, the control socket, which checks who connects).
    set(&state.join("run"), 0o751, group);
    set(&state.join("run/caddy-sites"), 0o755, root);
    set(&crate::network::published_ca(), 0o644, root);
    set(&state.join("run/backup.json"), 0o644, root);
    // Auth (group tpcloud) leaves admins' requests here for the supervisor: only that.
    std::fs::create_dir_all(state.join("requests")).ok();
    set(&state.join("requests"), 0o770, group);
    // Caddy's certificates and the local authority's key: the gateway's only.
    set(&state.join("caddy"), 0o700, gateway);
    chown_tree(&state.join("caddy"), gateway);
    set(&state.join("data"), 0o711, root);
    set(&state.join("data/store"), 0o700, store);
    // Walked on every start (a restore puts databases back as root); the cache is a few thousand files.
    chown_tree(&state.join("data/store"), store);
    set(&state.join("data/auth"), 0o700, svc);
    chown_tree(&state.join("data/auth"), svc);
    // Keys of what the databases keep encrypted, apart from them (backups too, see backup.rs):
    // auth's own, made by auth the first time.
    std::fs::create_dir_all(state.join("keys/auth")).ok();
    set(&state.join("keys"), 0o711, root);
    set(&state.join("keys/auth"), 0o700, svc);
    chown_tree(&state.join("keys/auth"), svc);
    // Brain: every account's notes, in the clear like the rest for now; its own user's only.
    set(&state.join("data/brain"), 0o700, brain);
    chown_tree(&state.join("data/brain"), brain);
    set(&state.join("home"), 0o711, root);
    set(&state.join("home/home.env"), 0o640, group);
    set(&state.join("home/db"), 0o700, home);
    chown_tree(&state.join("home/db"), home);
    set(&state.join("home/mosquitto"), 0o700, NOBODY);
    chown_tree(&state.join("home/mosquitto"), NOBODY);
    set(&state.join("cloudflared"), 0o700, tunnel);
    chown_tree(&state.join("cloudflared"), tunnel);
    // The Cloudflare login can manage every tunnel of the domain: root's only.
    set(&state.join("cloudflare"), 0o700, root);

    // The users' files are Store's, and nobody else's on the machine. TPCloud's own backups, when
    // kept on that disk, stay root's.
    let settings = paths::env_file();
    let backups: Vec<PathBuf> = ["TPCLOUD_BACKUP_DIR", "TPCLOUD_BACKUP_COPY"]
        .iter()
        .filter_map(|k| envfile::get(&settings, k).filter(|d| !d.is_empty()).map(PathBuf::from))
        .collect();
    let mut skip = backups.clone();
    skip.push(state.clone());
    if let Some(files) = envfile::get(&settings, "EXTERNAL_DISK_PATH").filter(|f| !f.is_empty()) {
        let files = PathBuf::from(files);
        if files != state && !state.starts_with(&files) && dedicated(&files) {
            chown_tree_once(&files, store, &skip);
            for area in ["users", "photos", "shared"] {
                set(&files.join(area), 0o700, store);
            }
        }
    }
    // Store's mirror of the files disk (Settings → Backup): written by store-api with rsync.
    if let Some(mount) = envfile::get(&settings, "TPSTORE_BACKUP_MOUNT").filter(|m| !m.is_empty()) {
        let dest = Path::new(mount.trim_end_matches('/')).join("backup");
        if dest.is_dir() && dedicated(&dest) {
            chown_tree_once(&dest, store, &skip);
        }
    }
}

/// Variables a settings file must never set for a process: the dynamic loader's, the
/// interpreters' and the shell's. Settings are root's, but this keeps a mistake (or an old file
/// owned by someone else) from becoming code run by a service.
pub fn is_dangerous(key: &str) -> bool {
    const EXACT: [&str; 9] = ["PATH", "HOME", "SHELL", "ENV", "BASH_ENV", "IFS", "NODE_OPTIONS", "GCONV_PATH", "TMPDIR"];
    const PREFIXES: [&str; 6] = ["LD_", "DYLD_", "PYTHON", "PERL5", "RUBY", "MALLOC_"];
    EXACT.contains(&key) || PREFIXES.iter().any(|p| key.starts_with(p))
}

pub fn filtered(settings: &BTreeMap<String, String>) -> impl Iterator<Item = (&String, &String)> {
    settings.iter().filter(|(k, _)| !is_dangerous(k))
}

/// For `Command::pre_exec`: drop every group and become `owner`. Runs in the child after fork.
pub fn drop_to(owner: (u32, u32)) -> std::io::Result<()> {
    unsafe {
        if libc::setgroups(0, std::ptr::null()) != 0 || libc::setgid(owner.1) != 0 || libc::setuid(owner.0) != 0 {
            return Err(std::io::Error::last_os_error());
        }
    }
    Ok(())
}

/// `drop_to`, keeping only CAP_NET_BIND_SERVICE as an ambient capability, so the program it runs
/// (Caddy) can listen on 80 and 443 as its own user and has no other root power. Linux only.
pub fn drop_to_keeping_low_ports(owner: (u32, u32)) -> std::io::Result<()> {
    const CAP_NET_BIND_SERVICE: u32 = 10;
    const VERSION_3: u32 = 0x2008_0522;
    #[repr(C)]
    struct Header {
        version: u32,
        pid: i32,
    }
    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Data {
        effective: u32,
        permitted: u32,
        inheritable: u32,
    }
    let fail = || Err(std::io::Error::last_os_error());
    unsafe {
        // Keep the permitted set across the change of user, then narrow it to the one capability.
        if libc::prctl(libc::PR_SET_KEEPCAPS, 1 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong) != 0 {
            return fail();
        }
        drop_to(owner)?;
        let bit = 1u32 << CAP_NET_BIND_SERVICE;
        let header = Header { version: VERSION_3, pid: 0 };
        let data = [Data { effective: bit, permitted: bit, inheritable: bit }, Data { effective: 0, permitted: 0, inheritable: 0 }];
        if libc::syscall(libc::SYS_capset, &header as *const Header, data.as_ptr()) != 0 {
            return fail();
        }
        if libc::prctl(libc::PR_CAP_AMBIENT, libc::PR_CAP_AMBIENT_RAISE as libc::c_ulong, CAP_NET_BIND_SERVICE as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong) != 0 {
            return fail();
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::is_dangerous;

    #[test]
    fn only_dedicated_folders_are_handed_over_whole() {
        use super::dedicated;
        use std::path::Path;
        for bad in ["/", "/mnt", "/mnt/", "/home", "/home/ana", "/var", "/var/lib", "/srv", "/media", "/usr"] {
            assert!(!dedicated(Path::new(bad)), "{bad}");
        }
        for good in ["/mnt/storage", "/srv/tpcloud", "/var/lib/tpcloud/files", "/home/ana/tpcloud", "/media/disk1/files"] {
            assert!(dedicated(Path::new(good)), "{good}");
        }
    }

    #[test]
    fn hands_a_tree_over_children_first() {
        use std::os::unix::fs::MetadataExt;
        if unsafe { libc::geteuid() } != 0 {
            return;
        }
        let base = std::env::temp_dir().join(format!("tpcloud-chown-test-{}", std::process::id()));
        std::fs::create_dir_all(base.join("users/a")).unwrap();
        std::fs::create_dir_all(base.join("backups")).unwrap();
        std::fs::write(base.join("users/a/f.txt"), "x").unwrap();
        super::chown_tree_once(&base, (4242, 4242), &[base.join("backups")]);
        for p in ["", "users", "users/a", "users/a/f.txt"] {
            assert_eq!(std::fs::metadata(base.join(p)).unwrap().uid(), 4242, "{p}");
        }
        assert_eq!(std::fs::metadata(base.join("backups")).unwrap().uid(), 0);
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn the_gateway_keeps_only_the_right_to_bind_low_ports() {
        use std::os::unix::process::CommandExt;
        if unsafe { libc::geteuid() } != 0 || !std::path::Path::new("/proc/self/status").exists() {
            return;
        }
        let mut cmd = std::process::Command::new("/bin/cat");
        cmd.arg("/proc/self/status");
        unsafe {
            cmd.pre_exec(|| {
                super::drop_to_keeping_low_ports(super::NOBODY)?;
                libc::prctl(libc::PR_SET_NO_NEW_PRIVS, 1 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong, 0 as libc::c_ulong);
                Ok(())
            });
        }
        let out = String::from_utf8(cmd.output().unwrap().stdout).unwrap();
        let field = |name: &str| out.lines().find(|l| l.starts_with(name)).unwrap().split_whitespace().nth(1).unwrap().to_string();
        assert_eq!(field("Uid:"), "65534");
        assert_eq!(field("CapEff:"), "0000000000000400", "{out}");
        assert_eq!(field("CapPrm:"), "0000000000000400");
        assert_eq!(field("CapAmb:"), "0000000000000400");
        assert_eq!(field("NoNewPrivs:"), "1");
    }

    #[test]
    fn refuses_loader_and_interpreter_variables() {
        for k in ["LD_PRELOAD", "LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONSTARTUP", "PATH", "BASH_ENV", "PERL5OPT"] {
            assert!(is_dangerous(k), "{k}");
        }
        for k in ["TPCLOUD_URL", "RP_ID", "TUNNEL_TOKEN", "WIFI_SSID", "MQTT_PORT", "TPCLOUD_GEOIP"] {
            assert!(!is_dangerous(k), "{k}");
        }
    }
}
