//! The way back from an update that doesn't work. Before anything changes, what's here is kept: the
//! program, its runtime, the external modules' code, the settings and every database. After the
//! restart, what was running before has to be running again and stay up; if it isn't, all of it goes
//! back as it was (or just the module that fell, when TPCloud itself is fine).
//!
//! It's the version already here that does this, watching the new one from outside: a new version
//! too broken to start couldn't undo itself.
//!
//! The code is kept as hard links, which take no room: an update puts new files in place of the old
//! ones, it never writes inside them. Databases are copied through SQLite, and go back only if the
//! new version changed their structure: what people did meanwhile isn't lost for nothing.

use crate::{backup, modules, network, paths, platform, runtime, services, status, storage, ui, update};
use anyhow::{bail, Context, Result};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant};

/// Set on a new version's run while the one before watches it: the update isn't over when it ends.
pub const WATCHED: &str = "TPCLOUD_WATCHED";
/// How long a process has to stay up to count as working.
const STEADY: u64 = 20;
/// How long everything has to get there (a Raspberry Pi starting Jellyfin takes its time).
const PATIENCE: Duration = Duration::from_secs(180);
/// Sooner than that, there's no point in waiting for a process that has started this many times
/// (about a minute of trying), or for a TPCloud that hasn't started at all in `NO_START`.
const TOO_MANY: u64 = 5;
const NO_START: Duration = Duration::from_secs(60);

#[derive(Clone, Copy, PartialEq)]
pub enum Scope {
    /// TPCloud, its modules and all their data.
    Everything,
    /// Only external modules.
    Modules,
}

struct Kept {
    dir: PathBuf,
    scope: Scope,
    /// The processes that were well before: only those have to be well after.
    well: BTreeSet<String>,
    /// The gateway answered before: only then does it have to after.
    answered: bool,
    versions: BTreeMap<String, String>,
    databases: Vec<PathBuf>,
}

/// Makes a change that ends with TPCloud restarted, and undoes it if what worked before doesn't
/// any more. `change` may fail having done part of its work.
pub fn watched(scope: Scope, change: impl FnOnce() -> Result<()>) -> Result<()> {
    if !platform::service::running() {
        // Nothing was running to compare with.
        return change();
    }
    // A terminal closed halfway (an ssh that drops) must not leave the update unwatched.
    unsafe { libc::signal(libc::SIGHUP, libc::SIG_IGN) };
    let kept = match Kept::make(scope) {
        Ok(k) => k,
        Err(err) => {
            ui::warn(&format!("Going on without a way back: {err:#}"));
            return change();
        }
    };
    let before = kept.program();
    let result = change();
    let core_changed = scope == Scope::Everything && (result.is_err() || kept.program() != before);
    let touched = kept.touched_modules();
    if !core_changed && touched.is_empty() {
        kept.forget();
        return result;
    }
    if core_changed && result.is_err() {
        let why = format!("{:#}", result.unwrap_err());
        return kept.undo_all(&why);
    }
    ui::step("Checking that everything still works");
    let fallen = kept.wait();
    let mut core: Vec<&str> = Vec::new();
    let mut bad: BTreeSet<&str> = BTreeSet::new();
    let mut others: Vec<&str> = Vec::new();
    for name in &fallen {
        match kept.versions.keys().chain(touched.iter()).filter(|m| name.starts_with(&format!("{m}-"))).max_by_key(|m| m.len()) {
            Some(m) if touched.contains(m) => {
                bad.insert(m);
            }
            // Not updated now and still fell: told, but no reason to undo everything else.
            Some(_) => others.push(name),
            None => core.push(name),
        }
    }
    if !core.is_empty() {
        let why = format!("{} didn't stay up", core.join(", "));
        // An update of modules alone can't be what broke TPCloud's own processes, but undoing it is
        // the only thing there is to try.
        return kept.undo_all(&why);
    }
    for name in &others {
        ui::warn(&format!("{name} isn't running: `sudo tpcloud logs {name}`"));
    }
    if !bad.is_empty() {
        let bad: Vec<String> = bad.into_iter().map(str::to_string).collect();
        kept.undo_modules(&bad)?;
        kept.forget();
        bail!("{} didn't stay up after the update: back on the version before", bad.join(", "));
    }
    if others.is_empty() {
        ui::done("Everything that was running still is.");
    }
    kept.forget();
    result
}

impl Kept {
    fn make(scope: Scope) -> Result<Kept> {
        let dir = paths::app_dir().join("previous");
        if dir.exists() {
            std::fs::remove_dir_all(&dir)?;
        }
        {
            use std::os::unix::fs::DirBuilderExt;
            // It holds secrets and databases.
            std::fs::DirBuilder::new().mode(0o700).create(&dir)?;
        }
        let kept = Kept { well: well(&status::read()), answered: answers(), versions: versions(), databases: Vec::new(), scope, dir };
        kept.fill().inspect_err(|_| {
            let _ = std::fs::remove_dir_all(paths::app_dir().join("previous"));
        })
    }

    fn fill(mut self) -> Result<Kept> {
        ui::step("Keeping what's here, in case it has to come back");
        let state = paths::state_dir();
        for (name, path) in self.links() {
            if path.is_dir() {
                run(Command::new("cp").arg("-al").arg(&path).arg(self.dir.join(name)), "keeping the program")?;
            }
        }
        for (name, path) in self.files() {
            if path.exists() {
                std::fs::copy(&path, self.dir.join(name)).with_context(|| format!("keeping {}", path.display()))?;
            }
        }
        let mut list = Vec::new();
        let root = if self.scope == Scope::Modules { PathBuf::from("modules") } else { PathBuf::new() };
        if state.join(&root).is_dir() {
            backup::databases_under(&state, &root, &mut list)?;
        }
        let size: u64 = list.iter().filter_map(|rel| state.join(rel).metadata().ok()).map(|m| m.len()).sum();
        // As much again left over: the update itself needs room too.
        if storage::space(&self.dir).is_some_and(|(free, _)| free < size.saturating_mul(2) + 512 * 1024 * 1024) {
            bail!("not enough free space to keep the databases ({})", backup::human(size));
        }
        let mut pairs = Vec::new();
        for rel in &list {
            let to = self.dir.join("databases").join(rel);
            std::fs::create_dir_all(to.parent().unwrap())?;
            pairs.push((state.join(rel), to));
        }
        backup::snapshot_databases(&pairs)?;
        self.databases = list;
        Ok(self)
    }

    /// Folders replaced whole by an update.
    fn links(&self) -> Vec<(&'static str, PathBuf)> {
        let mut out = vec![("modules", modules::code_root())];
        if self.scope == Scope::Everything {
            out.push(("runtime", paths::runtime_dir()));
        }
        out
    }

    /// Files written over in place: real copies.
    fn files(&self) -> Vec<(&'static str, PathBuf)> {
        let mut out = vec![("modules.json", modules::registry_file())];
        if self.scope == Scope::Everything {
            out.extend([
                ("tpcloud", paths::bin_dir().join("tpcloud")),
                ("VERSION", paths::app_dir().join("VERSION")),
                ("BUILD", paths::app_dir().join("BUILD")),
                ("tpcloud.env", paths::env_file()),
                ("home.env", paths::home_env_file()),
                ("tpcloud.service", platform::service::unit_path()),
            ]);
        }
        out
    }

    fn program(&self) -> (Option<String>, String, Option<(u64, u64)>) {
        use std::os::unix::fs::MetadataExt;
        let inode = |p: PathBuf| p.metadata().ok().map(|m| m.ino());
        let ids = inode(paths::bin_dir().join("tpcloud")).zip(inode(paths::runtime_dir()));
        (runtime::installed_version(), runtime::local_build(), ids)
    }

    /// Modules whose code isn't the one kept.
    fn touched_modules(&self) -> Vec<String> {
        let now = versions();
        now.iter().filter(|(name, v)| self.versions.get(*name) != Some(v)).map(|(name, _)| name.clone()).collect()
    }

    /// Waits until everything that was well is again; what isn't when the time is up.
    fn wait(&self) -> Vec<String> {
        let started = Instant::now();
        loop {
            std::thread::sleep(Duration::from_secs(2));
            let now = status::read();
            let mut fallen = fallen(&self.well, &now, backup::now_secs());
            if fallen.is_empty() && self.answered && !answers() {
                fallen.push("gateway".into());
            }
            let hopeless = now.processes.iter().any(|p| p.restarts >= TOO_MANY && fallen.contains(&p.name)) || (!now.active && started.elapsed() > NO_START);
            if fallen.is_empty() || hopeless || started.elapsed() > PATIENCE {
                return fallen;
            }
        }
    }

    fn undo_all(self, why: &str) -> Result<()> {
        ui::warn(&format!("The update doesn't work ({why}): going back to what was here"));
        let version = std::fs::read_to_string(self.dir.join("VERSION")).map(|v| v.trim().to_string()).unwrap_or_default();
        self.put_back(None).with_context(|| format!("{why}, and going back failed too: what was here is kept in {}", self.dir.display()))?;
        let still = self.wait();
        self.forget();
        if !still.is_empty() {
            bail!("the update didn't work ({why}); the version before is back, but {} isn't running yet", still.join(", "));
        }
        bail!("the update didn't work ({why}); back on {}", if version.is_empty() { "what was here".to_string() } else { format!("TPCloud {version}") });
    }

    fn undo_modules(&self, names: &[String]) -> Result<()> {
        ui::warn(&format!("{} didn't stay up: going back to the version before", names.join(", ")));
        for name in names {
            update::module_undone(name);
        }
        self.put_back(Some(names)).with_context(|| format!("going back failed: what was here is kept in {}", self.dir.display()))
    }

    /// Everything kept, or only some modules, back in its place, and TPCloud started with it.
    fn put_back(&self, only: Option<&[String]>) -> Result<()> {
        platform::service::stop()?;
        let result = match only {
            None => self.put_back_all(),
            Some(names) => names.iter().try_for_each(|n| self.put_back_module(n)),
        };
        // Started whatever happened: something running beats nothing.
        let started = platform::service::start_once();
        result.and(started)
    }

    fn put_back_all(&self) -> Result<()> {
        for (name, path) in self.links() {
            let from = self.dir.join(name);
            if path.exists() {
                std::fs::remove_dir_all(&path)?;
            }
            if from.is_dir() {
                run(Command::new("cp").arg("-al").arg(&from).arg(&path), "putting the program back")?;
            }
        }
        for (name, path) in self.files() {
            let from = self.dir.join(name);
            if from.exists() {
                replace(&from, &path)?;
            } else if path.exists() {
                std::fs::remove_file(&path)?;
            }
        }
        if self.scope == Scope::Everything {
            platform::service::reload()?;
        }
        self.put_back_databases(&self.databases)
    }

    fn put_back_module(&self, name: &str) -> Result<()> {
        let (from, to) = (self.dir.join("modules").join(name), modules::code_dir(name));
        if to.exists() {
            std::fs::remove_dir_all(&to)?;
        }
        if from.is_dir() {
            run(Command::new("cp").arg("-al").arg(&from).arg(&to), "putting the module back")?;
        }
        modules::put_entry_back(name, &self.dir.join("modules.json"))?;
        let root = Path::new("modules").join(name);
        let list: Vec<PathBuf> = self.databases.iter().filter(|d| d.starts_with(&root)).cloned().collect();
        self.put_back_databases(&list)
    }

    /// The ones whose structure isn't the one kept, with TPCloud stopped. Their owners are set
    /// again when it starts.
    fn put_back_databases(&self, list: &[PathBuf]) -> Result<()> {
        let state = paths::state_dir();
        let pairs: Vec<(PathBuf, PathBuf)> = list.iter().map(|rel| (self.dir.join("databases").join(rel), state.join(rel))).collect();
        for (from, to) in changed_databases(&pairs)? {
            let rel = to.strip_prefix(&state).context("a database out of the state")?;
            replace_under(&state, rel, &from)?;
            println!("  {} {}", ui::dim("back"), to.display());
        }
        Ok(())
    }

    fn forget(&self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn versions() -> BTreeMap<String, String> {
    modules::installed().into_iter().map(|m| (m.name.clone(), m.label())).collect()
}

/// Setups aside: they fail and try again until what they set up has started, which can take minutes.
fn well(st: &status::Status) -> BTreeSet<String> {
    st.processes.iter().filter(|p| p.running && !p.oneshot).map(|p| p.name.clone()).collect()
}

/// Which of `well` aren't now. A process the new version doesn't have any more isn't missed, unless
/// there's no report at all (it didn't even start).
fn fallen(well: &BTreeSet<String>, now: &status::Status, at: u64) -> Vec<String> {
    if !now.active || now.processes.is_empty() {
        return vec!["tpcloud".into()];
    }
    now.processes
        .iter()
        .filter(|p| well.contains(&p.name) && !p.oneshot && !p.done)
        .filter(|p| !(p.running && at.saturating_sub(p.since) >= STEADY))
        .map(|p| p.name.clone())
        .collect()
}

/// The gateway and auth behind it, asked as the apps do: only where there's a plain-HTTP address on
/// this machine to ask at (a tunnel's); elsewhere the processes staying up has to do.
fn answers() -> bool {
    let settings = services::Settings::load();
    let plain = settings.get("TPCLOUD_SITE").is_none_or(|s| s.starts_with(':') || s.starts_with("http://"));
    if !plain {
        return true;
    }
    let host = settings.get(network::TUNNEL_HOSTNAME).unwrap_or("localhost").to_string();
    ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(10))
        .redirects(0)
        .build()
        .get(&format!("{}/.well-known/tpcloud", services::http_origin(&settings)))
        .set("Host", &host)
        .call()
        .is_ok_and(|r| r.status() == 200)
}

/// The pairs (kept, current) whose structure differs: tables, version marks and the lists of
/// migrations apps keep in their own tables. One that can't be read counts as changed.
fn changed_databases(pairs: &[(PathBuf, PathBuf)]) -> Result<Vec<(PathBuf, PathBuf)>> {
    if pairs.is_empty() {
        return Ok(Vec::new());
    }
    let script = r#"
import json, os, sqlite3, sys
def shape(path):
    if not os.path.isfile(path): return None
    db = sqlite3.connect(path, timeout=10)
    try:
        rows = db.execute("select type, name, tbl_name, sql from sqlite_master where name not like 'sqlite_stat%' order by type, name").fetchall()
        marks = [db.execute("pragma user_version").fetchone()[0]]
        for kind, name, _, _ in rows:
            if kind == "table" and ("migration" in name.lower() or name in ("VersionInfo", "alembic_version")):
                marks.append((name, db.execute('select * from "%s" order by 1' % name.replace('"', '""')).fetchall()))
        return repr((rows, marks))
    finally:
        db.close()
a = sys.argv[1:]
out = []
for i in range(0, len(a), 2):
    try: same = shape(a[i]) == shape(a[i + 1])
    except sqlite3.Error: same = False
    if not same: out.append(i // 2)
print(json.dumps(out))
"#;
    let mut cmd = Command::new(paths::runtime_dir().join("python/bin/python3"));
    cmd.args(["-I", "-c", script]).env_clear();
    for (a, b) in pairs {
        cmd.arg(a).arg(b);
    }
    let out = cmd.output().context("couldn't run the bundled Python")?;
    let list: Value = serde_json::from_slice(&out.stdout).with_context(|| format!("comparing the databases: {}", String::from_utf8_lossy(&out.stderr).trim()))?;
    Ok(list.as_array().into_iter().flatten().filter_map(|i| pairs.get(i.as_u64()? as usize).cloned()).collect())
}

/// `base/rel` replaced whole by a copy of `from`, keeping the owner and mode of the one it replaces.
/// Its folders are a service's, which could have put a link to anywhere in them (and root would
/// write there, e.g. a database with a line of its choosing in /etc/cron.d): each step is opened
/// without following links, and the copy is made beside it with O_EXCL.
fn replace_under(base: &Path, rel: &Path, from: &Path) -> Result<()> {
    use std::ffi::{CString, OsStr};
    use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
    use std::os::unix::ffi::OsStrExt;
    let c = |s: &OsStr| CString::new(s.as_bytes()).context("a NUL in a path");
    let fail = |what: &str| -> anyhow::Error { anyhow::Error::new(std::io::Error::last_os_error()).context(format!("{what} {}", rel.display())) };
    let name = rel.file_name().context("a database without a name")?;
    let top = unsafe { libc::open(c(base.as_os_str())?.as_ptr(), libc::O_RDONLY | libc::O_DIRECTORY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if top < 0 {
        return Err(fail("opening the state for"));
    }
    let mut dir = unsafe { OwnedFd::from_raw_fd(top) };
    for step in rel.parent().map(Path::components).into_iter().flatten() {
        let step = step.as_os_str();
        unsafe { libc::mkdirat(dir.as_raw_fd(), c(step)?.as_ptr(), 0o700) };
        let next = crate::harden::open_nofollow_under(dir.as_raw_fd(), step.to_str().context("a strange folder name")?, true)
            .with_context(|| format!("{} isn't where it was", rel.display()))?;
        dir = unsafe { OwnedFd::from_raw_fd(next) };
    }
    let mut side_name = name.to_os_string();
    for side in ["-wal", "-shm", "-journal"] {
        side_name.push(side);
        unsafe { libc::unlinkat(dir.as_raw_fd(), c(&side_name)?.as_ptr(), 0) };
        side_name = name.to_os_string();
    }
    let tmp = c(OsStr::new(&format!(".{}.back", name.to_string_lossy())))?;
    unsafe { libc::unlinkat(dir.as_raw_fd(), tmp.as_ptr(), 0) };
    let fd = unsafe { libc::openat(dir.as_raw_fd(), tmp.as_ptr(), libc::O_WRONLY | libc::O_CREAT | libc::O_EXCL | libc::O_NOFOLLOW | libc::O_CLOEXEC, 0o600) };
    if fd < 0 {
        return Err(fail("putting back"));
    }
    let mut out = unsafe { std::fs::File::from_raw_fd(fd) };
    std::io::copy(&mut std::fs::File::open(from)?, &mut out).with_context(|| format!("putting {} back", rel.display()))?;
    let mut old: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstatat(dir.as_raw_fd(), c(name)?.as_ptr(), &mut old, libc::AT_SYMLINK_NOFOLLOW) } == 0 && (old.st_mode & libc::S_IFMT) == libc::S_IFREG {
        unsafe {
            libc::fchown(out.as_raw_fd(), old.st_uid, old.st_gid);
            libc::fchmod(out.as_raw_fd(), old.st_mode & 0o7777);
        }
    }
    out.sync_all()?;
    if unsafe { libc::renameat(dir.as_raw_fd(), tmp.as_ptr(), dir.as_raw_fd(), c(name)?.as_ptr()) } != 0 {
        return Err(fail("putting back"));
    }
    Ok(())
}

/// `to` replaced whole by a copy of `from`, with its permissions and owner (only in root's folders).
fn replace(from: &Path, to: &Path) -> Result<()> {
    use std::os::unix::fs::MetadataExt;
    let tmp = to.with_file_name(format!(".{}.back", to.file_name().unwrap_or_default().to_string_lossy()));
    let _ = std::fs::remove_file(&tmp);
    std::fs::copy(from, &tmp).with_context(|| format!("putting {} back", to.display()))?;
    if let Ok(old) = to.symlink_metadata() {
        let _ = std::os::unix::fs::lchown(&tmp, Some(old.uid()), Some(old.gid()));
    }
    std::fs::rename(&tmp, to)?;
    Ok(())
}

fn run(cmd: &mut Command, what: &str) -> Result<()> {
    let out = cmd.output().with_context(|| what.to_string())?;
    if !out.status.success() {
        bail!("{what}: {}", String::from_utf8_lossy(&out.stderr).trim());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::status::{ProcessState, Status};

    fn process(name: &str, running: bool, since: u64, done: bool) -> ProcessState {
        ProcessState { name: name.into(), running, since, restarts: 0, last_exit: None, done, oneshot: name.ends_with("-setup") }
    }

    fn now(active: bool, processes: Vec<ProcessState>) -> Status {
        Status { installed: true, active, version: None, url: String::new(), modules: vec![], files: String::new(), processes, backup: String::new(), backup_ok: true, update: None }
    }

    #[test]
    fn only_what_worked_before_has_to_work_after() {
        let before = now(true, vec![process("auth", true, 1, false), process("store-api", true, 1, false), process("media-api", false, 1, false), process("media-setup", false, 1, true)]);
        let well = well(&before);
        assert!(!well.contains("media-api"), "it was down already");
        let trying = now(true, vec![process("media-setup", true, 1, false)]);
        assert!(super::well(&trying).is_empty(), "a setup is never waited for");
        let after = |auth_since, auth_up| now(true, vec![process("auth", auth_up, auth_since, false), process("media-api", false, 0, false), process("media-setup", false, 990, true)]);
        // store-api isn't part of the new version; media-api was down before.
        assert!(fallen(&well, &after(900, true), 1000).is_empty());
        assert_eq!(fallen(&well, &after(995, true), 1000), ["auth"], "just started again: not steady yet");
        assert_eq!(fallen(&well, &after(900, false), 1000), ["auth"]);
        assert_eq!(fallen(&well, &now(false, vec![]), 1000), ["tpcloud"], "it didn't start at all");
    }

    #[test]
    fn a_database_goes_back_only_where_it_was() {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        let dir = std::env::temp_dir().join(format!("tpcloud-back-under-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let (state, outside) = (dir.join("state"), dir.join("outside"));
        std::fs::create_dir_all(state.join("modules/media/sonarr")).unwrap();
        std::fs::create_dir_all(&outside).unwrap();
        std::fs::write(dir.join("kept"), "old").unwrap();
        let db = state.join("modules/media/sonarr/sonarr.db");
        std::fs::write(&db, "new, longer").unwrap();
        std::fs::set_permissions(&db, std::fs::Permissions::from_mode(0o640)).unwrap();
        std::fs::write(state.join("modules/media/sonarr/sonarr.db-wal"), "wal").unwrap();
        replace_under(&state, Path::new("modules/media/sonarr/sonarr.db"), &dir.join("kept")).unwrap();
        assert_eq!(std::fs::read_to_string(&db).unwrap(), "old");
        assert_eq!(std::fs::metadata(&db).unwrap().mode() & 0o777, 0o640, "its mode stays");
        assert!(!state.join("modules/media/sonarr/sonarr.db-wal").exists());
        assert_eq!(std::fs::read_dir(state.join("modules/media/sonarr")).unwrap().count(), 1, "nothing left over");

        // The module swapped its folder for a link (to /etc/cron.d, say): nothing is written there.
        std::fs::rename(state.join("modules/media/sonarr"), state.join("modules/media/away")).unwrap();
        std::os::unix::fs::symlink(&outside, state.join("modules/media/sonarr")).unwrap();
        assert!(replace_under(&state, Path::new("modules/media/sonarr/sonarr.db"), &dir.join("kept")).is_err());
        assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
        // A link where the copy is made, or as the database itself, is replaced, never written through.
        std::fs::remove_file(state.join("modules/media/sonarr")).unwrap();
        std::fs::rename(state.join("modules/media/away"), state.join("modules/media/sonarr")).unwrap();
        std::os::unix::fs::symlink(outside.join("x"), state.join("modules/media/sonarr/.sonarr.db.back")).unwrap();
        std::fs::remove_file(&db).unwrap();
        std::os::unix::fs::symlink(outside.join("y"), &db).unwrap();
        replace_under(&state, Path::new("modules/media/sonarr/sonarr.db"), &dir.join("kept")).unwrap();
        assert_eq!(std::fs::read_dir(&outside).unwrap().count(), 0);
        assert!(!std::fs::symlink_metadata(&db).unwrap().file_type().is_symlink());
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_file_goes_back_whole() {
        let dir = std::env::temp_dir().join(format!("tpcloud-back-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("kept"), "old").unwrap();
        std::fs::write(dir.join("now"), "new, longer").unwrap();
        replace(&dir.join("kept"), &dir.join("now")).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("now")).unwrap(), "old");
        assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 2, "nothing left over");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
