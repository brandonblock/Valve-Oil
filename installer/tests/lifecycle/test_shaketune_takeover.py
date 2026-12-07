"""An install removes a Shake&Tune the operator installed by hand (shaketune_takeover.py), since Valve Oil's own
replaces it on both Klippers: a hand install's link reaches only QIDI's Klipper, and its [shaketune] section halts
Valve Oil's (issue #380). Only upstream's install is removed, its results stay, and Klipper can start after every
step."""
from __future__ import annotations

import io
import os
import shutil
import unittest
from pathlib import Path

from installer.runtime import shaketune_takeover
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.errors import InstallerError
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.tests.helpers import REPO_ROOT, build_env, homing_fixture_bytes, moonraker_urlopen, stock_printer_data

FIRMWARE = "01.01.06.03"
SECTION = """
[shaketune]
# result_folder: ~/printer_data/config/ShakeTune_results
#    Where the results go.
number_of_results_to_keep: 5
keep_raw_data: False
"""
MOONRAKER_SECTION = """
[update_manager Klippain-ShakeTune]
type: git_repo
origin: https://github.com/Frix-x/klippain-shaketune.git
path: ~/klippain_shaketune
virtualenv: ~/klippy-env
requirements: requirements.txt
system_dependencies: system-dependencies.json
primary_branch: main
managed_services: klipper
"""


class ShakeTuneTakeoverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.root = stock_printer_data(self.manifest, FIRMWARE, homing=homing_fixture_bytes(FIRMWARE))
        self.paths = resolve_runtime_paths(
            bundle_root=REPO_ROOT,
            environ=build_env(self.root, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"),
        )
        self.home = self.root.parent
        self.checkout = self.home / "klippain_shaketune"
        self.link = self.paths.managed_klipper_root / "klippy/extras/shaketune"
        moonraker = self.root / "config/moonraker.conf"
        if not moonraker.exists():
            shutil.copy2(REPO_ROOT / "installer/stock/qidi-max4-defaults/firmwares/01.01.06.03/config/moonraker.conf",
                         moonraker)
        self.requests: list[str] = []

    def hand_install(self, *, remote: str = "https://github.com/Frix-x/klippain-shaketune.git") -> None:
        """Upstream's install.sh: the clone, the link into QIDI's Klipper, and Moonraker's update entry; and the
        operator's [shaketune] section and results."""
        package = self.checkout / "shaketune"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("from .shaketune import ShakeTune as ShakeTune\n", encoding="utf-8")
        (package / "shaketune.py").write_text("class ShakeTune: pass\n", encoding="utf-8")
        (self.checkout / ".git").mkdir()
        (self.checkout / ".git/config").write_text(f'[remote "origin"]\n\turl = {remote}\n', encoding="utf-8")
        os.symlink(os.path.relpath(package, self.link.parent), self.link)
        self.append("config/printer.cfg", SECTION)
        self.append("config/moonraker.conf", MOONRAKER_SECTION)
        results = self.root / "config/ShakeTune_results/belts"
        results.mkdir(parents=True)
        (results / "belts_20261201_101010.png").write_bytes(b"png")

    def append(self, relative: str, text: str) -> None:
        path = self.root / relative
        body = path.read_text(encoding="utf-8")
        marker = "#*# <---------------------- SAVE_CONFIG ---------------------->"
        if marker in body:
            body = body.replace(marker, text.lstrip("\n") + "\n" + marker, 1)
        else:
            body += text
        path.write_text(body, encoding="utf-8")

    def install(self) -> str:
        output = io.StringIO()
        base = moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg")

        def urlopen(request, timeout=0):
            self.requests.append(getattr(request, "full_url", str(request)))
            return base(request, timeout=timeout)
        run_install(self.paths, self.manifest, PlainReporter(output), urlopen=urlopen)
        return output.getvalue()

    def test_hand_install_is_removed_and_results_stay(self) -> None:
        self.hand_install()
        output = self.install()
        self.assertFalse(os.path.lexists(self.link))
        self.assertFalse(self.checkout.exists())
        printer_cfg = (self.root / "config/printer.cfg").read_text(encoding="utf-8")
        self.assertNotIn("[shaketune]", printer_cfg)
        self.assertNotIn("number_of_results_to_keep", printer_cfg)
        # Comments stay; Klipper ignores them.
        self.assertIn("#    Where the results go.", printer_cfg)
        moonraker = (self.root / "config/moonraker.conf").read_text(encoding="utf-8")
        self.assertNotIn("Klippain-ShakeTune", moonraker)
        self.assertNotIn("klippain_shaketune", moonraker)
        self.assertIn("[timelapse]", moonraker)
        self.assertTrue((self.root / "config/ShakeTune_results/belts/belts_20261201_101010.png").is_file())
        self.assertTrue(any(url.endswith("/machine/services/restart") for url in self.requests))
        self.assertIn("Removing Shake&Tune installed by hand", output)
        self.assertIn("Removed the [shaketune] section from config/printer.cfg.", output)
        self.assertTrue((self.paths.managed_klipper_root / "klippy/extras/vo_shaketune.py").is_file())
        # Installing again finds nothing to remove.
        self.assertNotIn("Shake&Tune", self.install())

    def test_something_else_at_the_link_is_left_alone(self) -> None:
        cases = {
            "folder": lambda: (self.link.mkdir(), (self.link / "__init__.py").write_text("", encoding="utf-8")),
            "other checkout": lambda: self.hand_install(remote="https://github.com/someone/vibration-tools.git"),
        }
        for name, make in cases.items():
            with self.subTest(name):
                self.setUp()
                make()
                before = (self.root / "config/printer.cfg").read_text(encoding="utf-8")
                output = self.install()
                self.assertTrue(os.path.lexists(self.link))
                self.assertIn("so Valve Oil left it alone", output)
                after = (self.root / "config/printer.cfg").read_text(encoding="utf-8")
                self.assertEqual(after.count("[shaketune]"), before.count("[shaketune]"))
                if name == "other checkout":
                    self.assertTrue(self.checkout.is_dir())
                    self.assertIn("Klippain-ShakeTune", (self.root / "config/moonraker.conf").read_text(encoding="utf-8"))

    def test_config_folder_link_stops_the_install_today(self) -> None:
        # An older hand install linked its macros into the config folder. The install's config backup refuses any
        # link there but KAMP, fluidd.cfg and qidi_filament_config, a separate bug, so such a printer can't install
        # yet and nothing is removed.
        self.hand_install()
        os.symlink(self.checkout / "shaketune", self.root / "config/K-ShakeTune")
        with self.assertRaisesRegex(InstallerError, "symlink"):
            self.install()
        self.assertTrue(os.path.lexists(self.link))
        self.assertTrue(self.checkout.is_dir())

    def test_config_folder_links_and_their_includes_go(self) -> None:
        # The removal itself, once the backup takes links: the link, the [include] that loads it, and the section in
        # an included file.
        self.hand_install()
        os.symlink(self.checkout / "shaketune", self.root / "config/K-ShakeTune")
        (self.root / "config/mine.cfg").write_text("[gcode_macro MINE]\ngcode:\n  M117 hi\n" + SECTION,
                                                   encoding="utf-8")
        self.append("config/printer.cfg", "[include K-ShakeTune/*.cfg]\n[include mine.cfg]\n")
        text = (self.root / "config/printer.cfg").read_text(encoding="utf-8").replace(SECTION.lstrip("\n"), "")
        (self.root / "config/printer.cfg").write_text(text, encoding="utf-8")
        output = io.StringIO()
        shaketune_takeover.remove_hand_install(self.paths, reporter=PlainReporter(output),
                                               urlopen=lambda request, timeout=0: io.BytesIO(b"{}"))
        printer_cfg = (self.root / "config/printer.cfg").read_text(encoding="utf-8")
        self.assertNotIn("K-ShakeTune", printer_cfg)
        self.assertIn("[include mine.cfg]", printer_cfg)
        mine = (self.root / "config/mine.cfg").read_text(encoding="utf-8")
        self.assertNotIn("[shaketune]", mine)
        self.assertIn("[gcode_macro MINE]", mine)
        self.assertFalse(os.path.lexists(self.root / "config/K-ShakeTune"))
        self.assertFalse(self.checkout.exists())


if __name__ == "__main__":
    unittest.main()
