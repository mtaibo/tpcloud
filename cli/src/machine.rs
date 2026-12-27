//! What a computer says about itself: how it's doing (the same as the dotfiles' `status`), who's
//! using it and which mode it's in. Read by the agent (client/machines.rs) and, for the server
//! itself, by its supervisor (control.rs). On Linux everything comes from /proc and /sys, with no
//! root; on a Mac, from machine/mac.rs. What isn't there is left out.

// The Linux half still builds on a Mac, so its tests run there too.
#![cfg_attr(target_os = "macos", allow(dead_code))]

use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

#[cfg(target_os = "macos")]
pub mod mac;
#[cfg(target_os = "macos")]
use mac as system;

/// What each system answers in its own way.
#[cfg(not(target_os = "macos"))]
mod system {
    use super::*;
    pub(super) use super::{battery, cpu_temp, gpu, in_use, kind, processes};

    pub fn os() -> String {
        os_name(&read("/etc/os-release"))
    }

    pub fn booted() -> Option<u64> {
        read("/proc/stat").lines().find_map(|l| l.strip_prefix("btime ")).and_then(|t| t.trim().parse().ok())
    }

    pub fn cpu() -> (String, usize) {
        let cpuinfo = read("/proc/cpuinfo");
        (cpu_name(&cpuinfo), cpuinfo.lines().filter(|l| l.starts_with("processor")).count())
    }

    pub fn load1() -> Option<f64> {
        read("/proc/loadavg").split(' ').next().and_then(|l| l.parse().ok())
    }

    pub fn ticks() -> (u64, u64) {
        cpu_ticks(read("/proc/stat").lines().next().unwrap_or(""))
    }

    pub fn memory() -> Value {
        super::memory(&read("/proc/meminfo"))
    }

    pub fn network() -> (String, u64, u64) {
        let interface = default_interface(&read("/proc/net/route"));
        let (down, up) = interface_bytes(&read("/proc/net/dev"), &interface);
        (interface, down, up)
    }

    /// Where each disk is mounted, what's used and how much there is.
    pub fn disks() -> Vec<(String, u64, u64)> {
        mounts(&read("/proc/self/mounts")).into_iter().filter_map(|(_, mount)| space(&mount).map(|(used, total)| (mount, used, total))).collect()
    }
}

/// Written by whatever changes the mode (a boot script, a command): `local`, or `remote` and who
/// it's for (`remote ana`). Its date is since when. With no file, the machine has no modes.
pub const MODE_FILE: &str = "/run/tpcloud-machine/mode";

fn read(path: impl AsRef<Path>) -> String {
    std::fs::read(path).map(|b| String::from_utf8_lossy(&b).trim_matches(['\0', '\n', ' ']).to_string()).unwrap_or_default()
}

fn dir(path: &str) -> Vec<PathBuf> {
    let mut list: Vec<PathBuf> = std::fs::read_dir(path).into_iter().flatten().flatten().map(|e| e.path()).collect();
    list.sort();
    list
}

/// A program's output, or nothing if it fails or takes too long (a stuck driver can't stop the agent).
fn output(program: &Path, args: &[&str], timeout: Duration) -> Option<String> {
    let mut child = Command::new(program).args(args).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().ok()?;
    // Read while it runs: one that says a lot would wait forever for someone to listen.
    let mut out = child.stdout.take()?;
    let reader = std::thread::spawn(move || {
        let mut text = Vec::new();
        std::io::Read::read_to_end(&mut out, &mut text).map(|_| String::from_utf8_lossy(&text).into_owned())
    });
    let started = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) if status.success() => break,
            Ok(None) if started.elapsed() < timeout => std::thread::sleep(Duration::from_millis(20)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
    reader.join().ok()?.ok()
}

/// The counters that only mean something against the ones before.
struct Counters {
    at: Instant,
    busy: u64,
    total: u64,
    net: (String, u64, u64),
    /// CPU time of each process, by its number.
    processes: HashMap<u32, u64>,
}

pub struct Sampler {
    before: Option<Counters>,
}

/// Longer ago than this, a rate would be an average of the past instead of what's going on.
const STALE: Duration = Duration::from_secs(60);

struct Process {
    name: String,
    ticks: u64,
    memory: u64,
}

impl Sampler {
    pub const fn new() -> Sampler {
        Sampler { before: None }
    }

    pub fn sample(&mut self) -> Value {
        if self.before.as_ref().is_none_or(|b| b.at.elapsed() > STALE) {
            self.before = Some(counters(&system::processes()));
            std::thread::sleep(Duration::from_millis(300));
        }
        let processes = system::processes();
        let now = counters(&processes);
        let before = self.before.replace(counters_copy(&now)).expect("set above");
        let secs = now.at.duration_since(before.at).as_secs_f64().max(0.001);
        let total = now.total.saturating_sub(before.total);
        let share = |ticks: u64| if total == 0 { 0.0 } else { (ticks as f64 / total as f64 * 1000.0).round() / 10.0 };
        let rate = |a: u64, b: u64| if now.net.0 == before.net.0 { Some((a.saturating_sub(b) as f64 / secs) as u64) } else { None };

        let (cpu, cores) = system::cpu();
        let battery = system::battery();
        json!({
            "hostname": hostname(),
            "os": system::os(),
            "kind": system::kind(battery.is_some()),
            "version": env!("CARGO_PKG_VERSION"),
            "booted": system::booted(),
            "cpu": {
                "name": cpu,
                "cores": cores,
                "load": share(now.busy.saturating_sub(before.busy)),
                "load1": system::load1(),
                "temp": system::cpu_temp(),
            },
            "gpu": system::gpu(),
            "memory": system::memory(),
            "disks": disks(),
            "network": {
                "interface": now.net.0,
                "ip": address_towards("1.1.1.1:53").unwrap_or_default(),
                "tailscale": address_towards("100.100.100.100:53").filter(|ip| in_tailnet(ip)).unwrap_or_default(),
                "down": rate(now.net.1, before.net.1),
                "up": rate(now.net.2, before.net.2),
            },
            "battery": battery,
            "undervoltage": undervoltage(),
            "processes": top(&processes, &before.processes, share),
            "mode": mode(Path::new(MODE_FILE)),
            "use": system::in_use(),
        })
    }
}

fn counters_copy(c: &Counters) -> Counters {
    Counters { at: c.at, busy: c.busy, total: c.total, net: c.net.clone(), processes: c.processes.clone() }
}

fn counters(processes: &HashMap<u32, Process>) -> Counters {
    let (busy, total) = system::ticks();
    Counters { at: Instant::now(), busy, total, net: system::network(), processes: processes.iter().map(|(pid, p)| (*pid, p.ticks)).collect() }
}

/// `cpu user nice system idle iowait irq softirq steal …` → (busy, total). Guest time is already in user's.
fn cpu_ticks(line: &str) -> (u64, u64) {
    let n: Vec<u64> = line.split_whitespace().skip(1).take(8).filter_map(|v| v.parse().ok()).collect();
    let total: u64 = n.iter().sum();
    let idle = n.get(3).unwrap_or(&0) + n.get(4).unwrap_or(&0);
    (total - idle, total)
}

// ── What it is ──

pub fn hostname() -> String {
    let mut buf = [0u8; 256];
    if unsafe { libc::gethostname(buf.as_mut_ptr() as *mut libc::c_char, buf.len() - 1) } != 0 {
        return String::new();
    }
    let name = String::from_utf8_lossy(&buf[..buf.iter().position(|b| *b == 0).unwrap_or(0)]).into_owned();
    name.split('.').next().unwrap_or("").to_string()
}

fn os_name(release: &str) -> String {
    let name = release.lines().find_map(|l| l.strip_prefix("PRETTY_NAME=")).unwrap_or("Linux").trim_matches('"');
    name.split(" (").next().unwrap_or(name).to_string()
}

fn kind(battery: bool) -> &'static str {
    // The chassis type SMBIOS gives (a Pi has none).
    match read("/sys/class/dmi/id/chassis_type").as_str() {
        "8" | "9" | "10" | "14" | "31" | "32" => "laptop",
        "" if !battery => "server",
        _ if battery => "laptop",
        _ => "computer",
    }
}

fn cpu_name(cpuinfo: &str) -> String {
    let name = cpuinfo.lines().find(|l| l.starts_with("model name")).and_then(|l| l.split_once(':')).map(|(_, n)| n.to_string());
    let name = name.unwrap_or_else(|| read("/proc/device-tree/model"));
    let name = name.replace("(R)", "").replace("(TM)", "");
    let name = name.split(" @").next().unwrap_or("").split(" Rev ").next().unwrap_or("");
    let words: Vec<&str> = name.split_whitespace().filter(|w| *w != "CPU" && *w != "Gen" && !(w.ends_with("th") && w[..w.len() - 2].parse::<u8>().is_ok())).collect();
    words.join(" ")
}

// ── How it's doing ──

/// Celsius from a sensor's file (thousandths).
fn degrees(file: &Path) -> Option<f64> {
    read(file).parse::<f64>().ok().map(|t| (t / 100.0).round() / 10.0).filter(|t| (1.0..150.0).contains(t))
}

fn cpu_temp() -> Option<f64> {
    let sensors = dir("/sys/class/hwmon");
    for wanted in ["coretemp", "k10temp", "zenpower", "cpu_thermal"] {
        if let Some(t) = sensors.iter().filter(|d| read(d.join("name")) == wanted).find_map(|d| degrees(&d.join("temp1_input"))) {
            return Some(t);
        }
    }
    degrees(Path::new("/sys/class/thermal/thermal_zone0/temp"))
}

/// The Pi's own warning that its power supply isn't enough.
fn undervoltage() -> Option<bool> {
    let sensor = dir("/sys/class/hwmon").into_iter().find(|d| read(d.join("name")) == "rpi_volt")?;
    Some(read(sensor.join("in0_lcrit_alarm")) == "1")
}

fn memory(meminfo: &str) -> Value {
    let field = |name: &str| meminfo.lines().find_map(|l| l.strip_prefix(name)?.strip_prefix(':')?.split_whitespace().next()?.parse::<u64>().ok()).unwrap_or(0) * 1024;
    let total = field("MemTotal");
    json!({ "used": total.saturating_sub(field("MemAvailable")), "total": total })
}

fn gpu() -> Option<Value> {
    // A laptop's card that's asleep stays asleep: asking would wake it.
    let cards: Vec<PathBuf> = dir("/sys/bus/pci/drivers/nvidia").into_iter().filter(|p| p.join("power/runtime_status").exists()).collect();
    if !cards.is_empty() && cards.iter().all(|c| read(c.join("power/runtime_status")) == "suspended") {
        return None;
    }
    let smi = ["/run/current-system/sw/bin/nvidia-smi", "/usr/bin/nvidia-smi"].iter().map(Path::new).find(|p| p.exists())?;
    let out = output(smi, &["--query-gpu=name,utilization.gpu,temperature.gpu,power.draw,memory.used,memory.total", "--format=csv,noheader,nounits"], Duration::from_secs(4))?;
    parse_gpu(out.lines().next()?)
}

fn parse_gpu(line: &str) -> Option<Value> {
    let f: Vec<&str> = line.split(',').map(str::trim).collect();
    let number = |i: usize| f.get(i).and_then(|v| v.parse::<f64>().ok());
    let bytes = |i: usize| number(i).map(|mib| (mib * 1048576.0) as u64);
    let name = f.first().filter(|n| !n.is_empty())?.replace("NVIDIA ", "").replace("GeForce ", "");
    Some(json!({ "name": name, "load": number(1), "temp": number(2), "watts": number(3), "used": bytes(4), "total": bytes(5) }))
}

fn battery() -> Option<Value> {
    let b = dir("/sys/class/power_supply").into_iter().find(|d| read(d.join("type")) == "Battery" && read(d.join("scope")) != "Device")?;
    let level = read(b.join("capacity")).parse::<u64>().ok()?;
    Some(json!({ "level": level, "charging": read(b.join("status")) != "Discharging" }))
}

/// The disks mounted here, each once (at its shortest path), without the boot partitions.
fn mounts(table: &str) -> Vec<(String, String)> {
    let mut list: Vec<(String, String)> = table
        .lines()
        .filter_map(|l| {
            let f: Vec<&str> = l.split(' ').collect();
            let (device, mount, fs) = (*f.first()?, *f.get(1)?, *f.get(2)?);
            let boot = ["/boot", "/efi"].iter().any(|b| mount == *b || mount.starts_with(&format!("{b}/")));
            (device.starts_with("/dev/") && !boot && fs != "squashfs").then(|| (device.to_string(), mount.replace("\\040", " ")))
        })
        .collect();
    list.sort_by_key(|(_, mount)| mount.len());
    let mut seen = std::collections::HashSet::new();
    list.retain(|(device, _)| seen.insert(device.clone()));
    list
}

/// What's used of the disk a path is in, and how much there is.
fn space(path: &str) -> Option<(u64, u64)> {
    let path = std::ffi::CString::new(path).ok()?;
    let mut st: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(path.as_ptr(), &mut st) } != 0 {
        return None;
    }
    #[allow(clippy::unnecessary_cast)] // their types change from one system to another
    let (block, blocks, free, avail) = (st.f_frsize as u64, st.f_blocks as u64, st.f_bfree as u64, st.f_bavail as u64);
    let used = blocks.saturating_sub(free) * block;
    // As `df`: what's kept for root counts as neither.
    Some((used, used + avail * block))
}

fn disks() -> Vec<Value> {
    system::disks()
        .into_iter()
        .filter(|(_, _, total)| *total > 0)
        .map(|(mount, used, total)| json!({ "name": mount.rsplit('/').next().unwrap_or(""), "mount": mount, "used": used, "total": total }))
        .take(30)
        .collect()
}

fn default_interface(route: &str) -> String {
    route
        .lines()
        .skip(1)
        .map(|l| l.split_whitespace().collect::<Vec<_>>())
        .filter(|f| f.len() > 7 && f[1] == "00000000" && f[7] == "00000000")
        .min_by_key(|f| f[6].parse::<u32>().unwrap_or(u32::MAX))
        .map(|f| f[0].to_string())
        .unwrap_or_default()
}

fn interface_bytes(dev: &str, interface: &str) -> (u64, u64) {
    let Some(rest) = dev.lines().find_map(|l| l.trim_start().strip_prefix(interface)?.strip_prefix(':')).filter(|_| !interface.is_empty()) else { return (0, 0) };
    let n: Vec<u64> = rest.split_whitespace().filter_map(|v| v.parse().ok()).collect();
    (*n.first().unwrap_or(&0), *n.get(8).unwrap_or(&0))
}

/// The address this machine would use to reach another: choosing a route sends nothing.
fn address_towards(target: &str) -> Option<String> {
    let socket = std::net::UdpSocket::bind("0.0.0.0:0").ok()?;
    socket.connect(target).ok()?;
    Some(socket.local_addr().ok()?.ip().to_string())
}

fn in_tailnet(ip: &str) -> bool {
    ip.parse::<std::net::Ipv4Addr>().is_ok_and(|ip| ip.octets()[0] == 100 && (64..128).contains(&ip.octets()[1]))
}

// ── Its processes ──

/// `1234 (some name) S …` → its name and the CPU time it has used.
fn parse_stat(stat: &str) -> Option<(String, u64)> {
    let (open, close) = (stat.find('(')?, stat.rfind(')')?);
    let f: Vec<&str> = stat[close + 1..].split_whitespace().collect();
    Some((stat[open + 1..close].to_string(), f.get(11)?.parse::<u64>().ok()? + f.get(12)?.parse::<u64>().ok()?))
}

/// Nix wraps programs as `.name-wrapped`, often cut to 15 characters.
fn plain_name(name: &str) -> String {
    let Some(inner) = name.strip_prefix('.') else { return name.to_string() };
    match inner.rfind('-') {
        Some(i) if i > 0 && ("wrapped".starts_with(&inner[i + 1..]) || "unwrapped".starts_with(&inner[i + 1..])) => inner[..i].to_string(),
        _ => inner.to_string(),
    }
}

fn processes() -> HashMap<u32, Process> {
    let page = unsafe { libc::sysconf(libc::_SC_PAGESIZE) }.max(0) as u64;
    std::fs::read_dir("/proc")
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|e| {
            let pid: u32 = e.file_name().to_str()?.parse().ok()?;
            let (name, ticks) = parse_stat(&read(e.path().join("stat")))?;
            // Its own memory: what's resident minus what it shares.
            let statm: Vec<u64> = read(e.path().join("statm")).split(' ').filter_map(|v| v.parse().ok()).collect();
            let memory = statm.get(1)?.saturating_sub(*statm.get(2)?) * page;
            Some((pid, Process { name: plain_name(&name), ticks, memory }))
        })
        .collect()
}

/// The ones using most CPU and most memory, those with the same name together.
fn top(now: &HashMap<u32, Process>, before: &HashMap<u32, u64>, share: impl Fn(u64) -> f64) -> Vec<Value> {
    let mut groups: HashMap<&str, (u64, u64, u64)> = HashMap::new();
    for (pid, p) in now {
        let g = groups.entry(&p.name).or_default();
        g.0 += 1;
        g.1 += before.get(pid).map_or(0, |b| p.ticks.saturating_sub(*b));
        g.2 += p.memory;
    }
    let mut list: Vec<_> = groups.into_iter().filter(|(_, g)| g.2 > 0).collect();
    list.sort_by(|a, b| b.1 .1.cmp(&a.1 .1).then(b.1 .2.cmp(&a.1 .2)).then(a.0.cmp(b.0)));
    let mut picked: Vec<_> = list.iter().take(5).cloned().collect();
    list.sort_by(|a, b| b.1 .2.cmp(&a.1 .2).then(a.0.cmp(b.0)));
    for one in list.into_iter().take(5) {
        if !picked.iter().any(|p| p.0 == one.0) {
            picked.push(one);
        }
    }
    picked.into_iter().map(|(name, g)| json!({ "name": name, "count": g.0, "cpu": share(g.1), "memory": g.2 })).collect()
}

// ── Who's using it, and how ──

fn mode(file: &Path) -> Option<Value> {
    let text = std::fs::read_to_string(file).ok()?;
    let mut words = text.split_whitespace();
    let name = words.next().filter(|n| ["local", "remote"].contains(n))?;
    let since = std::fs::metadata(file).ok()?.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_secs();
    Some(json!({ "name": name, "user": words.next().unwrap_or(""), "since": since }))
}

fn in_use() -> Value {
    let sessions: Vec<String> = dir("/run/systemd/sessions").iter().filter(|p| p.extension().is_none()).map(read).collect();
    let (screen, login_screen) = at_the_screen(&sessions);
    let tcp = [read("/proc/net/tcp"), read("/proc/net/tcp6")];
    let udp = [read("/proc/net/udp"), read("/proc/net/udp6")];
    json!({
        "screen": screen,
        "login_screen": login_screen,
        "ssh": tcp.iter().flat_map(|t| connected_to(t, 22)).take(50).collect::<Vec<_>>(),
        // Sunshine opens its video port only while someone is streaming.
        "streaming": udp.iter().any(|t| listens(t, 47998)),
    })
}

/// (Who's logged in at the screen, whether it's at the login screen), from systemd's sessions.
fn at_the_screen(sessions: &[String]) -> (String, bool) {
    let field = |s: &str, k: &str| s.lines().find_map(|l| l.strip_prefix(k)?.strip_prefix('=').map(str::to_string)).unwrap_or_default();
    let here: Vec<&String> = sessions.iter().filter(|s| !field(s, "SEAT").is_empty() && field(s, "STATE") != "closing").collect();
    let user = here.iter().filter(|s| field(s, "CLASS").starts_with("user")).max_by_key(|s| field(s, "ACTIVE") == "1").map(|s| field(s, "USER")).unwrap_or_default();
    let greeter = user.is_empty() && here.iter().any(|s| field(s, "CLASS") == "greeter");
    (user, greeter)
}

/// The rows of /proc/net/{tcp,udp}: (local port, remote address, state).
fn sockets(table: &str) -> impl Iterator<Item = (u16, &str, &str)> {
    table.lines().skip(1).filter_map(|l| {
        let mut f = l.split_whitespace().skip(1);
        let (local, remote, state) = (f.next()?, f.next()?, f.next()?);
        Some((u16::from_str_radix(local.rsplit_once(':')?.1, 16).ok()?, remote.rsplit_once(':')?.0, state))
    })
}

fn listens(table: &str, port: u16) -> bool {
    sockets(table).any(|(p, _, _)| p == port)
}

/// Where the connections open to a port here come from.
fn connected_to(table: &str, port: u16) -> Vec<String> {
    sockets(table).filter(|(p, _, state)| *p == port && *state == "01").filter_map(|(_, remote, _)| hex_address(remote)).collect()
}

/// An address as the kernel writes it: 32-bit words in this machine's byte order.
fn hex_address(hex: &str) -> Option<String> {
    let words: Vec<[u8; 4]> = (0..hex.len() / 8).map(|i| u32::from_str_radix(hex.get(i * 8..i * 8 + 8)?, 16).ok().map(u32::to_ne_bytes)).collect::<Option<_>>()?;
    match words.as_slice() {
        [v4] => Some(std::net::Ipv4Addr::from(*v4).to_string()),
        [_, _, _, _] => {
            let ip = std::net::Ipv6Addr::from(<[u8; 16]>::try_from(words.concat()).ok()?);
            Some(ip.to_ipv4_mapped().map_or_else(|| ip.to_string(), |v4| v4.to_string()))
        }
        _ => None,
    }
}

/// Seconds since 1970.
pub fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn cpu_time_leaves_idle_and_waiting_out() {
        assert_eq!(cpu_ticks("cpu  10 0 5 80 5 0 0 0 7 0"), (15, 100));
        assert_eq!(cpu_ticks(""), (0, 0));
    }

    #[test]
    fn names() {
        assert_eq!(cpu_name("model name\t: 12th Gen Intel(R) Core(TM) i5-12400F @ 2.50GHz\n"), "Intel Core i5-12400F");
        assert_eq!(os_name("NAME=NixOS\nPRETTY_NAME=\"NixOS 25.11 (Xantusia)\"\n"), "NixOS 25.11");
        assert_eq!(plain_name(".tailscaled-wra"), "tailscaled");
        assert_eq!(plain_name(".kitty-wrapped"), "kitty");
        assert_eq!(plain_name("web-content"), "web-content");
        assert_eq!(parse_stat("12 (a (b) c) S 1 1 1 0 -1 0 0 0 0 0 7 3 0 0"), Some(("a (b) c".into(), 10)));
    }

    #[test]
    fn memory_and_gpu() {
        assert_eq!(memory("MemTotal:  100 kB\nMemFree: 1 kB\nMemAvailable:   40 kB\n"), json!({ "used": 60 * 1024, "total": 100 * 1024 }));
        let g = parse_gpu("NVIDIA GeForce RTX 4070, 3, 41, [N/A], 1024, 12288").unwrap();
        assert_eq!((g["name"].as_str(), g["temp"].as_f64(), g["watts"].is_null(), g["used"].as_u64()), (Some("RTX 4070"), Some(41.0), true, Some(1 << 30)));
        assert!(parse_gpu("").is_none());
    }

    #[test]
    fn each_disk_once_without_the_boot_partition() {
        let table = "/dev/sda2 /nix/store ext4 ro 0 0\n/dev/sda2 / ext4 rw 0 0\n/dev/sda1 /boot vfat rw 0 0\n/dev/sdb1 /mnt/my\\040disk ext4 rw 0 0\ntmpfs /run tmpfs rw 0 0\n";
        assert_eq!(mounts(table), vec![("/dev/sda2".to_string(), "/".to_string()), ("/dev/sdb1".to_string(), "/mnt/my disk".to_string())]);
    }

    #[test]
    fn the_network_in_use() {
        let route = "Iface Destination Gateway Flags RefCnt Use Metric Mask\nwlan0 00000000 0101A8C0 0003 0 0 600 00000000\neth0 00000000 0101A8C0 0003 0 0 100 00000000\neth0 0001A8C0 00000000 0001 0 0 100 00FFFFFF\n";
        assert_eq!(default_interface(route), "eth0");
        let dev = "Inter-|\n face |\n  eth0: 100 1 0 0 0 0 0 0 200 1 0 0 0 0 0 0\n";
        assert_eq!(interface_bytes(dev, "eth0"), (100, 200));
        assert_eq!(interface_bytes(dev, ""), (0, 0));
        assert!(in_tailnet("100.72.1.1") && !in_tailnet("192.168.1.2") && !in_tailnet("100.200.1.1"));
    }

    #[test]
    #[cfg(target_endian = "little")]
    fn open_ssh_connections() {
        let tcp = "  sl  local_address rem_address   st\n   0: 00000000:0016 00000000:0000 0A x\n   1: F5A84864:0016 01026864:C350 01 x\n   2: 0100007F:1F90 0100007F:C350 01 x\n";
        assert_eq!(connected_to(tcp, 22), vec!["100.104.2.1"]);
        assert_eq!(hex_address("0000000000000000FFFF00000901A8C0").as_deref(), Some("192.168.1.9"));
        assert_eq!(hex_address("xyz"), None);
        assert!(listens(tcp, 8080) && !listens(tcp, 47998));
    }

    #[test]
    fn who_is_at_the_screen() {
        let s = |t: &str| t.replace(' ', "\n");
        let ana = s("USER=ana ACTIVE=1 STATE=active CLASS=user SEAT=seat0");
        let ssh = s("USER=bob ACTIVE=1 STATE=active CLASS=user REMOTE=1");
        let greeter = s("USER=sddm ACTIVE=1 STATE=active CLASS=greeter SEAT=seat0");
        assert_eq!(at_the_screen(&[ssh.clone(), ana]), ("ana".into(), false));
        assert_eq!(at_the_screen(&[ssh.clone(), greeter]), (String::new(), true));
        assert_eq!(at_the_screen(&[ssh]), (String::new(), false));
    }

    #[test]
    fn the_mode_file() {
        let file = std::env::temp_dir().join(format!("tpcloud-mode-{}", std::process::id()));
        assert!(mode(&file).is_none());
        std::fs::write(&file, "remote ana\n").unwrap();
        let m = mode(&file).unwrap();
        assert_eq!((m["name"].as_str(), m["user"].as_str()), (Some("remote"), Some("ana")));
        assert!(m["since"].as_u64().unwrap() + 60 > now());
        std::fs::write(&file, "local").unwrap();
        assert_eq!(mode(&file).unwrap()["name"], "local");
        std::fs::write(&file, "party").unwrap();
        assert!(mode(&file).is_none());
        std::fs::remove_file(&file).unwrap();
    }

    #[test]
    #[cfg(target_os = "linux")]
    fn measures_this_machine() {
        let mut s = Sampler::new();
        let v = s.sample();
        assert!(v["memory"]["total"].as_u64().unwrap() > 0, "{v}");
        assert!(v["cpu"]["load"].as_f64().is_some_and(|l| (0.0..=100.0).contains(&l)), "{v}");
        assert!(!v["processes"].as_array().unwrap().is_empty());
    }
}
