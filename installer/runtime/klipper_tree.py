"""Valve Oil's Klipper: upstream Klipper v0.14 with QIDI's changes, installed beside QIDI's ~/klipper.

The source is klipper/ in the repository. Its c_helper.so is built from klipper/klippy/chelper with the printers'
toolchain by scripts/build_klipper_chelper.py and shipped prebuilt, because QIDI's printers have no compiler; Klipper
rebuilds the library only when a source file is newer than it, so the installer keeps the library the newest file.
Beside it goes vo_klippy.so, Valve Oil's Rust library for Klipper (rust/crates/vo-klippy), built by
scripts/build_vo_services.py and shipped prebuilt too.

The installer builds the tree in /home/qidi/vo-klipper for the detected printer and firmware: klipper/klippy, the
printer's files from klipper/printers/<printer>/klippy over it, Valve Oil's own Klipper modules where QIDI's tree has
them, QIDI's compiled modules copied from the printer's ~/klipper/klippy, the prebuilt c_helper.so and vo_klippy.so,
klippy/.version, and config/ and docs/ for Moonraker, each with only a README.
Other compiled modules in QIDI's klippy/ are passed over when the tree has its own Python module of that name, such as a
compiled heater_feng an earlier QIDI image left beside heater_feng.py: Valve Oil's Klipper imports only its own tree, so
they never reach it. Any other compiled module the tree doesn't have keeps Valve Oil's Klipper, and so Valve Oil, from being
installed, since the printer's configuration may need it. A marker written last records what went in, so the launcher
(installer/system/vo_klipper_launch.py) can record at every Klipper start whether the tree is whole and still matches
the printer's firmware and QIDI's modules. QIDI's ~/klipper is never changed. While Valve Oil is installed, Klipper
always runs Valve Oil's tree, and an install refuses where it can't install it (system_optimizations.klipper_tree_refusal).
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Iterable

from . import file_digest
from .errors import InstallerError
from .fs_atomic import fsync_directory
from .models import ImagePin


TREE_SOURCE = Path(__file__).resolve().parents[2] / "klipper"
TREE_ROOT = "/home/qidi/vo-klipper"
CHELPER_PAYLOAD_SUBDIR = "system/klipper_tree"
CHELPER_PAYLOAD = Path(__file__).resolve().parents[1] / CHELPER_PAYLOAD_SUBDIR / "c_helper.so"
# klipper/klippy/chelper's sources and the library scripts/build_klipper_chelper.py builds from them.
CHELPER_SOURCES_SHA256 = "5837ce57101d01aabf95e3be72019d284b4fa5fd4aa41d19365bde6ceb324d1e"
CHELPER_SHA256 = "390baeebd44e7276b62aceeebcbfedf8482c75176a54506fa4aa59fe2e93e2dd"
CHELPER_SIZE = 432328
# Valve Oil's Rust library for Klipper, which scripts/build_vo_services.py builds from rust/crates/vo-klippy.
VO_KLIPPY_PAYLOAD = Path(__file__).resolve().parents[1] / CHELPER_PAYLOAD_SUBDIR / "vo_klippy.so"
VO_KLIPPY_SHA256 = "13f84d3fa624e38ff4c1936a7878f51f46a4b062bf05e70c0a5bd8e69c804113"
# The upstream release the tree is built on (klipper/README.md); klippy/.version adds the package version.
KLIPPER_VERSION = "v0.14.0"

OPERATION = "vo_klipper_tree"
# Updates stage the new tree beside the destination and keep the replaced tree until the host transaction ends.
STAGING = f"{TREE_ROOT}.vo-staging"
PREVIOUS = f"{TREE_ROOT}.vo-previous"
REMOVING = f"{TREE_ROOT}.vo-removing"
# The tree is only ever installed where nothing existed or over an earlier package tree, so restoration is removal.
PREIMAGE = {"path": TREE_ROOT, "exists": False}
UPDATE_PREIMAGE = {"path": TREE_ROOT, "exists": True, "previous": PREVIOUS}
MARKER = ".vo-klipper.json"
MARKER_SCHEMA = 1
QIDI_KLIPPY = "/home/qidi/klipper/klippy"
QIDI_CHELPER = "chelper/c_helper.so"
# What differs where QIDI's compiled modules aren't the ones the tree was checked with, in Klipper's log folder for the
# operator to attach to an issue (system_optimizations._publish_klipper_modules_report).
MODULES_REPORT = "vo_klipper_modules.json"
CHELPER = "klippy/chelper/c_helper.so"
VO_KLIPPY = "klippy/chelper/vo_klippy.so"
VERSION_FILE = "klippy/.version"
# Moonraker serves Klipper's config/ and docs/ to Fluidd as config_examples and docs, and warns that the path is invalid
# when either is missing. The tree has neither upstream's examples nor its docs, so each holds a README pointing at them.
MOONRAKER_DIRS = ("config", "docs")
SUPPORT_FILES = ("COPYING", *(f"{name}/README.md" for name in MOONRAKER_DIRS))

# The launcher klipper.service runs in place of QIDI's command (see vo_klipper_launch.py).
LAUNCHER_OPERATION = "vo_klipper_launcher"
LAUNCHER_FILE = "/usr/local/lib/vo_klipper_launch.py"
LAUNCHER_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_klipper_launch.py"
# Package-created files start with a marker line so later package versions replace earlier ones.
LAUNCHER_MARKER = "# vo:klipper-launcher\n"
DROPIN_OPERATION = "vo_klipper_dropin"
UNIT_FILE = "/etc/systemd/system/klipper.service"
DROPIN_FILE = "/etc/systemd/system/klipper.service.d/vo-klipper.conf"
DROPIN_MARKER = "# vo:klipper-launcher-dropin\n"
KLIPPY_PYTHON = "/home/qidi/klippy-env/bin/python"
# QIDI's unit, as on the Max 4, Plus 5, and Smart 5: the one ExecStart the drop-in replaces.
QIDI_EXEC_START = f"{KLIPPY_PYTHON} $KLIPPER_ARGS"
DROPIN_CONTENT = DROPIN_MARKER + f"""\
# Starts Klipper through Valve Oil's launcher, which runs Valve Oil's Klipper with QIDI's arguments. Installed by Valve
# Oil.
[Service]
ExecStart=
ExecStart={KLIPPY_PYTHON} -I -S {LAUNCHER_FILE} $KLIPPER_ARGS
"""
UNIT_UNRECOGNIZED = "QIDI's klipper.service isn't the unit Valve Oil's Klipper launcher was made for."

# printer_data files: what the launcher started last, and the acknowledgement Valve Oil's Klipper writes once it is
# ready (VO_KLIPPER_LAUNCH_ID).
STATUS_FILE = ".vo_klipper_status.json"
READY_FILE = ".vo_klipper_ready.json"
# What releases up to 26.12.17.1 left: the operator's choice between QIDI's Klipper and Valve Oil's, and the installer's
# hold that made the launcher start QIDI's. Nothing reads them now; install drops the choice, uninstall both.
CHOICE_FILE = ".vo_klipper.json"
HOLD_FILE = ".vo_klipper_hold.json"
STATE_FILES = (CHOICE_FILE, STATUS_FILE, READY_FILE, HOLD_FILE)
# Starts in a row without Klipper's ready acknowledgement after which a Klipper nothing can reach counts as failing to
# start, so an install may repair it (safety.klipper_halted).
FAILED_STARTS = 3

ABSENT = "absent"
CURRENT = "current"
OUTDATED = "outdated"
FOREIGN = "foreign"
CHUNK = 1 << 20
COMPILE_TIMEOUT = 600


class KlipperTreeError(InstallerError):
    pass


def chelper_sources_sha256(source: Path | None = None) -> str:
    """One digest over every file in klippy/chelper except the library, by name."""
    source = TREE_SOURCE if source is None else source
    digest = hashlib.sha256()
    chelper = source / "klippy" / "chelper"
    for path in sorted(chelper.iterdir()):
        if path.name == "c_helper.so" or path.name == "__pycache__" or not path.is_file():
            continue
        digest.update(path.name.encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    return file_digest.sha256_file(path)


@dataclass(frozen=True)
class Plan:
    """What the tree holds for one printer and firmware."""
    printer: str
    firmware: str
    package_version: str
    # Package files by their path in the tree.
    files: tuple[tuple[str, Path], ...]
    # QIDI's compiled modules, by their path under klippy/.
    qidi_modules: tuple[tuple[str, ImagePin], ...]

    @property
    def version(self) -> str:
        return f"{KLIPPER_VERSION}-valve-oil-{self.package_version}"

    def own_modules(self) -> frozenset[str]:
        """The Python modules the tree has of its own, by import path under klippy/."""
        return own_modules(relative for relative, _ in self.files)

    def expected(self) -> dict[str, str]:
        """Every file the tree holds, with its sha256. The package's files are hashed once per plan, since a run checks
        the installed tree, stages a new one, and checks it again with one plan."""
        hashes = self.__dict__.get("_expected")
        if hashes is None:
            hashes = {relative: sha256_file(path) for relative, path in self.files}
            hashes.update((f"klippy/{path}", pin.sha256) for path, pin in self.qidi_modules)
            hashes[VERSION_FILE] = hashlib.sha256(_version_bytes(self.version)).hexdigest()
            hashes[CHELPER] = CHELPER_SHA256
            hashes[VO_KLIPPY] = VO_KLIPPY_SHA256
            object.__setattr__(self, "_expected", hashes)
        return dict(hashes)


def plan(*, source: Path, printer: str, firmware: str, package_version: str,
         extra_modules: Iterable[tuple[Path, str]], qidi_modules: dict[str, ImagePin]) -> Plan:
    """The tree for `printer` on `firmware`: source's klippy/ with the printer's overlay over it, Valve Oil's modules
    (source file, destination under the tree), and QIDI's modules. Raises KlipperTreeError on a package that can't
    make a whole tree."""
    klippy = source / "klippy"
    if not (klippy / "klippy.py").is_file():
        raise KlipperTreeError("Valve Oil's Klipper is missing from the package.")
    files: dict[str, Path] = {}
    # The printer's files replace or add to the common ones.
    for base in (source, source / "printers" / printer):
        tree = base / "klippy"
        if not tree.is_dir():
            continue
        for path in sorted(tree.rglob("*")):
            relative = path.relative_to(base).as_posix()
            if "__pycache__" in path.parts or path.suffix == ".pyc" or path.is_dir():
                continue
            if path.is_symlink() or not path.is_file():
                raise KlipperTreeError(f"Valve Oil's Klipper has an unexpected entry: {relative}")
            files[relative] = path
    for relative in SUPPORT_FILES:
        if (source / relative).is_file():
            files[relative] = source / relative
    for module_source, destination in extra_modules:
        if destination in files or not module_source.is_file():
            raise KlipperTreeError(f"Valve Oil's Klipper can't take the module {destination}.")
        files[destination] = module_source
    reserved = {CHELPER, VO_KLIPPY, VERSION_FILE, *(f"klippy/{path}" for path in qidi_modules)}
    if reserved & set(files):
        raise KlipperTreeError(f"Valve Oil's Klipper already has {sorted(reserved & set(files))[0]}.")
    if chelper_sources_sha256(source) != CHELPER_SOURCES_SHA256:
        raise KlipperTreeError("The package's Klipper C helper library wasn't built from its sources.")
    return Plan(printer=printer, firmware=firmware, package_version=package_version,
                files=tuple(sorted(files.items())), qidi_modules=tuple(sorted(qidi_modules.items())))


def _version_bytes(version: str) -> bytes:
    return f"{version}\n".encode("utf-8")


def module_name(relative: str) -> str:
    """A module's import path under klippy/: extras/heater_feng for extras/heater_feng.cpython-39-aarch64-linux-gnu.so,
    extras/heater_feng.py, or extras/heater_feng/__init__.py."""
    directory, _, name = relative.rpartition("/")
    if name == "__init__.py":
        return directory
    stem = name.split(".", 1)[0]
    return f"{directory}/{stem}" if directory else stem


def own_modules(tree_files: Iterable[str]) -> frozenset[str]:
    """The Python modules among a tree's files (paths in the tree, such as klippy/extras/heater_feng.py), by import
    path under klippy/."""
    return frozenset(module_name(relative[len("klippy/"):]) for relative in tree_files
                     if relative.startswith("klippy/") and relative.endswith(".py"))


def qidi_modules_match(qidi_klippy: Path, pins: dict[str, ImagePin], own: frozenset[str] = frozenset()) -> bool:
    """Whether QIDI's klippy/ has exactly these compiled modules (its c_helper.so aside), besides compiled modules of
    the tree's own Python modules (`own`), which never reach Valve Oil's Klipper."""
    return _counted(_live_modules(qidi_klippy), pins, own) == set(pins) and all(
        _matches_pin(qidi_klippy / path, pin) for path, pin in pins.items())


def _counted(live: set[str], pins: dict[str, ImagePin], own: frozenset[str]) -> set[str]:
    """QIDI's compiled modules less the unpinned ones the tree has its own Python module for."""
    return {relative for relative in live if relative in pins or module_name(relative) not in own}


def module_differences(qidi_klippy: Path, pins: dict[str, ImagePin], own: frozenset[str] = frozenset()) -> dict:
    """How QIDI's klippy/ differs from the modules Valve Oil's Klipper was checked with, for the report an operator
    attaches to an issue: pinned modules missing or changed, compiled modules neither pinned nor the tree's own, and
    every module found, so a QIDI build can be pinned from the report alone."""
    found = {}
    for relative in sorted(_live_modules(qidi_klippy)):
        path = qidi_klippy / relative
        try:
            entry = {"path": relative, "size": path.stat().st_size, "sha256": sha256_file(path)}
        except OSError as exc:
            entry = {"path": relative, "unreadable": type(exc).__name__}
        if path.is_symlink():
            entry["symlink"] = True
        found[relative] = entry
    changed = []
    for relative, pin in sorted(pins.items()):
        entry = found.get(relative)
        if entry is not None and (entry.get("symlink") or (entry.get("size"), entry.get("sha256")) != (pin.size, pin.sha256)):
            changed.append({**entry, "pinned_size": pin.size, "pinned_sha256": pin.sha256})
    return {
        "missing": sorted(set(pins) - set(found)),
        "changed": changed,
        "extra": [entry for relative, entry in found.items() if relative not in pins and module_name(relative) not in own],
        "modules": list(found.values()),
    }


def _live_modules(qidi_klippy: Path) -> set[str]:
    found = set()
    for directory, dirnames, filenames in os.walk(qidi_klippy):
        dirnames[:] = [name for name in dirnames if name != "__pycache__"]
        for name in filenames:
            if name.endswith(".so"):
                relative = Path(directory, name).relative_to(qidi_klippy).as_posix()
                if relative != QIDI_CHELPER:
                    found.add(relative)
    return found


def _matches_pin(path: Path, pin: ImagePin) -> bool:
    try:
        return not path.is_symlink() and path.is_file() and path.stat().st_size == pin.size and sha256_file(path) == pin.sha256
    except OSError:
        return False


def read_marker(destination: Path) -> dict | None:
    """The marker of a package-owned tree, or None when the directory isn't one."""
    marker = destination / MARKER
    if destination.is_symlink() or not destination.is_dir() or marker.is_symlink() or not marker.is_file():
        return None
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("schema") != MARKER_SCHEMA or not isinstance(value.get("files"), dict):
        return None
    return value


def state(destination: Path, tree: Plan) -> str:
    if not destination.exists() and not destination.is_symlink():
        return ABSENT
    marker = read_marker(destination)
    if marker is None:
        return FOREIGN
    expected = tree.expected()
    recorded = marker["files"]
    if (marker.get("printer"), marker.get("firmware")) != (tree.printer, tree.firmware) or set(recorded) != set(expected):
        return OUTDATED
    for relative, sha256 in expected.items():
        target = destination / relative
        if (not isinstance(recorded[relative], dict) or recorded[relative].get("sha256") != sha256
                or target.is_symlink() or not target.is_file() or sha256_file(target) != sha256):
            return OUTDATED
    return CURRENT if chelper_newest(destination) else OUTDATED


def chelper_newest(destination: Path) -> bool:
    """Whether c_helper.so is at least as new as everything beside it, so Klipper never tries to rebuild it."""
    library = destination / CHELPER
    try:
        built = library.stat().st_mtime_ns
        return all(item.stat().st_mtime_ns <= built for item in library.parent.iterdir()
                   if item.name != library.name and item.is_file())
    except OSError:
        return False


def stage(tree: Plan, target: Path, *, qidi_klippy: Path, soc: dict, chelper: Path | None = None,
          replacing: Path | None = None, python: Path | None = None) -> None:
    """Build the tree in a new directory, copying QIDI's modules as they are now and checking each against its pin,
    with the C helper library newer than its sources and vo_klippy.so, and the marker written last. `soc` is the
    firmware manifest's SOC version and file, which the launcher compares at every start. A QIDI module the package
    tree being replaced (`replacing`) already holds with the same bytes is linked from it rather than written again.
    With `python`, Klipper's Python, the tree's modules are compiled with it, so Klipper's first start on the tree
    needn't."""
    chelper = CHELPER_PAYLOAD if chelper is None else chelper
    target.mkdir(mode=0o755)
    target.chmod(0o755)
    # What each file was written with, for the marker.
    written: dict[str, str] = {}
    for relative, source in tree.files:
        written[relative] = _copy(source, target / relative)
    for name in MOONRAKER_DIRS:
        (target / name).mkdir(mode=0o755, exist_ok=True)
    replaced = read_marker(replacing) if replacing is not None else None
    qidi: dict[str, dict] = {}
    for relative, pin in tree.qidi_modules:
        source = qidi_klippy / relative
        before = os.stat(source, follow_symlinks=False)
        destination = target / "klippy" / relative
        if _link_same_module(source, before, destination, pin, replacing, replaced, f"klippy/{relative}"):
            sha256 = pin.sha256
        else:
            sha256 = _copy(source, destination)
        if sha256 != pin.sha256 or before.st_size != pin.size:
            raise KlipperTreeError(f"QIDI's {relative} changed while Valve Oil's Klipper was being installed.")
        written[f"klippy/{relative}"] = sha256
        qidi[relative] = {"sha256": sha256, "size": before.st_size, "mtime_ns": before.st_mtime_ns}
    version = target / VERSION_FILE
    version.write_bytes(_version_bytes(tree.version))
    version.chmod(0o644)
    written[VERSION_FILE] = hashlib.sha256(_version_bytes(tree.version)).hexdigest()
    if python is not None:
        compile_modules(target, python)
    # Before the C helper library, which has to be the newest file beside it.
    written[VO_KLIPPY] = _copy(VO_KLIPPY_PAYLOAD, target / VO_KLIPPY)
    if written[VO_KLIPPY] != VO_KLIPPY_SHA256:
        raise KlipperTreeError("The package's Valve Oil Klipper library doesn't match its checksum.")
    library = target / CHELPER
    written[CHELPER] = _copy(chelper, library)
    if written[CHELPER] != CHELPER_SHA256:
        raise KlipperTreeError("The package's Klipper C helper library doesn't match its checksum.")
    # Klipper rebuilds the library when any file beside it is newer, and the printers have no compiler.
    newest = max(item.stat().st_mtime_ns for item in library.parent.iterdir() if item.is_file())
    os.utime(library, ns=(newest + 1_000_000_000, newest + 1_000_000_000))
    for directory in (item for item in target.rglob("*") if item.is_dir()):
        directory.chmod(0o755)
    files = {}
    for relative in tree.expected():
        status = (target / relative).stat()
        files[relative] = {"sha256": written[relative], "size": status.st_size, "mtime_ns": status.st_mtime_ns}
    marker = {
        "schema": MARKER_SCHEMA,
        "package_version": tree.package_version,
        "printer": tree.printer,
        "firmware": tree.firmware,
        "soc": {"version": soc.get("version"), "file": soc.get("file")},
        "klipper_version": tree.version,
        "qidi_modules": qidi,
        "files": files,
    }
    marker_path = target / MARKER
    marker_path.write_text(json.dumps(marker, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    marker_path.chmod(0o644)


def compile_modules(target: Path, python: Path) -> None:
    """Write the bytecode Klipper would write on its first start on the tree, which took about 7 s of it on the
    printers. The files record the tree's installed path, so tracebacks name it. A module that doesn't compile is
    left for Klipper to report as it would without this, and so is any other failure here."""
    with suppress(OSError, subprocess.SubprocessError):
        subprocess.run([str(python), "-I", "-m", "compileall", "-q", "-s", str(target), "-p", TREE_ROOT,
                        str(target / "klippy")], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=COMPILE_TIMEOUT, check=False)


def _link_same_module(source: Path, before: os.stat_result, destination: Path, pin: ImagePin, replacing: Path | None,
                      replaced: dict | None, relative: str) -> bool:
    """Link QIDI's module from the tree being replaced when both it and QIDI's file hold the pinned bytes now, so an
    update doesn't write about 50 MB of modules that haven't changed. The trees share the file until the replaced one is
    removed; nothing writes a tree's files in place. False, and nothing linked, otherwise."""
    if replacing is None or replaced is None:
        return False
    recorded = replaced["files"].get(relative)
    old = replacing / relative
    try:
        status = os.stat(old, follow_symlinks=False)
        if (not isinstance(recorded, dict) or recorded.get("sha256") != pin.sha256
                or not stat.S_ISREG(before.st_mode) or not stat.S_ISREG(status.st_mode)
                or before.st_size != pin.size or status.st_size != pin.size
                or sha256_file(source) != pin.sha256 or sha256_file(old) != pin.sha256
                or os.stat(source, follow_symlinks=False).st_mtime_ns != before.st_mtime_ns):
            return False
        destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        os.link(old, destination, follow_symlinks=False)
    except OSError:
        return False
    if os.stat(destination, follow_symlinks=False).st_ino != status.st_ino:
        destination.unlink()
        return False
    destination.chmod(0o644)
    return True


def _copy(source: Path, destination: Path) -> str:
    """Copy a file to a new path, returning the sha256 of what was written."""
    destination.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    with source.open("rb") as reader, destination.open("xb") as writer:
        while chunk := reader.read(CHUNK):
            digest.update(chunk)
            writer.write(chunk)
    destination.chmod(0o644)
    return digest.hexdigest()


def remove(directory: Path, removing: Path) -> None:
    """Remove a package-owned tree, first moving it aside so Klipper never starts from a partial tree."""
    if read_marker(directory) is None:
        raise KlipperTreeError(f"{directory} is not Valve Oil's Klipper; preserving it.")
    discard(removing)
    directory.rename(removing)
    discard(removing)
    # Gone for good before the record that names it goes, or a power cut brings it back with nothing that
    # knows it.
    fsync_directory(directory.parent)


def discard(directory: Path) -> None:
    """Delete a leftover staging, previous, or removal directory."""
    if directory.is_symlink():
        directory.unlink()
    elif directory.is_dir():
        shutil.rmtree(directory)
    elif directory.exists():
        directory.unlink()


def drop_choice(printer_data_root: Path) -> str | None:
    """Remove the Klipper choice an earlier release saved. Returns what it chose: "valve_oil", "qidi" for QIDI's or a
    file that couldn't be read, or None when there was none."""
    path = printer_data_root / CHOICE_FILE
    if not os.path.lexists(path):
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = None
    path.unlink()
    fsync_directory(path.parent)
    return "valve_oil" if isinstance(value, dict) and value.get("use") == "valve_oil" else "qidi"


def drop_hold(printer_data_root: Path) -> None:
    """Remove an installer hold an earlier release's run left behind a power cut."""
    with suppress(FileNotFoundError):
        (printer_data_root / HOLD_FILE).unlink()


def failing_to_start(printer_data_root: Path) -> bool:
    """Whether the launcher started Valve Oil's Klipper FAILED_STARTS times or more in a row and the latest start hasn't
    become ready: a Klipper that never became ready since it last started can't be printing."""
    def read(name):
        try:
            value = json.loads((printer_data_root / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    status = read(STATUS_FILE)
    attempts = status.get("attempts")
    launch_id = status.get("launch_id")
    return (isinstance(attempts, int) and attempts >= FAILED_STARTS and isinstance(launch_id, str) and bool(launch_id)
            and read(READY_FILE).get("launch_id") != launch_id)


def remove_state_files(printer_data_root: Path) -> None:
    """Uninstall: drop the launcher's last status, Klipper's acknowledgement, and an earlier release's choice and hold."""
    for name in STATE_FILES:
        try:
            (printer_data_root / name).unlink()
        except FileNotFoundError:
            pass


# ---- launcher and drop-in -------------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def launcher_source() -> str:
    try:
        source = LAUNCHER_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"Valve Oil's Klipper launcher is missing from the package: {exc}") from exc
    if not source.startswith(LAUNCHER_MARKER):
        raise InstallerError("Valve Oil's Klipper launcher payload lacks its package marker.")
    compile(source, "vo_klipper_launch.py", "exec")
    return source


def patch_launcher(current: str) -> str:
    if current == "" or current.startswith(LAUNCHER_MARKER):
        return launcher_source()
    raise InstallerError(f"Existing {LAUNCHER_FILE} is unrecognized and was preserved.")


def patch_dropin(current: str, *, unit_recognized: bool = True) -> str:
    """The drop-in, while QIDI's unit is the one it was made for. On a changed unit, which an install refuses
    (system_optimizations.klipper_tree_refusal) and a reconcile can still meet, none is installed and an earlier one is
    left as it is."""
    if current != "" and not current.startswith(DROPIN_MARKER):
        raise InstallerError(f"Existing {DROPIN_FILE} is unrecognized and was preserved.")
    if unit_recognized:
        return DROPIN_CONTENT
    if current == "":
        raise InstallerError(UNIT_UNRECOGNIZED)
    return current


def unit_recognized(unit: Path, dropins: Path) -> bool:
    """Whether klipper.service is QIDI's: one ExecStart, the klippy-env Python with $KLIPPER_ARGS, and no other drop-in
    that sets ExecStart."""
    try:
        if unit.is_symlink() or not unit.is_file():
            return False
        commands = _exec_starts(unit.read_text(encoding="utf-8"))
        others = [path for path in sorted(dropins.glob("*.conf")) if path.name != PurePosixPath(DROPIN_FILE).name]
        if any(_exec_starts(path.read_text(encoding="utf-8")) for path in others):
            return False
    except (OSError, UnicodeDecodeError):
        return False
    return len(commands) == 1 and " ".join(commands[0].split()) == QIDI_EXEC_START


def _exec_starts(text: str) -> list[str]:
    commands = []
    for line in text.splitlines():
        name, _, value = line.strip().partition("=")
        if name.strip() == "ExecStart":
            commands.append(value.strip())
    return commands
