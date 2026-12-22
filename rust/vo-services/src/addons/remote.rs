//! The remote-access add-ons' state for the page, and their own actions: OctoEverywhere through its plugin's local
//! status and OctoEverywhere's service, Obico from its files ([`super::obico`]), and Tailscale and ZeroTier through the
//! local APIs their CLIs use, or through the CLIs, which also make the changes.

use std::io::{Read, Write};
use std::net::TcpStream;
use std::os::unix::net::UnixStream;
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Map, Value};
use vo_common::{clock, command, paths, pytext};
use vo_moonraker::http::Client;

use super::{log, obico, web, Refusal};

const OCTOEVERYWHERE_STATUS: &str = "http://127.0.0.1:7132";
const OCTOEVERYWHERE_LINK_URL: &str = "https://octoeverywhere.com/getstarted?printerid=";
const OCTOEVERYWHERE_SHORTCODE: &str = "https://octoeverywhere.com/api/shortcode/create";
const OCTOEVERYWHERE_PRINTER_INFO: &str = "https://octoeverywhere.com/api/printer/info";
const OCTOEVERYWHERE_CODE_PAGE: &str = "https://octoeverywhere.com/code";
/// OctoEverywhere's CDN refuses some clients' default User-Agent.
const OCTOEVERYWHERE_AGENT: &str = "Valve-Oil-addons";
const OCTOEVERYWHERE_UNAVAILABLE: &str = "OctoEverywhere isn't answering yet. It can take a minute after starting.";
const OCTOEVERYWHERE_NO_CODE: &str = "OctoEverywhere didn't return a link code. Use Link account instead.";
const OCTOEVERYWHERE_TIMEOUT: Duration = Duration::from_secs(10);
/// How often OctoEverywhere's service is asked whether the printer is on an account, while the plugin says it isn't.
const LINK_CHECK_SECONDS: f64 = 20.0;

const TAILSCALE_CLI: &str = "/home/qidi/vo-addons/tailscale/app/tailscale";
const TAILSCALE_SOCKET: &str = "/home/qidi/vo-addons/tailscale-data/tailscaled.sock";
/// How long a login waits for Tailscale's server to hand tailscaled a new sign-in address.
const TAILSCALE_LOGIN_WAIT: f64 = 12.0;
const TAILSCALE_UNAVAILABLE: &str = "Tailscale isn't answering yet. It can take a few seconds after starting.";

const ZEROTIER_PROGRAM: &str = "/home/qidi/vo-addons/zerotier/app/zerotier-one";
/// ZeroTier's home: its identity, networks, and the token for its local API, which `zerotier-one -q` reads.
const ZEROTIER_HOME: &str = "/home/qidi/vo-addons/zerotier-data";
const ZEROTIER_UNAVAILABLE: &str = "ZeroTier isn't answering yet. It can take a few seconds after starting.";

/// How long Tailscale and ZeroTier have to answer on their local APIs before their CLIs are asked.
const LOCAL_TIMEOUT: Duration = Duration::from_secs(2);
/// The most of a local API's answer read, as zerotier-one's CLI reads.
const LOCAL_ANSWER_LIMIT: u64 = 16 * 1024 * 1024;

/// How long Tailscale's and ZeroTier's state is kept for the page, from when they answered: longer than its 10 s poll,
/// so each is asked at most every other poll, and another viewer or the faster polls while a change runs don't ask them
/// again. When only its CLI answers, each start of a Go CLI costs the printer a moment of CPU and memory.
const CLI_STATUS_SECONDS: f64 = 25.0;

static CLI_STATUS: Mutex<Vec<(&'static str, Instant, Value)>> = Mutex::new(Vec::new());

/// An installed add-on's state for the page, for those that have one.
pub fn status(addon: &str) -> Option<Value> {
    match addon {
        "octoeverywhere" => Some(octoeverywhere_status()),
        "obico" => Some(obico::status()),
        "tailscale" => Some(kept("tailscale", tailscale_status)),
        "zerotier" => Some(kept("zerotier", zerotier_status)),
        _ => None,
    }
}

/// `read()`, or its answer from the last poll.
fn kept(addon: &'static str, read: fn() -> Value) -> Value {
    let now = Instant::now();
    {
        let cache = CLI_STATUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if let Some((_, _, value)) = cache.iter().find(|(name, until, _)| *name == addon && now < *until) {
            return value.clone();
        }
    }
    let value = read();
    let mut cache = CLI_STATUS.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    cache.retain(|(name, _, _)| *name != addon);
    cache.push((
        addon,
        Instant::now() + clock::seconds(CLI_STATUS_SECONDS),
        value.clone(),
    ));
    value
}

/// Forget the kept state, after something changed it: an add-on's action, or an add-on change.
pub fn forget() {
    CLI_STATUS
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
        .clear();
    super::catalog::forget_service_states();
}

/// An add-on's own action, answered here rather than run as an add-on change; None for any other.
pub fn action(addon: &str, action: &str, body: &Map<String, Value>) -> Option<Result<Value, Refusal>> {
    let answer = answer_action(addon, action, body);
    if answer.is_some() {
        forget();
    }
    answer
}

fn answer_action(addon: &str, action: &str, body: &Map<String, Value>) -> Option<Result<Value, Refusal>> {
    Some(match (addon, action) {
        ("octoeverywhere", "link-code") => octoeverywhere_link_code(),
        ("tailscale", "login") => tailscale_login(),
        ("tailscale", "logout") => tailscale_logout(),
        ("zerotier", "join") => zerotier_network(body).and_then(|network| zerotier_change("join", &network)),
        ("zerotier", "leave") => zerotier_network(body).and_then(|network| zerotier_change("leave", &network)),
        _ => return None,
    })
}

/// The JSON a 200 answer to `GET path` carries, from the local API on `stream` that an add-on's CLI asks too. It is
/// asked as HTTP/1.0, so the answer is whole when the connection closes.
fn local_json(mut stream: impl Read + Write, path: &str, header: &str) -> Option<Value> {
    let request = format!("GET {path} HTTP/1.0\r\n{header}\r\n\r\n");
    stream.write_all(request.as_bytes()).ok()?;
    let mut answer = Vec::new();
    stream.take(LOCAL_ANSWER_LIMIT).read_to_end(&mut answer).ok()?;
    let body = answer.windows(4).position(|window| window == b"\r\n\r\n")? + 4;
    if answer.split(|byte| *byte == b' ').nth(1) != Some(b"200") {
        return None;
    }
    serde_json::from_slice(&answer[body..]).ok()
}

// ---- Python's view of JSON values -----------------------------------------------------------------------------------

/// Python's truth of a JSON value.
fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(value)) => *value,
        Some(Value::Number(number)) => number.as_f64() != Some(0.0),
        Some(Value::String(text)) => !text.is_empty(),
        Some(Value::Array(items)) => !items.is_empty(),
        Some(Value::Object(map)) => !map.is_empty(),
    }
}

/// Python's `str()` of a JSON value.
fn python_str(value: &Value) -> String {
    match value {
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        Value::String(text) => text.clone(),
        Value::Number(number) => match (number.as_i64(), number.as_u64(), number.as_f64()) {
            (Some(value), _, _) => value.to_string(),
            (_, Some(value), _) => value.to_string(),
            (_, _, Some(value)) => vo_common::pyjson::float_repr(value),
            _ => number.to_string(),
        },
        other => vo_common::pyjson::dumps(other),
    }
}

/// The strings among what Python's `for item in value or []` goes through.
fn strings(value: Option<&Value>) -> Vec<Value> {
    match value {
        Some(Value::Array(items)) => items.iter().filter(|item| item.is_string()).cloned().collect(),
        Some(Value::String(text)) => text.chars().map(|character| json!(character.to_string())).collect(),
        Some(Value::Object(map)) => map.keys().map(|key| json!(key)).collect(),
        _ => Vec::new(),
    }
}

// ---- OctoEverywhere -------------------------------------------------------------------------------------------------

/// Whether OctoEverywhere's service has the printer on an account. The plugin learns that only when it connects to
/// OctoEverywhere, so it keeps saying it isn't linked after the account is linked. While it says so, this asks
/// OctoEverywhere's service in the background, at most every LINK_CHECK_SECONDS, and a status read takes the last
/// answer.
#[derive(Default)]
struct Link {
    printer_id: Option<String>,
    linked: bool,
    checked: Option<Instant>,
    checking: bool,
}

fn link() -> &'static Mutex<Link> {
    static LINK: OnceLock<Mutex<Link>> = OnceLock::new();
    LINK.get_or_init(|| Mutex::new(Link::default()))
}

fn linked(printer_id: &str) -> bool {
    let mut link = link().lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if link.printer_id.as_deref() != Some(printer_id) {
        *link = Link {
            printer_id: Some(printer_id.to_string()),
            checking: link.checking,
            ..Link::default()
        };
    }
    let due = link
        .checked
        .is_none_or(|checked| checked.elapsed() >= clock::seconds(LINK_CHECK_SECONDS));
    if !link.checking && due {
        link.checking = true;
        let printer_id = printer_id.to_string();
        thread::spawn(move || check_link(printer_id));
    }
    link.linked
}

fn check_link(printer_id: String) {
    let answer = web::post_json(
        OCTOEVERYWHERE_PRINTER_INFO,
        &json!({"Id": printer_id}),
        OCTOEVERYWHERE_AGENT,
        OCTOEVERYWHERE_TIMEOUT,
    );
    let linked = match answer {
        Ok(answer) => match answer.get("Result").map(|result| result.get("HasOwners")) {
            Some(Some(owners)) => Some(owners == &json!(true)),
            _ => {
                log("OctoEverywhere printer info failed: 'HasOwners'");
                None
            }
        },
        Err(error) => {
            log(&format!("OctoEverywhere printer info failed: {error}"));
            None
        }
    };
    let mut link = link().lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if link.printer_id.as_deref() == Some(printer_id.as_str()) {
        if let Some(linked) = linked {
            link.linked = linked;
        }
        link.checked = Some(Instant::now());
    }
    link.checking = false;
}

fn octoeverywhere_status() -> Value {
    let answer = Client::new(&vo_common::net::local(OCTOEVERYWHERE_STATUS)).get_json("/", Duration::from_secs(2));
    let Some(data) = answer.ok().and_then(|data| data.as_object().cloned()) else {
        return json!({"unavailable": OCTOEVERYWHERE_UNAVAILABLE});
    };
    let Some(printer_id) = data.get("PluginId").map(python_str) else {
        return json!({"unavailable": OCTOEVERYWHERE_UNAVAILABLE});
    };
    let account_linked = truthy(data.get("IsAccountLinked")) || linked(&printer_id);
    json!({
        "connected": truthy(data.get("IsConnectedToOctoEverywhere")),
        "printer_connected": truthy(data.get("IsConnectedToPrinter")),
        "linked": account_linked,
        "printer_id": printer_id,
        "link_url": format!("{OCTOEVERYWHERE_LINK_URL}{printer_id}"),
    })
}

fn octoeverywhere_link_code() -> Result<Value, Refusal> {
    let status = octoeverywhere_status();
    let Some(printer_id) = status.get("printer_id").and_then(Value::as_str) else {
        return Err(Refusal::status(502, OCTOEVERYWHERE_UNAVAILABLE));
    };
    let no_code = || Refusal::status(502, OCTOEVERYWHERE_NO_CODE);
    let answer = web::post_json(
        OCTOEVERYWHERE_SHORTCODE,
        &json!({"Type": 1, "PrinterId": printer_id}),
        OCTOEVERYWHERE_AGENT,
        OCTOEVERYWHERE_TIMEOUT,
    )
    .map_err(|error| {
        log(&format!("OctoEverywhere link code failed: {error}"));
        no_code()
    })?;
    let result = answer.get("Result").and_then(Value::as_object).ok_or_else(no_code)?;
    let code = result.get("Code").map(python_str).ok_or_else(no_code)?;
    let expires = match result.get("ValidForSeconds") {
        Some(Value::String(text)) => pytext::parse_int(text),
        Some(Value::Bool(value)) => Some(i128::from(*value)),
        Some(Value::Number(number)) => number.as_i64().map(i128::from).or_else(|| {
            number
                .as_f64()
                .filter(|value| value.is_finite())
                .map(|value| value.trunc() as i128)
        }),
        _ => None,
    };
    match expires {
        Some(expires) if !code.is_empty() && expires > 0 => {
            Ok(json!({"code": code, "url": OCTOEVERYWHERE_CODE_PAGE, "expires_in": expires as i64}))
        }
        _ => {
            log("OctoEverywhere link code failed: no code in its answer");
            Err(no_code())
        }
    }
}

// ---- Tailscale ------------------------------------------------------------------------------------------------------

fn tailscale_socket() -> String {
    format!("--socket={}", paths::host(TAILSCALE_SOCKET).display())
}

fn tailscale(args: &[&str], timeout: Duration) -> std::io::Result<command::Output> {
    let socket = tailscale_socket();
    let mut all = vec![socket.as_str()];
    all.extend_from_slice(args);
    command::run_merged(&paths::host(TAILSCALE_CLI), &all, timeout)
}

/// tailscaled's status from its socket, which `tailscale status --json --peers=false` prints as it comes.
fn tailscale_local() -> Option<Value> {
    let socket = UnixStream::connect(paths::host(TAILSCALE_SOCKET)).ok()?;
    socket.set_read_timeout(Some(LOCAL_TIMEOUT)).ok()?;
    socket.set_write_timeout(Some(LOCAL_TIMEOUT)).ok()?;
    // tailscaled refuses any other host.
    local_json(socket, "/localapi/v0/status?peers=false", "Host: local-tailscaled.sock")
}

/// tailscaled's status from the CLI, for when its socket doesn't answer.
fn tailscale_cli() -> Option<Value> {
    let output = tailscale(&["status", "--json", "--peers=false"], Duration::from_secs(5)).ok()?;
    if output.timed_out {
        return None;
    }
    serde_json::from_str(&output.stdout).ok()
}

/// What tailscaled says, when it answers with a backend state.
fn tailscale_state() -> Option<Map<String, Value>> {
    let data = tailscale_local().or_else(tailscale_cli)?;
    data.as_object()
        .filter(|data| data.get("BackendState").is_some_and(Value::is_string))
        .cloned()
}

/// A sign-in address tailscaled gave, if it is an http or https address of printable characters.
fn tailscale_login_url(data: &Map<String, Value>) -> Option<String> {
    let url = data.get("AuthURL")?.as_str()?;
    let rest = url.strip_prefix("https://").or_else(|| url.strip_prefix("http://"))?;
    ((1..=300).contains(&rest.len()) && rest.bytes().all(|byte| (b'!'..=b'~').contains(&byte))).then(|| url.to_string())
}

fn tailscale_status() -> Value {
    match tailscale_state() {
        Some(data) => tailscale_answer(&data),
        None => json!({"unavailable": TAILSCALE_UNAVAILABLE}),
    }
}

fn tailscale_answer(data: &Map<String, Value>) -> Value {
    let state = data["BackendState"].as_str().unwrap_or("");
    let empty = Map::new();
    let node = data.get("Self").and_then(Value::as_object).unwrap_or(&empty);
    let tailnet = data.get("CurrentTailnet").and_then(Value::as_object).unwrap_or(&empty);
    let text = |value: Option<&Value>| {
        if truthy(value) {
            python_str(value.unwrap())
        } else {
            String::new()
        }
    };
    let problems: Vec<Value> = if state == "Running" {
        strings(data.get("Health")).into_iter().take(5).collect()
    } else {
        Vec::new()
    };
    let mut result = Map::new();
    // NeedsLogin, NeedsMachineAuth (waiting for approval in the tailnet's admin console), Stopped, Starting, Running.
    result.insert("state".into(), json!(state));
    result.insert("connected".into(), json!(state == "Running"));
    result.insert("name".into(), json!(text(node.get("DNSName")).trim_end_matches('.')));
    result.insert("addresses".into(), json!(strings(data.get("TailscaleIPs"))));
    result.insert("tailnet".into(), json!(text(tailnet.get("Name"))));
    result.insert(
        "key_expiry".into(),
        node.get("KeyExpiry")
            .filter(|value| value.is_string())
            .cloned()
            .unwrap_or(Value::Null),
    );
    // What tailscaled reports wrong while connected; before that it only says it is stopped or starting.
    result.insert("problems".into(), json!(problems));
    if state == "NeedsLogin" {
        result.insert("login_url".into(), json!(tailscale_login_url(data)));
    }
    Value::Object(result)
}

/// Connect the printer to a tailnet: a sign-in address for a printer that isn't logged in, or reconnect one that is.
fn tailscale_login() -> Result<Value, Refusal> {
    let data = tailscale_state().ok_or_else(|| Refusal::status(502, TAILSCALE_UNAVAILABLE))?;
    if data["BackendState"] != "NeedsLogin" {
        // Logged in but stopped, as after `tailscale down`: bring it back up with its settings as they are.
        let output = tailscale(&["up", "--timeout=10s"], Duration::from_secs(15))
            .ok()
            .filter(|output| !output.timed_out)
            .ok_or_else(|| Refusal::status(502, "Tailscale didn't connect."))?;
        if !output.success() {
            log(&format!("tailscale up failed: {}", pytext::strip(&output.stdout)));
            return Err(Refusal::status(
                502,
                "Tailscale didn't connect. Run `tailscale up` over SSH to see why.",
            ));
        }
        return Ok(tailscale_status());
    }
    // `tailscale login` asks for a new sign-in address and then waits for the sign-in; the address stays valid after it
    // gives up, so it is left to time out while the page shows the address.
    let previous = tailscale_login_url(&data);
    let mut login = Command::new(paths::host(TAILSCALE_CLI));
    login
        .args([tailscale_socket().as_str(), "login", "--timeout=30s"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());
    // SAFETY: setsid(2) is async-signal-safe and touches no memory.
    unsafe {
        login.pre_exec(|| {
            if libc::setsid() < 0 {
                return Err(std::io::Error::last_os_error());
            }
            Ok(())
        });
    }
    let mut child = login.spawn().map_err(|_| Refusal::status(502, TAILSCALE_UNAVAILABLE))?;
    thread::spawn(move || child.wait());
    let deadline = Instant::now() + clock::seconds(TAILSCALE_LOGIN_WAIT);
    while Instant::now() < deadline {
        thread::sleep(clock::seconds(0.5));
        let Some(data) = tailscale_state() else {
            continue;
        };
        let url = tailscale_login_url(&data);
        if data["BackendState"] != "NeedsLogin" || (url.is_some() && url != previous) {
            return Ok(tailscale_status());
        }
    }
    Err(Refusal::status(
        502,
        "Tailscale's server didn't answer. Check the printer's internet connection and try again.",
    ))
}

fn tailscale_logout() -> Result<Value, Refusal> {
    let failed = || Refusal::status(502, "Tailscale didn't log out.");
    let output = tailscale(&["logout"], Duration::from_secs(20))
        .ok()
        .filter(|output| !output.timed_out)
        .ok_or_else(failed)?;
    if !output.success() {
        log(&format!("tailscale logout failed: {}", pytext::strip(&output.stdout)));
        return Err(failed());
    }
    Ok(tailscale_status())
}

// ---- ZeroTier -------------------------------------------------------------------------------------------------------

fn zerotier(args: &[&str]) -> std::io::Result<command::Output> {
    let home = format!("-D{}", paths::host(ZEROTIER_HOME).display());
    let mut all = vec!["-q", home.as_str()];
    all.extend_from_slice(args);
    command::run_merged(&paths::host(ZEROTIER_PROGRAM), &all, Duration::from_secs(10))
}

/// zerotier-one's answer for `path` from its local API, on the port and with the token it keeps in its home.
fn zerotier_local(path: &str) -> Option<Value> {
    let home = paths::host(ZEROTIER_HOME);
    let kept = |name: &str| std::fs::read_to_string(home.join(name)).ok();
    let port: u16 = kept("zerotier-one.port")?.trim().parse().ok()?;
    let token = kept("authtoken.secret")?;
    let socket = TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), LOCAL_TIMEOUT).ok()?;
    socket.set_read_timeout(Some(LOCAL_TIMEOUT)).ok()?;
    socket.set_write_timeout(Some(LOCAL_TIMEOUT)).ok()?;
    local_json(socket, path, &format!("X-ZT1-Auth: {}", token.trim()))
}

/// What `zerotier-one -q -j <command>` prints, which is its local API's answer for `path`.
fn zerotier_json(command: &str, path: &str) -> Option<Value> {
    if let Some(answer) = zerotier_local(path) {
        return Some(answer);
    }
    let output = zerotier(&["-j", command]).ok()?;
    if !output.success() {
        return None;
    }
    serde_json::from_str(&output.stdout).ok()
}

/// A network ID: 16 lower-case hex digits, which `re.match(r"^[0-9a-f]{16}$")` also takes with a newline after.
fn network_id(text: &str) -> bool {
    let text = text.strip_suffix('\n').unwrap_or(text);
    text.len() == 16
        && text
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

fn zerotier_status() -> Value {
    let (Some(Value::Object(info)), Some(Value::Array(networks))) = (
        zerotier_json("info", "/status"),
        zerotier_json("listnetworks", "/network"),
    ) else {
        return json!({"unavailable": ZEROTIER_UNAVAILABLE});
    };
    let text = |value: Option<&Value>| {
        if truthy(value) {
            python_str(value.unwrap())
        } else {
            String::new()
        }
    };
    let mut listed = Vec::new();
    for network in networks.iter().filter_map(Value::as_object) {
        if !network_id(&text(network.get("id"))) {
            continue;
        }
        // What zerotier-one reports for a network, as the page names it.
        let status = match text(network.get("status")).as_str() {
            "OK" => "ok",
            "ACCESS_DENIED" => "access_denied",
            "NOT_FOUND" => "not_found",
            "PORT_ERROR" => "port_error",
            "CLIENT_TOO_OLD" => "client_too_old",
            "AUTHENTICATION_REQUIRED" => "authentication_required",
            _ => "requesting_configuration",
        };
        listed.push(json!({
            "id": network["id"],
            "name": text(network.get("name")),
            "status": status,
            // Addresses with their network prefix, such as 10.147.17.12/24.
            "addresses": strings(network.get("assignedAddresses")),
        }));
    }
    json!({
        "node_id": text(info.get("address")),
        "online": info.get("online") == Some(&json!(true)),
        "networks": listed,
    })
}

fn zerotier_network(body: &Map<String, Value>) -> Result<String, Refusal> {
    let network = body
        .get("network")
        .and_then(Value::as_str)
        .map(|text| pytext::strip(text).to_lowercase())
        .unwrap_or_default();
    if network_id(&network) {
        Ok(network)
    } else {
        Err(Refusal::status(
            400,
            "A ZeroTier network ID is 16 characters, 0-9 and a-f.",
        ))
    }
}

/// Join a network, which ZeroTier remembers and where the printer waits until the network's admin authorizes it, or
/// leave one.
fn zerotier_change(action: &str, network: &str) -> Result<Value, Refusal> {
    let output = zerotier(&[action, network])
        .ok()
        .filter(|output| !output.timed_out)
        .ok_or_else(|| Refusal::status(502, ZEROTIER_UNAVAILABLE))?;
    if !output.success() {
        log(&format!(
            "zerotier {action} {network} failed: {}",
            pytext::strip(&output.stdout)
        ));
        return Err(Refusal::status(502, ZEROTIER_UNAVAILABLE));
    }
    Ok(zerotier_status())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_read_as_python_reads_them() {
        assert!(!truthy(Some(&json!(0))));
        assert!(truthy(Some(&json!("x"))));
        assert!(!truthy(Some(&json!([]))));
        assert_eq!(python_str(&json!(null)), "None");
        assert_eq!(python_str(&json!(12345)), "12345");
        assert_eq!(python_str(&json!(1.0)), "1.0");
        assert_eq!(strings(Some(&json!(["a", 7, "b"]))), [json!("a"), json!("b")]);
    }

    #[test]
    fn network_ids_are_sixteen_hex_digits() {
        assert!(network_id("8056c2e21c000001"));
        assert!(network_id("8056c2e21c000001\n"));
        assert!(!network_id("8056C2E21C000001"));
        assert!(!network_id("--help"));
    }

    #[test]
    fn sign_in_addresses_are_printable_http_addresses() {
        let url = |value: &str| tailscale_login_url(json!({"AuthURL": value}).as_object().unwrap());
        assert_eq!(
            url("https://login.tailscale.com/a/abc").as_deref(),
            Some("https://login.tailscale.com/a/abc")
        );
        assert_eq!(url("javascript:alert(1)"), None);
        assert_eq!(url("https://a b"), None);
        assert_eq!(url(&format!("https://{}", "a".repeat(301))), None);
        assert!(url(&format!("http://{}", "a".repeat(300))).is_some());
    }
}
