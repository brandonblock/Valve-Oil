//! What the support bundle holds beside the logs and records [`super::support`] adds: the board firmware tools' reports
//! from their newest runs, the printer's Klipper config, Valve Oil's filament library, the last print's slicer
//! settings, and the printer's services, uptime, and free disk space. Each part that can't be read is left out and logged; none stops the bundle.

use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom};
use std::os::unix::fs::MetadataExt;
use std::path::{Component, Path, PathBuf};
use std::time::Duration;

use rusqlite::{Connection, OpenFlags};
use vo_common::{command, pyjson};

use super::support::add_capped;
use super::util::{host, log, plain_file};
use super::zip::ZipWriter;
use crate::qidi_agent::files::zip::Archive;

const PRINTER_DATA: &str = "/home/qidi/printer_data";

/// Valve Oil's filament library, and the copy of it in QIDI's format that the VO screen reads.
const FILAMENT_LIBRARY: &str = "/home/qidi/printer_data/valve_oil/filaments.db";
const FILAMENT_COPY: &str = "/home/qidi/printer_data/valve_oil/qidi-filaments.json";
/// A library is a few hundred kilobytes; one far past that is left out rather than held in memory.
const FILAMENT_LIBRARY_BYTES: u64 = 16 * 1024 * 1024;

/// Each board firmware tool's folder of runs, one folder per run (`thr-vnsg3qzf`), in the printer's data folder.
const BOARD_RUNS: [&str; 3] = [
    ".vo_thr_firmware_backups",
    ".vo_mainboard_firmware_backups",
    ".vo_box_firmware_backups",
];
/// The runs of each tool that go in, newest first.
const BOARD_RUNS_KEPT: usize = 3;
/// What a run wrote that says what happened: the tool's output and its reports. Board images are left out.
const BOARD_RUN_TEXT: [&str; 5] = [".stdout", ".stderr", ".json", ".log", ".txt"];
const BOARD_RUN_FILE_BYTES: u64 = 256 * 1024;

/// The config folders besides the top one whose `.cfg` files go in: Valve Oil's macros and QIDI's.
const CONFIG_FOLDERS: [&str; 2] = ["vo-macros", "klipper-macros-qd"];
const CONFIG_FILE_BYTES: u64 = 1024 * 1024;

const ANSWER: Duration = Duration::from_secs(2);
/// The start of a G-code file, with the slicer's header and its first moves.
const GCODE_HEAD_BYTES: u64 = 64 * 1024;
/// How far from the end of a G-code file the slicer's config block is looked for.
const GCODE_TAIL_BYTES: u64 = 1024 * 1024;
const CONFIG_BLOCK: &str = "; CONFIG_BLOCK_START";
/// A .gcode.3mf's slicer settings: every setting it was sliced with, and the plates, filaments, and slicer version.
const PROJECT_SETTINGS: [&str; 2] = ["Metadata/project_settings.config", "Metadata/slice_info.config"];
const PROJECT_SETTINGS_BYTES: usize = 4 * 1024 * 1024;

/// The services whose state and restarts go in: Klipper, Moonraker, the web server, QIDI's touchscreen app, and Valve
/// Oil's.
const SERVICES: [&str; 5] = [
    "klipper.service",
    "moonraker.service",
    "nginx.service",
    "qidi-client.service",
    "vo-*.service",
];
const SERVICE_PROPERTIES: &str =
    "Id,ActiveState,SubState,Result,NRestarts,ExecMainStartTimestamp,ExecMainExitTimestamp,ExecMainStatus";
const SYSTEMCTL_TIME: Duration = Duration::from_secs(5);

pub fn add(archive: &mut ZipWriter) -> io::Result<()> {
    board_runs(archive);
    config(archive);
    filament_library(archive, &host(FILAMENT_LIBRARY), &host(FILAMENT_COPY))?;
    last_print(archive)?;
    archive.add_bytes("system.txt", system().as_bytes())
}

fn add_or_log(archive: &mut ZipWriter, name: &str, path: &Path, limit: u64) {
    if let Err(error) = add_capped(archive, name, path, limit) {
        log(&format!("Support bundle left out {name}: {error}"));
    }
}

fn name_of(path: &Path) -> Option<String> {
    path.file_name().map(|name| name.to_string_lossy().into_owned())
}

fn modified(path: &Path) -> f64 {
    path.symlink_metadata()
        .map_or(0.0, |info| info.mtime() as f64 + info.mtime_nsec() as f64 / 1e9)
}

/// The board firmware tools' reports from each tool's newest runs, as `board-firmware/<run>/<file>`: what the tool
/// printed and its JSON reports, which say why a flash, restore, or snapshot failed (issue #680).
fn board_runs(archive: &mut ZipWriter) {
    for folder in BOARD_RUNS {
        let mut runs: Vec<PathBuf> = fs::read_dir(host(PRINTER_DATA).join(folder))
            .into_iter()
            .flatten()
            .flatten()
            .map(|entry| entry.path())
            .filter(|path| path.is_dir() && !path.is_symlink())
            .collect();
        runs.sort_by(|a, b| modified(b).total_cmp(&modified(a)));
        for run in runs.into_iter().take(BOARD_RUNS_KEPT) {
            let Some(run_name) = name_of(&run) else {
                continue;
            };
            for (relative, path) in files_in(&run, 3, &|name: &str| {
                BOARD_RUN_TEXT.iter().any(|suffix| name.ends_with(suffix))
            }) {
                add_or_log(
                    archive,
                    &format!("board-firmware/{run_name}/{relative}"),
                    &path,
                    BOARD_RUN_FILE_BYTES,
                );
            }
        }
    }
}

/// The regular files in `dir` and in its folders `depth - 1` deep whose names `wanted` takes, by their path under it,
/// sorted. Links are left out.
fn files_in(dir: &Path, depth: usize, wanted: &dyn Fn(&str) -> bool) -> Vec<(String, PathBuf)> {
    let mut found = Vec::new();
    let mut entries: Vec<PathBuf> = fs::read_dir(dir)
        .into_iter()
        .flatten()
        .flatten()
        .map(|entry| entry.path())
        .collect();
    entries.sort();
    for path in entries {
        let Some(name) = name_of(&path) else {
            continue;
        };
        if plain_file(&path) && wanted(&name) {
            found.push((name, path));
        } else if depth > 1 && path.is_dir() && !path.is_symlink() {
            for (relative, inner) in files_in(&path, depth - 1, wanted) {
                found.push((format!("{name}/{relative}"), inner));
            }
        }
    }
    found
}

/// Klipper's backup of printer.cfg from a SAVE_CONFIG, `printer-20261211_132924.cfg`.
fn saved_config_backup(name: &str) -> bool {
    name.strip_prefix("printer-")
        .and_then(|rest| rest.strip_suffix(".cfg"))
        .is_some_and(|stamp| {
            stamp.len() == 15
                && stamp
                    .bytes()
                    .enumerate()
                    .all(|(at, byte)| if at == 8 { byte == b'_' } else { byte.is_ascii_digit() })
        })
}

/// The printer's Klipper config as `config/<file>`: the `.cfg` files in the config folder, such as printer.cfg, box.cfg,
/// and saved_variables.cfg, and in Valve Oil's and QIDI's macro folders, so a report shows what an operator changed.
/// Klipper's SAVE_CONFIG backups and links are left out.
fn config(archive: &mut ZipWriter) {
    let root = host(PRINTER_DATA).join("config");
    let is_config = |name: &str| name.ends_with(".cfg") && !saved_config_backup(name);
    let mut files = files_in(&root, 1, &is_config);
    for folder in CONFIG_FOLDERS {
        files.extend(
            files_in(&root.join(folder), 1, &is_config)
                .into_iter()
                .map(|(name, path)| (format!("{folder}/{name}"), path)),
        );
    }
    for (relative, path) in files {
        add_or_log(archive, &format!("config/{relative}"), &path, CONFIG_FILE_BYTES);
    }
}

/// Valve Oil's filament library as `valve-oil/filaments.db`, a copy SQLite makes with what its write-ahead log holds,
/// and the VO screen's copy's size and modified time as `valve-oil/filament-copy.txt`. Without a library, as before an
/// install that brings it, both are left out, as missing files are.
fn filament_library(archive: &mut ZipWriter, database: &Path, copy: &Path) -> io::Result<()> {
    if !plain_file(database) {
        return Ok(());
    }
    match library_snapshot(database, &host(super::jobs::STATE_DIR)) {
        Ok(bytes) => archive.add_bytes("valve-oil/filaments.db", &bytes)?,
        Err(error) => log(&format!("Support bundle left out valve-oil/filaments.db: {error}")),
    }
    archive.add_bytes("valve-oil/filament-copy.txt", copy_details(copy).as_bytes())
}

/// The library's bytes as one file, through `VACUUM INTO` a temporary file in `dir`, read-only on the library, so
/// changes still in its write-ahead log are in it and a write while the bundle is made doesn't tear it.
fn library_snapshot(database: &Path, dir: &Path) -> Result<Vec<u8>, String> {
    let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let connection = Connection::open_with_flags(database, flags).map_err(|error| error.to_string())?;
    connection
        .busy_timeout(Duration::from_secs(5))
        .map_err(|error| error.to_string())?;
    fs::create_dir_all(dir).map_err(|error| error.to_string())?;
    let path = dir.join(format!(
        "tmp-filaments-{}-{}.db",
        std::process::id(),
        super::jobs::uuid4()
    ));
    let target = path.to_str().ok_or("the temporary path isn't text")?;
    let made = connection
        .execute("VACUUM INTO ?1", [target])
        .map_err(|error| error.to_string());
    let bytes = made.and_then(|_| {
        let size = fs::metadata(&path).map_err(|error| error.to_string())?.len();
        if size > FILAMENT_LIBRARY_BYTES {
            return Err(format!("it is {size} bytes"));
        }
        fs::read(&path).map_err(|error| error.to_string())
    });
    let _ = fs::remove_file(&path);
    bytes
}

/// The VO screen's copy's path, size, and modified time, or why they can't be read.
fn copy_details(copy: &Path) -> String {
    match copy.metadata() {
        Ok(info) => format!(
            "{}: {} bytes, modified {}\n",
            copy.display(),
            info.len(),
            vo_common::jobs::utc(info.mtime())
        ),
        Err(error) if error.kind() == io::ErrorKind::NotFound => format!("{}: missing\n", copy.display()),
        Err(error) => format!("{}: {}\n", copy.display(), vo_common::device::strerror(&error)),
    }
}

/// The last print in Moonraker's history as `last-print/job.json`, and the slicer settings of its file: a .gcode.3mf's
/// project settings and slice info, or a G-code file's start and the config block the slicer writes at its end.
fn last_print(archive: &mut ZipWriter) -> io::Result<()> {
    let answer = match super::live::moonraker().get_json("/server/history/list?limit=1&order=desc", ANSWER) {
        Ok(answer) => answer,
        Err(_) => return Ok(()),
    };
    let Some(job) = answer["result"]["jobs"].get(0).filter(|job| job.is_object()) else {
        return Ok(());
    };
    archive.add_bytes(
        "last-print/job.json",
        (pyjson::dumps_indented(job, 2, false) + "\n").as_bytes(),
    )?;
    let Some(file) = job["filename"].as_str().and_then(gcode_path) else {
        return Ok(());
    };
    if !plain_file(&file) {
        return Ok(());
    }
    let added = if file.to_string_lossy().to_ascii_lowercase().ends_with(".3mf") {
        project_settings(archive, &file)
    } else {
        gcode_settings(archive, &file)
    };
    if let Err(error) = added {
        log(&format!(
            "Support bundle left out the last print's slicer settings: {error}"
        ));
    }
    Ok(())
}

/// A file in the G-code folder by its name in Moonraker's history, which is relative and stays inside the folder.
fn gcode_path(name: &str) -> Option<PathBuf> {
    let relative = Path::new(name);
    let inside = !name.is_empty()
        && relative
            .components()
            .all(|component| matches!(component, Component::Normal(_)));
    inside.then(|| host(PRINTER_DATA).join("gcodes").join(relative))
}

fn project_settings(archive: &mut ZipWriter, file: &Path) -> Result<(), String> {
    let mut project = Archive::open(file)?;
    for member in PROJECT_SETTINGS {
        if project.member(member).is_none() {
            continue;
        }
        let data = project.read_limited(member, PROJECT_SETTINGS_BYTES)?;
        let name = member.rsplit('/').next().unwrap_or(member);
        archive
            .add_bytes(&format!("last-print/{name}"), &data)
            .map_err(|error| error.to_string())?;
    }
    Ok(())
}

fn gcode_settings(archive: &mut ZipWriter, file: &Path) -> Result<(), String> {
    let error = |error: io::Error| error.to_string();
    let mut source = File::open(file).map_err(error)?;
    let size = source.metadata().map_err(error)?.len();
    let mut head = Vec::new();
    (&mut source)
        .take(GCODE_HEAD_BYTES)
        .read_to_end(&mut head)
        .map_err(error)?;
    // Up to the last whole line.
    if size > GCODE_HEAD_BYTES {
        if let Some(end) = head.iter().rposition(|byte| *byte == b'\n') {
            head.truncate(end + 1);
        }
    }
    archive.add_bytes("last-print/start.gcode", &head).map_err(error)?;
    let from = size.saturating_sub(GCODE_TAIL_BYTES);
    source.seek(SeekFrom::Start(from)).map_err(error)?;
    let mut tail = Vec::new();
    source.read_to_end(&mut tail).map_err(error)?;
    let marker = CONFIG_BLOCK.as_bytes();
    if let Some(at) = tail.windows(marker.len()).rposition(|window| window == marker) {
        archive
            .add_bytes("last-print/config-block.gcode", &tail[at..])
            .map_err(error)?;
    }
    Ok(())
}

/// How long the printer has been up, its load, the free space on its disks, and the state and restarts of the services
/// that run it.
fn system() -> String {
    let mut lines = Vec::new();
    match fs::read_to_string(host("/proc/uptime"))
        .ok()
        .and_then(|text| text.split_whitespace().next()?.parse::<f64>().ok())
    {
        Some(seconds) => {
            let minutes = (seconds / 60.0) as u64;
            lines.push(format!(
                "Up: {} days {} hours {} minutes",
                minutes / 1440,
                minutes / 60 % 24,
                minutes % 60
            ));
        }
        None => lines.push("Up: unknown".into()),
    }
    match fs::read_to_string(host("/proc/loadavg")) {
        Ok(text) => lines.push(format!(
            "Load: {}",
            text.split_whitespace().take(3).collect::<Vec<_>>().join(" ")
        )),
        Err(_) => lines.push("Load: unknown".into()),
    }
    let mut seen = Vec::new();
    for (label, path) in [("/", "/"), ("printer_data", PRINTER_DATA), ("/tmp", "/tmp")] {
        let path = host(path);
        let Ok(device) = path.metadata().map(|info| info.dev()) else {
            continue;
        };
        if seen.contains(&device) {
            continue;
        }
        seen.push(device);
        lines.push(match free_space(&path) {
            Some((free, total)) => format!(
                "Disk {label}: {} MB free of {} MB",
                free / (1024 * 1024),
                total / (1024 * 1024)
            ),
            None => format!("Disk {label}: unknown"),
        });
    }
    lines.push(String::new());
    lines.push("Services:".into());
    let mut args = vec!["show", "--no-pager", "-p", SERVICE_PROPERTIES];
    args.extend(SERVICES);
    match command::run(Path::new("systemctl"), &args, SYSTEMCTL_TIME) {
        Ok(output) if !output.timed_out => lines.push(output.stdout.trim_end().to_string()),
        _ => lines.push("unknown".into()),
    }
    lines.join("\n") + "\n"
}

/// Bytes free to a user and in all, on the filesystem that holds `path`.
fn free_space(path: &Path) -> Option<(u64, u64)> {
    use std::os::unix::ffi::OsStrExt;
    let path = std::ffi::CString::new(path.as_os_str().as_bytes()).ok()?;
    let mut stat: libc::statvfs = unsafe { std::mem::zeroed() };
    // SAFETY: `path` is a NUL-terminated string and `stat` is a statvfs the call fills in.
    if unsafe { libc::statvfs(path.as_ptr(), &mut stat) } != 0 {
        return None;
    }
    let block = stat.f_frsize as u64;
    Some((stat.f_bavail as u64 * block, stat.f_blocks as u64 * block))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn klippers_save_config_backups_are_told_apart() {
        assert!(saved_config_backup("printer-20261211_132924.cfg"));
        assert!(!saved_config_backup("printer.cfg"));
        assert!(!saved_config_backup("printer-old.cfg"));
        assert!(!saved_config_backup("printer-20261211-132924.cfg"));
    }

    #[test]
    fn the_filament_library_goes_in_whole_with_what_its_log_holds() {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!("vo-bundle-filaments-{}-{nanos}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let database = dir.join("filaments.db");
        let writer = Connection::open(&database).unwrap();
        writer
            .execute_batch(include_str!("../../../../installer/filaments/schema.sql"))
            .unwrap();
        writer
            .execute(
                "INSERT INTO operator (id, origin, position, name, entry) VALUES ('QFJ00', 'own', 0, 'Acme PLA', '{}')",
                [],
            )
            .unwrap();
        // The writer stays open, so the row is still in the write-ahead log.
        assert!(dir.join("filaments.db-wal").exists());
        let bytes = library_snapshot(&database, &dir.join("state")).unwrap();
        let snapshot = dir.join("snapshot.db");
        fs::write(&snapshot, &bytes).unwrap();
        let read = Connection::open(&snapshot).unwrap();
        let name: String = read
            .query_row("SELECT name FROM merged WHERE id = 'QFJ00'", [], |row| row.get(0))
            .unwrap();
        assert_eq!(name, "Acme PLA");
        // The temporary copy is gone.
        assert_eq!(fs::read_dir(dir.join("state")).unwrap().count(), 0);
        drop(writer);
        // A missing library is left out, and the copy's details say it's missing.
        assert!(library_snapshot(&dir.join("missing.db"), &dir.join("state")).is_err());
        let copy = dir.join("qidi-filaments.json");
        assert_eq!(copy_details(&copy), format!("{}: missing\n", copy.display()));
        fs::write(&copy, "{}\n").unwrap();
        assert!(copy_details(&copy).starts_with(&format!("{}: 3 bytes, modified 20", copy.display())));
    }

    #[test]
    fn only_files_inside_the_gcode_folder_are_read() {
        assert!(gcode_path("part.gcode").is_some());
        assert!(gcode_path("USB/part.gcode.3mf").is_some());
        assert!(gcode_path("../config/printer.cfg").is_none());
        assert!(gcode_path("/etc/passwd").is_none());
        assert!(gcode_path("").is_none());
    }
}
