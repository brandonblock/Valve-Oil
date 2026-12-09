//! The LAN announcements QIDI Studio and QIDI's phone app find the printer by, sent as QIDI's app sent them.
//!
//! While the printer has an IPv4 address, the SSDP sender sends a NOTIFY every 5 seconds from UDP port 1900,
//! alternating between broadcast to port 5729 and multicast to 239.255.255.250 port 5863, starting with the broadcast.
//! It names the Wi-Fi address and MAC address when Wi-Fi has an address, else Ethernet's. Like the app, it takes the
//! packet's values when the network comes up or changes rather than for each packet; it also takes them when the agent
//! connects to Moonraker. The interfaces are polled every few seconds. Valve Oil keeps the printer off QIDI's cloud, so
//! the packet says it isn't linked to a QIDI account or connected to QIDI's cloud, as the app said for a printer never
//! linked, with QIDI's LAN-only mode on.
//!
//! While Wi-Fi has an IPv4 address, the mkswifi responder listens on UDP port 8989 and answers any datagram containing
//! "mkswifi" with the app's one-line reply. That reply carries a MAC address QIDI compiled into every app build, not
//! the printer's, and this keeps it so that QIDI's software sees the same reply.
//!
//! Sockets are opened again after the network goes down and comes back, and a send or bind that fails is tried again
//! on the next round.

use std::io;
use std::net::{Ipv4Addr, SocketAddrV4, UdpSocket};
use std::os::fd::FromRawFd;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use vo_common::{clock, net, paths};

use super::Agent;

pub const OBJECTS: &[(&str, &[&str])] = &[("print_stats", &["state"])];

const SSDP_PORT: u16 = 1900;
const SSDP_TARGETS: [(Ipv4Addr, u16); 2] = [
    (Ipv4Addr::new(255, 255, 255, 255), 5729),
    (Ipv4Addr::new(239, 255, 255, 250), 5863),
];
const SSDP_SECONDS: f64 = 5.0;
const MKSWIFI_PORT: u16 = 8989;
const MKSWIFI_POLL_SECONDS: f64 = 3.0;
const MKSWIFI_REQUEST_BYTES: usize = 1023;
/// The app's constant, the same in every build and model.
const MKSWIFI_MAC: &str = "0A:BD:11:88:2F:3C";
const NO_IP: &str = "0.0.0.0";
const NO_MAC: &str = "00:00:00:00:00:00";
const SYS_NET: &str = "/sys/class/net";
const WIRELESS: &str = "/proc/net/wireless";

fn log(message: &str) {
    println!("vo_qidi_lan: {message}");
}

// ---- The printer's network ------------------------------------------------------------------------------------------

/// An interface's IPv4 address, or None without one or with only a link-local one.
fn ipv4_address(interface: &str) -> Option<Ipv4Addr> {
    let address = net::ipv4_address(interface).ok()?;
    (!address.is_unspecified() && !address.is_link_local()).then_some(address)
}

/// An interface's MAC address, upper-cased as the app sends it.
fn interface_mac(interface: &str) -> Option<String> {
    let text = std::fs::read_to_string(paths::host(&format!("{SYS_NET}/{interface}/address"))).ok()?;
    let address = text.trim().to_uppercase();
    (!address.is_empty()).then_some(address)
}

/// The app's Wi-Fi level from the signal strength: 3 at -55 dBm or better, 1 at -71 dBm or worse, else 2; 0 without a
/// reading.
fn wifi_signal() -> i64 {
    let Ok(bytes) = std::fs::read(paths::host(WIRELESS)) else {
        return 0;
    };
    for line in String::from_utf8_lossy(&bytes).lines() {
        let (name, rest) = line.split_once(':').unwrap_or((line, ""));
        if name.trim() != "wlan0" {
            continue;
        }
        let Some(mut level) = rest
            .split_whitespace()
            .nth(2)
            .and_then(|level| level.trim_end_matches('.').parse::<f64>().ok())
        else {
            return 0;
        };
        // Drivers that report an unsigned level.
        if level > 0.0 {
            level -= 256.0;
        }
        if level >= -55.0 {
            return 3;
        }
        return if level > -71.0 { 2 } else { 1 };
    }
    0
}

/// The model as the app shortens it in device names: MAX4, PLUS5, S5.
fn short_model(name: &str) -> &str {
    name.strip_prefix("QD_").unwrap_or(name)
}

fn default_alias(serial: &str) -> String {
    let first: String = serial.chars().take(3).collect();
    let characters: Vec<char> = serial.chars().collect();
    let last: String = characters[characters.len().saturating_sub(3)..].iter().collect();
    format!("3DP-{first}-{last}")
}

// ---- Sockets --------------------------------------------------------------------------------------------------------

fn check(result: libc::c_int) -> io::Result<()> {
    if result < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(())
    }
}

/// A UDP socket bound to `port` on every address, with SO_REUSEADDR and SO_BROADCAST, sending multicast from
/// `multicast_from` when given, as the app's.
fn udp_socket(port: u16, multicast_from: Option<Ipv4Addr>) -> io::Result<UdpSocket> {
    // SAFETY: a plain datagram socket, owned by the UdpSocket made from it below, or closed on an error.
    let fd = unsafe { libc::socket(libc::AF_INET, libc::SOCK_DGRAM, 0) };
    check(fd)?;
    // SAFETY: fd is the socket just opened, which this UdpSocket now owns and closes.
    let socket = unsafe { UdpSocket::from_raw_fd(fd) };
    let on: libc::c_int = 1;
    let size = std::mem::size_of::<libc::c_int>() as libc::socklen_t;
    // SAFETY: each option takes an int, given by pointer with its size.
    unsafe {
        check(libc::setsockopt(
            fd,
            libc::SOL_SOCKET,
            libc::SO_REUSEADDR,
            (&on as *const libc::c_int).cast(),
            size,
        ))?;
        check(libc::setsockopt(
            fd,
            libc::SOL_SOCKET,
            libc::SO_BROADCAST,
            (&on as *const libc::c_int).cast(),
            size,
        ))?;
    }
    if let Some(address) = multicast_from {
        let interface = libc::in_addr {
            s_addr: u32::from_ne_bytes(address.octets()),
        };
        // SAFETY: IP_MULTICAST_IF takes a struct in_addr, given by pointer with its size.
        unsafe {
            check(libc::setsockopt(
                fd,
                libc::IPPROTO_IP,
                libc::IP_MULTICAST_IF,
                (&interface as *const libc::in_addr).cast(),
                std::mem::size_of::<libc::in_addr>() as libc::socklen_t,
            ))?;
        }
    }
    let mut address: libc::sockaddr_in = unsafe { std::mem::zeroed() };
    address.sin_family = libc::AF_INET as libc::sa_family_t;
    address.sin_port = port.to_be();
    address.sin_addr = libc::in_addr { s_addr: 0 };
    #[cfg(any(target_os = "macos", target_os = "ios", target_os = "freebsd"))]
    {
        address.sin_len = std::mem::size_of::<libc::sockaddr_in>() as u8;
    }
    // SAFETY: a sockaddr_in for INADDR_ANY and the port, given by pointer with its size.
    unsafe {
        check(libc::bind(
            fd,
            (&address as *const libc::sockaddr_in).cast(),
            std::mem::size_of::<libc::sockaddr_in>() as libc::socklen_t,
        ))?;
    }
    Ok(socket)
}

// ---- SSDP -----------------------------------------------------------------------------------------------------------

#[derive(Clone, PartialEq)]
struct Fields {
    ip: String,
    mac: String,
    signal: i64,
    serial: String,
    model: String,
    name: String,
    status: String,
}

/// The app's NOTIFY, for the HOST it is sent to.
fn ssdp_packet(host: &str, fields: &Fields) -> Vec<u8> {
    let lines = [
        "NOTIFY * HTTP/1.1".to_string(),
        format!("HOST: {host}"),
        "Server: UPnP/1.0".to_string(),
        format!("Location: {}", fields.ip),
        "NT: urn:qiditech-com:device:3dprinter:1".to_string(),
        format!("USN: {}", fields.serial),
        "Cache-Control: max-age=1800".to_string(),
        format!("DevModel.qidi.com: {}", fields.model),
        format!("DevName.qidi.com: {}", fields.name),
        format!("DevMAC.qidi.com: {}", fields.mac),
        format!("DevSignal.qidi.com: {}", fields.signal),
        "DevConnect.qidi.com: false".to_string(),
        "DevBind.qidi.com: false".to_string(),
        format!("DevStatus.qidi.com: {}", fields.status),
    ];
    (lines.join("\r\n") + "\r\n\r\n").into_bytes()
}

/// Take the packet's values, as the app does when a network comes up.
fn refresh(agent: &Agent, wifi: Option<Ipv4Addr>, ethernet: Option<Ipv4Addr>) -> Fields {
    let (ip, mac, signal) = match (wifi, ethernet) {
        (Some(ip), _) => (
            ip.to_string(),
            interface_mac("wlan0").unwrap_or_else(|| NO_MAC.into()),
            wifi_signal(),
        ),
        (None, Some(ip)) => (
            ip.to_string(),
            interface_mac("eth0").unwrap_or_else(|| NO_MAC.into()),
            0,
        ),
        (None, None) => (NO_IP.to_string(), NO_MAC.to_string(), 0),
    };
    let serial = &agent.serial;
    let suffix: String = if serial.is_empty() {
        "000".into()
    } else {
        let characters: Vec<char> = serial.chars().collect();
        characters[characters.len().saturating_sub(3)..].iter().collect()
    };
    let mut inner = agent.lock();
    inner.ssdp_stale = false;
    Fields {
        ip,
        mac,
        signal,
        serial: if serial.is_empty() {
            "UNKNOWN".into()
        } else {
            serial.clone()
        },
        model: agent.name.clone(),
        name: format!("3DP-{}-{suffix}", short_model(&agent.name)),
        status: inner
            .print_state()
            .filter(|state| !state.is_empty())
            .unwrap_or("standby")
            .to_string(),
    }
}

fn ssdp(agent: Arc<Agent>) {
    let mut network: Option<(Option<Ipv4Addr>, Option<Ipv4Addr>)> = None;
    let mut socket: Option<UdpSocket> = None;
    let mut fields: Option<Fields> = None;
    let mut sent = 0usize;
    loop {
        let current = (ipv4_address("wlan0"), ipv4_address("eth0"));
        let (wifi, ethernet) = current;
        let up = wifi.is_some() || ethernet.is_some();
        let stale = agent.lock().ssdp_stale;
        if Some(current) != network || (up && stale) {
            let address = wifi.or(ethernet).map(|address| address.to_string());
            let changed_ip = fields
                .as_ref()
                .is_some_and(|fields| address.as_deref() != Some(fields.ip.as_str()));
            network = Some(current);
            if up {
                fields = Some(refresh(&agent, wifi, ethernet));
                if socket.is_some() && changed_ip {
                    socket = None;
                }
            } else if socket.is_some() {
                log("SSDP notify stopped: no network");
                socket = None;
                sent = 0;
            }
        }
        if let (true, None, Some(values)) = (up, &socket, &fields) {
            let from = values.ip.parse::<Ipv4Addr>().ok().filter(|ip| !ip.is_unspecified());
            match udp_socket(SSDP_PORT, from) {
                Ok(opened) => {
                    log(&format!(
                        "SSDP notify started: ip={}, model={}, signal={}",
                        values.ip, values.model, values.signal
                    ));
                    socket = Some(opened);
                }
                Err(error) => log(&format!("SSDP socket unavailable: {error}")),
            }
        }
        if let (Some(opened), Some(values)) = (&socket, &fields) {
            let (host, port) = SSDP_TARGETS[sent % SSDP_TARGETS.len()];
            // A send that fails is tried again next round, as the app's.
            let _ = opened.send_to(&ssdp_packet(&host.to_string(), values), SocketAddrV4::new(host, port));
            sent += 1;
        }
        thread::sleep(clock::seconds(SSDP_SECONDS));
    }
}

// ---- mkswifi --------------------------------------------------------------------------------------------------------

fn alias(agent: &Agent) -> String {
    let default = default_alias(&agent.serial);
    match agent.config_get("user", "alias", json!(default)) {
        Ok(Value::String(alias)) if !alias.is_empty() => alias,
        _ => default,
    }
}

fn reply(agent: &Agent, socket: &UdpSocket, to: std::net::SocketAddr, ip: Option<Ipv4Addr>) {
    let alias = alias(agent);
    let text = [
        format!("mkswifi:{}", short_model(&agent.name)),
        MKSWIFI_MAC.to_string(),
        ip.map(|ip| ip.to_string()).unwrap_or_default(),
        "moonraker".into(),
        "ready".into(),
        "ASCSDS".into(),
        "wifi".into(),
        agent.serial.clone(),
        alias,
    ]
    .join(",");
    let _ = socket.send_to(text.as_bytes(), to);
}

fn mkswifi(agent: Arc<Agent>) {
    let mut socket: Option<Arc<UdpSocket>> = None;
    // Only a request's start is looked at; the rest of a longer datagram is dropped as it is read.
    let mut buffer = [0u8; MKSWIFI_REQUEST_BYTES];
    loop {
        let ip = ipv4_address("wlan0");
        match (ip, &socket) {
            (Some(_), None) => match udp_socket(MKSWIFI_PORT, None) {
                Ok(opened) => {
                    log(&format!("mkswifi discovery listening on port {MKSWIFI_PORT}"));
                    socket = Some(Arc::new(opened));
                }
                Err(error) => log(&format!("mkswifi socket unavailable: {error}")),
            },
            (None, Some(_)) => {
                log("mkswifi discovery stopped: Wi-Fi has no address");
                socket = None;
            }
            _ => {}
        }
        let until = Instant::now() + clock::seconds(MKSWIFI_POLL_SECONDS);
        let Some(listening) = &socket else {
            thread::sleep(until.saturating_duration_since(Instant::now()));
            continue;
        };
        loop {
            let left = until.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            let _ = listening.set_read_timeout(Some(left.max(Duration::from_millis(1))));
            let Ok((count, from)) = listening.recv_from(&mut buffer) else {
                continue;
            };
            let request = &buffer[..count.min(MKSWIFI_REQUEST_BYTES)];
            if request.windows(7).any(|window| window == b"mkswifi") {
                log(&format!(
                    "Received mkswifi discovery request from {}:{}",
                    from.ip(),
                    from.port()
                ));
                let agent = Arc::clone(&agent);
                let answering = Arc::clone(listening);
                thread::spawn(move || reply(&agent, &answering, from, ip));
            }
        }
    }
}

pub fn start(agent: &Arc<Agent>) {
    let sender = Arc::clone(agent);
    thread::spawn(move || ssdp(sender));
    let responder = Arc::clone(agent);
    thread::spawn(move || mkswifi(responder));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_notify_is_the_apps() {
        let fields = Fields {
            ip: "192.168.1.50".into(),
            mac: "AA:BB:CC:00:00:01".into(),
            signal: 2,
            serial: "ABC0123456789DEF".into(),
            model: "QD_MAX4".into(),
            name: "3DP-MAX4-DEF".into(),
            status: "printing".into(),
        };
        assert_eq!(
            String::from_utf8(ssdp_packet("255.255.255.255", &fields)).unwrap(),
            "NOTIFY * HTTP/1.1\r\nHOST: 255.255.255.255\r\nServer: UPnP/1.0\r\nLocation: 192.168.1.50\r\n\
             NT: urn:qiditech-com:device:3dprinter:1\r\nUSN: ABC0123456789DEF\r\nCache-Control: max-age=1800\r\n\
             DevModel.qidi.com: QD_MAX4\r\nDevName.qidi.com: 3DP-MAX4-DEF\r\nDevMAC.qidi.com: AA:BB:CC:00:00:01\r\n\
             DevSignal.qidi.com: 2\r\nDevConnect.qidi.com: false\r\nDevBind.qidi.com: false\r\n\
             DevStatus.qidi.com: printing\r\n\r\n"
        );
        assert_eq!(default_alias("ABC0123456789DEF"), "3DP-ABC-DEF");
        assert_eq!(short_model("QD_PLUS5"), "PLUS5");
        assert_eq!(short_model("S5"), "S5");
    }
}
