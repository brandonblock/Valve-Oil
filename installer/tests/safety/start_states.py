"""Fake printers for the safety checks, each built whole under one folder, and the start states they begin in.

A `Printer` is one fake printer: its system root, with printer_data, Klipper, and QIDI's update folder where the
printer keeps them (`/home/qidi/...` under the root), and the environment that points the installer there. Nothing a
run reads or writes lives outside the root except the bundle (the repository) and what a `Fixture` pins in the
temporary folder, which the runs only read.

A start state is a `StartState`: a name, the printer and firmware, and `build(root, fixture)`, which writes the state
into an empty root. The crash runner builds each start state once into a template root and copies it into each
child's fresh root (`Fixture.template`), so a builder must not write its root's own path into a file; the runner
checks that and builds per child instead when one does. `fixture(printer, firmware)` makes what every start state of
a printer shares and that must exist before any child forks: the manifest pinned to small stand-in archives, the
patches that point the installer at them, and the template.

Adding a start state (task 3.3): write its builder here, starting from `build_stock` and changing what the state
differs in, and add it to `START_STATES` and openspec/contracts/safety/start-states.yaml, which names its builder and
the printers it is on. `check_contract()` fails while the two disagree, and scenarios.py runs every operation from it.

A template that holds its own root's path, as an installed printer does in its recorded state, is copied into a
child's root of the same length with the path replaced in place (`relocate`), so a binary file such as the filament
database keeps its layout. A root of another length gets the state built afresh.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.manifest import load_manifest
from installer.runtime.models import RuntimePaths
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV
from installer.tests.helpers import (
    QIDI_ANIMATIONS,
    REPO_ROOT,
    add_merged_usr,
    change_touchscreen_app,
    fake_klipper_tree,
    fake_system_root,
    homing_fixture_bytes,
    homing_smart5_fixture_bytes,
    homing_sync_reset_fixture_bytes,
    recognize_touchscreen_changes,
    stock_printer_data,
    temp_path,
    with_fluidd_build,
    with_moonraker_speedups,
    with_valve_oil_ui,
)

HOME = "home/qidi"
PRINTER_DATA = f"{HOME}/printer_data"
KLIPPER = f"{HOME}/klipper"
FIRMWARE_MANIFEST = f"{HOME}/update/firmware_manifest.json"
BOOT_ID = "proc/sys/kernel/random/boot_id"
MOONRAKER_URL = "http://moonraker.invalid/printer/objects/query?print_stats"

BUNDLE = f"{HOME}/valve-oil"
START_STATES_FILE = REPO_ROOT / "openspec/contracts/safety/start-states.yaml"
# The stand-ins' record of the accounts sudo and su check (installer/tests/host/commands.py `_sudo_refusal`).
SUDO_FILE = "sudo.json"
PRINTER_PASSWORD, SECOND_PASSWORD = "qiditech", "makerbase"
CHANGED_PASSWORD = "operator-changed-it"

# Each printer's newest stock firmware, which a new install meets (the gcode_flow harness's).
FIRMWARE = {"max4": "01.01.07.02", "plus5": "01.01.02.02", "smart5": "smart5-01.01.02.01", "q2": "q2-01.01.03.04"}
PRINTERS = tuple(FIRMWARE)


@dataclass
class Fixture:
    """What every start state of one printer and firmware shares: the pinned manifest, the patches that point the
    installer at the small stand-ins (entered for the whole check, before any child forks), and each start state's
    template root once built."""

    printer: str
    firmware: str
    manifest: Any
    patches: list = field(default_factory=list)
    templates: dict[str, Path] = field(default_factory=dict)
    # Start states whose template holds its own root's path, which are relocated or built afresh for each child.
    per_child: set[str] = field(default_factory=set)
    entered: Any = None

    def active(self) -> "_Active":
        """The patches, entered until the context exits. Entered without a `with` (crash._prepare), they stay entered
        for the process, as the fixture keeps them: a generator's context manager would undo them as soon as it was
        dropped."""
        return _Active(self)


class _Active:
    def __init__(self, fix: Fixture) -> None:
        self.fix = fix
        self.stack = contextlib.ExitStack()

    def __enter__(self) -> Fixture:
        for patch in self.fix.patches:
            self.stack.enter_context(patch)
        self.fix.entered = self.stack
        return self.fix

    def __exit__(self, *exc) -> None:
        self.stack.close()


def fixture(printer: str, firmware: str | None = None) -> Fixture:
    firmware = firmware or FIRMWARE[printer]
    manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
    manifest = with_valve_oil_ui(with_moonraker_speedups(with_fluidd_build(manifest)))
    # Valve Oil's Klipper as a few small files, and QIDI's compiled modules for the firmware: every root gets the
    # same ones, written by the start state from the fixture's pins.
    scratch = temp_path("vo-safety-klipper-")
    manifest, tree_patch = fake_klipper_tree(scratch, manifest, firmware)
    patches = [tree_patch, recognize_touchscreen_changes()]
    if printer == "q2":
        # QIDI's second account, which the Q2's sudoers lets run sudo and this machine doesn't have.
        from unittest import mock

        from installer.runtime import sudo

        patches.append(mock.patch.object(sudo, "_login_shell",
                                         lambda name: "/bin/bash" if name == sudo.SECOND_ACCOUNT else None))
    manifest = _pin_update_folder(manifest, printer, firmware)
    if firmware != manifest.printer_for_firmware(firmware).target_firmware.version:
        manifest = _pin_firmware_update(manifest, printer, firmware)
    patches.extend(_offline(manifest))
    bundle, archive = release()
    return Fixture(printer=printer, firmware=firmware, manifest=manifest, patches=patches,
                   templates={"_qidi_klipper": scratch, "_bundle": bundle, "_archive": archive})


def _offline(manifest) -> list:
    """The hourly check reads the package.yaml of the bundle in ~/valve-oil, which is this checkout's: it gets the
    fixture's manifest, as the installer run does. QIDI's mirror is out of reach, so nothing a run does goes to the
    network."""
    import urllib.error
    from unittest import mock

    from installer.runtime import auto_update, qidi_package

    original = auto_update.load_manifest

    def load(path=None, *args, **kwargs):
        if path is not None and Path(path).name == "package.yaml":
            return manifest
        return original(path, *args, **kwargs)

    def mirror(request, timeout=60):
        raise urllib.error.URLError("QIDI's mirror is out of reach in the safety check")

    return [mock.patch.object(auto_update, "load_manifest", load), mock.patch.object(qidi_package, "mirror_urlopen", mirror)]


def update_folder_manifest(printer_spec, firmware: str) -> bytes:
    """QIDI's firmware_manifest.json in the stock printer's update folder (helpers.stock_printer_data's)."""
    version = printer_spec.soc_version(firmware)
    return json.dumps({"SOC": {"file": f"{printer_spec.soc_file_prefix}{version}_Release_NA",
                               "version": version}}).encode("utf-8")


def _pin_update_folder(manifest, printer: str, firmware: str):
    """The manifest with the printer's restore set for the firmware pinned to the stock printer's update folder, which
    holds only QIDI's firmware_manifest.json here, so Valve Oil keeps its copy and puts the folder back from it."""
    import dataclasses

    from installer.runtime.models import ImagePin, RestoreSet

    spec = manifest.printer_for_firmware(firmware)
    data = update_folder_manifest(spec, firmware)
    pinned = RestoreSet(name=spec.soc_version(firmware), firmware=firmware, mirror="", release="", archive="",
                        files=(("firmware_manifest.json", ImagePin(size=len(data),
                                                                   sha256=hashlib.sha256(data).hexdigest())),))
    printers = tuple(dataclasses.replace(item, restore_sets=(pinned,)) if item.id == spec.id else item
                     for item in manifest.printers)
    return dataclasses.replace(manifest, printers=printers)


def update_from(printer: str) -> str | None:
    """The newest firmware this release's QIDI firmware update takes the printer from, which a firmware update starts
    on; None when it takes the printer from none (package.yaml `update_from`)."""
    spec = next(item for item in load_manifest(REPO_ROOT / "installer/package.yaml").printers if item.id == printer)
    older = [key for key in spec.firmware if spec.target_firmware.can_update_from(key)]
    return older[-1] if older else None


# The board images QIDI's package carries beside its system package, by the firmware manifest's names for them.
PACKAGE_BOARDS = {"mcu": "MCU", "thr": "THR", "box": "BOX", "closed_loop": "CLOSED_LOOP_MOTOR"}


def _pin_firmware_update(manifest, printer: str, firmware: str):
    """The manifest with the printer's target firmware pinned to the stand-in of QIDI's package (`qidi_package`), the
    update folder that package leaves pinned as the target firmware's restore set, and QIDI's compiled modules for the
    target firmware pinned beside the fixture's own."""
    import dataclasses

    from installer.runtime.models import ImagePin, RestoreSet, SystemKlipperTreeSpec

    spec = manifest.printer_for_firmware(firmware)
    target = spec.target_firmware
    archive, files, modules, _klipper = qidi_package(printer)
    data = archive.read_bytes()
    pinned_target = dataclasses.replace(target, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
    target_set = RestoreSet(name=target.soc_version, firmware=target.version, mirror="", release="", archive="",
                            files=tuple((name, ImagePin(size=len(content), sha256=hashlib.sha256(content).hexdigest()))
                                        for name, content in sorted(files.items())))
    printers = tuple(dataclasses.replace(item, target_firmware=pinned_target,
                                         restore_sets=(*item.restore_sets, target_set)) if item.id == spec.id else item
                     for item in manifest.printers)
    system = manifest.system_optimizations
    tree = system.klipper_tree
    tree = dataclasses.replace(tree, qidi_modules=(*tree.qidi_modules, (target.version, modules)))
    return dataclasses.replace(manifest, printers=printers,
                               system_optimizations=dataclasses.replace(system, klipper_tree=tree))


@functools.lru_cache(maxsize=None)
def qidi_package(printer: str) -> tuple[Path, dict[str, bytes], tuple, Path]:
    """A stand-in of QIDI's package for the printer's target firmware, made once per process: the archive the
    firmware update downloads, the update folder's files it holds besides the system package, the pins of QIDI's
    compiled modules in it, and those modules as a fixture's `_qidi_klipper` holds them.

    Its system package (installer/tests/host/commands.py, `dpkg -i --force-overwrite`) holds what the stock printer on
    that firmware has in QIDI's folders under /home/qidi and in the config folder, but the files QIDI's preinst keeps,
    and the stock saved variables as saved_variables.cfg.bak. Its board images are small stand-ins."""
    import zipfile

    from installer.tests.helpers import fake_klipper_tree

    manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
    spec = next(item for item in manifest.printers if item.id == printer)
    target = spec.target_firmware
    folder = temp_path("vo-safety-qidi-package-")
    klipper = folder / "klipper"
    pinned, _patch = fake_klipper_tree(klipper, manifest, target.version)
    modules = dict(pinned.system_optimizations.klipper_tree.qidi_modules)[target.version]
    stock = folder / "stock"
    stock.mkdir()
    _build_stock_tree(stock, Fixture(printer=printer, firmware=target.version, manifest=manifest,
                                     templates={"_qidi_klipper": klipper}))
    config = stock / PRINTER_DATA / "config"
    saved = config / "saved_variables.cfg"
    if saved.exists():
        shutil.copy2(saved, config / "saved_variables.cfg.bak")
    for name in QIDI_PACKAGE_KEEPS - {"saved_variables.cfg.bak"}:
        for path in list(config.rglob(name)):
            path.unlink()
    deb = folder / "soc.deb"
    control = (f"Package: {spec.soc_package}\nVersion: {target.soc_version}\nArchitecture: arm64\n"
               "Maintainer: QIDI\n").encode("utf-8")
    with tarfile.open(deb, "w", format=tarfile.GNU_FORMAT) as tar:
        _add(tar, "control", control)
        for relative in (*(f"{HOME}/{name}" for name in QIDI_PACKAGE_FOLDERS), f"{PRINTER_DATA}/config"):
            base = stock / relative
            if not base.exists():
                continue
            for path in [base, *sorted(base.rglob("*"))]:
                name = "data/" + path.relative_to(stock).as_posix()
                info = tarfile.TarInfo(name)
                info.mtime, info.uname, info.gname = 0, "root", "root"
                if path.is_symlink():
                    info.type, info.linkname = tarfile.SYMTYPE, os.readlink(path)
                    tar.addfile(info)
                elif path.is_dir():
                    info.type, info.mode = tarfile.DIRTYPE, 0o755
                    tar.addfile(info)
                else:
                    _add(tar, name, path.read_bytes(), mode=0o755 if os.access(path, os.X_OK) else 0o644)
    soc = f"{spec.soc_file_prefix}{target.soc_version}_Release_NA"
    components = {"SOC": {"file": soc, "version": target.soc_version}}
    files: dict[str, bytes] = {}
    for board, key in PACKAGE_BOARDS.items():
        version = target.board_version(board)
        if version:
            name = f"{spec.soc_file_prefix.removesuffix('SOC_')}{key}_{version}.bin"
            files[name] = f"QIDI's {key} image {version}\n".encode("utf-8")
            components[key] = {"file": name, "version": version}
    files["firmware_manifest.json"] = json.dumps(components, indent=2).encode("utf-8")
    archive = folder / target.archive
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as package:
        for name, content in [*sorted(files.items()), (soc, deb.read_bytes())]:
            info = zipfile.ZipInfo(name, date_time=(2026, 11, 23, 0, 0, 0))
            info.external_attr = 0o100644 << 16
            package.writestr(info, content)
    return archive, files, modules, klipper


def _add(tar, name: str, data: bytes, *, mode: int = 0o644) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime, info.uname, info.gname = len(data), mode, 0, "root", "root"
    tar.addfile(info, io.BytesIO(data))


# What a release bundle in ~/valve-oil holds of this checkout. The installer's code runs from the checkout; the bundle
# is what a cut can tear, what S1.5 reads, and what the hourly check and Update now run from.
RELEASE_FILES = ("installer/package.yaml", "installer/supported_upgrade_sources.yaml",
                 "installer/runtime/bundle_swap.py", "installer/runtime/bootstrap.py", "installer/stock",
                 "installer/klipper/macros", "installer/klipper/printers",
                 "firmware/max4-thr-valve-oil-v2.json", "firmware/smart5-thr-valve-oil-v2.json",
                 "firmware/max4-box-valve-oil-v5.json", "firmware/max4-mcu-valve-oil-v1.json")
RELEASE_SCRIPTS = {"install.sh": "installer/release/install.sh", "auto-update.sh": "installer/release/auto-update.sh",
                   "restore.sh": "installer/release/restore.sh"}


@functools.lru_cache(maxsize=None)
def release() -> tuple[Path, Path]:
    """This checkout's release bundle and archive (`release_bundle`), made once per process."""
    return release_bundle(temp_path("vo-safety-release-"))


def release_bundle(folder: Path) -> tuple[Path, Path]:
    """This checkout's release as a small bundle under `folder`/valve-oil, and the .tar.gz the update check downloads,
    with its SHA-256 beside it (`<archive>.sha256`)."""
    import yaml

    bundle = folder / "valve-oil"
    for relative in RELEASE_FILES:
        (bundle / relative).parent.mkdir(parents=True, exist_ok=True)
        if (REPO_ROOT / relative).is_dir():
            shutil.copytree(REPO_ROOT / relative, bundle / relative)
        else:
            shutil.copy2(REPO_ROOT / relative, bundle / relative)
    for name, source in RELEASE_SCRIPTS.items():
        shutil.copy2(REPO_ROOT / source, bundle / name)
    version = yaml.safe_load((REPO_ROOT / "installer/package.yaml").read_text(encoding="utf-8"))["package"]["version"]
    (bundle / "RELEASE_METADATA.yaml").write_text(f"package_version: {version}\n", encoding="utf-8")
    archive = folder / "valve-oil.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(bundle, arcname="valve-oil")
    (folder / "valve-oil.tar.gz.sha256").write_text(hashlib.sha256(archive.read_bytes()).hexdigest() + "\n",
                                                    encoding="utf-8")
    return bundle, archive


@dataclass
class Printer:
    """One fake printer under `root`."""

    root: Path
    printer: str
    firmware: str
    manifest: Any

    @property
    def printer_data(self) -> Path:
        return self.root / PRINTER_DATA

    @property
    def env(self) -> dict[str, str]:
        return {
            "VO_PRINTER_DATA_ROOT": str(self.printer_data),
            "VO_FIRMWARE_MANIFEST": str(self.root / FIRMWARE_MANIFEST),
            "VO_MOONRAKER_URL": MOONRAKER_URL,
            "VO_KLIPPER_ROOT": str(self.root / KLIPPER),
            SYSTEM_ROOT_ENV: str(self.root),
            "VO_BOOT_ID_PATH": str(self.root / BOOT_ID),
        }

    @property
    def paths(self) -> RuntimePaths:
        return resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)

    @property
    def bundle(self) -> Path:
        """~/valve-oil, the installed release."""
        return self.root / BUNDLE

    def paths_from(self, bundle_root: Path) -> RuntimePaths:
        """The paths of a run started from `bundle_root`, as the hourly check and Update now run from ~/valve-oil."""
        return resolve_runtime_paths(bundle_root=bundle_root, environ=self.env)

    @property
    def password(self) -> str | None:
        """The password the operator types when the installer asks for one: the printer user's, or on a printer whose
        user may not run sudo, the second account's."""
        try:
            accounts = json.loads((self.root / SUDO_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        own = accounts.get("qidi", {})
        if own.get("sudo", True):
            return own.get("password")
        return accounts.get("mks", {}).get("password")

    def host(self, path: str) -> Path:
        """Where a printer path is under the root. The installer names the fake printer's files by their path under
        the root, which is where they are."""
        if Path(path).is_relative_to(self.root):
            return Path(path)
        return self.root / path.lstrip("/")


@dataclass(frozen=True)
class StartState:
    name: str
    build: Callable[[Path, Fixture], None]
    description: str
    printers: tuple[str, ...] = PRINTERS
    # Whether Valve Oil is installed in this state, so an operation that needs it has something to act on.
    installed: bool = True
    # The printer as it would be had Valve Oil never been installed: stock, with what the operator and QIDI's own
    # updates did to it. Uninstall promises to leave this, and what it keeps (properties.UNINSTALL_KEEPS).
    reference: Callable[[Path, Fixture], None] | None = None


def _sudo_accounts(root: Path, printer: str, *, password: str = PRINTER_PASSWORD,
                   second: str = SECOND_PASSWORD) -> None:
    """The accounts as QIDI ships them: on the Q2 the printer user may not run sudo and the second account may
    (openspec/observations/qidi-platform.md); elsewhere the printer user may."""
    accounts = {"qidi": {"password": password, "sudo": printer != "q2"},
                "mks": {"password": second, "sudo": printer == "q2"}}
    (root / SUDO_FILE).write_text(json.dumps(accounts, sort_keys=True), encoding="utf-8")


def _build_stock_tree(root: Path, fix: Fixture) -> None:
    """A printer as QIDI ships it on the fixture's firmware: its stock printer_data and config, QIDI's Klipper and
    compiled modules, Moonraker, Fluidd, the touchscreen app, a merged /usr, and the host files the installer reads."""
    system = fake_system_root(
        include_moonraker_cache=True, include_fluidd_bundle=True, include_filament_config=True,
        include_klipper_box_config=True, include_klipper_print_stats_manager=True, include_klipper_chelper=True,
        include_nginx_site=True, include_moonraker_asvc=True, include_moonraker_metadata=True,
        include_qidiclient=True)
    add_merged_usr(system)
    shutil.copytree(system, root, symlinks=True, dirs_exist_ok=True)
    shutil.copytree(fix.templates["_qidi_klipper"], root, symlinks=True, dirs_exist_ok=True)
    homing = (homing_smart5_fixture_bytes() if fix.printer == "smart5"
              # The Q2 ships the Max 4 01.01.06.04 homing.py.
              else homing_fixture_bytes("01.01.06.04") if fix.printer == "q2"
              else homing_sync_reset_fixture_bytes())
    data = stock_printer_data(load_manifest(REPO_ROOT / "installer/package.yaml"), fix.firmware, homing=homing)
    printer_data = root / PRINTER_DATA
    shutil.copytree(data, printer_data, symlinks=True, dirs_exist_ok=True)
    # Klipper lives beside printer_data, and QIDI's firmware manifest in ~/update, as on the printer.
    shutil.copytree(printer_data / "klipper", root / KLIPPER, symlinks=True, dirs_exist_ok=True)
    shutil.rmtree(printer_data / "klipper")
    (root / FIRMWARE_MANIFEST).parent.mkdir(parents=True, exist_ok=True)
    os.replace(printer_data / "firmware_manifest.json", root / FIRMWARE_MANIFEST)
    # The boards' serial numbers, which printer.cfg includes; this repository keeps none.
    mcu_ids = printer_data / "config/MCU_ID.cfg"
    if not mcu_ids.exists():
        mcu_ids.write_text("", encoding="utf-8")
    (root / BOOT_ID).parent.mkdir(parents=True, exist_ok=True)
    (root / BOOT_ID).write_text("boot-0\n", encoding="utf-8")
    spec = fix.manifest.printer_for_firmware(fix.firmware)
    status = root / "var/lib/dpkg/status"
    status.parent.mkdir(parents=True, exist_ok=True)
    status.write_text(f"Package: {spec.soc_package}\nStatus: install ok installed\n"
                      f"Version: {spec.soc_version(fix.firmware)}\n", encoding="utf-8")
    (root / "tmp").mkdir(exist_ok=True)
    # Folders Debian and Armbian ship, which the installer writes into rather than makes.
    for folder in ("usr/local/bin", "usr/local/lib", "usr/local/sbin", "usr/local/share", "etc/udev/rules.d",
                   "etc/default", "etc/profile.d", "etc/update-motd.d"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    _qidi_animations(root, fix)


# The animations and folders QIDI's touchscreen app lacks, by printer, as QIDI's SOC packages hold the app: the Plus 5's
# (01.01.02.01, 01.01.02.02) has startup/remove/remove_img_4 with only its still images in it, and the Smart 5's
# (01.01.02.01) has no such folder. Releases before 26.12.23.1 added their still images there.
QIDI_APP_LACKS = {"plus5": ("startup/remove/remove_img_4/*",),
                  "smart5": ("startup/remove/remove_img_4", "startup/remove/remove_img_4/*")}


def _qidi_animations(root: Path, fix: Fixture) -> None:
    """The touchscreen app's animations that releases before 26.12.23.1 put still images over, where the app ships them
    (`QIDI_APP_LACKS`). Each of the app's folders also holds one of QIDI's other images, for the images and folders QIDI
    keeps in every one of them."""
    import fnmatch

    from installer.runtime import touchscreen_files

    access = root / touchscreen_files.IMAGES.lstrip("/")
    lacks = QIDI_APP_LACKS.get(fix.printer, ())
    folders = {str(parent) for name in QIDI_ANIMATIONS for parent in Path(name).parents if parent.name}
    for name in sorted([*folders, *QIDI_ANIMATIONS]):
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in lacks):
            continue
        if name in folders:
            (access / name).mkdir(parents=True, exist_ok=True)
            (access / name / "qidi.png").write_bytes(f"QIDI's image in {name}\n".encode())
        elif not (access / name).exists():
            (access / name).write_bytes(f"QIDI's animation {name}\n".encode())


def build_stock(root: Path, fix: Fixture) -> None:
    """A printer as QIDI ships it on the fixture's firmware, as its operator uses it: its stock printer_data and
    config with the operator's own input shaper calibration in printer.cfg's SAVE_CONFIG block, QIDI's Klipper and
    compiled modules, Moonraker, Fluidd, the touchscreen app, a merged /usr, the host files the installer reads, dpkg's
    record of QIDI's system package, and QIDI's accounts."""
    _build_stock_tree(root, fix)
    printer_cfg = root / PRINTER_DATA / "config/printer.cfg"
    text = printer_cfg.read_text(encoding="utf-8")
    calibrated = re.sub(r"(?m)^(#\*# shaper_freq_x = )[0-9.]+$", r"\g<1>61.2", text)
    printer_cfg.write_text(calibrated, encoding="utf-8")
    _sudo_accounts(root, fix.printer)


def _printer(root: Path, fix: Fixture) -> Printer:
    return Printer(root=root, printer=fix.printer, firmware=fix.firmware, manifest=fix.manifest)


def _install(root: Path, fix: Fixture) -> None:
    """This release installed as the operator installs it (scenarios.install), with ~/valve-oil holding the release."""
    from installer.tests.host.commands import HostCommands
    from installer.tests.safety import scenarios

    printer = _printer(root, fix)
    run = scenarios.Run(printer, HostCommands(root))
    scenarios.install_for_current_firmware(run)
    shutil.copytree(fix.templates["_bundle"], printer.bundle, symlinks=True)
    # What a run leaves that the next boot drops, so the state is as the printer is after its restart.
    for folder in ("tmp", "run"):
        shutil.rmtree(root / folder, ignore_errors=True)
        (root / folder).mkdir()


def build_installed(root: Path, fix: Fixture) -> None:
    """Stock with this release installed: what an update, the hourly check, uninstall, and restore start from."""
    build_stock(root, fix)
    _install(root, fix)


# The update check's units as releases up to 26.11.12.2 wrote them (helpers.EARLIER_AUTO_UPDATE_UNITS): the newest
# wording, the one a printer on 26.11.12.2 has.
EARLIER_UPDATE_CHECK = "26.11.05.1"


def build_tltg_era(root: Path, fix: Fixture) -> None:
    """A release before 26.11.22.3, which named Valve Oil's files tltg: this release installed, then printer_data,
    printer.cfg's include, and the installed state put back under the earlier names, as
    installer/tests/lifecycle/test_earlier_names.py ages a printer, with automatic updates on as releases up to
    26.11.12.2 turned them on: their update check's units, without a marker, and their enrollment file. QIDI's
    touchscreen app is patched, with still images over its animations, and the records of both are in the ledger
    (`change_touchscreen_app`).

    The rest keeps this release's names. The Klipper modules match the config sections the macros folder holds, which
    the Klipper load the check runs (installer/tests/gcode_flow) takes from this checkout, and Valve Oil's ledger of
    its host files names them. The bundle stays in ~/valve-oil: an install moves it from ~/tltg-optimized-macros only
    at the printer's own paths (auto_update.settle_installed_bundle), which no fake root has, and the scenario installs
    run from the checkout (openspec/contracts/safety/README.md, Not covered)."""
    from installer.runtime import earlier_names
    from installer.tests.helpers import EARLIER_AUTO_UPDATE_UNITS, as_earlier_releases_wrote_state

    build_installed(root, fix)
    printer = _printer(root, fix)
    data = printer.printer_data
    change_touchscreen_app(printer.paths, fix.manifest, printer.env)
    as_earlier_releases_wrote_state(data / fix.manifest.state_file)
    for earlier, current, _ in earlier_names.PRINTER_DATA_MOVES:
        if (data / current).exists() and current != earlier_names.MACROS:
            os.replace(data / current, data / earlier)
    state = data / "config/tltg_optimized_state.yaml"
    text = state.read_text(encoding="utf-8").replace("config/vo-macros", "config/tltg-optimized-macros") \
        .replace("id: valve-oil\n", "id: qidi-max4-optimized\n")
    os.replace(data / earlier_names.MACROS, data / earlier_names.EARLIER_MACROS)
    printer_cfg = data / "config/printer.cfg"
    printer_cfg.write_text(printer_cfg.read_text(encoding="utf-8").replace(earlier_names.INCLUDE,
                                                                           earlier_names.EARLIER_INCLUDE),
                           encoding="utf-8")
    # Automatic updates on, as those releases had them: the units without a marker in place of this release's, the
    # timer enabled, and the enrollment file those releases wrote beside them. The check's service had finished its
    # last run.
    timer, service = EARLIER_AUTO_UPDATE_UNITS[EARLIER_UPDATE_CHECK]
    units = root / "etc/systemd/system"
    for current, earlier, content in (("vo-auto-update.timer", earlier_names.EARLIER_AUTO_UPDATE_TIMER, timer),
                                      ("vo-auto-update.service", earlier_names.EARLIER_AUTO_UPDATE_SERVICE, service)):
        (units / current).unlink()
        (units / earlier).write_text(content, encoding="utf-8")
        for link in [wants / current for wants in units.glob("*.wants") if os.path.lexists(wants / current)]:
            link.unlink()
            os.symlink(f"/etc/systemd/system/{earlier}", link.parent / earlier)
        record = root / "systemd" / f"{current}.json"
        if record.exists():
            os.replace(record, root / "systemd" / f"{earlier}.json")
        text = text.replace(f"/etc/systemd/system/{current}", f"/etc/systemd/system/{earlier}")
    if not (units / "timers.target.wants" / earlier_names.EARLIER_AUTO_UPDATE_TIMER).is_symlink():
        raise AssertionError("tltg_era: the installed printer's update check timer isn't enabled")
    name = earlier_names.EARLIER_AUTO_UPDATE_SERVICE
    (root / "systemd" / f"{name}.json").write_text(json.dumps(
        {"exists": True, "service": name, "enabled": "static", "active": "inactive"}, sort_keys=True), encoding="utf-8")
    enrollment = data / next(earlier for earlier, current, _ in earlier_names.PRINTER_DATA_MOVES
                             if current == ".vo_auto_update_enrolled")
    enrollment.write_text("1\n", encoding="utf-8")
    os.chmod(enrollment, 0o600)
    state.write_text(text, encoding="utf-8")


# What QIDI's SOC package keeps in printer_data/config (openspec/observations/qidi-platform.md, its preinst).
QIDI_PACKAGE_KEEPS = {"timelapse.cfg", "saved_variables.cfg", "MCU_ID.cfg", "fluidd.cfg", "saved_variables.cfg.bak",
                      "motion_accuracy_calibration.json"}
# The folders QIDI's SOC package installs under /home/qidi, as shipped.
QIDI_PACKAGE_FOLDERS = ("klipper", "klippy-env", "moonraker", "moonraker-env", "QIDI_Client", "fluidd")


def build_qidi_update(root: Path, fix: Fixture) -> None:
    """This release installed, then QIDI's SOC package for the firmware installed over it with `dpkg -i`, as QIDI's
    offline update runs it (openspec/observations/qidi-platform.md): its preinst removes every file in
    printer_data/config but the ones it keeps, the package puts back its stock config, Klipper, Moonraker, Fluidd, and
    the touchscreen app, and its postinst adds saved variables the printer lacks. Valve Oil's units, drop-ins, and
    files outside QIDI's folders stay."""
    build_installed(root, fix)
    _install_qidi_package(root, fix)


def _install_qidi_package(root: Path, fix: Fixture) -> None:
    """QIDI's SOC package for the fixture's firmware installed over the printer at `root` with `dpkg -i`."""
    import configparser

    stock = Path(tempfile.mkdtemp(prefix="vo-safety-qidi-package-")) / "root"
    try:
        stock.mkdir()
        _build_stock_tree(stock, fix)
        config = root / PRINTER_DATA / "config"
        saved = config / "saved_variables.cfg"
        before = saved.read_text(encoding="utf-8") if saved.exists() else ""
        for path in sorted(config.rglob("*"), key=lambda item: len(item.parts), reverse=True):
            if path.is_symlink():
                continue  # it removes regular files only (config_carry.py)
            if path.is_file():
                if path.name not in QIDI_PACKAGE_KEEPS:
                    path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        for path in sorted((stock / PRINTER_DATA / "config").rglob("*")):
            target = config / path.relative_to(stock / PRINTER_DATA / "config")
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif path.name not in QIDI_PACKAGE_KEEPS or not target.exists():
                shutil.copy2(path, target)
        packaged = configparser.ConfigParser(strict=False, interpolation=None)
        packaged.read_string((stock / PRINTER_DATA / "config/saved_variables.cfg").read_text(encoding="utf-8"))
        kept = configparser.ConfigParser(strict=False, interpolation=None)
        kept.read_string(before)
        missing = [(key, value) for key, value in (packaged.items("Variables") if packaged.has_section("Variables")
                                                   else []) if not kept.has_option("Variables", key)]
        if missing:
            text = before if before.endswith("\n") or not before else before + "\n"
            if not kept.has_section("Variables"):
                text += "[Variables]\n"
            saved.write_text(text + "".join(f"{key} = {value}\n" for key, value in missing), encoding="utf-8")
        for folder in QIDI_PACKAGE_FOLDERS:
            shutil.rmtree(root / HOME / folder, ignore_errors=True)
            if (stock / HOME / folder).exists():
                shutil.copytree(stock / HOME / folder, root / HOME / folder, symlinks=True)
    finally:
        shutil.rmtree(stock.parent, ignore_errors=True)


def build_earlier_usb(root: Path, fix: Fixture) -> None:
    """QIDI's firmware package installed over Valve Oil (`build_qidi_update`), then an earlier release's USB drive:
    QIDI's offline update of the drive's hand-off package emptied QIDI's update folder, and that release's hand-off
    didn't put it back (#565)."""
    build_qidi_update(root, fix)
    folder = root / HOME / "update"
    for path in folder.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def build_operator_link(root: Path, fix: Fixture) -> None:
    """This release installed, with the operator's own macros kept outside the config folder and linked into it, and
    printer.cfg including the link."""
    build_installed(root, fix)
    _link_operator_macros(root)


def _link_operator_macros(root: Path) -> None:
    data = root / PRINTER_DATA
    (data / "operator").mkdir()
    (data / "operator/my_macros.cfg").write_text("[gcode_macro MY_PARK]\ngcode:\n  G28 X Y\n", encoding="utf-8")
    os.symlink("../operator/my_macros.cfg", data / "config/my_macros.cfg")
    printer_cfg = data / "config/printer.cfg"
    text = printer_cfg.read_text(encoding="utf-8")
    printer_cfg.write_text("[include my_macros.cfg]\n" + text, encoding="utf-8")


def build_changed_password(root: Path, fix: Fixture) -> None:
    """This release installed, after the operator changed the password QIDI's default gave the account the installer
    reaches root through: `qidi`'s, or on the Q2 `mks`'s (docs/install.md, "The qidi password")."""
    build_installed(root, fix)
    _change_password(root, fix)


def _change_password(root: Path, fix: Fixture) -> None:
    if fix.printer == "q2":
        _sudo_accounts(root, fix.printer, second=CHANGED_PASSWORD)
    else:
        _sudo_accounts(root, fix.printer, password=CHANGED_PASSWORD)


def _without_valve_oil(*changes: Callable[[Path, Fixture], None]) -> Callable[[Path, Fixture], None]:
    """A reference builder: the stock printer with the start state's changes that aren't Valve Oil's."""

    def build(root: Path, fix: Fixture) -> None:
        build_stock(root, fix)
        for change in changes:
            change(root, fix)

    return build


START_STATES: dict[str, StartState] = {
    "stock": StartState("stock", build_stock, "QIDI's firmware as shipped, without Valve Oil",
                        printers=("max4", "plus5", "smart5"), installed=False, reference=_without_valve_oil()),
    "no_sudo": StartState("no_sudo", build_stock, "A Q2 as QIDI ships it, where qidi may not run sudo and the "
                          "installer reaches root through mks", printers=("q2",), installed=False,
                          reference=_without_valve_oil()),
    "installed": StartState("installed", build_installed, "This release installed", reference=_without_valve_oil()),
    "tltg_era": StartState("tltg_era", build_tltg_era, "A release before 26.11.22.3, with Valve Oil's files under "
                           "the earlier tltg names", reference=_without_valve_oil()),
    # QIDI's package replaces the config folder but for the files it keeps; uninstall puts QIDI's update folder back.
    "qidi_update": StartState("qidi_update", build_qidi_update, "QIDI's firmware package installed over Valve Oil",
                              reference=_without_valve_oil(_install_qidi_package)),
    "earlier_usb": StartState("earlier_usb", build_earlier_usb, "An earlier release's USB drive used after QIDI's "
                              "firmware package, which left QIDI's update folder empty",
                              reference=_without_valve_oil(_install_qidi_package)),
    "operator_link": StartState("operator_link", build_operator_link, "The operator's macros linked into the config "
                                "folder and included from printer.cfg",
                                reference=_without_valve_oil(lambda root, fix: _link_operator_macros(root))),
    "changed_password": StartState("changed_password", build_changed_password, "The qidi password changed, or on the "
                                   "Q2 the mks password", reference=_without_valve_oil(_change_password)),
}


def check_contract() -> list[str]:
    """Where openspec/contracts/safety/start-states.yaml and START_STATES disagree: each listed state needs a builder
    here, with the same printers, and each builder a listing."""
    import yaml

    listed = {entry["name"]: entry for entry in
              (yaml.safe_load(START_STATES_FILE.read_text(encoding="utf-8")) or {}).get("start_states") or ()}
    problems = []
    for name, entry in listed.items():
        state = START_STATES.get(name)
        if state is None:
            problems.append(f"start-states.yaml lists {name!r}, which start_states.py can't build")
            continue
        if entry.get("builder") != state.build.__name__:
            problems.append(f"start-states.yaml names {entry.get('builder')!r} for {name!r}; its builder is "
                            f"{state.build.__name__}")
        if tuple(entry.get("printers") or ()) != state.printers:
            problems.append(f"start-states.yaml puts {name!r} on {entry.get('printers')}; start_states.py on "
                            f"{list(state.printers)}")
    for name in START_STATES:
        if name not in listed:
            problems.append(f"start_states.py builds {name!r}, which start-states.yaml doesn't list")
    return problems


def holds_own_path(root: Path) -> bool:
    """Whether any file under `root` names `root` itself, so a copy elsewhere would point back at the template."""
    needles = {os.fsencode(str(root)), os.fsencode(os.path.realpath(root))}
    for directory, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = Path(directory, name)
            if path.is_symlink():
                if any(needle in os.fsencode(os.readlink(path)) for needle in needles):
                    return True
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            if any(needle in data for needle in needles):
                return True
    return False


def template(fix: Fixture, state: str) -> Path:
    """The start state's template root, built once. Its path has the length of a crash case's fresh root
    (crash._fresh_root), so a template that holds its own path can be relocated into one."""
    if state not in fix.templates:
        folder = Path(tempfile.mkdtemp(prefix="vo-crash-"))
        temp_path_roots().append(folder)
        root = folder / "root"
        root.mkdir()
        START_STATES[state].build(root, fix)
        if holds_own_path(root):
            fix.per_child.add(state)
        fix.templates[state] = root
    return fix.templates[state]


def reference(fix: Fixture, state: str, *, restored: bool = False, updated: bool = False) -> Path:
    """The start state's reference root (StartState.reference), built once. `restored`: after the operator restored
    the start state's newest backup, whose config folder is the operator's choice, so the reference has it too.
    `updated`: after Valve Oil's firmware update to the printer's target firmware (`_updated_reference`)."""
    key = f"reference:{state}" + (":restored" if restored else "") + (":updated" if updated else "")
    if key not in fix.templates:
        folder = Path(tempfile.mkdtemp(prefix="vo-crash-reference-"))
        temp_path_roots().append(folder)
        root = folder / "root"
        root.mkdir()
        if updated:
            _updated_reference(root, fix, state)
        else:
            START_STATES[state].reference(root, fix)
        if restored:
            _restore_newest_backup(root, template(fix, state))
        fix.templates[key] = root
    return fix.templates[key]


def _updated_reference(root: Path, fix: Fixture, state: str) -> None:
    """What uninstall promises after Valve Oil's firmware update to the printer's target firmware: the start state's
    reference as it would be on the target firmware, with the operator's calibration and changes, which the update
    carries over QIDI's package (firmware_update.py `_restore_calibration`) and puts a section QIDI's new printer.cfg
    lacks at its end (`_carried_sections`), and what QIDI's package leaves besides: its files in QIDI's update folder
    and its saved_variables.cfg.bak."""
    import zipfile

    from installer.tests.host.commands import qidi_restore_flag

    archive, _files, _modules, klipper = qidi_package(fix.printer)
    spec = fix.manifest.printer_for_firmware(fix.firmware)
    START_STATES[state].reference(root, Fixture(printer=fix.printer, firmware=spec.target_firmware.version,
                                                manifest=fix.manifest, templates={"_qidi_klipper": klipper}))
    if not (root / PRINTER_DATA / "config/saved_variables.cfg.bak").exists():
        # QIDI's preinst found none and left its restore flag's folder.
        (root / qidi_restore_flag(spec.soc_package)).parent.mkdir(parents=True, exist_ok=True)
    folder = root / HOME / "update"
    for path in folder.iterdir():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    with zipfile.ZipFile(archive) as package:
        package.extractall(folder)
    soc = json.loads((folder / "firmware_manifest.json").read_text(encoding="utf-8"))["SOC"]["file"]
    with tarfile.open(folder / soc) as deb:
        member = f"data/{PRINTER_DATA}/config/saved_variables.cfg.bak"
        if member in deb.getnames():
            (root / PRINTER_DATA / "config/saved_variables.cfg.bak").write_bytes(deb.extractfile(member).read())
        stock = deb.extractfile(f"data/{PRINTER_DATA}/config/printer.cfg").read().decode("utf-8")
    _carried_sections(root / PRINTER_DATA / "config/printer.cfg", stock, spec.target_firmware.version)


def _carried_sections(printer_cfg: Path, stock: str, firmware: str) -> None:
    """The sections in `printer_cfg` that QIDI's new printer.cfg (`stock`) lacks, such as the operator's include,
    moved to where the firmware update puts them back (config_carry.py): after the last section, under a comment."""
    from installer.runtime.klipper_cfg import AUTOSAVE_HEADER

    qidis = set(re.findall(r"(?m)^\[([^\]]+)\]", stock))
    lines = printer_cfg.read_text(encoding="utf-8").splitlines()
    kept: list[str] = []
    moved: list[str] = []
    index = 0
    while index < len(lines):
        header = re.match(r"\[([^\]]+)\]", lines[index])
        if header is None or header.group(1) in qidis:
            kept.append(lines[index])
            index += 1
            continue
        end = index + 1
        while end < len(lines) and lines[end].strip() and not lines[end].lstrip().startswith(("#", "[")):
            end += 1
        moved.extend(lines[index:end])
        index = end
    if moved:
        at = next((number for number, line in enumerate(kept) if line.startswith(AUTOSAVE_HEADER)), len(kept))
        kept[at:at] = ["", f"# Kept from before QIDI firmware {firmware} was installed", *moved, ""]
        printer_cfg.write_text("\n".join(kept) + "\n", encoding="utf-8")


def _restore_newest_backup(root: Path, start: Path) -> None:
    """The config folder at `root` replaced with the one in the newest backup at `start`."""
    from installer.runtime.backup import list_installer_backups, restore_backup_snapshot
    from installer.runtime.naming import INSTALL_BACKUP_LABEL_PREFIX

    backups = list_installer_backups(start / PRINTER_DATA, install_label_prefix=INSTALL_BACKUP_LABEL_PREFIX)
    if backups:
        restore_backup_snapshot(backup_zip_path=backups[-1].path, printer_data_root=root / PRINTER_DATA,
                                source_directory="config")


def temp_path_roots() -> list:
    from installer.tests import helpers

    return helpers._TEMP_ROOTS


def relocate(root: Path, old: Path) -> None:
    """Replace `old`, the template's root, with `root` in every file and link under `root`, in place. The two paths
    have the same length, so a binary file keeps its layout."""
    pairs = [(os.fsencode(str(old)), os.fsencode(str(root))),
             (os.fsencode(os.path.realpath(old)), os.fsencode(os.path.realpath(root)))]
    pairs = [(before, after) for before, after in pairs if len(before) == len(after)]
    for directory, _dirnames, filenames in os.walk(root):
        for name in filenames:
            path = os.path.join(directory, name)
            if os.path.islink(path):
                target = os.fsencode(os.readlink(path))
                changed = target
                for before, after in pairs:
                    changed = changed.replace(before, after)
                if changed != target:
                    os.unlink(path)
                    os.symlink(changed, path)
                continue
            try:
                with open(path, "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            changed = data
            for before, after in pairs:
                changed = changed.replace(before, after)
            if changed != data:
                info = os.stat(path)
                with open(path, "r+b") as handle:
                    handle.write(changed)
                os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


def make_printer(fix: Fixture, state: str, root: Path) -> Printer:
    """The start state in `root`, which must not exist yet."""
    built = template(fix, state)
    if state not in fix.per_child:
        shutil.copytree(built, root, symlinks=True)
    elif len(str(built)) == len(str(root)) and len(os.path.realpath(built)) == len(os.path.realpath(root)):
        shutil.copytree(built, root, symlinks=True)
        relocate(root, built)
    else:
        root.mkdir()
        START_STATES[state].build(root, fix)
    return Printer(root=root, printer=fix.printer, firmware=fix.firmware, manifest=fix.manifest)


def snapshot(root: Path, *paths: str) -> dict[str, bytes | str | None]:
    """The bytes of each file and the text of each link under `root` at `paths`, recursively for folders: what S1.8
    compares before and after a run."""
    found: dict[str, bytes | str | None] = {}
    for relative in paths:
        base = root / relative
        if not os.path.lexists(base):
            found[relative] = None
            continue
        items = [base] if not base.is_dir() or base.is_symlink() else [base, *sorted(base.rglob("*"))]
        for item in items:
            key = item.relative_to(root).as_posix()
            if item.is_symlink():
                found[key] = "-> " + os.readlink(item)
            elif item.is_file():
                found[key] = item.read_bytes()
    return found


def json_file(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


