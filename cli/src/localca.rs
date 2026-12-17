//! The host's own certificate authority for its names at home (`cloud.local`…), made by TPCloud
//! instead of by Caddy so that it can only vouch for local names.
//!
//! Browsers on a device that trusts this authority (the trust page at http://cloud.local offers it
//! once) accept the host's local pages without warnings. A plain authority could also vouch for any
//! site on the internet, so trusting it would hand whoever holds its key the power to impersonate
//! any website to that device. This one carries X.509 name constraints: it's only valid for names
//! under `.local`, `.lan`, `.home`, `.internal`, `.home.arpa`, the network's other names at home and
//! private addresses. Devices reject anything else it signs.
//!
//! It's written where Caddy keeps its local authority's root; Caddy finds it there, makes its
//! intermediate under it and issues the local sites' certificates as before. Only a host with no
//! root yet gets one: an existing root (made by Caddy, unconstrained) is left alone, since the apps
//! have pinned it.

use anyhow::{Context, Result};
use rcgen::{BasicConstraints, CertificateParams, CidrSubnet, DistinguishedName, DnType, GeneralSubtree, IsCa, KeyPair, KeyUsagePurpose, NameConstraints};
use std::path::{Path, PathBuf};
use std::str::FromStr;

/// Suffixes the authority vouches for, whatever the network is called.
pub const LOCAL_SUFFIXES: [&str; 6] = ["local", "lan", "home", "internal", "home.arpa", "localhost"];
const PRIVATE_RANGES: [&str; 7] = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fc00::/7", "fe80::/10", "::1/128"];

/// Caddy's local authority folder in the host's state.
pub fn dir(state: &Path) -> PathBuf {
    state.join("caddy/data/caddy/pki/authorities/local")
}

const DIR_STEPS: [&str; 6] = ["caddy", "data", "caddy", "pki", "authorities", "local"];
const CERTS_STEPS: [&str; 5] = ["caddy", "data", "caddy", "certificates", "local"];

fn constraints_file(state: &Path) -> PathBuf {
    state.join("run/local-ca-constraints")
}

/// Names the authority vouches for besides the suffixes, when it's ours (None: Caddy made it, or
/// there's none yet, and it vouches for anything). Stored under root-owned `run/` so the gateway
/// user cannot tamper with it.
pub fn constrained_names(state: &Path) -> Option<Vec<String>> {
    let text = std::fs::read_to_string(constraints_file(state))
        .or_else(|_| {
            // Backward compatibility for hosts installed before constraints moved to `run/`.
            use std::io::Read;
            let mut steps = DIR_STEPS.to_vec();
            steps.push("tpcloud-constraints");
            let mut f = crate::harden::open_file_nofollow_under(state, &steps)?;
            let mut buf = String::new();
            f.take(16_384).read_to_string(&mut buf)?;
            Ok::<_, std::io::Error>(buf)
        })
        .ok()?;
    Some(text.lines().map(str::trim).filter(|l| !l.is_empty()).map(str::to_string).collect())
}

/// Whether a name at home is one the authority can vouch for.
pub fn covers(name: &str, extra: &[String]) -> bool {
    let name = name.trim_end_matches('.').to_lowercase();
    let under = |base: &str| name == base || name.ends_with(&format!(".{base}"));
    LOCAL_SUFFIXES.iter().any(|s| under(s)) || extra.iter().any(|e| under(e))
}

/// The root certificate and its key (PEM), limited to local names and `extra`.
pub fn make(network_name: &str, extra: &[String]) -> Result<(String, String)> {
    let key = KeyPair::generate().context("making the authority's key")?;
    let mut params = CertificateParams::default();
    let mut dn = DistinguishedName::new();
    let label: String = network_name.chars().filter(|c| !c.is_control()).take(40).collect();
    dn.push(DnType::CommonName, format!("TPCloud {} Local Authority", if label.is_empty() { "home".to_string() } else { label }));
    dn.push(DnType::OrganizationName, "TPCloud");
    params.distinguished_name = dn;
    // Caddy puts an intermediate under it, which signs the sites' certificates: one level.
    params.is_ca = IsCa::Ca(BasicConstraints::Constrained(1));
    params.key_usages = vec![KeyUsagePurpose::KeyCertSign, KeyUsagePurpose::CrlSign, KeyUsagePurpose::DigitalSignature];
    // From the start of this year, for ten years (Caddy's own roots last ten too).
    let year = 1970 + (std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0) / 31_556_952) as i32;
    params.not_before = rcgen::date_time_ymd(year, 1, 1);
    params.not_after = rcgen::date_time_ymd(year + 10, 1, 1);
    let mut permitted: Vec<GeneralSubtree> = LOCAL_SUFFIXES.iter().map(|s| GeneralSubtree::DnsName(s.to_string())).collect();
    for name in extra {
        if !covers(name, &[]) {
            permitted.push(GeneralSubtree::DnsName(name.to_lowercase()));
        }
    }
    for range in PRIVATE_RANGES {
        permitted.push(GeneralSubtree::IpAddress(CidrSubnet::from_str(range).map_err(|_| anyhow::anyhow!("bad range {range}"))?));
    }
    params.name_constraints = Some(NameConstraints { permitted_subtrees: permitted, excluded_subtrees: vec![] });
    let cert = params.self_signed(&key).context("signing the authority")?;
    Ok((cert.pem(), key.serialize_pem()))
}

/// Replaces whatever authority there is (Caddy's own, unlimited, or an older one of ours) with a
/// new limited one: the old files are kept aside, and the certificates Caddy issued under them are
/// removed so it issues new ones at its next start. Devices that trusted the old one trust this one
/// through the trust page again; the apps take it from the card by themselves.
pub fn renew(state: &Path, network_name: &str, extra: &[String]) -> Result<()> {
    crate::harden::verify_no_symlinks_under(state, &DIR_STEPS)?;
    crate::harden::verify_no_symlinks_under(state, &CERTS_STEPS)?;
    let dir = dir(state);
    if dir.symlink_metadata().is_ok() {
        let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let aside = state.join(format!("caddy/old-authority-{stamp}"));
        std::fs::rename(&dir, &aside).with_context(|| format!("keeping the old authority in {}", aside.display()))?;
    }
    let certs_dir = state.join("caddy/data/caddy/certificates/local");
    if certs_dir.symlink_metadata().is_ok_and(|m| m.is_dir()) {
        let _ = std::fs::remove_dir_all(certs_dir);
    }
    ensure(state, network_name, extra)?;
    Ok(())
}

/// Before Caddy's first start with a local site: our limited authority, if there's none yet.
/// Returns whether it made one.
pub fn ensure(state: &Path, network_name: &str, extra: &[String]) -> Result<bool> {
    crate::harden::verify_no_symlinks_under(state, &DIR_STEPS)?;
    let dir = dir(state);
    if dir.join("root.crt").symlink_metadata().is_ok() || dir.join("root.key").symlink_metadata().is_ok() {
        return Ok(false);
    }
    std::fs::create_dir_all(&dir)?;
    crate::harden::verify_no_symlinks_under(state, &DIR_STEPS)?;
    let (cert, key) = make(network_name, extra)?;
    use std::os::unix::fs::OpenOptionsExt;
    let write = |name: &str, text: &str, mode: u32| -> Result<()> {
        let mut f = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .custom_flags(libc::O_NOFOLLOW)
            .mode(mode)
            .open(dir.join(name))?;
        std::io::Write::write_all(&mut f, text.as_bytes())?;
        Ok(())
    };
    write("root.key", &key, 0o600)?;
    write("root.crt", &cert, 0o644)?;
    let names: Vec<String> = extra.iter().filter(|n| !covers(n, &[])).cloned().collect();
    let cf = constraints_file(state);
    if let Some(parent) = cf.parent() {
        std::fs::create_dir_all(parent)?;
    }
    std::fs::write(&cf, names.join("\n") + "\n")?;
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn covers_local_names_only() {
        let extra = vec!["nube.casa".to_string()];
        assert!(covers("cloud.local", &extra));
        assert!(covers("tpcloud.local", &extra));
        assert!(covers("nas.home.arpa", &extra));
        assert!(covers("nube.casa", &extra));
        assert!(covers("fotos.nube.casa", &extra));
        assert!(!covers("casa", &extra));
        assert!(!covers("cloud.example.com", &extra));
        assert!(!covers("evil-local", &extra));
    }

    #[test]
    fn makes_a_root_once() {
        let state = std::env::temp_dir().join(format!("tpcloud-ca-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&state);
        assert!(ensure(&state, "Casa", &["cloud.local".into(), "nube.casa".into()]).unwrap());
        let pem = std::fs::read_to_string(dir(&state).join("root.crt")).unwrap();
        assert!(pem.starts_with("-----BEGIN CERTIFICATE-----"));
        assert!(std::fs::read_to_string(dir(&state).join("root.key")).unwrap().contains("PRIVATE KEY"));
        assert_eq!(constrained_names(&state), Some(vec!["nube.casa".to_string()]));
        // A second start leaves it as it is.
        assert!(!ensure(&state, "Casa", &[]).unwrap());
        assert_eq!(std::fs::read_to_string(dir(&state).join("root.crt")).unwrap(), pem);
        // Renewing makes a new one and keeps the old aside.
        renew(&state, "Casa", &["cloud.local".into()]).unwrap();
        assert_ne!(std::fs::read_to_string(dir(&state).join("root.crt")).unwrap(), pem);
        assert_eq!(constrained_names(&state), Some(vec![]));
        assert!(std::fs::read_dir(state.join("caddy")).unwrap().flatten().any(|e| e.file_name().to_string_lossy().starts_with("old-authority-")));
        let _ = std::fs::remove_dir_all(&state);
    }

    /// Writes a root into $TPCLOUD_TEST_STATE for trying it with a real Caddy and curl.
    #[test]
    #[ignore]
    fn write_root_for_caddy() {
        let state = std::path::PathBuf::from(std::env::var("TPCLOUD_TEST_STATE").unwrap());
        assert!(ensure(&state, "Casa", &["cloud.local".into(), "nube.casa".into()]).unwrap());
    }
}
