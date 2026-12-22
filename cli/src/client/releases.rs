//! Which TPCloud release is the newest and where its files are, read from github.com itself rather
//! than its API: the API answers 60 questions an hour per address without an account, and a home
//! with a few computers (or a few tries) used them up, so `tpcloud update` failed with «status
//! code 403». Each release carries `SHA256SUMS` with the checksum of every file in it. Releases
//! made before it existed are read through the API, as before.

use anyhow::{bail, Context, Result};
use std::time::Duration;

/// TPCloud's own repository. External modules (modules.rs) are read the same way from theirs.
const TPCLOUD: &str = "mtaibo/tpcloud";

pub struct Asset {
    pub url: String,
    /// 0 when unknown: the download's own length says it then.
    pub size: u64,
    pub sha256: Option<String>,
}

pub struct Latest {
    pub version: String,
    assets: Vec<(String, Asset)>,
}

impl Latest {
    pub fn asset(&self, name: &str) -> Option<&Asset> {
        self.assets.iter().find(|(n, _)| n == name).map(|(_, a)| a)
    }
}

fn agent(redirects: u32) -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(5))
        .timeout_read(Duration::from_secs(30))
        .redirects(redirects)
        .user_agent(&format!("tpcloud/{}", env!("CARGO_PKG_VERSION")))
        .build()
}

pub fn latest() -> Result<Latest> {
    release(TPCLOUD, None)
}

/// A release of `owner/repo`: the newest, or the one tagged `tag` (`v1.2.0` or `1.2.0`).
pub fn release(repo: &str, tag: Option<&str>) -> Result<Latest> {
    let site = format!("https://github.com/{repo}");
    let tag = match tag {
        Some(t) if t.starts_with('v') => t.to_string(),
        Some(t) => format!("v{t}"),
        None => {
            // github.com/…/releases/latest redirects to …/releases/tag/vX.Y.Z.
            let answer = agent(0).get(&format!("{site}/releases/latest")).call().with_context(|| format!("couldn't reach {repo} on GitHub"))?;
            answer
                .header("Location")
                .and_then(|l| l.rsplit_once("/releases/tag/"))
                .map(|(_, t)| t.trim().to_string())
                .filter(|t| !t.is_empty())
                .with_context(|| format!("GitHub didn't say which release of {repo} is the newest"))?
        }
    };
    let version = tag.trim_start_matches('v').to_string();
    let base = format!("{site}/releases/download/{tag}");
    match agent(5).get(&format!("{base}/SHA256SUMS")).call() {
        Ok(r) => {
            let assets = parse_sums(&r.into_string()?, &base);
            if assets.is_empty() {
                bail!("{repo} {version}'s list of checksums is empty");
            }
            Ok(Latest { version, assets })
        }
        Err(ureq::Error::Status(404, _)) if repo == TPCLOUD => from_api(repo, &tag),
        Err(ureq::Error::Status(404, _)) => bail!("{repo} {version} has no SHA256SUMS (or no such release)"),
        Err(e) => Err(e).context("couldn't read the release's checksums"),
    }
}

/// `sha256sum`'s lines: «<64 hex>  <name>» (a `*` before the name in binary mode).
fn parse_sums(text: &str, base: &str) -> Vec<(String, Asset)> {
    text.lines()
        .filter_map(|line| {
            let (sum, name) = line.split_once(char::is_whitespace)?;
            let name = name.trim().trim_start_matches('*');
            if sum.len() != 64 || !sum.bytes().all(|b| b.is_ascii_hexdigit()) || name.is_empty() || name.contains('/') {
                return None;
            }
            Some((name.to_string(), Asset { url: format!("{base}/{name}"), size: 0, sha256: Some(sum.to_ascii_lowercase()) }))
        })
        .collect()
}

fn from_api(repo: &str, tag: &str) -> Result<Latest> {
    let body = agent(5)
        .get(&format!("https://api.github.com/repos/{repo}/releases/tags/{tag}"))
        .set("Accept", "application/vnd.github+json")
        .call()
        .context("couldn't reach GitHub")?
        .into_string()?;
    let json: serde_json::Value = serde_json::from_str(&body)?;
    let version = json["tag_name"].as_str().context("GitHub's answer has no version")?.trim_start_matches('v').to_string();
    let assets = json["assets"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|a| {
            Some((
                a["name"].as_str()?.to_string(),
                Asset {
                    url: a["browser_download_url"].as_str()?.to_string(),
                    size: a["size"].as_u64().unwrap_or(0),
                    sha256: a["digest"].as_str().and_then(|d| d.strip_prefix("sha256:")).map(str::to_string),
                },
            ))
        })
        .collect();
    Ok(Latest { version, assets })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_sha256sum_lines() {
        let sum = "a".repeat(64);
        let text = format!("{sum}  tpcloud-cli-macos\n{sum} *tpcloud-linux-arm64\nnonsense\n{sum}  ../evil\n");
        let got = parse_sums(&text, "https://x/download/v1.0.0");
        let names: Vec<_> = got.iter().map(|(n, _)| n.as_str()).collect();
        assert_eq!(names, ["tpcloud-cli-macos", "tpcloud-linux-arm64"]);
        assert_eq!(got[0].1.url, "https://x/download/v1.0.0/tpcloud-cli-macos");
        assert_eq!(got[0].1.sha256.as_deref(), Some(sum.as_str()));
    }
}
