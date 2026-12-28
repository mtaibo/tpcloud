//! Getting TPCloud's latest release from GitHub: `tpcloud update`, and `tpcloud install` run from an
//! older file. The new file is downloaded next to the state, checked against the SHA-256 the
//! release publishes for it, and run as `install`, which puts itself and its runtime in place.

use crate::{client::releases, paths, runtime, ui};
use anyhow::{bail, Context, Result};
use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::path::PathBuf;
use std::time::Duration;

/// Set on the downloaded file's run, so it installs itself instead of looking again.
pub const FROM_UPDATE: &str = "TPCLOUD_FROM_UPDATE";
/// Set with it when the external modules are to be updated too.
pub const WITH_MODULES: &str = "TPCLOUD_WITH_MODULES";
/// Set on a file of this machine's run (`update --from`): which local build it is.
pub const LOCAL_BUILD: &str = "TPCLOUD_LOCAL_BUILD";

pub struct Release {
    pub version: String,
    url: String,
    size: u64,
    sha256: Option<String>,
}

fn asset_name() -> Result<String> {
    let arch = match std::env::consts::ARCH {
        "aarch64" => "arm64",
        "x86_64" => "amd64",
        other => bail!("there's no TPCloud build for {other}"),
    };
    Ok(format!("tpcloud-linux-{arch}"))
}

fn agent() -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(5))
        .timeout_read(Duration::from_secs(30))
        .user_agent(&format!("tpcloud/{}", env!("CARGO_PKG_VERSION")))
        .build()
}

pub fn latest() -> Result<Release> {
    let latest = releases::latest()?;
    let name = asset_name()?;
    let asset = latest.asset(&name).with_context(|| format!("TPCloud {} has no {name}", latest.version))?;
    Ok(Release { url: asset.url.clone(), size: asset.size, sha256: asset.sha256.clone(), version: latest.version })
}

fn parts(version: &str) -> Vec<u64> {
    version.trim_start_matches('v').split(['.', '-']).map(|p| p.parse().unwrap_or(0)).collect()
}

/// Whether `a` is a later version than `b`.
pub fn newer(a: &str, b: &str) -> bool {
    parts(a) > parts(b)
}

/// Whether a release takes the place of what's here: a later one always, and the one with the same
/// number when what's here is a local build of it (`build`). A local build ahead of every release
/// stays. The build is never part of the version, so comparing versions stays comparing numbers.
pub fn wants(release: &str, version: &str, build: &str) -> bool {
    newer(release, version) || (!build.is_empty() && !newer(version, release))
}

/// A version as people read it, with its local build if it's one.
pub fn label(version: &str, build: &str) -> String {
    if build.is_empty() {
        version.to_string()
    } else {
        format!("{version} (local build {build})")
    }
}

/// The start of a sha256, enough to tell builds apart.
pub fn short_id(digest: &[u8]) -> String {
    digest.iter().take(6).map(|b| format!("{b:02x}")).collect()
}

fn sha256_of(path: &std::path::Path) -> Result<Vec<u8>> {
    let mut hash = Sha256::new();
    std::io::copy(&mut std::fs::File::open(path)?, &mut hash)?;
    Ok(hash.finalize().to_vec())
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// This program's own build id, unless it's the very file `release` publishes. With no release to
/// compare with it counts as local: the release with its number then replaces it, which is harmless.
pub fn local_id_of_this(release: Option<&Release>) -> Result<Option<String>> {
    let digest = sha256_of(&std::env::current_exe()?)?;
    if release.is_some_and(|r| r.sha256.as_deref() == Some(hex(&digest).as_str())) {
        return Ok(None);
    }
    Ok(Some(short_id(&digest)))
}

/// Strict semver-like release version check so a remote tag can never inject path separators or `..`.
pub fn is_valid_version(v: &str) -> bool {
    let v = v.strip_prefix('v').unwrap_or(v);
    if v.is_empty() || v.len() > 40 {
        return false;
    }
    let (core, pre) = v.split_once('-').map_or((v, None), |(c, p)| (c, Some(p)));
    let nums: Vec<&str> = core.split('.').collect();
    if nums.len() != 3 || nums.iter().any(|n| n.is_empty() || !n.bytes().all(|b| b.is_ascii_digit())) {
        return false;
    }
    if let Some(p) = pre {
        if p.is_empty() || !p.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'.') || p.contains("..") {
            return false;
        }
    }
    true
}

/// Downloads the release, checks it, and runs it with `args` in place of this program.
pub fn run_release(release: &Release, args: &[String]) -> Result<()> {
    run_release_with(release, args, false)
}

fn run_release_with(release: &Release, args: &[String], modules: bool) -> Result<()> {
    if !is_valid_version(&release.version) {
        bail!("invalid release version {:?}; refusing to install", release.version);
    }
    if !release.url.starts_with("https://") {
        bail!("release download URL must use https://");
    }
    let expected = release.sha256.as_deref().context("the release has no checksum for this file; refusing to install")?;
    let dir = paths::state_dir().join("run");
    std::fs::create_dir_all(&dir)?;
    let file: PathBuf = dir.join(format!("tpcloud-{}", release.version));
    let tmp = file.with_extension("part");
    let response = agent().get(&release.url).call().context("downloading the release")?;
    // The checksums file doesn't give sizes: the download's length does.
    let size = if release.size > 0 { release.size } else { response.header("Content-Length").and_then(|l| l.parse().ok()).unwrap_or(0) };
    ui::step(&format!("Downloading TPCloud {} ({:.0} MB)", release.version, size as f64 / 1_048_576.0));
    let mut reader = response.into_reader();
    let mut out = std::fs::File::create(&tmp)?;
    let mut hash = Sha256::new();
    let mut buf = vec![0u8; 256 * 1024];
    let mut got: u64 = 0;
    let tty = std::io::IsTerminal::is_terminal(&std::io::stdout());
    loop {
        let n = reader.read(&mut buf)?;
        if n == 0 {
            break;
        }
        out.write_all(&buf[..n])?;
        hash.update(&buf[..n]);
        got += n as u64;
        if tty && size > 0 {
            print!("\r  {:>3} %", got * 100 / size);
            std::io::stdout().flush()?;
        }
    }
    if tty {
        println!("\r       ");
    }
    out.sync_all()?;
    drop(out);
    if size > 0 && got != size {
        let _ = std::fs::remove_file(&tmp);
        bail!("the download stopped at {got} of {size} bytes");
    }
    let digest: String = hash.finalize().iter().map(|b| format!("{b:02x}")).collect();
    if expected != digest {
        let _ = std::fs::remove_file(&tmp);
        bail!("the download doesn't match the release's checksum; nothing was changed");
    }
    ui::done("Checksum matches the release's.");
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(0o755))?;
    }
    std::fs::rename(&tmp, &file)?;
    write_state("installing", &release.version);

    let mut new = std::process::Command::new(&file);
    new.args(args).env(FROM_UPDATE, &file).env_remove(LOCAL_BUILD).env_remove(WITH_MODULES);
    if modules {
        new.env(WITH_MODULES, "1");
    }
    run_new(new, &release.version)
}

/// Runs a new version's `install`. Over a TPCloud that's running, this one stays to watch it and to
/// put itself back if it doesn't work; otherwise the new one simply takes this one's place.
fn run_new(mut new: std::process::Command, version: &str) -> Result<()> {
    use crate::rollback::{watched, Scope, WATCHED};
    use std::os::unix::process::CommandExt;
    if !crate::platform::service::running() {
        let err = new.env_remove(WATCHED).exec();
        bail!("couldn't run the new version: {err}");
    }
    let result = watched(Scope::Everything, || {
        let status = new.env(WATCHED, "1").status().context("couldn't run the new version")?;
        // How its modules went, told on from here.
        adopt_modules();
        if !status.success() {
            bail!("it couldn't install itself");
        }
        Ok(())
    });
    finish(result, version)
}

/// The end of a watched update, for the apps. A module that went back leaves TPCloud itself updated.
fn finish(result: Result<()>, version: &str) -> Result<()> {
    match &result {
        Err(err) if !any_undone() => write_state("failed", &format!("{err:#}")),
        _ => write_state("done", version),
    }
    result
}

/// `tpcloud update --from <file>`: a build on this machine, for when there's no release or GitHub
/// can't be reached. It's marked as a local build, so the releases know what they'd replace.
fn from_file(from: &std::path::Path, force: bool) -> Result<()> {
    use std::os::unix::fs::PermissionsExt;
    if from.is_dir() || from.to_string_lossy().ends_with(".tar.gz") {
        bail!("{} looks like a module: `sudo tpcloud module add {}`", from.display(), from.display());
    }
    let dir = paths::state_dir().join("run");
    std::fs::create_dir_all(&dir)?;
    // A copy only root can touch: what's checked is what runs.
    let file = dir.join("tpcloud-local");
    let _ = std::fs::remove_file(&file);
    std::fs::copy(from, &file).with_context(|| format!("couldn't read {}", from.display()))?;
    std::fs::set_permissions(&file, std::fs::Permissions::from_mode(0o700))?;
    let checked = check_file(from, &file, force);
    let (version, id) = match checked {
        Ok(Some(ok)) => ok,
        other => {
            let _ = std::fs::remove_file(&file);
            return other.map(|_| ());
        }
    };
    ui::step(&format!("Installing TPCloud {}", label(&version, &id)));
    write_state("installing", &version);
    let mut new = std::process::Command::new(&file);
    new.arg("install").env(FROM_UPDATE, &file).env(LOCAL_BUILD, &id).env_remove(WITH_MODULES);
    let result = run_new(new, &version);
    let _ = std::fs::remove_file(&file);
    result
}

/// The version and build id of `file` (a copy of `from`), once it's known to be a TPCloud host for
/// this machine; none when it's what's installed already.
fn check_file(from: &std::path::Path, file: &std::path::Path, force: bool) -> Result<Option<(String, String)>> {
    let digest = sha256_of(file)?;
    let sums = std::fs::read_to_string(from.with_file_name("SHA256SUMS")).unwrap_or_default();
    let name = from.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    if let Some(sum) = sums.lines().filter_map(|l| l.split_once(char::is_whitespace)).find(|(_, n)| n.trim().trim_start_matches('*') == name).map(|(s, _)| s) {
        if !sum.eq_ignore_ascii_case(&hex(&digest)) {
            bail!("{} doesn't match the SHA256SUMS beside it; nothing was changed", from.display());
        }
        ui::done("Checksum matches the SHA256SUMS beside it.");
    }
    let run = |args: &[&str]| std::process::Command::new(file).args(args).output();
    let out = run(&["--version"]).with_context(|| format!("{} doesn't run on this machine (a build for another one?)", from.display()))?;
    let text = String::from_utf8_lossy(&out.stdout).trim().to_string();
    let version = text.strip_prefix("tpcloud ").filter(|v| out.status.success() && is_valid_version(v)).with_context(|| format!("{} isn't a tpcloud program", from.display()))?.to_string();
    if !run(&["install", "--help"])?.status.success() {
        bail!("{} is the tpcloud for computers that only use a network, not a server's", from.display());
    }
    let id = short_id(&digest);
    let installed = runtime::installed_version().unwrap_or_default();
    if !force && newer(&installed, &version) {
        bail!("{} is TPCloud {version}, older than what's here ({installed}), which may have changed its data since; --force installs it anyway", from.display());
    }
    if !force && installed == version && runtime::local_build() == id {
        ui::done(&format!("TPCloud {} is what's here already.", label(&version, &id)));
        return Ok(None);
    }
    Ok(Some((version, id)))
}

/// Where an update tells how it's going (read by auth for the apps' Server screen): `checking`,
/// `downloading`, `installing`, then `done`, `latest` or `failed`.
pub fn state_file() -> PathBuf {
    paths::state_dir().join("run/update.json")
}

pub fn write_state(state: &str, detail: &str) {
    write_state_with(state, detail, "", serde_json::Value::Null);
}

/// How each module went in this update, told with every state from then on.
static MODULES: std::sync::Mutex<Vec<serde_json::Value>> = std::sync::Mutex::new(Vec::new());

fn write_state_with(state: &str, detail: &str, key: &str, value: serde_json::Value) {
    let mut body = serde_json::json!({ "state": state, "detail": detail, "at": crate::backup::now_secs() });
    if !value.is_null() {
        body[key] = value;
    }
    let done = MODULES.lock().map(|m| m.clone()).unwrap_or_default();
    if !done.is_empty() {
        body["modules"] = done.into();
    }
    let _ = std::fs::write(state_file(), body.to_string());
}

/// The new version is in and TPCloud starts with it: the update is over once it's seen to work.
/// Still `installing` for the apps, which know nothing newer.
pub fn write_checking(version: &str) {
    write_state_with("installing", version, "checking", true.into());
}

pub fn module_started(title: &str, version: &str) {
    write_state_with("installing", &format!("{title} {version}"), "module", title.into());
}

pub fn module_finished(name: &str, title: &str, version: &str, error: Option<String>) {
    if let Ok(mut m) = MODULES.lock() {
        // Its first line: a program that failed can say a lot (all of it is on the terminal).
        let error = error.map(|e| e.lines().next().unwrap_or("").to_string());
        m.push(serde_json::json!({ "name": name, "title": title, "version": version, "error": error }));
    }
}

/// A module that didn't stay up and went back to the version before.
pub fn module_undone(name: &str) {
    if let Ok(mut list) = MODULES.lock() {
        for m in list.iter_mut().filter(|m| m["name"] == name) {
            m["error"] = "it didn't stay up, so the version before is back".into();
            m["undone"] = true.into();
        }
    }
}

fn any_undone() -> bool {
    MODULES.lock().is_ok_and(|l| l.iter().any(|m| m["undone"] == true))
}

/// What the new version's run wrote of its modules.
fn adopt_modules() {
    let v: serde_json::Value = std::fs::read_to_string(state_file()).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default();
    if let (Some(list), Ok(mut here)) = (v["modules"].as_array(), MODULES.lock()) {
        *here = list.clone();
    }
}

/// Where auth leaves an admin's request (`update`, `check`): a folder it may write in, nothing
/// else; the supervisor, root, acts on it.
pub fn requests_dir() -> PathBuf {
    paths::state_dir().join("requests")
}

/// Called by the supervisor every few seconds: a check or an update an admin asked for from an
/// app. The update runs as a unit of its own (`systemd-run`), so restarting this service at the
/// end doesn't stop it halfway.
pub fn serve_requests() {
    let dir = requests_dir();
    if std::fs::remove_file(dir.join("check")).is_ok() {
        std::thread::spawn(check_quietly);
    }
    let all = std::fs::remove_file(dir.join("update-all")).is_ok();
    if std::fs::remove_file(dir.join("update")).is_ok() || all {
        write_state("checking", "");
        let args: &[&str] = if all { &["update", "--all"] } else { &["update"] };
        if let Err(err) = crate::platform::service::run_detached("tpcloud-update", &paths::bin_dir().join("tpcloud"), args) {
            write_state("failed", &format!("{err:#}"));
        }
    }
}

/// `tpcloud update`. Typed without sudo, it asks for the password itself and goes on (it used to
/// stop with «run it with sudo»).
pub fn command(force: bool, all: bool, from: Option<PathBuf>) -> Result<()> {
    if unsafe { libc::geteuid() } != 0 {
        use std::os::unix::process::CommandExt;
        let mut sudo = std::process::Command::new("sudo");
        sudo.args(["-p", ui::SUDO_PROMPT]).arg(std::env::current_exe()?).arg("update");
        if force {
            sudo.arg("--force");
        }
        if all {
            sudo.arg("--all");
        }
        if let Some(file) = &from {
            sudo.arg("--from").arg(file);
        }
        let err = sudo.exec();
        bail!("updating needs root and sudo didn't run: {err}");
    }
    let ours = from.is_none();
    let result = command_inner(force, all, from);
    // A file refused here changed nothing: it isn't news for the apps.
    // One that got as far as changing something said how it ended itself (`finish`).
    if let (Err(err), true) = (&result, ours && !any_undone()) {
        write_state("failed", &format!("{err:#}"));
    }
    result
}

fn command_inner(force: bool, all: bool, from: Option<PathBuf>) -> Result<()> {
    crate::install::require_root("Updating")?;
    let installed = runtime::installed_version();
    if installed.is_none() {
        bail!("TPCloud isn't installed here yet: `sudo ./tpcloud install`");
    }
    let installed = installed.unwrap();
    if let Some(file) = from {
        return from_file(&file, force);
    }
    write_state("checking", "");
    let build = runtime::local_build();
    ui::step("Looking for a newer TPCloud");
    let release = latest().context("couldn't look for releases (`tpcloud update --from <file>` installs one you have here)")?;
    let modules = crate::modules::outdated();
    remember_latest(&release.version, &modules);
    let host = force || wants(&release.version, &installed, &build);
    let (host, with_modules) = if all || modules.is_empty() || !std::io::IsTerminal::is_terminal(&std::io::stdin()) {
        (host, all)
    } else {
        choose(host.then_some(release.version.as_str()), &label(&installed, &build), &modules)?
    };
    if host {
        write_state("downloading", &release.version);
        return run_release_with(&release, &["install".to_string()], with_modules);
    }
    if with_modules && !modules.is_empty() {
        let result = crate::rollback::watched(crate::rollback::Scope::Modules, || {
            let (changed, failed) = crate::modules::update_these(&modules);
            if changed == 0 {
                bail!("no module was updated: {}", failed.join("; "));
            }
            if crate::platform::service::running() {
                write_checking(&installed);
                ui::step("Restarting TPCloud");
                crate::platform::service::restart()?;
            }
            Ok(())
        });
        return finish(result, &installed);
    }
    write_state("latest", &installed);
    if !wants(&release.version, &installed, &build) {
        let what = label(&installed, &build);
        ui::done(&if build.is_empty() { format!("TPCloud {what} is the latest.") } else { format!("TPCloud {what} is ahead of the newest release ({}).", release.version) });
    }
    Ok(())
}

/// What to bring up to date, asked in the server's terminal: (TPCloud, its modules).
fn choose(host: Option<&str>, installed: &str, modules: &[crate::modules::Outdated]) -> Result<(bool, bool)> {
    println!();
    if let Some(v) = host {
        println!("  {:<10} {}", "TPCloud", ui::dim(&format!("{installed} → {v}")));
    }
    for m in modules {
        println!("  {:<10} {}", m.title, ui::dim(&format!("{} → {}", m.installed.label(), m.latest)));
    }
    println!();
    let options: &[&str] = if host.is_some() { &["Update everything", "Only TPCloud", "Not now"] } else { &["Update the modules", "Not now"] };
    for (i, o) in options.iter().enumerate() {
        println!("    {}  {o}", ui::accent(&(i + 1).to_string()));
    }
    println!();
    let pick = ui::key("  Choose", options.len(), 0)?;
    println!();
    Ok(match (host.is_some(), pick) {
        (true, 0) => (true, true),
        (true, 1) => (true, false),
        (false, 0) => (false, true),
        _ => (false, false),
    })
}

/// What the service last found on GitHub, if newer than what's installed (for `tpcloud status`).
pub fn available() -> Option<String> {
    let text = std::fs::read_to_string(paths::state_dir().join("run/latest.json")).ok()?;
    let v: serde_json::Value = serde_json::from_str(&text).ok()?;
    let latest = v["version"].as_str()?.to_string();
    let installed = runtime::installed_version()?;
    wants(&latest, &installed, &runtime::local_build()).then_some(latest)
}

/// The same for external modules: «TPMedia 0.3.2». Only what's still behind by the public cards.
pub fn available_modules() -> Vec<String> {
    let read = |p: PathBuf| std::fs::read_to_string(p).ok().and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok()).unwrap_or_default();
    let latest = read(paths::state_dir().join("run/latest.json"));
    let cards = read(crate::modules::cards_file());
    let here = |m: &serde_json::Value| cards.as_array().is_some_and(|c| c.iter().any(|c| c["name"] == m["name"] && c["version"] == m["version"]));
    latest["modules"].as_array().into_iter().flatten().filter(|m| here(m)).map(|m| format!("{} {}", m["title"].as_str().unwrap_or("?"), m["latest"].as_str().unwrap_or("?"))).collect()
}

/// The service's daily look, kept in run/latest.json.
pub fn check_quietly() {
    if let Ok(release) = latest() {
        remember_latest(&release.version, &crate::modules::outdated());
    }
}

/// A module just installed: what the last look said of it is over (the next one may be a day away).
pub fn forget_module(name: &str) {
    let file = paths::state_dir().join("run/latest.json");
    let Some(mut v) = std::fs::read_to_string(&file).ok().and_then(|t| serde_json::from_str::<serde_json::Value>(&t).ok()) else { return };
    if let Some(list) = v["modules"].as_array_mut() {
        list.retain(|m| m["name"] != name);
        let _ = std::fs::write(&file, v.to_string());
    }
}

/// What GitHub said is the newest, for `status`, the apps and the next look (written by the
/// daily look and by every `update`, so an update doesn't leave yesterday's answer behind).
fn remember_latest(version: &str, modules: &[crate::modules::Outdated]) {
    let modules: Vec<_> = modules
        .iter()
        .map(|m| serde_json::json!({ "name": m.installed.name, "title": m.title, "version": m.installed.version, "build": m.installed.build, "latest": m.latest }))
        .collect();
    let body = serde_json::json!({ "version": version, "modules": modules, "folder_modules": crate::modules::from_folders(), "checked": crate::backup::now_secs() });
    let _ = std::fs::write(paths::state_dir().join("run/latest.json"), body.to_string());
}

#[cfg(test)]
mod tests {
    use super::newer;

    #[test]
    fn compares_versions() {
        assert!(newer("0.3.2", "0.3.1"));
        assert!(newer("v0.10.0", "0.9.9"));
        assert!(newer("1.0.0", "0.99.99"));
        assert!(!newer("0.3.1", "0.3.1"));
        assert!(!newer("0.3.0", "0.3.1"));
    }

    #[test]
    fn local_builds_and_releases() {
        use super::{label, wants};
        // A release over a release: only a later one.
        assert!(wants("0.12.0", "0.11.5", ""));
        assert!(!wants("0.12.0", "0.12.0", ""));
        // A local build gives way to the release with its number, never to an older one.
        assert!(wants("0.12.0", "0.12.0", "1a2b3c4d5e6f"));
        assert!(wants("0.12.1", "0.12.0", "1a2b3c4d5e6f"));
        assert!(!wants("0.11.5", "0.12.0", "1a2b3c4d5e6f"));
        assert_eq!(label("0.12.0", ""), "0.12.0");
        assert_eq!(label("0.12.0", "1a2b3c4d5e6f"), "0.12.0 (local build 1a2b3c4d5e6f)");
    }

    #[test]
    fn validates_release_versions() {
        assert!(super::is_valid_version("0.9.20"));
        assert!(super::is_valid_version("v1.2.3-rc.1"));
        assert!(!super::is_valid_version("../evil"));
        assert!(!super::is_valid_version("0.9.20/../../etc/passwd"));
        assert!(!super::is_valid_version(""));
        assert!(!super::is_valid_version("0.9"));
    }
}
