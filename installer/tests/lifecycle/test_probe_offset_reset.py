"""The probe Z offset back at QIDI's value, once per printer, with a notice only for printers whose offset changed.

Valve Oil UI's Tune once offered PROBE_CALIBRATE, so some printers carry a probe offset other than QIDI's, in
printer.cfg's [probe_air] or in its SAVE_CONFIG block. Resetting it moves the nozzle on every print, so the operator
must be told, and only then: a printer whose offset is QIDI's, wherever it is written, gets no notice.
"""
from __future__ import annotations

import io
import json
import unittest

from installer.runtime import klipper_cfg, probe_offset_reset
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.tests.helpers import (REPO_ROOT, build_env, homing_smart5_fixture_bytes, homing_sync_reset_fixture_bytes,
                                     moonraker_urlopen, stock_printer_data)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
HEADER = klipper_cfg.AUTOSAVE_HEADER + "\n#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n#*#\n"


def stock_configs():
    """Every supported firmware's stock printer.cfg, with its stock probe offset."""
    for printer in MANIFEST.printers:
        for firmware in printer.firmware:
            text = (REPO_ROOT / "installer" / printer.stock_snapshot(firmware) / "config/printer.cfg").read_text()
            yield firmware, text, probe_offset_reset.stock_offset(text)


def with_block(text: str, *sections: str) -> str:
    return text.rstrip("\n") + "\n\n" + HEADER + "".join(sections)


def comment_out_body(text: str) -> str:
    """What Klipper's SAVE_CONFIG does to the section's line when it saves the option in the block."""
    line = klipper_cfg.resolve_unique_option(text, "probe_air", "z_offset").line
    return text.replace(line, "#" + line, 1)


def used_offset(text: str) -> float:
    return float(klipper_cfg.option_value(text, "probe_air", "z_offset"))


class PlanTests(unittest.TestCase):
    def test_every_supported_firmware_has_a_stock_probe_offset(self) -> None:
        for firmware, _, stock in stock_configs():
            with self.subTest(firmware=firmware):
                self.assertIsNotNone(stock)

    def test_stock_offset_is_left_alone(self) -> None:
        for firmware, text, stock in stock_configs():
            with self.subTest(firmware=firmware):
                self.assertEqual(probe_offset_reset.plan(text, stock), (text, None))

    def test_changed_offset_in_the_section_is_reset_with_a_notice(self) -> None:
        for firmware, text, stock in stock_configs():
            with self.subTest(firmware=firmware):
                changed = klipper_cfg.set_option_value(text, "probe_air", "z_offset", "-0.12")
                new, reset = probe_offset_reset.plan(changed, stock)
                self.assertEqual(used_offset(new), float(stock))
                self.assertEqual(reset, probe_offset_reset.Reset(old=-0.12, stock=float(stock)))

    def test_changed_offset_saved_by_save_config_is_reset_with_a_notice(self) -> None:
        for firmware, text, stock in stock_configs():
            with self.subTest(firmware=firmware):
                saved = with_block(comment_out_body(text), "#*# [probe_air]\n#*# z_offset = -0.120\n#*#\n",
                                   "#*# [bed_mesh default]\n#*# version = 1\n")
                new, reset = probe_offset_reset.plan(saved, stock)
                self.assertEqual(reset, probe_offset_reset.Reset(old=-0.12, stock=float(stock)))
                self.assertEqual(used_offset(new), float(stock))
                self.assertNotIn("probe_air", new[new.index(klipper_cfg.AUTOSAVE_HEADER):])
                self.assertIn("#*# [bed_mesh default]\n#*# version = 1\n", new)

    def test_stock_offset_saved_by_save_config_moves_back_without_a_notice(self) -> None:
        """The section's line commented out and the stock value in the block: Klipper already printed with QIDI's
        value, so nothing the operator sees changes."""
        for firmware, text, stock in stock_configs():
            with self.subTest(firmware=firmware):
                saved = with_block(comment_out_body(text), "#*# [probe_air]\n#*# z_offset = %.3f\n" % float(stock))
                new, reset = probe_offset_reset.plan(saved, stock)
                self.assertIsNone(reset)
                self.assertEqual(used_offset(new), float(stock))
                self.assertNotIn("probe_air", new[new.index(klipper_cfg.AUTOSAVE_HEADER):])

    def test_block_copy_klipper_ignored_goes_without_a_notice(self) -> None:
        """Klipper uses the section's option over the block's, so a changed block copy never reached a print."""
        for firmware, text, stock in stock_configs():
            with self.subTest(firmware=firmware):
                saved = with_block(text, "#*# [probe_air]\n#*# z_offset = -0.300\n")
                new, reset = probe_offset_reset.plan(saved, stock)
                self.assertIsNone(reset)
                self.assertEqual(used_offset(new), float(stock))
                self.assertNotIn("probe_air", new[new.index(klipper_cfg.AUTOSAVE_HEADER):])


class InstallTests(unittest.TestCase):
    def install(self, root) -> str:
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=build_env(
            root, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"))
        out = io.StringIO()
        run_install(paths, MANIFEST, PlainReporter(out),
                    urlopen=moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg"))
        return out.getvalue()

    def printer_data(self, firmware: str, printer_id: str):
        homing = homing_smart5_fixture_bytes() if printer_id == "smart5" else homing_sync_reset_fixture_bytes()
        return stock_printer_data(MANIFEST, firmware, homing=homing)

    def test_install_resets_a_changed_offset_once_and_records_it(self) -> None:
        firmware, printer_id = "01.01.07.02", "max4"
        root = self.printer_data(firmware, printer_id)
        cfg = root / "config/printer.cfg"
        cfg.write_text(klipper_cfg.set_option_value(cfg.read_text(), "probe_air", "z_offset", "-0.12"))
        log = self.install(root)
        self.assertEqual(used_offset(cfg.read_text()), -0.05)
        notice = json.loads((root / probe_offset_reset.NOTICE_FILE).read_text())
        self.assertEqual(notice, {"schema_version": 1, "reset": True, "from": -0.12, "to": -0.05, "acknowledged": False})
        self.assertIn("0.070 mm closer to the bed", log)
        # A later install leaves the operator's offset alone, even one set again afterwards.
        cfg.write_text(klipper_cfg.set_option_value(cfg.read_text(), "probe_air", "z_offset", "-0.2"))
        self.install(root)
        self.assertEqual(used_offset(cfg.read_text()), -0.2)
        self.assertEqual(json.loads((root / probe_offset_reset.NOTICE_FILE).read_text())["from"], -0.12)

    def test_install_on_a_stock_offset_records_the_check_without_a_notice(self) -> None:
        root = self.printer_data("01.01.02.02", "plus5")
        before = (root / "config/printer.cfg").read_text()
        log = self.install(root)
        self.assertEqual(used_offset((root / "config/printer.cfg").read_text()), used_offset(before))
        self.assertEqual(json.loads((root / probe_offset_reset.NOTICE_FILE).read_text()),
                         {"schema_version": 1, "reset": False})
        self.assertNotIn("probe's Z offset", log)


if __name__ == "__main__":
    unittest.main()
