//! Copies of TPCloud's own data: the settings, every database (accounts, Store's index, albums and
//! share links, the house), Home's firmware and broker state. Not the files themselves (on their own
//! disk with their own backup, or left out when their folder is inside the state one) and not the caches (thumbnails and previews are made
//! again). A few MB each, made every night by the service into TPCLOUD_BACKUP_DIR, which should
//! be on another disk; the last TPCLOUD_BACKUP_KEEP (14) are kept.
//!
//! TPCLOUD_BACKUP_COPY, if set, is a second folder (best on a third disk, or the files disk) that
//! gets the same copy right after, so a dead backup disk doesn't take every copy with it. If the
//! first folder can't be written, the copy is made straight into the second one.

use crate::{envfile, install, paths, ui};
use anyhow::{bail, Context, Result};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

/// In every copy, so `restore` only ever takes a folder that really is one.
const MANIFEST: &str = "TPCLOUD-BACKUP";

/// Never copied: what's made again (logs, the supervisor's state, thumbnails and previews), and the
/// keys, which go beside the copies instead (KEYS).
const SKIP: [&str; 5] = ["logs", "run", "data/store/media", "data/store/thumbs", "keys"];

/// The keys that open what the databases keep encrypted (two-step verification secrets): kept in
/// one folder of their own next to the dated copies, never inside one, so a copy taken somewhere on
/// its own (a dated folder sent elsewhere, synced, lost) carries no usable secret. `restore` puts
/// them back from the folder beside the copy it restores.
const KEYS: &str = "keys";

/// The state's keys into `root/keys`, replacing what was there (a key never changes once made, so
/// the newest is right for every copy).
fn save_keys(root: &Path) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let from = paths::state_dir().join(KEYS);
    if !from.is_dir() {
        return Ok(());
    }
    let tmp = root.join(".keys.partial");
    if tmp.exists() {
        std::fs::remove_dir_all(&tmp)?;
    }
    copy_all(&from, &tmp)?;
    std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o700))?;
    let done = root.join(KEYS);
    if done.exists() {
        std::fs::remove_dir_all(&done)?;
    }
    std::fs::rename(&tmp, &done).with_context(|| format!("saving the keys in {}", done.display()))?;
    Ok(())
}

pub fn dir() -> Option<PathBuf> {
    envfile::get(&paths::env_file(), "TPCLOUD_BACKUP_DIR").filter(|d| !d.is_empty()).map(PathBuf::from)
}

/// The second folder every copy also goes to.
pub fn copy_dir() -> Option<PathBuf> {
    envfile::get(&paths::env_file(), "TPCLOUD_BACKUP_COPY").filter(|d| !d.is_empty()).map(PathBuf::from)
}

fn keep() -> usize {
    envfile::get(&paths::env_file(), "TPCLOUD_BACKUP_KEEP").and_then(|k| k.parse().ok()).filter(|&k| k > 0).unwrap_or(14)
}

fn last_file() -> PathBuf {
    paths::state_dir().join("run/backup.json")
}

pub fn now_secs() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

/// Local time as (year, month, day, hour, minute).
pub fn local_time(secs: u64) -> (i32, u32, u32, u32, u32) {
    #[allow(deprecated)] // 64-bit on every system TPCloud is built for
    let t = secs as libc::time_t;
    let mut tm: libc::tm = unsafe { std::mem::zeroed() };
    unsafe { libc::localtime_r(&t, &mut tm) };
    (tm.tm_year + 1900, tm.tm_mon as u32 + 1, tm.tm_mday as u32, tm.tm_hour as u32, tm.tm_min as u32)
}

/// What the last backup did, for `tpcloud status` and for deciding when the next one is due.
pub struct Last {
    pub at: u64,
    pub ok: bool,
    pub detail: String,
}

pub fn last() -> Option<Last> {
    let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(last_file()).ok()?).ok()?;
    Some(Last {
        at: v["at"].as_u64()?,
        ok: v["ok"].as_bool().unwrap_or(false),
        detail: v["detail"].as_str().unwrap_or_default().to_string(),
    })
}

fn last_ok_at() -> Option<u64> {
    let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(last_file()).ok()?).ok()?;
    v["last_ok"].as_u64()
}

fn record(ok: bool, detail: &str) {
    let last_ok = if ok { Some(now_secs()) } else { last_ok_at() };
    let body = serde_json::json!({ "at": now_secs(), "ok": ok, "detail": detail, "last_ok": last_ok });
    let path = last_file();
    let _ = std::fs::create_dir_all(path.parent().unwrap());
    let _ = std::fs::write(path, body.to_string());
}

/// The nightly one: between 3 and 6 in the morning, once a day; or straight away when the last
/// good one is two days old (the machine was off at night, or it kept failing).
pub fn due() -> bool {
    if dir().is_none() {
        return false;
    }
    let now = now_secs();
    let Some(last_ok) = last_ok_at() else { return true };
    let age = now.saturating_sub(last_ok);
    let tried_recently = last().is_some_and(|l| now.saturating_sub(l.at) < 3600);
    if tried_recently {
        return false;
    }
    let (_, _, _, hour, _) = local_time(now);
    (age > 20 * 3600 && (3..6).contains(&hour)) || age > 48 * 3600
}

/// Makes one now, if a folder is set, and puts it in the second folder too. Returns the copy's
/// folder (the first one's, or the second one's when the first couldn't be written).
pub fn run() -> Result<PathBuf> {
    let Some(root) = dir() else { bail!("no backup folder set: `sudo tpcloud backup --to <folder>`") };
    let first = make(&root);
    let Some(second) = copy_dir() else {
        match &first {
            Ok(path) => record(true, &path.display().to_string()),
            Err(err) => record(false, &format!("{err:#}")),
        }
        return first;
    };
    let other = match &first {
        Ok(path) => mirror(path, &second),
        Err(_) => make(&second),
    };
    match (&first, &other) {
        (Ok(a), Ok(b)) => record(true, &format!("{} + {}", a.display(), b.display())),
        (Ok(a), Err(e)) => record(false, &format!("{} made, but the copy to {} failed: {e:#}", a.display(), second.display())),
        (Err(e), Ok(b)) => record(false, &format!("{} failed ({e:#}); made in {} only", root.display(), b.display())),
        (Err(e), Err(_)) => record(false, &format!("{e:#}")),
    }
    match (first, other) {
        (Ok(a), _) => Ok(a),
        (Err(_), Ok(b)) => Ok(b),
        (Err(e), Err(_)) => Err(e),
    }
}

/// Validate and prepare a backup destination root: never a symlink, never containing `..`,
/// never inside `state_dir`, and owned by root with `0700` when running as root.
fn prepare_backup_root(root: &Path) -> Result<()> {
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    if root.components().any(|c| matches!(c, std::path::Component::ParentDir)) {
        bail!("the backup folder path cannot contain `..`");
    }
    if root.starts_with(paths::state_dir()) {
        bail!("the backup folder can't be inside {} (it would copy itself)", paths::state_dir().display());
    }
    if let Ok(meta) = root.symlink_metadata() {
        if meta.file_type().is_symlink() {
            bail!("the backup folder {} cannot be a symlink", root.display());
        }
        if !meta.is_dir() {
            bail!("the backup folder {} is not a directory", root.display());
        }
        if unsafe { libc::geteuid() } == 0 && meta.uid() != 0 {
            bail!("the backup folder {} must be owned by root", root.display());
        }
    } else {
        std::fs::create_dir_all(root).with_context(|| format!("creating {}", root.display()))?;
    }
    // Re-check via symlink_metadata before chmod so a symlink cannot be chmod'd.
    let meta = root.symlink_metadata()?;
    if meta.file_type().is_symlink() || !meta.is_dir() {
        bail!("the backup folder {} cannot be a symlink", root.display());
    }
    std::fs::set_permissions(root, std::fs::Permissions::from_mode(0o700))?;
    Ok(())
}

/// A finished copy, copied whole into `root` (as a hidden folder renamed at the end, so a
/// half-written one is never taken for a backup), then the oldest there pruned.
fn mirror(copy: &Path, root: &Path) -> Result<PathBuf> {
    prepare_backup_root(root)?;
    let name = copy.file_name().context("a backup without a name")?;
    let done = root.join(name);
    if let Some(keys) = copy.parent().map(|p| p.join(KEYS)).filter(|k| k.symlink_metadata().is_ok_and(|m| m.is_dir())) {
        let tmp = root.join(".keys.partial");
        if tmp.symlink_metadata().is_ok() {
            std::fs::remove_dir_all(&tmp)?;
        }
        copy_all(&keys, &tmp)?;
        if root.join(KEYS).symlink_metadata().is_ok() {
            std::fs::remove_dir_all(root.join(KEYS))?;
        }
        std::fs::rename(&tmp, root.join(KEYS))?;
    }
    if done.symlink_metadata().is_ok() {
        return Ok(done);
    }
    let tmp = root.join(format!(".{}.partial", name.to_string_lossy()));
    if tmp.symlink_metadata().is_ok() {
        std::fs::remove_dir_all(&tmp)?;
    }
    copy_all(copy, &tmp)?;
    std::fs::rename(&tmp, &done)?;
    prune(root)?;
    Ok(done)
}

fn copy_all(src: &Path, dst: &Path) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let src_meta = src.symlink_metadata()?;
    if src_meta.file_type().is_symlink() || !src_meta.is_dir() {
        bail!("refusing to copy non-directory or symlink {}", src.display());
    }
    std::fs::create_dir_all(dst)?;
    let mode = src_meta.permissions().mode() & 0o777;
    std::fs::set_permissions(dst, std::fs::Permissions::from_mode(mode))?;
    for entry in std::fs::read_dir(src)? {
        let entry = entry?;
        let kind = entry.file_type()?;
        if kind.is_symlink() {
            continue;
        }
        let to = dst.join(entry.file_name());
        if kind.is_dir() {
            copy_all(&entry.path(), &to)?;
        } else if kind.is_file() {
            std::fs::copy(entry.path(), &to).with_context(|| format!("copying {}", entry.path().display()))?;
        }
    }
    Ok(())
}

/// One copy into `root`, whatever folder is set (the uninstall's last backup).
pub fn make_into(root: &Path) -> Result<PathBuf> {
    make(root)
}

fn acquire_lock(lock: &Path) -> Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let _ = std::fs::create_dir_all(lock.parent().unwrap());
    for attempt in 0..2 {
        match std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(lock) {
            Ok(mut f) => {
                let _ = write!(f, "{}", std::process::id());
                return Ok(());
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists && attempt == 0 => {
                if let Ok(meta) = lock.symlink_metadata() {
                    let old = meta.modified().ok().and_then(|m| m.elapsed().ok()).is_some_and(|e| e.as_secs() > 3600);
                    if old {
                        let _ = std::fs::remove_file(lock);
                        continue;
                    }
                }
                bail!("another backup is running");
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => bail!("another backup is running"),
            Err(e) => return Err(e.into()),
        }
    }
    bail!("another backup is running")
}

fn make(root: &Path) -> Result<PathBuf> {
    // One at a time (the service's nightly one and a `tpcloud backup` could meet).
    let lock = paths::state_dir().join("run/backup.lock");
    acquire_lock(&lock)?;
    let result = make_locked(root);
    let _ = std::fs::remove_file(&lock);
    result
}

fn make_locked(root: &Path) -> Result<PathBuf> {
    prepare_backup_root(root)?;
    let (y, mo, d, h, mi) = local_time(now_secs());
    let mut name = format!("{y:04}-{mo:02}-{d:02}_{h:02}{mi:02}");
    let mut n = 2;
    while root.join(&name).exists() {
        name = format!("{y:04}-{mo:02}-{d:02}_{h:02}{mi:02}-{n}");
        n += 1;
    }
    let tmp = root.join(format!(".{name}.partial"));
    if tmp.exists() {
        std::fs::remove_dir_all(&tmp)?;
    }
    std::fs::create_dir_all(&tmp)?;

    let state = paths::state_dir();
    let mut databases = Vec::new();
    // Everyone's files, when their folder is inside the state one (a plain folder's default).
    let files = envfile::get(&paths::env_file(), "EXTERNAL_DISK_PATH")
        .and_then(|f| PathBuf::from(f).strip_prefix(&state).ok().map(Path::to_path_buf))
        .filter(|rel| !rel.as_os_str().is_empty());
    // And what external modules leave out of it (caches, transcodes).
    let mut skip: Vec<PathBuf> = crate::modules::backup_skips();
    skip.extend(files);
    copy_tree(&state, Path::new(""), &tmp, &skip, &mut databases)?;
    snapshot_databases(&databases)?;
    std::fs::write(
        tmp.join(MANIFEST),
        format!("TPCloud {}\nmade {}\nfrom {}\n", env!("CARGO_PKG_VERSION"), name, state.display()),
    )?;
    let done = root.join(&name);
    std::fs::rename(&tmp, &done)?;
    save_keys(root)?;
    prune(root)?;
    Ok(done)
}

/// Copies `src/rel` into `dst/rel`, leaving out SKIP and SQLite's side files; databases are only
/// listed, to be copied through SQLite itself (a plain copy of a live one can be torn).
fn copy_tree(src: &Path, rel: &Path, dst: &Path, skip: &[PathBuf], databases: &mut Vec<(PathBuf, PathBuf)>) -> Result<()> {
    std::fs::create_dir_all(dst.join(rel))?;
    for entry in std::fs::read_dir(src.join(rel))? {
        let entry = entry?;
        let child = rel.join(entry.file_name());
        let text = child.to_string_lossy();
        if SKIP.iter().any(|s| text == *s) || skip.iter().any(|s| s == &child) {
            continue;
        }
        let kind = entry.file_type()?;
        if kind.is_dir() {
            copy_tree(src, &child, dst, skip, databases)?;
        } else if kind.is_file() {
            let name = entry.file_name().to_string_lossy().into_owned();
            if name.ends_with("-wal") || name.ends_with("-shm") || name.ends_with("-journal") {
                continue;
            }
            if is_sqlite(&src.join(&child)) {
                databases.push((src.join(&child), dst.join(&child)));
            } else {
                std::fs::copy(src.join(&child), dst.join(&child)).with_context(|| format!("copying {}", child.display()))?;
            }
        }
    }
    Ok(())
}

/// Every database under `state/rel` (relative to `state`), minus what backups leave out too.
pub fn databases_under(state: &Path, rel: &Path, out: &mut Vec<PathBuf>) -> Result<()> {
    let files = envfile::get(&paths::env_file(), "EXTERNAL_DISK_PATH").map(PathBuf::from);
    let skip = crate::modules::backup_skips();
    fn walk(state: &Path, rel: &Path, skip: &[PathBuf], files: Option<&Path>, out: &mut Vec<PathBuf>) -> Result<()> {
        for entry in std::fs::read_dir(state.join(rel))? {
            let entry = entry?;
            let child = rel.join(entry.file_name());
            if SKIP.iter().any(|s| child == Path::new(s)) || skip.contains(&child) || files.is_some_and(|f| f == state.join(&child)) {
                continue;
            }
            let kind = entry.file_type()?;
            if kind.is_dir() {
                walk(state, &child, skip, files, out)?;
            } else if kind.is_file() && is_sqlite(&state.join(&child)) {
                out.push(child);
            }
        }
        Ok(())
    }
    walk(state, rel, &skip, files.as_deref(), out)
}

/// By its header, not its name: Mosquitto keeps its state in a `mosquitto.db` of its own format.
fn is_sqlite(path: &Path) -> bool {
    use std::io::Read;
    use std::os::unix::fs::OpenOptionsExt;
    let mut head = [0u8; 16];
    std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW)
        .open(path)
        .and_then(|mut f| f.read_exact(&mut head))
        .is_ok()
        && &head == b"SQLite format 3\0"
}

/// SQLite's online backup, with the bundled Python, then a quick check of each copy.
pub fn snapshot_databases(pairs: &[(PathBuf, PathBuf)]) -> Result<()> {
    if pairs.is_empty() {
        return Ok(());
    }
    let script = "import sqlite3, sys\n\
        a = sys.argv[1:]\n\
        for s, d in zip(a[::2], a[1::2]):\n\
        \x20   src = sqlite3.connect(s, timeout=30)\n\
        \x20   dst = sqlite3.connect(d)\n\
        \x20   src.backup(dst)\n\
        \x20   src.close()\n\
        \x20   ok = dst.execute('pragma quick_check').fetchone()[0]\n\
        \x20   dst.close()\n\
        \x20   if ok != 'ok':\n\
        \x20       sys.exit(f'{d}: {ok}')\n";
    let python = paths::runtime_dir().join("python/bin/python3");
    if !python.exists() && !crate::platform::service::running() {
        // The program was uninstalled before (its runtime with it) and nothing's writing them:
        // a plain copy is whole.
        for (s, d) in pairs {
            std::fs::copy(s, d).with_context(|| format!("copying {}", s.display()))?;
        }
        return Ok(());
    }
    let mut cmd = Command::new(python);
    // -I: nothing from the current folder or the environment (root may run this from a checkout).
    cmd.args(["-I", "-c"]).arg(script).env_clear().env("PYTHONDONTWRITEBYTECODE", "1");
    for (s, d) in pairs {
        cmd.arg(s).arg(d);
    }
    let out = cmd.output().context("couldn't run the bundled Python")?;
    if !out.status.success() {
        bail!("copying the databases: {}", String::from_utf8_lossy(&out.stderr).trim());
    }
    Ok(())
}

/// The copies in a folder, oldest first.
pub fn list(root: &Path) -> Vec<PathBuf> {
    let mut found: Vec<PathBuf> = std::fs::read_dir(root)
        .map(|entries| entries.flatten().map(|e| e.path()).filter(|p| p.join(MANIFEST).is_file()).collect())
        .unwrap_or_default();
    found.sort();
    found
}

fn prune(root: &Path) -> Result<()> {
    let copies = list(root);
    let keep = keep();
    if copies.len() > keep {
        for old in &copies[..copies.len() - keep] {
            std::fs::remove_dir_all(old)?;
        }
    }
    Ok(())
}

/// `tpcloud backup`: sets the folders if asked, then makes one.
pub fn command(to: Option<PathBuf>, off: bool, copy_to: Option<PathBuf>, copy_off: bool) -> Result<()> {
    install::require_root("Backing up")?;
    let env = paths::env_file();
    if !env.exists() {
        bail!("TPCloud isn't set up here yet: `sudo tpcloud install`");
    }
    if off {
        envfile::set(&env, "TPCLOUD_BACKUP_DIR", "")?;
        ui::done("Nightly backups are off. The copies already made are kept.");
        return Ok(());
    }
    if let Some(to) = to {
        let to = if to.is_absolute() { to } else { std::env::current_dir()?.join(to) };
        envfile::set(&env, "TPCLOUD_BACKUP_DIR", &to.display().to_string())?;
        ui::step(&format!("Backups go to {} from now on, every night", to.display()));
    }
    if copy_off {
        envfile::set(&env, "TPCLOUD_BACKUP_COPY", "")?;
        ui::step("Backups go to one folder only from now on (the copies in the second one are kept)");
    }
    if let Some(copy) = copy_to {
        let copy = if copy.is_absolute() { copy } else { std::env::current_dir()?.join(copy) };
        if dir().is_some_and(|d| d == copy) {
            bail!("the second folder must be another one than {}", copy.display());
        }
        envfile::set(&env, "TPCLOUD_BACKUP_COPY", &copy.display().to_string())?;
        ui::step(&format!("Every backup is copied to {} too", copy.display()));
    }
    ui::step("Backing up TPCloud's data");
    let path = run()?;
    let size = du(&path);
    match (copy_dir(), last()) {
        (Some(_), Some(l)) if !l.ok => {
            ui::warn(&l.detail);
            bail!("only one of the two backup folders has this copy");
        }
        (Some(copy), _) => ui::done(&format!("Backed up to {} and {} ({}).", path.display(), copy.display(), human(size))),
        (None, _) => ui::done(&format!("Backed up to {} ({}).", path.display(), human(size))),
    }
    Ok(())
}

pub fn print_list() -> Result<()> {
    let Some(root) = dir() else { bail!("no backup folder set: `sudo tpcloud backup --to <folder>`") };
    let copies = list(&root);
    if copies.is_empty() {
        println!("No backups yet in {}: `sudo tpcloud backup`.", root.display());
    }
    for c in copies.iter().rev() {
        println!("  {}  {}", c.display(), ui::dim(&human(du(c))));
    }
    if let Some(copy) = copy_dir() {
        let copies = list(&copy);
        println!();
        println!("  {}", ui::dim(&format!("The same copies in {} ({}):", copy.display(), copies.len())));
        for c in copies.iter().rev() {
            println!("  {}  {}", c.display(), ui::dim(&human(du(c))));
        }
    }
    Ok(())
}

/// `tpcloud restore <copy>`: puts a copy's settings and databases back. What's there now is
/// backed up first (when a folder is set), so a restore can itself be undone.
pub fn restore(copy: &Path) -> Result<()> {
    install::require_root("Restoring")?;
    if !copy.join(MANIFEST).is_file() {
        bail!("{} isn't a TPCloud backup (it has no {MANIFEST} file)", copy.display());
    }
    let state = paths::state_dir();
    if dir().is_some() && paths::env_file().exists() {
        ui::step("Backing up what's here now first");
        let before = run()?;
        ui::done(&format!("Saved as {}", before.display()));
    }
    let was_running = crate::platform::service::running();
    if was_running {
        ui::step("Stopping TPCloud");
        crate::platform::service::stop()?;
    }
    ui::step(&format!("Restoring {}", copy.display()));
    let keys = copy.parent().map(|p| p.join(KEYS)).filter(|k| k.is_dir());
    let result = put_back(copy, Path::new(""), &state).and_then(|_| match &keys {
        Some(k) => put_back(k, Path::new(""), &state.join(KEYS)),
        None => {
            ui::warn("This copy has no keys beside it: two-step verification will have to be set up again.");
            Ok(())
        }
    });
    crate::harden::secure_state();
    if was_running {
        ui::step("Starting TPCloud");
        crate::platform::service::start_once()?;
    }
    result?;
    ui::done("Restored.");
    Ok(())
}

fn put_back(copy: &Path, rel: &Path, state: &Path) -> Result<()> {
    let dest_dir = state.join(rel);
    if dest_dir.symlink_metadata().is_ok_and(|m| m.file_type().is_symlink()) {
        bail!("refusing to restore into symlink {}", dest_dir.display());
    }
    std::fs::create_dir_all(&dest_dir)?;
    for entry in std::fs::read_dir(copy.join(rel))? {
        let entry = entry?;
        let child = rel.join(entry.file_name());
        if child.as_os_str() == MANIFEST {
            continue;
        }
        let kind = entry.file_type()?;
        if kind.is_symlink() {
            bail!("refusing symlink in backup: {}", child.display());
        }
        if kind.is_dir() {
            put_back(copy, &child, state)?;
        } else if kind.is_file() {
            let target = state.join(&child);
            if target.symlink_metadata().is_ok_and(|m| m.file_type().is_symlink()) {
                let _ = std::fs::remove_file(&target);
            }
            if target.extension().is_some_and(|e| e == "db") {
                // The old database's side files would be replayed onto the restored one.
                for side in ["-wal", "-shm", "-journal"] {
                    let _ = std::fs::remove_file(format!("{}{side}", target.display()));
                }
            }
            let tmp = target.with_file_name(format!(".{}.restore", entry.file_name().to_string_lossy()));
            let _ = std::fs::remove_file(&tmp);
            std::fs::copy(entry.path(), &tmp).with_context(|| format!("restoring {}", child.display()))?;
            std::fs::rename(&tmp, &target)?;
        }
    }
    Ok(())
}

pub fn du(path: &Path) -> u64 {
    let Ok(entries) = std::fs::read_dir(path) else { return 0 };
    entries
        .flatten()
        .map(|e| match e.file_type() {
            Ok(t) if t.is_dir() => du(&e.path()),
            _ => e.metadata().map(|m| m.len()).unwrap_or(0),
        })
        .sum()
}

pub fn human(bytes: u64) -> String {
    match bytes {
        0..=1023 => format!("{bytes} B"),
        1024..=1_048_575 => format!("{:.0} KB", bytes as f64 / 1024.0),
        _ => format!("{:.1} MB", bytes as f64 / 1_048_576.0),
    }
}

#[cfg(test)]
mod tests {
    use super::{copy_tree, is_sqlite, list, mirror, KEYS, MANIFEST};

    #[test]
    fn copies_a_backup_whole_into_the_second_folder_and_keeps_the_last_ones() {
        let base = std::env::temp_dir().join(format!("tpcloud-mirror-test-{}", std::process::id()));
        let (first, second) = (base.join("first"), base.join("second"));
        let mut made = Vec::new();
        for day in 1..=16 {
            let copy = first.join(format!("2026-12-{day:02}_0300"));
            std::fs::create_dir_all(copy.join("data/brain/users/a@b.c/vault/.git")).unwrap();
            std::fs::write(copy.join(MANIFEST), "TPCloud test\n").unwrap();
            std::fs::write(copy.join("data/brain/users/a@b.c/vault/.git/HEAD"), "ref: refs/heads/main\n").unwrap();
            std::fs::write(copy.join("tpcloud.env"), format!("DAY={day}\n")).unwrap();
            made.push(mirror(&copy, &second).unwrap());
        }
        let kept = list(&second);
        assert_eq!(kept.len(), 14, "the oldest are pruned like in the first folder");
        assert_eq!(kept.last().unwrap(), made.last().unwrap());
        let newest = made.last().unwrap();
        assert_eq!(std::fs::read_to_string(newest.join("tpcloud.env")).unwrap(), "DAY=16\n");
        assert!(newest.join("data/brain/users/a@b.c/vault/.git/HEAD").is_file(), "hidden folders come along");
        assert!(std::fs::read_dir(&second).unwrap().flatten().all(|e| !e.file_name().to_string_lossy().ends_with(".partial")));
        // Mirroring the same copy again is a no-op.
        assert_eq!(&mirror(&first.join("2026-12-16_0300"), &second).unwrap(), newest);
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn tells_sqlite_from_other_db_files() {
        let dir = std::env::temp_dir().join(format!("tpcloud-backup-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let sqlite = dir.join("a.db");
        let mut bytes = b"SQLite format 3\0".to_vec();
        bytes.extend([0u8; 84]);
        std::fs::write(&sqlite, bytes).unwrap();
        let mosquitto = dir.join("mosquitto.db");
        std::fs::write(&mosquitto, [0x00, 0xb5, 0x00, 0x6d, 0x6f, 0x73, 0x71, 0x75, 0x69, 0x74, 0x74, 0x6f, 0x20, 0x64, 0x62, 0x00, 0x01]).unwrap();
        let short = dir.join("empty.db");
        std::fs::write(&short, b"").unwrap();
        assert!(is_sqlite(&sqlite));
        assert!(!is_sqlite(&mosquitto));
        assert!(!is_sqlite(&short));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn keys_stay_out_of_the_dated_copies_and_follow_them_beside() {
        let base = std::env::temp_dir().join(format!("tpcloud-keys-test-{}", std::process::id()));
        let state = base.join("state");
        std::fs::create_dir_all(state.join("keys/auth")).unwrap();
        std::fs::create_dir_all(state.join("data/auth")).unwrap();
        std::fs::write(state.join("keys/auth/totp.key"), "secret-key").unwrap();
        std::fs::write(state.join("data/auth/notes.txt"), "x").unwrap();
        let copy = base.join("first/2026-12-17_0300");
        let mut dbs = Vec::new();
        copy_tree(&state, std::path::Path::new(""), &copy, &[], &mut dbs).unwrap();
        assert!(copy.join("data/auth/notes.txt").exists());
        assert!(!copy.join(KEYS).exists(), "a dated copy must never hold the keys");
        // Beside the copies, the keys go with them to the second folder.
        std::fs::create_dir_all(base.join("first").join(KEYS).join("auth")).unwrap();
        std::fs::write(base.join("first").join(KEYS).join("auth/totp.key"), "secret-key").unwrap();
        std::fs::write(copy.join(MANIFEST), "TPCloud test\n").unwrap();
        let second = base.join("second");
        let mirrored = mirror(&copy, &second).unwrap();
        assert_eq!(std::fs::read_to_string(second.join(KEYS).join("auth/totp.key")).unwrap(), "secret-key");
        assert!(!mirrored.join(KEYS).exists());
        assert_eq!(list(&second), vec![mirrored]);
        std::fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn backup_and_restore_refuse_symlinks() {
        let base = std::env::temp_dir().join(format!("tpcloud-backup-symlink-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let src = base.join("src");
        let dst = base.join("dst");
        let outside = base.join("secret.txt");
        std::fs::create_dir_all(&src).unwrap();
        std::fs::write(&outside, "secret").unwrap();
        std::fs::write(src.join("ok.txt"), "ok").unwrap();
        std::os::unix::fs::symlink(&outside, src.join("link.txt")).unwrap();

        super::copy_all(&src, &dst).unwrap();
        assert!(dst.join("ok.txt").is_file());
        assert!(dst.join("link.txt").symlink_metadata().is_err(), "symlinks must never be copied");

        let state = base.join("state");
        assert!(super::put_back(&src, std::path::Path::new(""), &state).is_err(), "restore must refuse symlinks");

        let link_root = base.join("link-root");
        std::os::unix::fs::symlink(&dst, &link_root).unwrap();
        assert!(super::prepare_backup_root(&link_root).is_err(), "backup root symlink must be refused");
        std::fs::remove_dir_all(&base).unwrap();
    }
}
