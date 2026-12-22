//! The USB drive's Valve Oil image, for the VO screen's USB install (OpenSpec change `vo-screen-usb-install`).
//!
//! A Valve Oil USB drive holds `QD_Update/<prefix>ValveOil_<label>.zip`, one per printer, and the bundle
//! `valve-oil/valve-oil.tar.gz` (`scripts/usb_drive_image.py`). Each zip's `valve-oil-restore/` names its printer, its
//! release (`version`, from the release that added this), and the bundle's SHA-256. The status's `usb_drive` is null
//! while no drive is mounted at `gcodes/USB` or the drive has no zip for this printer. Otherwise it gives:
//!
//! - `zip`, `release` (the zip's label) and `version`: the zip whose pin matches the bundle, or before the bundle is
//!   hashed the newest zip for the printer;
//! - `compared`: "newer", "same", or "older" than the installed release, null when either can't be read;
//! - `state`: "ready", "checking" (the bundle is being hashed), "busy" (a print runs, so it isn't hashed yet),
//!   "mixed" (no zip's pin matches the bundle), or "older";
//! - `allowed` and `blocked_by`: whether POST api/usb-install would start it now.
//!
//! The bundle is hashed once per drive (its device, size, mtime, and inode) by `sha256sum` at the lowest CPU and disk
//! priority, on a thread of its own, and only while no print runs. The zips are small and read on each status.

use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::Mutex;
use std::thread;

use serde_json::{json, Value};

use super::body::{blocker, compare_versions, version_key, Holds, INSTALLER_MISSING};
use super::live;
use super::util::{exists, host, log};

pub const DRIVE: &str = "/home/qidi/printer_data/gcodes/USB";
/// The launcher's folder while a USB installer runs (installer/usb/launch.sh RUN_DIR); its cleanup removes it.
pub const RUN_DIR: &str = "/run/valve-oil-usb";
const MOUNTS: &str = "/proc/mounts";
const QD_UPDATE: &str = "QD_Update";
const BUNDLE: &str = "valve-oil/valve-oil.tar.gz";
const HANDOFF: &str = "valve-oil-restore";
const MARK: &str = "ValveOil_";
const MAX_ZIPS: usize = 16;
const MAX_ZIP_BYTES: u64 = 256 * 1024 * 1024;
const MAX_MEMBER_BYTES: u64 = 4096;
const MAX_CENTRAL_BYTES: u64 = 1024 * 1024;

pub const MIXED: &str = "this drive mixes Valve Oil releases: empty its QD_Update folder and extract the USB download \
                         to the drive again";
const OLDER: &str = "the drive's Valve Oil is older than the installed release";
const CHECKING: &str = "the drive is still being checked";
const PRINTING: &str = "a print is running, paused, or starting";
const RUNNING: &str = "the USB installer is already running";
const FIRMWARE_UPDATE: &str = "a QIDI firmware update hasn't finished";
const STATE_UNKNOWN: &str = "Klipper didn't report whether the printer is idle";

/// One of the drive's zips for this printer.
#[derive(Clone, Debug, PartialEq)]
struct Image {
    zip: String,
    label: String,
    version: Option<String>,
    sha256: String,
}

#[derive(Clone, PartialEq)]
struct BundleKey {
    device: String,
    size: u64,
    mtime: i64,
    inode: u64,
}

enum Hash {
    Running(BundleKey),
    Done(BundleKey, Option<String>),
}

static HASH: Mutex<Option<Hash>> = Mutex::new(None);

/// The device mounted at the drive's folder, from the mount table; None when nothing is.
fn mounted_device() -> Option<String> {
    let table = fs::read_to_string(host(MOUNTS)).ok()?;
    table.lines().find_map(|line| {
        let mut fields = line.split_whitespace();
        let device = fields.next()?;
        (unescape(fields.next()?) == DRIVE).then(|| device.to_string())
    })
}

/// A mount table field with its octal escapes (`\040` for a space) undone.
fn unescape(field: &str) -> String {
    let bytes = field.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut index = 0;
    while index < bytes.len() {
        let digits = bytes.get(index + 1..index + 4);
        if bytes[index] == b'\\' && digits.is_some_and(|digits| digits.iter().all(|byte| (b'0'..=b'7').contains(byte)))
        {
            let value = digits
                .unwrap_or_default()
                .iter()
                .fold(0u32, |value, byte| value * 8 + u32::from(byte - b'0'));
            if let Ok(value) = u8::try_from(value) {
                out.push(value);
                index += 4;
                continue;
            }
        }
        out.push(bytes[index]);
        index += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// The label in `<prefix>ValveOil_<label>.zip`, for a plain name of a Valve Oil zip.
fn label(name: &str) -> Option<&str> {
    let stem = name.strip_suffix(".zip")?;
    let (prefix, label) = stem.split_once(MARK)?;
    let plain = |text: &str, extra: &[u8]| {
        !text.is_empty()
            && text
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || extra.contains(&byte))
    };
    (plain(prefix, b"_") && plain(label, b"._-")).then_some(label)
}

/// The drive's zips for `printer`, newest release first.
fn images(drive: &Path, printer: &str) -> Vec<Image> {
    let Ok(entries) = fs::read_dir(drive.join(QD_UPDATE)) else {
        return Vec::new();
    };
    let mut names: Vec<String> = entries
        .filter_map(Result::ok)
        .filter_map(|entry| entry.file_name().into_string().ok())
        .filter(|name| label(name).is_some())
        .collect();
    names.sort();
    names.truncate(MAX_ZIPS);
    let mut found: Vec<Image> = names
        .into_iter()
        .filter_map(|name| {
            let path = drive.join(QD_UPDATE).join(&name);
            let info = fs::symlink_metadata(&path).ok()?;
            if !info.is_file() || info.len() > MAX_ZIP_BYTES {
                return None;
            }
            let members = kept_members(&path, &info)?;
            let member = |wanted: &str| {
                members
                    .iter()
                    .find(|(name, _)| name == &format!("{HANDOFF}/{wanted}"))
                    .and_then(|(_, data)| String::from_utf8(data.clone()).ok())
                    .map(|text| text.trim().to_string())
            };
            if member("printer")?.lines().next()? != printer {
                return None;
            }
            let sha256 = member("valve-oil.tar.gz.sha256")?
                .split_whitespace()
                .next()?
                .to_string();
            if sha256.len() != 64 || !sha256.bytes().all(|byte| byte.is_ascii_hexdigit()) {
                return None;
            }
            let version = member("version")
                .and_then(|text| text.lines().next().map(str::to_string))
                .filter(|version| version_key(version).is_some());
            Some(Image {
                label: label(&name)?.to_string(),
                zip: name,
                version,
                sha256: sha256.to_ascii_lowercase(),
            })
        })
        .collect();
    found.sort_by(|a, b| {
        let key = |image: &Image| image.version.as_deref().and_then(version_key);
        match (key(b), key(a)) {
            (Some(b), Some(a)) => compare_versions(&b, &a),
            (b, a) => b.is_some().cmp(&a.is_some()),
        }
    });
    found
}

const MEMBERS: [&str; 3] = ["printer", "version", "valve-oil.tar.gz.sha256"];

/// A zip's identity: (device, inode, size, modification time in nanoseconds).
type ZipKey = (u64, u64, u64, i64, i64);
type Members = Vec<(String, Vec<u8>)>;

/// The hand-off members of the zips read last, by path, so a drive left in isn't read again for each status answer.
static MEMBERS_READ: Mutex<Vec<(PathBuf, ZipKey, Option<Members>)>> = Mutex::new(Vec::new());

/// [`read_members`] of the zip at `path`, read again only when the zip changed.
fn kept_members(path: &Path, info: &fs::Metadata) -> Option<Members> {
    let key = (info.dev(), info.ino(), info.len(), info.mtime(), info.mtime_nsec());
    let mut kept = MEMBERS_READ.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some((_, _, members)) = kept
        .iter()
        .find(|(kept_path, kept_key, _)| kept_path == path && *kept_key == key)
    {
        return members.clone();
    }
    let members = read_members(path).ok();
    kept.retain(|(kept_path, _, _)| kept_path != path);
    // At most one entry for each zip a drive may hold.
    if kept.len() >= MAX_ZIPS {
        kept.remove(0);
    }
    kept.push((path.to_path_buf(), key, members.clone()));
    members
}

/// The hand-off's small members of a zip: (name, data) for each of [`MEMBERS`] it has, stored or deflated.
fn read_members(path: &Path) -> io::Result<Vec<(String, Vec<u8>)>> {
    let bad = |what: &str| io::Error::new(io::ErrorKind::InvalidData, what.to_string());
    let mut file = File::open(path)?;
    let size = file.metadata()?.len();
    // The end of central directory record: 22 bytes and a comment of up to 64 KiB.
    let tail = size.min(22 + 65_535);
    file.seek(SeekFrom::Start(size - tail))?;
    let mut end = vec![0u8; tail as usize];
    file.read_exact(&mut end)?;
    let at = (0..end.len().saturating_sub(21))
        .rev()
        .find(|&at| end[at..at + 4] == [0x50, 0x4b, 0x05, 0x06])
        .ok_or_else(|| bad("no end of central directory"))?;
    let le16 = |data: &[u8], at: usize| u64::from(u16::from_le_bytes([data[at], data[at + 1]]));
    let le32 =
        |data: &[u8], at: usize| u64::from(u32::from_le_bytes([data[at], data[at + 1], data[at + 2], data[at + 3]]));
    let central_size = le32(&end, at + 12);
    let central_offset = le32(&end, at + 16);
    if central_size > MAX_CENTRAL_BYTES || central_offset + central_size > size {
        return Err(bad("central directory out of range"));
    }
    file.seek(SeekFrom::Start(central_offset))?;
    let mut central = vec![0u8; central_size as usize];
    file.read_exact(&mut central)?;
    let mut found = Vec::new();
    let mut at = 0usize;
    while at + 46 <= central.len() && central[at..at + 4] == [0x50, 0x4b, 0x01, 0x02] {
        let method = le16(&central, at + 10);
        let compressed = le32(&central, at + 20);
        let uncompressed = le32(&central, at + 24);
        let name_length = le16(&central, at + 28) as usize;
        let extra_length = le16(&central, at + 30) as usize;
        let comment_length = le16(&central, at + 32) as usize;
        let local = le32(&central, at + 42);
        let name_end = at + 46 + name_length;
        if name_end > central.len() {
            return Err(bad("central directory entry out of range"));
        }
        let name = String::from_utf8_lossy(&central[at + 46..name_end]).into_owned();
        at = name_end + extra_length + comment_length;
        let wanted = name
            .strip_prefix(HANDOFF)
            .and_then(|rest| rest.strip_prefix('/'))
            .is_some_and(|rest| MEMBERS.contains(&rest));
        if !wanted || compressed > MAX_MEMBER_BYTES || uncompressed > MAX_MEMBER_BYTES {
            continue;
        }
        let mut header = [0u8; 30];
        file.seek(SeekFrom::Start(local))?;
        file.read_exact(&mut header)?;
        if header[..4] != [0x50, 0x4b, 0x03, 0x04] {
            return Err(bad("local header missing"));
        }
        let skip = le16(&header, 26) + le16(&header, 28);
        file.seek(SeekFrom::Current(skip as i64))?;
        let mut data = vec![0u8; compressed as usize];
        file.read_exact(&mut data)?;
        let data = match method {
            0 => data,
            8 => miniz_oxide::inflate::decompress_to_vec_with_limit(&data, MAX_MEMBER_BYTES as usize)
                .map_err(|_| bad("member can't be inflated"))?,
            _ => continue,
        };
        found.push((name, data));
    }
    Ok(found)
}

fn bundle_key(drive: &Path, device: &str) -> Option<BundleKey> {
    let info = fs::symlink_metadata(drive.join(BUNDLE)).ok()?;
    info.is_file().then(|| BundleKey {
        device: device.to_string(),
        size: info.len(),
        mtime: info.mtime(),
        inode: info.ino(),
    })
}

/// The bundle's SHA-256 when it is known for `key`; otherwise starts hashing it, when `may_hash`, and says None.
/// The second value says whether a hash is under way.
fn bundle_sha256(drive: &Path, key: &BundleKey, may_hash: bool) -> (Option<String>, bool) {
    let mut held = HASH.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    match held.as_ref() {
        Some(Hash::Done(done, sha256)) if done == key => return (sha256.clone(), false),
        Some(Hash::Running(running)) if running == key => return (None, true),
        _ => {}
    }
    if !may_hash {
        return (None, false);
    }
    *held = Some(Hash::Running(key.clone()));
    let path = drive.join(BUNDLE);
    let key = key.clone();
    thread::spawn(move || {
        let sha256 = hash(&path);
        let mut held = HASH.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if matches!(held.as_ref(), Some(Hash::Running(running)) if *running == key) {
            *held = Some(Hash::Done(key, sha256));
        }
    });
    (None, true)
}

/// `sha256sum` of `path`, at the lowest CPU and disk priority.
fn hash(path: &PathBuf) -> Option<String> {
    let mut command: Vec<String> = super::jobs::low_priority();
    command.push("sha256sum".into());
    let output = Command::new(&command[0])
        .args(&command[1..])
        .arg(path)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output();
    match output {
        Ok(output) if output.status.success() => {
            let text = String::from_utf8_lossy(&output.stdout);
            let sha256 = text.split_whitespace().next()?.to_ascii_lowercase();
            (sha256.len() == 64).then_some(sha256)
        }
        Ok(_) | Err(_) => {
            log(&format!("Couldn't hash {}", path.display()));
            None
        }
    }
}

/// The status's `usb_drive`, for the installed `printer` and release, with what holds the actions back.
pub fn body(printer: Option<&str>, installed: Option<&str>, holds: &Holds) -> Value {
    let (Some(printer), Some(device)) = (printer, mounted_device()) else {
        return Value::Null;
    };
    let drive = host(DRIVE);
    let found = images(&drive, printer);
    let Some(newest) = found.first() else {
        return Value::Null;
    };
    let printing = !matches!(&holds.live, Some(codes) if !codes.contains(&live::PRINTING));
    let key = bundle_key(&drive, &device);
    let (sha256, hashing) = match &key {
        Some(key) => bundle_sha256(&drive, key, !printing),
        None => (None, false),
    };
    let matching = sha256
        .as_ref()
        .and_then(|sha256| found.iter().find(|image| &image.sha256 == sha256));
    let image = matching.unwrap_or(newest);
    let compared = match (
        image.version.as_deref().and_then(version_key),
        installed.and_then(version_key),
    ) {
        (Some(drive), Some(installed)) => Some(match compare_versions(&drive, &installed) {
            std::cmp::Ordering::Greater => "newer",
            std::cmp::Ordering::Equal => "same",
            std::cmp::Ordering::Less => "older",
        }),
        // A drive from before the VO screen could start it has no version: older than any release that can.
        (None, Some(_)) => Some("older"),
        _ => None,
    };
    let state = if compared == Some("older") {
        "older"
    } else if matching.is_some() {
        "ready"
    } else if hashing {
        "checking"
    } else if printing && key.is_some() && sha256.is_none() {
        "busy"
    } else {
        // No bundle, a bundle no zip's pin matches, or a hash that failed, as on a drive pulled while it was read.
        "mixed"
    };
    let mut blocked = Vec::new();
    match &holds.live {
        None => blocked.push(blocker(live::UNKNOWN, STATE_UNKNOWN)),
        Some(codes) if codes.contains(&live::PRINTING) => blocked.push(blocker(live::PRINTING, PRINTING)),
        Some(codes) => {
            for code in codes.iter().filter(|code| **code != live::NOT_READY) {
                if let Some(message) = super::body::live_message(code) {
                    blocked.push(blocker(code, message));
                }
            }
        }
    }
    if holds.busy {
        blocked.push(blocker("run_in_progress", super::body::RUN_IN_PROGRESS));
    } else if holds.locked {
        blocked.push(blocker("installer_busy", super::body::INSTALLER_BUSY));
    } else if holds.checking {
        blocked.push(blocker("check_running", super::body::CHECK_RUNNING));
    }
    if exists(RUN_DIR) {
        blocked.push(blocker("usb_installer_running", RUNNING));
    }
    if holds.firmware_update {
        blocked.push(blocker("firmware_update_pending", FIRMWARE_UPDATE));
    }
    if let Some(message) = holds.recovery(false) {
        blocked.push(blocker("recovery_required", &message));
    }
    if !holds.installer {
        blocked.push(blocker("installer_missing", INSTALLER_MISSING));
    }
    match state {
        "older" => blocked.push(blocker("usb_older", OLDER)),
        "mixed" => blocked.push(blocker("usb_mixed", MIXED)),
        "checking" => blocked.push(blocker("usb_checking", CHECKING)),
        _ => {}
    }
    json!({
        "zip": image.zip,
        "release": image.label,
        "version": image.version,
        "compared": compared,
        "state": state,
        "allowed": blocked.is_empty(),
        "blocked_by": blocked,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn labels_are_plain_valve_oil_zip_names() {
        assert_eq!(label("QD_MAX4_ValveOil_26.12.10.1.zip"), Some("26.12.10.1"));
        assert_eq!(
            label("QD_PLUS5_ValveOil_26.12.10.1-dev-abc1234.zip"),
            Some("26.12.10.1-dev-abc1234")
        );
        assert_eq!(label("QD_MAX4_SOC_01.01.07.02.zip"), None);
        assert_eq!(label("QD_MAX4_ValveOil_.zip"), None);
        assert_eq!(label("../QD_ValveOil_1.zip"), None);
    }

    #[test]
    fn mount_points_are_unescaped() {
        assert_eq!(
            unescape("/home/qidi/printer_data/gcodes/USB\\040drive"),
            "/home/qidi/printer_data/gcodes/USB drive"
        );
        assert_eq!(unescape("/plain"), "/plain");
        assert_eq!(unescape("trailing\\04"), "trailing\\04");
    }
}
