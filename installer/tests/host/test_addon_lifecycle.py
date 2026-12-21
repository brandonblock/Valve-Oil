from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

from installer.runtime import addons
from installer.tests.host.commands import HostCommands
from installer.runtime.models import AddonSpec, AddonsSpec, SystemKernelModuleSpec, SystemWheelSpec

ADDON = addons.OCTOEVERYWHERE
OBICO = addons.OBICO
TAILSCALE = addons.TAILSCALE
ZEROTIER = addons.ZEROTIER
PATHS = addons.addon_paths(ADDON.id)
UNIT_FILE = f"{addons.UNIT_DIR}/{ADDON.unit}"


class FakeHost:
    """systemctl, venv, and pip as the add-on runtime calls them, against a fake root. What it runs as root other than
    systemctl, the test host's stand-ins carry out (installer/tests/host/commands.py)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.host = HostCommands(root)
        self.commands: list[list[str]] = []
        self.active = "active"
        self.polls = 0

    def __call__(self, command, **kwargs):
        command = [str(part) for part in command]
        if command[:4] == ["sudo", "-S", "-p", ""] and command[4:5] != ["systemctl"]:
            self.commands.append(command[4:])
            return self.host(command, **kwargs)
        if command[:4] == ["sudo", "-S", "-p", ""]:
            command = command[4:]
        self.commands.append(command)
        if command[:2] == ["systemctl", "is-active"]:
            return CompletedProcess(command, 0, stdout=f"{self.active}\n")
        if command[:2] == ["systemctl", "show"]:
            self.polls += 1
            # A crash-looping service is active between restarts; only its restart count shows it.
            restarts = self.polls if self.active == "restarting" else 0
            state = "active" if self.active == "restarting" else self.active
            return CompletedProcess(command, 0, stdout=f"ActiveState={state}\nNRestarts={restarts}\n")
        if command[1:4] == ["-m", "venv", "--without-pip"]:
            (Path(command[4]) / "bin").mkdir(parents=True)
            (Path(command[4]) / "bin/python3").write_text("", encoding="utf-8")
        elif len(command) > 2 and command[2] == "install":
            site = Path(command[0]).parents[1] / "lib/python3.9/site-packages"
            site.mkdir(parents=True, exist_ok=True)
            for wheel in command[3:]:
                if wheel.endswith(".whl"):
                    (site / Path(wheel).name).write_text("", encoding="utf-8")
        return CompletedProcess(command, 0, stdout="")

    def builds(self) -> int:
        return sum(1 for command in self.commands if command[1:3] == ["-m", "venv"])


def _bundle(installer_root: Path, version: str, ids: tuple[str, ...] = (ADDON.id,)) -> AddonsSpec:
    def artifact(relative: str, data: bytes) -> SystemWheelSpec:
        path = installer_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return SystemWheelSpec(url=f"https://example.invalid/{relative}", archive=relative, sha256=hashlib.sha256(data).hexdigest())

    def addon(addon_id: str) -> AddonSpec:
        source = io.BytesIO()
        with tarfile.open(fileobj=source, mode="w:gz") as tar:
            data = f"VERSION = {version!r}\n".encode("utf-8")
            for name in ("app/__main__.py", "lib/plugin.so.0.0"):
                info = tarfile.TarInfo(f"{addon_id}-{version}/{name}")
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
            # Release archives name shared libraries through links to the file beside them.
            link = tarfile.TarInfo(f"{addon_id}-{version}/lib/plugin.so")
            link.type, link.linkname = tarfile.SYMTYPE, "plugin.so.0.0"
            tar.addfile(link)
        return AddonSpec(
            id=addon_id,
            version=version,
            source=artifact(f"addons/{addon_id}/{addon_id}-{version}.tar.gz", source.getvalue()),
            wheels=(artifact(f"addons/{addon_id}/wheels/example-{version}-py3-none-any.whl", version.encode("utf-8")),),
            sdists=(artifact(f"addons/{addon_id}/sdists/pure-{version}.tar.gz", version.encode("utf-8")),) if addon_id == OBICO.id else (),
        )

    return AddonsSpec(pip_wheel=artifact("addons/pip-25.3-py3-none-any.whl", b"pip"), catalog=tuple(addon(addon_id) for addon_id in ids))


class AddonLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "root"
        # The folder the printer keeps its units in.
        (self.root / "etc/systemd/system").mkdir(parents=True)
        self.installer_root = Path(tmp.name) / "bundle/installer"
        self.host = FakeHost(self.root)

    def path(self, absolute: str) -> Path:
        return self.root / absolute.lstrip("/")

    def install(self, spec: AddonsSpec, addon_id: str = ADDON.id) -> str:
        return addons.install_addon(
            addon_id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None
        )

    def test_install_update_and_remove_touch_only_the_addon(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        self.assertEqual(addons.list_addons(spec, root=self.root, run=self.host)[0]["state"], addons.NOT_INSTALLED)

        self.install(spec)
        for directory in ADDON.data_dirs:
            self.assertTrue(self.path(f"{PATHS.data}/{directory}").is_dir())
        unit = self.path(UNIT_FILE).read_text(encoding="utf-8")
        self.assertTrue(unit.startswith(ADDON.unit_marker))
        self.assertIn('"DisableMoonrakerConfigFileWrites":true', __import__("base64").b64decode(unit.split('"')[-2]).decode())
        self.assertEqual(self.path(f"{PATHS.app}/app/__main__.py").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertEqual(self.path(f"{PATHS.app}/lib/plugin.so").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertIn(["systemctl", "enable", ADDON.unit], self.host.commands)
        listed = addons.list_addons(spec, root=self.root, run=self.host)[0]
        self.assertEqual((listed["state"], listed["installed_version"], listed["service"]["active"]), (addons.INSTALLED, "1.0", "active"))
        # The plugin's own settings stay; the package's status API and frontend settings are enforced.
        config = self.path(f"{PATHS.data}/config/octoeverywhere.conf")
        config.write_text("[general]\nlocal_web_api_port = 9\nlog_level = DEBUG\n", encoding="utf-8")

        # The same build doesn't rebuild.
        self.install(spec)
        self.assertEqual(self.host.builds(), 1)

        newer = _bundle(self.installer_root, "2.0")
        self.assertEqual(addons.list_addons(newer, root=self.root, run=self.host)[0]["state"], addons.UPDATE_AVAILABLE)
        self.assertEqual(addons.update_installed_addons(spec=newer, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertEqual(self.host.builds(), 2)
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "2.0")
        text = config.read_text(encoding="utf-8")
        self.assertIn("log_level = DEBUG", text)
        self.assertIn(f"local_web_api_port = {addons.OCTOEVERYWHERE_STATUS_PORT}", text)
        self.assertFalse(self.path(PATHS.code + addons.PREVIOUS_SUFFIX).exists())

        self.assertTrue(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))
        self.assertIn(["systemctl", "disable", "--now", ADDON.unit], self.host.commands)
        self.assertFalse(self.path(UNIT_FILE).exists())
        self.assertFalse(self.path(addons.ROOT).exists())
        self.assertFalse(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))

    def test_an_update_that_does_not_stay_running_puts_the_previous_build_back(self) -> None:
        self.install(_bundle(self.installer_root, "1.0"))
        for failure in ("failed", "restarting"):
            with self.subTest(failure=failure):
                self.host.active = failure
                with self.assertRaises(addons.AddonError):
                    self.install(_bundle(self.installer_root, "2.0"))
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{PATHS.app}/app/__main__.py").read_text(encoding="utf-8"), "VERSION = '1.0'\n")
        self.assertTrue(self.path(UNIT_FILE).exists())

        # A first install that never stays running leaves nothing behind but its data.
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
        with self.assertRaises(addons.AddonError):
            self.install(_bundle(self.installer_root, "1.0"))
        self.assertIsNone(addons.read_marker(ADDON.id, root=self.root))
        self.assertFalse(self.path(UNIT_FILE).exists())

    def test_addons_installed_under_the_earlier_folder_move_with_their_data(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        earlier = addons.addon_paths(ADDON.id, addons.EARLIER_ROOT)

        def install_earlier() -> None:
            # As releases up to 26.11.18.1 left it: the add-on, its data, and a unit running it from the earlier folder.
            self.install(spec)
            self.path(addons.ROOT).rename(self.path(addons.EARLIER_ROOT))
            self.path(UNIT_FILE).write_text(ADDON.render_unit(earlier), encoding="utf-8")
            self.path(f"{earlier.data}/store/identity").write_text("printer key\n", encoding="utf-8")

        def move() -> list[str]:
            return addons.move_earlier_addons(root=self.root, sudo_password=None, run=self.host)

        install_earlier()
        self.assertEqual(addons.installed_addon_ids(root=self.root), [])
        self.assertEqual(move(), [])
        self.assertEqual(addons.read_marker(ADDON.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{PATHS.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), ADDON.render_unit(PATHS))
        self.assertLess(self.host.commands.index(["systemctl", "stop", ADDON.unit]), self.host.commands.index(["systemctl", "start", ADDON.unit]))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        # Already moved: the next install neither rebuilds nor finds anything to move.
        self.assertEqual(addons.update_installed_addons(spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertEqual(self.host.builds(), 1)
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

        # A move cut off after the program moved finishes with the data, and points the unit at both.
        install_earlier()
        self.path(addons.ROOT).mkdir()
        self.path(earlier.code).rename(self.path(PATHS.code))
        self.assertEqual(move(), [])
        self.assertEqual(self.path(f"{PATHS.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), ADDON.render_unit(PATHS))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

        # Installed again under the new folder since: that install keeps running, the earlier program goes, and the
        # earlier data stays until the add-on is removed.
        install_earlier()
        self.path(UNIT_FILE).unlink()
        self.install(spec)
        unit = self.path(UNIT_FILE).read_text(encoding="utf-8")
        self.assertEqual(move(), [])
        self.assertEqual(self.path(UNIT_FILE).read_text(encoding="utf-8"), unit)
        self.assertFalse(self.path(earlier.code).exists())
        self.assertEqual(self.path(f"{earlier.data}/store/identity").read_text(encoding="utf-8"), "printer key\n")
        self.assertTrue(addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host))
        self.assertFalse(self.path(addons.EARLIER_ROOT).exists())
        self.assertFalse(self.path(addons.ROOT).exists())

    def test_installs_made_outside_valve_oil_are_left_alone(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        for foreign in (UNIT_FILE, "/home/qidi/octoeverywhere/install.sh"):
            with self.subTest(foreign=foreign):
                path = self.path(foreign)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("[Unit]\n", encoding="utf-8")
                self.assertEqual(addons.list_addons(spec, root=self.root, run=self.host)[0]["state"], addons.FOREIGN)
                with self.assertRaises(addons.AddonError):
                    self.install(spec)
                with self.assertRaises(addons.AddonError):
                    addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
                self.assertEqual(path.read_text(encoding="utf-8"), "[Unit]\n")
                path.unlink()
        self.assertEqual(self.host.builds(), 0)

    def test_obico_keeps_its_server_and_relinks_without_touching_printer_config(self) -> None:
        spec = _bundle(self.installer_root, "1.0", ids=(OBICO.id,))
        paths = addons.addon_paths(OBICO.id)
        self.install(spec, OBICO.id)
        # The launcher that keeps the plugin out of printer.cfg runs in place of the plugin's own entry point.
        unit = self.path(f"{addons.UNIT_DIR}/{OBICO.unit}").read_text(encoding="utf-8")
        self.assertIn(f"-m vo_obico -c {paths.data}/{addons.OBICO_CONFIG}", unit)
        self.assertEqual(self.path(f"{paths.app}/vo_obico.py").read_bytes(), (addons.PAYLOAD_DIR / "vo_obico.py").read_bytes())
        self.assertTrue(any("--no-build-isolation" in command and command[-1].endswith("pure-1.0.tar.gz") for command in self.host.commands))
        self.assertFalse(self.path("/home/qidi/printer_data/config").exists())

        config = self.path(f"{paths.data}/{addons.OBICO_CONFIG}")
        text = config.read_text(encoding="utf-8")
        self.assertIn(f"url = {addons.OBICO_CLOUD}", text)
        self.assertIn("dest_port = 80", text)
        # A self-hosted server and its link survive updates; the package's Moonraker and log settings are enforced.
        config.write_text("[server]\nurl = http://192.168.1.10:3334\nauth_token = secret\n[logging]\npath = /tmp/x.log\n", encoding="utf-8")
        self.install(_bundle(self.installer_root, "2.0", ids=(OBICO.id,)), OBICO.id)
        text = config.read_text(encoding="utf-8")
        self.assertIn("url = http://192.168.1.10:3334", text)
        self.assertIn("auth_token = secret", text)
        self.assertIn(f"path = {addons.OBICO_LOG}", text)

        def relink(server=None) -> None:
            addons.relink_addon(OBICO.id, server=server, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None)

        for bad in ("ftp://server", "http://server\nauth_token = stolen", "http://server/?next=x"):
            with self.subTest(server=bad):
                commands = len(self.host.commands)
                with self.assertRaises(addons.AddonError):
                    relink(bad)
                self.assertEqual(len(self.host.commands), commands)
        self.assertIn("auth_token = secret", config.read_text(encoding="utf-8"))
        relink("https://obico.example.com/")
        text = config.read_text(encoding="utf-8")
        self.assertIn("url = https://obico.example.com\n", text)
        self.assertNotIn("auth_token", text)
        self.assertIn(["systemctl", "restart", OBICO.unit], self.host.commands)
        with self.assertRaises(addons.AddonError):
            addons.relink_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)

    def test_remote_access_addons_are_installed_one_at_a_time(self) -> None:
        spec = _bundle(self.installer_root, "1.0", ids=(ADDON.id, OBICO.id))
        self.install(spec)
        listed = {entry["id"]: entry for entry in addons.list_addons(spec, root=self.root, run=self.host)}
        self.assertEqual((listed[OBICO.id]["state"], listed[OBICO.id]["blocked_by"]), (addons.NOT_INSTALLED, [ADDON.name]))
        with self.assertRaises(addons.AddonError):
            self.install(spec, OBICO.id)
        self.assertIsNone(addons.read_marker(OBICO.id, root=self.root))
        # An installed add-on still updates, and an Obico installed with its own installer blocks OctoEverywhere too.
        self.install(_bundle(self.installer_root, "2.0", ids=(ADDON.id, OBICO.id)))
        addons.remove_addon(ADDON.id, root=self.root, sudo_password=None, run=self.host)
        foreign = self.path("/home/qidi/moonraker-obico/install.sh")
        foreign.parent.mkdir(parents=True)
        foreign.write_text("", encoding="utf-8")
        with self.assertRaises(addons.AddonError):
            self.install(spec)
        foreign.unlink()
        foreign.parent.rmdir()
        self.install(spec, OBICO.id)
        self.assertEqual(addons.read_marker(OBICO.id, root=self.root)["version"], "1.0")

    def test_a_downloaded_addon_installs_only_the_file_the_manifest_pins(self) -> None:
        def release(version: str) -> tuple[AddonsSpec, bytes]:
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode="w:gz") as tar:
                for name in ("tailscale", "tailscaled"):
                    info = tarfile.TarInfo(f"tailscale_{version}_arm64/{name}")
                    info.size, info.mode = len(version), 0o755
                    tar.addfile(info, io.BytesIO(version.encode("utf-8")))
            source = SystemWheelSpec(
                url=f"https://example.invalid/tailscale_{version}_arm64.tgz",
                archive=f"addons/tailscale/tailscale_{version}_arm64.tgz",
                sha256=hashlib.sha256(data.getvalue()).hexdigest(),
            )
            base = _bundle(self.installer_root, "1.0", ids=(OBICO.id,))
            return AddonsSpec(pip_wheel=base.pip_wheel, catalog=(*base.catalog, AddonSpec(id=TAILSCALE.id, version=version, source=source, wheels=(), download=True))), data.getvalue()

        served: dict[str, bytes] = {}

        def urlopen(request, timeout=None):
            if request.full_url not in served:
                raise OSError("no route to host")
            return io.BytesIO(served[request.full_url])

        def install(spec: AddonsSpec) -> str:
            return addons.install_addon(
                TAILSCALE.id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None, urlopen=urlopen
            )

        paths = addons.addon_paths(TAILSCALE.id)
        spec, data = release("1.0")
        # Another file at the pinned address, or no connection, installs nothing.
        for response in (b"another file", None):
            with self.subTest(response=response):
                served.clear()
                if response is not None:
                    served[spec.catalog[-1].source.url] = response
                with self.assertRaises(addons.AddonError):
                    install(spec)
                self.assertFalse(self.path(paths.code).exists())
                self.assertFalse(self.path(f"{addons.UNIT_DIR}/{TAILSCALE.unit}").exists())

        # It installs beside a remote-access add-on, with no Python environment and nothing read from the bundle.
        self.install(spec, OBICO.id)
        served[spec.catalog[-1].source.url] = data
        self.assertEqual(install(spec), addons.INSTALLED)
        self.assertEqual(self.host.builds(), 1)
        self.assertTrue(os.access(self.path(f"{paths.app}/tailscaled"), os.X_OK))
        self.assertFalse(self.path(paths.env).exists())
        unit = self.path(f"{addons.UNIT_DIR}/{TAILSCALE.unit}").read_text(encoding="utf-8")
        self.assertIn("--tun=userspace-networking", unit)
        self.assertIn("User=qidi", unit)

        # A release whose download fails leaves the installed build running and reports it.
        newer, _ = release("2.0")
        failures = addons.update_installed_addons(
            spec=newer, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None, urlopen=urlopen
        )
        self.assertEqual(len(failures), 1)
        self.assertEqual(addons.read_marker(TAILSCALE.id, root=self.root)["version"], "1.0")
        self.assertEqual(self.path(f"{paths.app}/tailscaled").read_text(encoding="utf-8"), "1.0")

    def test_a_kernel_module_addon_installs_root_owned_modules_only_on_their_kernels(self) -> None:
        program = b"zerotier-one 1.0"
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:xz") as tar:
            for name, content in (("./usr/sbin/zerotier-one", program), ("./etc/init.d/zerotier-one", b"#!/bin/sh\n")):
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(content), 0o755
                tar.addfile(info, io.BytesIO(content))
        package = _deb({"debian-binary": b"2.0\n", "control.tar.xz": b"odd", "data.tar.xz": data.getvalue()})
        module = self.installer_root / "system/tun/tun.ko"
        module.parent.mkdir(parents=True)
        module.write_bytes(b"tun module")
        source = SystemWheelSpec(
            url="https://example.invalid/zerotier-one_1.0_arm64.deb",
            archive="addons/zerotier/zerotier-one_1.0_arm64.deb",
            sha256=hashlib.sha256(package).hexdigest(),
        )
        base = _bundle(self.installer_root, "1.0")
        spec = AddonsSpec(
            pip_wheel=base.pip_wheel,
            catalog=(
                AddonSpec(
                    id=ZEROTIER.id,
                    version="1.0",
                    source=source,
                    wheels=(),
                    download=True,
                    kernel_modules=(SystemKernelModuleSpec(name="tun", archive="system/tun/tun.ko", sha256=hashlib.sha256(b"tun module").hexdigest()),),
                    kernel_release="5.10.160",
                    kernel_versions=("#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025",),
                ),
            ),
        )
        paths = addons.addon_paths(ZEROTIER.id)

        def install() -> str:
            return addons.install_addon(
                ZEROTIER.id, spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host,
                sleep=lambda _: None, urlopen=lambda request, timeout=None: io.BytesIO(package),
            )

        def kernel(version: str) -> None:
            for path, value in ((addons.OSRELEASE, "5.10.160\n"), (addons.KERNEL_VERSION, f"{version}\n")):
                self.path(path).parent.mkdir(parents=True, exist_ok=True)
                self.path(path).write_text(value, encoding="utf-8")

        # Another kernel build, such as one a QIDI update brings, gets nothing.
        kernel("#5 SMP PREEMPT Mon Jan 5 10:00:00 CST 2026")
        with self.assertRaises(addons.AddonError):
            install()
        self.assertFalse(self.path(addons.ROOT).exists())
        self.assertFalse(self.path(addons.SYSTEM_ROOT).exists())

        kernel("#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025")
        self.assertEqual(install(), addons.INSTALLED)
        # Only the package's program is unpacked, and root loads the module from outside the qidi user's directories.
        self.assertEqual(sorted(path.name for path in self.path(paths.app).iterdir()), ["zerotier-one"])
        self.assertEqual(self.path(f"{paths.app}/zerotier-one").read_bytes(), program)
        self.assertEqual(self.path(f"{paths.system}/tun.ko").read_bytes(), b"tun module")
        loader = self.path(f"{paths.system}/{addons.MODULE_LOADER}").read_text(encoding="utf-8")
        self.assertIn("'5.10.160 #4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025')", loader)
        unit = self.path(f"{addons.UNIT_DIR}/{ZEROTIER.unit}").read_text(encoding="utf-8")
        self.assertIn(f"ExecStartPre=+{paths.system}/{addons.MODULE_LOADER}\n", unit)
        self.assertIn("User=qidi\n", unit)

        # A missing module is put back without rebuilding; removal takes the modules too.
        self.path(f"{paths.system}/tun.ko").unlink()
        self.assertEqual(addons.update_installed_addons(spec=spec, installer_root=self.installer_root, root=self.root, sudo_password=None, run=self.host, sleep=lambda _: None), [])
        self.assertTrue(self.path(f"{paths.system}/tun.ko").is_file())
        self.assertTrue(addons.remove_addon(ZEROTIER.id, root=self.root, sudo_password=None, run=self.host))
        self.assertFalse(self.path(paths.system).exists())
        self.assertFalse(self.path(paths.code).exists())

    def test_the_module_loader_tries_an_extra_kernel_build_once_until_the_addon_comes_up(self) -> None:
        normal, extra = "#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025", "#1 SMP PREEMPT Thu Feb 27 14:22:34 CST 2025"
        modules = tuple(SystemKernelModuleSpec(name=name, archive=f"system/{name}.ko", sha256=hashlib.sha256(name.encode()).hexdigest()) for name in ("tun", "veth"))

        def addon(extras: tuple[str, ...]) -> AddonSpec:
            return AddonSpec(
                id=ZEROTIER.id, version="1.0", source=SystemWheelSpec(url="", archive="", sha256=""), wheels=(),
                kernel_modules=modules, kernel_release="5.10.160", kernel_versions=(normal, *extras), extra_kernel_versions=extras,
            )

        paths = addons.addon_paths(ZEROTIER.id)
        system, app = self.path(paths.system), self.path(paths.app)
        bin_dir, proc, log, broken = self.root / "bin", self.root / "proc", self.root / "calls", self.root / "insmod-fails"
        online_after = self.root / "online-after"
        bin_dir.mkdir(parents=True)
        app.mkdir(parents=True)
        stubs = {
            "insmod": f"[ ! -e {broken} ] || exit 1\n",
            # Runs the command at once, as the transient service would.
            "systemd-run": 'while [ "${1#--}" != "$1" ]; do shift; done\n"$@"\nexit 0\n',
            "sync": "", "udevadm": "", "sleep": "",
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(f'#!/bin/sh\necho "{name} $*" >> {log}\n{body}', encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        # zerotier-one -q info: needs the data directory's token; offline for the first checks, then online.
        data = self.path(paths.data)
        data.mkdir(parents=True)
        (data / "authtoken.secret").write_text("secret-token", encoding="utf-8")
        (app / "zerotier-one").write_text(
            f'#!/bin/sh\n[ "$3" = -Tsecret-token ] || exit 1\n'
            f'n=$(($(cat {self.root}/checks 2>/dev/null || echo 0) + 1))\necho $n > {self.root}/checks\n'
            f'[ "$n" -ge "$(cat {online_after})" ] && echo "200 info 0123456789 1.16.2 ONLINE" || echo "200 info 0123456789 1.16.2 OFFLINE"\n',
            encoding="utf-8",
        )
        (app / "zerotier-one").chmod(0o755)
        net = self.root / "sys/class/net"
        net.mkdir(parents=True)

        def local(text: str) -> str:
            text = text.replace("/proc/", f"{proc}/").replace(addons.NET_CLASS, str(net))
            return text.replace(addons.SYSTEM_ROOT, str(self.path(addons.SYSTEM_ROOT))).replace(addons.ROOT, str(self.path(addons.ROOT)))

        def run(command: list[str]) -> tuple[int, list[str], str]:
            log.write_text("", encoding="utf-8")
            result = subprocess.run(command, env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}, capture_output=True, text=True)
            return result.returncode, [call.split()[0] for call in log.read_text(encoding="utf-8").splitlines()], result.stderr

        def booted(boot_id: str) -> None:
            (proc / "sys/kernel/random").mkdir(parents=True, exist_ok=True)
            (proc / "sys/kernel/random/boot_id").write_text(f"{boot_id}\n", encoding="utf-8")

        def boot(spec: AddonSpec, version: str, loaded: str = "", online: int = 1, joined: bool = True) -> tuple[int, list[str], str]:
            (proc / "sys/kernel/osrelease").write_text("5.10.160\n", encoding="utf-8")
            (proc / "sys/kernel/version").write_text(f"{version}\n", encoding="utf-8")
            (proc / "modules").write_text(loaded, encoding="utf-8")
            online_after.write_text(f"{online}\n", encoding="utf-8")
            (self.root / "checks").unlink(missing_ok=True)
            shutil.rmtree(net / "zt0", ignore_errors=True)
            if joined:
                (net / "zt0").mkdir()
            system.mkdir(parents=True, exist_ok=True)
            script = system / addons.MODULE_LOADER
            script.write_text(local(addons.render_module_loader(spec)), encoding="utf-8")
            return run(["/bin/sh", str(script)])

        unit = addons.ZEROTIER.render_unit(paths, tried_once=True)
        (condition,) = (line.removeprefix("ExecCondition=+") for line in unit.splitlines() if line.startswith("ExecCondition="))
        self.assertNotIn("RestartPreventExitStatus", unit)

        def start_allowed() -> tuple[int, str]:
            code, _, stderr = run([local(part) for part in shlex.split(condition)])
            return code, stderr

        attempt = system / addons.LOAD_ATTEMPT
        both = ["insmod", "insmod", "udevadm"]
        loaded = "tun 49152 0 - Live 0x0\nveth 16384 0 - Live 0x0\n"
        booted("first")
        # The other printers' builds load every boot as before and leave nothing behind, with or without extra builds,
        # and the unit's start condition passes.
        for spec in (addon(()), addon((extra,))):
            with self.subTest(extras=spec.extra_kernel_versions):
                for _ in range(2):
                    self.assertEqual(boot(spec, normal)[:2], (0, both))
                self.assertEqual(list(system.iterdir()), [system / addons.MODULE_LOADER])
                self.assertEqual(start_allowed()[0], 0)

        # An extra build is tried once for all its modules, and ZeroTier never coming online leaves the try in place.
        spec = addon((extra,))
        checks = ["sleep"] * addons.LOAD_ATTEMPT_CHECKS
        self.assertEqual(boot(spec, extra, online=10**6)[:2], (0, ["sync", *both[:2], "systemd-run", *checks, "udevadm"]))
        self.assertTrue(attempt.exists())
        with self.subTest("same boot"):
            self.assertEqual(start_allowed()[0], 0)
        with self.subTest("restart in the same boot"):
            self.assertEqual(boot(spec, extra, loaded)[:2], (0, []))
            self.assertEqual(start_allowed()[0], 0)
            self.assertTrue(attempt.exists())
        with self.subTest("next boot"):
            booted("second")
            code, stderr = start_allowed()
            self.assertEqual(code, 1)
            self.assertIn(f"delete {attempt} as root", stderr)

        # Online but with no network joined, so no TUN device in use: the try stays.
        attempt.unlink()
        self.assertEqual(boot(spec, extra, online=1, joined=False)[:2], (0, ["sync", *both[:2], "systemd-run", *checks, "udevadm"]))
        self.assertTrue(attempt.exists())

        # Online with a network: cleared one check after it is first seen.
        attempt.unlink()
        self.assertEqual(boot(spec, extra, online=3)[:2], (0, ["sync", *both[:2], "systemd-run", *["sleep"] * 4, "udevadm"]))
        self.assertFalse(attempt.exists())
        booted("third")
        self.assertEqual(start_allowed()[0], 0)

        # An insmod that fails without crashing anything is not a strike.
        broken.touch()
        self.assertEqual(boot(spec, extra)[:2], (1, ["sync", "insmod"]))
        self.assertFalse(attempt.exists())

    def test_only_an_extra_kernel_build_changes_the_loader_unit_and_build(self) -> None:
        normal, extra = "#4 SMP PREEMPT Wed Sep 3 15:21:57 CST 2025", "#1 SMP PREEMPT Thu Feb 27 14:22:34 CST 2025"
        modules = (SystemKernelModuleSpec(name="tun", archive="system/tun.ko", sha256=hashlib.sha256(b"tun").hexdigest()),)
        plain = AddonSpec(
            id=ZEROTIER.id, version="1.0", source=SystemWheelSpec(url="", archive="", sha256=""), wheels=(),
            kernel_modules=modules, kernel_release="5.10.160", kernel_versions=(normal,),
        )
        with_extra = dataclasses.replace(plain, kernel_versions=(normal, extra), extra_kernel_versions=(extra,))

        def on(version: str) -> tuple[str, str, str]:
            proc = self.path("/proc/sys/kernel")
            proc.mkdir(parents=True, exist_ok=True)
            (proc / "osrelease").write_text("5.10.160\n", encoding="utf-8")
            (proc / "version").write_text(f"{version}\n", encoding="utf-8")
            addon = addons.for_running_kernel(with_extra, root=self.root)
            return (addons.render_module_loader(addon), addons._unit_text(ZEROTIER, addon),
                    addons.build_id(addon, ZEROTIER))

        without_extra = (addons.render_module_loader(plain), addons._unit_text(ZEROTIER, plain), addons.build_id(plain, ZEROTIER))
        self.assertNotIn("ExecCondition=", without_extra[1])
        # Where an extra build isn't running, everything is as without extra builds, so an installed add-on stays current.
        self.assertEqual(on(normal), without_extra)
        loader, unit, build = on(extra)
        self.assertIn(addons.LOAD_ATTEMPT, loader)
        self.assertIn("ExecCondition=", unit)
        self.assertNotEqual(build, without_extra[2])

    def test_files_that_do_not_match_the_manifest_are_refused(self) -> None:
        spec = _bundle(self.installer_root, "1.0")
        (self.installer_root / spec.catalog[0].wheels[0].archive).write_bytes(b"tampered")
        with self.assertRaises(addons.AddonError):
            self.install(spec)
        self.assertFalse(self.path(addons.ROOT).exists())


def _deb(members: dict[str, bytes]) -> bytes:
    """A Debian package: an ar archive of its members."""
    out = io.BytesIO()
    out.write(b"!<arch>\n")
    for name, data in members.items():
        out.write(f"{name + '/':<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode("ascii"))
        out.write(data + (b"\n" if len(data) % 2 else b""))
    return out.getvalue()


class AddonPrinterStateTests(unittest.TestCase):
    """Building an add-on takes the CPU and memory a print or a calibration needs, so addons.sh refuses installs,
    updates, and relinks while either runs; a heater that is on doesn't block. The service's own check is in
    installer/tests/interface/test_addons.py."""

    STATES = (
        ({"print_stats": {"state": "printing"}, "idle_timeout": {"state": "Printing"}}, True),
        ({"print_stats": {"state": "paused"}, "idle_timeout": {"state": "Idle"}}, True),
        # A calibration runs G-code outside a print.
        ({"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Printing"}}, True),
        # Heaters on, nothing running.
        ({"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Ready"}}, False),
        ({"print_stats": {"state": "complete"}, "idle_timeout": {"state": "Idle"}}, False),
    )

    def test_installs_wait_for_prints_and_calibrations_but_not_heaters(self) -> None:
        from installer.runtime import addons_cli

        for status, busy in self.STATES:
            with self.subTest(status=status):
                def urlopen(url, timeout, status=status):
                    return io.BytesIO(json.dumps({"result": {"status": status}}).encode())

                if busy:
                    with self.assertRaises(addons.AddonError):
                        addons_cli._ensure_not_printing("http://moonraker/printer/objects/query?print_stats", urlopen=urlopen)
                else:
                    addons_cli._ensure_not_printing("http://moonraker/printer/objects/query?print_stats", urlopen=urlopen)

    def test_a_job_sudo_refuses_says_which_password_to_enter_over_ssh_or_that_none_would_do(self) -> None:
        from installer.runtime import addons_cli, sudo
        from installer.runtime.cli import resolve_runtime_paths
        from installer.tests.helpers import MOONRAKER_QUERY_URL, REPO_ROOT, build_env

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = build_env(Path(tmp.name), moonraker_url=MOONRAKER_QUERY_URL)
        printer_refused, mks_refused = "Sorry, user qidi may not run sudo.\n", "Sorry, user mks may not run sudo.\n"
        command = f"~/valve-oil/addons.sh remove {ADDON.id}"
        # (what sudo says to the printer user, what it says to mks, and what the job reports)
        cases = (
            ("", None, f"sudo didn't accept the printer's default password. Run {command} over SSH and enter it there."),
            (printer_refused, "", sudo.messages.ADDON_SUDO_SECOND_ACCOUNT_FAILED.format(account="mks", command=command)),
            (printer_refused, mks_refused, sudo.messages.SUDO_SECOND_ACCOUNT_REFUSED.format(account="mks")),
        )
        for printer, mks, expected in cases:
            def run(command, **kwargs):
                said = mks if command[0] == "su" else printer
                return CompletedProcess(command, 1, stdout="", stderr=("Password: " if command[0] == "su" else "") + said)

            with self.subTest(expected=expected), mock.patch.object(sudo, "_through", None), \
                    mock.patch.object(sudo, "pwd", mock.Mock(getpwnam=lambda name: mock.Mock(pw_shell="/bin/bash"))):
                out = io.StringIO()
                self.assertEqual(addons_cli.main(["remove", ADDON.id, "--yes", "--plain"], paths=resolve_runtime_paths(
                    bundle_root=REPO_ROOT, environ=env), stream=out, environ=env, run=run), 1)
                self.assertIn(expected, out.getvalue())



class StoppedForMemoryTests(unittest.TestCase):
    def test_the_update_check_starts_addons_an_install_left_stopped_once_no_print_runs(self) -> None:
        """An install the kernel stops partway, as #837's were, leaves the add-ons it stopped for memory stopped
        (host_memory.py). The update check starts them, but not during a print, which needs the memory and CPU an
        add-on takes to start."""
        from installer.runtime import addons_cli, auto_update, update_check
        from installer.runtime.auto_update import AutoUpdateRunResult
        from installer.runtime.cli import resolve_runtime_paths
        from installer.runtime.valve_oil_status import Blocker
        from installer.tests.helpers import REPO_ROOT

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "root"
        (root / "etc/systemd/system").mkdir(parents=True)
        host = FakeHost(root)
        code = root / PATHS.code.lstrip("/")
        code.mkdir(parents=True)
        (code / addons.MARKER).write_text(json.dumps({"id": ADDON.id}), encoding="utf-8")
        record = root / addons.ROOT.lstrip("/") / addons.STOPPED_FOR_MEMORY
        record.write_text(json.dumps({"stopped": [ADDON.id]}), encoding="utf-8")
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ={"VO_PRINTER_DATA_ROOT": tmp.name})
        reporter = mock.Mock()
        for blockers, started in (((Blocker.of("printing"),), False), ((Blocker.of("heaters_on"),), True)):
            with self.subTest(blockers=blockers), \
                    mock.patch.object(update_check, "installed", return_value=True), \
                    mock.patch.object(update_check, "discover", return_value=mock.Mock(printer_blockers=blockers)), \
                    mock.patch.object(update_check, "publish"), \
                    mock.patch.object(auto_update.update_folder, "restore_for_run"), \
                    mock.patch.object(auto_update, "_installation_requires_reconciliation", return_value=False):
                result = auto_update.run_auto_update_check(
                    paths=paths, reporter=reporter, environ={addons_cli.SYSTEM_ROOT_ENV: str(root)}, run=host,
                    enrolled=False, latest=("a" * 64, "99.1.1.1"))
                self.assertIsInstance(result, AutoUpdateRunResult)
                self.assertEqual(["systemctl", "start", ADDON.unit] in host.commands, started)
                self.assertEqual(record.exists(), not started)

if __name__ == "__main__":
    unittest.main()
