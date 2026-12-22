"""How much application flash a board snapshot reads: an image no manifest admits, such as another printer's, can be
longer than every admitted one, and is read to the end of the region."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from scripts import flash_box_firmware as usb_tool
from scripts import flash_thr_firmware as thr_tool
from scripts.flash_mcu_firmware import MAINBOARD

BASE = 0x08008000
REGION = 0x18000


class Flash:
    """A board's application flash that records each range read from it."""

    def __init__(self, content: bytes):
        self.content = content + b"\xff" * (REGION - len(content))
        self.reads = []

    def block(self, start, end):
        self.reads.append((start - BASE, end - BASE))
        return self.content[start - BASE:end - BASE]


class UsbBoardRegionTests(unittest.TestCase):
    ADMITTED = bytes(range(256)) * 10  # 2560 bytes

    def read(self, content: bytes, *, supported=True):
        flash = Flash(content)
        admitted = self.ADMITTED
        with patch.object(usb_tool, "application_sizes", return_value=[len(admitted)]), \
                patch.object(usb_tool, "image_identity",
                             side_effect=lambda data, manifest: "stock" if data == admitted else None):
            region = usb_tool.read_application_region(flash.block, {}, MAINBOARD, supported=supported)
        return region, flash.reads

    def test_an_admitted_image_is_read_with_its_padding_only(self):
        region, reads = self.read(self.ADMITTED)
        self.assertEqual([(0, 4096)], reads)
        self.assertEqual(self.ADMITTED, region[:len(self.ADMITTED)])

    def test_an_image_no_manifest_admits_is_read_to_the_end_of_the_region(self):
        longer = b"\x5a" * 5000  # longer than the admitted image's read
        region, reads = self.read(longer)
        self.assertEqual([(0, 4096), (4096, REGION)], reads)
        self.assertEqual(REGION, len(region))
        self.assertEqual(longer, region[:len(longer)])

    def test_an_unadmitted_bootloader_reads_the_whole_region_at_once(self):
        region, reads = self.read(self.ADMITTED, supported=False)
        self.assertEqual([(0, REGION)], reads)
        self.assertEqual(REGION, len(region))


class ThrRegionTests(unittest.TestCase):
    ADMITTED = b"\x11" * 3000
    MANIFEST = {"thr": {"size": len(ADMITTED), "stock_sha256": "stock", "stock_version": "1", "patched_sha256": "patched",
                        "patched_version": "2"}}

    def read(self, content: bytes, *, supported=True):
        flash = Flash(content)

        def admitted_image(data, manifest):
            if data != self.ADMITTED:
                raise ValueError("Unrecognized THR image")
            return "stock"

        with patch.object(thr_tool, "admitted_image", side_effect=admitted_image):
            region = thr_tool.read_application_region(flash.block, self.MANIFEST, supported=supported)
        return region, flash.reads

    def test_an_admitted_image_is_read_at_its_own_size(self):
        region, reads = self.read(self.ADMITTED)
        self.assertEqual([(0, 3000)], reads)
        self.assertEqual(self.ADMITTED, region)

    def test_an_image_no_manifest_admits_is_read_to_the_end_of_the_region(self):
        longer = b"\x22" * 4000
        region, reads = self.read(longer)
        self.assertEqual([(0, 3000), (3000, REGION)], reads)
        self.assertEqual(longer, region[:len(longer)])

    def test_an_unadmitted_bootloader_reads_the_whole_region_at_once(self):
        _, reads = self.read(self.ADMITTED, supported=False)
        self.assertEqual([(0, REGION)], reads)


if __name__ == "__main__":
    unittest.main()
