"""QIDI's update folder put back when its firmware manifest is missing, and Valve Oil's copy of it.

QIDI's Offline Update empties /home/qidi/update before it installs a package, and only a USB drive carrying QIDI's
files for the printer's firmware puts them back (installer/usb/postinst). Without firmware_manifest.json nothing can
tell which firmware the printer runs, so every installer run, the update check, and the USB installer call
restore_if_missing first. It reads the firmware from QIDI's system package, as the hand-off does, and restores the
files installer/package.yaml `restore_sets` pins for it: from Valve Oil's copy in printer_data when it holds that set,
else from the mirror release's archive, read file by file with range requests. Every file matches its pin before
anything is written. Files go in owned by root with mode 0644, as QIDI's unzip and the hand-off leave them, board
images first and the manifest last, so the folder never holds a manifest without its images.

A manifest that is present is never touched, whatever it names.

refresh_copy keeps Valve Oil's copy: after an install, the update folder's files for the installed firmware, when they
match a restore set completely. The hand-off falls back to the copy when its drive has no files for the firmware.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import stat
import subprocess
import tempfile
import urllib.error
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import messages, naming, remote_zip
from .errors import InstallerError, UpdateFolderMissingError
from .fs_atomic import fsync_directory
from .models import Manifest, PrinterSpec, RestoreSet, RuntimePaths
from .path_safety import ensure_external_path_has_no_symlink_components

MANIFEST_NAME = "firmware_manifest.json"
# Valve Oil's copy, in printer_data: the set's files, SHA256SUMS as the drive's sets have it, and `set`, the set's name.
COPY_DIRECTORY = ".vo_qidi_update_folder"
COPY_SET_FILE = "set"
SUMS_NAME = "SHA256SUMS"
# Written by the hand-off while the folder is empty (installer/usb/postinst); removed once it holds QIDI's files again.
NO_RESTORE_MARKER = ".valve-oil-no-restore-set"
# The update folder's files on their way in: first under this prefix, which QIDI's app doesn't read, then renamed.
PART_PREFIX = ".vo-restore-"
SCRATCH_DIRECTORY = "update-folder-restore"  # in the printer user's cache
FILE_MODE = "0644"
FOLDER_MODE = "0755"
USER_AGENT = "valve-oil"
FIRMWARE_DOWNLOAD_URL = "https://wiki.qidi3d.com/en/firmware"
# Where QIDI's update folder is on the printer; elsewhere is a test's stand-in, written without root.
PRINTER_MANIFEST = Path("/home/qidi/update/firmware_manifest.json")
_VERSION = re.compile(r"^\d+(\.\d+)+$")

COPY = "Valve Oil's copy"
MIRROR = "the mirror release"

SudoFn = Callable[[list[str]], subprocess.CompletedProcess]


@dataclass(frozen=True)
class Restored:
    printer: PrinterSpec
    version: str  # QIDI's version, as its system package names it
    set_name: str
    source: str  # COPY or MIRROR, or "" for a dry run


def update_dir(paths: RuntimePaths) -> Path:
    return paths.firmware_manifest_path.parent


def copy_dir(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / COPY_DIRECTORY


def manifest_missing(paths: RuntimePaths) -> bool:
    path = paths.firmware_manifest_path
    return not path.exists() and not path.is_symlink()


# ---- which firmware --------------------------------------------------------------------------------------------------


def installed_firmware(manifest: Manifest, *, run=subprocess.run) -> tuple[PrinterSpec, str] | None:
    """The printer and QIDI version QIDI's system package names, when exactly one listed printer's package answers."""
    found = []
    for printer in manifest.printers:
        try:
            result = run(["dpkg-query", "-W", "-f", "${Version}", printer.soc_package], capture_output=True,
                         text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        version = (result.stdout or "").strip() if result.returncode == 0 else ""
        if _VERSION.match(version):
            found.append((printer, version))
    return found[0] if len(found) == 1 else None


def restore_sets(printer: PrinterSpec, version: str) -> list[RestoreSet]:
    """The printer's sets for QIDI version `version`, latest first, as the hand-off picks between them."""
    key = printer.firmware_key(version)
    if key not in printer.firmware:
        return []
    return sorted((item for item in printer.restore_sets if item.qidi_version == version),
                  key=lambda item: item.name, reverse=True)


# ---- restoring ------------------------------------------------------------------------------------------------------


def restore_if_missing(paths: RuntimePaths, manifest: Manifest, *, reporter, sudo: SudoFn | None = None,
                       run=subprocess.run, urlopen=None, dry_run: bool = False) -> Restored | None:
    """Put QIDI's update folder back when its manifest is missing; None when the manifest is there.

    `sudo(command)` runs a command as root; without one the files are written as this process, which only a test's
    stand-in for the printer uses. Raises UpdateFolderMissingError, naming the fix, when it can't put the folder back.
    """
    if not manifest_missing(paths):
        return None
    folder = update_dir(paths)
    from .qidi_package import PREVIOUS_DIRECTORY, STAGING_DIRECTORY
    if any((folder.parent / name).exists() for name in (STAGING_DIRECTORY, PREVIOUS_DIRECTORY)):
        # A QIDI firmware update has the folder swapped out; it puts it back itself (qidi_package.install_update_folder).
        _debug(reporter, "firmware_update_owns_folder")
        return None
    found = installed_firmware(manifest, run=run)
    if found is None:
        raise UpdateFolderMissingError(messages.UPDATE_FOLDER_MISSING_UNKNOWN.format(
            folder=folder, url=FIRMWARE_DOWNLOAD_URL))
    printer, version = found
    candidates = restore_sets(printer, version)
    if not candidates:
        raise UpdateFolderMissingError(messages.UPDATE_FOLDER_MISSING_UNSUPPORTED.format(
            folder=folder, version=version, printer=printer.display_name, url=FIRMWARE_DOWNLOAD_URL))
    if dry_run:
        reporter.line(f"Dry run: would put QIDI's update folder back for QIDI firmware {version}.")
        return Restored(printer, version, candidates[0].name, "")
    restore_set, files, source = _from_copy(paths, candidates), None, COPY
    if restore_set is not None:
        restore_set, files = restore_set
    else:
        if urlopen is None:
            from .qidi_package import mirror_urlopen
            urlopen = mirror_urlopen
        reporter.line(f"QIDI's update folder is empty. Reading QIDI's files for firmware {version} from the mirror.")
        fetched, reason = _from_mirror(candidates, urlopen=urlopen)
        if fetched is None:
            _debug(reporter, "fetch_failed", version=version, reason=reason)
            raise UpdateFolderMissingError(messages.UPDATE_FOLDER_MISSING.format(
                folder=folder, version=version, printer=printer.display_name, url=FIRMWARE_DOWNLOAD_URL))
        restore_set, files = fetched
        source = MIRROR
    try:
        _write(paths, files, sudo=sudo)
    except (OSError, InstallerError) as exc:
        reporter.line(f"QIDI's update folder couldn't be written: {getattr(exc, 'message', None) or exc}")
        raise UpdateFolderMissingError(messages.UPDATE_FOLDER_MISSING.format(
            folder=folder, version=version, printer=printer.display_name, url=FIRMWARE_DOWNLOAD_URL)) from exc
    reporter.line(f"Put QIDI's update folder back for QIDI firmware {version} from {source}.")
    _debug(reporter, "restored", version=version, set=restore_set.name, source=source)
    return Restored(printer, version, restore_set.name, source)


def restore_for_run(paths: RuntimePaths, manifest: Manifest, *, reporter, environ, input_stream=None,
                    dry_run: bool = False, run=subprocess.run, urlopen=None) -> Restored | None:
    """restore_if_missing for an installer run: as root through sudo (or the root helper) on the printer, asking for
    the password only when there is something to write."""
    if not manifest_missing(paths):
        return None
    sudo = None
    if paths.firmware_manifest_path == PRINTER_MANIFEST:
        from .sudo import authenticate_sudo, run_sudo

        password: list[str] = []

        def sudo(command):
            if not password:
                password.append(authenticate_sudo(run=run, environ=environ, reporter=reporter,
                                                  input_stream=input_stream))
            return run_sudo(command, run=run, password=password[0])

    return restore_if_missing(paths, manifest, reporter=reporter, sudo=sudo, run=run, urlopen=urlopen,
                              dry_run=dry_run)


def _pinned(data: bytes, pin) -> bool:
    return len(data) == pin.size and hashlib.sha256(data).hexdigest() == pin.sha256


def _plain_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except OSError:
        return False


def _from_copy(paths: RuntimePaths, candidates: list[RestoreSet]) -> tuple[RestoreSet, dict[str, bytes]] | None:
    copy = copy_dir(paths)
    if copy.is_symlink() or not copy.is_dir() or not _plain_file(copy / COPY_SET_FILE):
        return None
    try:
        name = (copy / COPY_SET_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    restore_set = next((item for item in candidates if item.name == name), None)
    if restore_set is None:
        return None
    files = {}
    for file_name, pin in restore_set.files:
        path = copy / file_name
        if not _plain_file(path):
            return None
        try:
            data = path.read_bytes()
        except OSError:
            return None
        if not _pinned(data, pin):
            return None
        files[file_name] = data
    return restore_set, files


def _from_mirror(candidates: list[RestoreSet], *, urlopen) -> tuple[tuple[RestoreSet, dict[str, bytes]] | None, str]:
    reason = ""
    for restore_set in candidates:
        try:
            members = remote_zip.central_directory(restore_set.url, urlopen=urlopen, user_agent=USER_AGENT)
            files = {}
            for file_name, pin in restore_set.files:
                member = members.get(file_name)
                if member is None or member["size"] != pin.size:
                    raise remote_zip.RemoteZipError(f"{restore_set.archive} has no {file_name} of {pin.size} bytes")
                data = remote_zip.read_member(restore_set.url, member, urlopen=urlopen, user_agent=USER_AGENT)
                if not _pinned(data, pin):
                    raise remote_zip.RemoteZipError(f"{file_name} doesn't match its pin")
                files[file_name] = data
            return (restore_set, files), ""
        except (OSError, urllib.error.URLError, http.client.HTTPException, remote_zip.RemoteZipError, zlib.error,
                ValueError, KeyError) as exc:
            reason = f"{restore_set.name}: {exc}"
    return None, reason


def _order(names) -> list[str]:
    """Board images first, the manifest last."""
    return sorted(names, key=lambda name: (name == MANIFEST_NAME, name))


def _write(paths: RuntimePaths, files: dict[str, bytes], *, sudo: SudoFn | None) -> None:
    folder = update_dir(paths)
    ensure_external_path_has_no_symlink_components(root=folder.parent, target=folder)
    for name in files:
        ensure_external_path_has_no_symlink_components(root=folder.parent, target=folder / name)
        ensure_external_path_has_no_symlink_components(root=folder.parent, target=folder / (PART_PREFIX + name))
    if sudo is None:
        folder.mkdir(mode=0o755, exist_ok=True)
        for name in _order(files):
            part = folder / (PART_PREFIX + name)
            part.write_bytes(files[name])
            os.chmod(part, 0o644)
            os.replace(part, folder / name)
        (folder / NO_RESTORE_MARKER).unlink(missing_ok=True)
        fsync_directory(folder)
    else:
        _write_as_root(paths, folder, files, sudo)
    for name, data in files.items():
        written = folder / name
        if not _plain_file(written) or written.read_bytes() != data:
            raise InstallerError(f"{written} isn't the file Valve Oil wrote there.")


def _write_as_root(paths: RuntimePaths, folder: Path, files: dict[str, bytes], sudo: SudoFn) -> None:
    def root(command: list[str]) -> None:
        if sudo(command).returncode:
            raise InstallerError(f"QIDI's update folder couldn't be written: {' '.join(command[:2])} failed.")

    scratch = paths.printer_data_root.parent / naming.CACHE_DIRECTORY / SCRATCH_DIRECTORY
    if scratch.is_symlink():
        scratch.unlink()
    shutil.rmtree(scratch, ignore_errors=True)
    if scratch.exists():
        root(["rm", "-rf", str(scratch)])
    scratch.mkdir(parents=True, mode=0o700)
    try:
        if not folder.is_dir():
            root(["mkdir", "-p", str(folder)])
            root(["chown", "root:root", str(folder)])
            root(["chmod", FOLDER_MODE, str(folder)])
        for name in _order(files):
            source, part = scratch / name, folder / (PART_PREFIX + name)
            source.write_bytes(files[name])
            for command in (["chown", "root:root", str(source)], ["chmod", FILE_MODE, str(source)],
                            ["mv", "-f", str(source), str(part)], ["mv", "-f", str(part), str(folder / name)]):
                root(command)
        root(["rm", "-f", str(folder / NO_RESTORE_MARKER)])
        root(["sync", str(folder)])
    except BaseException:
        for name in files:
            sudo(["rm", "-f", str(folder / (PART_PREFIX + name))])
        raise
    finally:
        for leftover in scratch.iterdir() if scratch.is_dir() else ():
            try:
                leftover.unlink()
            except PermissionError:
                sudo(["rm", "-f", str(leftover)])
            except OSError:
                pass
        shutil.rmtree(scratch, ignore_errors=True)


# ---- Valve Oil's copy -----------------------------------------------------------------------------------------------


def refresh_copy(paths: RuntimePaths, manifest: Manifest, printer: PrinterSpec, firmware: str, *, reporter) -> str:
    """Keep a copy of the update folder's files for `firmware` (a firmware key) when they match one of its sets.

    Returns "written", "kept" (the folder matches no set and the copy is for this firmware), or "removed".
    """
    copy = copy_dir(paths)
    folder = update_dir(paths)
    version = printer.soc_version(firmware)
    for restore_set in restore_sets(printer, version):
        files = {}
        for file_name, pin in restore_set.files:
            path = folder / file_name
            data = path.read_bytes() if _plain_file(path) else None
            if data is None or not _pinned(data, pin):
                break
            files[file_name] = data
        else:
            _write_copy(paths, restore_set, files)
            _debug(reporter, "copy_written", set=restore_set.name)
            return "written"
    current = _from_copy(paths, restore_sets(printer, version))
    if current is not None:
        return "kept"
    remove_copy(paths)
    _debug(reporter, "copy_removed", firmware=firmware)
    return "removed"


def _write_copy(paths: RuntimePaths, restore_set: RestoreSet, files: dict[str, bytes]) -> None:
    copy = copy_dir(paths)
    staged = Path(tempfile.mkdtemp(prefix=COPY_DIRECTORY + ".", dir=paths.printer_data_root))
    try:
        sums = "".join(f"{hashlib.sha256(data).hexdigest()} {name}\n" for name, data in sorted(files.items()))
        for name, data in {**files, SUMS_NAME: sums.encode(), COPY_SET_FILE: (restore_set.name + "\n").encode()}.items():
            (staged / name).write_bytes(data)
            os.chmod(staged / name, 0o644)
        os.chmod(staged, 0o755)
        remove_copy(paths)
        os.rename(staged, copy)
        fsync_directory(paths.printer_data_root)
    except BaseException:
        shutil.rmtree(staged, ignore_errors=True)
        raise


def remove_copy(paths: RuntimePaths) -> None:
    copy = copy_dir(paths)
    if copy.is_symlink() or copy.is_file():
        copy.unlink()
    elif copy.exists():
        shutil.rmtree(copy)


def _debug(reporter, event: str, **fields) -> None:
    debug = getattr(reporter, "debug", None)
    if callable(debug):
        debug(event=f"update_folder.{event}", **fields)
