from __future__ import annotations

import io
import json
import runpy
import subprocess
import sys
import unittest

from installer.runtime import login_banner
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.state_file import load_installed_state
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_system_root,
    moonraker_urlopen,
    temp_path,
)

BANNER = runpy.run_path(str(login_banner.HEADER_PAYLOAD))


class LoginHeaderTests(unittest.TestCase):
    """The header PAM prints at every SSH and console login, as root, from the files Valve Oil keeps."""

    def setUp(self):
        self.printer_data = temp_path("login-banner")

    def _write(self, name, value):
        (self.printer_data / name).write_text(value if isinstance(value, str) else json.dumps(value), encoding="utf-8")

    def test_names_the_release_printer_firmware_klipper_and_addresses(self):
        self._write(".vo_status.json", {"release": {"installed": "26.12.06.1"}, "printer": {"id": "smart5", "name": "QIDI Smart 5", "firmware": "smart5-01.01.02.01"}})
        self._write(".vo_klipper_status.json", {"running": "valve_oil"})
        text = "\n".join(BANNER["info_lines"](str(self.printer_data), ip="192.168.1.147"))
        self.assertIn("Valve Oil 26.12.06.1", text)
        # The firmware as QIDI numbers it, without the key prefix Valve Oil records it with.
        self.assertIn("QIDI Smart 5 · firmware 01.01.02.01 · Valve Oil's Klipper", text)
        self.assertIn("http://192.168.1.147/", text)
        self.assertIn("http://192.168.1.147/fluidd/", text)

    def test_unreadable_files_leave_the_figures_out(self):
        # A login must never show a traceback: before the first status write, or with a damaged file, the header
        # still draws the logo and names Valve Oil.
        self._write(".vo_status.json", "{not json")
        self._write(".vo_klipper_status.json", json.dumps(["running"]))
        self.assertEqual(BANNER["info_lines"](str(self.printer_data), ip=None), ["  \033[1mValve Oil\033[0m"])
        result = subprocess.run([sys.executable, "-IS", str(login_banner.HEADER_PAYLOAD)], capture_output=True, text=True, check=False)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("Valve Oil", result.stdout)
        self.assertGreaterEqual(result.stdout.count("\n"), 11)

    def test_logo_fits_an_80_column_terminal(self):
        lines = BANNER["logo_lines"]()
        self.assertEqual(len(lines), 11)
        for line in lines:
            visible = line
            while "\033[" in visible:
                start = visible.index("\033[")
                visible = visible[:start] + visible[visible.index("m", start) + 1:]
            self.assertLessEqual(len(visible), 80)


class LoginHeaderInstallTests(unittest.TestCase):
    def _host_context(self):
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root()
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        env[SYSTEM_ROOT_ENV] = str(root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(boot)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        return paths, load_manifest(REPO_ROOT / "installer/package.yaml"), env, root

    def _install(self, paths, manifest, env, root):
        run_install(paths, manifest, PlainReporter(io.StringIO()), input_stream=io.StringIO("yes\nno\nno\n"),
                    urlopen=moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg"),
                    environ=env, run=fake_host_run(root))

    def _uninstall(self, paths, manifest, env, root, answers):
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        run_uninstall(paths, manifest, compatibility, PlainReporter(io.StringIO()), input_stream=io.StringIO(answers),
                      urlopen=moonraker_urlopen(), environ=env, run=fake_host_run(root))

    def test_install_replaces_qidis_header_and_uninstall_brings_it_back(self):
        paths, manifest, env, root = self._host_context()
        header = root / login_banner.HEADER_FILE.lstrip("/")
        setting = root / login_banner.SETTING_FILE.lstrip("/")
        self._install(paths, manifest, env, root)
        # run-parts runs only executable files.
        self.assertEqual(header.read_text(encoding="utf-8"), login_banner.header_source())
        self.assertEqual(header.stat().st_mode & 0o777, 0o755)
        self.assertIn('MOTD_DISABLE="header"', setting.read_text(encoding="utf-8"))
        # Declining to undo the OS optimizations still takes the banner back: it isn't one of them.
        self._uninstall(paths, manifest, env, root, "yes\nno\n")
        self.assertFalse(header.exists())
        self.assertFalse(setting.exists())

    def test_an_operators_motd_setting_is_kept(self):
        paths, manifest, env, root = self._host_context()
        setting = root / login_banner.SETTING_FILE.lstrip("/")
        setting.parent.mkdir(parents=True, exist_ok=True)
        setting.write_text('MOTD_DISABLE="sysinfo"\n', encoding="utf-8")
        self._install(paths, manifest, env, root)
        self.assertEqual(setting.read_text(encoding="utf-8"), 'MOTD_DISABLE="sysinfo"\n')
        self.assertTrue((root / login_banner.HEADER_FILE.lstrip("/")).exists())
        outcomes = load_installed_state(paths.printer_data_root / manifest.state_file).system_ledger["outcomes"]
        self.assertEqual(outcomes[login_banner.SETTING_OPERATION]["status"], "unsupported")
        self._uninstall(paths, manifest, env, root, "yes\nyes\n")
        self.assertEqual(setting.read_text(encoding="utf-8"), 'MOTD_DISABLE="sysinfo"\n')
        self.assertFalse((root / login_banner.HEADER_FILE.lstrip("/")).exists())


if __name__ == "__main__":
    unittest.main()
