//! Modules made on this computer. A host can only look for a module's news on GitHub's releases or
//! in the folder it was installed from; one with no releases (a private repository) reaches that
//! folder from a computer that has its checkout. `tpcloud update` finds that checkout, and offers
//! what it has when it's the official one: its `origin` is the repository that the module
//! *installed on the host* names (`"repo"` in its manifest), and it's on main, with nothing
//! uncommitted and nothing GitHub doesn't have. It's then built here (`./build.sh`, which leaves
//! the package in `dist/<name>/`) and copied over SSH to the folder the host installs it from, so
//! nothing on the network takes code for the host: whoever can write there could already.

use super::newer;
use anyhow::{bail, Context, Result};
use serde_json::Value;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const MANIFEST: &str = "tpcloud-module.json";
/// Folders of a home that aren't looked into: nobody keeps code there and a Mac asks for
/// permission before letting a program in.
const NOT_CODE: [&str; 9] = ["Applications", "Desktop", "Documents", "Downloads", "Library", "Movies", "Music", "Pictures", "Public"];

/// A module the host installs from a folder of its own, as `/auth/admin/host` tells it.
#[derive(Debug, Clone)]
pub struct Hosted {
    pub name: String,
    pub title: String,
    /// What it runs, or what already waits in its folder if that's newer.
    pub version: String,
    pub repo: String,
    pub folder: String,
}

/// What this computer has for one of them.
#[derive(Debug)]
pub enum Found {
    /// The official checkout, with a newer version.
    Ready(Checkout),
    /// There's something newer, but it can't be installed as it is.
    Blocked(String),
}

#[derive(Debug, Clone)]
pub struct Checkout {
    pub module: Hosted,
    pub path: PathBuf,
    pub version: String,
}

/// The modules in the host's answer that could come from here (none from a host before 0.18.1).
pub fn hosted(h: &Value) -> Vec<Hosted> {
    let text = |m: &Value, k: &str| m[k].as_str().unwrap_or("").to_string();
    h["folder_modules"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|m| {
            let name = text(m, "name");
            let waiting = h["modules"].as_array().into_iter().flatten().find(|w| w["name"] == m["name"]).map(|w| text(w, "latest"));
            // A build with the number of what's installed says so after it: «0.6.0 (local build …)».
            let waiting = waiting.and_then(|w| w.split(' ').next().map(String::from));
            let running = text(m, "version");
            Hosted {
                title: text(m, "title"),
                version: waiting.filter(|w| newer(w, &running)).unwrap_or(running),
                repo: text(m, "repo"),
                folder: text(m, "folder"),
                name,
            }
        })
        // These end up in paths and in a command on the host.
        .filter(|m| plain(&m.name) && github_repo(&format!("https://github.com/{}", m.repo)).is_some() && safe_folder(&m.folder))
        .collect()
}

fn plain(s: &str) -> bool {
    !s.is_empty() && !s.starts_with(['-', '.']) && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
}

/// An absolute folder, at least two deep, that means the same to any shell.
fn safe_folder(path: &str) -> bool {
    path.strip_prefix('/').is_some_and(|p| p.contains('/') && p.split('/').all(plain))
}

/// `owner/repo` (lowercase, as GitHub compares them) of a GitHub address, over https or ssh.
fn github_repo(url: &str) -> Option<String> {
    let rest = ["https://github.com/", "git@github.com:", "ssh://git@github.com/"].iter().find_map(|p| url.trim().strip_prefix(p))?;
    let rest = rest.trim_end_matches('/');
    let (owner, name) = rest.strip_suffix(".git").unwrap_or(rest).split_once('/')?;
    (plain(owner) && plain(name)).then(|| format!("{owner}/{name}").to_ascii_lowercase())
}

/// Folders of this person's with a module's manifest: the one we're in (or what it's inside of),
/// then those directly in it, in ~/Workspace, in ~/workspace and in the home.
pub fn nearby() -> Vec<PathBuf> {
    let home = std::env::var_os("HOME").map(PathBuf::from).filter(|h| h.is_absolute());
    nearby_from(std::env::current_dir().ok().as_deref(), home.as_deref())
}

fn nearby_from(here: Option<&Path>, home: Option<&Path>) -> Vec<PathBuf> {
    let mut all: Vec<PathBuf> = here.map(|h| h.ancestors().map(PathBuf::from).collect()).unwrap_or_default();
    let mut bases: Vec<PathBuf> = here.map(PathBuf::from).into_iter().collect();
    if let Some(home) = home {
        bases.extend([home.join("Workspace"), home.join("workspace"), home.to_path_buf()]);
    }
    for base in bases {
        let mut inside: Vec<PathBuf> = std::fs::read_dir(&base).into_iter().flatten().flatten().map(|e| e.path()).collect();
        inside.retain(|p| {
            let name = p.file_name().unwrap_or_default().to_string_lossy().to_string();
            !name.starts_with('.') && !(Some(base.as_path()) == home && NOT_CODE.contains(&name.as_str()))
        });
        inside.sort();
        all.extend(inside);
    }
    let me = unsafe { libc::geteuid() };
    let mut seen = std::collections::HashSet::new();
    // Someone else's folder isn't looked at: git and its build would run what it says.
    all.retain(|p| p.join(MANIFEST).is_file() && p.metadata().is_ok_and(|m| m.uid() == me && seen.insert((m.dev(), m.ino()))));
    all
}

/// What the folders in `nearby` have for `module`: the first that can be installed, or why the
/// first with something newer can't. None: nothing newer here. `tpcloud` is the version the host
/// will be on.
pub fn look(module: &Hosted, nearby: &[PathBuf], tpcloud: &str) -> Option<Found> {
    let mut blocked = None;
    for path in nearby {
        match look_in(module, path, tpcloud) {
            Some(Found::Ready(c)) => return Some(Found::Ready(c)),
            Some(found) => blocked = blocked.or(Some(found)),
            None => {}
        }
    }
    blocked
}

fn manifest(dir: &Path) -> Option<(String, String)> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(dir.join(MANIFEST)).ok()?).ok()?;
    Some((v["name"].as_str()?.to_string(), v["version"].as_str()?.to_string()))
}

fn min_tpcloud(dir: &Path) -> Option<String> {
    let v: Value = serde_json::from_str(&std::fs::read_to_string(dir.join(MANIFEST)).ok()?).ok()?;
    v["min_tpcloud"].as_str().map(String::from)
}

fn git(dir: &Path, args: &[&str]) -> Result<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .env("GIT_TERMINAL_PROMPT", "0")
        .env("GIT_SSH_COMMAND", "ssh -o BatchMode=yes -o ConnectTimeout=8")
        .stdin(Stdio::null())
        .output()
        .context("git isn't installed")?;
    if !out.status.success() {
        bail!("{}", String::from_utf8_lossy(&out.stderr).lines().last().unwrap_or("git failed").trim());
    }
    Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn look_in(module: &Hosted, path: &Path, tpcloud: &str) -> Option<Found> {
    let (name, version) = manifest(path)?;
    if name != module.name || newer(&module.version, &version) {
        return None;
    }
    // Only a checkout's own top folder: a built package inside another repository isn't one.
    let top = git(path, &["rev-parse", "--show-toplevel"]).ok()?;
    if Path::new(&top).canonicalize().ok()? != path.canonicalize().ok()? {
        return None;
    }
    let origin = git(path, &["remote", "get-url", "origin"]).ok()?;
    // Another repository (a fork, something with the same name): not this module's.
    if github_repo(&origin)? != module.repo.to_ascii_lowercase() {
        return None;
    }
    if !newer(&version, &module.version) {
        return same_version(path, &version);
    }
    if let Some(min) = min_tpcloud(path).filter(|min| newer(min, tpcloud)) {
        return Some(Found::Blocked(format!("{version} is in {}, but it needs TPCloud {min}", tilde(path))));
    }
    Some(match unofficial(path) {
        Ok(None) => Found::Ready(Checkout { module: module.clone(), path: path.to_path_buf(), version }),
        Ok(Some(why)) => Found::Blocked(format!("{version} is in {}, but {why}", tilde(path))),
        Err(err) => Found::Blocked(format!("{version} is in {}, but it couldn't be compared with GitHub: {err:#}", tilde(path))),
    })
}

/// Commits made after the version was last raised never reach the host: say so.
fn same_version(path: &Path, version: &str) -> Option<Found> {
    let raised = git(path, &["log", "-1", "--format=%H", "-G\"version\"", "--", MANIFEST]).ok().filter(|c| !c.is_empty())?;
    let n = git(path, &["rev-list", "--count", &format!("{raised}..HEAD"), "--", ".", ":(exclude)README.md"]).ok()?.parse().ok().filter(|n: &u32| *n > 0)?;
    Some(Found::Blocked(format!("{} in {} since {version}: raise \"version\" in {MANIFEST} to install {}", commits(n), tilde(path), if n == 1 { "it" } else { "them" })))
}

/// Why this checkout isn't what its repository has on main, if it isn't. GitHub itself is asked:
/// what the checkout remembers of it may be old.
fn unofficial(path: &Path) -> Result<Option<String>> {
    let branch = git(path, &["rev-parse", "--abbrev-ref", "HEAD"])?;
    if branch != "main" {
        return Ok(Some(format!("it's on {branch}, not main")));
    }
    if !git(path, &["status", "--porcelain"])?.is_empty() {
        return Ok(Some("it has uncommitted changes".into()));
    }
    let head = git(path, &["rev-parse", "HEAD"])?;
    let theirs = git(path, &["ls-remote", "origin", "refs/heads/main"])?;
    let theirs = theirs.split_whitespace().next().context("it has no main there")?;
    if theirs == head {
        return Ok(None);
    }
    if git(path, &["merge-base", "--is-ancestor", theirs, "HEAD"]).is_ok() {
        let n = git(path, &["rev-list", "--count", &format!("{theirs}..HEAD")])?.parse().unwrap_or(0);
        return Ok(Some(format!("{} not pushed", if n == 1 { "1 commit is".to_string() } else { format!("{n} commits are") })));
    }
    Ok(Some("GitHub has newer commits: git pull".into()))
}

fn commits(n: u32) -> String {
    format!("{n} commit{}", if n == 1 { "" } else { "s" })
}

/// `~/Workspace/cram`.
pub fn tilde(path: &Path) -> String {
    let home = std::env::var_os("HOME").map(PathBuf::from).filter(|h| h.is_absolute());
    match home.and_then(|h| path.strip_prefix(h).ok().map(PathBuf::from)) {
        Some(rest) => format!("~/{}", rest.display()),
        None => path.display().to_string(),
    }
}

/// What SSH calls the host: `TPCLOUD_SSH` if set (`user@host`), else its name in the network.
pub fn ssh_name(network: &str) -> Result<String> {
    let name = std::env::var("TPCLOUD_SSH").ok().filter(|n| !n.is_empty()).unwrap_or_else(|| network.to_string());
    if !name.split('@').all(plain) || name.matches('@').count() > 1 {
        bail!("{name:?} isn't a name for SSH (TPCLOUD_SSH=user@host says another)");
    }
    Ok(name)
}

fn quiet(cmd: &mut Command, doing: &str) -> Result<String> {
    let out = cmd.stdin(Stdio::null()).output().with_context(|| format!("{doing}: it didn't start"))?;
    if !out.status.success() {
        let all = [out.stdout, out.stderr].concat();
        let text = String::from_utf8_lossy(&all);
        let tail: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
        bail!("{doing}: {}", tail[tail.len().saturating_sub(4)..].join(" · "));
    }
    Ok(String::from_utf8_lossy(&out.stdout).into_owned())
}

const SSH: [&str; 4] = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8"];

impl Checkout {
    /// Builds the package, and gives its folder.
    pub fn build(&self) -> Result<PathBuf> {
        let script = self.path.join("build.sh");
        if !script.is_file() {
            bail!("{} has no build.sh", tilde(&self.path));
        }
        quiet(Command::new("bash").arg(&script).current_dir(&self.path), "building it")?;
        let dist = self.path.join("dist").join(&self.module.name);
        match manifest(&dist) {
            Some((name, version)) if name == self.module.name && version == self.version => Ok(dist),
            _ => bail!("build.sh didn't leave {} {} in dist/{0}", self.module.name, self.version),
        }
    }

    /// Puts the package in the folder the host installs it from, replacing what's there: only if
    /// that folder is already this module's.
    pub fn send(&self, dist: &Path, ssh: &str) -> Result<()> {
        let folder = &self.module.folder;
        let there = quiet(Command::new("ssh").args(SSH).args(["--", ssh]).arg(format!("cat '{folder}/{MANIFEST}'")), &format!("reaching {ssh} over SSH"))?;
        let there: Value = serde_json::from_str(&there).unwrap_or_default();
        if there["name"] != self.module.name.as_str() {
            bail!("{folder} on {ssh} isn't {}'s folder", self.module.name);
        }
        let shell = format!("ssh {}", SSH.join(" "));
        quiet(Command::new("rsync").args(["-a", "--delete", "-e", &shell, "--"]).arg(format!("{}/", dist.display())).arg(format!("{ssh}:{folder}/")), "copying it")?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// A folder of its own for each test, gone at the end.
    struct Tmp(PathBuf);
    impl Tmp {
        fn new(name: &str) -> Tmp {
            let dir = std::env::temp_dir().join(format!("tpcloud-checkouts-{name}-{}", std::process::id()));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).unwrap();
            Tmp(dir.canonicalize().unwrap())
        }
    }
    impl Drop for Tmp {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    fn module(version: &str) -> Hosted {
        Hosted { name: "cram".into(), title: "Cram".into(), version: version.into(), repo: "Ana/cram".into(), folder: "/home/ana/cram".into() }
    }

    fn write(dir: &Path, version: &str) {
        std::fs::create_dir_all(dir).unwrap();
        std::fs::write(dir.join(MANIFEST), json!({ "name": "cram", "version": version }).to_string()).unwrap();
    }

    fn commit(dir: &Path) {
        git(dir, &["add", "-A"]).unwrap();
        git(dir, &["-c", "user.name=a", "-c", "user.email=a@a", "-c", "commit.gpgsign=false", "commit", "-qm", "x"]).unwrap();
    }

    fn blocked(found: Option<Found>) -> String {
        match found {
            Some(Found::Blocked(why)) => why,
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn reads_github_addresses() {
        for url in ["https://github.com/Ana/cram.git", "git@github.com:ana/cram.git", "ssh://git@github.com/ana/cram", "https://github.com/ana/cram/"] {
            assert_eq!(github_repo(url).as_deref(), Some("ana/cram"), "{url}");
        }
        for url in ["https://github.com.evil.com/ana/cram", "https://gitlab.com/ana/cram", "https://github.com/ana", "https://github.com/ana/cram/x", "https://x@github.com/ana/cram", "/srv/ana/cram"] {
            assert_eq!(github_repo(url), None, "{url}");
        }
    }

    #[test]
    fn trusts_little_of_what_the_host_says() {
        let one = |over: Value| {
            let mut m = json!({ "name": "cram", "title": "Cram", "version": "0.6.0", "repo": "ana/cram", "folder": "/home/ana/cram" });
            m.as_object_mut().unwrap().extend(over.as_object().unwrap().clone());
            hosted(&json!({ "folder_modules": [m], "modules": [{ "name": "cram", "latest": "0.6.1" }] }))
        };
        assert_eq!(one(json!({}))[0].version, "0.6.1", "what waits in its folder counts");
        assert_eq!(one(json!({ "version": "0.7.0" }))[0].version, "0.7.0");
        for bad in [json!({ "folder": "/home/ana/$(id)" }), json!({ "folder": "/home/../etc" }), json!({ "folder": "/home" }), json!({ "folder": "cram" }), json!({ "repo": "" }), json!({ "repo": "ana" }), json!({ "name": "../x" })] {
            assert!(one(bad.clone()).is_empty(), "{bad}");
        }
        assert!(hosted(&json!({ "modules": [] })).is_empty(), "a host from before");
    }

    #[test]
    fn looks_where_code_is_kept() {
        let t = Tmp::new("nearby");
        for d in ["Workspace/cram/web/src", "Documents", "side", ".hidden", "Workspace/deep/er"] {
            std::fs::create_dir_all(t.0.join(d)).unwrap();
        }
        for d in ["Workspace/cram", "Documents", "side", ".hidden", "Workspace/deep/er"] {
            write(&t.0.join(d), "1.0.0");
        }
        let (cram, side) = (t.0.join("Workspace/cram"), t.0.join("side"));
        // Once each, also where Workspace and workspace are the same folder.
        assert_eq!(nearby_from(Some(&t.0), Some(&t.0)).len(), 2);
        assert_eq!(nearby_from(Some(&cram.join("web/src")), Some(&t.0)), [cram, side.clone()], "from inside one");
        assert_eq!(nearby_from(Some(&t.0.join("Workspace/deep")), None), [t.0.join("Workspace/deep/er")]);
        assert_eq!(nearby_from(None, Some(&t.0)).last(), Some(&side));
    }

    /// A bare repository stands in for GitHub.
    #[test]
    fn only_what_github_has() {
        let t = Tmp::new("official");
        let (bare, dir) = (t.0.join("origin.git"), t.0.join("cram"));
        git(&t.0, &["init", "-q", "--bare", "-b", "main", bare.to_str().unwrap()]).unwrap();
        write(&dir, "0.7.0");
        git(&dir, &["init", "-q", "-b", "main"]).unwrap();
        commit(&dir);
        git(&dir, &["remote", "add", "origin", bare.to_str().unwrap()]).unwrap();
        assert_eq!(unofficial(&dir).unwrap_err().to_string(), "it has no main there");
        git(&dir, &["push", "-q", "origin", "main"]).unwrap();
        assert_eq!(unofficial(&dir).unwrap(), None);

        std::fs::write(dir.join("new"), "").unwrap();
        assert!(unofficial(&dir).unwrap().unwrap().contains("uncommitted"));
        commit(&dir);
        assert_eq!(unofficial(&dir).unwrap().unwrap(), "1 commit is not pushed");
        git(&dir, &["push", "-q", "origin", "main"]).unwrap();
        git(&dir, &["reset", "-q", "--hard", "HEAD~1"]).unwrap();
        assert!(unofficial(&dir).unwrap().unwrap().contains("git pull"));
        git(&dir, &["checkout", "-q", "-b", "idea"]).unwrap();
        assert!(unofficial(&dir).unwrap().unwrap().contains("idea"));
    }

    #[test]
    fn another_repository_isnt_the_module() {
        let t = Tmp::new("origin");
        let dir = t.0.join("cram");
        write(&dir, "0.7.0");
        let near = [dir.clone()];
        assert!(look(&module("0.6.0"), &near, "0.17.3").is_none(), "not a checkout");
        git(&dir, &["init", "-q", "-b", "main"]).unwrap();
        commit(&dir);
        assert!(look(&module("0.6.0"), &near, "0.17.3").is_none(), "no origin");
        git(&dir, &["remote", "add", "origin", "https://github.com/bob/cram.git"]).unwrap();
        assert!(look(&module("0.6.0"), &near, "0.17.3").is_none(), "a fork");
        git(&dir, &["remote", "set-url", "origin", "git@github.com:ana/cram.git"]).unwrap();
        std::fs::write(dir.join("new"), "").unwrap();
        assert!(blocked(look(&module("0.6.0"), &near, "0.17.3")).contains("uncommitted"));
        assert!(look(&module("0.8.0"), &near, "0.17.3").is_none(), "the host has a newer one");
        std::fs::write(dir.join(MANIFEST), json!({ "name": "cram", "version": "0.7.0", "min_tpcloud": "0.18.0" }).to_string()).unwrap();
        assert!(blocked(look(&module("0.6.0"), &near, "0.17.3")).contains("needs TPCloud 0.18.0"));
        assert!(blocked(look(&module("0.6.0"), &near, "0.18.0")).contains("uncommitted"));
        write(&dir, "0.7.0");
        // The same number: only worth a word when there are commits after it.
        assert!(look(&module("0.7.0"), &near, "0.17.3").is_none());
        commit(&dir);
        assert!(blocked(look(&module("0.7.0"), &near, "0.17.3")).starts_with("1 commit in "));
    }

    #[test]
    fn builds_the_version_it_offered() {
        let t = Tmp::new("build");
        let c = Checkout { module: module("0.6.0"), path: t.0.clone(), version: "0.7.0".into() };
        assert!(c.build().unwrap_err().to_string().contains("no build.sh"));
        let script = |body: &str| std::fs::write(t.0.join("build.sh"), format!("{body}\n")).unwrap();
        write(&t.0, "0.7.0");
        script("echo broken >&2; exit 1");
        assert!(c.build().unwrap_err().to_string().contains("broken"));
        script("mkdir -p dist/cram && cp tpcloud-module.json dist/cram/");
        assert_eq!(c.build().unwrap(), t.0.join("dist/cram"));
        write(&t.0, "0.7.1");
        assert!(c.build().is_err(), "it changed since it was offered");
    }

    #[test]
    fn ssh_names() {
        assert_eq!(ssh_name("tphome").unwrap(), "tphome");
        assert!(ssh_name("-oProxyCommand=x").is_err() && ssh_name("my server").is_err() && ssh_name("a@b@c").is_err());
    }
}
