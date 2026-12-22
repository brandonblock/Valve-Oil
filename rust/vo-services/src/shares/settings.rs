//! The share the operator set up, in a file only the printer's user reads, as it holds the password. It is outside the
//! folders Moonraker serves, and no answer of this service has the password.

use std::path::Path;

use serde_json::{json, Map, Value};
use vo_common::{files, jobs};
use vo_share::{is_plain_path, Kind, Target};

use super::Refusal;

const LIMIT: u64 = 16 * 1024;
const MOST_TEXT: usize = 255;

/// `host`, `host:port`, or `[IPv6 address]:port`.
fn address(text: &str) -> Option<(String, Option<u16>)> {
    let (host, port) = match text.strip_prefix('[') {
        Some(rest) => {
            let (host, port) = rest.split_once(']')?;
            (
                host,
                if port.is_empty() {
                    None
                } else {
                    Some(port.strip_prefix(':')?)
                },
            )
        }
        None if text.matches(':').count() > 1 => (text, None),
        None => text
            .split_once(':')
            .map_or((text, None), |(host, port)| (host, Some(port))),
    };
    let port = match port {
        Some(port) => Some(port.parse().ok().filter(|port| *port != 0)?),
        None => None,
    };
    let plain = |c: char| c.is_alphanumeric() || matches!(c, '.' | '-' | '_' | ':' | '%');
    let whole = !host.is_empty() && host.len() <= MOST_TEXT && host.chars().all(plain) && !host.starts_with('-');
    whole.then(|| (host.to_string(), port))
}

/// The server as the operator typed it.
fn server(target: &Target) -> String {
    match (target.port, target.host.contains(':')) {
        (None, _) => target.host.clone(),
        (Some(port), false) => format!("{}:{port}", target.host),
        (Some(port), true) => format!("[{}]:{port}", target.host),
    }
}

fn kind_name(kind: Kind) -> &'static str {
    match kind {
        Kind::Smb => "smb",
        Kind::Nfs(_) => "nfs",
        Kind::Ftp => "ftp",
    }
}

fn kind(name: &str, version: Option<u8>) -> Option<Kind> {
    match name {
        "smb" => Some(Kind::Smb),
        "nfs" => Some(Kind::Nfs(version)),
        "ftp" => Some(Kind::Ftp),
        _ => None,
    }
}

/// What a page asks to save, with the password `known` has when none is given for the same server and kind.
pub fn asked(body: &Map<String, Value>, known: Option<&Target>) -> Result<Target, Refusal> {
    let text = |key: &str| body.get(key).and_then(Value::as_str).unwrap_or("").trim();
    let kind = kind(text("kind"), None).ok_or_else(|| Refusal::of("other"))?;
    let (host, port) = address(text("server")).ok_or_else(|| Refusal::of("address"))?;
    // As Windows writes a share's folders. A leading slash is only FTP's to keep, where it means the server's top.
    let folder = text("folder").replace('\\', "/");
    let named = folder.trim_matches('/').to_string();
    let missing = named.is_empty() && kind != Kind::Ftp;
    if missing || !is_plain_path(&named) || named.len() > 4 * MOST_TEXT {
        return Err(Refusal::of("folder"));
    }
    let folder = match kind == Kind::Ftp && folder.starts_with('/') {
        true => format!("/{named}"),
        false => named,
    };
    let signs_in = !matches!(kind, Kind::Nfs(_));
    let user = if signs_in {
        text("user").to_string()
    } else {
        String::new()
    };
    let password = match body.get("password").and_then(Value::as_str) {
        _ if !signs_in => String::new(),
        Some(password) => password.to_string(),
        None => {
            let same = known
                .filter(|known| kind_name(known.kind) == kind_name(kind) && known.host == host && known.port == port);
            match (same, known) {
                (Some(same), _) => same.password.clone(),
                (None, Some(known)) if !known.password.is_empty() => return Err(Refusal::of("password")),
                _ => String::new(),
            }
        }
    };
    let long = |text: &str| text.len() > MOST_TEXT || text.chars().any(char::is_control);
    if long(&user) || long(&password) {
        return Err(Refusal::of("signin"));
    }
    Ok(Target {
        kind,
        host,
        port,
        folder,
        user,
        password,
    })
}

/// What pages get.
pub fn shown(target: &Target) -> Value {
    json!({"kind": kind_name(target.kind), "server": server(target), "folder": target.folder, "user": target.user,
           "password": !target.password.is_empty()})
}

pub fn read(path: &Path) -> Option<Target> {
    let saved = jobs::read_json(path, LIMIT)?;
    let version = saved["version"].as_u64().and_then(|version| version.try_into().ok());
    let mut target = asked(saved.as_object()?, None).ok()?;
    target.kind = kind(kind_name(target.kind), version)?;
    Some(target)
}

pub fn write(path: &Path, target: &Target) -> std::io::Result<()> {
    let mut saved = shown(target);
    saved["password"] = json!(target.password);
    if let Kind::Nfs(Some(version)) = target.kind {
        saved["version"] = json!(version);
    }
    if let Some(folder) = path.parent() {
        std::fs::create_dir_all(folder)?;
    }
    files::replace(path, saved.to_string().as_bytes(), 0o600)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn body(value: Value) -> Map<String, Value> {
        value.as_object().unwrap().clone()
    }

    #[test]
    fn addresses() {
        assert_eq!(address("nas"), Some(("nas".into(), None)));
        assert_eq!(address("192.168.1.5:4450"), Some(("192.168.1.5".into(), Some(4450))));
        assert_eq!(address("fd00::5"), Some(("fd00::5".into(), None)));
        assert_eq!(address("[fd00::5]:21"), Some(("fd00::5".into(), Some(21))));
        for wrong in [
            "",
            "smb://nas",
            "nas/prints",
            "nas:",
            "nas:0",
            "nas:99999",
            "a b",
            "-x",
            "[fd00::5",
            "user@nas",
        ] {
            assert_eq!(address(wrong), None, "{wrong}");
        }
    }

    #[test]
    fn a_new_server_or_kind_needs_the_password_again() {
        let first =
            body(json!({"kind": "smb", "server": "nas", "folder": "\\prints\\", "user": "a", "password": "secret"}));
        let known = asked(&first, None).unwrap();
        assert_eq!((known.folder.as_str(), known.password.as_str()), ("prints", "secret"));
        let same = body(json!({"kind": "smb", "server": "nas", "folder": "prints/new", "user": "a"}));
        assert_eq!(asked(&same, Some(&known)).unwrap().password, "secret");
        for (key, value) in [("server", "other"), ("server", "nas:4450"), ("kind", "ftp")] {
            let mut changed = same.clone();
            changed.insert(key.into(), json!(value));
            assert_eq!(asked(&changed, Some(&known)).err().unwrap().code, "password");
        }
        // NFS has no password to send anywhere.
        let mut nfs = same.clone();
        nfs.insert("kind".into(), json!("nfs"));
        assert_eq!(asked(&nfs, Some(&known)).unwrap().password, "");
        assert!(!shown(&known).to_string().contains("secret"));
    }

    #[test]
    fn a_share_needs_a_folder_except_over_ftp() {
        let with = |kind: &str, folder: &str| {
            asked(&body(json!({"kind": kind, "server": "nas", "folder": folder})), None).map(|target| target.folder)
        };
        assert_eq!(with("smb", "").unwrap_err().code, "folder");
        assert_eq!(with("nfs", "/").unwrap_err().code, "folder");
        assert_eq!(with("nfs", "/volume1/a").unwrap(), "volume1/a");
        assert_eq!(with("ftp", "").unwrap(), "");
        assert_eq!(with("ftp", "/srv/a/").unwrap(), "/srv/a");
        assert_eq!(with("smb", "a/../b").unwrap_err().code, "folder");
    }

    #[test]
    fn settings_come_back_from_a_file_only_the_user_reads() {
        let folder = std::env::temp_dir().join(format!("vo-shares-settings-{}", std::process::id()));
        let path = folder.join("share.json");
        let mut target = asked(&body(json!({"kind": "nfs", "server": "nas:2049", "folder": "a"})), None).unwrap();
        target.kind = Kind::Nfs(Some(4));
        write(&path, &target).unwrap();
        assert!(read(&path) == Some(target));
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        std::fs::remove_dir_all(&folder).unwrap();
        assert!(read(&path).is_none());
    }
}
