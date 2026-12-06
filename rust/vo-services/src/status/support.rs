//! Support: the installed build's channel and commit, the bug report's "Printer details", the prefilled bug report
//! link, and the support bundle, a zip of what a support issue needs.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Seek, SeekFrom};
use std::os::unix::fs::MetadataExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};

use serde_json::{json, Value};
use vo_common::pyjson;

use super::body::{FIRMWARE_MANIFEST, ISSUE_URL_PREFIX};
use super::jobs::{diagnostics_report, LOGS, STATE_DIR};
use super::klipper::{CHOICE_FILE, STATUS_FILE_KLIPPER};
use super::live::quote;
use super::settings::{install_source, STATE_FILE};
use super::util::{host, log, plain_file, read_json, text, MAX_STATUS_BYTES};
use super::zip::ZipWriter;

const RELEASE_METADATA: &str = "/home/qidi/valve-oil/RELEASE_METADATA.yaml";
const BOX_CFG: &str = "/home/qidi/printer_data/config/box.cfg";
const CACHE: &str = "/home/qidi/.cache/valve-oil";
const FIRMWARE_UPDATE_RESULT: &str = "/home/qidi/printer_data/.vo_firmware_update_result.json";
const SUPPORT_ISSUE_TEMPLATE: &str = "bug-report.yml";
const SUPPORT_ISSUE_PRINTERS: [&str; 3] = ["QIDI Max 4", "QIDI Plus 5", "QIDI Smart 5"];
const MAX_ISSUE_URL: usize = 8000;
/// The newest part of each log, as a long-running printer's klippy.log reaches tens of megabytes.
const SUPPORT_LOG_BYTES: u64 = 16 * 1024 * 1024;

/// `^[A-Za-z0-9._-]{1,80}$` as Python's `re.match` reads it, whose `$` also takes a final newline: only values of
/// known shape go in printer details, versions, QIDI's file names, and counts.
pub fn plain(value: &str) -> bool {
    let value = value.strip_suffix('\n').unwrap_or(value);
    (1..=80).contains(&value.len())
        && value
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'-'))
}

/// `^[0-9a-f]{7,40}$`, whole.
fn commit(value: &str) -> bool {
    (7..=40).contains(&value.len()) && value.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

/// Text as Python reads a file in text mode: UTF-8, with `\r\n` and `\r` read as `\n`.
fn universal(text: &str) -> String {
    text.replace("\r\n", "\n").replace('\r', "\n")
}

/// The channel and short commit of the installed release: as its successful install recorded them, or, when an earlier
/// updater wrote over that record, from the RELEASE_METADATA.yaml of the bundle in ~/valve-oil for the same version
/// (installer/runtime/auto_update.py installed_release_channel).
pub fn release_build(installed: Option<&str>) -> (Option<String>, Option<String>) {
    let Some(installed) = installed else {
        return (None, None);
    };
    let (channel, found_commit) = match read_json(STATE_FILE, MAX_STATUS_BYTES) {
        Some(Value::Object(fields)) if fields.get("installed_version") == Some(&json!(installed)) => (
            fields
                .get("installed_channel")
                .and_then(Value::as_str)
                .map(str::to_string),
            text(fields.get("installed_commit")),
        ),
        _ => {
            let Ok(bytes) = fs::read(host(RELEASE_METADATA)) else {
                return (None, None);
            };
            let Ok(content) = String::from_utf8(bytes) else {
                return (None, None);
            };
            let content: String = universal(&content).chars().take(4096).collect();
            let mut fields = std::collections::HashMap::new();
            for line in vo_common::pytext::splitlines(&content) {
                if let Some((key, value)) = line.split_once(':') {
                    let value = vo_common::pytext::strip(value).trim_matches('"').trim_matches('\'');
                    fields.insert(vo_common::pytext::strip(key).to_string(), value.to_string());
                }
            }
            if fields.get("package_version").map(String::as_str) != Some(installed) {
                return (None, None);
            }
            (fields.get("channel").cloned(), fields.get("git_short_sha").cloned())
        }
    };
    (
        channel.filter(|channel| install_source(Some(channel)).is_some()),
        found_commit.filter(|found| commit(found)),
    )
}

/// The bug report's "Printer details", as docs/troubleshooting.md's block prints them, from files only. As
/// installer/runtime/board_firmware.py printer_details does, only values of known shape go in: nothing that can carry a
/// hostname, user name, address, or network name.
pub fn printer_details(status: &Value) -> String {
    let release = &status["release"];
    let mut lines = Vec::new();
    match release["installed"].as_str() {
        Some(installed) => {
            let build = if release["channel"] == json!("dev") {
                match release["commit"].as_str() {
                    Some(found) => format!(" (dev build {found})"),
                    None => " (dev build)".to_string(),
                }
            } else {
                String::new()
            };
            lines.push(format!("Valve Oil: {installed}{build}"));
        }
        None => lines.push("Valve Oil: not installed".into()),
    }
    match read_json(FIRMWARE_MANIFEST, MAX_STATUS_BYTES) {
        Some(Value::Object(manifest)) => {
            for (name, part) in &manifest {
                let fields = [
                    Some(name.as_str()),
                    part.get("version").and_then(Value::as_str),
                    part.get("file").and_then(Value::as_str),
                ];
                if part.is_object() && fields.iter().all(|field| field.is_some_and(plain)) {
                    lines.push(format!(
                        "{}: {} ({})",
                        name,
                        fields[1].unwrap_or(""),
                        fields[2].unwrap_or("")
                    ));
                }
            }
        }
        _ => lines.push("Firmware manifest: unreadable".into()),
    }
    match fs::read(host(BOX_CFG)) {
        Ok(bytes) => {
            let content = universal(&String::from_utf8_lossy(&bytes));
            let boxes = content
                .split('\n')
                .filter(|line| line.starts_with("[mcu mcu_box"))
                .count();
            lines.push(format!("USB Boxes in box.cfg: {boxes}"));
        }
        Err(_) => lines.push("USB Boxes in box.cfg: no box.cfg".into()),
    }
    let kernel = kernel_release();
    let known = (1..=80).contains(&kernel.len())
        && kernel
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'.' | b'_' | b'+' | b'-'));
    lines.push(format!(
        "Kernel: {}",
        if known { kernel.as_str() } else { "unrecognized" }
    ));
    lines.push(format!(
        "Auto-updates: {}",
        if status["auto_update"]["enabled"] == json!(true) {
            "on"
        } else {
            "off"
        }
    ));
    let klipper = &status["klipper"];
    let name = |value: &Value| match value.as_str() {
        Some("valve_oil") => "Valve Oil's",
        Some("qidi") => "QIDI's",
        _ => "unknown",
    };
    let mut line = format!(
        "Klipper: {} running, {} selected",
        name(&klipper["running"]),
        name(&klipper["selected"])
    );
    let version = klipper["version"].as_str();
    if !is_truthy(&klipper["available"]) {
        line.push_str("; Valve Oil's Klipper not available");
    } else if let Some(version) = version.filter(|version| plain(version)) {
        line.push_str(&format!("; Valve Oil's Klipper {version}"));
    }
    lines.push(line);
    match fs::read_to_string(host("/proc/swaps")) {
        Ok(swaps) => lines.push(format!("zram: {}", if swaps.contains("zram") { "on" } else { "off" })),
        Err(_) => lines.push("zram: unknown".into()),
    }
    lines.join("\n")
}

fn is_truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(flag) => *flag,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(items) => !items.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

fn kernel_release() -> String {
    // SAFETY: uname(2) fills the struct it is given; its release is a C string within it.
    unsafe {
        let mut name: libc::utsname = std::mem::zeroed();
        if libc::uname(&mut name) != 0 {
            return String::new();
        }
        std::ffi::CStr::from_ptr(name.release.as_ptr())
            .to_string_lossy()
            .into_owned()
    }
}

/// The bug report form with what the printer knows filled in by field ID; printer details are left out of a link that
/// would be too long to pass on.
pub fn issue_url(status: &Value) -> String {
    let mut fields = vec![("template", SUPPORT_ISSUE_TEMPLATE.to_string())];
    if let Some(name) = status["printer"]["name"]
        .as_str()
        .filter(|name| SUPPORT_ISSUE_PRINTERS.contains(name))
    {
        fields.push(("printer", name.to_string()));
    }
    if let Some(source) = install_source(status["release"]["channel"].as_str()) {
        fields.push(("install_source", source.to_string()));
    }
    fields.push(("printer_details", printer_details(status)));
    let encode = |fields: &[(&str, String)]| {
        ISSUE_URL_PREFIX.to_string()
            + &fields
                .iter()
                .map(|(name, value)| format!("{}={}", quote(name), quote(value)))
                .collect::<Vec<_>>()
                .join("&")
    };
    let url = encode(&fields);
    if url.chars().count() > MAX_ISSUE_URL {
        fields.pop();
        return encode(&fields);
    }
    url
}

/// What a support issue needs, by its name in the bundle: Klipper's and Moonraker's logs, today's and the last rotated
/// one, Valve Oil's Box link log and Klipper modules report, what Valve Oil's own runs wrote, and the last Diagnostics
/// report.
fn files() -> Vec<(String, PathBuf)> {
    let logs = host(LOGS);
    let mut files = Vec::new();
    for name in ["klippy.log", "moonraker.log"] {
        files.push((format!("logs/{name}"), logs.join(name)));
        let prefix = format!("{name}.");
        let rotated = fs::read_dir(&logs)
            .into_iter()
            .flatten()
            .flatten()
            .filter(|entry| entry.file_name().to_string_lossy().starts_with(&prefix))
            .map(|entry| {
                let modified = entry
                    .path()
                    .metadata()
                    .map_or(0.0, |info| info.mtime() as f64 + info.mtime_nsec() as f64 / 1e9);
                (modified, entry.path())
            })
            .fold(None::<(f64, PathBuf)>, |newest, (modified, path)| match newest {
                Some((time, _)) if modified < time => newest,
                _ => Some((modified, path)),
            });
        if let Some((_, path)) = rotated {
            let file_name = path
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_default();
            files.push((format!("logs/{file_name}"), path));
        }
    }
    files.push(("logs/vo_box_link.log".into(), logs.join("vo_box_link.log")));
    files.push((
        "logs/vo_klipper_modules.json".into(),
        logs.join("vo_klipper_modules.json"),
    ));
    let cache = host(CACHE);
    files.extend([
        ("valve-oil/update-now.log".to_string(), host(STATE_DIR).join("job.log")),
        ("valve-oil/addon-change.log".into(), cache.join("addons/job.log")),
        (
            "valve-oil/firmware-update.log".into(),
            cache.join("firmware-update/update.log"),
        ),
        (
            "valve-oil/qidi-package.log".into(),
            cache.join("firmware-update/qidi-package.log"),
        ),
        (
            "valve-oil/firmware-update-result.json".into(),
            host(FIRMWARE_UPDATE_RESULT),
        ),
        ("valve-oil/diagnostics.txt".into(), diagnostics_report()),
        ("valve-oil/RELEASE_METADATA.yaml".into(), host(RELEASE_METADATA)),
        ("valve-oil/klipper-choice.json".into(), host(CHOICE_FILE)),
        ("valve-oil/klipper-launch.json".into(), host(STATUS_FILE_KLIPPER)),
        ("firmware_manifest.json".into(), host(FIRMWARE_MANIFEST)),
    ]);
    files.into_iter().filter(|(_, path)| plain_file(path)).collect()
}

/// The support bundle as an unnamed temporary file in the service's folder, read from the start: the status and printer
/// details this service reports, and the newest part of each file in [`files`].
pub fn bundle(status: &Value) -> io::Result<File> {
    let dir = host(STATE_DIR);
    fs::create_dir_all(&dir)?;
    let path = dir.join(format!("tmp-bundle-{}-{}", std::process::id(), super::jobs::uuid4()));
    let file = File::options().read(true).write(true).create_new(true).open(&path)?;
    fs::remove_file(&path)?;
    let mut archive = ZipWriter::new(file);
    archive.add_bytes("printer-details.txt", (printer_details(status) + "\n").as_bytes())?;
    archive.add_bytes(
        "valve-oil-status.json",
        (pyjson::dumps_indented(status, 2, false) + "\n").as_bytes(),
    )?;
    for (name, path) in files() {
        if let Err(error) = add_tail(&mut archive, &name, &path) {
            log(&format!("Support bundle left out {name}: {error}"));
        }
    }
    let mut file = archive.finish()?;
    file.seek(SeekFrom::Start(0))?;
    Ok(file)
}

fn add_tail(archive: &mut ZipWriter, name: &str, path: &PathBuf) -> io::Result<()> {
    let source = File::open(path)?;
    let info = source.metadata()?;
    let size = info.len();
    let mut reader = BufReader::with_capacity(1024 * 1024, source);
    let mut entry = archive.start(name, info.mtime())?;
    if size > SUPPORT_LOG_BYTES {
        reader.seek(SeekFrom::Start(size - SUPPORT_LOG_BYTES))?;
        // The rest of a line cut in two.
        let mut cut = Vec::new();
        reader.read_until(b'\n', &mut cut)?;
        entry.write(format!("[The start of this {} MB file is left out.]\n", size / (1024 * 1024)).as_bytes())?;
    }
    let mut chunk = vec![0u8; 1024 * 1024];
    loop {
        let count = reader.read(&mut chunk)?;
        if count == 0 {
            break;
        }
        entry.write(&chunk[..count])?;
    }
    entry.finish()
}

/// `valve-oil-support-<printer>-<time>.zip`.
pub fn bundle_name(status: &Value) -> String {
    let printer = status["printer"]["id"]
        .as_str()
        .filter(|id| plain(id))
        .unwrap_or("printer");
    let now = vo_common::jobs::now_utc().replace(['-', ':'], "");
    format!("valve-oil-support-{printer}-{now}.zip")
}

/// One support bundle at a time: each reads tens of megabytes of logs. Held until the bundle has been sent.
pub static BUNDLING: AtomicBool = AtomicBool::new(false);

/// The bundle as it is sent, which lets the next one be made once it is done with.
pub struct Sending {
    pub file: File,
    pub size: u64,
    sent: u64,
}

impl Sending {
    pub fn new(file: File, size: u64) -> Sending {
        Sending { file, size, sent: 0 }
    }
}

impl Read for Sending {
    fn read(&mut self, buffer: &mut [u8]) -> io::Result<usize> {
        let count = self.file.read(buffer)?;
        self.sent += count as u64;
        if count == 0 && self.sent == self.size {
            log(&format!("Sent a support bundle of {} bytes", self.size));
            self.sent += 1;
        }
        Ok(count)
    }
}

impl Drop for Sending {
    fn drop(&mut self) {
        BUNDLING.store(false, Ordering::SeqCst);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn values_of_known_shape() {
        assert!(plain("01.01.06.02"));
        assert!(plain("QD_Max_SOC"));
        assert!(plain("1.0\n"));
        assert!(!plain("a b"));
        assert!(!plain(""));
        assert!(!plain(&"a".repeat(81)));
        assert!(commit("a8dda52"));
        assert!(!commit("NOTHEX1"));
        assert!(!commit("a8dda5"));
    }

    #[test]
    fn the_issue_link_quotes_as_python() {
        let status = json!({"printer": {"name": "QIDI Max 4"}, "release": {"installed": null, "channel": "dev"},
                            "auto_update": {"enabled": false}, "klipper": {}});
        let url = issue_url(&status);
        assert!(url.starts_with(
            "https://github.com/thelegendtubaguy/valve-oil/issues/new?template=bug-report.yml&printer=QIDI%20Max%204&install_source=Dev%20prerelease&printer_details=Valve%20Oil%3A%20not%20installed%0A"
        ));
    }
}
