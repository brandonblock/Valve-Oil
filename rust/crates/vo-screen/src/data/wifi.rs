//! The printer's Wi-Fi from the status service (`GET api/wifi`, `POST api/wifi-scan`, `POST api/wifi-join`), read as
//! VO UI's `components/settings/wifi.ts` reads it: a body it doesn't understand is no answer, and a network without a
//! name is left out.

use super::vo_status::{blockers, Blocker};
use serde_json::Value;

/// How often the screen asks again while a scan or a join runs.
pub const POLL_SECS: f64 = 2.0;
/// The longest password the keyboard takes, as VO UI's field.
pub const MAX_PASSWORD: usize = 128;

#[derive(Clone, Debug, PartialEq, Default)]
pub struct Link {
    pub present: bool,
    pub up: bool,
    pub address: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Default)]
pub struct Network {
    pub ssid: String,
    /// MHz.
    pub frequency: Option<i64>,
    /// dBm.
    pub signal: Option<i64>,
    /// `open`, `wep`, `wpa`, or `enterprise`.
    pub security: Option<String>,
    pub current: bool,
}

#[derive(Clone, Debug, PartialEq, Default)]
pub struct Join {
    /// `idle`, `joining`, `joined`, or `failed`.
    pub state: String,
    pub ssid: Option<String>,
    pub finished_at: Option<String>,
    pub outcome: Option<String>,
    pub error: Option<String>,
    pub address: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Default)]
pub struct Wifi {
    pub adapter: bool,
    pub wifi: Link,
    pub ethernet: Link,
    /// `idle`, `scanning`, `done`, or `failed`.
    pub scan_state: String,
    pub scan_error: Option<String>,
    pub current: Option<Network>,
    pub networks: Vec<Network>,
    pub join: Join,
    pub scan_allowed: bool,
    pub blocked_by: Vec<Blocker>,
}

fn opt_text(v: &Value) -> Option<String> {
    v.as_str().filter(|s| !s.is_empty()).map(String::from)
}

fn link(v: &Value) -> Link {
    Link {
        present: v["present"] == Value::Bool(true),
        up: v["up"] == Value::Bool(true),
        address: opt_text(&v["address"]),
    }
}

fn network(v: &Value) -> Option<Network> {
    let ssid = opt_text(&v["ssid"])?;
    Some(Network {
        ssid,
        frequency: v["frequency"].as_i64(),
        signal: v["signal"].as_i64(),
        security: v["security"].as_str().filter(|s| ["open", "wep", "wpa", "enterprise"].contains(s)).map(String::from),
        current: v["current"] == Value::Bool(true),
    })
}

fn one_of(v: &Value, choices: &[&str], fallback: &str) -> String {
    v.as_str().filter(|s| choices.contains(s)).unwrap_or(fallback).to_string()
}

/// The service's Wi-Fi body, or None when it isn't one.
pub fn parse(v: &Value) -> Option<Wifi> {
    let adapter = v["adapter"].as_bool()?;
    let scan = &v["scan"];
    if !scan.is_object() {
        return None;
    }
    let join = &v["join"];
    Some(Wifi {
        adapter,
        wifi: link(&v["wifi"]),
        ethernet: link(&v["ethernet"]),
        scan_state: one_of(&scan["state"], &["idle", "scanning", "done", "failed"], "idle"),
        scan_error: opt_text(&scan["error"]),
        current: network(&scan["current"]),
        networks: scan["networks"].as_array().into_iter().flatten().filter_map(network).collect(),
        join: Join {
            state: one_of(&join["state"], &["idle", "joining", "joined", "failed"], "idle"),
            ssid: opt_text(&join["ssid"]),
            finished_at: opt_text(&join["finished_at"]),
            outcome: join["outcome"]
                .as_str()
                .filter(|s| ["joined", "wrong_password", "not_found", "timed_out", "no_address", "failed"].contains(s))
                .map(String::from),
            error: opt_text(&join["error"]),
            address: opt_text(&join["address"]),
        },
        scan_allowed: v["scan_allowed"] == Value::Bool(true),
        blocked_by: blockers(&v["blocked_by"]),
    })
}

/// Signal bars, 0 to 4, from a level in dBm.
pub fn bars(signal: Option<i64>) -> u8 {
    match signal {
        None => 0,
        Some(s) if s >= -55 => 4,
        Some(s) if s >= -65 => 3,
        Some(s) if s >= -75 => 2,
        Some(s) if s >= -85 => 1,
        _ => 0,
    }
}

/// "2.4 GHz", "5 GHz", or "6 GHz".
pub fn band(frequency: Option<i64>) -> Option<&'static str> {
    Some(match frequency? {
        f if f < 3000 => "2.4 GHz",
        f if f < 5925 => "5 GHz",
        _ => "6 GHz",
    })
}

/// Whether the screen joins the network: not the one the printer is on, and open or WPA, as VO UI's `joinable`.
pub fn joinable(n: &Network) -> bool {
    !n.current && matches!(n.security.as_deref(), Some("open") | Some("wpa"))
}

/// Why a WPA password can't be one (VO UI's `wifiPasswordProblem`), in VO UI's words.
pub fn password_problem(password: &str) -> Option<&'static str> {
    if password.len() == 64 && password.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let n = password.chars().count();
    if !(8..=63).contains(&n) {
        return Some("A Wi-Fi password has 8 to 63 characters.");
    }
    if !password.bytes().all(|b| (0x20..=0x7e).contains(&b)) {
        return Some("A Wi-Fi password has only letters without accents, digits, spaces, and symbols.");
    }
    None
}

/// Why scanning and joining aren't available, in VO UI's words.
pub fn blocked_text(blocked_by: &[Blocker]) -> String {
    blocked_by
        .iter()
        .map(|b| match b.code.as_str() {
            "scan_running" => "A scan is running.".to_string(),
            "join_running" => "A network is being joined.".to_string(),
            "no_wifi_adapter" => "This printer has no Wi-Fi adapter.".to_string(),
            "printing" => "A print is running or paused. Wi-Fi isn't scanned or joined until it finishes.".to_string(),
            "printer_state_unknown" => {
                "Klipper hasn't said whether a print is running. Scanning and joining are available once it does."
                    .to_string()
            }
            _ => format!("Scanning and joining aren't available now: {}.", b.message),
        })
        .collect::<Vec<_>>()
        .join(" ")
}

/// A finished join's outcome, in VO UI's words, and whether it worked.
pub fn join_outcome(j: &Join) -> (String, bool) {
    let ssid = j.ssid.as_deref().unwrap_or("");
    if j.state == "joined" {
        return match &j.address {
            Some(a) => (format!("Joined {ssid}. The printer's address there is {a}."), true),
            None => (format!("Joined {ssid}."), true),
        };
    }
    let text = match j.outcome.as_deref() {
        Some("wrong_password") => format!("{ssid} didn't accept the password. The printer stayed on its network."),
        Some("not_found") => format!("The printer couldn't find {ssid}. It stayed on its network."),
        Some("timed_out") => format!("The printer didn't connect to {ssid} in time. It stayed on its network."),
        Some("no_address") => format!("{ssid} didn't give the printer an address. It stayed on its network."),
        _ => format!("{ssid} wasn't joined. {}", j.error.as_deref().unwrap_or("")).trim_end().to_string(),
    };
    (text, false)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn reads_the_body() {
        let w = parse(&json!({
            "adapter": true,
            "wifi": {"present": true, "up": true, "address": "192.168.1.166"},
            "ethernet": {"present": false},
            "scan": {"state": "done", "current": {"ssid": "Workshop", "frequency": 5180, "signal": -50, "security": "wpa"},
                     "networks": [{"ssid": "Workshop", "frequency": 5180, "signal": -50, "security": "wpa", "current": true},
                                  {"ssid": "", "signal": -40}, {"ssid": "Guest", "frequency": 2412, "signal": -70, "security": "open"}]},
            "join": {"state": "idle"},
            "scan_allowed": true, "blocked_by": [],
        }))
        .unwrap();
        assert_eq!(w.networks.len(), 2);
        assert_eq!(band(w.networks[0].frequency), Some("5 GHz"));
        assert_eq!(bars(w.networks[1].signal), 2);
        assert!(!joinable(&w.networks[0]));
        assert!(joinable(&w.networks[1]));
        assert!(parse(&json!({"adapter": true})).is_none());
    }

    #[test]
    fn passwords() {
        assert!(password_problem("short").is_some());
        assert!(password_problem("long enough").is_none());
        assert!(password_problem(&"a".repeat(64)).is_none());
        assert!(password_problem(&"z".repeat(64)).is_some());
        assert!(password_problem("pässword1").is_some());
    }
}
