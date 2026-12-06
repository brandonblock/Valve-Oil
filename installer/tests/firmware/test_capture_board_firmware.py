from __future__ import annotations

import io
import json
import tarfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from installer.tests.helpers import temp_path
from scripts import capture_board_firmware as capture

BOX_CFG = """[mcu mcu_box1]
serial: /dev/serial/by-id/usb-Klipper_stm32f401xc_box1-if00

[mcu mcu_box2]
serial: /dev/serial/by-id/usb-Klipper_stm32f401xc_box2-if00
"""


class CaptureBoardFirmwareTests(unittest.TestCase):
    def run_capture(self, home: Path, *, unread: str | None = None):
        calls = []

        def read_session(paths, reporter, boards, **kwargs):
            calls.append([(name, kind, box.name if box else None) for name, kind, box in boards])
            reads = {}
            for name, kind, _ in boards:
                root = paths.printer_data_root / {"thr": ".vo_thr_firmware_backups", "mcu":
                                                  ".vo_mainboard_firmware_backups"}.get(kind, ".vo_box_firmware_backups")
                session = root / f"{name}-new" / "before"
                session.mkdir(parents=True)
                (session / "bootloader.bin").write_bytes(b"\x00" * 16)
                report = {"bootloader_sha256": "ab" * 32, "version": "1", "serial": "not shareable"}
                (session / "report.json").write_text(json.dumps(report))
                reads[name] = ((None, None, f"{name} could not be read") if name == unread
                               else (session / "report.json", report, None))
            return reads

        with patch.object(capture.Path, "home", return_value=home), \
                patch.object(capture.board_firmware, "read_session", read_session), \
                patch.object(capture, "klipper_reported", return_value={"mcu": {"mcu_version": "1"}}), \
                patch.object(capture.board_firmware, "usb_path_for_serial", return_value=None), \
                redirect_stdout(io.StringIO()) as output:
            status = capture.main()
        return status, calls, output.getvalue()

    def make_home(self, root: Path) -> Path:
        config = root / "printer_data/config"
        config.mkdir(parents=True)
        (config / "box.cfg").write_text(BOX_CFG)
        old = root / "printer_data/.vo_thr_firmware_backups/thr-old"
        old.mkdir(parents=True)
        (old / "bootloader.bin").write_bytes(b"old")
        return root

    def test_reads_every_board_and_keeps_binaries_out_of_the_shareable_report(self):
        home = self.make_home(temp_path("vo-capture-"))
        status, calls, output = self.run_capture(home)
        self.assertEqual(0, status)
        self.assertEqual([[("thr", "thr", None), ("mcu", "mcu", None), ("box1", "box", "mcu_box1"),
                           ("box2", "box", "mcu_box2")]], calls)
        self.assertIn("No board firmware was changed.", output)
        (shareable,) = home.glob("board-firmware-*.json")
        summary = json.loads(shareable.read_text())
        self.assertEqual({"thr", "mcu", "box1", "box2"}, set(summary["boards"]))
        self.assertNotIn("serial", summary["boards"]["thr"])
        self.assertEqual({"mcu": {"mcu_version": "1"}}, summary["klipper_reported"])
        (private,) = home.glob("board-firmware-*.tar.gz")
        self.assertEqual(0o600, private.stat().st_mode & 0o777)
        with tarfile.open(private) as archive:
            names = archive.getnames()
        self.assertIn(".vo_thr_firmware_backups/thr-new/before/bootloader.bin", names)
        self.assertIn(".vo_box_firmware_backups/box2-new/before/bootloader.bin", names)
        self.assertFalse([name for name in names if "thr-old" in name])

    def test_a_board_that_could_not_be_read_fails_the_run(self):
        home = self.make_home(temp_path("vo-capture-"))
        status, _, output = self.run_capture(home, unread="mcu")
        self.assertEqual(1, status)
        self.assertIn("mcu: mcu could not be read", output)
        (shareable,) = home.glob("board-firmware-*.json")
        self.assertEqual({"problem": "mcu could not be read"}, json.loads(shareable.read_text())["boards"]["mcu"])


if __name__ == "__main__":
    unittest.main()
