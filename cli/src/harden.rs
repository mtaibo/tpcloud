//! Who owns what, and as whom things run. Applied on every start, so a server set up by an older
//! version (or adopted from Docker with the clones' owners) ends up the same as a fresh one.
//!
//! - Every service runs as a system user of its own (no shell, no home), owning only its own folders,
//!   so a flaw in one can't read another's data nor reach root: auth as `tpcloud`, store-api as
//!   `tpcloud-store` (it owns the users' files), brain-api as `tpcloud-brain`, home-api as
//!   `tpcloud-home`, machines-api as `tpcloud-machines`, cloudflared as `tpcloud-tunnel` and Caddy as `tpcloud-gateway` (with only the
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
use std::path::{Path, PathBuf};

pub const USER: &str = "tpcloud";
pub const AUTH: &str = "tpcloud-auth";
pub const STORE: &str = "tpcloud-store";
pub const BRAIN: &str = "tpcloud-brain";
pub const MACHINES: &str = "tpcloud-machines";
pub const HOME: &str = "tpcloud-home";
pub const TUNNEL: &str = "tpcloud-tunnel";
pub const GATEWAY: &str = "tpcloud-gateway";
/// The services' own users, each in a group of its own (never the `tpcloud` group, which reads the
/// settings and their secrets).
pub const SERVICE_USERS: [&str; 7] = [AUTH, STORE, BRAIN, MACHINES, HOME, TUNNEL, GATEWAY];
pub const NOBODY: (u32, u32) = (65534, 65534);

/// uid and gid of the `tpcloud` system user (fallback for older setups without per-service users).
pub fn service_ids() -> Option<(u32, u32)> {
    ids_of(USER)
}

/// uid and gid of the `tpcloud-auth` user (or `tpcloud` fallback if it couldn't be made).
pub fn auth_ids() -> Option<(u32, u32)> {
    user_for(AUTH)
}

/// uid and gid of a system user, if it exists (never root). Reentrant (`getpwnam_r`): the control
/// socket asks this from a thread per connection, and plain `getpwnam` shares one static buffer
/// (two at once crashed the process).
pub fn ids_of(user: &str) -> Option<(u32, u32)> {
    let name = CString::new(user).ok()?;
    let mut pw: libc::passwd = unsafe { std::mem::zeroed() };
    let mut out: *mut libc::passwd = std::ptr::null_mut();
    let mut buf = vec![0 as libc::c_char; 16 * 1024];
    let rc = unsafe { libc::getpwnam_r(name.as_ptr(), &mut pw, buf.as_mut_ptr(), buf.len(), &mut out) };
    if rc != 0 || out.is_null() {
        return None;
    }
    (pw.pw_uid != 0).then_some((pw.pw_uid, pw.pw_gid))
}

fn group_gid() -> Option<u32> {
    let name = CString::new(USER).ok()?;
    let mut gr: libc::group = unsafe { std::mem::zeroed() };
    let mut out: *mut libc::group = std::ptr::null_mut();
    let mut buf = vec![0 as libc::c_char; 64 * 1024];
    let rc = unsafe { libc::getgrnam_r(name.as_ptr(), &mut gr, buf.as_mut_ptr(), buf.len(), &mut out) };
    (rc == 0 && !out.is_null()).then_some(gr.gr_gid)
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
    if let Some(ids) = ids_of(user) {
        return Some(ids);
    }
    let fallback = match user {
        STORE | GATEWAY => None,
        _ => service_ids(),
    };
    if unsafe { libc::geteuid() } == 0 {
        match fallback {
            None => eprintln!("tpcloud: warning: system user '{user}' does not exist; falling back to root (declare '{user}' or run `tpcloud install`)"),
            Some(_) => eprintln!("tpcloud: warning: system user '{user}' does not exist; falling back to '{USER}'"),
        }
    }
    fallback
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
    if meta.file_type().is_symlink() || (meta.uid(), meta.gid()) == owner {
        return;
    }
    println!("tpcloud: giving {} to its service (once; it may take a while)", path.display());
    chown_tree_fd(path, owner, skip, true);
}

fn cpath(path: &Path) -> Option<CString> {
    use std::os::unix::ffi::OsStrExt;
    CString::new(path.as_os_str().as_bytes()).ok()
}

/// Safely open a single path step under `parent_fd` without following symlinks.
pub fn open_nofollow_under(parent_fd: libc::c_int, name: &str, dir_only: bool) -> std::io::Result<libc::c_int> {
    let c = CString::new(name).map_err(|_| std::io::Error::new(std::io::ErrorKind::InvalidInput, "NUL in path"))?;
    let mut flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC;
    if dir_only {
        flags |= libc::O_DIRECTORY;
    }
    let fd = unsafe { libc::openat(parent_fd, c.as_ptr(), flags) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    Ok(fd)
}

/// Open a relative path under `root` component by component with `O_NOFOLLOW`, refusing any symlink
/// along the way. Returns a `File` for the final regular file (never a symlink or directory).
pub fn open_file_nofollow_under(root: &Path, rel: &[&str]) -> std::io::Result<std::fs::File> {
    use std::os::unix::io::FromRawFd;
    let Some((file_name, dirs)) = rel.split_last() else {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "empty relative path"));
    };
    let c_root = cpath(root).ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidInput, "bad root"))?;
    let mut dir_fd = unsafe { libc::open(c_root.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if dir_fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    for step in dirs {
        match open_nofollow_under(dir_fd, step, true) {
            Ok(next) => {
                unsafe { libc::close(dir_fd) };
                dir_fd = next;
            }
            Err(e) => {
                unsafe { libc::close(dir_fd) };
                return Err(e);
            }
        }
    }
    let file_fd = open_nofollow_under(dir_fd, file_name, false);
    unsafe { libc::close(dir_fd) };
    let file_fd = file_fd?;
    let file = unsafe { std::fs::File::from_raw_fd(file_fd) };
    let meta = file.metadata()?;
    if !meta.is_file() {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "not a regular file"));
    }
    Ok(file)
}

/// Verify that no existing component from `root` down through `rel` is a symlink.
pub fn verify_no_symlinks_under(root: &Path, rel: &[&str]) -> std::io::Result<()> {
    let mut cur = root.to_path_buf();
    if let Ok(m) = cur.symlink_metadata() {
        if m.file_type().is_symlink() {
            return Err(std::io::Error::new(std::io::ErrorKind::PermissionDenied, "symlink refused"));
        }
    }
    for step in rel {
        cur.push(step);
        if let Ok(m) = cur.symlink_metadata() {
            if m.file_type().is_symlink() {
                return Err(std::io::Error::new(std::io::ErrorKind::PermissionDenied, format!("symlink refused at {}", cur.display())));
            }
        }
    }
    Ok(())
}

/// Apply mode and owner directly to an open FD obtained with `O_NOFOLLOW` so a symlink at `path`
/// can never redirect root's `chmod`/`chown` to another file on the host.
fn set(path: &Path, mode: u32, (uid, gid): (u32, u32)) {
    let Ok(meta) = path.symlink_metadata() else { return };
    if meta.file_type().is_symlink() {
        eprintln!("tpcloud: refusing to set permissions on symlink {}", path.display());
        return;
    }
    let Some(c) = cpath(path) else { return };
    let mut flags = libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC | libc::O_NONBLOCK;
    if meta.is_dir() {
        flags |= libc::O_DIRECTORY;
    }
    let fd = unsafe { libc::open(c.as_ptr(), flags) };
    if fd < 0 {
        return;
    }
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut st) } == 0 {
        let kind = st.st_mode & libc::S_IFMT;
        if kind == libc::S_IFDIR || kind == libc::S_IFREG {
            unsafe {
                libc::fchmod(fd, mode as libc::mode_t);
                libc::fchown(fd, uid, gid);
            }
        }
    }
    unsafe { libc::close(fd) };
}

fn chown_tree_fd(path: &Path, (uid, gid): (u32, u32), skip: &[PathBuf], post_order: bool) {
    if skip.iter().any(|s| s == path) {
        return;
    }
    let Ok(meta) = path.symlink_metadata() else { return };
    if meta.file_type().is_symlink() {
        return;
    }
    let Some(c) = cpath(path) else { return };
    if !meta.is_dir() {
        unsafe { libc::lchown(c.as_ptr(), uid, gid) };
        return;
    }
    let fd = unsafe { libc::open(c.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if fd < 0 {
        return;
    }
    chown_dir_fd(fd, path, (uid, gid), skip, post_order);
}

/// Recursively `chown` a directory using only directory-relative `*at` syscalls (`openat` with
/// `O_NOFOLLOW | O_DIRECTORY` and `fchownat` with `AT_SYMLINK_NOFOLLOW`). Takes ownership of `fd`.
fn chown_dir_fd(fd: libc::c_int, path: &Path, (uid, gid): (u32, u32), skip: &[PathBuf], post_order: bool) {
    if !post_order {
        unsafe { libc::fchown(fd, uid, gid) };
    }
    let dup_fd = unsafe { libc::dup(fd) };
    if dup_fd >= 0 {
        let dir = unsafe { libc::fdopendir(dup_fd) };
        if dir.is_null() {
            unsafe { libc::close(dup_fd) };
        } else {
            loop {
                let ent = unsafe { libc::readdir(dir) };
                if ent.is_null() {
                    break;
                }
                let name_cstr = unsafe { std::ffi::CStr::from_ptr((*ent).d_name.as_ptr()) };
                let name_bytes = name_cstr.to_bytes();
                if name_bytes == b"." || name_bytes == b".." {
                    continue;
                }
                use std::os::unix::ffi::OsStrExt;
                let child_path = path.join(std::ffi::OsStr::from_bytes(name_bytes));
                if skip.iter().any(|s| s == &child_path) {
                    continue;
                }
                let mut st: libc::stat = unsafe { std::mem::zeroed() };
                if unsafe { libc::fstatat(fd, name_cstr.as_ptr(), &mut st, libc::AT_SYMLINK_NOFOLLOW) } != 0 {
                    continue;
                }
                let kind = st.st_mode & libc::S_IFMT;
                if kind == libc::S_IFLNK {
                    continue;
                }
                if kind == libc::S_IFDIR {
                    let sub_fd = unsafe { libc::openat(fd, name_cstr.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
                    if sub_fd >= 0 {
                        chown_dir_fd(sub_fd, &child_path, (uid, gid), skip, post_order);
                    }
                } else {
                    unsafe { libc::fchownat(fd, name_cstr.as_ptr(), uid, gid, libc::AT_SYMLINK_NOFOLLOW) };
                }
            }
            unsafe { libc::closedir(dir) };
        }
    }
    if post_order {
        unsafe { libc::fchown(fd, uid, gid) };
    }
    unsafe { libc::close(fd) };
}

pub fn chown_tree(path: &Path, owner: (u32, u32)) {
    chown_tree_fd(path, owner, &[], false);
}

/// Owners and permissions of the state folder and the files disk's top folders.
pub fn secure_state() {
    secure_state_at(&paths::state_dir());
}

fn secure_state_at(state: &Path) {
    let state = state.to_path_buf();
    let root = (0, 0);
    let group = (0, group_gid().unwrap_or(0));
    let svc = service_ids().unwrap_or(root);
    let auth = user_for(AUTH).unwrap_or(svc);
    let store = user_for(STORE).unwrap_or(root);
    let brain = user_for(BRAIN).unwrap_or(svc);
    let machines = user_for(MACHINES).unwrap_or(svc);
    let home = user_for(HOME).unwrap_or(svc);
    let tunnel = user_for(TUNNEL).unwrap_or(svc);
    let gateway = user_for(GATEWAY).unwrap_or(root);

    std::fs::create_dir_all(state.join("cloudflared")).ok();
    // Others may only pass through (Mosquitto, as nobody, needs its folder under home/).
    set(&state, 0o751, group);
    set(&state.join("tpcloud.env"), 0o640, group);
    // Old addresses' redirects and the extra sites the gateway reads: no secrets in them.
    set(&state.join("gateway-extra"), 0o755, root);
    // And what's in it: Caddy imports those files whole, so whoever could write one would run the
    // gateway (its certificates' keys, the modules' ports past their loopback firewall, no sign-in).
    for entry in std::fs::read_dir(state.join("gateway-extra")).into_iter().flatten().flatten() {
        if entry.file_type().is_ok_and(|t| t.is_file()) {
            set(&entry.path(), 0o644, root);
        }
    }
    set(&state.join("logs"), 0o750, group);
    // The supervisor's state: the `tpcloud` group (people running `tpcloud status`) reads it;
    // the services reach only what's theirs by name (the gateway's sites, the CA certificate,
    // update/backup status, the control socket, which checks SO_PEERCRED).
    set(&state.join("run"), 0o751, group);
    set(&state.join("run/caddy-sites"), 0o755, root);
    set(&crate::network::published_ca(), 0o644, root);
    set(&state.join("run/backup.json"), 0o644, root);
    set(&state.join("run/latest.json"), 0o644, root);
    set(&state.join("run/update.json"), 0o644, root);
    // Auth (its own `tpcloud-auth` user) leaves admins' requests here for the supervisor: only auth + root.
    std::fs::create_dir_all(state.join("requests")).ok();
    set(&state.join("requests"), 0o700, auth);
    chown_tree(&state.join("requests"), auth);
    // Caddy's certificates and the local authority's key: the gateway's only.
    set(&state.join("caddy"), 0o700, gateway);
    chown_tree(&state.join("caddy"), gateway);
    set(&state.join("data"), 0o711, root);
    set(&state.join("data/store"), 0o700, store);
    // Walked on every start (a restore puts databases back as root); the cache is a few thousand files.
    chown_tree(&state.join("data/store"), store);
    set(&state.join("data/auth"), 0o700, auth);
    chown_tree(&state.join("data/auth"), auth);
    // Keys of what the databases keep encrypted, apart from them (backups too, see backup.rs):
    // auth's own, made by auth the first time.
    std::fs::create_dir_all(state.join("keys/auth")).ok();
    set(&state.join("keys"), 0o711, root);
    set(&state.join("keys/auth"), 0o700, auth);
    chown_tree(&state.join("keys/auth"), auth);
    // Brain: every account's notes, in the clear like the rest for now; its own user's only.
    set(&state.join("data/brain"), 0o700, brain);
    chown_tree(&state.join("data/brain"), brain);
    // Machines: what each computer last said, and the fingerprints of their tokens.
    set(&state.join("data/machines"), 0o700, machines);
    chown_tree(&state.join("data/machines"), machines);
    set(&state.join("home"), 0o711, root);
    // The Wi-Fi's and the broker's passwords: root's alone (it hands them to tphome's service).
    set(&state.join("home/home.env"), 0o600, root);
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
    // External modules' storage (a media library) is theirs, not Store's (modules.rs).
    skip.extend(crate::modules::storage_paths());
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

    #[test]
    fn user_lookups_are_safe_from_many_threads() {
        // The control socket looks users up from a thread per connection.
        let threads: Vec<_> = (0..16)
            .map(|_| std::thread::spawn(|| (0..2000).for_each(|_| { let _ = (super::ids_of("nobody"), super::ids_of("root"), super::group_gid()); })))
            .collect();
        threads.into_iter().for_each(|t| t.join().unwrap());
        assert_eq!(super::ids_of("root"), None, "root is never a service user");
    }

    #[test]
    fn only_root_reads_the_home_settings() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir().join(format!("tpcloud-secure-state-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join("home")).unwrap();
        for f in ["tpcloud.env", "home/home.env"] {
            std::fs::write(base.join(f), "X=1\n").unwrap();
            std::fs::set_permissions(base.join(f), std::fs::Permissions::from_mode(0o644)).unwrap();
        }
        super::secure_state_at(&base);
        let mode = |f: &str| std::fs::metadata(base.join(f)).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode("home/home.env"), 0o600, "WIFI_PASS and MQTT_PASS");
        assert_eq!(mode("tpcloud.env"), 0o640, "the group still reads the rest");
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn only_root_writes_what_the_gateway_imports() {
        use std::os::unix::fs::PermissionsExt;
        let base = std::env::temp_dir().join(format!("tpcloud-gateway-extra-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(base.join("gateway-extra")).unwrap();
        // Copied from the old install with its owner's permissions: Caddy imports it whole.
        let extra = base.join("gateway-extra/owner.caddy");
        std::fs::write(&extra, "# nothing\n").unwrap();
        std::fs::set_permissions(&extra, std::fs::Permissions::from_mode(0o666)).unwrap();
        super::secure_state_at(&base);
        assert_eq!(std::fs::metadata(&extra).unwrap().permissions().mode() & 0o777, 0o644);
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn never_follows_symlinks_in_set_or_chown_tree() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let base = std::env::temp_dir().join(format!("tpcloud-symlink-harden-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let outside = base.join("outside");
        let tree = base.join("tree");
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::create_dir_all(&tree).unwrap();
        let target = outside.join("secret.txt");
        std::fs::write(&target, "top-secret").unwrap();
        std::fs::set_permissions(&target, std::fs::Permissions::from_mode(0o600)).unwrap();

        // Symlink directly passed to `set` must NOT change the target's mode.
        let file_link = tree.join("link.txt");
        std::os::unix::fs::symlink(&target, &file_link).unwrap();
        super::set(&file_link, 0o644, (0, 0));
        assert_eq!(std::fs::metadata(&target).unwrap().permissions().mode() & 0o777, 0o600);

        // Symlink to an outside directory inside `tree` must NOT be descended by `chown_tree`.
        let dir_link = tree.join("escape");
        std::os::unix::fs::symlink(&outside, &dir_link).unwrap();
        if unsafe { libc::geteuid() } == 0 {
            super::chown_tree(&tree, (4242, 4242));
            assert_eq!(std::fs::metadata(&target).unwrap().uid(), 0);
            assert_eq!(std::fs::metadata(&outside).unwrap().uid(), 0);
        }
        // `open_file_nofollow_under` must refuse a symlinked leaf or intermediate dir.
        assert!(super::open_file_nofollow_under(&tree, &["link.txt"]).is_err());
        assert!(super::open_file_nofollow_under(&tree, &["escape", "secret.txt"]).is_err());
        std::fs::remove_dir_all(&base).unwrap();
    }
}
