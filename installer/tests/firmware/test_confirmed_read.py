"""A board's flash is read many words at a time, and read again one word at a time before Valve Oil decides that the
board holds a bootloader or image it doesn't know, so a batch that came back wrong can't make a known board look
unknown."""
from __future__ import annotations

import hashlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from scripts import flash_box_firmware as usb_tool
from scripts import flash_thr_firmware as thr_tool
from scripts import klipper_debug_read
from scripts.flash_mcu_firmware import MAINBOARD

BOOT = bytes(range(256)) * 128  # 32 KiB
APP = bytes(index * 7 % 251 for index in range(3000))
WRONG = 0x08000100  # a bootloader word a batch reads wrong


class Board:
    """A board answering debug_read. wrong holds the addresses whose next answer is the word before's."""

    def __init__(self, boot=BOOT, app=APP, wrong=()):
        self.flash = boot + app + b"\xff" * (0x20000 - len(boot) - len(app))
        self.wrong = set(wrong)
        self.batches = []  # the number of reads sent before each wait for answers

    def word(self, address):
        if address in self.wrong:
            self.wrong.discard(address)
            address -= 4
        offset = address - 0x08000000
        return int.from_bytes(self.flash[offset:offset + 4], "little")

    def modules(self, mcu):
        board = self
        constants = {"MCU": mcu, "SERIAL_BAUD": 500000, "CLOCK_FREQ": 72000000}
        parser = SimpleNamespace(get_constants=lambda: constants, get_version_info=lambda: ("vendor", "build"),
                                 create_command=lambda text: text)

        class Loop:
            def register_callback(self, callback):
                self.callback = callback

            def run(self):
                self.callback(0)

            def end(self):
                pass

            def finalize(self):
                pass

        class Reader:
            def __init__(self, loop):
                self.handlers = {}
                self.queued = []
                self.reactor = SimpleNamespace(monotonic=lambda: 0.0, pause=self.pause)

            def pause(self, waketime):
                # The answers to the reads sent so far arrive while the reader waits.
                if self.queued:
                    board.batches.append(len(self.queued))
                    for address in self.queued:
                        self.handlers["debug_result"]({"val": board.word(address)})
                    self.queued = []
                return waketime

            def _start_session(self, port):
                return True

            def get_msgparser(self):
                return parser

            def get_default_command_queue(self):
                return None

            def register_response(self, callback, name):
                self.handlers[name] = callback

            def raw_send(self, command, minclock, reqclock, queue):
                _, order, address = command.split()
                assert order == "order=2", command
                self.queued.append(int(address.split("=")[1]))

            def send_with_response(self, command, response):
                return {"val": 0}

            def send(self, command):
                raise AssertionError("A snapshot sent " + command)

            def disconnect(self):
                pass

        return {"reactor": SimpleNamespace(Reactor=Loop), "serialhdl": SimpleNamespace(SerialReader=Reader),
                "serial": SimpleNamespace(Serial=lambda *args, **kwargs: object())}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class ThrConfirmedReadTests(unittest.TestCase):
    MANIFEST = {"thr": {"size": len(APP), "stock_sha256": "stock", "stock_version": "1", "patched_sha256": "patched",
                        "patched_version": "2"}}

    def snapshot(self, board):
        def admitted_image(data, manifest):
            if data != APP:
                raise ValueError("Unrecognized THR image")
            return "stock"

        with patch.dict(sys.modules, board.modules("stm32f103xe")), \
                patch.object(thr_tool.thr_bootloaders, "ADMITTED_BOOTLOADERS", {sha256(BOOT)}), \
                patch.object(thr_tool, "admitted_image", side_effect=admitted_image):
            boot, app, _, region = thr_tool.application_session(self.MANIFEST)
        return boot, app, region

    def test_a_known_board_is_read_once_in_batches(self):
        board = Board()
        boot, app, _ = self.snapshot(board)
        self.assertEqual((BOOT, APP), (boot, app))
        self.assertEqual({klipper_debug_read.BATCH}, set(board.batches[:-1]))

    def test_a_batch_read_wrong_is_read_again_one_word_at_a_time(self):
        board = Board(wrong={WRONG})
        boot, app, _ = self.snapshot(board)
        self.assertEqual((BOOT, APP), (boot, app))
        self.assertIn(1, board.batches)

    def test_an_unknown_bootloader_is_reported_from_the_slow_read(self):
        other = BOOT[:-1] + b"\x00"
        board = Board(boot=other, wrong={WRONG})
        boot, _, region = self.snapshot(board)
        self.assertEqual(other, boot)
        self.assertEqual(0x18000, len(region))
        self.assertEqual(1, board.batches[-1])


class UsbBoardConfirmedReadTests(unittest.TestCase):
    def snapshot(self, board, *, application=True):
        with patch.dict(sys.modules, board.modules(MAINBOARD.mcu)), \
                patch.object(usb_tool, "admitted_bootloader",
                             side_effect=lambda data, manifest: sha256(data) if data == BOOT else None), \
                patch.object(usb_tool, "application_sizes", return_value=[len(APP)]), \
                patch.object(usb_tool, "image_identity",
                             side_effect=lambda data, manifest: "stock" if data == APP else None):
            boot, region, _ = usb_tool.application_session("/dev/null", {}, application=application, board=MAINBOARD)
        return boot, region

    def test_a_known_board_is_read_once_in_batches(self):
        board = Board()
        boot, region = self.snapshot(board)
        self.assertEqual(BOOT, boot)
        self.assertEqual(APP, region[:len(APP)])
        self.assertNotIn(1, board.batches)

    def test_a_batch_read_wrong_is_read_again_one_word_at_a_time(self):
        board = Board(wrong={WRONG + 0x8000})
        boot, region = self.snapshot(board)
        self.assertEqual(BOOT, boot)
        self.assertEqual(APP, region[:len(APP)])
        self.assertIn(1, board.batches)

    def test_a_bootloader_only_read_is_confirmed_too(self):
        board = Board(wrong={WRONG})
        boot, region = self.snapshot(board, application=False)
        self.assertEqual((BOOT, b""), (boot, region))
        self.assertIn(1, board.batches)


if __name__ == "__main__":
    unittest.main()
