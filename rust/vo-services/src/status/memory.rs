//! The low-memory watcher: names the processes holding the printer's memory when it runs short.
//!
//! The printers have 486 MB and no memory cgroups, so processes that grow fast can push the rest into zram and stall
//! Klipper. In issue #594 available memory fell from 158 MB to 19 MB in about 5 s as 46 sshd processes started, one per
//! SSH connection, and the OOM killer then killed OctoEverywhere, the biggest single process, mostly swapped out.
//! Klipper's `Stats` lines show the fall but not who caused it. Once a second this thread reads `/proc/meminfo`. When
//! available memory is low, or falls fast toward low, it writes a snapshot to [`LOG`]: the time, available and free
//! memory, swap used and free, the kernel's memory it can't free, and the process names and then the single processes holding the most memory and growing
//! the most, resident and swapped, with how much each grew since a baseline taken before the fall. It writes one
//! snapshot when an event starts, one more if memory falls a good deal further, and a line when memory has recovered,
//! with the lowest point and how long it lasted.
//!
//! It walks `/proc` for a baseline at most every 10 s while available memory moves, once a minute while it holds
//! steady, and not at all during an event. See rust/README.md for what it costs. Its buffers are
//! allocated once, so it asks for no memory while memory is short. The support bundle carries the log and a snapshot
//! taken as the bundle is made ([`bundle_snapshot`]).

use std::ffi::{CStr, CString};
use std::fmt::Write as _;
use std::fs::{self, File, OpenOptions};
use std::io::{self, BufRead as _, Write as _};
use std::os::fd::FromRawFd;
use std::os::unix::ffi::OsStrExt;
use std::os::unix::fs::{FileExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard, OnceLock};
use std::time::{Instant, SystemTime, UNIX_EPOCH};

use super::util::{host, log};

/// The snapshots, in Fluidd's and Moonraker's logs folder, and rotated to `vo_memory.log.1` at [`LOG_LIMIT`].
pub const LOG: &str = "/home/qidi/printer_data/logs/vo_memory.log";
/// About 150 snapshots; with the rotated copy the log never takes more than 512 KB.
const LOG_LIMIT: u64 = 256 * 1024;
const PROC: &str = "/proc";

/// kB in a MB, as `/proc` counts.
const MB: u64 = 1024;
/// Below this an event starts. The busiest printers sit at 118 MB or more (#594's Max 4 with two add-ons spent 99.9% of
/// a day above that), and Klipper froze between 42 and 19 MB, so this is well under normal and still ahead of a stall.
const LOW: u64 = 64 * MB;
/// A fall of this much within [`FALL_SECONDS`] to below [`FALL_GATE`] also starts one, a sample or two before [`LOW`]
/// would: #594's spike fell 89 MB in 2 s to 69 MB. Nothing else in that day's log fell more than 35 MB in 5 s.
const FALL: u64 = 60 * MB;
/// 5 s and half a sample's slack.
const FALL_SECONDS: f64 = 5.5;
const FALL_GATE: u64 = 128 * MB;
/// A second snapshot when available memory falls this much below where the event started.
const DEEPER: u64 = 32 * MB;
/// An event ends once available memory has stayed at or above this for [`RECOVERED_SECONDS`].
const RECOVERED: u64 = 96 * MB;
const RECOVERED_SECONDS: f64 = 10.0;
const SAMPLE_SECONDS: f64 = 1.0;
/// A baseline at most every 10 s while available memory moves by [`MOVED`] or more since the last, and otherwise every
/// minute, so an idle printer's processes are read once a minute.
const BASELINE_SECONDS: f64 = 10.0;
const STEADY_SECONDS: f64 = 60.0;
const MOVED: u64 = 8 * MB;
/// One baseline in this many reads every pid, the rest only those with memory of their own.
const FULL_EVERY: u32 = 6;

/// More processes than a printer runs; past this a walk stops counting.
const MAX_PROCESSES: usize = 1024;
/// The processes holding the most memory that a snapshot lists, and how many more that grew the most.
const TOP: usize = 10;
const GROWERS: usize = 5;
/// The process names a snapshot lists by the memory of all their processes together.
const GROUPS: usize = 8;
/// Only growth of at least this much counts as growing.
const GREW: i64 = MB as i64;
const COMMAND_CHARS: usize = 100;
/// A process's `status` is about 1.3 KB.
const READ_BYTES: usize = 8192;
const SAMPLES: usize = 16;

/// What `/proc/meminfo` says, in kB.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Meminfo {
    pub available: u64,
    pub free: u64,
    pub swap_total: u64,
    pub swap_free: u64,
    /// SUnreclaim: the kernel's slab that it can't free, 25 to 30 MB on a printer that is well. #837's Plus 5 held
    /// about 250 MB after 7 days up, and only a restart gave it back. 0 when `/proc/meminfo` doesn't give it.
    pub unreclaimable: u64,
}

impl Meminfo {
    pub fn swap_used(&self) -> u64 {
        self.swap_total.saturating_sub(self.swap_free)
    }
}

/// Each line with its end, which libc finds many bytes at a time.
fn lines(mut text: &[u8]) -> impl Iterator<Item = &[u8]> {
    std::iter::from_fn(move || {
        let line = text;
        let length = text.skip_until(b'\n').ok().filter(|length| *length > 0)?;
        Some(&line[..length])
    })
}

/// `/proc/meminfo`'s MemAvailable, MemFree, SwapTotal, SwapFree, and SUnreclaim; None without MemAvailable.
pub fn parse_meminfo(text: &[u8]) -> Option<Meminfo> {
    let mut info = Meminfo::default();
    let mut available = false;
    // The kernel lists each once, the last about half way down.
    let mut left = 5;
    for line in lines(text) {
        if !matches!(line[0], b'M' | b'S') {
            continue;
        }
        let Some(colon) = line.iter().position(|byte| *byte == b':') else {
            continue;
        };
        let field = match &line[..colon] {
            b"MemAvailable" => &mut info.available,
            b"MemFree" => &mut info.free,
            b"SwapTotal" => &mut info.swap_total,
            b"SwapFree" => &mut info.swap_free,
            b"SUnreclaim" => &mut info.unreclaimable,
            _ => continue,
        };
        let Some(value) = number(&line[colon + 1..]) else {
            continue;
        };
        *field = value;
        available |= &line[..colon] == b"MemAvailable";
        left -= 1;
        if left == 0 {
            break;
        }
    }
    available.then_some(info)
}

/// The number after any spaces and tabs.
fn number(text: &[u8]) -> Option<u64> {
    let start = text.iter().position(|byte| !matches!(byte, b' ' | b'\t'))?;
    let digits = text[start..].iter().take_while(|byte| byte.is_ascii_digit()).count();
    if digits == 0 {
        return None;
    }
    std::str::from_utf8(&text[start..start + digits]).ok()?.parse().ok()
}

/// One process's memory from its `/proc/<pid>/status`, in kB.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Process {
    pub pid: u32,
    name: [u8; 16],
    name_length: u8,
    pub rss: u64,
    pub swap: u64,
}

impl Process {
    /// What it holds, resident or swapped.
    pub fn held(&self) -> u64 {
        self.rss + self.swap
    }

    pub fn name(&self) -> &str {
        std::str::from_utf8(&self.name[..usize::from(self.name_length)]).unwrap_or("?")
    }
}

/// A process's Name, VmRSS, and VmSwap; None for a kernel thread or a zombie, which have no VmRSS.
pub fn parse_status(pid: u32, text: &[u8]) -> Option<Process> {
    let mut process = Process {
        pid,
        name: [0; 16],
        name_length: 0,
        rss: 0,
        swap: 0,
    };
    let mut resident = false;
    for line in lines(text) {
        if let Some(name) = line.strip_prefix(b"Name:") {
            let name = name.trim_ascii();
            // The kernel keeps 15 bytes; cut at a character's start all the same.
            let mut length = name.len().min(15);
            while length > 0 && std::str::from_utf8(&name[..length]).is_err() {
                length -= 1;
            }
            process.name[..length].copy_from_slice(&name[..length]);
            process.name_length = length as u8;
        } else if let Some(value) = line.strip_prefix(b"VmRSS:") {
            process.rss = number(value)?;
            resident = true;
        } else if let Some(value) = line.strip_prefix(b"VmSwap:") {
            process.swap = number(value).unwrap_or(0);
            // The kernel lists it after the other two, half way down.
            if resident {
                break;
            }
        }
    }
    resident.then_some(process)
}

/// The processes of one name, now and in the baseline, in kB.
#[derive(Clone, Copy, Debug)]
struct Group {
    name: ([u8; 16], u8),
    count: u32,
    rss: u64,
    swap: u64,
    was_count: u32,
    was_held: u64,
}

impl Group {
    fn new(name: ([u8; 16], u8)) -> Group {
        Group {
            name,
            count: 0,
            rss: 0,
            swap: 0,
            was_count: 0,
            was_held: 0,
        }
    }

    fn held(&self) -> u64 {
        self.rss + self.swap
    }

    fn growth(&self) -> i64 {
        self.held() as i64 - self.was_held as i64
    }

    fn name(&self) -> &str {
        std::str::from_utf8(&self.name.0[..usize::from(self.name.1)]).unwrap_or("?")
    }
}

/// How much a process grew since the baseline, in kB.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Change {
    /// There is no baseline yet.
    Unknown,
    /// It started since.
    New,
    By(i64),
}

impl Change {
    fn growth(self, held: u64) -> i64 {
        match self {
            Change::Unknown => 0,
            Change::New => held as i64,
            Change::By(change) => change,
        }
    }
}

/// What an event of low memory is doing at one sample.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Step {
    Nothing,
    /// An event started: available memory is low, or fell `fell` kB in `seconds`.
    Started {
        fell: u64,
        seconds: f64,
    },
    /// It fell [`DEEPER`] further.
    Deeper,
    /// Available memory has stayed up for [`RECOVERED_SECONDS`].
    Recovered(Event),
}

/// An event of low memory, in kB and seconds since 1970.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Event {
    pub started: i64,
    pub start_available: u64,
    pub lowest: u64,
    pub lowest_at: i64,
    pub swap_peak: u64,
    pub deeper: bool,
    /// When available memory came back up for good, while it waits to see that it stays up.
    pub up_since: Option<(f64, i64)>,
}

/// When an event starts, deepens, and ends, from the samples alone. Times are seconds on a monotonic clock, and the
/// windows in them, so the interface tests can shorten them.
pub struct Detector {
    samples: [(f64, u64); SAMPLES],
    count: usize,
    next: usize,
    fall_window: f64,
    recovered_after: f64,
    event: Option<Event>,
}

impl Detector {
    pub fn new(fall_window: f64, recovered_after: f64) -> Detector {
        Detector {
            samples: [(0.0, 0); SAMPLES],
            count: 0,
            next: 0,
            fall_window,
            recovered_after,
            event: None,
        }
    }

    pub fn event(&self) -> Option<&Event> {
        self.event.as_ref()
    }

    /// The biggest fall to `available` from a sample in the window, and over how long.
    fn fall(&self, at: f64, available: u64) -> (u64, f64) {
        self.samples[..self.count]
            .iter()
            .filter(|(time, _)| at - time <= self.fall_window)
            .filter(|(_, before)| *before > available)
            .map(|(time, before)| (before - available, at - time))
            .fold((0, 0.0), |most, fall| {
                // The biggest fall, over the shortest time it took.
                if fall.0 > most.0 || (fall.0 == most.0 && fall.1 < most.1) {
                    fall
                } else {
                    most
                }
            })
    }

    pub fn step(&mut self, at: f64, unix: i64, info: Meminfo) -> Step {
        let available = info.available;
        let (fell, seconds) = self.fall(at, available);
        self.samples[self.next] = (at, available);
        self.next = (self.next + 1) % SAMPLES;
        self.count = (self.count + 1).min(SAMPLES);
        let Some(event) = self.event.as_mut() else {
            if available < LOW || (fell >= FALL && available < FALL_GATE) {
                self.event = Some(Event {
                    started: unix,
                    start_available: available,
                    lowest: available,
                    lowest_at: unix,
                    swap_peak: info.swap_used(),
                    deeper: false,
                    up_since: None,
                });
                return Step::Started { fell, seconds };
            }
            return Step::Nothing;
        };
        event.swap_peak = event.swap_peak.max(info.swap_used());
        if available < event.lowest {
            event.lowest = available;
            event.lowest_at = unix;
        }
        if available < RECOVERED {
            event.up_since = None;
        } else {
            let (since, _) = *event.up_since.get_or_insert((at, unix));
            if at - since >= self.recovered_after {
                let ended = *event;
                self.event = None;
                return Step::Recovered(ended);
            }
        }
        if !event.deeper && available + DEEPER <= event.start_available {
            event.deeper = true;
            return Step::Deeper;
        }
        Step::Nothing
    }
}

/// Fill the buffer from the file's start, as much as fits. A read that leaves room was the last, as `/proc` gives a file
/// whole.
fn fill(file: &File, buffer: &mut [u8]) -> io::Result<usize> {
    let mut filled = 0;
    while filled < buffer.len() {
        let room = buffer.len() - filled;
        match file.read_at(&mut buffer[filled..], filled as u64) {
            Ok(count) => {
                filled += count;
                if count < room {
                    break;
                }
            }
            Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
            Err(error) => return Err(error),
        }
    }
    Ok(filled)
}

/// Reads `/proc` without allocating: a path and a read buffer kept from one read to the next.
struct ProcFs {
    root: CString,
    path: Vec<u8>,
    buffer: Vec<u8>,
    /// `/proc/meminfo`, kept open: the kernel writes it anew for each read from its start.
    meminfo: Option<File>,
    /// The pids without memory of their own, kernel threads and zombies, from the last full walk, by pid.
    kernel: Vec<u32>,
}

impl ProcFs {
    fn new(root: &Path) -> ProcFs {
        let root = CString::new(root.as_os_str().as_bytes()).unwrap_or_default();
        let length = root.as_bytes().len();
        ProcFs {
            root,
            path: Vec::with_capacity(length + 32),
            buffer: vec![0; READ_BYTES],
            meminfo: None,
            kernel: Vec::with_capacity(MAX_PROCESSES),
        }
    }

    fn open(&mut self, pid: Option<u32>, file: &str) -> io::Result<File> {
        self.path.clear();
        self.path.extend_from_slice(self.root.as_bytes());
        if let Some(pid) = pid {
            let _ = write!(self.path, "/{pid}");
        }
        self.path.push(b'/');
        self.path.extend_from_slice(file.as_bytes());
        self.path.push(0);
        // SAFETY: the path is NUL-terminated above, and nothing else has the descriptor open(2) returns.
        unsafe {
            let fd = libc::open(self.path.as_ptr().cast(), libc::O_RDONLY | libc::O_CLOEXEC);
            if fd < 0 {
                return Err(io::Error::last_os_error());
            }
            Ok(File::from_raw_fd(fd))
        }
    }

    /// `<root>/<pid>/<file>` into the buffer, as much as fits; Err when it can't be read.
    fn read(&mut self, pid: Option<u32>, file: &str) -> io::Result<&[u8]> {
        let file = self.open(pid, file)?;
        let filled = fill(&file, &mut self.buffer)?;
        Ok(&self.buffer[..filled])
    }

    fn meminfo(&mut self) -> Option<Meminfo> {
        let (file, keep) = match self.meminfo.take() {
            Some(file) => (file, true),
            None => {
                let file = self.open(None, "meminfo").ok()?;
                // The kernel's has no size. A test's has one, and is replaced by another file.
                let keep = file.metadata().is_ok_and(|info| info.len() == 0);
                (file, keep)
            }
        };
        let filled = fill(&file, &mut self.buffer).ok()?;
        if keep {
            self.meminfo = Some(file);
        }
        parse_meminfo(&self.buffer[..filled])
    }

    /// Every process with memory of its own, by pid. A full walk reads every pid's `status` and notes those without
    /// memory; a walk that isn't full skips those, as about 70 of a printer's 120 pids are kernel threads and each read
    /// costs about 0.1 ms on the printers.
    fn walk(&mut self, into: &mut Vec<Process>, full: bool) -> io::Result<()> {
        into.clear();
        if full {
            self.kernel.clear();
        }
        // SAFETY: the directory stream is used only between opendir and closedir, and each entry's name only before
        // the next readdir.
        let dir = unsafe { libc::opendir(self.root.as_ptr()) };
        if dir.is_null() {
            return Err(io::Error::last_os_error());
        }
        loop {
            // SAFETY: as above.
            let entry = unsafe { libc::readdir(dir) };
            if entry.is_null() {
                break;
            }
            // SAFETY: d_name is a NUL-terminated name within the entry.
            let name = unsafe { CStr::from_ptr((*entry).d_name.as_ptr()) }.to_bytes();
            if name.is_empty() || !name.iter().all(u8::is_ascii_digit) {
                continue;
            }
            let Some(pid) = std::str::from_utf8(name).ok().and_then(|name| name.parse().ok()) else {
                continue;
            };
            if into.len() == MAX_PROCESSES {
                break;
            }
            if !full && self.kernel.binary_search(&pid).is_ok() {
                continue;
            }
            match self.read(Some(pid), "status").map(|text| parse_status(pid, text)) {
                Ok(Some(process)) => into.push(process),
                Ok(None) if full && self.kernel.len() < MAX_PROCESSES => self.kernel.push(pid),
                _ => {}
            }
        }
        // SAFETY: opened above and closed once.
        unsafe { libc::closedir(dir) };
        into.sort_unstable_by_key(|process| process.pid);
        self.kernel.sort_unstable();
        Ok(())
    }

    /// The start of a process's command line, its arguments joined by spaces, unprintable characters as `?`.
    fn command(&mut self, pid: u32, into: &mut String) {
        let Ok(text) = self.read(Some(pid), "cmdline") else {
            return;
        };
        let text = text.strip_suffix(b"\0").unwrap_or(text);
        for (count, character) in String::from_utf8_lossy(text).chars().enumerate() {
            if count == COMMAND_CHARS {
                into.push_str("...");
                return;
            }
            into.push(match character {
                '\0' => ' ',
                character if character.is_control() => '?',
                character => character,
            });
        }
    }
}

/// The watcher's state, shared with the support bundle's snapshot.
pub struct Watcher {
    proc_fs: ProcFs,
    log: PathBuf,
    local: vo_common::tz::Local,
    detector: Detector,
    clock: Instant,
    current: Vec<Process>,
    changes: Vec<Change>,
    order: Vec<u16>,
    by_name: Vec<Group>,
    /// The baselines: once both are taken a snapshot compares with `older`, from before `newer`, which may have caught the
    /// start of the fall.
    older: Vec<Process>,
    older_at: Option<f64>,
    newer: Vec<Process>,
    newer_at: Option<f64>,
    /// Available memory when the newer baseline was taken.
    newer_available: u64,
    baselines: u32,
    text: String,
}

impl Watcher {
    pub fn new(proc_root: &Path, log: PathBuf) -> Watcher {
        Watcher {
            proc_fs: ProcFs::new(proc_root),
            log,
            local: vo_common::tz::Local::new(),
            detector: Detector::new(scaled(FALL_SECONDS), scaled(RECOVERED_SECONDS)),
            clock: Instant::now(),
            current: Vec::with_capacity(MAX_PROCESSES),
            changes: Vec::with_capacity(MAX_PROCESSES),
            order: Vec::with_capacity(MAX_PROCESSES),
            by_name: Vec::with_capacity(MAX_PROCESSES),
            older: Vec::with_capacity(MAX_PROCESSES),
            older_at: None,
            newer: Vec::with_capacity(MAX_PROCESSES),
            newer_at: None,
            newer_available: 0,
            baselines: 0,
            text: String::with_capacity(16 * 1024),
        }
    }

    fn now(&self) -> f64 {
        self.clock.elapsed().as_secs_f64()
    }

    /// One sample: a snapshot or a line in the log when an event starts, deepens, or ends, and the baseline when due.
    pub fn tick(&mut self) {
        let Some(info) = self.proc_fs.meminfo() else {
            return;
        };
        let at = self.now();
        let unix = unix_now();
        self.text.clear();
        match self.detector.step(at, unix, info) {
            Step::Nothing => {}
            Step::Started { fell, seconds } => {
                let mut title = String::new();
                if fell >= FALL {
                    let _ = write!(
                        title,
                        "Available memory fell {} MB in {:.0} s, to {} MB.",
                        megabytes(fell),
                        seconds / scaled(1.0),
                        megabytes(info.available)
                    );
                } else {
                    let _ = write!(title, "Available memory is down to {} MB.", megabytes(info.available));
                }
                self.snapshot(&title, info, unix);
            }
            Step::Deeper => {
                let title = format!("Available memory fell further, to {} MB.", megabytes(info.available));
                self.snapshot(&title, info, unix);
            }
            Step::Recovered(event) => {
                self.heading(unix);
                let (_, back) = event.up_since.unwrap_or((at, unix));
                let _ = writeln!(
                    self.text,
                    "Memory recovered to {} MB available. It was low for {} s, at its lowest {} MB at {}, and swap \
                     use peaked at {} MB.\n",
                    megabytes(info.available),
                    (back - event.started).max(0),
                    megabytes(event.lowest),
                    vo_common::jobs::utc(event.lowest_at),
                    megabytes(event.swap_peak)
                );
            }
        }
        if !self.text.is_empty() {
            if let Err(error) = append(&self.log, &self.text, LOG_LIMIT) {
                log(&format!("Couldn't write the memory log: {error}"));
            }
        }
        let moved = info.available.abs_diff(self.newer_available) >= MOVED;
        let due = self
            .newer_at
            .is_none_or(|taken| at - taken >= scaled(if moved { BASELINE_SECONDS } else { STEADY_SECONDS }));
        if self.detector.event().is_none() && due {
            self.newer_available = info.available;
            std::mem::swap(&mut self.older, &mut self.newer);
            self.older_at = self.newer_at;
            // A full walk every minute notes new kernel threads, and pids reused.
            self.baselines += 1;
            if self
                .proc_fs
                .walk(&mut self.newer, self.baselines % FULL_EVERY == 1)
                .is_ok()
            {
                self.newer_at = Some(at);
            } else {
                self.newer.clear();
                self.newer_at = None;
            }
        }
    }

    /// `== <UTC> (local <local time>)`.
    fn heading(&mut self, unix: i64) {
        let offset = self.local.offset(unix);
        let local = unix + offset;
        let (year, month, day, hour, minute, _) = vo_common::tz::civil(local);
        let second = local.rem_euclid(60);
        let sign = if offset < 0 { '-' } else { '+' };
        let _ = writeln!(
            self.text,
            "== {} (local {year:04}-{month:02}-{day:02}T{hour:02}:{minute:02}:{second:02}{sign}{:02}:{:02})",
            vo_common::jobs::utc(unix),
            offset.abs() / 3600,
            offset.abs() % 3600 / 60
        );
    }

    /// A snapshot under `title` into the text: the time, memory and swap, and the processes holding and gaining the
    /// most, compared with the older baseline.
    fn snapshot(&mut self, title: &str, info: Meminfo, unix: i64) {
        let started = Instant::now();
        self.heading(unix);
        let _ = writeln!(self.text, "{title}");
        let _ = write!(
            self.text,
            "Available {} MB, free {} MB. Swap {} MB used and {} MB free of {} MB.",
            megabytes(info.available),
            megabytes(info.free),
            megabytes(info.swap_used()),
            megabytes(info.swap_free),
            megabytes(info.swap_total)
        );
        if info.unreclaimable > 0 {
            let _ = write!(
                self.text,
                " The kernel holds {} MB it can't free.",
                megabytes(info.unreclaimable)
            );
        }
        let _ = writeln!(self.text);
        if let Err(error) = self.proc_fs.walk(&mut self.current, true) {
            let _ = writeln!(self.text, "The processes couldn't be read: {error}\n");
            return;
        }
        let (baseline, baseline_at) = match (self.older_at, self.newer_at) {
            (Some(at), _) => (&self.older, Some(at)),
            (None, Some(at)) => (&self.newer, Some(at)),
            (None, None) => (&self.newer, None),
        };
        self.changes.clear();
        for process in &self.current {
            self.changes.push(match baseline_at {
                None => Change::Unknown,
                Some(_) => match baseline.binary_search_by_key(&process.pid, |old| old.pid) {
                    Ok(index) => Change::By(process.held() as i64 - baseline[index].held() as i64),
                    Err(_) => Change::New,
                },
            });
        }
        let over = baseline_at.map(|at| (self.now() - at) / scaled(1.0));
        self.groups(over);
        match over {
            Some(seconds) => {
                let _ = writeln!(
                    self.text,
                    "Processes holding the most memory (resident and swapped), and the change over the last \
                     {seconds:.0} s:"
                );
            }
            None => {
                let _ = writeln!(self.text, "Processes holding the most memory (resident and swapped):");
            }
        }
        let _ = writeln!(
            self.text,
            "{:>7} {:>8} {:>8} {:>9}  {:<15}  COMMAND",
            "PID", "RSS MB", "SWAP MB", "CHANGE MB", "NAME"
        );
        self.order.clear();
        self.order.extend(0..self.current.len() as u16);
        let current = &self.current;
        self.order.sort_unstable_by_key(|index| {
            let process = &current[usize::from(*index)];
            (std::cmp::Reverse(process.held()), process.pid)
        });
        // The pids and names listed, so the processes that grew the most besides list one of each name: the table by
        // name above counts the rest.
        let mut listed = [(u32::MAX, ([0u8; 16], 0u8)); TOP + GROWERS];
        for (at, slot) in listed.iter_mut().enumerate().take(self.order.len().min(TOP)) {
            let index = usize::from(self.order[at]);
            let process = &self.current[index];
            *slot = (process.pid, (process.name, process.name_length));
            self.row(index);
        }
        let (current, changes) = (&self.current, &self.changes);
        self.order.sort_unstable_by_key(|index| {
            let process = &current[usize::from(*index)];
            (
                std::cmp::Reverse(changes[usize::from(*index)].growth(process.held())),
                process.pid,
            )
        });
        let mut grew = 0;
        for at in 0..self.order.len() {
            let index = usize::from(self.order[at]);
            if grew == GROWERS || self.changes[index].growth(self.current[index].held()) < GREW {
                break;
            }
            let process = &self.current[index];
            let name = (process.name, process.name_length);
            if listed
                .iter()
                .any(|(pid, shown)| *pid == process.pid || (*pid != u32::MAX && *shown == name))
            {
                continue;
            }
            listed[TOP + grew] = (process.pid, name);
            if grew == 0 {
                let _ = writeln!(self.text, "Grew the most besides those:");
            }
            self.row(index);
            grew += 1;
        }
        let _ = writeln!(
            self.text,
            "({} processes read in {} ms.)\n",
            self.current.len(),
            started.elapsed().as_millis()
        );
    }

    /// The processes by name, as many connections to one server each start their own process: their count, memory,
    /// and change, those holding the most and then those grown the most besides. `over` is how long ago the baseline
    /// was taken, None without one.
    fn groups(&mut self, over: Option<f64>) {
        self.by_name.clear();
        for process in &self.current {
            let name = (process.name, process.name_length);
            let at = match self.by_name.iter().position(|group| group.name == name) {
                Some(at) => at,
                None => {
                    self.by_name.push(Group::new(name));
                    self.by_name.len() - 1
                }
            };
            let group = &mut self.by_name[at];
            group.count += 1;
            group.rss += process.rss;
            group.swap += process.swap;
        }
        let baseline = match (self.older_at, self.newer_at) {
            (Some(_), _) => &self.older,
            _ => &self.newer,
        };
        for process in baseline.iter().filter(|_| over.is_some()) {
            let name = (process.name, process.name_length);
            if let Some(group) = self.by_name.iter_mut().find(|group| group.name == name) {
                group.was_count += 1;
                group.was_held += process.held();
            }
        }
        match over {
            Some(seconds) => {
                let _ = writeln!(
                    self.text,
                    "Programs holding the most memory, by process name, and the change over the last {seconds:.0} s:"
                );
            }
            None => {
                let _ = writeln!(self.text, "Programs holding the most memory, by process name:");
            }
        }
        let _ = writeln!(
            self.text,
            "{:>11} {:>8} {:>8} {:>9}  NAME",
            "PROCESSES", "RSS MB", "SWAP MB", "CHANGE MB"
        );
        self.by_name
            .sort_unstable_by_key(|group| (std::cmp::Reverse(group.held()), group.name));
        let known = over.is_some();
        let listed = self.by_name.len().min(GROUPS);
        for at in 0..listed {
            self.group_row(at, known);
        }
        if known && self.by_name.len() > listed {
            self.by_name[listed..].sort_unstable_by_key(|group| (std::cmp::Reverse(group.growth()), group.name));
            for (grew, at) in (listed..self.by_name.len()).enumerate() {
                if grew == GROWERS || self.by_name[at].growth() < GREW {
                    break;
                }
                if grew == 0 {
                    let _ = writeln!(self.text, "Grew the most besides those:");
                }
                self.group_row(at, known);
            }
        }
    }

    fn group_row(&mut self, at: usize, known: bool) {
        let group = self.by_name[at];
        let count = if known && group.count != group.was_count {
            format!(
                "{} ({:+})",
                group.count,
                i64::from(group.count) - i64::from(group.was_count)
            )
        } else {
            group.count.to_string()
        };
        let change = if known {
            signed_megabytes(group.growth())
        } else {
            "?".to_string()
        };
        let _ = writeln!(
            self.text,
            "{:>11} {:>8} {:>8} {:>9}  {}",
            count,
            megabytes(group.rss),
            megabytes(group.swap),
            change,
            group.name()
        );
    }

    fn row(&mut self, index: usize) {
        let process = self.current[index];
        let change = match self.changes[index] {
            Change::Unknown => "?".to_string(),
            Change::New => "new".to_string(),
            Change::By(change) => signed_megabytes(change),
        };
        let _ = write!(
            self.text,
            "{:>7} {:>8} {:>8} {:>9}  {:<15}  ",
            process.pid,
            megabytes(process.rss),
            megabytes(process.swap),
            change,
            process.name()
        );
        self.proc_fs.command(process.pid, &mut self.text);
        self.text.push('\n');
    }

    /// A snapshot now, for the support bundle, with the event under way if there is one.
    pub fn bundle_snapshot(&mut self) -> String {
        self.text.clear();
        let unix = unix_now();
        match self.proc_fs.meminfo() {
            Some(info) => {
                let mut title = String::from("When this support bundle was made.");
                if let Some(event) = self.detector.event() {
                    let _ = write!(
                        title,
                        " Memory has been low since {}, at its lowest {} MB.",
                        vo_common::jobs::utc(event.started),
                        megabytes(event.lowest)
                    );
                }
                self.snapshot(&title, info, unix);
            }
            None => {
                self.heading(unix);
                let _ = writeln!(self.text, "/proc/meminfo couldn't be read.");
            }
        }
        // A copy, so the watcher keeps its buffer.
        self.text.clone()
    }
}

/// A change in kB as MB with one decimal and its sign.
fn signed_megabytes(change: i64) -> String {
    // A fall of less than 0.05 MB shows as +0.0, not -0.0.
    format!(
        "{}{}",
        if change <= -52 { "-" } else { "+" },
        megabytes(change.unsigned_abs())
    )
}

/// kB as MB with one decimal.
fn megabytes(kilobytes: u64) -> String {
    format!("{:.1}", kilobytes as f64 / MB as f64)
}

fn scaled(seconds: f64) -> f64 {
    vo_common::clock::seconds(seconds).as_secs_f64()
}

fn unix_now() -> i64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |elapsed| elapsed.as_secs() as i64)
}

/// `text` at the end of the log, which first moves to `<log>.1` when it would pass `limit`.
fn append(path: &Path, text: &str, limit: u64) -> io::Result<()> {
    let size = fs::metadata(path).map_or(0, |info| info.len());
    if size > 0 && size + text.len() as u64 > limit {
        let mut rotated = path.as_os_str().to_owned();
        rotated.push(".1");
        fs::rename(path, rotated)?;
    }
    let mut file = OpenOptions::new().create(true).append(true).mode(0o644).open(path)?;
    file.write_all(text.as_bytes())
}

fn watcher() -> MutexGuard<'static, Watcher> {
    static WATCHER: OnceLock<Mutex<Watcher>> = OnceLock::new();
    WATCHER
        .get_or_init(|| Mutex::new(Watcher::new(&host(PROC), host(LOG))))
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Start the watcher's thread.
pub fn start() {
    let started = std::thread::Builder::new().name("memory".into()).spawn(|| {
        let every = vo_common::clock::seconds(SAMPLE_SECONDS);
        loop {
            watcher().tick();
            std::thread::sleep(every);
        }
    });
    if let Err(error) = started {
        log(&format!("Couldn't start the memory watcher: {error}"));
    }
}

/// The support bundle's `memory-now.txt`.
pub fn bundle_snapshot() -> String {
    watcher().bundle_snapshot()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn info(available_mb: u64) -> Meminfo {
        Meminfo {
            available: available_mb * MB,
            free: 4 * MB,
            swap_total: 236 * MB,
            swap_free: 200 * MB,
            unreclaimable: 0,
        }
    }

    #[test]
    fn meminfo_gives_available_free_swap_and_what_the_kernel_cant_free() {
        let text = b"MemTotal:         497584 kB\nMemFree:           19212 kB\nMemAvailable:     158112 kB\n\
            Buffers:            1024 kB\nSwapCached:         2048 kB\nSwapTotal:        241660 kB\n\
            SwapFree:         180000 kB\nSReclaimable:      13620 kB\nSUnreclaim:       257608 kB\n\
            HugePages_Total:       0\n";
        let info = parse_meminfo(text).unwrap();
        assert_eq!(
            info,
            Meminfo {
                available: 158_112,
                free: 19_212,
                swap_total: 241_660,
                swap_free: 180_000,
                unreclaimable: 257_608,
            }
        );
        assert_eq!(info.swap_used(), 61_660);
        assert_eq!(parse_meminfo(b"MemTotal: 1 kB\nMemFree: 2 kB\n"), None);
        assert_eq!(parse_meminfo(b"MemAvailable: x kB\n"), None);
        assert_eq!(parse_meminfo(b""), None);
    }

    #[test]
    fn status_gives_name_resident_and_swapped_memory() {
        let text = b"Name:\tmoonraker\nUmask:\t0022\nState:\tS (sleeping)\nPid:\t812\nVmPeak:\t  120000 kB\n\
            VmRSS:\t   61234 kB\nRssAnon:\t   50000 kB\nVmSwap:\t    1200 kB\nThreads:\t4\n";
        let process = parse_status(812, text).unwrap();
        assert_eq!(
            (process.pid, process.name(), process.rss, process.swap, process.held()),
            (812, "moonraker", 61_234, 1_200, 62_434)
        );
        // A kernel thread has no memory of its own.
        assert_eq!(parse_status(2, b"Name:\tkthreadd\nState:\tS (sleeping)\n"), None);
        // A name is at most 15 bytes, cut at a character's start.
        let long = parse_status(9, "Name:\tabcdefghijklmné\nVmRSS:\t1 kB\n".as_bytes()).unwrap();
        assert_eq!(long.name(), "abcdefghijklmn");
        let swapless = parse_status(9, b"Name:\tx\nVmRSS:\t5 kB\n").unwrap();
        assert_eq!((swapless.rss, swapless.swap), (5, 0));
    }

    #[test]
    fn an_event_starts_when_memory_is_low_or_falls_fast() {
        let mut detector = Detector::new(5.5, 10.0);
        // #594's day: 158 MB, then 141, 114, 69: the fall of 89 MB in 2 s starts an event at 69 MB.
        let mut unix = 1_000;
        let mut step = |detector: &mut Detector, at: f64, available: u64| {
            unix += 1;
            detector.step(at, unix, info(available))
        };
        assert_eq!(step(&mut detector, 0.0, 158), Step::Nothing);
        assert_eq!(step(&mut detector, 1.0, 141), Step::Nothing);
        assert_eq!(step(&mut detector, 2.0, 114), Step::Nothing);
        assert_eq!(
            step(&mut detector, 3.0, 69),
            Step::Started {
                fell: 89 * MB,
                seconds: 3.0
            }
        );
        assert_eq!(step(&mut detector, 4.0, 42), Step::Nothing);
        // 32 MB below where it started, a second snapshot, and only one.
        assert_eq!(step(&mut detector, 5.0, 18), Step::Deeper);
        assert_eq!(step(&mut detector, 6.0, 10), Step::Nothing);
        assert_eq!(step(&mut detector, 7.0, 150), Step::Nothing);
        // A dip below 96 MB starts the wait for recovery over.
        assert_eq!(step(&mut detector, 12.0, 90), Step::Nothing);
        assert_eq!(step(&mut detector, 13.0, 200), Step::Nothing);
        assert_eq!(step(&mut detector, 22.0, 200), Step::Nothing);
        let Step::Recovered(event) = step(&mut detector, 23.0, 222) else {
            panic!("no recovery");
        };
        assert_eq!(
            (
                event.started,
                event.lowest,
                event.lowest_at,
                event.up_since.map(|up| up.1)
            ),
            (1_004, 10 * MB, 1_007, Some(1_010))
        );
        assert!(detector.event().is_none());

        // A slow slide starts one only once it is low.
        let mut detector = Detector::new(5.5, 10.0);
        for (at, available) in [(0.0, 120), (1.0, 100), (2.0, 90), (3.0, 80), (4.0, 70)] {
            assert_eq!(step(&mut detector, at, available), Step::Nothing);
        }
        assert_eq!(
            step(&mut detector, 5.0, 63),
            Step::Started {
                fell: 57 * MB,
                seconds: 5.0
            }
        );

        // A fast fall that stays above 128 MB is no event, nor one spread over more than 5 s.
        let mut detector = Detector::new(5.5, 10.0);
        assert_eq!(step(&mut detector, 0.0, 250), Step::Nothing);
        assert_eq!(step(&mut detector, 1.0, 140), Step::Nothing);
        let mut detector = Detector::new(5.5, 10.0);
        assert_eq!(step(&mut detector, 0.0, 180), Step::Nothing);
        assert_eq!(step(&mut detector, 6.0, 110), Step::Nothing);
    }

    #[test]
    fn the_log_moves_aside_at_its_limit() {
        let dir = std::env::temp_dir().join(format!("vo-memory-log-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let log = dir.join("vo_memory.log");
        append(&log, "first\n", 16).unwrap();
        append(&log, "second\n", 16).unwrap();
        assert_eq!(fs::read_to_string(&log).unwrap(), "first\nsecond\n");
        append(&log, "third\n", 16).unwrap();
        assert_eq!(fs::read_to_string(&log).unwrap(), "third\n");
        assert_eq!(
            fs::read_to_string(dir.join("vo_memory.log.1")).unwrap(),
            "first\nsecond\n"
        );
        append(&log, "fourth one\n", 16).unwrap();
        assert_eq!(fs::read_to_string(dir.join("vo_memory.log.1")).unwrap(), "third\n");
        // Text longer than the limit still goes in, alone.
        append(&log, "a much longer line\n", 16).unwrap();
        assert_eq!(fs::read_to_string(&log).unwrap(), "a much longer line\n");
        fs::remove_dir_all(&dir).unwrap();
    }

    fn process_tree<C: AsRef<str>>(dir: &Path, processes: &[(u32, &str, u64, u64, C)]) {
        let _ = fs::remove_dir_all(dir);
        fs::create_dir_all(dir.join("sys")).unwrap();
        fs::create_dir_all(dir.join("2")).unwrap();
        fs::write(dir.join("2/status"), "Name:\tkthreadd\n").unwrap();
        for (pid, name, rss, swap, command) in processes {
            let folder = dir.join(pid.to_string());
            fs::create_dir_all(&folder).unwrap();
            fs::write(
                folder.join("status"),
                format!("Name:\t{name}\nVmRSS:\t{rss} kB\nVmSwap:\t{swap} kB\n"),
            )
            .unwrap();
            fs::write(folder.join("cmdline"), command.as_ref().replace(' ', "\0") + "\0").unwrap();
        }
    }

    #[test]
    fn a_snapshot_names_who_holds_and_who_grew() {
        let dir = std::env::temp_dir().join(format!("vo-memory-proc-{}", std::process::id()));
        let log = dir.with_extension("log");
        let mut watcher = Watcher::new(&dir, log.clone());
        let mut before = vec![
            (
                100,
                "python",
                60 * MB,
                0,
                "/home/qidi/klippy-env/bin/python klippy.py".to_string(),
            ),
            (200, "moonraker", 50 * MB, 0, "python3 moonraker.py".to_string()),
            (300, "python3", 46 * MB, 0, "python3 -m octoeverywhere".to_string()),
            (400, "sshd", 2 * MB, 0, "/usr/sbin/sshd -D".to_string()),
        ];
        process_tree(&dir, &before);
        fs::write(
            dir.join("meminfo"),
            "MemFree: 50000 kB\nMemAvailable: 200000 kB\nSwapTotal: 241660 kB\nSwapFree: 241660 kB\n",
        )
        .unwrap();
        watcher.tick();
        assert!(!log.exists());
        // #594: a burst of SSH connections, each its own sshd of about 7 MB, pushes OctoEverywhere out to swap, so it
        // is the biggest single process but the sshd processes together hold the most and grew the most.
        before[1].3 = 20 * MB;
        before[1].2 = 30 * MB;
        before[2].2 = 6 * MB;
        before[2].3 = 104 * MB;
        for pid in 1000..1024 {
            before.push((pid, "sshd", 7 * MB, 0, "sshd: root [priv]".to_string()));
        }
        process_tree(&dir, &before);
        fs::write(
            dir.join("meminfo"),
            "MemFree: 3000 kB\nMemAvailable: 40000 kB\nSwapTotal: 241660 kB\nSwapFree: 117000 kB\n\
             SUnreclaim: 24576 kB\n",
        )
        .unwrap();
        watcher.tick();
        let text = fs::read_to_string(&log).unwrap();
        let lines: Vec<&str> = text.lines().collect();
        assert!(lines[0].starts_with("== "), "{text}");
        assert_eq!(
            lines[1..15],
            [
                "Available memory fell 156.2 MB in 0 s, to 39.1 MB.",
                "Available 39.1 MB, free 2.9 MB. Swap 121.7 MB used and 114.3 MB free of 236.0 MB. The kernel holds \
                 24.0 MB it can't free.",
                "Programs holding the most memory, by process name, and the change over the last 0 s:",
                "  PROCESSES   RSS MB  SWAP MB CHANGE MB  NAME",
                "   25 (+24)    170.0      0.0    +168.0  sshd",
                "          1      6.0    104.0     +64.0  python3",
                "          1     60.0      0.0      +0.0  python",
                "          1     30.0     20.0      +0.0  moonraker",
                "Processes holding the most memory (resident and swapped), and the change over the last 0 s:",
                "    PID   RSS MB  SWAP MB CHANGE MB  NAME             COMMAND",
                "    300      6.0    104.0     +64.0  python3          python3 -m octoeverywhere",
                "    100     60.0      0.0      +0.0  python           /home/qidi/klippy-env/bin/python klippy.py",
                "    200     30.0     20.0      +0.0  moonraker        python3 moonraker.py",
                "   1000      7.0      0.0       new  sshd             sshd: root [priv]",
            ],
            "{text}"
        );
        // Seven of the sshd processes are among the ten biggest, and none is listed again as grown.
        assert_eq!(lines.len(), 23, "{text}");
        assert!(lines[21].starts_with("(28 processes read in "), "{text}");
        // No baseline is taken during the event, and a bundle's snapshot says it's under way.
        let now = watcher.bundle_snapshot();
        assert!(
            now.contains("When this support bundle was made. Memory has been low since "),
            "{now}"
        );
        assert!(now.contains("   25 (+24)    170.0      0.0    +168.0  sshd"), "{now}");
        fs::remove_dir_all(&dir).unwrap();
        fs::remove_file(&log).unwrap();
    }

    #[test]
    fn a_meminfo_without_a_size_stays_open_and_is_read_anew() {
        let dir = std::env::temp_dir().join(format!("vo-memory-kept-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("meminfo");
        // Empty when it's opened, as the kernel's file has no size, and written in place after.
        fs::write(&path, "").unwrap();
        let mut proc_fs = ProcFs::new(&dir);
        assert_eq!(proc_fs.meminfo(), None);
        assert!(proc_fs.meminfo.is_some());
        for available in [200_000, 40_000] {
            fs::write(&path, format!("MemFree: 5 kB\nMemAvailable: {available} kB\n")).unwrap();
            assert_eq!(proc_fs.meminfo().unwrap().available, available);
        }
        // One with a size is opened each time, as a test puts another in its place.
        let mut proc_fs = ProcFs::new(&dir);
        assert_eq!(proc_fs.meminfo().unwrap().available, 40_000);
        assert!(proc_fs.meminfo.is_none());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_long_command_is_cut() {
        let dir = std::env::temp_dir().join(format!("vo-memory-command-{}", std::process::id()));
        let long = "x".repeat(150);
        process_tree(&dir, &[(7, "long", MB, 0, &long)]);
        let mut proc_fs = ProcFs::new(&dir);
        let mut text = String::new();
        proc_fs.command(7, &mut text);
        assert_eq!(text, format!("{}...", "x".repeat(COMMAND_CHARS)));
        let mut all = Vec::new();
        proc_fs.walk(&mut all, true).unwrap();
        assert_eq!(all.iter().map(|process| process.pid).collect::<Vec<_>>(), [7]);
        assert_eq!(proc_fs.kernel, [2]);
        // A walk that isn't full skips the kernel thread, so it misses a process that took its pid until the next.
        fs::write(dir.join("2/status"), "Name:\tnew\nVmRSS:\t5 kB\n").unwrap();
        proc_fs.walk(&mut all, false).unwrap();
        assert_eq!(all.iter().map(|process| process.pid).collect::<Vec<_>>(), [7]);
        proc_fs.walk(&mut all, true).unwrap();
        assert_eq!(all.iter().map(|process| process.pid).collect::<Vec<_>>(), [2, 7]);
        assert!(proc_fs.kernel.is_empty());
        fs::remove_dir_all(&dir).unwrap();
    }
}
