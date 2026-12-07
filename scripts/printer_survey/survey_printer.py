#!/usr/bin/env python3
"""Survey a QIDI printer for adding it to Valve Oil, in one session with its owner.

Run it on the printer from a download of this repository, with the printer idle:

    python3 scripts/printer_survey/survey_printer.py

It takes about an hour, most of it two short prints, and leaves one file in the home folder,
vo-survey-<time>.tar.gz, for the printer's issue or pull request. It changes no firmware and no setting, and it moves
nothing itself: every move is one the owner starts on the touchscreen.

1. collect: the printer's software (file hashes, Klipper's Python sources), configuration, Klipper's state through
   Moonraker, hardware, services, and logs.
2. boards: each board's firmware, read the way the installer reads it (installer/runtime/board_firmware.py
   read_session); Klipper and the touchscreen stop for under a minute.
3. The tracer, vo_survey_trace.py, goes into Klipper's extras with a config file in a folder printer.cfg already
   includes, or with one include line at the top of printer.cfg, and Klipper restarts.
4. The owner homes, loads, jogs the extruder, unloads, ejects, and runs two prints sliced with QIDI's own profile:
   one with a pause, a resume, and a runout, and one cancelled. Each step is written to steps.jsonl and Klipper's
   status is saved before and after it.
5. The tracer is removed and Klipper restarts. The printed files, the trace, and the logs are packed.

A run that stops partway goes on from where it stopped when started again; --new starts over. Ctrl-C removes the
tracer unless a print is running; a dropped connection leaves it, and --cleanup removes it.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tarfile
import textwrap
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
TRACER = HERE / "vo_survey_trace.py"
VERSION = 1
MOONRAKER = "http://127.0.0.1:7125"
TRACE_NAME = "vo_survey_trace"
TRACE_CFG = TRACE_NAME + ".cfg"
TRACE_LOG = TRACE_NAME + ".log"
INCLUDE_LINE = "[include %s]" % TRACE_CFG
INCLUDE = re.compile(r"^\[include\s+([^\]]+?)\s*\]")
SAVE_CONFIG_MARKER = "#*#"
IDLE_PRINT_STATES = ("standby", "complete", "cancelled", "error")
ENDED_PRINT_STATES = ("standby", "complete", "cancelled", "error")
# Sizes kept, in bytes.
MAX_CONFIG_FILE = 4 << 20
MAX_LOG_TAIL = {"klippy.log": 16 << 20, "moonraker.log": 8 << 20}
OTHER_LOG_TAIL = 2 << 20
MAX_OTHER_LOGS = 24 << 20
MAX_VENDOR_TEXT = 512 << 10
MAX_VENDOR_TEXT_TOTAL = 8 << 20
MAX_PRINTED_FILE = 40 << 20
# GitHub's limit for an attachment that isn't an image or video.
ATTACHMENT_LIMIT = 25 << 20
SOFTWARE_TREES = ("klipper", "moonraker", "QIDI_Client", "fluidd", "mainsail", "KlipperScreen", "printer_data/config")
VENDOR_TEXT_SUFFIXES = (".json", ".cfg", ".conf", ".ini", ".yaml", ".yml", ".txt", ".xml", ".sh", ".service")
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
UNITS = re.compile(r"klipper|moonraker|qidi|makerbase|mks|crowsnest|nginx|webcam|camera|vo-|tltg|screen|box", re.I)
COMMANDS = (
    ("uname", ["uname", "-a"]),
    ("os-release", ["cat", "/etc/os-release"]),
    ("cpuinfo", ["cat", "/proc/cpuinfo"]),
    ("meminfo", ["cat", "/proc/meminfo"]),
    ("cmdline", ["cat", "/proc/cmdline"]),
    ("uptime", ["uptime"]),
    ("date", ["sh", "-c", "date; date -u; cat /etc/timezone 2>/dev/null; ls -l /etc/localtime"]),
    ("df", ["df", "-h"]),
    ("mount", ["mount"]),
    ("lsblk", ["lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT"]),
    ("free", ["free", "-m"]),
    ("lsusb", ["lsusb"]),
    ("lsusb-tree", ["lsusb", "-t"]),
    ("serial", ["sh", "-c", "ls -l /dev/serial/by-id /dev/serial/by-path; ls -l /dev/ttyS* /dev/ttyACM* /dev/ttyUSB* "
                            "/dev/ttyAMA* 2>/dev/null"]),
    ("net-devices", ["ls", "/sys/class/net"]),
    ("can", ["sh", "-c", "ip -details link show type can 2>&1"]),
    ("dmesg", ["dmesg"]),
    ("units", ["systemctl", "list-units", "--all", "--no-pager"]),
    ("unit-files", ["systemctl", "list-unit-files", "--no-pager"]),
    ("timers", ["systemctl", "list-timers", "--all", "--no-pager"]),
    ("crontab", ["crontab", "-l"]),
    ("processes", ["ps", "-eo", "pid,ppid,user,ni,rss,pcpu,etime,args"]),
    ("listening", ["sh", "-c", "ss -ltnup 2>/dev/null || netstat -ltnp 2>/dev/null"]),
    ("id", ["id"]),
    ("python3", ["python3", "--version"]),
    ("home", ["sh", "-c", "ls -la ~; ls -la ~/printer_data ~/printer_data/*"]),
    ("klipper-git", ["sh", "-c", "cd ~/klipper && git log -3 --format='%H %ci %s' && git status --short | head -200"]),
    ("moonraker-git", ["sh", "-c", "cd ~/moonraker && git log -3 --format='%H %ci %s' && git status --short | head -200"]),
    ("journal-klipper", ["journalctl", "-b", "-u", "klipper", "-n", "3000", "--no-pager"]),
    ("journal-moonraker", ["journalctl", "-b", "-u", "moonraker", "-n", "3000", "--no-pager"]),
    ("journal-qidi", ["sh", "-c", "journalctl -b -n 3000 --no-pager -u 'qidi*' -u 'makerbase*'"]),
)
PYTHONS = (("python3", "python3"), ("klippy-env", "~/klippy-env/bin/python"),
           ("moonraker-env", "~/moonraker-env/bin/python"))
API = (
    ("server-info", "/server/info"),
    ("printer-info", "/printer/info"),
    ("system-info", "/machine/system_info"),
    ("proc-stats", "/machine/proc_stats"),
    ("server-config", "/server/config"),
    ("objects-list", "/printer/objects/list"),
    ("endstops", "/printer/query_endstops/status"),
    ("gcode-help", "/printer/gcode/help"),
    ("file-roots", "/server/files/roots"),
    ("gcode-files", "/server/files/list?root=gcodes"),
    ("history", "/server/history/list?limit=100"),
    ("update-status", "/machine/update/status"),
    ("database", "/server/database/list"),
    ("webcams", "/server/webcams/list"),
)


class SurveyStopped(Exception):
    """The survey can't go on; what it has is packed."""


class Hangup(Exception):
    """The terminal went away or the survey was told to stop."""


class MoonrakerError(Exception):
    pass


class Moonraker:
    def __init__(self, url: str = MOONRAKER, urlopen=urllib.request.urlopen):
        self.url = url.rstrip("/")
        self.urlopen = urlopen

    def request(self, path: str, *, body=None, method: str = "GET", timeout: float = 15):
        data = None if body is None else json.dumps(body).encode()
        headers = {} if data is None else {"Content-Type": "application/json"}
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with self.urlopen(request, timeout=timeout) as response:
                return json.load(response).get("result")
        except (OSError, ValueError) as exc:
            raise MoonrakerError("%s: %s" % (path, exc)) from exc

    def get(self, path: str):
        return self.request(path)

    def post(self, path: str, body=None):
        return self.request(path, body={} if body is None else body, method="POST", timeout=60)

    def state(self) -> str:
        try:
            return (self.get("/printer/info") or {}).get("state", "unknown")
        except MoonrakerError:
            return "unreachable"

    def objects(self) -> list:
        return list(self.get("/printer/objects/list")["objects"])

    def query(self, names) -> dict:
        return self.post("/printer/objects/query", {"objects": {name: None for name in names}})["status"]


class Console:
    """The owner's terminal."""

    def __init__(self, stream=None, out=None, poll: float = 2.0):
        self.stream = stream or sys.stdin
        self.out = out or sys.stdout
        self.poll = poll

    def say(self, text: str = "") -> None:
        lines = []
        for paragraph in text.split("\n"):
            lines.append(textwrap.fill(paragraph, 100) if paragraph else "")
        try:
            self.out.write("\n".join(lines) + "\n")
            self.out.flush()
        except OSError as exc:
            raise Hangup(str(exc)) from exc

    def wait(self, watch=None) -> str:
        """"next" for Enter, "skip" for s and Enter, or what watch() returns, checked every poll seconds."""
        while True:
            if watch is not None:
                result = watch()
                if result:
                    return result
            ready, _, _ = select.select([self.stream], [], [], self.poll)
            if ready:
                line = self.stream.readline()
                if line == "":
                    raise Hangup("the terminal closed")
                return "skip" if line.strip().lower() in ("s", "skip") else "next"


@dataclass(frozen=True)
class Prompt:
    box: str
    no_box: str = ""
    # "printing": goes on when a print starts; "ended": when it ends; "": on Enter.
    until: str = ""

    def text(self, has_box: bool) -> str:
        return self.box if has_box or not self.no_box else self.no_box


@dataclass(frozen=True)
class Guided:
    name: str
    title: str
    box: bool | None  # True: only with a Box; False: only without one; None: always
    prompts: tuple


ENTER = " Press Enter when it has finished, or type s and Enter to leave it out."
GUIDED = (
    Guided("home", "Homing", None, (Prompt(
        "On the touchscreen, home all axes." + ENTER),)),
    Guided("box_load", "Box load", True, (Prompt(
        "Put filament in at least two Box slots. If the toolhead has filament in it, unload it from the touchscreen "
        "first. Then load one slot to the toolhead from the touchscreen, as you would before a print." + ENTER),)),
    Guided("filament_load", "Filament load", False, (Prompt(
        "Load filament into the toolhead from the touchscreen." + ENTER),)),
    Guided("extruder_jog", "Extruder jog", None, (Prompt(
        "On the touchscreen, heat the nozzle for the loaded filament, extrude 20 mm, then retract 10 mm." + ENTER),)),
    Guided("box_unload", "Box unload", True, (Prompt(
        "Unload the filament from the touchscreen." + ENTER),)),
    Guided("filament_unload", "Filament unload", False, (Prompt(
        "Unload the filament from the touchscreen." + ENTER),)),
    Guided("box_eject", "Box eject", True, (Prompt(
        "If the touchscreen can send a slot's filament back out of the Box toward its spool, do that for one slot, "
        "then put the filament back in the slot." + ENTER),)),
    Guided("print", "Print with a pause and a runout", None, (
        Prompt("Slice a small print with at least two colour changes, using QIDI's own profile for this printer in "
               "QIDI Studio or OrcaSlicer, not a Valve Oil profile. Start it from the touchscreen. The survey goes on "
               "when the print starts, or type s and Enter to leave both prints out.",
               "Slice a small print of a few layers, using QIDI's own profile for this printer in QIDI Studio or "
               "OrcaSlicer, not a Valve Oil profile. Start it from the touchscreen. The survey goes on when the print "
               "starts, or type s and Enter to leave both prints out.", until="printing"),
        Prompt("When the first colour change has finished and the printer is printing again, press Pause on the "
               "touchscreen. When the toolhead has parked, press Resume. Press Enter when it is printing again.",
               "After a few layers, press Pause on the touchscreen. When the toolhead has parked, press Resume. "
               "Press Enter when it is printing again."),
        Prompt("Now make a runout. Cut the filament of the slot that is printing between its spool and the Box, and "
               "let the printer react. Follow the touchscreen until it is printing again, loading filament if it "
               "asks. Press Enter when it is printing again, or type s and Enter to leave the runout out.",
               "Now make a runout. Cut the filament between the spool and the printer, and let the printer react. "
               "Follow the touchscreen until it is printing again, loading filament if it asks. Press Enter when it "
               "is printing again, or type s and Enter to leave the runout out."),
        Prompt("Let the print finish. The survey goes on when it ends.", until="ended"),
    )),
    Guided("print_cancel", "Cancelled print", None, (
        Prompt("Start the same print again from the touchscreen. The survey goes on when the print starts.",
               until="printing"),
        Prompt("When the first colour change has finished, cancel the print on the touchscreen. The survey goes on "
               "when the print has stopped.",
               "After a few layers, cancel the print on the touchscreen. The survey goes on when the print has "
               "stopped.", until="ended"),
    )),
)


def runtime_paths(home: Path):
    from installer.runtime.models import RuntimePaths
    printer_data = home / "printer_data"
    unused = printer_data / ".vo_board_capture_unused"
    return RuntimePaths(bundle_root=REPOSITORY, installer_root=REPOSITORY / "installer", printer_data_root=printer_data,
                        config_root=printer_data / "config", firmware_manifest_path=unused,
                        moonraker_url=MOONRAKER + "/printer/objects/query?print_stats", lock_path=unused,
                        recovery_sentinel_path=unused, backup_root=unused)


def trace_config_target(config_root: Path) -> tuple[Path, bool]:
    """Where the tracer's config file goes: a folder printer.cfg already includes with a pattern that matches it,
    or the config folder itself, with an include line printer.cfg then needs."""
    printer_cfg = config_root / "printer.cfg"
    for line in printer_cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(SAVE_CONFIG_MARKER):
            break
        match = INCLUDE.match(line.strip())
        if not match or "*" not in match.group(1):
            continue
        pattern = match.group(1)
        folder = (config_root / pattern).parent
        if "*" in str(folder) or folder.is_symlink() or not folder.is_dir():
            continue
        if fnmatch.fnmatchcase(TRACE_CFG, Path(pattern).name):
            return folder / TRACE_CFG, False
    return config_root / TRACE_CFG, True


def add_include(printer_cfg: Path) -> None:
    text = printer_cfg.read_text(encoding="utf-8")
    printer_cfg.write_text(INCLUDE_LINE + "\n" + text, encoding="utf-8")


def remove_include(printer_cfg: Path) -> bool:
    """Remove the tracer's include line, leaving every other change since it was added."""
    lines = printer_cfg.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if line.strip() != INCLUDE_LINE]
    if len(kept) == len(lines):
        return False
    printer_cfg.write_text("".join(kept), encoding="utf-8")
    return True


def tail_bytes(source: Path, destination: Path, limit: int) -> int:
    """Copy the last limit bytes of source; returns how many were left out."""
    size = source.stat().st_size
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as reader, destination.open("wb") as writer:
        if size > limit:
            reader.seek(size - limit)
            reader.readline()  # start at a whole line
        shutil.copyfileobj(reader, writer, 1 << 20)
    return max(0, size - destination.stat().st_size)


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def walk_files(root: Path):
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if not name.endswith(".pyc"):
                yield Path(folder) / name


class Survey:
    def __init__(self, root: Path, home: Path, *, moonraker, console, run=subprocess.run, clock=time.time,
                 sleep=time.sleep, environ=None):
        self.root = root
        self.home = home
        self.moonraker = moonraker
        self.console = console
        self.run = run
        self.clock = clock
        self.sleep = sleep
        self.environ = dict(os.environ if environ is None else environ)
        self.config_root = home / "printer_data/config"
        self.state_path = root / "state.json"
        if self.state_path.exists():
            self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        else:
            root.mkdir(parents=True)
            self.state = {"version": VERSION, "started": self.clock(), "steps": {}, "printed": [], "trace": {}}
            self.save()

    # ---------------------------------------------------------------- state
    @classmethod
    def open(cls, home: Path, *, new: bool, **kwargs) -> "Survey":
        parent = home / "vo-survey"
        if not new and parent.is_dir():
            for root in sorted(parent.iterdir(), reverse=True):
                state = root / "state.json"
                if state.is_file() and not json.loads(state.read_text(encoding="utf-8")).get("packaged"):
                    return cls(root, home, **kwargs)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(kwargs.get("clock", time.time)()))
        return cls(parent / stamp, home, **kwargs)

    @property
    def stamp(self) -> str:
        return self.root.name

    def save(self) -> None:
        temporary = self.state_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(self.state_path)

    def mark(self, **event) -> None:
        event = {"time": round(self.clock(), 3), **event}
        with (self.root / "steps.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, sort_keys=True) + "\n")

    def finish_step(self, name: str, outcome: str, note: str = "") -> None:
        self.state["steps"][name] = {"outcome": outcome, "note": note, "time": round(self.clock(), 3)}
        self.save()
        self.mark(step=name, event="end", outcome=outcome, note=note)

    # -------------------------------------------------------------- helpers
    def write(self, relative: str, data) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        elif isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
        return path

    def command(self, relative: str, argv: list, timeout: float = 60) -> None:
        argv = [os.path.expanduser(part) for part in argv]
        try:
            result = self.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL)
            text = "$ %s\n(exit %d)\n%s%s" % (" ".join(argv), result.returncode, result.stdout or "",
                                               result.stderr or "")
        except (OSError, subprocess.SubprocessError) as exc:
            text = "$ %s\n(not run: %s)\n" % (" ".join(argv), exc)
        self.write(relative, text)

    def printer_idle(self) -> bool:
        try:
            state = self.moonraker.query(["print_stats"])["print_stats"].get("state", "")
        except (MoonrakerError, KeyError, TypeError):
            return self.moonraker.state() != "ready"
        return state in IDLE_PRINT_STATES

    def status_snapshot(self, relative: str) -> None:
        try:
            self.write(relative, self.moonraker.query(self.moonraker.objects()))
        except (MoonrakerError, KeyError, TypeError) as exc:
            self.write(relative, {"error": str(exc)})

    def klipper_root(self) -> Path:
        """The Klipper that runs, as it reports itself; QIDI's ~/klipper unless something else replaced it."""
        try:
            path = (self.moonraker.get("/printer/info") or {}).get("klipper_path")
        except MoonrakerError:
            path = None
        return Path(path) if path else self.home / "klipper"

    def has_box(self) -> bool:
        if "has_box" not in self.state:
            box_cfg = self.config_root / "box.cfg"
            text = box_cfg.read_text(encoding="utf-8", errors="replace") if box_cfg.is_file() else ""
            self.state["has_box"] = bool(re.search(r"^\[mcu mcu_box\d+\]", text, re.M))
            self.save()
        return self.state["has_box"]

    # ----------------------------------------------------------------- run
    def run_all(self) -> None:
        if not self.state["steps"]:
            self.introduce()
        stopped = None
        try:
            for name, title, step in (("collect", "Reading the printer's software, settings, and logs", self.collect),
                                      ("boards", "Reading the board firmware", self.boards)):
                if name not in self.state["steps"]:
                    self.console.say("\n== " + title)
                    self.mark(step=name, event="start")
                    outcome, note = step()
                    self.finish_step(name, outcome, note)
            guided = [g for g in GUIDED if g.name not in self.state["steps"]]
            if guided:
                self.install_tracer()
                applies = [g.name for g in GUIDED if g.box is None or g.box == self.has_box()]
                for step in guided:
                    number = applies.index(step.name) + 1 if step.name in applies else 0
                    self.guided(step, number, len(applies))
        except SurveyStopped as exc:
            stopped = str(exc)
            self.console.say("\n" + stopped)
        if self.state.get("trace", {}).get("installed"):
            self.wait_until_idle("removing the tracer")
            self.remove_tracer(final=True)
        elif not self.state.get("trace", {}).get("log_copied"):
            self.copy_trace_log(final=True)
        self.copy_printed_files()
        self.package(stopped)

    def introduce(self) -> None:
        self.console.say(
            "This survey records what Valve Oil needs to add this printer, in one session. It takes about an hour, "
            "most of it two short prints. It reads the printer's software, settings, logs, and board firmware, then "
            "asks you to do a few things on the touchscreen while it records what QIDI's software does. It changes "
            "no firmware and no setting, and it never moves the printer itself.\n"
            "You need filament in two Box slots (or on the spool holder without a Box), a small print sliced with "
            "QIDI's own profile for this printer, and to stay near the printer.\n"
            "If the survey stops, run the same command again and it goes on from where it stopped.\n"
            "Press Enter to start, or Ctrl-C to stop.")
        self.console.wait()

    # ------------------------------------------------------------- collect
    def collect(self) -> tuple[str, str]:
        errors = {}
        for name, part in (("commands", self.collect_commands), ("api", self.collect_api),
                           ("files", self.collect_files), ("software", self.collect_software),
                           ("logs", lambda: self.collect_logs("collect/logs"))):
            try:
                part()
            except Exception as exc:  # one part failing doesn't stop the others
                errors[name] = "%s: %s" % (type(exc).__name__, exc)
        self.write("collect/errors.json", errors)
        return ("done", "") if not errors else ("partial", "; ".join(sorted(errors)))

    def collect_commands(self) -> None:
        for name, argv in COMMANDS:
            self.command("collect/commands/%s.txt" % name, argv)
        for name, python in PYTHONS:
            self.command("collect/python/%s.txt" % name,
                         [python, "-c", "import sys, platform; print(sys.version); print(platform.platform())"])
            self.command("collect/python/%s-packages.txt" % name, [python, "-m", "pip", "freeze"])
        try:
            units = self.run(["systemctl", "list-unit-files", "--no-pager", "--plain", "--no-legend"],
                             capture_output=True, text=True, errors="replace", timeout=30).stdout or ""
        except (OSError, subprocess.SubprocessError):
            units = ""
        for line in units.splitlines():
            unit = line.split()[0] if line.split() else ""
            if UNITS.search(unit):
                self.command("collect/units/%s.txt" % unit, ["systemctl", "cat", unit])
        usb = []
        for device in sorted(Path("/sys/bus/usb/devices").glob("*")):
            entry = {"device": device.name}
            for key in ("idVendor", "idProduct", "manufacturer", "product", "speed", "bDeviceClass"):
                try:
                    entry[key] = (device / key).read_text(errors="replace").strip()
                except OSError:
                    pass
            usb.append(entry)
        self.write("collect/usb.json", usb)

    def collect_api(self) -> None:
        for name, path in API:
            try:
                self.write("collect/api/%s.json" % name, self.moonraker.get(path))
            except MoonrakerError as exc:
                self.write("collect/api/%s.json" % name, {"error": str(exc)})
        self.status_snapshot("collect/api/objects.json")

    def collect_files(self) -> None:
        """The config folder whole, and QIDI's own text files: the firmware manifest and the touchscreen app's
        settings."""
        listing = []
        for path in walk_files(self.config_root):
            relative = path.relative_to(self.config_root)
            if path.is_symlink():
                listing.append("%s -> %s" % (relative, os.readlink(path)))
                continue
            size = path.stat().st_size
            listing.append("%s %d" % (relative, size))
            if size <= MAX_CONFIG_FILE:
                destination = self.root / "collect/config" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
        self.write("collect/config-files.txt", "\n".join(listing) + "\n")
        total = 0
        copied = []
        for base in (self.home / "update", self.home / "QIDI_Client"):
            if not base.is_dir():
                continue
            for path in walk_files(base):
                if path.is_symlink() or path.suffix.lower() not in VENDOR_TEXT_SUFFIXES and path.name != "version":
                    continue
                size = path.stat().st_size
                if size > MAX_VENDOR_TEXT or total + size > MAX_VENDOR_TEXT_TOTAL:
                    continue
                destination = self.root / "collect/vendor" / path.relative_to(self.home)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, destination)
                total += size
                copied.append(str(path.relative_to(self.home)))
        self.write("collect/vendor-files.txt", "\n".join(copied) + "\n")

    def collect_software(self) -> None:
        """A hash of every installed software file, and Klipper's Python sources."""
        trees = [(tree.replace("/", "-"), self.home / tree) for tree in SOFTWARE_TREES]
        running = self.klipper_root()
        if running != self.home / "klipper":
            trees.append(("running-klipper", running))
        for name, root in trees:
            if not root.is_dir():
                continue
            lines = []
            for path in walk_files(root):
                relative = path.relative_to(root)
                if path.is_symlink():
                    lines.append("link %s -> %s" % (relative, os.readlink(path)))
                    continue
                try:
                    lines.append("%s %d %s" % (file_digest(path), path.stat().st_size, relative))
                except OSError as exc:
                    lines.append("unreadable %s (%s)" % (relative, exc))
            self.write("collect/hashes/%s.txt" % name, "\n".join(lines) + "\n")
        klippy = running / "klippy"
        if klippy.is_dir():
            for path in walk_files(klippy):
                if path.suffix == ".py" and not path.is_symlink():
                    destination = self.root / "collect/klippy" / path.relative_to(klippy)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(path, destination)

    def collect_logs(self, relative: str) -> None:
        logs = self.home / "printer_data/logs"
        if not logs.is_dir():
            return
        listing, other = [], 0
        for path in sorted(logs.iterdir()):
            if not path.is_file() or path.is_symlink():
                continue
            listing.append("%s %d" % (path.name, path.stat().st_size))
            if path.name == TRACE_LOG:
                continue
            limit = MAX_LOG_TAIL.get(path.name)
            if limit is None:
                if other >= MAX_OTHER_LOGS or not path.name.endswith((".log", ".txt")):
                    continue
                limit = OTHER_LOG_TAIL
                other += min(limit, path.stat().st_size)
            tail_bytes(path, self.root / relative / path.name, limit)
        self.write(relative + "/files.txt", "\n".join(listing) + "\n")

    # -------------------------------------------------------------- boards
    def boards(self) -> tuple[str, str]:
        if REPOSITORY not in map(Path, sys.path):
            sys.path.insert(0, str(REPOSITORY))
        from installer.runtime import board_firmware
        from installer.runtime.box_firmware import BACKUP_DIRECTORY as BOX_BACKUPS, discover_boxes
        from installer.runtime.errors import InstallerError
        from installer.runtime.mainboard_firmware import BACKUP_DIRECTORY as MAINBOARD_BACKUPS
        from installer.runtime.reporter import PlainReporter
        from installer.runtime.thr_firmware import BACKUP_DIRECTORY as THR_BACKUPS

        self.wait_for_cold_idle()
        paths = runtime_paths(self.home)
        boxes = discover_boxes(paths)
        boards = [("thr", "thr", None), ("mcu", "mcu", None)] + [("box%d" % box.number, "box", box) for box in boxes]
        roots = [paths.printer_data_root / name for name in (THR_BACKUPS, MAINBOARD_BACKUPS, BOX_BACKUPS)]
        existing = {entry for root in roots if root.is_dir() for entry in root.iterdir()}
        try:
            reads = board_firmware.read_session(
                paths, PlainReporter(stream=self.console.out), boards, environ=self.environ,
                input_stream=self.console.stream, run=self.run, urlopen=urllib.request.urlopen, sleep=self.sleep,
                clock=time.monotonic, resolve_usb=board_firmware.usb_path_for_serial)
        except InstallerError as exc:
            self.write("boards/summary.json", {"error": exc.message})
            return "failed", exc.message
        summary = {}
        for name, (_, report, problem) in reads.items():
            summary[name] = board_firmware.shareable_report(report) if report is not None else {"problem": problem}
        self.write("boards/summary.json", summary)
        for root in roots:
            if not root.is_dir():
                continue
            for session in sorted(set(root.iterdir()) - existing):
                shutil.move(str(session), str(self.root / "boards" / root.name / session.name))
        unread = sorted(name for name, (_, report, _) in reads.items() if report is None)
        self.console.say("Read %d of %d boards. No board firmware was changed." % (len(reads) - len(unread),
                                                                                   len(reads)))
        return ("done", "") if not unread else ("partial", "not read: " + ", ".join(unread))

    def wait_for_cold_idle(self) -> None:
        asked = False
        while True:
            try:
                names = [name for name in self.moonraker.objects()
                         if name.split(" ")[0] in ("extruder", "heater_bed", "heater_generic")
                         or re.match(r"extruder\d+$", name)]
                status = self.moonraker.query(["print_stats", *names])
            except (MoonrakerError, KeyError, TypeError):
                return  # the board read says what's wrong
            heating = [name for name in names if (status.get(name) or {}).get("target")]
            busy = status.get("print_stats", {}).get("state") not in IDLE_PRINT_STATES
            if not heating and not busy:
                return
            if not asked:
                self.console.say("The board firmware is read with the printer idle and every heater off. "
                                 "Waiting for " + ("the print to end" if busy else "these heaters to be turned off: "
                                                   + ", ".join(heating)) + ".")
                asked = True
            self.sleep(5)

    # -------------------------------------------------------------- tracer
    def klipper_process(self):
        try:
            return (self.moonraker.get("/printer/info") or {}).get("process_id")
        except MoonrakerError:
            return None

    def restart_klipper(self) -> str:
        """Restart Klipper's service and wait for the new process to be ready. Until Moonraker has lost the old
        process it still reports it as ready, so ready only counts from a process other than the one before."""
        before = self.klipper_process()
        self.moonraker.post("/machine/services/restart?service=klipper")
        self.sleep(3)
        restarted = False
        deadline = self.clock() + 180
        while self.clock() < deadline:
            state = self.moonraker.state()
            if state == "ready" and (before is None or self.klipper_process() not in (before, None)):
                return state
            if state in ("error", "shutdown") and not restarted:
                restarted = True
                try:
                    self.moonraker.post("/printer/firmware_restart")
                except MoonrakerError:
                    pass
            self.sleep(2)
        return self.moonraker.state()

    def install_tracer(self) -> None:
        trace = self.state["trace"]
        if trace.get("installed"):
            return
        self.console.say("\n== Adding the tracer to Klipper")
        self.wait_until_idle("adding the tracer")
        extras = self.klipper_root() / "klippy/extras"
        if not extras.is_dir():
            raise SurveyStopped("Klipper's extras folder isn't at %s, so the tracer can't be added." % extras)
        config, needs_include = trace_config_target(self.config_root)
        trace.update(installed=True, module=str(extras / (TRACE_NAME + ".py")), config=str(config),
                     include=needs_include)
        self.save()
        shutil.copyfile(TRACER, extras / (TRACE_NAME + ".py"))
        config.write_text("# Added by Valve Oil's printer survey; removed when it ends.\n[%s]\n" % TRACE_NAME,
                          encoding="utf-8")
        if needs_include:
            add_include(self.config_root / "printer.cfg")
        self.mark(event="tracer", action="install", config=str(config), include=needs_include)
        self.console.say("Restarting Klipper. The printer's axes will need homing again.")
        state = self.restart_klipper()
        loaded = False
        if state == "ready":
            try:
                loaded = TRACE_NAME in self.moonraker.objects() and bool(
                    (self.moonraker.query([TRACE_NAME]).get(TRACE_NAME) or {}).get("ready"))
            except (MoonrakerError, KeyError, TypeError):
                loaded = False
        if not loaded:
            self.remove_tracer(final=True)
            raise SurveyStopped("The tracer didn't load (Klipper is %s), so it was taken out again and Klipper "
                                "restarted. The survey packs what it has; attach it to the issue or pull request "
                                "anyway." % state)
        self.console.say("The tracer is recording.")

    def remove_tracer(self, *, final: bool) -> None:
        trace = self.state["trace"]
        if not trace.get("installed"):
            return
        self.console.say("\n== Removing the tracer from Klipper")
        config = Path(trace["config"])
        if config.is_file():
            config.unlink()
        if trace.get("include"):
            remove_include(self.config_root / "printer.cfg")
        module = Path(trace["module"])
        if module.is_file():
            module.unlink()
        for cached in (module.parent / "__pycache__").glob(TRACE_NAME + ".*"):
            cached.unlink()
        trace["installed"] = False
        self.save()
        self.mark(event="tracer", action="remove")
        state = self.restart_klipper()
        if state != "ready":
            self.console.say("Klipper is %s after taking the tracer out; the survey's file includes its log." % state)
        if final:
            self.copy_trace_log(final=True)

    def copy_trace_log(self, *, final: bool) -> None:
        log = self.home / "printer_data/logs" / TRACE_LOG
        if log.is_file():
            shutil.copyfile(log, self.root / TRACE_LOG)
            if final:
                log.unlink()
        if final:
            self.state["trace"]["log_copied"] = True
            self.save()

    def wait_until_idle(self, doing: str) -> None:
        told = False
        while not self.printer_idle():
            if not told:
                self.console.say("Waiting for the print to end before %s." % doing)
                told = True
            self.sleep(10)

    # -------------------------------------------------------------- guided
    def guided(self, step: Guided, number: int, count: int) -> None:
        if step.name in self.state["steps"]:  # left out along with an earlier step
            return
        has_box = self.has_box()
        if step.box is not None and step.box != has_box:
            self.finish_step(step.name, "not applicable")
            return
        self.console.say("\n== Step %d of %d: %s" % (number, count, step.title))
        self.mark(step=step.name, event="start")
        self.status_snapshot("steps/%s-before.json" % step.name)
        watch = PrintWatch(self)
        outcome, notes = "done", []
        for index, prompt in enumerate(step.prompts):
            if watch.ended and prompt.until != "ended":
                notes.append("prompt %d: the print had ended" % (index + 1))
                continue
            self.console.say(prompt.text(has_box))
            self.mark(step=step.name, event="prompt", prompt=index + 1)
            answer = self.console.wait(watch.until(prompt.until))
            while prompt.until == "printing" and answer == "next" and not watch.seen_printing:
                self.console.say("No print has started yet. Start it on the touchscreen, or type s and Enter to "
                                 "leave it out.")
                answer = self.console.wait(watch.until(prompt.until))
            self.mark(step=step.name, event="answer", prompt=index + 1, answer=answer)
            if answer == "skip":
                if prompt.until == "printing":
                    outcome = "skipped"
                    if step.name == "print":
                        self.finish_step("print_cancel", "skipped", "both prints left out")
                    break
                notes.append("prompt %d skipped" % (index + 1))
                if len(step.prompts) == 1:
                    outcome = "skipped"
            elif answer == "ended" and prompt.until != "ended":
                notes.append("prompt %d: the print ended (%s)" % (index + 1, watch.last_state))
        self.status_snapshot("steps/%s-after.json" % step.name)
        if watch.files:
            self.state["printed"] = sorted(set(self.state["printed"]) | watch.files)
        if watch.final_state:
            notes.append("print " + watch.final_state)
        self.finish_step(step.name, outcome, "; ".join(notes))

    # ------------------------------------------------------------ packing
    def copy_printed_files(self) -> None:
        if self.state.get("printed_copied"):
            return
        gcodes = self.home / "printer_data/gcodes"
        notes = {}
        for name in self.state.get("printed", []):
            source = gcodes / name
            try:
                if source.resolve().parent != gcodes.resolve() and gcodes.resolve() not in source.resolve().parents:
                    notes[name] = "outside the gcodes folder"
                elif not source.is_file():
                    notes[name] = "not found"
                elif source.stat().st_size > MAX_PRINTED_FILE:
                    notes[name] = "too big (%d bytes)" % source.stat().st_size
                else:
                    destination = self.root / "printed" / name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, destination)
                    notes[name] = "copied"
            except OSError as exc:
                notes[name] = str(exc)
        self.write("printed/files.json", notes)
        self.state["printed_copied"] = True
        self.save()

    def package(self, stopped: str | None) -> Path:
        self.console.say("\n== Packing the survey")
        try:
            self.collect_logs("end/logs")
        except OSError as exc:
            self.write("end/logs-error.txt", str(exc))
        self.status_snapshot("end/objects.json")
        steps = []
        if (self.root / "steps.jsonl").exists():
            steps = [json.loads(line) for line in (self.root / "steps.jsonl").read_text(encoding="utf-8").splitlines()]
        summary = {
            "survey_version": VERSION,
            "survey_sha256": file_digest(Path(__file__)),
            "tracer_sha256": file_digest(TRACER),
            "started": self.state["started"],
            "finished": self.clock(),
            "stopped": stopped,
            "python": sys.version.split()[0],
            "has_box": self.state.get("has_box"),
            "steps": self.state["steps"],
            "printed": self.state.get("printed", []),
            "events": steps,
        }
        boards = self.root / "boards/summary.json"
        if boards.exists():
            summary["boards"] = json.loads(boards.read_text(encoding="utf-8"))
        self.write("summary.json", summary)
        archive = self.home / ("vo-survey-%s.tar.gz" % self.stamp)
        temporary = archive.with_suffix(".tmp")
        with tarfile.open(temporary, "w:gz") as tar:
            tar.add(self.root, arcname="vo-survey-%s" % self.stamp)
        temporary.replace(archive)
        self.state["packaged"] = True
        self.save()
        size = archive.stat().st_size
        self.console.say("\nThe survey is in %s (%.1f MB). Attach it to the printer's issue or pull request on "
                         "GitHub. Thank you!" % (archive, size / (1 << 20)))
        if size > ATTACHMENT_LIMIT:
            self.console.say("It's larger than GitHub's 25 MB limit for attachments, so share it through a file "
                             "host and post the link instead.")
        return archive


class PrintWatch:
    """What the print did while a step waited for the owner."""

    def __init__(self, survey: Survey):
        self.survey = survey
        self.files = set()
        self.seen_printing = False
        self.ended = False
        self.last_state = None
        self.final_state = None

    def poll(self) -> None:
        try:
            stats = self.survey.moonraker.query(["print_stats"])["print_stats"]
        except (MoonrakerError, KeyError, TypeError):
            return
        state = stats.get("state")
        if state != self.last_state:
            self.survey.mark(event="print_state", state=state, filename=stats.get("filename"))
        self.last_state = state
        if state in ("printing", "paused"):
            self.seen_printing = True
            if stats.get("filename"):
                self.files.add(stats["filename"])
        elif self.seen_printing and state in ENDED_PRINT_STATES:
            self.ended = True
            self.final_state = state

    def until(self, condition: str):
        def watch():
            self.poll()
            if condition == "printing" and self.last_state == "printing":
                return "printing"
            if self.ended:
                return "ended"
            return None
        return watch


def remove_tracer_only(home: Path, moonraker, console) -> int:
    parent = home / "vo-survey"
    for root in sorted(parent.iterdir(), reverse=True) if parent.is_dir() else ():
        state = root / "state.json"
        if state.is_file() and json.loads(state.read_text(encoding="utf-8")).get("trace", {}).get("installed"):
            survey = Survey(root, home, moonraker=moonraker, console=console)
            survey.wait_until_idle("removing the tracer")
            survey.remove_tracer(final=False)
            console.say("The tracer is out of Klipper. Run the survey again to go on with it.")
            return 0
    console.say("No survey has the tracer in Klipper.")
    return 0


def main(argv=None, *, home: Path | None = None, moonraker=None, console=None, run=subprocess.run,
         clock=time.time, sleep=time.sleep) -> int:
    parser = argparse.ArgumentParser(description="Survey a QIDI printer for adding it to Valve Oil.")
    parser.add_argument("--new", action="store_true", help="start a new survey instead of going on with the last one")
    parser.add_argument("--cleanup", action="store_true", help="only remove the tracer from Klipper")
    args = parser.parse_args(argv)
    home = home or Path.home()
    moonraker = moonraker or Moonraker()
    console = console or Console()
    if sys.version_info < (3, 9):
        console.say("This printer's Python is %s. Valve Oil needs Python 3.9, so it can't be added."
                    % sys.version.split()[0])
        return 2
    if args.cleanup:
        return remove_tracer_only(home, moonraker, console)

    def hangup(signum, frame):
        raise Hangup(signal.Signals(signum).name)

    previous = {sig: signal.signal(sig, hangup) for sig in (signal.SIGHUP, signal.SIGTERM)}
    survey = None
    try:
        survey = Survey.open(home, new=args.new, moonraker=moonraker, console=console, run=run, clock=clock,
                             sleep=sleep)
        console.say("Survey folder: %s" % survey.root)
        survey.run_all()
        return 0
    except KeyboardInterrupt:
        if survey is not None and survey.state.get("trace", {}).get("installed"):
            if survey.printer_idle():
                survey.remove_tracer(final=False)
            else:
                console.say("A print is running, so the tracer stays in Klipper until the survey goes on.")
        console.say("\nThe survey stopped. Run the same command again to go on from where it stopped.")
        return 130
    except Hangup:
        # Nobody is at the terminal: leave the printer as it is. Running the survey again goes on with it.
        return 129
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    if str(REPOSITORY) not in sys.path:
        sys.path.insert(0, str(REPOSITORY))
    raise SystemExit(main())
