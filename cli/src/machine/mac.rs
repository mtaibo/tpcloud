//! What a Mac says about itself. The same answers as Linux's `system` in machine.rs, from the kernel's
//! own calls and the tools macOS brings. Other people's processes can only be measured by root.

use super::{output, Process};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::ffi::{c_void, CStr, CString};
use std::mem::{size_of, zeroed};
use std::path::Path;
use std::time::Duration;

/// CPU time is counted in nanoseconds here: the kernel's own ticks are hundredths of a second.
const TICK: u64 = 10_000_000;
const QUICK: Duration = Duration::from_secs(4);

fn tool(program: &str, args: &[&str]) -> String {
    output(Path::new(program), args, QUICK).unwrap_or_default()
}

fn sysctl<T: Copy>(name: &str) -> Option<T> {
    let name = CString::new(name).ok()?;
    let mut value: T = unsafe { zeroed() };
    let mut size = size_of::<T>();
    let ok = unsafe { libc::sysctlbyname(name.as_ptr(), (&mut value as *mut T).cast(), &mut size, std::ptr::null_mut(), 0) } == 0;
    (ok && size == size_of::<T>()).then_some(value)
}

fn sysctl_text(name: &str) -> String {
    let Ok(name) = CString::new(name) else { return String::new() };
    let mut buf = [0u8; 256];
    let mut size = buf.len() - 1;
    if unsafe { libc::sysctlbyname(name.as_ptr(), buf.as_mut_ptr().cast(), &mut size, std::ptr::null_mut(), 0) } != 0 {
        return String::new();
    }
    CStr::from_bytes_until_nul(&buf).map(|s| s.to_string_lossy().trim().to_string()).unwrap_or_default()
}

// ── What it is ──

pub fn os() -> String {
    format!("macOS {}", sysctl_text("kern.osproductversion")).trim().to_string()
}

pub fn kind(battery: bool) -> &'static str {
    if battery { "laptop" } else { "computer" }
}

pub fn booted() -> Option<u64> {
    sysctl::<libc::timeval>("kern.boottime").map(|t| t.tv_sec as u64)
}

pub fn cpu() -> (String, usize) {
    (super::cpu_name(&format!("model name: {}", sysctl_text("machdep.cpu.brand_string"))), sysctl::<i32>("hw.logicalcpu").unwrap_or(0).max(0) as usize)
}

/// Whether the whole computer is going down, not only the agent.
pub fn shutting_down() -> bool {
    sysctl::<i32>("kern.willshutdown").is_some_and(|v| v != 0)
}

// ── How it's doing ──

pub fn load1() -> Option<f64> {
    let mut load = [0f64; 1];
    (unsafe { libc::getloadavg(load.as_mut_ptr(), 1) } == 1).then(|| (load[0] * 100.0).round() / 100.0)
}

/// One port for as long as the program runs: every call to `mach_host_self` would keep another.
fn host() -> libc::mach_port_t {
    static HOST: std::sync::OnceLock<libc::mach_port_t> = std::sync::OnceLock::new();
    #[allow(deprecated)] // the crate that replaces it isn't worth one call
    *HOST.get_or_init(|| unsafe { libc::mach_host_self() })
}

fn statistics<T>(flavor: i32) -> Option<T> {
    let mut value: T = unsafe { zeroed() };
    let mut count = (size_of::<T>() / size_of::<libc::integer_t>()) as libc::mach_msg_type_number_t;
    let ok = unsafe { libc::host_statistics64(host(), flavor, (&mut value as *mut T).cast(), &mut count) } == libc::KERN_SUCCESS;
    ok.then_some(value)
}

/// CPU time of all the cores: (busy, total).
pub fn ticks() -> (u64, u64) {
    let Some(t) = statistics::<libc::host_cpu_load_info>(libc::HOST_CPU_LOAD_INFO) else { return (0, 0) };
    let total: u64 = t.cpu_ticks.iter().map(|t| *t as u64).sum();
    ((total - t.cpu_ticks[libc::CPU_STATE_IDLE as usize] as u64) * TICK, total * TICK)
}

pub fn memory() -> Value {
    let total = sysctl::<u64>("hw.memsize").unwrap_or(0);
    let page = unsafe { libc::sysconf(libc::_SC_PAGESIZE) }.max(0) as u64;
    // What's inactive is given to whoever asks for it, as Linux's MemAvailable counts it.
    let available = statistics::<libc::vm_statistics64>(libc::HOST_VM_INFO64).map_or(0, |v| (v.free_count as u64 + v.inactive_count as u64) * page);
    json!({ "used": total.saturating_sub(available), "total": total })
}

pub fn gpu() -> Option<Value> {
    let text = tool("/usr/sbin/ioreg", &["-r", "-c", "IOAccelerator", "-d", "1", "-w0"]);
    gpu_from(&text, &sysctl_text("machdep.cpu.brand_string"), sysctl::<u64>("hw.memsize"))
}

/// Apple's chips only: their graphics share the computer's memory.
fn gpu_from(ioreg: &str, chip: &str, memory: Option<u64>) -> Option<Value> {
    if !chip.starts_with("Apple") {
        return None;
    }
    let field = |name: &str| ioreg.split(&format!("\"{name}\"=")).nth(1)?.split([',', '}']).next()?.trim().parse::<u64>().ok();
    let load = field("Device Utilization %")?;
    Some(json!({ "name": chip, "load": load, "used": field("In use system memory"), "total": memory }))
}

pub fn battery() -> Option<Value> {
    battery_from(&tool("/usr/bin/pmset", &["-g", "batt"]))
}

fn battery_from(text: &str) -> Option<Value> {
    let line = text.lines().find(|l| l.contains("InternalBattery"))?;
    let level = line.split('%').next()?.rsplit(|c: char| !c.is_ascii_digit()).next()?.parse::<u64>().ok()?;
    Some(json!({ "level": level, "charging": !text.contains("'Battery Power'") }))
}

/// The system's disk (the volume with everyone's files) and the ones plugged in that Finder shows.
pub fn disks() -> Vec<(String, u64, u64)> {
    let mut list: *mut libc::statfs = std::ptr::null_mut();
    let count = unsafe { libc::getmntinfo(&mut list, libc::MNT_NOWAIT) };
    if count <= 0 || list.is_null() {
        return vec![];
    }
    let text = |s: &[libc::c_char]| unsafe { CStr::from_ptr(s.as_ptr()) }.to_string_lossy().into_owned();
    unsafe { std::slice::from_raw_parts(list, count as usize) }
        .iter()
        .filter_map(|m| {
            let mount = text(&m.f_mntonname);
            let system = mount == "/System/Volumes/Data";
            let plugged = mount.starts_with("/Volumes/") && m.f_flags & (libc::MNT_DONTBROWSE as u32) == 0 && text(&m.f_mntfromname).starts_with("/dev/");
            let block = m.f_bsize as u64;
            let used = m.f_blocks.saturating_sub(m.f_bfree) * block;
            (system || plugged).then(|| (if system { "/".to_string() } else { mount }, used, used + m.f_bavail * block))
        })
        .collect()
}

/// The interface in use and what has gone through it: (name, down, up).
pub fn network() -> (String, u64, u64) {
    let route = tool("/sbin/route", &["-n", "get", "default"]);
    let Some(name) = route.lines().find_map(|l| l.trim().strip_prefix("interface: ")) else { return Default::default() };
    let (down, up) = interface_bytes(&tool("/usr/sbin/netstat", &["-ibn", "-I", name]));
    (name.to_string(), down, up)
}

/// `Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll`; a tunnel has no address.
fn interface_bytes(netstat: &str) -> (u64, u64) {
    let Some(line) = netstat.lines().find(|l| l.contains("<Link#")) else { return (0, 0) };
    let f: Vec<&str> = line.split_whitespace().rev().collect();
    let number = |i: usize| f.get(i).and_then(|v| v.parse().ok()).unwrap_or(0);
    (number(4), number(1))
}

// ── Its processes ──

/// What turns the kernel's own units of time into nanoseconds.
#[allow(deprecated)] // the crate that replaces it isn't worth one call
fn timebase() -> (u128, u128) {
    let mut base = libc::mach_timebase_info { numer: 1, denom: 1 };
    unsafe { libc::mach_timebase_info(&mut base) };
    (base.numer.max(1) as u128, base.denom.max(1) as u128)
}

pub(super) fn processes() -> HashMap<u32, Process> {
    let mut pids = vec![0i32; 16384];
    let count = unsafe { libc::proc_listallpids(pids.as_mut_ptr().cast(), (pids.len() * size_of::<i32>()) as i32) };
    pids.truncate(count.max(0) as usize);
    let (numer, denom) = timebase();
    pids.into_iter()
        .filter(|pid| *pid > 0)
        .filter_map(|pid| {
            let mut usage: libc::rusage_info_v0 = unsafe { zeroed() };
            if unsafe { libc::proc_pid_rusage(pid, libc::RUSAGE_INFO_V0, (&mut usage as *mut libc::rusage_info_v0).cast()) } != 0 {
                return None;
            }
            let mut name = [0u8; 128];
            unsafe { libc::proc_name(pid, name.as_mut_ptr().cast(), name.len() as u32 - 1) };
            let name = CStr::from_bytes_until_nul(&name).ok()?.to_string_lossy().into_owned();
            let time = (usage.ri_user_time + usage.ri_system_time) as u128 * numer / denom;
            (!name.is_empty()).then(|| (pid as u32, Process { name: super::plain_name(&name), ticks: time as u64, memory: usage.ri_phys_footprint }))
        })
        .collect()
}

// ── Who's using it ──

pub fn in_use() -> Value {
    let owner = std::fs::metadata("/dev/console").map(|m| std::os::unix::fs::MetadataExt::uid(&m)).unwrap_or(0);
    // People start at 501; at the login screen it's root's or the window server's.
    let screen = if owner >= 501 { user_name(owner) } else { String::new() };
    json!({
        "login_screen": screen.is_empty(),
        "screen": screen,
        "ssh": connected_to(&tool("/usr/sbin/netstat", &["-an", "-p", "tcp"]), 22),
        "streaming": false,
    })
}

fn user_name(uid: u32) -> String {
    let entry = unsafe { libc::getpwuid(uid) };
    if entry.is_null() {
        return String::new();
    }
    unsafe { CStr::from_ptr((*entry).pw_name) }.to_string_lossy().into_owned()
}

/// `tcp4 0 0 100.1.1.1.22 100.2.2.2.50122 ESTABLISHED` → where the connections to a port here come from.
fn connected_to(netstat: &str, port: u16) -> Vec<String> {
    let port = format!(".{port}");
    netstat
        .lines()
        .filter_map(|l| {
            let f: Vec<&str> = l.split_whitespace().collect();
            (f.len() >= 6 && f[0].starts_with("tcp") && f[3].ends_with(&port) && f[5] == "ESTABLISHED").then(|| f[4].rsplit_once('.').map(|(ip, _)| ip.to_string()))?
        })
        .take(50)
        .collect()
}

// ── Temperature ──

/// What the chip that watches over the Mac (the SMC) is asked and answers, always this shape.
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct Smc {
    key: u32,
    version: [u8; 6],
    limits: [u32; 4],
    size: u32,
    kind: u32,
    attributes: [u8; 4],
    result: u8,
    status: u8,
    command: u8,
    index: u32,
    bytes: [u8; 32],
}

#[link(name = "IOKit", kind = "framework")]
extern "C" {
    fn IOServiceMatching(name: *const libc::c_char) -> *mut c_void;
    fn IOServiceGetMatchingService(port: libc::mach_port_t, matching: *mut c_void) -> libc::mach_port_t;
    fn IOServiceOpen(service: libc::mach_port_t, task: libc::mach_port_t, kind: u32, connection: *mut libc::mach_port_t) -> i32;
    fn IOObjectRelease(object: libc::mach_port_t) -> i32;
    fn IOConnectCallStructMethod(connection: libc::mach_port_t, selector: u32, input: *const c_void, size: usize, output: *mut c_void, output_size: *mut usize) -> i32;
}

const READ: u8 = 5;
const KEY_AT: u8 = 8;
const DESCRIBE: u8 = 9;

const fn code(name: &[u8; 4]) -> u32 {
    u32::from_be_bytes(*name)
}

struct Sensors {
    connection: libc::mach_port_t,
    /// The ones of the CPU's cores, as (key, size, type).
    cores: Vec<(u32, u32, u32)>,
}

impl Sensors {
    /// Opened once, and kept while the program runs.
    fn open() -> Option<Sensors> {
        let mut sensors = Sensors { connection: 0, cores: vec![] };
        unsafe {
            let service = IOServiceGetMatchingService(0, IOServiceMatching(c"AppleSMC".as_ptr()));
            if service == 0 {
                return None;
            }
            #[allow(deprecated)]
            let opened = IOServiceOpen(service, libc::mach_task_self(), 0, &mut sensors.connection);
            IOObjectRelease(service);
            if opened != 0 {
                return None;
            }
        }
        let count = u32::from_be_bytes(sensors.read(code(b"#KEY"), 4)?[..4].try_into().ok()?);
        sensors.cores = (0..count.min(10_000))
            .filter_map(|index| sensors.call(Smc { command: KEY_AT, index, ..Smc::default() }))
            .filter(|found| is_core(&found.key.to_be_bytes()))
            .filter_map(|found| sensors.call(Smc { key: found.key, command: DESCRIBE, ..Smc::default() }).map(|d| (found.key, d.size, d.kind)))
            .collect();
        Some(sensors)
    }

    fn call(&self, input: Smc) -> Option<Smc> {
        let (mut output, mut size) = (Smc::default(), size_of::<Smc>());
        let done = unsafe { IOConnectCallStructMethod(self.connection, 2, (&input as *const Smc).cast(), size, (&mut output as *mut Smc).cast(), &mut size) };
        (done == 0 && output.result == 0).then(|| Smc { key: if output.key == 0 { input.key } else { output.key }, ..output })
    }

    fn read(&self, key: u32, size: u32) -> Option<[u8; 32]> {
        self.call(Smc { key, size, command: READ, ..Smc::default() }).map(|r| r.bytes)
    }
}

/// Apple's chips have a few in each core, performance (`Tp`) and efficiency (`Te`); Intel's, `TC0D` and the like.
fn is_core(key: &[u8; 4]) -> bool {
    if cfg!(target_arch = "aarch64") { matches!(&key[..2], b"Tp" | b"Te") } else { matches!(key, b"TC0D" | b"TC0E" | b"TC0F" | b"TC0P") }
}

fn degrees(kind: u32, bytes: &[u8; 32]) -> Option<f64> {
    let value = if kind == code(b"flt ") {
        f32::from_ne_bytes(bytes[..4].try_into().ok()?) as f64
    } else if kind == code(b"sp78") {
        i16::from_be_bytes([bytes[0], bytes[1]]) as f64 / 256.0
    } else {
        return None;
    };
    // A core that's asleep reads nothing, or something impossible.
    (10.0..=120.0).contains(&value).then_some(value)
}

/// The average of the cores.
pub fn cpu_temp() -> Option<f64> {
    static SENSORS: std::sync::OnceLock<Option<Sensors>> = std::sync::OnceLock::new();
    let sensors = SENSORS.get_or_init(Sensors::open).as_ref()?;
    let found: Vec<f64> = sensors.cores.iter().filter_map(|(key, size, kind)| degrees(*kind, &sensors.read(*key, *size)?)).collect();
    (!found.is_empty()).then(|| (found.iter().sum::<f64>() / found.len() as f64 * 10.0).round() / 10.0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_the_tools_say() {
        let b = battery_from("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=36372579)\t32%; discharging; 3:40 remaining present: true\n").unwrap();
        assert_eq!((b["level"].as_u64(), b["charging"].as_bool()), (Some(32), Some(false)));
        let b = battery_from("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true\n").unwrap();
        assert_eq!((b["level"].as_u64(), b["charging"].as_bool()), (Some(100), Some(true)));
        assert!(battery_from("Now drawing from 'AC Power'\n").is_none());

        let net = "Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll\nen0 1500 <Link#11> 02:00:00:00:00:00 14 0 166 21 0 109 0\nen0 1500 192.168.1 192.168.1.2 14 - 166 21 - 109 -\n";
        assert_eq!(interface_bytes(net), (166, 109));
        assert_eq!(interface_bytes("utun4 1280 <Link#20> 5 0 70 6 0 80 0\n"), (70, 80));
        assert_eq!(interface_bytes(""), (0, 0));
    }

    #[test]
    fn open_ssh_connections() {
        let tcp = "Proto Recv-Q Send-Q  Local Address  Foreign Address  (state)\ntcp4 0 0 100.1.1.1.22 100.2.2.2.50122 ESTABLISHED\ntcp4 0 0 100.1.1.1.50000 100.2.2.2.22 ESTABLISHED\ntcp4 0 0 *.22 *.* LISTEN\n";
        assert_eq!(connected_to(tcp, 22), ["100.2.2.2"]);
    }

    #[test]
    fn graphics_and_temperature() {
        let ioreg = r#""PerformanceStatistics" = {"Alloc system memory"=9,"Device Utilization %"=11,"In use system memory"=514}"#;
        let g = gpu_from(ioreg, "Apple M4", Some(1000)).unwrap();
        assert_eq!((g["load"].as_u64(), g["used"].as_u64()), (Some(11), Some(514)));
        assert!(gpu_from(ioreg, "Intel Core i5", None).is_none());
        let mut bytes = [0u8; 32];
        bytes[..4].copy_from_slice(&51.5f32.to_ne_bytes());
        assert_eq!(degrees(code(b"flt "), &bytes), Some(51.5));
        assert_eq!(degrees(code(b"flt "), &[0; 32]), None);
        assert_eq!(degrees(code(b"ui8 "), &bytes), None);
        assert_eq!(size_of::<Smc>(), 80);
    }

    #[test]
    fn measures_this_mac() {
        let v = super::super::Sampler::new().sample();
        assert!(v["memory"]["total"].as_u64().unwrap() > 0, "{v}");
        assert!(v["cpu"]["load"].as_f64().is_some_and(|l| (0.0..=100.0).contains(&l)), "{v}");
        assert!(v["disks"].as_array().unwrap().iter().any(|d| d["mount"] == "/"), "{v}");
        assert!(!v["processes"].as_array().unwrap().is_empty());
        println!("{}", serde_json::to_string_pretty(&v).unwrap());
    }
}
