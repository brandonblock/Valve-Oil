//! The plate thumbnails of .gcode.3mf print files, which QIDI's touchscreen app wrote until Valve Oil patched that duty
//! out of it.
//!
//! QIDI's Moonraker only names a .gcode.3mf file's thumbnail: `.thumbs/<folder>/<name>.gcode/plate_<N>.png`, from
//! printer_data/gcodes, for `<folder>/<name>.gcode.3mf` and its plate N. The app wrote the picture there, copying
//! `Metadata/plate_<N>.png` out of the archive for every plate `Metadata/slice_info.config` lists, when a file was
//! written or moved in, for every file already there at its start, and for every file in a folder that appeared, such
//! as a USB drive's. It removed the file's folder of pictures when the file was deleted or moved away, and a folder's
//! when the folder was. This does the same, from Moonraker's file list changes:
//!
//! - a file created, changed, or moved in gets its pictures written again;
//! - a file deleted or moved away loses its folder, and a folder its folder of folders;
//! - a file moved within printer_data/gcodes is rescanned by Moonraker, which otherwise keeps naming the pictures
//!   under the old name, and so are the files of a folder moved there;
//! - at the start, a created folder, and a USB drive mounted, the files under it whose pictures are missing or older
//!   than the file get them, one file at a time behind the other work, with a pause after each.
//!
//! Each picture is read from the archive's central directory and its own member, never the whole archive, and is
//! written to a temporary file in its folder, then renamed over the old one.

use std::collections::VecDeque;
use std::fs::{self, File};
use std::io::{ErrorKind, Write};
use std::os::unix::fs::MetadataExt;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;

use serde_json::{json, Value};
use vo_common::clock;

use super::files::{number, walk, xml_children, zip};
use super::Agent;

fn log(message: &str) {
    println!("vo_qidi_thumbnails: {message}");
}

/// The print files the app wrote pictures for.
const EXTENSION: &str = ".gcode.3mf";
const THUMBS: &str = ".thumbs";
const SLICE_INFO: &str = "Metadata/slice_info.config";
/// The most slice_info.config and a plate picture may hold once inflated.
const SLICE_INFO_LIMIT: usize = 8 * 1024 * 1024;
const PICTURE_LIMIT: usize = 8 * 1024 * 1024;
/// The pause after each file a scan writes pictures for, so a scan of a full drive stays in the background.
const SCAN_PAUSE_SECONDS: f64 = 0.1;

#[derive(Clone, Debug, PartialEq)]
enum Job {
    /// Write a file's pictures again.
    Write(String),
    /// Remove a file's folder of pictures, or a folder's folder.
    Remove { path: String, folder: bool },
    /// Ask Moonraker to read a file's metadata again, so it names the file's pictures by its new name.
    Rescan(String),
    /// Give the files under a folder ("" for every file) the pictures they lack, or with `moved`, write every file's
    /// pictures again and rescan it.
    Scan { folder: String, moved: bool },
    /// One file a scan found.
    Found { path: String, moved: bool },
}

#[derive(Default)]
struct Queue {
    jobs: VecDeque<Job>,
    /// Files a scan found, taken one at a time once no other job waits: (path, moved).
    found: VecDeque<(String, bool)>,
}

#[derive(Default)]
pub struct Thumbnails {
    queue: Mutex<Queue>,
    waiting: Condvar,
    /// Whether a refused write was logged since the last one that worked, so a scan of a folder the agent can't
    /// write in logs once.
    refused_logged: Mutex<bool>,
}

fn is_print_file(path: &str) -> bool {
    path.ends_with(EXTENSION)
}

/// A path from Moonraker, relative to printer_data/gcodes, as plain names only.
fn relative(path: &str) -> Option<PathBuf> {
    let path = Path::new(path);
    path.components()
        .all(|component| matches!(component, Component::Normal(_)))
        .then(|| path.to_path_buf())
}

/// The folder of a file's pictures, relative to printer_data/gcodes: `.thumbs/<folder>/<name>.gcode` for
/// `<folder>/<name>.gcode.3mf`, as QIDI's Moonraker names it.
fn picture_folder(path: &str) -> Option<PathBuf> {
    let stem = path.strip_suffix(".3mf")?;
    Some(Path::new(THUMBS).join(relative(stem)?))
}

/// The plates `Metadata/slice_info.config` lists, by their index, as the app and the file list read them; plate 1
/// when it lists none.
fn plates(archive: &mut zip::Archive) -> Vec<String> {
    let mut found = Vec::new();
    if archive.member(SLICE_INFO).is_some() {
        if let Ok(config) = archive.read_limited(SLICE_INFO, SLICE_INFO_LIMIT) {
            let text = String::from_utf8_lossy(&config);
            let text = text.strip_prefix('\u{feff}').unwrap_or(&text);
            let options = roxmltree::ParsingOptions {
                allow_dtd: true,
                ..roxmltree::ParsingOptions::default()
            };
            if let Ok(document) = roxmltree::Document::parse_with_options(text, options) {
                let all_plates = document.root_element().descendants().filter(|node| {
                    node.is_element() && node.tag_name().namespace().is_none() && node.tag_name().name() == "plate"
                });
                for plate in all_plates {
                    let index = xml_children(plate, "metadata")
                        .filter(|item| item.attribute("key") == Some("index"))
                        .last()
                        .and_then(|item| item.attribute("value"));
                    let index = number(index, found.len() as i64 + 1).to_string();
                    if !found.contains(&index) {
                        found.push(index);
                    }
                }
            }
        }
    }
    if found.is_empty() {
        found.push("1".into());
    }
    found
}

/// Write `bytes` to `destination` through a temporary file beside it, synced before the rename.
fn write_atomically(destination: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let name = destination
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("picture");
    let temporary = destination.with_file_name(format!(".{name}.vo-{}", std::process::id()));
    let written = (|| {
        let mut file = File::create(&temporary)?;
        file.write_all(bytes)?;
        file.sync_all()?;
        fs::rename(&temporary, destination)
    })();
    if written.is_err() {
        let _ = fs::remove_file(&temporary);
    }
    written
}

/// Whether the file's folder of pictures has a plate picture no older than the file.
fn has_pictures(gcodes: &Path, path: &str) -> bool {
    let (Some(folder), Ok(file)) = (picture_folder(path), fs::metadata(gcodes.join(path))) else {
        return false;
    };
    let folder = gcodes.join(folder);
    let current = |picture: std::io::Result<fs::Metadata>| {
        picture.is_ok_and(|picture| picture.len() > 0 && picture.mtime() >= file.mtime())
    };
    // Nearly every file has a plate 1, which needs no listing of the folder.
    if current(fs::symlink_metadata(folder.join("plate_1.png"))) {
        return true;
    }
    let Ok(entries) = fs::read_dir(folder) else {
        return false;
    };
    entries.flatten().any(|entry| {
        let name = entry.file_name();
        let name = name.to_string_lossy();
        name.starts_with("plate_") && name.ends_with(".png") && current(entry.metadata())
    })
}

impl Thumbnails {
    fn push(&self, job: Job) {
        let mut queue = self.queue.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if !queue.jobs.contains(&job) {
            queue.jobs.push_back(job);
        }
        self.waiting.notify_one();
    }

    /// The next job: the oldest waiting, else the next file a scan found.
    fn next(&self) -> Job {
        let mut queue = self.queue.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        loop {
            if let Some(job) = queue.jobs.pop_front() {
                return job;
            }
            if let Some((path, moved)) = queue.found.pop_front() {
                return Job::Found { path, moved };
            }
            queue = self
                .waiting
                .wait(queue)
                .unwrap_or_else(|poisoned| poisoned.into_inner());
        }
    }

    /// Give every file under printer_data/gcodes the pictures it lacks.
    pub fn scan_all(&self) {
        self.push(Job::Scan {
            folder: String::new(),
            moved: false,
        });
    }

    /// Give the files on a USB drive just mounted the pictures they lack.
    pub fn scan_usb(&self) {
        self.push(Job::Scan {
            folder: "USB".into(),
            moved: false,
        });
    }

    /// Moonraker's notify_filelist_changed: the jobs for each change, queued in order.
    pub fn file_change(&self, params: Option<&Value>) {
        let Some(Value::Array(changes)) = params else {
            return;
        };
        for change in changes {
            for job in jobs(change) {
                self.push(job);
            }
        }
    }

    fn refused(&self, what: &str, error: &std::io::Error) {
        let mut logged = self
            .refused_logged
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if error.kind() == ErrorKind::PermissionDenied {
            if *logged {
                return;
            }
            *logged = true;
        }
        log(&format!("{what}: {error}"));
    }

    fn worked(&self) {
        *self
            .refused_logged
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner()) = false;
    }

    /// Copy each listed plate's picture out of the file into its folder. Returns whether any was written.
    fn write(&self, gcodes: &Path, path: &str) -> bool {
        let Some(folder) = picture_folder(path) else {
            return false;
        };
        let mut archive = match zip::Archive::open(&gcodes.join(path)) {
            Ok(archive) => archive,
            Err(error) => {
                // A file deleted or moved again before its turn is no failure.
                if gcodes.join(path).exists() {
                    log(&format!("can't read {path}: {error}"));
                }
                return false;
            }
        };
        let folder = gcodes.join(folder);
        if let Err(error) = fs::create_dir_all(&folder) {
            self.refused(&format!("can't make {}", folder.display()), &error);
            return false;
        }
        let mut wrote = false;
        for index in plates(&mut archive) {
            let member = format!("Metadata/plate_{index}.png");
            if archive.member(&member).is_none() {
                continue;
            }
            let picture = match archive.read_limited(&member, PICTURE_LIMIT) {
                Ok(picture) => picture,
                Err(error) => {
                    log(&format!("can't read {member} of {path}: {error}"));
                    continue;
                }
            };
            let destination = folder.join(format!("plate_{index}.png"));
            match write_atomically(&destination, &picture) {
                Ok(()) => {
                    self.worked();
                    wrote = true;
                }
                Err(error) => self.refused(&format!("can't write {}", destination.display()), &error),
            }
        }
        wrote
    }

    fn remove(&self, gcodes: &Path, path: &str, folder: bool) {
        let pictures = if folder {
            relative(path).map(|path| Path::new(THUMBS).join(path))
        } else {
            picture_folder(path)
        };
        // Never .thumbs itself.
        let Some(pictures) = pictures.filter(|pictures| pictures != Path::new(THUMBS)) else {
            return;
        };
        let pictures = gcodes.join(pictures);
        match fs::remove_dir_all(&pictures) {
            Ok(()) => {}
            Err(error) if error.kind() == ErrorKind::NotFound => {}
            Err(error) => self.refused(&format!("can't remove {}", pictures.display()), &error),
        }
    }

    fn rescan(agent: &Agent, path: &str) {
        if let Err(error) = agent.call("server.files.metascan", Some(json!({"filename": path}))) {
            log(&format!("Moonraker's rescan of {path} failed: {error}"));
        }
    }

    /// Queue the print files under a folder for the scan to take.
    fn find(&self, gcodes: &Path, folder: &str, moved: bool) {
        let Some(start) = relative(folder) else {
            return;
        };
        let mut found = Vec::new();
        walk(&gcodes.join(start), &mut found);
        let prefix = format!("{}/", gcodes.to_string_lossy());
        let mut queue = self.queue.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        for (path, _) in found {
            let Some(path) = path.strip_prefix(&prefix) else {
                continue;
            };
            // Moonraker hides what is under a folder whose name starts with a dot, .thumbs among them.
            if !is_print_file(path) || path.split('/').any(|name| name.starts_with('.')) {
                continue;
            }
            queue.found.push_back((path.to_string(), moved));
        }
    }

    fn run(&self, agent: &Agent, job: Job) {
        let gcodes = agent.printer_data.join("gcodes");
        match job {
            Job::Write(path) => {
                self.write(&gcodes, &path);
            }
            Job::Remove { path, folder } => self.remove(&gcodes, &path, folder),
            Job::Rescan(path) => Thumbnails::rescan(agent, &path),
            Job::Scan { folder, moved } => self.find(&gcodes, &folder, moved),
            Job::Found { path, moved } => self.found(agent, &gcodes, &path, moved),
        }
    }

    /// One file a scan found, skipped when it has its pictures, unless it was moved.
    fn found(&self, agent: &Agent, gcodes: &Path, path: &str, moved: bool) {
        if !moved && has_pictures(gcodes, path) {
            return;
        }
        let wrote = self.write(gcodes, path);
        if moved {
            Thumbnails::rescan(agent, path);
        }
        if wrote || moved {
            thread::sleep(clock::seconds(SCAN_PAUSE_SECONDS));
        }
    }
}

fn item(change: &Value, key: &str) -> Option<(String, String)> {
    let item = change.get(key)?;
    let root = item.get("root")?.as_str()?.to_string();
    let path = item.get("path")?.as_str()?.to_string();
    Some((root, path))
}

/// The jobs one of Moonraker's file list changes makes.
fn jobs(change: &Value) -> Vec<Job> {
    let action = change.get("action").and_then(Value::as_str).unwrap_or("");
    let gcodes = |item: &Option<(String, String)>| {
        item.as_ref()
            .filter(|(root, _)| root == "gcodes")
            .map(|(_, path)| path.clone())
    };
    let target = gcodes(&item(change, "item"));
    let source = gcodes(&item(change, "source_item"));
    let mut jobs = Vec::new();
    match action {
        "create_file" | "modify_file" => {
            if let Some(path) = target.filter(|path| is_print_file(path)) {
                jobs.push(Job::Write(path));
            }
        }
        "delete_file" => {
            if let Some(path) = target.filter(|path| is_print_file(path)) {
                jobs.push(Job::Remove { path, folder: false });
            }
        }
        "move_file" => {
            let within = source.is_some();
            if let Some(path) = source.filter(|path| is_print_file(path)) {
                jobs.push(Job::Remove { path, folder: false });
            }
            if let Some(path) = target.filter(|path| is_print_file(path)) {
                jobs.push(Job::Write(path.clone()));
                // Moonraker keeps a file's metadata through a move within gcodes, naming its old pictures.
                if within {
                    jobs.push(Job::Rescan(path));
                }
            }
        }
        "create_dir" => {
            if let Some(path) = target {
                jobs.push(Job::Scan {
                    folder: path,
                    moved: false,
                });
            }
        }
        "delete_dir" => {
            if let Some(path) = target {
                jobs.push(Job::Remove { path, folder: true });
            }
        }
        "move_dir" => {
            let within = source.is_some();
            if let Some(path) = source {
                jobs.push(Job::Remove { path, folder: true });
            }
            if let Some(path) = target {
                jobs.push(Job::Scan {
                    folder: path,
                    moved: within,
                });
            }
        }
        "root_update" if target.is_some() => {
            jobs.push(Job::Scan {
                folder: String::new(),
                moved: false,
            });
        }
        _ => {}
    }
    jobs
}

/// The worker that takes the jobs, one at a time, and the scan of every file at the start.
pub fn start(agent: &Arc<Agent>) {
    agent.thumbnails.scan_all();
    let worker = Arc::clone(agent);
    thread::spawn(move || loop {
        let job = worker.thumbnails.next();
        worker.thumbnails.run(&worker, job);
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pictures_are_named_as_qidis_moonraker_names_them() {
        assert_eq!(
            picture_folder("USB/part.gcode.3mf"),
            Some(PathBuf::from(".thumbs/USB/part.gcode"))
        );
        assert_eq!(
            picture_folder("part.gcode.3mf"),
            Some(PathBuf::from(".thumbs/part.gcode"))
        );
        assert_eq!(picture_folder("../part.gcode.3mf"), None);
        assert_eq!(picture_folder("/etc/part.gcode.3mf"), None);
        assert!(is_print_file("a/b.gcode.3mf"));
        assert!(!is_print_file("project.3mf"));
        assert!(!is_print_file("part.gcode"));
    }

    #[test]
    fn changes_make_the_apps_jobs() {
        let change = |action: &str, path: &str, source: Option<&str>| {
            let mut change = json!({"action": action, "item": {"root": "gcodes", "path": path}});
            if let Some(source) = source {
                change["source_item"] = json!({"root": "gcodes", "path": source});
            }
            jobs(&change)
        };
        assert_eq!(
            change("create_file", "a.gcode.3mf", None),
            vec![Job::Write("a.gcode.3mf".into())]
        );
        assert_eq!(change("modify_file", "a.gcode", None), vec![]);
        assert_eq!(
            change("delete_file", "USB/a.gcode.3mf", None),
            vec![Job::Remove {
                path: "USB/a.gcode.3mf".into(),
                folder: false
            }]
        );
        assert_eq!(
            change("move_file", "b.gcode.3mf", Some("a.gcode.3mf")),
            vec![
                Job::Remove {
                    path: "a.gcode.3mf".into(),
                    folder: false
                },
                Job::Write("b.gcode.3mf".into()),
                Job::Rescan("b.gcode.3mf".into()),
            ]
        );
        assert_eq!(
            change("move_dir", "new", Some("old")),
            vec![
                Job::Remove {
                    path: "old".into(),
                    folder: true
                },
                Job::Scan {
                    folder: "new".into(),
                    moved: true
                }
            ]
        );
        assert_eq!(
            change("create_dir", "USB", None),
            vec![Job::Scan {
                folder: "USB".into(),
                moved: false
            }]
        );
        let elsewhere = json!({"action": "create_file", "item": {"root": "config", "path": "a.gcode.3mf"}});
        assert_eq!(jobs(&elsewhere), vec![]);
    }
}
