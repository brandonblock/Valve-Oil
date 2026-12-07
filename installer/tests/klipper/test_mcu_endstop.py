"""Valve Oil's Klipper sends QIDI's `endstop_sync_reset` only to a mainboard whose firmware has the command.

QIDI's mainboard firmware 02.01.01.12 added it, and QIDI's Klipper 01.01.07.01 looks it up when it configures an
endstop and sends it before each homing move. The Max 4's stock 02.01.01.11 and the Q2's 02.01.01.09 don't have it,
and a command lookup that fails stops Klipper as it connects to the board."""
from __future__ import annotations

import json
import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source

KLIPPY = REPO_ROOT / "klipper" / "klippy"
msgproto = load_source("vo_test_klippy_msgproto", KLIPPY / "msgproto.py")
mcu = load_source("vo_test_klippy_mcu", KLIPPY / "mcu.py", stand_ins={
    "msgproto": msgproto,
    **{name: types.ModuleType(name) for name in ("serialhdl", "pins", "chelper", "clocksync")},
})

SYNC_RESET = "endstop_sync_reset oid=%c"
ENDSTOP_COMMANDS = {
    "config_endstop oid=%c pin=%c pull_up=%c": 40,
    "endstop_home oid=%c clock=%u sample_ticks=%u sample_count=%c rest_ticks=%u pin_value=%c trsync_oid=%c"
    " trigger_reason=%c": 41,
    "endstop_query_state oid=%c": 42,
}


class Serial:
    """The board's link, with the board's data dictionary."""

    def __init__(self, commands):
        self.msgparser = msgproto.MessageParser()
        identify = {"commands": commands, "responses": {}, "config": {}, "version": "test"}
        self.msgparser.process_identify(json.dumps(identify).encode(), decompress=False)
        self.sent = []

    def get_msgparser(self):
        return self.msgparser

    def get_default_command_queue(self):
        return None

    def raw_send(self, cmd, minclock, reqclock, cmd_queue):
        self.sent.append(cmd)


class Board:
    """Klipper's MCU, with its own command lookups over the board's data dictionary."""

    lookup_command = mcu.MCU.lookup_command
    try_lookup_command = mcu.MCU.try_lookup_command

    def __init__(self, name, commands):
        self.name = name
        self._serial = Serial(commands)
        self._conn_helper = types.SimpleNamespace(get_serial=lambda: self._serial, get_mcu=lambda: self)
        self.config_callbacks = []
        self.oids = 0

    def get_name(self):
        return self.name

    def get_printer(self):
        return types.SimpleNamespace(command_error=Exception)

    def is_fileoutput(self):
        return False

    def create_oid(self):
        self.oids += 1
        return self.oids - 1

    def register_config_callback(self, callback):
        self.config_callbacks.append(callback)

    def add_config_cmd(self, cmd, is_init=False, on_restart=False):
        pass

    def lookup_query_command(self, msgformat, respformat, oid=None, cq=None, is_async=False):
        return None

    def connect(self):
        for callback in self.config_callbacks:
            callback()


class Dispatch:
    def __init__(self, board):
        pass

    def get_command_queue(self):
        return None


mcu.TriggerDispatch = Dispatch


def endstop(board):
    endstop = mcu.MCU_endstop(board, {"pin": "PA1", "pullup": 0, "invert": 0})
    board.connect()
    return endstop


class EndstopSyncResetTest(unittest.TestCase):
    def test_a_mainboard_with_the_command_gets_it(self) -> None:
        board = Board("mcu", {**ENDSTOP_COMMANDS, SYNC_RESET: 43})
        mainboard_endstop = endstop(board)
        mainboard_endstop.endstop_sync_reset()
        oid = mainboard_endstop._oid
        self.assertEqual(board._serial.sent, [board._serial.msgparser.lookup_command(SYNC_RESET).encode([oid])])

    def test_a_mainboard_without_the_command_connects_and_is_sent_nothing(self) -> None:
        board = Board("mcu", ENDSTOP_COMMANDS)
        endstop(board).endstop_sync_reset()
        self.assertEqual(board._serial.sent, [])


if __name__ == "__main__":
    unittest.main()
