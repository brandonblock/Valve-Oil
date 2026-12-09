//! A service's job files under `~/.cache/valve-oil/<service>/`: the job record (`job.json`), its output (`job.log`),
//! and its exit status (`job.rc`).
//!
//! A job runs from its own session, so it outlives a request and a restart of the service that started it. The shell
//! that starts it writes the command's exit status to `job.rc`; a job whose `job.rc` is missing when its process is
//! gone stopped before it finished.

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};

use serde_json::Value;

use crate::paths;

/// The start of the shell script that runs a job's command line (`"$@"`) and writes its exit status to the file the
/// job's `rc_env` variable names, which [`JobFiles::start`] appends.
const RECORD_STATUS: &str = "\"$@\"; echo $? > \"$";

/// A service's job files.
#[derive(Clone, Debug)]
pub struct JobFiles {
    pub dir: PathBuf,
    pub record: PathBuf,
    pub log: PathBuf,
    pub rc: PathBuf,
}

impl JobFiles {
    /// The job files in `dir`, a printer path such as `/home/qidi/.cache/valve-oil/status`.
    pub fn new(dir: &str) -> JobFiles {
        let dir = paths::host(dir);
        JobFiles {
            record: dir.join("job.json"),
            log: dir.join("job.log"),
            rc: dir.join("job.rc"),
            dir,
        }
    }

    /// The job record when it is a JSON object with a string `id`.
    pub fn read(&self) -> Option<serde_json::Map<String, Value>> {
        match read_json(&self.record, 262_144)? {
            Value::Object(map) if map.get("id").is_some_and(Value::is_string) => Some(map),
            _ => None,
        }
    }

    /// Replace the job record in one rename.
    pub fn write(&self, record: &Value) -> io::Result<()> {
        write_json(&self.record, record)
    }

    /// The exit status the job recorded, if it finished.
    pub fn exit_status(&self) -> Option<i32> {
        fs::read_to_string(&self.rc).ok()?.trim().parse().ok()
    }

    /// Start `command` as a job from a new session, with its output in `job.log` and its exit status recorded in
    /// `job.rc` through the environment variable `rc_env`, which the job's environment also gets. `env` is added to
    /// the service's own environment. Clears an earlier `job.rc` first.
    pub fn start(&self, command: &[String], cwd: &Path, rc_env: &str, env: &[(&str, &str)]) -> io::Result<Child> {
        fs::create_dir_all(&self.dir)?;
        match fs::remove_file(&self.rc) {
            Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
            _ => {}
        }
        let output = File::create(&self.log)?;
        let mut shell = Command::new("/bin/sh");
        shell
            .arg("-c")
            .arg(format!("{RECORD_STATUS}{rc_env}\""))
            .arg("sh")
            .args(command)
            .current_dir(cwd)
            .stdin(Stdio::null())
            .stdout(output.try_clone()?)
            .stderr(output)
            .env(rc_env, &self.rc);
        for (name, value) in env {
            shell.env(name, value);
        }
        // SAFETY: setsid(2) is async-signal-safe and touches no memory.
        unsafe {
            shell.pre_exec(|| {
                if libc::setsid() < 0 {
                    return Err(io::Error::last_os_error());
                }
                Ok(())
            });
        }
        shell.spawn()
    }

    /// The last `lines` lines of the job's output.
    pub fn log_tail(&self, lines: usize) -> Vec<String> {
        tail(&self.log, lines)
    }
}

/// A JSON file of at most `limit` bytes, or None when it is missing, larger, or not JSON.
pub fn read_json(path: &Path, limit: u64) -> Option<Value> {
    let mut bytes = Vec::new();
    File::open(path).ok()?.take(limit + 1).read_to_end(&mut bytes).ok()?;
    if bytes.len() as u64 > limit {
        return None;
    }
    serde_json::from_slice(&bytes).ok()
}

/// Write `value` to `path` through `<path>.tmp` and a rename, as the Python services did (`with_suffix(".tmp")`, `json.dumps`).
pub fn write_json(path: &Path, value: &Value) -> io::Result<()> {
    let temporary = path.with_extension("tmp");
    let mut file = File::create(&temporary)?;
    file.write_all(crate::pyjson::dumps(value).as_bytes())?;
    drop(file);
    fs::rename(&temporary, path)
}

/// The last `lines` lines of a text file, read with invalid UTF-8 replaced and broken as Python's `splitlines` breaks
/// them, so a progress line ended by `\r` is a line of its own; empty when it can't be read. Only the file's end is read,
/// further back until it holds the lines.
pub fn tail(path: &Path, lines: usize) -> Vec<String> {
    tail_from(path, lines, TAIL_WINDOW)
}

/// How much of a log's end [`tail`] reads first, which holds 200 lines of any log seen.
const TAIL_WINDOW: u64 = 64 * 1024;

fn tail_from(path: &Path, lines: usize, mut window: u64) -> Vec<String> {
    use std::io::{Seek, SeekFrom};
    let Ok(mut file) = File::open(path) else {
        return Vec::new();
    };
    let Ok(size) = file.metadata().map(|info| info.len()) else {
        return Vec::new();
    };
    loop {
        let start = size.saturating_sub(window);
        let mut bytes = Vec::new();
        if file.seek(SeekFrom::Start(start)).is_err() || file.read_to_end(&mut bytes).is_err() {
            return Vec::new();
        }
        // From a part way in, the text starts after the first `\n`: the line before it may be cut, and a byte that is
        // ASCII is never part of a longer character, so what follows decodes and breaks as it does in the whole file.
        let text = if start == 0 {
            &bytes[..]
        } else {
            match bytes.iter().position(|byte| *byte == b'\n') {
                Some(end) => &bytes[end + 1..],
                None => &[][..],
            }
        };
        let text = String::from_utf8_lossy(text);
        let all = crate::pytext::splitlines(&text);
        if start == 0 || all.len() >= lines {
            return all[all.len().saturating_sub(lines)..]
                .iter()
                .map(|line| line.to_string())
                .collect();
        }
        window = window.saturating_mul(4);
    }
}

/// Whether process `pid` exists, as `os.kill(pid, 0)` tells, counting one owned by another user.
pub fn alive(pid: i64) -> bool {
    if pid <= 0 || pid > i64::from(libc::pid_t::MAX) {
        return false;
    }
    // SAFETY: signal 0 only checks the process exists.
    if unsafe { libc::kill(pid as libc::pid_t, 0) } == 0 {
        return true;
    }
    io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

/// This boot's ID, which tells a record from an earlier boot. Read once, as it can't change while a service runs.
pub fn boot_id() -> Option<String> {
    static ID: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    if let Some(id) = ID.get() {
        return Some(id.clone());
    }
    let text = fs::read_to_string(paths::host("/proc/sys/kernel/random/boot_id")).ok()?;
    let id = text.trim();
    (!id.is_empty()).then(|| ID.get_or_init(|| id.to_string()).clone())
}

/// The time now in UTC as `2026-12-06T10:00:00Z`.
pub fn now_utc() -> String {
    let seconds = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs() as i64)
        .unwrap_or(0);
    utc(seconds)
}

/// `seconds` since 1970 in UTC as `2026-12-06T10:00:00Z`.
pub fn utc(seconds: i64) -> String {
    let days = seconds.div_euclid(86_400);
    let rest = seconds.rem_euclid(86_400);
    // Howard Hinnant's days-to-civil.
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        rest / 3600,
        rest % 3600 / 60,
        rest % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{Duration, Instant};

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("vo-common-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn a_job_records_its_output_and_exit_status() {
        let dir = scratch("job");
        let files = JobFiles::new(dir.to_str().unwrap());
        fs::write(&files.rc, "9\n").unwrap();
        let command = [
            "/bin/sh".to_string(),
            "-c".to_string(),
            "echo \"hello $GREETING\"; exit 4".to_string(),
        ];
        let mut child = files
            .start(&command, &dir, "VO_TEST_RC", &[("GREETING", "printer")])
            .unwrap();
        child.wait().unwrap();
        assert_eq!(files.exit_status(), Some(4));
        assert_eq!(files.log_tail(10), ["hello printer"]);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_job_runs_in_its_own_session() {
        let dir = scratch("session");
        let files = JobFiles::new(dir.to_str().unwrap());
        let command = ["/bin/sh".to_string(), "-c".to_string(), "exec sleep 5".to_string()];
        let mut child = files.start(&command, &dir, "VO_TEST_RC", &[]).unwrap();
        let pid = child.id() as libc::pid_t;
        // SAFETY: getsid(2) only reads the process's session.
        let session = unsafe { libc::getsid(pid) };
        child.kill().unwrap();
        child.wait().unwrap();
        assert_eq!(session, pid);
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn records_are_replaced_whole_and_read_back() {
        let dir = scratch("record");
        let files = JobFiles::new(dir.to_str().unwrap());
        assert!(files.read().is_none());
        files
            .write(&serde_json::json!({"id": "abc", "state": "running"}))
            .unwrap();
        assert_eq!(files.read().unwrap()["state"], "running");
        files.write(&serde_json::json!({"state": "no id"})).unwrap();
        assert!(files.read().is_none());
        assert!(!dir.join("job.tmp").exists());
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn tail_keeps_the_last_lines() {
        let dir = scratch("tail");
        fs::write(dir.join("log"), "one\ntwo\nthree\n").unwrap();
        assert_eq!(tail(&dir.join("log"), 2), ["two", "three"]);
        fs::write(dir.join("log"), "10%\r50%\r\ndone\n").unwrap();
        assert_eq!(tail(&dir.join("log"), 3), ["10%", "50%", "done"]);
        assert!(tail(&dir.join("missing"), 2).is_empty());
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn tail_from_the_end_is_the_tail_of_the_whole_file() {
        fn whole(path: &Path, lines: usize) -> Vec<String> {
            let text = String::from_utf8_lossy(&fs::read(path).unwrap()).into_owned();
            let all = crate::pytext::splitlines(&text);
            all[all.len().saturating_sub(lines)..]
                .iter()
                .map(|line| line.to_string())
                .collect()
        }
        let dir = scratch("tail-window");
        let log = dir.join("log");
        // Line ends of every kind, characters of every length, and bytes that aren't UTF-8, at every cut.
        let pieces: [&[u8]; 12] = [
            b"a",
            b"\n",
            b"\r",
            b"\r\n",
            "\u{85}".as_bytes(),
            "\u{2028}".as_bytes(),
            "\u{e9}".as_bytes(),
            "\u{1f600}".as_bytes(),
            b"\xff",
            b"\xe2\x80",
            b"\x0b",
            b"progress 50%",
        ];
        let mut seed: u64 = 0x9e37_79b9_7f4a_7c15;
        for round in 0..400 {
            let mut bytes = Vec::new();
            for _ in 0..(round % 60) {
                seed ^= seed << 13;
                seed ^= seed >> 7;
                seed ^= seed << 17;
                bytes.extend_from_slice(pieces[(seed % pieces.len() as u64) as usize]);
            }
            fs::write(&log, &bytes).unwrap();
            for lines in [0, 1, 3, 200] {
                for window in [1, 2, 5, 16, 1 << 16] {
                    assert_eq!(
                        tail_from(&log, lines, window),
                        whole(&log, lines),
                        "{bytes:?} {lines} {window}"
                    );
                }
            }
        }
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn processes_are_alive_until_reaped() {
        assert!(alive(i64::from(std::process::id())));
        assert!(!alive(0));
        assert!(!alive(-5));
        let mut child = Command::new("/bin/sh").arg("-c").arg("exit 0").spawn().unwrap();
        let pid = i64::from(child.id());
        child.wait().unwrap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while alive(pid) && Instant::now() < deadline {}
        assert!(!alive(pid));
    }

    #[test]
    fn times_are_utc() {
        assert_eq!(utc(0), "1970-01-01T00:00:00Z");
        assert_eq!(utc(1_796_558_400), "2026-12-06T12:00:00Z");
        assert_eq!(utc(951_782_400), "2000-02-29T00:00:00Z");
    }
}
