"""The USB installer started from the VO screen: what the status service's usb_install job runs, as
`bootstrap.py usb-start --drive <mount> --zip <name>`, in place of QIDI's Offline Update.

QIDI's Offline Update runs the drive's hand-off package (installer/usb/postinst), which copies the bundle, stages the
launcher, and starts it. With the VO screen on the touchscreen QIDI's app isn't running, so this does the same from the
installed release, without dpkg and without touching QIDI's update folder:

1. checks the drive: mounted at gcodes/USB, holding QD_Update/<name> for this printer, whose pin matches the drive's
   valve-oil/valve-oil.tar.gz, and whose release is the installed one or newer;
2. copies the bundle to the printer user's cache and checks it against the pin, as the postinst does;
3. stages the zip's launch.sh, update_screen.py, and starting.png in /run/valve-oil-usb, as root;
4. writes the hand-off status with result=untouched, which usb_install reads;
5. starts `launch.sh start` in a transient unit, which stops the VO screen, shows the starting screen, unpacks the bundle,
   and runs the drive's installer, which takes the touchscreen over;
6. follows the unit until the installer holds the touchscreen, or the launcher fails, and says which.

Its last output line is the job's message in the status service, so a failure ends with the reason.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .sudo import run_sudo

DRIVE_FOLDER = "valve-oil"
BUNDLE_NAME = "valve-oil.tar.gz"
QD_UPDATE = "QD_Update"
HANDOFF = "valve-oil-restore"
# The zip's members this reads; update_screen.py and starting.png only when the zip has them.
LAUNCHER_FILES = ("launch.sh", "update_screen.py", "starting.png")
RUN_DIR = Path("/run/valve-oil-usb")
CACHE = ".cache/valve-oil/usb"  # in the printer user's home
HANDOFF_LOG = "logs/valve-oil-usb-handoff.log"  # in printer_data
INSTALL_SCREEN_MARKER = ".vo_install_screen"  # install_screen.MARKER, in printer_data
TOUCHSCREEN_STOPPED = "touchscreen-stopped"  # usb_install.TOUCHSCREEN_STOPPED, in the cache
UNIT_PREFIX = "valve-oil-usb-install"
UNIT_DESCRIPTION = "Valve Oil USB installer"
# How long the launcher may take to hand the touchscreen to the installer: Klipper's start and the bundle's unpack.
FOLLOW_SECONDS = 15 * 60
POLL_SECONDS = 0.5
MAX_MEMBER_BYTES = 4 * 1024 * 1024
ZIP_NAME = re.compile(r"^[A-Za-z0-9_]+ValveOil_[A-Za-z0-9._-]+\.zip$")
VERSION = re.compile(r"^\d+(\.\d+)*$")
CHUNK = 1 << 20


MIXED = ("This drive mixes Valve Oil releases. Empty its QD_Update folder and extract the USB download to the drive "
         "again.")


class UsbStartError(Exception):
    pass


@dataclass(frozen=True)
class DriveImage:
    zip_path: Path
    printer: str
    version: str
    sha256: str


def version_key(version: str) -> tuple[int, ...] | None:
    """A release's numbers, compared as a tuple; None for anything else."""
    return tuple(int(part) for part in version.split(".")) if VERSION.match(version or "") else None


def is_mount(drive: Path) -> bool:
    """The drive is mounted at its folder: not a folder Moonraker made under gcodes without a drive."""
    try:
        here, parent = drive.lstat(), drive.parent.lstat()
    except OSError:
        return False
    return drive.is_dir() and not drive.is_symlink() and here.st_dev != parent.st_dev


def read_image(zip_path: Path) -> DriveImage:
    """The hand-off's record in one of the drive's zips."""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            def member(name: str) -> str:
                info = archive.getinfo(f"{HANDOFF}/{name}")
                if info.file_size > MAX_MEMBER_BYTES:
                    raise UsbStartError(f"{zip_path.name} holds an unexpected {name}")
                return archive.read(info).decode("utf-8").strip()

            if f"{HANDOFF}/launch.sh" not in archive.namelist():
                raise UsbStartError(f"{zip_path.name} has no launch.sh.")
            printer = member("printer").splitlines()[0]
            sha256 = member(f"{BUNDLE_NAME}.sha256").split()[0]
            try:
                version = member("version").splitlines()[0]
            except KeyError:
                version = ""  # a drive from before the VO screen could start it
    except (OSError, KeyError, IndexError, UnicodeDecodeError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise UsbStartError(f"{zip_path.name} can't be read ({type(exc).__name__}).") from exc
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise UsbStartError(f"{zip_path.name} has no SHA-256 for the bundle.")
    return DriveImage(zip_path, printer, version, sha256)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def choose_image(drive: Path, zip_name: str, *, printer_id: str, installed: str | None) -> DriveImage:
    """The drive's zip `zip_name`, once it is this printer's and its release is the installed one or newer; the
    bundle is checked against its pin as it is copied (copy_bundle). Raises UsbStartError saying what to do
    otherwise."""
    if not is_mount(drive):
        raise UsbStartError("No USB drive is in the printer.")
    if not ZIP_NAME.match(zip_name):
        raise UsbStartError(f"{zip_name} isn't a Valve Oil USB package.")
    zip_path = drive / QD_UPDATE / zip_name
    if zip_path.is_symlink() or not zip_path.is_file():
        raise UsbStartError(f"The drive has no {QD_UPDATE}/{zip_name}.")
    image = read_image(zip_path)
    if image.printer != printer_id:
        raise UsbStartError(f"{zip_name} is for another printer.")
    drive_key, installed_key = version_key(image.version), version_key(installed or "")
    if drive_key is None or (installed_key is not None and drive_key < installed_key):
        raise UsbStartError(f"The drive's Valve Oil is older than the installed {installed}. Use a drive with "
                            f"{installed} or newer.")
    return image


def copy_bundle(source: Path, target: Path, sha256: str) -> None:
    """Copy the drive's bundle to the cache, checked against the zip's pin as it is read."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    target.unlink(missing_ok=True)
    digest = hashlib.sha256()
    try:
        if source.is_symlink() or not source.is_file():
            raise UsbStartError(f"The drive has no {DRIVE_FOLDER}/{BUNDLE_NAME}.")
        with source.open("rb") as reader, part.open("wb") as writer:
            for chunk in iter(lambda: reader.read(CHUNK), b""):
                digest.update(chunk)
                writer.write(chunk)
            writer.flush()
            os.fsync(writer.fileno())
    except OSError as exc:
        part.unlink(missing_ok=True)
        raise UsbStartError(f"Copying the bundle from the drive failed: {exc.strerror or exc}. Was the drive "
                            "taken out?") from exc
    except UsbStartError:
        part.unlink(missing_ok=True)
        raise
    if digest.hexdigest() != sha256:
        part.unlink(missing_ok=True)
        raise UsbStartError(MIXED)
    part.chmod(0o644)
    part.replace(target)


def stage_launcher(image: DriveImage, *, staging: Path, run_dir: Path, sudo) -> None:
    """The zip's launcher files into run_dir, owned by root with mode 0700, as the postinst stages them."""
    staging.mkdir(parents=True, exist_ok=True)
    names = []
    with zipfile.ZipFile(image.zip_path) as archive:
        for name in LAUNCHER_FILES:
            try:
                data = archive.read(f"{HANDOFF}/{name}")
            except KeyError:
                if name == "launch.sh":
                    raise UsbStartError(f"{image.zip_path.name} has no launch.sh.") from None
                continue
            (staging / name).write_bytes(data)
            names.append(name)
    steps = [["rm", "-rf", str(run_dir)], ["install", "-d", "-m", "0700", str(run_dir)]]
    steps += [["install", "-m", "0700" if name == "launch.sh" else "0600", str(staging / name), str(run_dir / name)]
              for name in names]
    try:
        for command in steps:
            if sudo(command).returncode != 0:
                raise UsbStartError(f"Couldn't stage the USB installer in {run_dir}.")
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def write_handoff_status(path: Path, *, printer: str, qidi_version: str, drive: Path) -> None:
    """What usb_install reads: no Offline Update ran (usb_install.UNTOUCHED)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(f"result=untouched\nprinter={printer}\nqidi_version={qidi_version}\nset=\ndrive={drive}\n",
                    encoding="utf-8")
    part.chmod(0o644)
    part.replace(path)


def follow(*, unit: str, printer_data: Path, cache: Path, log_offset: int, run, clock=time.monotonic,
           sleep=time.sleep, limit: float = FOLLOW_SECONDS) -> str | None:
    """Until the installer holds the touchscreen: None once it does, else why it didn't."""
    marker = printer_data / INSTALL_SCREEN_MARKER
    stopped = cache / TOUCHSCREEN_STOPPED
    log = printer_data / HANDOFF_LOG
    started = clock()
    while clock() - started < limit:
        if marker.exists() and not stopped.exists():
            return None
        state = run(["systemctl", "is-active", unit], capture_output=True, text=True, timeout=10).stdout.strip()
        if state not in ("active", "activating", "deactivating", "reloading"):
            lines = _log_since(log, log_offset)
            failed = [line.split("FAILED: ", 1)[1] for line in lines if "FAILED: " in line]
            if failed:
                return failed[-1]
            if any(" launch: running: " in line for line in lines):
                return None  # the installer ran, and ended before this saw it hold the touchscreen
            return "The USB installer stopped before it started."
        sleep(POLL_SECONDS)
    return "The USB installer didn't take the touchscreen within 15 minutes."


def _log_since(log: Path, offset: int) -> list[str]:
    try:
        with log.open("rb") as handle:
            handle.seek(offset)
            return handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []


def _log_size(log: Path) -> int:
    try:
        return log.stat().st_size
    except OSError:
        return 0


def _printer_and_firmware(paths, manifest, run) -> tuple[str, str]:
    from . import update_folder
    from .errors import InstallerError
    from .firmware import detect_supported_firmware

    try:
        printer, firmware = detect_supported_firmware(paths.firmware_manifest_path, manifest)
        # QIDI's version, as the hand-off's postinst records it, not the release's key for it.
        return printer.id, printer.soc_version(firmware)
    except InstallerError:
        found = update_folder.installed_firmware(manifest, run=run)
        if found is None:
            raise UsbStartError("The printer's QIDI firmware can't be read.") from None
        return found[0].id, found[1]


def _installed_version(paths, manifest) -> str | None:
    from .state_file import load_installed_state, state_present

    state_path = paths.printer_data_root / manifest.state_file
    if state_present(state_path):
        try:
            return load_installed_state(state_path).package_version
        except Exception:  # an unreadable state: compare with this bundle's release
            pass
    return manifest.package.version


def start(*, paths, manifest, drive: Path, zip_name: str, reporter, run=subprocess.run, sudo=None,
          run_dir: Path = RUN_DIR, clock=time.monotonic, sleep=time.sleep) -> bool:
    """Start the drive's USB installer and follow it until it holds the touchscreen; True when it does."""
    sudo = sudo or (lambda command: run_sudo(command, run=run, password="", timeout=60))
    home = paths.printer_data_root.parent
    cache = home / CACHE
    launched = False
    try:
        if run_dir.exists():
            raise UsbStartError("The USB installer is already running.")
        printer_id, firmware = _printer_and_firmware(paths, manifest, run)
        installed = _installed_version(paths, manifest)
        image = choose_image(drive, zip_name, printer_id=printer_id, installed=installed)
        reporter.line(f"Copying Valve Oil {image.version} from the drive…")
        copy_bundle(drive / DRIVE_FOLDER / BUNDLE_NAME, cache / BUNDLE_NAME, image.sha256)
        stage_launcher(image, staging=cache / "launcher", run_dir=run_dir, sudo=sudo)
        write_handoff_status(cache / "restore", printer=printer_id, qidi_version=firmware, drive=drive)
        (cache / TOUCHSCREEN_STOPPED).unlink(missing_ok=True)
        log = paths.printer_data_root / HANDOFF_LOG
        offset = _log_size(log)
        unit = f"{UNIT_PREFIX}-{int(time.time())}-{os.getpid()}"
        launcher = str(run_dir / "launch.sh")
        started = sudo(["systemd-run", f"--unit={unit}", f"--description={UNIT_DESCRIPTION}", "--collect",
                        "--quiet", f"--property=ExecStopPost=/bin/sh {launcher} cleanup",
                        "/bin/sh", launcher, "start", str(paths.printer_data_root), str(drive), image.sha256])
        if started.returncode != 0:
            sudo(["rm", "-rf", str(run_dir)])
            raise UsbStartError("The USB installer couldn't be started.")
        launched = True  # the launcher removes the bundle it unpacks, and its cleanup the staging
        reporter.line("Starting the USB installer on the touchscreen…")
        problem = follow(unit=unit, printer_data=paths.printer_data_root, cache=cache, log_offset=offset, run=run,
                         clock=clock, sleep=sleep)
        if problem is not None:
            raise UsbStartError(problem)
    except UsbStartError as exc:
        if not launched:
            (cache / BUNDLE_NAME).unlink(missing_ok=True)
        reporter.line(str(exc))
        return False
    reporter.line("The USB installer is on the touchscreen.")
    return True


def main(*, argv: list[str], bundle_root: Path) -> int:
    from .cli import resolve_runtime_paths
    from .manifest import load_manifest
    from .reporter import create_reporter

    parser = argparse.ArgumentParser(prog="usb-start", description="Start the USB installer from the VO screen.")
    parser.add_argument("--drive", required=True, help="The drive's mount point.")
    parser.add_argument("--zip", required=True, help=f"The package's name in the drive's {QD_UPDATE} folder.")
    parser.add_argument("--plain", action="store_true", help="Use plain text output.")
    args = parser.parse_args(argv)
    environ = dict(os.environ)
    paths = resolve_runtime_paths(bundle_root=bundle_root, environ=environ)
    reporter = create_reporter(sys.stdout, prefer_plain=args.plain, bundle_root=bundle_root, environ=environ)
    manifest = load_manifest(paths.installer_root / "package.yaml")
    return 0 if start(paths=paths, manifest=manifest, drive=Path(args.drive), zip_name=args.zip,
                      reporter=reporter) else 1
