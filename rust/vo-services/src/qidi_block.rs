//! `vo-services qidi-block`: keeps the printer from reaching QIDI and the third-party services QIDI's software uses,
//! all the time. Run as root by vo-qidi-block.service.
//!
//! QIDI's kernel has no packet filter (no netfilter, BPF, network namespaces, or policy routing), so nothing can block
//! by process; this blocks by destination:
//!
//! - the names below, and the hosts QIDI's cloud gave the printer for MQTT, P2P, and FRP, resolve to 0.0.0.0 and ::
//!   from a block of /etc/hosts between this service's markers, so no lookup through the system resolver reaches them;
//! - the addresses below, and those the cloud gave as addresses, get prohibit routes, so connecting to them fails at
//!   once with "Permission denied", for every program, whatever names it used.
//!
//! QIDI's frpc is also kept stopped. Valve Oil's Moonraker fixes keep QIDI's LAN-only mode on and load Moonraker's own
//! MQTT component in place of QIDI's, so QIDI's software doesn't try; this covers what it would still start.
//!
//! Only public addresses are ever blocked, so the printer's network and the rest of the internet stay reachable. The
//! block and the routes are removed when the service stops, as uninstall stops it; the service starts before QIDI's app
//! and Moonraker at boot and tells systemd it is ready once its first check is done. It reads the servers QIDI's cloud
//! gave the printer from Moonraker's database itself, so it works before Moonraker is up and whichever app is on the
//! screen. `vo-services qidi-block clear` removes the block and the routes without running the service.

use std::collections::{BTreeSet, HashMap};
use std::fs::{self, File};
use std::io::{self, Write};
use std::net::IpAddr;
use std::os::unix::fs::{MetadataExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use rusqlite::types::Value as SqlValue;
use vo_common::command::{self, Output};
use vo_common::{notify, paths, pyjson, signals};

const DATABASE: &str = "/home/qidi/printer_data/database/moonraker-sql.db";
const HOSTS: &str = "/etc/hosts";
const FRPC: &str = "/root/Frp/frpc.json";
const IP: &str = "/usr/bin/ip";
const SYSTEMCTL: &str = "/bin/systemctl";
/// Marks the routes this adds, so it only ever removes its own.
const ROUTE_PROTOCOL: &str = "86";
const BEGIN: &str = "# vo:qidi-block begin\n";
const END: &str = "# vo:qidi-block end\n";
const BLOCK_NOTE: &str =
    "# Valve Oil points these names nowhere so the printer doesn't reach QIDI or the services QIDI's software\n\
                          # uses. Removed when Valve Oil is uninstalled.\n";
const CHECK_SECONDS: f64 = 5.0;
const REFRESH_SECONDS: f64 = 300.0;
/// frpc restarts 30 s after it stops.
const FRP_CHECK_SECONDS: f64 = 30.0;
/// With systemd's invocation records to tell when frpc started, it is asked about at least this often all the same.
const FRP_BACKSTOP_SECONDS: f64 = 300.0;
const FRP_UNIT: &str = "frpc.service";
/// systemd keeps a link per unit here naming its invocation, which is new at each start (also each restart).
const UNITS: &str = "/run/systemd/units";
const FRP_CGROUP: &str = "/sys/fs/cgroup/system.slice/frpc.service";
/// The kernel's IPv4 routes, read without starting `ip`.
const ROUTES: &str = "/proc/net/route";
/// A route's flag there when it refuses connections (RTF_REJECT), as a prohibit route does.
const ROUTE_REJECTS: u32 = 0x0200;
const IP_TIMEOUT: Duration = Duration::from_secs(10);
const SYSTEMCTL_TIMEOUT: Duration = Duration::from_secs(30);

/// The hosts the reviewed QIDI app builds, QIDI's Moonraker, and Moonraker's own components reach (qidi-platform.md).
const NAMES: &[&str] = &[
    // QIDI's cloud, downloads, and help
    "api.qidimaker.com",
    "api.qidimaker.com.cn",
    "www.qidimaker.com",
    "www.qidimaker.com.cn",
    "public-cdn.qidimaker.com",
    "aliyun.qidi3dprinter.com",
    "www.aliyun.qidi3dprinter.com",
    "www.aws.qidi3dprinter.com",
    "login.qidi3dprinter.com",
    "download_aliyun.qidi3dprinter.com",
    "download.apac.qidi3dprinter.com",
    "download.eea.qidi3dprinter.com",
    "download.na.qidi3dprinter.com",
    "download.others.qidi3dprinter.com",
    "wiki.qidi3d.com",
    // QIDI's MQTT broker and P2P server as QIDI's cloud names them to linked printers (also read from the database),
    // and the P2P servers the Max 4 01.01.07.02 and Plus 5 01.01.02.02 apps name themselves
    "us-mqtt.qidimaker.com",
    "peershare.qidimaker.com",
    "peershare.qidimaker.com.cn",
    // Third parties QIDI's app reaches: Peergine (P2P), the printer's public address and location, connection checks
    "u.peergine.com",
    "api.ipify.org",
    "ip-api.com",
    "www.google.com",
    "www.baidu.com",
    // Moonraker's announcements and SimplyPrint
    "arksine.github.io",
    "api.simplyprint.io",
    "ws.simplyprint.io",
    "testws.simplyprint.io",
];
/// The MQTT broker QIDI's Moonraker connects to when the cloud hasn't given it one, QIDI's app's time server, and an
/// address the app holds. Never the public DNS servers the app pings (1.1.1.1, 8.8.8.8, 223.5.5.5, 119.29.29.29):
/// QIDI's DHCP hook writes them to /etc/resolv.conf after the network's own servers, and on a network whose DHCP names
/// no DNS server they are the printer's only ones.
const ADDRESSES: &[&str] = &["8.149.135.149", "203.107.6.88", "183.232.231.100"];
/// Where QIDI's cloud names the servers it gave the printer.
const CLOUD_KEYS: &[(&str, &str)] = &[("mqtt", "ip"), ("p2p", "connect"), ("p2p", "peer")];

fn log(message: &str) {
    println!("vo_qidi_block: {message}");
}

pub fn main(args: &[String]) -> u8 {
    let files = Files::printer();
    match args {
        [] => match signals::Stop::install() {
            Ok(stop) => run(
                &files,
                &mut Printer {
                    stop,
                    started: Instant::now(),
                },
            ),
            Err(error) => {
                log(&format!("couldn't catch stop signals: {error}"));
                1
            }
        },
        [clear] if clear == "clear" => match apply(&[], &[], &files, &mut Printer::unsignalled()) {
            Ok(_) => 0,
            Err(error) => {
                log(&format!("couldn't clear the block: {error}"));
                1
            }
        },
        _ => {
            log("usage: vo-services qidi-block [clear]");
            2
        }
    }
}

/// The files and programs the service uses.
pub struct Files {
    pub database: PathBuf,
    pub hosts: PathBuf,
    pub frpc: PathBuf,
    pub ip: PathBuf,
    /// The kernel's IPv4 routes.
    pub routes: PathBuf,
    pub systemctl: PathBuf,
    /// systemd's unit records, and frpc's control group.
    pub units: PathBuf,
    pub frp_cgroup: PathBuf,
}

impl Files {
    fn printer() -> Files {
        Files {
            database: paths::host(DATABASE),
            hosts: paths::host(HOSTS),
            frpc: paths::host(FRPC),
            ip: paths::host(IP),
            routes: paths::host(ROUTES),
            systemctl: paths::host(SYSTEMCTL),
            units: paths::host(UNITS),
            frp_cgroup: paths::host(FRP_CGROUP),
        }
    }
}

/// What the service does to the world besides its files: commands, the clock, and systemd.
pub trait Host {
    fn run(&mut self, program: &Path, args: &[&str], timeout: Duration) -> io::Result<Output>;
    /// Seconds since some fixed moment, never going back.
    fn now(&self) -> f64;
    /// Sleep for `seconds`, or less when a stop is requested; whether a stop was requested.
    fn wait(&mut self, seconds: f64) -> bool;
    fn stopping(&self) -> bool;
    fn ready(&mut self);
}

struct Printer {
    stop: signals::Stop,
    started: Instant,
}

impl Printer {
    fn unsignalled() -> Printer {
        Printer {
            stop: signals::Stop::install().expect("signal pipe"),
            started: Instant::now(),
        }
    }
}

impl Host for Printer {
    fn run(&mut self, program: &Path, args: &[&str], timeout: Duration) -> io::Result<Output> {
        command::run(program, args, timeout)
    }

    fn now(&self) -> f64 {
        self.started.elapsed().as_secs_f64()
    }

    fn wait(&mut self, seconds: f64) -> bool {
        self.stop.wait(Duration::from_secs_f64(seconds))
    }

    fn stopping(&self) -> bool {
        self.stop.requested()
    }

    fn ready(&mut self) {
        notify::ready();
    }
}

// ---- What to block --------------------------------------------------------------------------------------------------

/// QIDI's config table rows this reads, as Python's `str(value or "")` writes them.
pub type Settings = HashMap<(String, String), String>;

/// The host in a server value such as "host", "host:port", "scheme://host:port/path", or "[v6]:port".
fn host_of(value: &str) -> String {
    let mut value = value.trim().to_lowercase();
    if let Some((_, rest)) = value.split_once("://") {
        value = rest.to_string();
    }
    let value = value.split('/').next().unwrap_or("");
    let value = value.rsplit('@').next().unwrap_or("");
    if let Some(inside) = value.strip_prefix('[') {
        return inside.split(']').next().unwrap_or("").to_string();
    }
    if value.matches(':').count() == 1 {
        return value.split(':').next().unwrap_or("").to_string();
    }
    value.to_string()
}

/// A host name as `^(?=.{1,253}$)[a-z0-9_]([a-z0-9_-]{0,62})(\.[a-z0-9_-]{1,63})+$` matches it.
fn valid_name(host: &str) -> bool {
    if host.is_empty() || host.chars().count() > 253 {
        return false;
    }
    let mut labels = host.split('.');
    let first = labels.next().unwrap_or("");
    let allowed = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_' || byte == b'-';
    let starts = first.bytes().next().is_some_and(|byte| allowed(byte) && byte != b'-');
    if !starts || first.len() > 63 || !first.bytes().all(allowed) {
        return false;
    }
    let rest: Vec<&str> = labels.collect();
    !rest.is_empty()
        && rest
            .iter()
            .all(|label| (1..=63).contains(&label.len()) && label.bytes().all(allowed))
}

/// Whether an address is public, as Python 3.9's `ipaddress` `is_global` tells, the Python the printers run.
fn is_global(address: IpAddr) -> bool {
    match address {
        IpAddr::V4(v4) => {
            let value = u32::from(v4);
            let within = |network: [u8; 4], length: u32| {
                let mask = if length == 0 { 0 } else { u32::MAX << (32 - length) };
                value & mask == u32::from_be_bytes(network) & mask
            };
            let private = [
                ([0, 0, 0, 0], 8),
                ([10, 0, 0, 0], 8),
                ([127, 0, 0, 0], 8),
                ([169, 254, 0, 0], 16),
                ([172, 16, 0, 0], 12),
                ([192, 0, 0, 0], 29),
                ([192, 0, 0, 170], 31),
                ([192, 0, 2, 0], 24),
                ([192, 168, 0, 0], 16),
                ([198, 18, 0, 0], 15),
                ([198, 51, 100, 0], 24),
                ([203, 0, 113, 0], 24),
                ([240, 0, 0, 0], 4),
                ([255, 255, 255, 255], 32),
            ];
            !within([100, 64, 0, 0], 10) && !private.iter().any(|(network, length)| within(*network, *length))
        }
        IpAddr::V6(v6) => {
            let value = u128::from(v6);
            let within = |network: u128, length: u32| {
                let mask = if length == 0 { 0 } else { u128::MAX << (128 - length) };
                value & mask == network & mask
            };
            let private: [(u128, u32); 10] = [
                (1, 128),
                (0, 128),
                (0xffff_0000_0000, 96),
                (0x0100_0000_0000_0000 << 64, 64),
                (0x2001 << 112, 23),
                ((0x2001 << 112) | (0x0002 << 96), 48),
                ((0x2001 << 112) | (0x0db8 << 96), 32),
                ((0x2001 << 112) | (0x0010 << 96), 28),
                (0xfc00 << 112, 7),
                (0xfe80 << 112, 10),
            ];
            !private.iter().any(|(network, length)| within(*network, *length))
        }
    }
}

/// Adds a server's host to names or addresses; private, local, and malformed ones are never blocked.
fn sort_host(value: &str, names: &mut BTreeSet<String>, addresses: &mut BTreeSet<IpAddr>) {
    let host = host_of(value);
    if host.is_empty() {
        return;
    }
    match host.parse::<IpAddr>() {
        Ok(address) => {
            if is_global(address) {
                addresses.insert(address);
            }
        }
        Err(_) => {
            if valid_name(&host)
                && ![".local", ".lan", ".home.arpa"]
                    .iter()
                    .any(|suffix| host.ends_with(suffix))
            {
                names.insert(host);
            }
        }
    }
}

/// The names and addresses to block, from the lists and the servers QIDI's cloud gave the printer. Names are in order,
/// and addresses IPv4 first, each in numeric order.
pub fn wanted(settings: Option<&Settings>, frp: &str) -> (Vec<String>, Vec<IpAddr>) {
    let mut names: BTreeSet<String> = NAMES.iter().map(|name| name.to_string()).collect();
    let mut addresses: BTreeSet<IpAddr> = ADDRESSES.iter().map(|address| address.parse().unwrap()).collect();
    for (section, key) in CLOUD_KEYS {
        let value = settings.and_then(|settings| settings.get(&(section.to_string(), key.to_string())));
        sort_host(value.map_or("", String::as_str), &mut names, &mut addresses);
    }
    sort_host(frp, &mut names, &mut addresses);
    (names.into_iter().collect(), addresses.into_iter().collect())
}

/// Moonraker's database, kept open between checks: a print changes it about once a second, and opening it reads its
/// whole schema. A read holds its lock only until its rows are read, so Moonraker writes as if it weren't open here.
#[derive(Default)]
struct Database {
    /// The open file's device and inode, which a restored database doesn't share.
    open: Option<((u64, u64), rusqlite::Connection)>,
}

impl Database {
    /// QIDI's config table rows this needs, or None when the database can't be read.
    fn settings(&mut self, path: &Path) -> Option<Settings> {
        let identity = fs::metadata(path).ok().map(|meta| (meta.dev(), meta.ino()));
        self.open.take_if(|(open, _)| Some(*open) != identity);
        let identity = identity?;
        if let Some((_, connection)) = &self.open {
            if let Some(settings) = query_settings(connection) {
                return Some(settings);
            }
            self.open = None;
        }
        let connection = open_database(path)?;
        let settings = query_settings(&connection)?;
        self.open = Some((identity, connection));
        Some(settings)
    }
}

fn open_database(path: &Path) -> Option<rusqlite::Connection> {
    let flags = rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY | rusqlite::OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let connection = rusqlite::Connection::open_with_flags(path, flags).ok()?;
    connection.busy_timeout(Duration::from_secs(2)).ok()?;
    Some(connection)
}

fn query_settings(connection: &rusqlite::Connection) -> Option<Settings> {
    let mut statement = connection
        .prepare_cached(
            "SELECT section, key, value FROM config WHERE \
             (section = 'mqtt' AND key = 'ip') OR (section = 'p2p' AND key IN ('connect', 'peer'))",
        )
        .ok()?;
    let rows = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, SqlValue>(2)?,
            ))
        })
        .ok()?;
    let mut settings = Settings::new();
    for row in rows {
        let (section, key, value) = row.ok()?;
        settings.insert((section, key), python_str(&value));
    }
    Some(settings)
}

/// `str(value or "")` for a value SQLite returns.
fn python_str(value: &SqlValue) -> String {
    match value {
        SqlValue::Null | SqlValue::Integer(0) => String::new(),
        SqlValue::Integer(number) => number.to_string(),
        SqlValue::Real(number) if *number == 0.0 => String::new(),
        SqlValue::Real(number) => pyjson::float_repr(*number),
        SqlValue::Text(text) => text.clone(),
        // Python writes bytes as b'...', which is never a host.
        SqlValue::Blob(_) => String::new(),
    }
}

/// The FRP server QIDI's frpc is set to reach.
pub fn frp_server(path: &Path) -> String {
    let Ok(bytes) = fs::read(path) else {
        return String::new();
    };
    match serde_json::from_slice::<serde_json::Value>(&bytes) {
        Ok(serde_json::Value::Object(map)) => match map.get("serverAddr") {
            Some(serde_json::Value::String(text)) => text.clone(),
            Some(serde_json::Value::Number(number)) => match number.as_f64() {
                Some(float) if number.is_f64() && float != 0.0 => pyjson::float_repr(float),
                _ if number.as_i64() == Some(0) || number.as_f64() == Some(0.0) => String::new(),
                _ => number.to_string(),
            },
            _ => String::new(),
        },
        _ => String::new(),
    }
}

// ---- /etc/hosts -----------------------------------------------------------------------------------------------------

/// The hosts file without this service's block.
pub fn without_block(text: &[u8]) -> Vec<u8> {
    let begin = BEGIN.trim_end_matches('\n').as_bytes();
    let end = END.trim_end_matches('\n').as_bytes();
    let mut kept = Vec::with_capacity(text.len());
    let mut inside = false;
    for line in text.split_inclusive(|byte| *byte == b'\n') {
        let content = trim_newlines(line);
        if content == begin {
            inside = true;
        } else if inside && content == end {
            inside = false;
        } else if !inside {
            kept.extend_from_slice(line);
        }
    }
    kept
}

fn trim_newlines(mut line: &[u8]) -> &[u8] {
    while let Some(rest) = line.strip_suffix(b"\n") {
        line = rest;
    }
    line
}

/// The hosts file with this service's block for `names` at its end.
pub fn with_block(text: &[u8], names: &[String]) -> Vec<u8> {
    let mut text = without_block(text);
    if names.is_empty() {
        return text;
    }
    if !text.is_empty() && !text.ends_with(b"\n") {
        text.push(b'\n');
    }
    text.extend_from_slice(BEGIN.as_bytes());
    text.extend_from_slice(BLOCK_NOTE.as_bytes());
    for name in names {
        text.extend_from_slice(format!("0.0.0.0 {name}\n:: {name}\n").as_bytes());
    }
    text.extend_from_slice(END.as_bytes());
    text
}

/// Write the block for `names`, or remove it when there are none. Whether the file changed.
fn write_hosts(names: &[String], path: &Path) -> io::Result<bool> {
    let current = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == io::ErrorKind::NotFound => Vec::new(),
        Err(error) => return Err(error),
    };
    let desired = with_block(&current, names);
    if desired == current {
        return Ok(false);
    }
    let temporary = path.parent().unwrap_or(Path::new("/")).join(".hosts.vo-qidi-block");
    let mut file = File::create(&temporary)?;
    file.write_all(&desired)?;
    file.flush()?;
    file.set_permissions(fs::Permissions::from_mode(0o644))?;
    file.sync_all()?;
    drop(file);
    fs::rename(&temporary, path)?;
    Ok(true)
}

// ---- Routes ---------------------------------------------------------------------------------------------------------

fn ip(host: &mut dyn Host, files: &Files, args: &[&str]) -> Output {
    host.run(&files.ip, args, IP_TIMEOUT).unwrap_or_else(|error| Output {
        status: None,
        stderr: error.to_string(),
        ..Output::default()
    })
}

fn family(address: &IpAddr) -> &'static str {
    if address.is_ipv6() {
        "-6"
    } else {
        "-4"
    }
}

/// The addresses in `ip route show` output's prohibit routes.
pub fn prohibited(output: &str) -> BTreeSet<IpAddr> {
    let mut routes = BTreeSet::new();
    for line in output.lines() {
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.len() >= 2 && parts[0] == "prohibit" {
            if let Some(address) = network_address(parts[1]) {
                routes.insert(address);
            }
        }
    }
    routes
}

/// A route's network address, from an address or a network such as `8.8.8.0/24`.
fn network_address(text: &str) -> Option<IpAddr> {
    let (address, length) = match text.split_once('/') {
        Some((address, length)) => (address, Some(length.parse::<u32>().ok()?)),
        None => (text, None),
    };
    match (address.parse::<IpAddr>().ok()?, length) {
        (address, None) => Some(address),
        (IpAddr::V4(v4), Some(length)) if length <= 32 => {
            let mask = if length == 0 { 0 } else { u32::MAX << (32 - length) };
            Some(IpAddr::V4((u32::from(v4) & mask).into()))
        }
        (IpAddr::V6(v6), Some(length)) if length <= 128 => {
            let mask = if length == 0 { 0 } else { u128::MAX << (128 - length) };
            Some(IpAddr::V6((u128::from(v6) & mask).into()))
        }
        _ => None,
    }
}

/// The addresses this service has prohibit routes for, and whether `ip` could tell.
fn our_routes(host: &mut dyn Host, files: &Files) -> (BTreeSet<IpAddr>, bool) {
    let mut routes = BTreeSet::new();
    let mut told = true;
    for family in ["-4", "-6"] {
        let output = ip(host, files, &[family, "route", "show", "proto", ROUTE_PROTOCOL]);
        told &= output.success();
        routes.extend(prohibited(&output.stdout));
    }
    (routes, told)
}

/// Whether the kernel's routes refuse every one of `addresses`. Never for an IPv6 one, which only `ip` is asked about.
fn refused(addresses: &[IpAddr], files: &Files) -> bool {
    let Ok(table) = fs::read_to_string(&files.routes) else {
        return false;
    };
    let hex = |text: &str| u32::from_str_radix(text, 16).ok();
    let refusing: Vec<IpAddr> = table
        .lines()
        .filter_map(|line| {
            // Interface, destination, gateway, flags, references, uses, metric, and mask, the addresses as the kernel
            // holds them in memory.
            let mut fields = line.split_ascii_whitespace().skip(1);
            let destination = hex(fields.next()?)?;
            let flags = hex(fields.nth(1)?)?;
            let mask = hex(fields.nth(3)?)?;
            (flags & ROUTE_REJECTS != 0 && mask == u32::MAX).then(|| IpAddr::from(destination.to_ne_bytes()))
        })
        .collect();
    addresses.iter().all(|address| refusing.contains(address))
}

/// In the order Python's `sorted` puts their text in.
fn by_text(addresses: impl IntoIterator<Item = IpAddr>) -> Vec<IpAddr> {
    let mut sorted: Vec<IpAddr> = addresses.into_iter().collect();
    sorted.sort_by_key(|address| address.to_string());
    sorted
}

/// Whether no other route of this service's is left, as far as `ip` can tell.
fn set_routes(addresses: &[IpAddr], host: &mut dyn Host, files: &Files) -> bool {
    let (current, mut alone) = our_routes(host, files);
    let wanted: BTreeSet<IpAddr> = addresses.iter().copied().collect();
    for address in by_text(wanted.difference(&current).copied()) {
        let text = address.to_string();
        let output = ip(
            host,
            files,
            &[
                family(&address),
                "route",
                "replace",
                "prohibit",
                &text,
                "proto",
                ROUTE_PROTOCOL,
            ],
        );
        if !output.success() {
            log(&format!("couldn't block {text}: {}", output.stderr.trim()));
        }
    }
    for address in by_text(current.difference(&wanted).copied()) {
        let text = address.to_string();
        let output = ip(
            host,
            files,
            &[
                family(&address),
                "route",
                "del",
                "prohibit",
                &text,
                "proto",
                ROUTE_PROTOCOL,
            ],
        );
        alone &= output.success();
    }
    alone
}

// ---- QIDI's FRP client ----------------------------------------------------------------------------------------------

/// Stops QIDI's frpc while it runs or waits to restart; whether it was stopped.
fn stop_frp(host: &mut dyn Host, files: &Files) -> bool {
    let state = host
        .run(&files.systemctl, &["is-active", FRP_UNIT], SYSTEMCTL_TIMEOUT)
        .map(|output| output.stdout.trim().to_string())
        .unwrap_or_default();
    if !["active", "activating", "reloading"].contains(&state.as_str()) {
        return false;
    }
    let _ = host.run(&files.systemctl, &["stop", FRP_UNIT], SYSTEMCTL_TIMEOUT);
    log(&format!("stopped QIDI's frpc ({state})"));
    true
}

/// frpc's invocation as systemd records it, which changes at each start: Some(None) while it has none, and None when
/// systemd keeps no such records here, so only asking tells.
fn frp_invocation(files: &Files) -> Option<Option<PathBuf>> {
    files
        .units
        .is_dir()
        .then(|| fs::read_link(files.units.join(format!("invocation:{FRP_UNIT}"))).ok())
}

/// Whether frpc has a process now, from its control group.
fn frp_populated(files: &Files) -> bool {
    fs::read_to_string(files.frp_cgroup.join("cgroup.procs")).is_ok_and(|procs| !procs.trim().is_empty())
}

/// Whether to ask systemd about frpc now: at the first check; then every 30 s, or where systemd's records tell when
/// frpc started, once it started again (a start, or a restart after it failed, which it waits out "activating"), while
/// it has a process, and every 5 minutes all the same.
type Invocation = Option<Option<PathBuf>>;

fn frp_due(files: &Files, invocation: &Invocation, last: &Option<(f64, Invocation)>, now: f64) -> bool {
    let Some((at, seen)) = last else {
        return true;
    };
    let since = now - at;
    match invocation {
        None => since >= FRP_CHECK_SECONDS,
        Some(_) => {
            seen != invocation || since >= FRP_BACKSTOP_SECONDS || (since >= FRP_CHECK_SECONDS && frp_populated(files))
        }
    }
}

// ---- The service ----------------------------------------------------------------------------------------------------

/// Whether no other route of this service's is left ([`set_routes`]).
fn apply(names: &[String], addresses: &[IpAddr], files: &Files, host: &mut dyn Host) -> io::Result<bool> {
    write_hosts(names, &files.hosts)?;
    Ok(set_routes(addresses, host, files))
}

type Stamp = [Option<(i64, i64, u64, u64)>; 2];

fn stamp(paths: [&Path; 2]) -> Stamp {
    paths.map(|path| {
        fs::metadata(path)
            .ok()
            .map(|meta| (meta.mtime(), meta.mtime_nsec(), meta.size(), meta.ino()))
    })
}

/// Run until a stop is requested, then remove everything blocked. The exit status.
pub fn run(files: &Files, host: &mut dyn Host) -> u8 {
    let mut current: Option<(Vec<String>, Vec<IpAddr>)> = None;
    let mut seen: Option<Stamp> = None;
    let mut refreshed: Option<f64> = None;
    let mut database = Database::default();
    // What was last read: the database's rows, and frpc's server.
    let mut read: Option<(Option<Settings>, String)> = None;
    // Whether the routes are the wanted ones and no others of this service's, so a refresh only looks for the wanted.
    let mut routes_alone = false;
    let mut frp_checked: Option<(f64, Invocation)> = None;
    let mut ready = false;
    let mut status = 0;
    while !host.stopping() {
        let now = host.now();
        let new_stamp = stamp([&files.database, &files.frpc]);
        let due = refreshed.is_none_or(|at| now - at >= REFRESH_SECONDS);
        if seen != Some(new_stamp) || due {
            if due {
                // One written over in place can look unchanged to an open connection.
                database = Database::default();
            }
            let settings = database.settings(&files.database);
            // An unreadable database keeps the servers it named.
            if settings.is_some() || current.is_none() {
                let readable = settings.is_some();
                let frp = match &read {
                    Some((_, frp)) if !due && seen.is_some_and(|seen| seen[1] == new_stamp[1]) => frp.clone(),
                    _ => frp_server(&files.frpc),
                };
                let new_read = (settings, frp);
                if due || read.as_ref() != Some(&new_read) {
                    let desired = wanted(new_read.0.as_ref(), &new_read.1);
                    let unchanged = current.as_ref() == Some(&desired);
                    if !unchanged || due {
                        if current.is_none() {
                            log("QIDI and third-party services blocked");
                        }
                        let applied = if unchanged && routes_alone && refused(&desired.1, files) {
                            write_hosts(&desired.0, &files.hosts).map(|_| true)
                        } else {
                            apply(&desired.0, &desired.1, files, host)
                        };
                        match applied {
                            Ok(alone) => routes_alone = alone,
                            Err(error) => {
                                log(&format!("couldn't write {}: {error}", files.hosts.display()));
                                status = 1;
                                break;
                            }
                        }
                        current = Some(desired);
                        refreshed = Some(now);
                    }
                }
                read = Some(new_read);
                if readable {
                    seen = Some(new_stamp);
                }
            }
        }
        // Read before asking, so a start while systemd is asked shows at the next check.
        let invocation = frp_invocation(files);
        if frp_due(files, &invocation, &frp_checked, now) {
            stop_frp(host, files);
            frp_checked = Some((now, invocation));
        }
        if !ready {
            // QIDI's app and Moonraker start once the first check is done.
            host.ready();
            ready = true;
        }
        host.wait(CHECK_SECONDS);
    }
    match apply(&[], &[], files, host) {
        Ok(_) => log("stopped: nothing blocked"),
        Err(error) => {
            log(&format!(
                "couldn't remove the block from {}: {error}",
                files.hosts.display()
            ));
            status = 1;
        }
    }
    status
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    const STOCK_HOSTS: &str =
        "127.0.0.1\tlocalhost qidi-s5\n::1\t\tlocalhost ip6-localhost ip6-loopback\n127.0.1.1       qidi-s5\n";

    /// What was in place when the service first waited, after its first check.
    #[derive(Default)]
    struct Seen {
        hosts: String,
        blocked: BTreeSet<String>,
        ready: bool,
    }

    /// A printer for the loop: a fake `ip` with its routes, a fake `systemctl` with frpc's state, a clock that moves
    /// only when the service waits, and a stop after a number of waits.
    struct Fake {
        hosts: PathBuf,
        routes: BTreeSet<(String, String)>,
        frpc: String,
        calls: Vec<Vec<String>>,
        /// When frpc's state was asked for, in seconds from the start.
        asked_at: Vec<f64>,
        clock: f64,
        waits: usize,
        waited: usize,
        ready: bool,
        first_wait: Seen,
        on_wait: Option<Box<dyn FnMut(usize)>>,
        refuse: Option<String>,
    }

    impl Fake {
        fn new(files: &Files, waits: usize) -> Fake {
            Fake {
                hosts: files.hosts.clone(),
                routes: [("192.168.1.0/24".to_string(), "kernel".to_string())]
                    .into_iter()
                    .collect(),
                frpc: "inactive".into(),
                calls: Vec::new(),
                asked_at: Vec::new(),
                clock: 1000.0,
                waits,
                waited: 0,
                ready: false,
                first_wait: Seen::default(),
                on_wait: None,
                refuse: None,
            }
        }

        fn blocked(&self) -> BTreeSet<String> {
            self.routes
                .iter()
                .filter(|(_, owner)| owner == ROUTE_PROTOCOL)
                .map(|(address, _)| address.clone())
                .collect()
        }
    }

    impl Host for Fake {
        fn run(&mut self, program: &Path, args: &[&str], _timeout: Duration) -> io::Result<Output> {
            self.calls.push(args.iter().map(|arg| arg.to_string()).collect());
            let mut output = Output {
                status: Some(0),
                ..Output::default()
            };
            if program.ends_with("ip") {
                match args {
                    [family, "route", "show", "proto", protocol] => {
                        for (address, owner) in &self.routes {
                            if owner == protocol && address.contains(':') == (*family == "-6") {
                                output.stdout.push_str(&format!("prohibit {address} \n"));
                            }
                        }
                    }
                    [_, "route", "replace", "prohibit", address, "proto", protocol] => {
                        if self.refuse.as_deref() == Some(*address) {
                            output.status = Some(2);
                            output.stderr = "RTNETLINK answers: Operation not permitted\n".into();
                        } else {
                            self.routes.insert((address.to_string(), protocol.to_string()));
                        }
                    }
                    [_, "route", "del", "prohibit", address, "proto", protocol] => {
                        self.routes.remove(&(address.to_string(), protocol.to_string()));
                    }
                    _ => panic!("unexpected ip {args:?}"),
                }
            } else {
                match args {
                    ["is-active", _] => {
                        self.asked_at.push(self.clock - 1000.0);
                        output.stdout = format!("{}\n", self.frpc);
                    }
                    ["stop", _] => self.frpc = "inactive".into(),
                    _ => panic!("unexpected systemctl {args:?}"),
                }
            }
            Ok(output)
        }

        fn now(&self) -> f64 {
            self.clock
        }

        fn wait(&mut self, seconds: f64) -> bool {
            if self.waited == 0 {
                self.first_wait = Seen {
                    hosts: fs::read_to_string(&self.hosts).unwrap(),
                    blocked: self.blocked(),
                    ready: self.ready,
                };
            }
            self.clock += seconds;
            self.waited += 1;
            if let Some(on_wait) = self.on_wait.as_mut() {
                on_wait(self.waited);
            }
            self.stopping()
        }

        fn stopping(&self) -> bool {
            self.waited >= self.waits
        }

        fn ready(&mut self) {
            self.ready = true;
        }
    }

    struct Scratch {
        dir: PathBuf,
        files: Files,
    }

    impl Scratch {
        fn new() -> Scratch {
            static COUNT: AtomicUsize = AtomicUsize::new(0);
            let dir = std::env::temp_dir().join(format!(
                "vo-qidi-block-{}-{}",
                std::process::id(),
                COUNT.fetch_add(1, Ordering::SeqCst)
            ));
            let _ = fs::remove_dir_all(&dir);
            fs::create_dir_all(&dir).unwrap();
            fs::write(dir.join("hosts"), STOCK_HOSTS).unwrap();
            fs::write(dir.join("frpc.json"), r#"{"serverAddr": "TEST", "serverPort": 7080}"#).unwrap();
            let database = rusqlite::Connection::open(dir.join("moonraker-sql.db")).unwrap();
            database
                .execute_batch(
                    "CREATE TABLE config (id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, \
                     key TEXT NOT NULL, value TEXT, UNIQUE(section, key))",
                )
                .unwrap();
            let files = Files {
                database: dir.join("moonraker-sql.db"),
                hosts: dir.join("hosts"),
                frpc: dir.join("frpc.json"),
                ip: dir.join("ip"),
                routes: dir.join("route"),
                systemctl: dir.join("systemctl"),
                units: dir.join("units"),
                frp_cgroup: dir.join("frpc.service"),
            };
            Scratch { dir, files }
        }

        fn set(&self, section: &str, key: &str, value: &str) {
            let database = rusqlite::Connection::open(&self.files.database).unwrap();
            database
                .execute(
                    "INSERT OR REPLACE INTO config (section, key, value) VALUES (?, ?, ?)",
                    [section, key, value],
                )
                .unwrap();
        }

        fn hosts(&self) -> String {
            fs::read_to_string(&self.files.hosts).unwrap()
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.dir);
        }
    }

    fn resolves_nowhere(hosts: &str, name: &str) -> bool {
        hosts.contains(&format!("0.0.0.0 {name}\n")) && hosts.contains(&format!(":: {name}\n"))
    }

    #[test]
    fn server_values_give_their_hosts() {
        for (value, host) in [
            ("relay7.qidi3dprinter.com:443", "relay7.qidi3dprinter.com"),
            ("mqtts://user:pw@Broker.Example.com:8883/path", "broker.example.com"),
            ("[2606:4700::1]:443", "2606:4700::1"),
            ("2606:4700::1", "2606:4700::1"),
            ("  47.88.1.2:7781 ", "47.88.1.2"),
            ("", ""),
        ] {
            assert_eq!(host_of(value), host, "{value}");
        }
    }

    #[test]
    fn only_public_addresses_and_proper_names_are_blocked() {
        let mut names = BTreeSet::new();
        let mut addresses = BTreeSet::new();
        for value in [
            "192.168.1.20",
            "10.0.0.1:1883",
            "100.64.1.1",
            "fe80::1",
            "printer.local",
            "nas.lan",
            "box.home.arpa",
            "localhost",
            "-bad.example.com",
            "bad..example.com",
            "47.88.1.2:7781",
            "2606:4700::1",
            "relay7.qidi3dprinter.com:443",
        ] {
            sort_host(value, &mut names, &mut addresses);
        }
        assert_eq!(names.into_iter().collect::<Vec<_>>(), ["relay7.qidi3dprinter.com"]);
        assert_eq!(
            addresses
                .into_iter()
                .map(|address| address.to_string())
                .collect::<Vec<_>>(),
            ["47.88.1.2", "2606:4700::1"]
        );
        assert!(valid_name("download_aliyun.qidi3dprinter.com"));
        assert!(!valid_name(&format!("{}.com", "a".repeat(64))));
    }

    #[test]
    fn the_block_goes_at_the_end_and_comes_off_cleanly() {
        let names = vec!["api.qidimaker.com".to_string()];
        let blocked = with_block(b"127.0.0.1 localhost", &names);
        assert_eq!(
            String::from_utf8(blocked.clone()).unwrap(),
            format!("127.0.0.1 localhost\n{BEGIN}{BLOCK_NOTE}0.0.0.0 api.qidimaker.com\n:: api.qidimaker.com\n{END}")
        );
        assert_eq!(with_block(&blocked, &names), blocked);
        assert_eq!(without_block(&blocked), b"127.0.0.1 localhost\n");
        let operator = [blocked.as_slice(), b"10.0.0.2 nas\n"].concat();
        assert_eq!(without_block(&operator), b"127.0.0.1 localhost\n10.0.0.2 nas\n");
    }

    #[test]
    fn qidi_and_third_parties_are_blocked_but_never_the_network() {
        let scratch = Scratch::new();
        scratch.set("general", "lan_mode", "0");
        scratch.set("mqtt", "ip", "192.168.1.20");
        scratch.set("p2p", "connect", "47.88.1.2:7781");
        scratch.set("p2p", "peer", "relay7.qidi3dprinter.com:443");
        let mut fake = Fake::new(&scratch.files, 1);
        assert_eq!(run(&scratch.files, &mut fake), 0);
        let seen = &fake.first_wait;
        assert!(seen.ready);
        for name in [
            "api.qidimaker.com",
            "us-mqtt.qidimaker.com",
            "peershare.qidimaker.com",
            "download.na.qidi3dprinter.com",
            "u.peergine.com",
            "ip-api.com",
            "relay7.qidi3dprinter.com",
        ] {
            assert!(resolves_nowhere(&seen.hosts, name), "{name}");
        }
        assert!(seen.hosts.starts_with(STOCK_HOSTS));
        // Never the public DNS servers QIDI's DHCP hook names, the printer's only ones on a network that names none.
        let expected: BTreeSet<String> = ["183.232.231.100", "203.107.6.88", "47.88.1.2", "8.149.135.149"]
            .map(String::from)
            .into();
        assert_eq!(seen.blocked, expected);
        assert!(fake.routes.contains(&("192.168.1.0/24".into(), "kernel".into())));
    }

    #[test]
    fn stopping_the_service_unblocks_everything() {
        let scratch = Scratch::new();
        let mut fake = Fake::new(&scratch.files, 1);
        run(&scratch.files, &mut fake);
        assert!(!fake.first_wait.blocked.is_empty());
        assert_eq!(scratch.hosts(), STOCK_HOSTS);
        assert!(fake.blocked().is_empty());
        assert_eq!(
            fake.routes,
            [("192.168.1.0/24".to_string(), "kernel".to_string())].into()
        );
    }

    #[test]
    fn an_unreadable_database_still_blocks_from_the_start() {
        let scratch = Scratch::new();
        fs::remove_file(&scratch.files.database).unwrap();
        let mut fake = Fake::new(&scratch.files, 1);
        run(&scratch.files, &mut fake);
        assert!(resolves_nowhere(&fake.first_wait.hosts, "api.qidimaker.com"));
        assert!(fake.first_wait.blocked.contains("8.149.135.149"));
    }

    #[test]
    fn a_changed_database_is_read_at_the_next_check() {
        let scratch = Scratch::new();
        let mut fake = Fake::new(&scratch.files, 3);
        let database = scratch.files.database.clone();
        let hosts = scratch.files.hosts.clone();
        let seen = std::rc::Rc::new(std::cell::RefCell::new(Vec::new()));
        let record = std::rc::Rc::clone(&seen);
        fake.on_wait = Some(Box::new(move |waited| {
            record
                .borrow_mut()
                .push(fs::read_to_string(&hosts).unwrap().contains("relay9.example.com"));
            if waited == 1 {
                let connection = rusqlite::Connection::open(&database).unwrap();
                connection
                    .execute(
                        "INSERT INTO config (section, key, value) VALUES ('p2p', 'peer', 'relay9.example.com')",
                        [],
                    )
                    .unwrap();
            }
        }));
        run(&scratch.files, &mut fake);
        assert_eq!(*seen.borrow(), [false, true, true]);
    }

    #[test]
    fn the_block_is_rewritten_every_five_minutes_and_frpc_checked_every_thirty_seconds() {
        let scratch = Scratch::new();
        // 61 waits of 5 s: 305 s.
        let mut fake = Fake::new(&scratch.files, 61);
        let hosts = scratch.files.hosts.clone();
        let restored = std::rc::Rc::new(std::cell::RefCell::new(None));
        let record = std::rc::Rc::clone(&restored);
        fake.on_wait = Some(Box::new(move |waited| {
            if waited == 30 {
                // An edit that drops the block is undone at the next refresh.
                fs::write(&hosts, STOCK_HOSTS).unwrap();
            }
            if waited == 61 {
                *record.borrow_mut() = Some(resolves_nowhere(
                    &fs::read_to_string(&hosts).unwrap(),
                    "wiki.qidi3d.com",
                ));
            }
        }));
        run(&scratch.files, &mut fake);
        assert_eq!(*restored.borrow(), Some(true));
        assert_eq!(fake.calls.iter().filter(|call| call[0] == "is-active").count(), 11);
        // The first check, the refresh at 300 s, and the stop each list both families' routes.
        assert_eq!(
            fake.calls
                .iter()
                .filter(|call| call.get(2).map(String::as_str) == Some("show"))
                .count(),
            6
        );
    }

    #[test]
    fn a_refresh_starts_ip_only_when_the_kernels_routes_lack_one() {
        // The kernel's own route, one that refuses a network, and `refused`, as /proc/net/route lists them.
        let table = |refused: &[&str]| {
            let hex = |address: &str| {
                format!(
                    "{:08X}",
                    u32::from_ne_bytes(address.parse::<std::net::Ipv4Addr>().unwrap().octets())
                )
            };
            let mut table =
                String::from("Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n");
            table += &format!(
                "wlan0\t{}\t00000000\t0001\t0\t0\t600\t{}\t0\t0\t0\n",
                hex("192.168.1.0"),
                hex("255.255.255.0")
            );
            for address in refused {
                table += &format!("*\t{}\t00000000\t0205\t0\t0\t0\tFFFFFFFF\t0\t0\t0   \n", hex(address));
            }
            table
        };
        let scratch = Scratch::new();
        let routes = scratch.files.routes.clone();
        fs::write(&routes, table(ADDRESSES)).unwrap();
        // A route left from an earlier run, which only `ip` can tell is this service's.
        let mut fake = Fake::new(&scratch.files, 181);
        fake.routes.insert(("1.2.3.4".into(), ROUTE_PROTOCOL.into()));
        let calls = |fake: &Fake| fake.calls.iter().filter(|call| call[0].starts_with('-')).count();
        fake.on_wait = Some(Box::new(move |waited| {
            if waited == 100 {
                fs::write(&routes, table(&ADDRESSES[1..])).unwrap();
            }
        }));
        run(&scratch.files, &mut fake);
        // The first check lists both families, adds three and removes one; the refresh at 300 s finds all three in the
        // kernel's list; those at 600 and 900 s don't, so they list both families; and the stop lists and removes.
        assert_eq!(calls(&fake), 6 + 2 + 2 + 5);
        assert_eq!(fake.blocked(), BTreeSet::new());
    }

    #[test]
    fn a_database_put_in_the_others_place_is_read_and_both_stay_writable() {
        let scratch = Scratch::new();
        let mut database = Database::default();
        let peer = |settings: Option<Settings>| settings?.remove(&("p2p".into(), "peer".into()));
        scratch.set("p2p", "peer", "relay1.example.com");
        let path = scratch.files.database.clone();
        assert_eq!(peer(database.settings(&path)).as_deref(), Some("relay1.example.com"));
        // A commit takes the database to itself, so no lock may be left by the read before it.
        scratch.set("p2p", "peer", "relay2.example.com");
        assert_eq!(peer(database.settings(&path)).as_deref(), Some("relay2.example.com"));
        let restored = scratch.dir.join("restored.db");
        fs::copy(&path, &restored).unwrap();
        rusqlite::Connection::open(&restored)
            .unwrap()
            .execute("UPDATE config SET value = 'relay3.example.com' WHERE key = 'peer'", [])
            .unwrap();
        fs::rename(&restored, &path).unwrap();
        assert_eq!(peer(database.settings(&path)).as_deref(), Some("relay3.example.com"));
        scratch.set("p2p", "peer", "relay4.example.com");
        assert_eq!(peer(database.settings(&path)).as_deref(), Some("relay4.example.com"));
        // Gone, then written over with something else, then back.
        let kept = fs::read(&path).unwrap();
        fs::remove_file(&path).unwrap();
        assert_eq!(database.settings(&path), None);
        fs::write(
            &path,
            "not a database, but long enough to be taken for one's header page",
        )
        .unwrap();
        assert_eq!(database.settings(&path), None);
        fs::write(&path, kept).unwrap();
        assert_eq!(peer(database.settings(&path)).as_deref(), Some("relay4.example.com"));
    }

    #[test]
    fn with_systemds_records_frpc_is_asked_about_when_it_started_or_has_a_process() {
        let scratch = Scratch::new();
        let units = scratch.files.units.clone();
        let cgroup = scratch.files.frp_cgroup.clone();
        fs::create_dir_all(&units).unwrap();
        fs::create_dir_all(&cgroup).unwrap();
        // 111 waits of 5 s: 550 s.
        let mut fake = Fake::new(&scratch.files, 111);
        fake.on_wait = Some(Box::new(move |waited| {
            let link = units.join("invocation:frpc.service");
            match waited {
                // frpc starts, and starts again after it failed.
                10 => std::os::unix::fs::symlink("0e310872e1fb4d919f33d60733529c51", &link).unwrap(),
                30 => {
                    fs::remove_file(&link).unwrap();
                    std::os::unix::fs::symlink("2e246f05b1c04074a106a8f906e1f1b7", &link).unwrap();
                }
                // A process in its control group that outlives a stop.
                40 => fs::write(cgroup.join("cgroup.procs"), "4242\n").unwrap(),
                52 => fs::write(cgroup.join("cgroup.procs"), "").unwrap(),
                _ => {}
            }
        }));
        run(&scratch.files, &mut fake);
        // At the start, after each start, every 30 s while it has a process, and 5 minutes after the last.
        assert_eq!(fake.asked_at, [0.0, 50.0, 150.0, 200.0, 230.0, 530.0]);
    }

    #[test]
    fn qidis_frp_client_is_stopped_even_while_it_waits_to_restart() {
        let scratch = Scratch::new();
        let mut fake = Fake::new(&scratch.files, 1);
        fake.frpc = "activating".into();
        run(&scratch.files, &mut fake);
        assert!(fake.calls.contains(&vec!["stop".to_string(), FRP_UNIT.to_string()]));
        assert_eq!(fake.frpc, "inactive");
    }

    #[test]
    fn a_route_the_kernel_refuses_is_reported_and_the_rest_still_go_in() {
        let scratch = Scratch::new();
        let mut fake = Fake::new(&scratch.files, 1);
        fake.refuse = Some("203.107.6.88".into());
        run(&scratch.files, &mut fake);
        assert!(fake.first_wait.blocked.contains("8.149.135.149"));
        assert!(!fake.first_wait.blocked.contains("203.107.6.88"));
    }

    #[test]
    fn route_listings_give_network_addresses() {
        let listed = prohibited("prohibit 8.149.135.149 \nprohibit 10.1.2.0/24 metric 5\nunreachable 1.1.1.1\n");
        let listed: Vec<String> = listed.into_iter().map(|address| address.to_string()).collect();
        assert_eq!(listed, ["8.149.135.149", "10.1.2.0"]);
    }

    #[test]
    fn database_values_read_as_pythons_str() {
        assert_eq!(python_str(&SqlValue::Null), "");
        assert_eq!(python_str(&SqlValue::Integer(0)), "");
        assert_eq!(python_str(&SqlValue::Integer(7)), "7");
        assert_eq!(python_str(&SqlValue::Text("a:1".into())), "a:1");
        assert_eq!(python_str(&SqlValue::Real(1.5)), "1.5");
    }

    #[test]
    fn frps_server_is_read_from_its_config() {
        let scratch = Scratch::new();
        assert_eq!(frp_server(&scratch.files.frpc), "TEST");
        fs::write(&scratch.files.frpc, "[1]").unwrap();
        assert_eq!(frp_server(&scratch.files.frpc), "");
        fs::write(&scratch.files.frpc, "{").unwrap();
        assert_eq!(frp_server(&scratch.files.frpc), "");
        assert_eq!(frp_server(&scratch.dir.join("missing")), "");
    }
}
