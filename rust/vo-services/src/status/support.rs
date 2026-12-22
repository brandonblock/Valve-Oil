//! Support: the installed build's channel and commit, the bug report's "Printer details", the prefilled bug report
//! link, and the support bundle, a zip of what a support issue needs.

use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Seek, SeekFrom};
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};

use serde_json::{json, Value};
use vo_common::pyjson;

use super::body::{firmware_manifest, FIRMWARE_MANIFEST, ISSUE_URL_PREFIX};
use super::jobs::{diagnostics_report, LOGS, STATE_DIR};
use super::klipper::STATUS_FILE_KLIPPER;
use super::live::quote;
use super::settings::install_source;
use super::util::{host, log, plain_file, text, Object};
use super::zip::ZipWriter;

const RELEASE_METADATA: &str = "/home/qidi/valve-oil/RELEASE_METADATA.yaml";
const BOX_CFG: &str = "/home/qidi/printer_data/config/box.cfg";
const CACHE: &str = "/home/qidi/.cache/valve-oil";
const FIRMWARE_UPDATE_RESULT: &str = "/home/qidi/printer_data/.vo_firmware_update_result.json";
const SUPPORT_ISSUE_TEMPLATE: &str = "bug-report.yml";
const SUPPORT_ISSUE_PRINTERS: [&str; 5] = ["QIDI Max 4", "QIDI Plus 5", "QIDI Smart 5", "QIDI Q2", "QIDI Q2C"];
const MAX_ISSUE_URL: usize = 8000;
/// The newest part of each log, as a long-running printer's klippy.log reaches tens of megabytes.
const SUPPORT_LOG_BYTES: u64 = 16 * 1024 * 1024;
const KMSG: &str = "/dev/kmsg";
const KERNEL_USB_LOG: &str = "logs/kernel-usb.log";
const KERNEL_WARNINGS_LOG: &str = "logs/kernel-warnings.log";
/// More than the kernel keeps: QIDI's kernels keep about 128 KB of messages.
const MAX_KMSG_BYTES: usize = 4 * 1024 * 1024;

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
pub fn release_build(builds: Option<&Object>, installed: Option<&str>) -> (Option<String>, Option<String>) {
    let Some(installed) = installed else {
        return (None, None);
    };
    let (channel, found_commit) = match builds {
        Some(fields) if fields.get("installed_version") == Some(&json!(installed)) => (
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
pub fn printer_details(status: &Value, manifest: Option<&Value>) -> String {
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
    match manifest {
        Some(Value::Object(manifest)) => {
            for (name, part) in manifest {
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
    // The manifest gives QIDI's firmware for each board; a board can run Valve Oil's or another build instead.
    let boards: Vec<String> = super::live::board_versions()
        .into_iter()
        .filter(|(_, version)| plain(version))
        .map(|(board, version)| format!("{board} {version}"))
        .collect();
    lines.push(format!(
        "Boards running: {}",
        if boards.is_empty() {
            "unknown".to_string()
        } else {
            boards.join(", ")
        }
    ));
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
    // Logs' local times are in this zone, and change zone where it was set.
    lines.push(format!("Time zone: {}", super::time_zone::current()));
    lines.push(super::clock::details(&status["clock"]));
    lines.push(klipper_line(&status["klipper"]));
    match fs::read_to_string(host("/proc/swaps")) {
        Ok(swaps) => lines.push(format!("zram: {}", if swaps.contains("zram") { "on" } else { "off" })),
        Err(_) => lines.push("zram: unknown".into()),
    }
    lines.join("\n")
}

/// Valve Oil's Klipper version, and the problem its launcher recorded at the last start when there is one. Without a
/// record of either, Valve Oil's launcher hasn't started Klipper, so QIDI's runs: before an install, or after uninstall.
fn klipper_line(klipper: &Value) -> String {
    let mut line = match klipper["version"].as_str() {
        Some(version) if plain(version) => format!("Klipper: Valve Oil's {version}"),
        Some(_) => "Klipper: Valve Oil's, version unknown".to_string(),
        None if klipper["problem"].is_null() => return "Klipper: QIDI's".to_string(),
        None => "Klipper: Valve Oil's, version unknown".to_string(),
    };
    if let Some(problem) = klipper["problem"].as_str() {
        line.push_str(&format!("; {problem}"));
    }
    line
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
pub fn issue_url(status: &Value, manifest: Option<&Value>) -> String {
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
    fields.push(("printer_details", printer_details(status, manifest)));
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

/// The most recently modified file in `dir` whose name starts with `prefix` and ends with `suffix`, as its name in the
/// bundle's logs folder and its path.
fn newest_log(dir: &Path, prefix: &str, suffix: &str) -> Option<(String, PathBuf)> {
    fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .filter(|entry| {
            let name = entry.file_name().to_string_lossy().into_owned();
            name.starts_with(prefix) && name.ends_with(suffix)
        })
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
        })
        .map(|(_, path)| {
            let file_name = path
                .file_name()
                .map(|name| name.to_string_lossy().into_owned())
                .unwrap_or_default();
            (format!("logs/{file_name}"), path)
        })
}

/// What a support issue needs, by its name in the bundle: Klipper's and Moonraker's logs, today's and the last rotated
/// one, Valve Oil's Box link log, memory log, and Klipper modules report, the newest install and uninstall logs and the
/// USB hand-off's log, the boot animation's log of the last boot, and what Valve Oil's own runs wrote. The last
/// Diagnostics report goes in dated ([`dated_diagnostics`]).
fn files() -> Vec<(String, PathBuf)> {
    let logs = host(LOGS);
    let mut files = Vec::new();
    for name in ["klippy.log", "moonraker.log"] {
        files.push((format!("logs/{name}"), logs.join(name)));
        files.extend(newest_log(&logs, &format!("{name}."), ""));
    }
    // Each installer run writes its own log; the newest of each says what the last one did (issue #565).
    files.extend(newest_log(&logs, "valve-oil-install-", ".log"));
    files.extend(newest_log(&logs, "valve-oil-uninstall-", ".log"));
    files.push((
        "logs/valve-oil-usb-handoff.log".into(),
        logs.join("valve-oil-usb-handoff.log"),
    ));
    files.push(("logs/vo_box_link.log".into(), logs.join("vo_box_link.log")));
    files.push(("logs/vo_memory.log".into(), host(super::memory::LOG)));
    files.extend(newest_log(&logs, "vo_memory.log.", ""));
    // Whether the boot animation played and why it ended, which says why a touchscreen stayed on the logo (#604).
    files.push(("logs/vo_boot_animation.log".into(), logs.join("vo_boot_animation.log")));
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
        ("valve-oil/RELEASE_METADATA.yaml".into(), host(RELEASE_METADATA)),
        ("valve-oil/klipper-launch.json".into(), host(STATUS_FILE_KLIPPER)),
        ("valve-oil/time-zone.json".into(), host(super::time_zone::RECORD_FILE)),
        ("valve-oil/clock.json".into(), host(super::clock::RECORD_FILE)),
        ("firmware_manifest.json".into(), host(FIRMWARE_MANIFEST)),
    ]);
    files.into_iter().filter(|(_, path)| plain_file(path)).collect()
}

/// The support bundle as an unnamed temporary file in the service's folder, read from the start: the status and printer
/// details this service reports, a snapshot of who holds the memory, the newest part of each file in [`files`], and
/// the last Diagnostics report with when it ran.
pub fn bundle(status: &Value) -> io::Result<File> {
    let dir = host(STATE_DIR);
    fs::create_dir_all(&dir)?;
    let path = dir.join(format!("tmp-bundle-{}-{}", std::process::id(), super::jobs::uuid4()));
    let file = File::options().read(true).write(true).create_new(true).open(&path)?;
    fs::remove_file(&path)?;
    let mut archive = ZipWriter::new(file);
    let details = printer_details(status, firmware_manifest().as_ref());
    archive.add_bytes("printer-details.txt", (details + "\n").as_bytes())?;
    archive.add_bytes(
        "valve-oil-status.json",
        (pyjson::dumps_indented(status, 2, false) + "\n").as_bytes(),
    )?;
    archive.add_bytes("memory-now.txt", super::memory::bundle_snapshot().as_bytes())?;
    for (name, path) in files() {
        if let Err(error) = add_tail(&mut archive, &name, &path) {
            log(&format!("Support bundle left out {name}: {error}"));
        }
    }
    if let Some(report) = dated_diagnostics(&diagnostics_report(), status, unix_now()) {
        archive.add_bytes("valve-oil/diagnostics.txt", report.as_bytes())?;
    }
    match kernel_records() {
        Ok(Some((records, booted))) => {
            archive.add_bytes(KERNEL_USB_LOG, usb_lines(&records, booted).as_bytes())?;
            archive.add_bytes(KERNEL_WARNINGS_LOG, warning_lines(&records, booted).as_bytes())?;
        }
        Ok(None) => {}
        Err(error) => log(&format!("Support bundle left out the kernel's messages: {error}")),
    }
    super::support_extras::add(&mut archive)?;
    let mut file = archive.finish()?;
    file.seek(SeekFrom::Start(0))?;
    Ok(file)
}

/// The last Diagnostics report under a line that says when it ran and on which release, since it stays until the next
/// check and may be from an earlier release than the one installed. The time is the report's, which is written when
/// the check finishes; the release is the one its printer details name. None without a report.
fn dated_diagnostics(path: &Path, status: &Value, now: i64) -> Option<String> {
    if !plain_file(path) {
        return None;
    }
    let file = File::open(path).ok()?;
    let ran = file.metadata().ok()?.mtime();
    let mut report = String::new();
    file.take(MAX_DIAGNOSTICS_REPORT).read_to_string(&mut report).ok()?;
    // As the printer details' first line gives it, with a dev build's commit, since dev builds share a version.
    let release = report.lines().take(4).find_map(|line| line.strip_prefix("Valve Oil: "));
    let details = printer_details(status, firmware_manifest().as_ref());
    let installed = details.lines().next().and_then(|line| line.strip_prefix("Valve Oil: "));
    let made = match release {
        Some("not installed") | None => "on a release it doesn't name".to_string(),
        Some(release) if Some(release) == installed => format!("on Valve Oil {release}, the build installed now"),
        Some(release) => match installed {
            Some("not installed") | None => format!("on Valve Oil {release}. Valve Oil is not installed now"),
            Some(installed) => format!("on Valve Oil {release}. Valve Oil {installed} is installed now"),
        },
    };
    let when = match now - ran {
        age if age < 0 => String::new(),
        age => format!(", {} before this support bundle was made", age_text(age)),
    };
    Some(format!(
        "[This report is from the Diagnostics check that finished at {}{when}, {made}.]\n\n{report}",
        vo_common::jobs::utc(ran)
    ))
}

/// A report is at most 2 MB, as the check's own limit.
const MAX_DIAGNOSTICS_REPORT: u64 = 2 * 1024 * 1024 + 65536;

/// `age` in seconds as minutes, hours, or days.
fn age_text(age: i64) -> String {
    let (count, unit) = match age {
        age if age < 120 => return "a minute or less".to_string(),
        age if age < 2 * 3600 => (age / 60, "minutes"),
        age if age < 2 * 86_400 => (age / 3600, "hours"),
        age => (age / 86_400, "days"),
    };
    format!("{count} {unit}")
}

fn unix_now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |elapsed| elapsed.as_secs() as i64)
}

/// The kernel's records since the printer started, as /dev/kmsg gives them, and when the printer started in seconds
/// since 1970. None when the kernel's log can't be opened.
fn kernel_records() -> io::Result<Option<(String, f64)>> {
    use std::os::unix::fs::OpenOptionsExt;
    let mut kmsg = match File::options()
        .read(true)
        .custom_flags(libc::O_NONBLOCK)
        .open(host(KMSG))
    {
        Ok(kmsg) => kmsg,
        Err(_) => return Ok(None),
    };
    // Each read of /dev/kmsg gives one record and fails with EAGAIN after the newest; a record overwritten while it is
    // read fails with EPIPE, and the next read goes on from the oldest still kept.
    let mut records = Vec::new();
    let mut buffer = vec![0u8; 16 * 1024];
    while records.len() < MAX_KMSG_BYTES {
        match kmsg.read(&mut buffer) {
            Ok(0) => break,
            Ok(count) => records.extend_from_slice(&buffer[..count]),
            Err(error) if error.raw_os_error() == Some(libc::EPIPE) => continue,
            Err(error) if error.kind() == io::ErrorKind::WouldBlock => break,
            Err(error) => return Err(error),
        }
    }
    let since_boot = super::timer::monotonic_now();
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |elapsed| elapsed.as_secs_f64());
    Ok(Some((String::from_utf8_lossy(&records).into_owned(), now - since_boot)))
}

/// The USB, hub, and drive records of /dev/kmsg's `<priority>,<sequence>,<microseconds since boot>,<flags>;<message>`
/// lines, as `<UTC time> [<seconds since boot>] <message>`, under a line that says what they are. `booted` is when the
/// printer started, in seconds since 1970. The indented lines after a record, its device properties, are left out. A
/// USB drive, Box, or board that drops off the bus shows here and nowhere else in the bundle.
fn usb_lines(records: &str, booted: f64) -> String {
    kernel_lines(
        records,
        booted,
        "Kernel messages about USB devices, hubs, and drives since the printer started.",
        |_, message| about_usb(message),
    )
}

/// The kernel's warnings and errors, and its messages about memory and serial ports at any level, as [`usb_lines`]
/// gives them: the out-of-memory killer, a serial port such as the THR's losing bytes, storage errors, and crashes.
/// Each of the out-of-memory killer's reports is kept whole, from the line saying who invoked it to the one naming
/// what it killed: its table of processes, and its biggest slab caches when the kernel holds more than the programs
/// do. #837's bundle had neither, so it couldn't say what held 250 MB.
fn warning_lines(records: &str, booted: f64) -> String {
    let mut in_report = false;
    kernel_lines(
        records,
        booted,
        "Kernel warnings and errors, messages about memory and serial ports, and the out-of-memory killer's reports, \
         since the printer started.",
        |level, message| {
            let lower = message.to_ascii_lowercase();
            in_report |= lower.contains("invoked oom-killer");
            let keep = in_report
                || level <= 4
                || ["out of memory", "oom", "killed process", "ttys", "overrun"]
                    .iter()
                    .any(|word| lower.contains(word));
            in_report &= !lower.contains("killed process");
            keep
        },
    )
}

fn kernel_lines(records: &str, booted: f64, title: &str, mut keep: impl FnMut(u32, &str) -> bool) -> String {
    let mut lines = vec![format!(
        "{title} Times are UTC, from the kernel's seconds since it started."
    )];
    for record in records.split('\n') {
        let Some((prefix, message)) = record.split_once(';') else {
            continue;
        };
        let mut fields = prefix.split(',');
        let Some(level) = fields.next().and_then(|field| field.parse::<u32>().ok()) else {
            continue;
        };
        let Some(micros) = fields.nth(1).and_then(|field| field.parse::<u64>().ok()) else {
            continue;
        };
        if !keep(level & 7, message) {
            continue;
        }
        let seconds = micros as f64 / 1e6;
        let time = vo_common::jobs::utc((booted + seconds).floor() as i64);
        lines.push(format!("{time} [{seconds:12.6}] {message}"));
    }
    lines.join("\n") + "\n"
}

/// A kernel message about a USB device or hub, the SCSI layer under a USB drive, a drive (`sda`, `sdb1`), or the
/// filesystems USB drives carry.
fn about_usb(message: &str) -> bool {
    let lower = message.to_ascii_lowercase();
    if [
        "usb",
        "scsi",
        "fat-fs",
        "ntfs",
        "exfat",
        "i/o error",
        "over-current",
        "overcurrent",
    ]
    .iter()
    .any(|word| lower.contains(word))
        || lower.starts_with("hub ")
    {
        return true;
    }
    let bytes = lower.as_bytes();
    (0..bytes.len().saturating_sub(2)).any(|at| {
        bytes[at..].starts_with(b"sd")
            && (at == 0 || !bytes[at - 1].is_ascii_alphanumeric())
            && bytes[at + 2].is_ascii_lowercase()
            && bytes.get(at + 3).is_none_or(|next| !next.is_ascii_alphabetic())
    })
}

fn add_tail(archive: &mut ZipWriter, name: &str, path: &Path) -> io::Result<()> {
    add_capped(archive, name, path, SUPPORT_LOG_BYTES)
}

/// The file at `path` as `name`, its last `limit` bytes from the start of a line when it holds more.
pub(super) fn add_capped(archive: &mut ZipWriter, name: &str, path: &Path, limit: u64) -> io::Result<()> {
    let source = File::open(path)?;
    let info = source.metadata()?;
    let size = info.len();
    let mut reader = BufReader::with_capacity(1024 * 1024, source);
    let mut entry = archive.start(name, info.mtime())?;
    if size > limit {
        reader.seek(SeekFrom::Start(size - limit))?;
        // The rest of a line cut in two.
        let mut cut = Vec::new();
        reader.read_until(b'\n', &mut cut)?;
        let left_out = if size >= 1024 * 1024 {
            format!("{} MB", size / (1024 * 1024))
        } else {
            format!("{} KB", size / 1024)
        };
        entry.write(format!("[The start of this {left_out} file is left out.]\n").as_bytes())?;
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
    fn the_kernel_usb_log_keeps_usb_hub_and_drive_messages_with_their_time() {
        let records = "6,0,0,-;Booting Linux on physical CPU 0x0000000000\n\
            6,812,28162856029,-;usb 2-1.3: USB disconnect, device number 15\n \
            SUBSYSTEM=usb\n \
            DEVICE=c189:14\n\
            6,813,28162900000,-;sd 0:0:0:0: [sda] 30310400 512-byte logical blocks\n\
            6,814,28162900100,-;  sda: sda1\n\
            3,815,28163000000,-;FAT-fs (sda1): Volume was not properly unmounted.\n\
            3,816,28163000500,-;hub 2-1:1.0: port 3 disabled by hub (EMI?), re-enabling...\n\
            6,817,28163044339,-;mmc1: new HS200 MMC card at address 0001\n\
            6,818,28163044400,-;sdhci: Secure Digital Host Controller Interface driver\n\
            6,819,28163044500,c;dwmmc_rockchip ff480000.dwmmc: IDMAC supports 32-bit address mode.\n\
            not a record\n";
        // The printer started at 2026-12-07T06:42:29Z, so 28162.856 s later is 14:31:51.
        let booted = 1_796_625_749.0;
        assert_eq!(
            usb_lines(records, booted),
            "Kernel messages about USB devices, hubs, and drives since the printer started. Times are UTC, from the \
             kernel's seconds since it started.\n\
             2026-12-07T14:31:51Z [28162.856029] usb 2-1.3: USB disconnect, device number 15\n\
             2026-12-07T14:31:51Z [28162.900000] sd 0:0:0:0: [sda] 30310400 512-byte logical blocks\n\
             2026-12-07T14:31:51Z [28162.900100]   sda: sda1\n\
             2026-12-07T14:31:52Z [28163.000000] FAT-fs (sda1): Volume was not properly unmounted.\n\
             2026-12-07T14:31:52Z [28163.000500] hub 2-1:1.0: port 3 disabled by hub (EMI?), re-enabling...\n"
        );
    }

    #[test]
    fn the_kernel_warnings_log_keeps_warnings_and_memory_and_serial_port_messages() {
        let records = "6,0,0,-;Booting Linux on physical CPU 0x0000000000\n\
            6,812,28162856029,-;usb 2-1.3: USB disconnect, device number 15\n\
            4,813,28162900000,-;EXT4-fs warning (device mmcblk0p6): ext4_dx_add_entry: Directory index full!\n\
            6,814,28163000000,-;ttyS4: 1 input overrun(s)\n\
            4,815,28163000100,-;python invoked oom-killer: gfp_mask=0x1100cca(GFP_HIGHUSER_MOVABLE), order=0\n\
            6,816,28163000200,-;Unreclaimable slab info:\n\
            6,817,28163000300,-;kmalloc-128           251456KB     251456KB\n\
            6,818,28163000400,-;[   1015]  1001  1015    37500        0    32768    26000             0 python3\n\
            3,819,28163000500,-;Out of memory: Killed process 1015 (python3) total-vm:150000kB\n\
            6,820,28163044339,-;mmc1: new HS200 MMC card at address 0001\n";
        let booted = 1_796_625_749.0;
        assert_eq!(
            warning_lines(records, booted),
            "Kernel warnings and errors, messages about memory and serial ports, and the out-of-memory killer's \
             reports, since the printer started. Times are UTC, from the kernel's seconds since it started.\n\
             2026-12-07T14:31:51Z [28162.900000] EXT4-fs warning (device mmcblk0p6): ext4_dx_add_entry: Directory index \
             full!\n\
             2026-12-07T14:31:52Z [28163.000000] ttyS4: 1 input overrun(s)\n\
             2026-12-07T14:31:52Z [28163.000100] python invoked oom-killer: gfp_mask=0x1100cca(GFP_HIGHUSER_MOVABLE), \
             order=0\n\
             2026-12-07T14:31:52Z [28163.000200] Unreclaimable slab info:\n\
             2026-12-07T14:31:52Z [28163.000300] kmalloc-128           251456KB     251456KB\n\
             2026-12-07T14:31:52Z [28163.000400] [   1015]  1001  1015    37500        0    32768    26000             0 \
             python3\n\
             2026-12-07T14:31:52Z [28163.000500] Out of memory: Killed process 1015 (python3) total-vm:150000kB\n"
        );
    }

    #[test]
    fn the_bundled_diagnostics_report_says_when_it_ran_and_on_which_release() {
        let dir = std::env::temp_dir().join(format!("vo-diagnostics-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("diagnostics.txt");
        let status = |installed: &str, commit: Option<&str>| {
            json!({"release": {"installed": installed, "channel": commit.map(|_| "dev"), "commit": commit},
                   "klipper": {}})
        };
        assert_eq!(dated_diagnostics(&path, &status("26.12.06.1", None), 0), None);
        let report = "Printer details:\nValve Oil: 26.11.28.1\nKernel: 5.10.160\n\nValve Oil diagnostics\n";
        fs::write(&path, report).unwrap();
        let ran = File::open(&path).unwrap().metadata().unwrap().mtime();
        let dated = dated_diagnostics(&path, &status("26.12.06.1", None), ran + 10 * 86_400 + 5).unwrap();
        assert_eq!(
            dated,
            format!(
                "[This report is from the Diagnostics check that finished at {}, 10 days before this support bundle \
                 was made, on Valve Oil 26.11.28.1. Valve Oil 26.12.06.1 is installed now.]\n\n{report}",
                vo_common::jobs::utc(ran)
            )
        );
        let same = dated_diagnostics(&path, &status("26.11.28.1", None), ran + 3 * 3600).unwrap();
        assert!(same.contains(
            ", 3 hours before this support bundle was made, on Valve Oil 26.11.28.1, the build installed now.]\n\n\
             Printer details:\n"
        ));
        // Dev builds share a version, so their commits tell them apart.
        fs::write(&path, report.replace("26.11.28.1", "26.12.06.1 (dev build 0385dc6)")).unwrap();
        let dev = dated_diagnostics(&path, &status("26.12.06.1", Some("6347f6d")), ran + 3 * 3600).unwrap();
        assert!(dev.contains(
            "on Valve Oil 26.12.06.1 (dev build 0385dc6). Valve Oil 26.12.06.1 (dev build 6347f6d) is installed now.]"
        ));
        let ran = File::open(&path).unwrap().metadata().unwrap().mtime();
        let dev = dated_diagnostics(&path, &status("26.12.06.1", Some("0385dc6")), ran).unwrap();
        assert!(dev.contains("on Valve Oil 26.12.06.1 (dev build 0385dc6), the build installed now.]"));
        // A clock set back since says only when it ran.
        let earlier = dated_diagnostics(&path, &status("26.12.06.1", None), ran - 60).unwrap();
        assert!(earlier.contains(&format!("finished at {}, on Valve Oil", vo_common::jobs::utc(ran))));
        assert_eq!(age_text(90), "a minute or less");
        assert_eq!(age_text(7000), "116 minutes");
        assert_eq!(age_text(2 * 86_400 - 1), "47 hours");
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn the_klipper_line_gives_the_version_and_the_launchers_problem() {
        assert_eq!(
            klipper_line(&json!({"version": "v0.13.0-vo.1", "problem": null})),
            "Klipper: Valve Oil's v0.13.0-vo.1"
        );
        assert_eq!(
            klipper_line(&json!({"version": "v0.13.0-vo.1",
                                 "problem": "QIDI's firmware changed since Valve Oil's Klipper was installed."})),
            "Klipper: Valve Oil's v0.13.0-vo.1; QIDI's firmware changed since Valve Oil's Klipper was installed."
        );
        assert_eq!(
            klipper_line(&json!({"version": null, "problem": "Valve Oil's Klipper files are missing."})),
            "Klipper: Valve Oil's, version unknown; Valve Oil's Klipper files are missing."
        );
        assert_eq!(
            klipper_line(&json!({"version": null, "problem": null})),
            "Klipper: QIDI's"
        );
    }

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
        let url = issue_url(&status, None);
        assert!(url.starts_with(
            "https://github.com/thelegendtubaguy/valve-oil/issues/new?template=bug-report.yml&printer=QIDI%20Max%204&install_source=Dev%20prerelease&printer_details=Valve%20Oil%3A%20not%20installed%0A"
        ));
    }

    #[test]
    fn the_issue_link_picks_every_printer_the_form_lists() {
        let form = include_str!("../../../../.github/ISSUE_TEMPLATE/bug-report.yml");
        let printers = form
            .split("id: printer\n")
            .nth(1)
            .unwrap()
            .split("validations:")
            .next()
            .unwrap();
        let names: Vec<&str> = printers
            .lines()
            .filter_map(|line| line.trim().strip_prefix("- "))
            .filter(|name| name.starts_with("QIDI "))
            .collect();
        assert!(names.len() >= 4, "{names:?}");
        for name in names {
            let url = issue_url(&json!({"printer": {"name": name}, "release": {}, "klipper": {}}), None);
            assert!(url.contains(&format!("&printer={}&", quote(name))), "{url}");
        }
        let url = issue_url(
            &json!({"printer": {"name": "QIDI Plus 4"}, "release": {}, "klipper": {}}),
            None,
        );
        assert!(!url.contains("printer="), "{url}");
    }
}
