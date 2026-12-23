from __future__ import annotations

import contextlib
import functools
import json
import operator
import random
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock
from pathlib import Path

from installer.tests.klipper_fakes import EXTRAS_ROOT, CommandError, load_extra

# box_rfid imports its filament catalog from beside itself, as it does under Klipper, and vo_box_spool_roll's
# box_busy, which these tests answer from the printer's box_busy.
sys.path.insert(0, str(EXTRAS_ROOT))
_spool_roll = types.ModuleType("box_spool_roll")
_spool_roll.box_busy = lambda printer, eventtime: printer.box_busy
try:
    box_rfid = load_extra("box_rfid", stand_ins={"box_spool_roll": _spool_roll})
finally:
    sys.path.remove(str(EXTRAS_ROOT))

# Real tags read through a Max 4 Box (first 9 bytes, the UID, replaced): pages 0..44.
ANYCUBIC = bytes.fromhex(
    "04a1b2c3d4e5f60708480000e11012007b0065004148485342522d3130360000"
    "00000000000000004143000000000000000000000000000000000000504c4120"
    "48696768205370656564000000000000ff0006e1000000000000000032009600"
    "be00d20096002c01d200e6002c015802e600040137004100af004a01e8030000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "000000bd04000004470000000000000000000000"
)
ELEGOO = bytes.fromhex(
    "04a1b2c3d4e5f60708480000e11012000103a00c34030fd1010b5502656c6567"
    "6f6f2e636f6dfe00000000000000000000000000000000000000000000000000"
    "36eeeeeeee0000000080766500000000ff0000ff00be00e60000000000af03e8"
    "0036c80000000000000000000000000000000000000000000000000000000000"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "000000bd040000ff000500000000000000000000"
)
QIDI_BLOCK = bytes.fromhex("41001100ff000000000000000000000a")
# A QIDI spool's own tag: QIDI's original layout (ABS, color 1, maker QIDI), sector 1 keyed D3F7D3F7D3F7.
QIDI_SPOOL = dict(key=bytes.fromhex("d3f7d3f7d3f7"), block4=bytes.fromhex("0b0101").ljust(16, b"\0"))
# Block 4 of a field tag written by the "My Filaments" app (2026-11-23 report): QIDI's layout padded with 0xFF.
QIDI_SPOOL_FF = bytes.fromhex("12030100ffffffffffffffffffffffff")
# A Creality Hyper PLA tag (orange), UID c0ffee42: sector 1's key and blocks 4-6 as OpenSSL computes them
# with Creality's two AES keys (the record is AB124 0276 A2 101001 0FF6600 0330 000001 and 14 zeros).
CREALITY_KEY = bytes.fromhex("019c0258bc0b")
CREALITY_BLOCKS = bytes.fromhex("57f25b78076d4c1797b1be35ca26954029b16ee6fe72f9f0b00ebfac8fc87c08"
                                "fac8f07509292df943d4cdf64cba06a1")
# TigerTag's own example (Rosa3D red PLA, Basic), pages 4-23 after a blank NTAG's first four pages. The
# example's brand reads 0x4E19, but Rosa3D's ID is 19961, 0x4DF9.
TIGERTAG = (bytes.fromhex("04a1b2c3d4e5f60708480000e1101200")
            + bytes.fromhex("5bf59264" "ffffffff" "954b6800" "8e384df9" "ff0000ff" "0003e815" "00c300e6"
                            "32053c3c" "2f7a0a5c" "00000000" "00000000" "00e60000") + b"Starter Red".ljust(28, b"\0"))


def opentag3d(brand, material, modifier, colors):
    """An NTAG215 holding an OpenTag3D NDEF record (spec 2.004 memory map)."""
    payload = bytearray(0x60)
    payload[0:2] = (2004).to_bytes(2, "big")
    payload[0x02:0x02 + len(material)] = material.encode()
    payload[0x07:0x07 + len(modifier)] = modifier.encode()
    payload[0x0C:0x0C + len(brand)] = brand.encode()
    for i, color in enumerate(colors):
        payload[0x3C + 4 * i:0x40 + 4 * i] = bytes.fromhex(color) + b"\xff"
    mime = b"application/opentag3d"
    record = bytes([0xD2, len(mime), len(payload)]) + mime + bytes(payload)
    return (bytes.fromhex("04a1b2c3d4e5f60708480000e1103e00" "0103a00c34")
            + bytes([0x03, len(record)]) + record + b"\xfe")


# A new NTAG213: capability container, lock control and empty NDEF TLVs, AUTH0 = 0xff.
BLANK_NTAG = (bytes.fromhex("04a1b2c3d4e5f60708480000e1101200" "0103a00c340300fe").ljust(164, b"\0")
              + bytes.fromhex("040000ff00000000"))
# Bambu Lab PLA Silk Multi-Color data blocks (layout from the Bambu Lab RFID Tag Guide).
BAMBU_BLOCKS = {
    1: b"A05-M1\0\0GFA05\0\0\0", 2: b"PLA".ljust(16, b"\0"), 4: b"PLA Silk".ljust(16, b"\0"),
    5: bytes.fromhex("ec008cfffa0000000000e03f00000000"), 6: bytes.fromhex("3700080001002d00dc00dc0000000000"),
    9: bytes.fromhex("d7ac3b89a16b47c4b061728044e1f2d5"), 16: bytes.fromhex("02000200ff0a4dff0000000000000000"),
}
# Snapmaker PLA SnapSpeed data blocks (layout from DnG-Crafts/U1-RFID, "U1 Tag Protocol"): block 1 the vendor, block 4
# the protocol version 1, PLA, SnapSpeed, tray 0, one color, and its alpha, block 5 the colors, three bytes each.
SNAPMAKER_BLOCKS = {
    1: b"Snapmaker".ljust(16, b"\0"), 4: bytes.fromhex("01000100030000000100").ljust(16, b"\0"),
    5: bytes.fromhex("1a2b3c").ljust(16, b"\0"),
    9: bytes.fromhex("37000600e600be000100410041004100"),  # drying, nozzle, and bed temperatures
}
# Snapmaker's key A for sectors 0, 1, and 15 of UID c0ffee42, as OpenSSL's HMAC computes the two HKDF steps.
SNAPMAKER_KEYS = ("267c6ee8eb5d", "ef4949fdfa0b", "f6a8b07e5e33")


def openspool(**fields):
    """An OpenSpool NDEF message from page 4, as SpoolPainter writes it: one application/json record."""
    payload, mime = json.dumps(fields).encode(), b"application/json"
    if len(payload) < 256:
        record = bytes([0xD2, len(mime), len(payload)]) + mime + payload
    else:
        record = bytes([0xC2, len(mime)]) + len(payload).to_bytes(4, "big") + mime + payload
    length = bytes([len(record)]) if len(record) < 255 else b"\xff" + len(record).to_bytes(2, "big")
    return b"\x03" + length + record + b"\xfe"


# SpoolPainter's basic OpenSpool record, the seven fields of the base spec (openspool.io): 147 bytes with its TLV.
OPENSPOOL_BASIC = openspool(protocol="openspool", version="1.0", type="PLA", color_hex="FFAABB", brand="Generic",
                            min_temp="220", max_temp="240")


def ntag215(user=bytes.fromhex("0300fe00")):
    """An NTAG215, pages 0-134: a capability container for 496 bytes, USER from page 4, AUTH0 = 0xff."""
    memory = bytearray(540)
    memory[0:16] = bytes.fromhex("04a1b2c3d4e5f60708480000e1103e00")
    memory[16:16 + len(user)] = user
    memory[0x83 * 4:0x84 * 4] = bytes.fromhex("040000ff")
    return bytes(memory)


class Tag:
    def __init__(self, kind, memory=b"", key=b"\xff" * 6, block4=bytes(16), blocks=None, bambu=False, snapmaker=False,
                 uid=None):
        self.kind, self.key = kind, key
        self.uid = uid or (bytes.fromhex("04a1b2c3d4e5f6") if kind == "ntag" else bytes.fromhex("c0ffee42"))
        self.memory = bytearray(memory.ljust(180, b"\0"))  # an NTAG213's 45 pages, or an NTAG215's 135
        self.blocks = {4: bytearray(block4), **(blocks or {})}
        if bambu:
            self.sector_keys = box_rfid.bambu_keys(self.uid)
        elif snapmaker:
            self.sector_keys = box_rfid.snapmaker_keys(self.uid)
        else:
            self.sector_keys = [key] * 16


class Reader:
    """fm17550_select and fm17550_transceive answered from a tag model."""

    def __init__(self, tag=None):
        self.tag, self.crypto, self.halted, self.log, self.lost_after = tag, False, False, [], None
        self.pending, self.at = None, None  # at: the tag at the reader now, when a test moves tags

    def select(self, args):
        if self.at is not None:
            self.tag = self.at()
        self.crypto = self.halted = False
        self.pending = None
        tag = self.tag
        if tag is None:
            return {"status": 0, "data": bytes(20)}
        if len(tag.uid) == 4:
            part = tag.uid + bytes([tag.uid[0] ^ tag.uid[1] ^ tag.uid[2] ^ tag.uid[3]])
            return {"status": 1, "data": b"\x04\x00" + part + bytes(10) + b"\x08\x00\x00"}
        one, two = b"\x88" + tag.uid[:3], tag.uid[3:]
        bcc = lambda p: bytes([p[0] ^ p[1] ^ p[2] ^ p[3]])
        # Each cascade level's SAK follows: 0x04 says another level comes, and the last is the tag's own.
        sak = b"\x08" if tag.kind == "classic" else b"\x00"
        return {"status": 1, "data": b"\x44\x00" + one + bcc(one) + two + bcc(two) + bytes(5) + b"\x04" + sak + b"\x00"}

    def transceive(self, args):
        command, frame = args[1][0], bytes(args[1][2:])
        self.log.append(frame)
        tag = self.tag

        def reply(data=b"", ok=True, bits=None):
            bits = len(data) * 8 if bits is None else bits
            return {"status": 1 if ok else 0,
                    "data": bytes([0 if ok else 0x20, 0x08 if self.crypto else 0, bits & 0xFF, bits >> 8]) + data}

        if self.halted or self.lost_after is not None and len(self.log) > self.lost_after:
            return reply(ok=False)
        if command == 0x0E:
            # A refused login leaves the tag silent until it is selected again. The frame names the last cascade
            # level's four UID bytes, which is all of a four-byte UID.
            self.crypto = (tag.kind == "classic" and frame[2:8] == tag.sector_keys[frame[1] // 4]
                           and frame[8:12] == tag.uid[-4:])
            self.halted = not self.crypto
            return reply(ok=self.crypto)
        ack = {"status": 1, "data": bytes([0, 0x08 if self.crypto else 0, 4, 0, 0x0A])}
        if self.crypto and self.pending is not None:
            tag.blocks[self.pending], self.pending = bytearray(frame), None
            return ack
        if self.crypto and frame[0] == 0xA0:
            self.pending = frame[1]
            return ack
        if tag.kind == "ntag":
            size = len(tag.memory)
            if frame[0] in (0xA2, 0x30) and frame[1] * 4 >= size:
                return reply(ok=False)  # past the last page: a NAK
            if frame[0] == 0xA2:
                tag.memory[frame[1] * 4:frame[1] * 4 + 4] = frame[2:6]
                return ack
            if frame == b"\x60":
                return reply(bytes.fromhex("0053040201000f03" if size == 180 else "0053040201001103"))
            if frame[0] == 0x30:
                start = frame[1] * 4
                return reply(bytes(tag.memory[(start + i) % size] for i in range(16)))
        elif self.crypto and frame[0] == 0x30:
            return reply(bytes(tag.blocks.get(frame[1], bytes(16))))
        return reply(ok=False)


class Query:
    def __init__(self, handler):
        self.handler = handler

    def send(self, args):
        return self.handler(args)


class Mcu:
    def __init__(self, reader, firmware="02.03.01.21-valve-oil.1"):
        self.reader, self.firmware = reader, firmware

    def lookup_query_command(self, msg, response, **kwargs):
        if not self.firmware.startswith("02.03.01.21-valve-oil"):
            raise LookupError(msg)
        return Query(self.reader.select if msg.startswith("fm17550_select") else self.reader.transceive)

    def get_name(self):
        return "mcu_box2"

    def get_status(self, eventtime=None):
        return {"mcu_version": self.firmware}


class Spi:
    def get_command_queue(self):
        return None


class BoxRfid:
    """QIDI's box_rfid as the module sees it, with its slot read (box_rfid.so, harness 2026-12-03): start_rfid_read
    saves the slot's box_stepper and the start time and polls through _schedule_rfid_read, looked up on the instance,
    every 0.3 s for up to 30 s. Two identical blocks set had_get_value, save the slot's filament through
    box_extras.save_variable, and clear read_rfid_timer; running out clears it with had_get_value still False. A poll
    that finds no tag keeps the block before it (harness 2026-12-22, all four printers)."""

    def __init__(self, mcu):
        self.oid, self.mcu, self.spi, self.read_rfid_timer = 21, mcu, Spi(), None
        self.fm17550_read_card = Query(lambda args: {"status": 1, "data": b"stale QIDI buffer"})
        self.had_get_value, self.saved = False, []

    def start_rfid_read(self, stepper):
        self.stepper, self.temp_message_1, self.had_get_value = stepper, None, False
        self.rfid_read_start_time = stepper.reactor.monotonic()
        self.read_rfid_timer = stepper.reactor.register_timer(self._schedule_rfid_read, stepper.reactor.now)

    def _schedule_rfid_read(self, eventtime):
        message = self.fm17550_read_card.send([self.oid])
        if message["status"] == 1 and message["data"].strip(b"\0") and message == self.temp_message_1:
            self.had_get_value, self.read_rfid_timer = True, None
            self.saved.append((self.stepper.stepper_name, message["data"]))
            return Reactor.NEVER
        if message["status"] == 1:
            self.temp_message_1 = message
        if eventtime - self.rfid_read_start_time >= 30:
            self.read_rfid_timer = None
            return Reactor.NEVER
        return eventtime + 0.3


class Reactor:
    NEVER = 9e99

    def __init__(self):
        self.now, self.timers = 0., []

    def register_timer(self, callback, waketime):
        self.timers.append([callback, waketime])
        return self.timers[-1]

    def advance(self, seconds):
        """Run due timers, as Klipper's reactor does, up to `seconds` from now."""
        end = self.now + seconds
        while True:
            due = min(self.timers, key=lambda timer: timer[1], default=None)
            if due is None or due[1] > end:
                break
            self.now = due[1]
            due[1] = due[0](self.now)
        self.now = end

    def mutex(self):
        return contextlib.nullcontext()

    def monotonic(self):
        return self.now

    def pause(self, until):
        """Klipper's reactor runs other timers while a command pauses."""
        self.advance(max(0., until - self.now))


class Gcmd:
    error = CommandError

    def __init__(self, **params):
        self.params, self.messages = params, []

    def get(self, name, default=None):
        if name not in self.params and default is None:
            raise CommandError("missing " + name)
        return str(self.params.get(name, default))

    def get_int(self, name, default=None, **kwargs):
        return int(self.params.get(name, default))

    def get_float(self, name, default=None, **kwargs):
        return float(self.params.get(name, default))

    def respond_info(self, message):
        self.messages.append(message)


class Controller:
    """QIDI's multi_color_controller before its klippy:ready callback has run. Its start-up read goes through
    BoxAdapterV1.rfid_init_read to box_extras' rfid_init_read_box1 (harness, 2026-12-19): with auto_init_detect on,
    each slot whose inlet sensor shows filament (r_endstop_state 0) runs its box_stepper's cmd_SLOT_RFID_READ(''),
    looked up on the slot's object, and the read stops at the first that returns a false value."""

    def __init__(self, printer):
        self.printer = printer
        self.save_vars = self.box_adapter = None
        self.init_reads = 0
        printer.commands["INIT_RFID_READ"] = self.cmd_READ_RFID_INIT

    def ready(self):
        self.save_vars = self.box_adapter = types.SimpleNamespace(allVariables={}, box_count=1)

    def cmd_READ_RFID_INIT(self, gcmd):
        self.save_vars.allVariables, self.box_adapter.box_count  # raises until ready, as QIDI's does
        self.init_reads += 1
        if self.printer.save_variables.allVariables.get("auto_init_detect", 0) == 0:
            return
        for slot in range(16):
            stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,), None)
            if stepper is not None and stepper.r_endstop_state == 0 and not stepper.cmd_SLOT_RFID_READ(""):
                return


class Slot:
    """QIDI's box_stepper for a slot: its inlet sensor (r_endstop_state, 0 with filament) and its slot read, which
    feeds the slot toward the hub while its reader polls (harness, material-metadata.md)."""

    def __init__(self, printer, name):
        self.printer, self.stepper_name, self.reactor, self.r_endstop_state = printer, name, printer.reactor, 1

    def cmd_SLOT_RFID_READ(self, gcmd):
        self.printer.slot_reads.append(self.stepper_name)
        self.printer.rfid.start_rfid_read(self)
        self.reactor.advance(31)
        return True


class SaveVariables:
    """Klipper's save_variables: QIDI's SAVE_VARIABLE replaces allVariables on every save."""

    def __init__(self, variables):
        self.allVariables, self.saves = variables, []

    def cmd_SAVE_VARIABLE(self, gcmd):
        import ast
        name, value = gcmd.get("VARIABLE"), ast.literal_eval(gcmd.get("VALUE"))
        self.saves.append((name, value))
        self.allVariables = {**self.allVariables, name: value}


class Printer:
    def __init__(self, rfid, log_dir):
        self.rfid, self.log_dir, self.reactor, self.handlers, self.commands = rfid, log_dir, Reactor(), {}, {}
        self.shutdown = False
        self.command_error = CommandError
        self.controller = Controller(self)
        # Slot 7's spool sits on the rollers with no filament fed, unless a test feeds it.
        self.save_variables = SaveVariables({"slot7": 0, "filament_slot7": "QFA90", "color_slot7": ["228332"]})
        self.slot6, self.slot7 = Slot(self, "slot6"), Slot(self, "slot7")
        self.slot_reads = []
        self.jog = Jog(self)
        self.events = []
        self.library = None
        self.print_stats = None
        self.box_busy = False
        self.box_extras = types.SimpleNamespace(b_endstop_state=1)  # the Box hub sensor: 1 clear, 0 filament
        self.spare_slots = None  # vo_box_spare_slots, while a test prints
        self.messages = []

    def is_shutdown(self):
        return self.shutdown

    def run_script(self, script):
        self.commands[script](Gcmd())

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"log_file": str(self.log_dir / "klippy.log")}

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def send_event(self, event, *params):
        self.events.append((event, *params))

    def lookup_object(self, name, default=None):
        return {"gcode": self, "multi_color_controller": self.controller, "save_variables": self.save_variables,
                "box_stepper slot6": self.slot6, "box_stepper slot7": self.slot7, "vo_box_slot_jog": self.jog,
                "vo_filament_library": self.library, "print_stats": self.print_stats,
                "box_extras": self.box_extras, "vo_box_spare_slots": self.spare_slots}.get(name, default)

    def respond_info(self, message):
        self.messages.append(message)

    def create_gcode_command(self, command, commandline, params):
        return Gcmd(**params)

    def register_command(self, name, handler, desc=None):
        previous = self.commands.pop(name, None)
        if handler is not None:
            self.commands[name] = handler
        return previous

    def lookup_objects(self, module):
        return [("box_rfid card_reader_4", self.rfid)]


class Jog:
    """vo_box_slot_jog: turns a slot in PIECE mm moves, calling UNTIL after each."""

    def __init__(self, printer):
        self.printer, self.moves, self.on_turn = printer, [], None

    def blocker(self):
        return None

    def move(self, slot, distance, speed, until=None, piece=None):
        moved = 0.
        while abs(moved) < abs(distance):
            moved += piece if distance > 0 else -piece
            self.printer.reactor.now += piece / speed
            if self.on_turn:
                self.on_turn()
            if until():
                break
        self.moves.append((slot, moved))
        return moved, True


class Config:
    def __init__(self, printer, directory, max_temp=None, **paths):
        self.printer, self.directory, self.max_temp = printer, directory, max_temp
        self.paths = paths

    def get_printer(self):
        return self.printer

    def get(self, name, default=None):
        return {"database_dir": str(self.directory), **self.paths}.get(name) or default

    def getfloat(self, name, default=None):
        return self.max_temp if name == "max_temp" else default

    def has_section(self, name):
        return name == "extruder" and self.max_temp is not None

    def getsection(self, name):
        return self


def entry(filament_id, vendor="QIDI", nozzle=(190, 240)):
    return {"type": "PLA", "filament_id": filament_id, "filament_vendor": vendor, "nozzle_temperature": list(nozzle)}


class Library:
    """vo_filament_library: entries() gives a new dict each time the library is read again, and None while it
    can't be read."""

    def __init__(self, entries):
        self.data = entries

    def entries(self):
        return self.data

    def by_id(self, filament_id):
        return next(({"id": filament_id, "name": name, "entry": value} for name, value in (self.data or {}).items()
                     if value["filament_id"] == filament_id), None)


class BoxRfidTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="box-rfid-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.database = self.root / "filament_config"
        self.database.mkdir()
        self.existing = {"QIDI PLA Basic": entry("QFA00"), "Generic PLA": entry("QFA90", "Generic"),
                         "Elegoo PLA": entry("QFA94", "Elegoo"), "Mine": entry("QFX00", "Mine")}
        # QIDI's own list, which only a printer whose filament library can't be read decodes against.
        (self.database / "filament-0.4.json").write_text(json.dumps(self.existing))
        # The filament library: QIDI's list and the vendors' filaments Valve Oil ships.
        self.library = Library({**self.existing, "Anycubic PLA High Speed": entry("QFX16", "Anycubic"),
                                "Bambu PLA Silk": entry("QFZ27", "Bambu"),
                                "Creality Hyper PLA": entry("QFW27", "Creality"),
                                "Snapmaker PLA SnapSpeed": entry("QFV00", "Snapmaker")})

    def add_to_library(self, **entries):
        self.library.data = {**self.library.data, **entries}

    def module(self, tag=None, firmware="02.03.01.21-valve-oil.1", max_temp=None, variables=None, inlet=None):
        self.reader = Reader(tag)
        self.rfid = BoxRfid(Mcu(self.reader, firmware))
        self.printer = Printer(self.rfid, self.root)
        self.printer.library = self.library
        if variables is not None:
            self.printer.save_variables.allVariables = variables
        if inlet is not None:
            self.printer.slot7.r_endstop_state = inlet
        (self.root / "boot_id").write_text("this boot\n")
        module = box_rfid.load_config(Config(self.printer, self.database, max_temp,
                                             skip_marker=str(self.root / box_rfid.SKIP_INIT_READ),
                                             boot_id_path=str(self.root / "boot_id")))
        self.printer.handlers["klippy:connect"]()
        self.printer.handlers["klippy:ready"]()
        return module

    def restarted(self, tag=None):
        """Klipper restarts with the saved variables kept. QIDI's box_stepper reads 0 at its inlet until the Box
        reports a clear one (harness, 2026-12-20, all four printers), so slot 7 starts at 0."""
        return self.module(tag, variables=dict(self.printer.save_variables.allVariables), inlet=0)

    def tags(self, module):
        return module.get_status(0)["slot_tags"]

    def qidi_read(self):
        return self.rfid.fm17550_read_card.send([self.rfid.oid])

    def read_slot(self):
        """QIDI's read of slot 7, as when a spool is inserted, to its end."""
        self.rfid.start_rfid_read(self.printer.slot7)
        self.printer.reactor.advance(31)

    def reports(self):
        return sorted(self.root.glob("vo_rfid_*.json"))

    def tag_passes(self, tag, *windows, parked=None):
        """From now, TAG is at slot 7's reader during WINDOWS, (from, to) in seconds, as its spool turns; otherwise
        PARKED, the other slot's tag, or nothing."""
        start = self.printer.reactor.now

        def passing():
            now = self.printer.reactor.now - start
            return tag if any(a <= now <= b for a, b in windows) else parked
        self.reader.at = passing

    def blank_tags(self, module):
        return module.get_status(0)["blank_tags"]

    def ask(self, tag=None):
        """A module whose slot 7, with filament fed, read a blank tag that came past: the question it asks."""
        module = self.module()
        self.printer.slot7.r_endstop_state = 0
        self.tag_passes(tag or Tag("ntag", BLANK_NTAG), (5, 6))
        self.read_slot()
        return module

    def test_tags_decode_against_the_library_and_qidis_list_only_while_it_cant_be_read(self):
        """Valve Oil no longer writes QIDI's filament files, so a vendor tag decodes to the filament library's
        entry, and to QIDI's own list only on a printer whose library can't be read, as QIDI's Box code then uses."""
        before = {path: path.read_bytes() for path in self.database.iterdir()}
        self.module(Tag("ntag", ANYCUBIC))
        self.assertEqual(self.qidi_read()["data"][:2], b"X" + bytes([16]))
        self.library.data = None
        self.assertEqual(self.qidi_read()["data"][:2], b"A" + bytes([90]))  # QIDI's list has Generic PLA
        self.assertEqual(before, {path: path.read_bytes() for path in self.database.iterdir()})
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), ["boot_id", "filament_config"])

    def test_tag_decode_leaves_out_filaments_beyond_the_nozzle(self):
        """Issue #414: the Smart 5's nozzle stops at 315 C, and QIDI's Box loads heat to a filament's maximum, so a
        tag that decoded to a filament above it failed every load. Such a filament isn't a tag's match, and one the
        nozzle reaches is."""
        self.add_to_library(**{"Anycubic PLA High Speed": entry("QFX16", "Anycubic", nozzle=(300, "350"))})
        self.module(Tag("ntag", ANYCUBIC), max_temp=315.)
        self.assertEqual(self.qidi_read()["data"][:2], b"A" + bytes([90]))  # Generic PLA
        self.module(Tag("ntag", ANYCUBIC), max_temp=375.)
        self.assertEqual(self.qidi_read()["data"][:2], b"X" + bytes([16]))

    def test_vendor_tags_become_qidi_blocks_for_their_database_entries(self):
        self.module(Tag("ntag", ANYCUBIC))
        block = self.qidi_read()["data"]
        self.assertTrue(box_rfid.qidi_block_valid(block))
        self.assertEqual(block[:6], b"X" + bytes([16, 0x11]) + bytes.fromhex("e10600"))
        # A tag that leaves the field mid-read reads as no tag, so QIDI keeps polling.
        self.reader.lost_after = len(self.reader.log) + 2
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 0, "data": b""})
        self.module(Tag("ntag", ELEGOO))
        # The operator's own Elegoo PLA entry wins over the catalog's.
        self.assertEqual(self.qidi_read()["data"][:6], b"A" + bytes([94, 0x11]) + bytes.fromhex("ff0000"))
        # Bambu tags open with keys from their UID; both of a two-color spool's colors are kept.
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, bambu=True))
        silk = self.library.data[box_rfid.CATALOG["bambu_ids"]["GFA05"]]["filament_id"]
        self.assertEqual(self.qidi_read()["data"][:9],
                         silk[2].encode() + bytes([int(silk[3:]), 0x12]) + bytes.fromhex("ec008cff4d0a"))
        self.reader.lost_after = len(self.reader.log) + 5  # past the logins with the two QIDI keys and Creality's
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 0, "data": b""})
        # A copy on a blank tag that kept the default key reads as Bambu, never as
        # a QIDI block made of its "PLA Silk" text, which QIDI's parser would accept.
        self.assertTrue(box_rfid.qidi_block_valid(BAMBU_BLOCKS[4]))
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]))
        self.assertEqual(self.qidi_read()["data"][:3], silk[2].encode() + bytes([int(silk[3:]), 0x12]))
        # A Bambu filament the catalog lacks falls back to the brand's base material.
        newer = {**BAMBU_BLOCKS, 1: b"A99-K0\0\0GFA99\0\0\0", 4: b"PLA Future".ljust(16, b"\0")}
        self.add_to_library(**{"Bambu PLA": entry("QFL30", "Bambu")})
        self.module(Tag("classic", blocks=newer, bambu=True))
        self.assertEqual(self.qidi_read()["data"][:3], b"L" + bytes([30, 0x12]))
        self.assertEqual(self.reports(), [])

    def test_snapmaker_tags_set_their_filaments_and_are_never_written(self):
        """Snapmaker U1 spools carry MIFARE Classic tags whose sectors open with keys HKDF-SHA256 derives from the UID
        (DnG-Crafts/U1-RFID, "U1 Tag Protocol"). Blocks 1, 4, and 5 name the vendor, the filament's type and subtype,
        and its colors."""
        self.add_to_library(**{"Polymaker PLA": entry("QFL24", "Polymaker")})

        def tag(replaced=None):
            """A Snapmaker tag: SNAPMAKER_BLOCKS with REPLACED blocks."""
            return Tag("classic", snapmaker=True, blocks={**SNAPMAKER_BLOCKS, **(replaced or {})})

        def header(main, subtype, colors=1):
            """Block 4: protocol version 1, the MAIN type, the SUBTYPE, tray 0, and COLORS colors."""
            return bytes.fromhex("0100%02x00%02x000000%02x00" % (main, subtype, colors)).ljust(16, b"\0")

        keys = box_rfid.snapmaker_keys(bytes.fromhex("c0ffee42"))
        self.assertEqual((keys[0], keys[1], keys[15]), tuple(bytes.fromhex(k) for k in SNAPMAKER_KEYS))
        self.assertEqual(len(set(keys)), 16)
        # SnapSpeed PLA sets the Snapmaker filament, with the tag's color.
        snapSpeed = tag()
        module = self.module(snapSpeed)
        self.assertEqual(self.qidi_read()["data"][:6], b"V" + bytes([0, 0x11]) + bytes.fromhex("1a2b3c"))
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "snapmaker"})
        # A multicolor spool sets as many of its colors as a QIDI block holds.
        colors = bytes.fromhex("1a2b3c4d5e6f" "102030405060" "708090")
        self.module(tag({4: header(1, 3, 5), 5: colors.ljust(16, b"\0")}))
        self.assertEqual(self.qidi_read()["data"][:15], b"V" + bytes([0, 0x14]) + colors[:12])
        # The tag's vendor names the brand. A filament the library lacks gives the brand's plain one, then Generic's.
        self.module(tag({1: b"Polymaker".ljust(16, b"\0")}))
        self.assertEqual(self.qidi_read()["data"][:3], b"L" + bytes([24, 0x11]))
        self.module(tag({4: header(1, 2)}))  # PLA Matte
        self.assertEqual(self.qidi_read()["data"][:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("1a2b3c"))
        # A type the protocol doesn't define isn't a Snapmaker spool.
        self.module(tag({4: header(9, 3)}))
        self.assertEqual(self.qidi_read()["data"], bytes(16))
        self.assertIn("unknown", [json.loads(path.read_text())["reason"] for path in self.reports()])
        # A tag that leaves mid-read answers no tag, so QIDI keeps polling.
        self.module(snapSpeed)
        self.reader.lost_after = len(self.reader.log) + 9  # past every refused login, on the second sector's
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 0, "data": b""})
        # Never written: the test tool and a report name it. The write dialog shows the reason after "The tag", as for
        # the other brands' tags.
        before = {block: bytes(data) for block, data in snapSpeed.blocks.items()}
        module = self.module(snapSpeed)
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["layout"], seen["writable"], seen["reason"]),
                         ("snapmaker", False, "holds Snapmaker data"))
        self.assertEqual({block: bytes(data) for block, data in snapSpeed.blocks.items()}, before)
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "snapmaker", "brand": "Snapmaker",
                                                     "material": "PLA SnapSpeed", "colors": ["1A2B3C"]})
        sectors = report["read"]["readable_sectors"]
        self.assertEqual([sector["key_a"] for sector in sectors.values()], ["snapmaker"] * 16)
        self.assertEqual(sectors["2"]["blocks"][1], SNAPMAKER_BLOCKS[9].hex())  # Bambu's serial number block only
        self.assertNotIn("c0ffee42", json.dumps(report))

    def test_snapmaker_keys_come_from_the_first_four_uid_bytes(self):
        """The U1's firmware derives them from the first four UID bytes, whatever the UID's length, while the login
        names the last cascade level's four, which are other bytes on a seven-byte UID."""
        uid = bytes.fromhex("04a1b2c3d4e5f6")
        self.assertEqual(box_rfid.snapmaker_keys(uid), box_rfid.snapmaker_keys(uid[:4]))
        self.assertEqual(len(set(box_rfid.snapmaker_keys(uid))), 16)
        self.assertNotEqual(box_rfid.snapmaker_keys(uid)[1], box_rfid.snapmaker_keys(uid[3:])[1])

    def test_a_snapmaker_tag_with_a_seven_byte_uid_reads_too(self):
        """The Box reads a Classic tag with a seven-byte UID by its SAK, the login names the last cascade level's four
        UID bytes, and the keys come from the first four, so each step has to take its own four."""
        tag = Tag("classic", blocks=SNAPMAKER_BLOCKS, snapmaker=True, uid=bytes.fromhex("04a1b2c3d4e5f6"))
        module = self.module(tag)
        self.assertEqual(self.qidi_read()["data"][:6], b"V" + bytes([0, 0x11]) + bytes.fromhex("1a2b3c"))
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "snapmaker"})
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["layout"], seen["writable"]), ("snapmaker", False))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"]["material"], "PLA SnapSpeed")
        self.assertEqual([sector["key_a"] for sector in report["read"]["readable_sectors"].values()], ["snapmaker"] * 16)

    def test_qidi_tags_read_as_stock_and_unusable_tags_never_return_old_data(self):
        self.module(Tag("classic", block4=QIDI_BLOCK))
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 1, "data": QIDI_BLOCK})
        self.module(Tag("classic", **QIDI_SPOOL))
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 1, "data": QIDI_SPOOL["block4"]})
        self.module(Tag("classic", key=b"\x12" * 6))
        for _ in range(3):
            self.assertEqual(self.qidi_read()["data"], bytes(16))
        unknown = Tag("ntag", bytes(16) + b"\x99" * 112)
        self.module(unknown)
        self.assertEqual(self.qidi_read()["data"], bytes(16))
        self.module()
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 0, "data": b""})
        reports = [json.loads(path.read_text()) for path in self.reports()]
        self.assertEqual(sorted(report["reason"] for report in reports), ["locked", "unknown"])
        for report in reports:
            self.assertNotIn(unknown.uid.hex(), json.dumps(report))
            self.assertNotIn("c0ffee42", json.dumps(report))

    def test_stock_box_firmware_keeps_qidis_read(self):
        self.module(Tag("ntag", ANYCUBIC), firmware="02.03.01.21-tltg-shutdownfix1")
        self.assertEqual(self.qidi_read()["data"], b"stale QIDI buffer")
        self.read_slot()
        self.assertEqual(self.printer.events, [])
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))

    def test_each_slot_read_names_the_tag_qidi_accepted_for_the_slot(self):
        """Spoolman spools follow spool tags (issue 480): a new spool in a slot kept the slot's old spool, which was
        charged for it. The tag of each slot read is named by a hash, which is what logs and saved variables keep, and
        its UID is passed as Spoolman spells it for Spoolman's own tag links (issue 679); both only when both of QIDI's
        confirming reads came from it. A read with no tag, or confirmed by two tags holding the same data, names none.
        QIDI's own read and what it saves are unchanged."""
        first = Tag("classic", **QIDI_SPOOL)
        module = self.module(first)
        self.read_slot()
        self.assertEqual(self.rfid.saved, [("slot7", QIDI_SPOOL["block4"])])
        ((event, slot, tag, uid, profile),) = self.printer.events
        self.assertIsNone(profile)
        self.assertEqual((event, slot, uid), (box_rfid.SLOT_READ_EVENT, 7, first.uid.hex().upper()))
        self.assertTrue(tag)
        self.assertNotIn(first.uid.hex(), tag)
        self.read_slot()
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, tag, uid, None))

        second = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.reader.tag = second
        self.read_slot()
        other = self.printer.events[-1][2]
        self.assertTrue(other)
        self.assertNotEqual(other, tag)
        self.assertEqual(self.printer.events[-1][3], "0BADCAFE")
        self.reader.tag = Tag("ntag", ANYCUBIC)  # a 7-byte UID, without the cascade tag the reader sees
        self.read_slot()
        self.assertEqual(self.printer.events[-1][3], "04A1B2C3D4E5F6")
        self.assertEqual(self.printer.events[-1][4]["vendor"], "Anycubic")
        block = box_rfid.qidi_block("QFA94", ["123ABC"])
        self.reader.tag = Tag("classic", key=QIDI_SPOOL["key"], block4=block)
        self.read_slot()
        self.assertEqual(self.printer.events[-1][4], {"name": "Elegoo PLA", "vendor": "Elegoo", "material": "PLA",
                                                     "colors": ["123ABC"], "format": "qidi"})

        self.reader.tag = None
        self.read_slot()
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))

        reader, send, tags = module.readers["card_reader_4"], module.readers["card_reader_4"].send, [first, second]

        def alternate(data):
            self.reader.tag = tags[reader.polls % 2]
            return send(data)
        reader.send = alternate
        self.read_slot()
        self.assertEqual(self.rfid.saved[-1], ("slot7", QIDI_SPOOL["block4"]))
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))

    def test_a_tag_missed_between_qidis_two_reads_still_names_the_slots_tag(self):
        """On a Max 4 (2026-12-22) QIDI took 1A's tag on every read, but its UID never reached Spoolman. The spool
        turns during the read, so polls between QIDI's two reads can find no tag, or lose it partway, and QIDI keeps
        the first read through them. Two tags on either side of a missed poll still name none."""
        first = Tag("classic", **QIDI_SPOOL)
        second = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        for polls, named in (((first, None, first), first), ((first, None, None, None, first), first),
                             ((first, None, second), None)):
            with self.subTest(polls=len(polls), named=named is not None):
                module = self.module()
                reader = module.readers["card_reader_4"]
                send, tags = reader.send, iter(polls)

                def turning(data):
                    self.reader.tag = next(tags)
                    return send(data)
                reader.send = turning
                self.read_slot()
                self.assertEqual(self.rfid.saved[-1], ("slot7", QIDI_SPOOL["block4"]))
                self.assertEqual(self.printer.events[-1][3], named and named.uid.hex().upper())

    def test_a_blank_tag_that_comes_past_in_a_slot_read_asks_for_the_spools_filament(self):
        """A spool whose tag is blank read as no tag, and the slot kept what it had. A blank tag that came past the
        reader during a read of a slot with filament asks which filament it is, by a hash of its UID, and the
        question is kept across restarts."""
        for tag in (Tag("ntag", BLANK_NTAG), Tag("classic")):
            module = self.ask(tag)
            (asked,) = self.blank_tags(module)
            self.assertEqual((asked["slot"], asked["label"]), (7, box_rfid.slot_label(7)))
            self.assertNotIn("filament", asked)
            self.assertNotIn(tag.uid.hex(), json.dumps(module.get_status(0)).lower())
            self.assertEqual(self.rfid.saved, [])
            saved = self.printer.save_variables.allVariables[box_rfid.BLANK_TAGS]
            self.assertEqual(saved, {"7": {"tag": asked["tag"]}})
            restarted = box_rfid.load_config(Config(self.printer, self.database))
            restarted._ready()
            self.assertEqual(self.blank_tags(restarted), [asked])

    def test_a_blank_tag_that_stays_at_the_reader_is_the_other_slots_and_asks_nothing(self):
        """A reader serves two slots, and only the slot being read turns its spool. A tag at the reader for the whole
        read is the other slot's; one at the reader at the start that leaves is this slot's. Without filament at the
        inlet, or with two blank tags moving, nothing is asked."""
        blank = Tag("ntag", BLANK_NTAG)
        module = self.module()
        self.printer.slot7.r_endstop_state = 0
        self.tag_passes(None, parked=blank)
        self.read_slot()
        self.assertEqual(self.blank_tags(module), [])
        self.tag_passes(blank, (0, 4))
        self.read_slot()
        self.assertEqual(len(self.blank_tags(module)), 1)

        module = self.module()
        self.tag_passes(blank, (5, 6))
        self.read_slot()  # the inlet sensor sees no filament
        self.assertEqual(self.blank_tags(module), [])
        polls = [(None, False)] * 5 + [("a", True)] * 3 + [("b", True)] * 3 + [(None, False)] * 5
        self.assertIsNone(box_rfid.moved_blank_tag(polls))
        self.assertEqual(box_rfid.moved_blank_tag(polls[:8] + [(None, False)] * 5), "a")

    def test_answering_sets_the_slot_and_writes_the_tag_as_it_next_comes_past(self):
        """The answer sets the slot's filament and colors at once, and starts QIDI's read of the slot, which feeds its
        filament and turns the spool. The blank tag is written as it comes past, read back, and QIDI's read takes
        the written block, so the slot reads as any tagged spool's does."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.tag_passes(tag, (8, 10))
        gcmd = Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000")
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
        variables = self.printer.save_variables.allVariables
        self.assertEqual((variables["filament_slot7"], variables["color_slot7"]), ("QFX00", ["FF0000"]))
        self.assertEqual(len(self.printer.slot_reads), 1)
        block = box_rfid.qidi_block("QFX00", ["FF0000"])
        self.assertEqual(bytes(tag.memory[16:64]), block + box_rfid.name_field("Mine"))
        self.assertEqual(self.rfid.saved, [("slot7", block)])
        self.assertEqual(self.printer.events[-1][3], tag.uid.hex().upper())
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(variables[box_rfid.BLANK_TAGS], {})
        self.assertIn("Mine", gcmd.messages[0])

    def missed_read_back(self, module, tag, *later):
        """From now, slot 7's blank TAG comes past at 8 s, and the first write to it lands but the tag leaves before
        the read-back. It comes past again during LATER, (from, to) in seconds from now."""
        reader, start = module.readers["card_reader_4"], self.printer.reactor.now
        write, missed = reader.write, []
        self.tag_passes(tag, (8, 9))

        def write_then_leave(ident, area):
            result = write(ident, area)
            if not missed:
                missed.append(result)
                elapsed = self.printer.reactor.now - start
                self.tag_passes(tag, *[(a - elapsed, b - elapsed) for a, b in later])
                return dict(result, verified=False, reason="the tag left the field before the read-back")
            return result
        reader.write = write_then_leave
        return missed

    def test_a_write_whose_read_back_missed_the_tag_is_read_as_it_next_comes_past_in_the_same_read(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        missed = self.missed_read_back(module, tag, (14, 16))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.assertEqual(len(missed), 1)
        self.assertEqual(len(self.printer.slot_reads), 1)
        self.assertEqual(self.rfid.saved, [("slot7", box_rfid.qidi_block("QFX00", ["FF0000"]))])

    def test_a_read_that_ends_before_a_written_tag_comes_past_again_is_followed_by_one_more(self):
        """On the Plus 5 (2026-12-20) QIDI's read of 1B ended when its feed did, before the tag that was written as it
        swept past came around again, and a second read took it. That second read now starts by itself, once."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        missed = self.missed_read_back(module, tag, (40, 42))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(1)
        self.assertEqual(len(missed), 1)
        self.assertEqual(len(self.printer.slot_reads), 2)
        self.assertEqual(self.rfid.saved, [("slot7", box_rfid.qidi_block("QFX00", ["FF0000"]))])

    def test_reads_after_a_write_stop_once_one_more_has_run(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        reader = module.readers["card_reader_4"]
        reader.write = lambda ident, area: dict(written=False, verified=False, lost=True,
                                                reason="the tag left the field")
        self.tag_passes(tag, *[(5 + 10 * turn, 6 + 10 * turn) for turn in range(30)])
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(200)
        self.assertEqual(len(self.printer.slot_reads), 2)

    def test_no_read_follows_a_write_once_a_print_starts(self):
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.missed_read_back(module, tag, (40, 42))

        read = self.printer.slot7.cmd_SLOT_RFID_READ

        def print_starts(gcmd):
            self.printer.print_stats = types.SimpleNamespace(get_status=lambda eventtime: {"state": "printing"})
            return read(gcmd)
        self.printer.slot7.cmd_SLOT_RFID_READ = print_starts
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="ff0000"))
        self.printer.reactor.advance(60)
        self.assertEqual(len(self.printer.slot_reads), 1)

    def test_an_answer_that_cant_read_now_writes_the_tag_in_the_slots_next_read(self):
        """While a print runs that doesn't use the slot, the slot is set and its read waits: the tag is written in
        the slot's next read, and only then. A read of another tag, or of another slot, writes nothing."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.print_stats = types.SimpleNamespace(get_status=lambda eventtime: {"state": "printing"})
        self.printer.spare_slots = types.SimpleNamespace(compute_print_slots=lambda eventtime: [0, 1])
        gcmd = Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF")
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
        self.assertEqual(self.printer.slot_reads, [])
        self.assertIn("a print is running", gcmd.messages[0])
        self.assertEqual(self.blank_tags(module)[0]["filament"], "QFA00")
        other = Tag("ntag", BLANK_NTAG, uid=bytes.fromhex("04000000000001"))
        self.tag_passes(other, (5, 6))
        self.read_slot()
        self.assertEqual(bytes(other.memory), BLANK_NTAG.ljust(180, b"\0"))
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), box_rfid.qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.rfid.saved[-1], ("slot7", box_rfid.qidi_block("QFA00", ["0000FF"])))
        self.assertEqual(self.blank_tags(module), [])

    def test_a_blank_tag_question_ends_when_ignored_or_its_filament_leaves(self):
        """IGNORE=1 never asks about that tag again. Pulling the slot's filament out ends the question, and a slot
        without one refuses an answer."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, IGNORE=1))
        self.assertEqual(self.blank_tags(module), [])
        self.tag_passes(tag, (5, 6))
        self.read_slot()
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(len(self.printer.save_variables.allVariables[box_rfid.IGNORED_BLANK_TAGS]), 1)

        module = self.ask()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.blank_tags(module), [])
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))

    def test_a_print_that_may_use_the_slot_refuses_an_answer(self):
        """Setting a slot a running print uses, or may switch to, would change the filament it feeds or a runout
        backup's match, so the answer waits for the print to end, as the VO screen and VO UI wait to ask."""
        module = self.ask()
        self.printer.print_stats = types.SimpleNamespace(get_status=lambda eventtime: {"state": "printing"})
        for spare in (None, types.SimpleNamespace(compute_print_slots=lambda eventtime: [7])):
            self.printer.spare_slots = spare
            with self.assertRaises(CommandError):
                self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA90")
        self.assertNotIn("filament", self.blank_tags(module)[0])

    def test_an_answer_reads_the_slot_only_when_the_box_hub_is_clear_and_the_box_free(self):
        """QIDI's read refuses with QDE_004_011 while filament is at the Box hub, which another loaded slot's is
        (QIDI's box_stepper in the spare harness, 2026-12-20). The answer then sets the slot and leaves the write to
        its next read, as it does while the Box runs a task."""
        for name, block in (("another slot loaded", lambda p: p.save_variables.allVariables.update(
                                 last_load_slot="slot0", slot_sync="slot0")),
                            ("filament at the hub", lambda p: setattr(p.box_extras, "b_endstop_state", 0)),
                            ("the Box busy", lambda p: setattr(p, "box_busy", True))):
            with self.subTest(name):
                self.ask()
                block(self.printer)
                gcmd = Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF")
                self.printer.commands["VO_BOX_RFID_BLANK_TAG"](gcmd)
                self.assertEqual(self.printer.slot_reads, [])
                self.assertIn("in the slot's next read", gcmd.messages[0])
                self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA00")

    def test_an_answered_tag_is_written_only_once_it_turns_with_the_spool(self):
        """The other slot's spool doesn't turn, so its tag stays at the reader, and a parked tag the reader misses
        for a few polls isn't this slot's. An answered tag is written only after it was away from the reader in the
        read, so a tag taken for this slot's by mistake is never written with its filament."""
        parked = [(None, False)] * 3 + [("p", True)] * 20
        self.assertIsNone(box_rfid.moved_blank_tag(parked))
        self.assertIsNone(box_rfid.moved_blank_tag(parked[3:] + [(None, False)] * 3))
        self.assertFalse(box_rfid.came_past([("p", True)] * 10 + [(None, False)] * 2, "p"))
        self.assertTrue(box_rfid.came_past([("p", True)] + [(None, False)] * 3, "p"))

        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.box_busy = True
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.printer.box_busy = False
        self.tag_passes(None, parked=tag)
        self.read_slot()
        self.assertEqual(bytes(tag.memory), BLANK_NTAG.ljust(180, b"\0"))
        self.assertEqual(self.blank_tags(module)[0]["filament"], "QFA00")
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), box_rfid.qidi_block("QFA00", ["0000FF"]))

    def test_a_tag_a_write_left_partly_written_is_written_again(self):
        """NTAG pages are written one at a time, and the first page already makes a block QIDI takes. A tag that
        left partway through is written again as it next comes past, rather than read with the colors it lacks."""
        tag = Tag("ntag", BLANK_NTAG)
        module = self.ask(tag)
        self.printer.box_busy = True
        colors = "0000FF,00FF00,FF0000,FFFFFF"
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS=colors))
        self.printer.box_busy = False
        block = box_rfid.qidi_block("QFA00", ["0000FF", "00FF00", "FF0000", "FFFFFF"])
        tag.memory[16:64] = block[:8] + bytes(40)  # pages 4 and 5
        self.assertTrue(box_rfid.qidi_block_valid(bytes(tag.memory[16:32])))
        self.tag_passes(tag, (5, 7))
        self.read_slot()
        self.assertEqual(bytes(tag.memory[16:32]), block)
        self.assertEqual(self.rfid.saved[-1], ("slot7", block))
        self.assertEqual(self.blank_tags(module), [])

    def test_a_tag_that_refuses_the_write_ends_its_question(self):
        """A blank-looking tag with its lock bits set can't take the answer. The question ends, the tag isn't asked
        about again, and the console says so; the slot keeps the answer."""
        tag = Tag("ntag", BLANK_NTAG)
        tag.memory[10] = 0xF0
        module = self.ask(tag)
        self.tag_passes(tag, (8, 10))
        self.printer.commands["VO_BOX_RFID_BLANK_TAG"](Gcmd(SLOT=7, FILAMENT="QFA00", COLORS="0000FF"))
        self.assertEqual(bytes(tag.memory[16:24]), BLANK_NTAG[16:24])
        self.assertEqual(self.blank_tags(module), [])
        self.assertEqual(len(self.printer.save_variables.allVariables[box_rfid.IGNORED_BLANK_TAGS]), 1)
        self.assertIn("can't be written", self.printer.messages[-1])
        self.assertEqual(self.printer.save_variables.allVariables["filament_slot7"], "QFA00")
    def test_a_slot_read_from_its_spools_tag_is_marked_until_a_read_finds_none_or_its_filament_leaves(self):
        """The screens show a chip on a slot whose spool was read from its tag, with the tag's format. It's kept
        across restarts, and ends when a read of the slot accepts no tag or the slot's filament leaves."""
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS],
                         {7: {"format": "qidi", "loaded": True}})
        self.reader.tag = Tag("ntag", ANYCUBIC)
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "anycubic"})
        self.reader.tag = None
        self.read_slot()
        self.assertEqual(self.tags(module), {})
        self.reader.tag = Tag("classic", **QIDI_SPOOL)
        self.read_slot()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

    def test_a_tag_read_from_a_spool_whose_filament_isnt_in_the_slot_keeps_its_chip_until_filament_leaves(self):
        """VO_BOX_RFID_SCAN reads the tag of a spool on an empty slot's rollers, so the slot's inlet reads empty
        from the start (Plus 5, 2026-12-20). Its chip stays until filament fed into the slot leaves it again."""
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.read_slot()
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})

    def test_a_restart_keeps_the_chip_of_a_spool_still_in_its_slot_or_still_on_empty_rollers(self):
        """After a restart the inlet reads filament until the Box reports it clear, which mustn't end the chip of a
        spool read on an empty slot's rollers. Filament fed and taken out after the restart still ends it."""
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"}, "the filament is still in")

        self.module(Tag("classic", **QIDI_SPOOL))
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(0.5)
        self.printer.slot7.r_endstop_state = 1  # the Box reports the inlet clear
        self.printer.reactor.advance(3)
        self.assertEqual(self.tags(module), {"slot7": "qidi"}, "the spool still sits on the empty slot's rollers")
        module = self.restarted()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {"slot7": "qidi"})
        self.assertIs(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS][7]["loaded"], True)
        module = self.restarted()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {}, "the filament fed before the restart came out")

    def test_a_chip_whose_filament_was_taken_out_while_klipper_was_down_ends_after_the_restart(self):
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        module = self.restarted()
        self.printer.reactor.advance(0.5)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

    def test_a_failed_save_of_the_chips_never_stops_klipper(self):
        """The chips are saved from a timer and from klippy:ready, where an exception stops Klipper and any
        print. A save that fails is logged, and the watch keeps going."""
        def refuse(gcmd):
            raise CommandError("Unable to save variable")
        module = self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.printer.save_variables.cmd_SAVE_VARIABLE = refuse
        self.printer.slot7.r_endstop_state = 1
        with self.assertLogs(level="ERROR"):
            self.printer.reactor.advance(2)
        self.assertEqual(self.tags(module), {})
        del self.printer.save_variables.cmd_SAVE_VARIABLE
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.printer.save_variables.allVariables[box_rfid.TAGGED_SLOTS], {})

        # A mark kept for a slot whose reader Valve Oil doesn't follow (slot 3's, card_reader_2) is dropped at start,
        # and that save failing leaves Klipper starting.
        variables = {box_rfid.TAGGED_SLOTS: {3: {"format": "qidi", "loaded": True}, 7: {"format": "bambu", "loaded": True}}}
        with mock.patch.object(SaveVariables, "cmd_SAVE_VARIABLE", lambda self, gcmd: refuse(gcmd)), \
                self.assertLogs(level="ERROR"):
            module = self.module(variables=variables, inlet=0)
        self.assertEqual(self.tags(module), {"slot7": "bambu"})

    def test_a_chip_names_the_format_of_the_tag_its_read_took(self):
        """A read Valve Oil's reader fails falls back to QIDI's own, which takes only QIDI tags. The reader's last
        poll then still holds the paired slot's or an earlier tag, which mustn't name the format."""
        module = self.module(Tag("ntag", ANYCUBIC))
        self.printer.slot7.r_endstop_state = 0
        self.read_slot()
        self.assertEqual(self.tags(module), {"slot7": "anycubic"})
        reader = module.readers["card_reader_4"]

        def failed(oid):
            raise OSError("reader timeout")
        reader._read = failed
        with self.assertLogs(level="ERROR"):
            self.read_slot()
        self.assertEqual(reader.last.get("layout"), "anycubic")
        self.assertEqual(self.tags(module), {"slot7": "qidi"})

    def test_startup_tag_read_is_left_out_when_qidis_controller_never_becomes_ready(self):
        """Valve Oil holds INIT_RFID_READ until QIDI's Box controller is ready (issue 265; the wait itself is
        gcode_flow/test_startup.py's). The wait has to end: when the controller isn't ready within it, the held read
        is left out rather than polling forever or running whenever the controller turns up."""
        self.module()
        self.printer.commands["INIT_RFID_READ"](Gcmd())
        self.printer.reactor.advance(300)
        self.printer.controller.ready()
        self.printer.reactor.advance(300)
        self.assertEqual(self.printer.controller.init_reads, 0)

    def test_startup_tag_read_is_left_out_only_while_an_install_runs_on_this_boot(self):
        """QIDI's start-up read held Klipper busy for 127 s after an install's restart, and the install's Box
        firmware step gave up waiting (issue #576). While the installer's marker holds this boot's ID the read is left
        out and the console says so. A marker an interrupted install left before a reboot must not skip it."""
        self.module()
        self.printer.controller.ready()
        marker = self.root / box_rfid.SKIP_INIT_READ
        marker.write_text("this boot\n")
        gcmd = Gcmd()
        self.printer.commands["INIT_RFID_READ"](gcmd)
        self.assertEqual(self.printer.controller.init_reads, 0)
        self.assertTrue(any("skipped" in message for message in gcmd.messages), gcmd.messages)
        marker.write_text("an earlier boot\n")
        self.printer.commands["INIT_RFID_READ"](Gcmd())
        marker.unlink()
        self.printer.commands["INIT_RFID_READ"](Gcmd())
        self.assertEqual(self.printer.controller.init_reads, 2)

    def start(self, tag=None, variables=None, inlet=0, firmware="02.03.01.21-valve-oil.1"):
        """A Klipper start with slot 7's filament at its inlet, carrying VARIABLES over, to QIDI's start-up read's
        end."""
        self.module(tag, firmware)
        self.printer.save_variables.allVariables = dict(variables or {}, auto_init_detect=1)
        self.printer.slot7.r_endstop_state = inlet
        self.printer.controller.ready()
        gcmd = Gcmd()
        self.printer.commands["INIT_RFID_READ"](gcmd)
        return gcmd

    def tagless_reads(self):
        return self.printer.save_variables.allVariables.get(box_rfid.TAGLESS_READS) or {}

    def restart(self, **kwargs):
        return self.start(variables=self.printer.save_variables.allVariables, **kwargs)

    def test_a_slot_that_read_no_tag_twice_is_left_out_of_the_startup_read_until_its_filament_changes(self):
        """QIDI's start-up read fed every loaded slot to the hub and back at each Klipper start, for 130 s on a Plus 5
        whose four spools read no usable tag (2026-12-17 to 2026-12-19, the same result every start). A slot whose
        last two reads found no tag and whose filament hasn't left is left out, and the console says so; QIDI's read
        of the other slots runs, and the slot's own read is unchanged afterwards."""
        gcmd = self.start()
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.printer.events[-1], (box_rfid.SLOT_READ_EVENT, 7, None, None, None))
        self.assertEqual(self.tagless_reads(), {7: 1})
        self.assertFalse(any("leaves out" in message for message in gcmd.messages), gcmd.messages)

        # One tagless read could be a tag that didn't come past the reader, so the next start reads the slot again.
        gcmd = self.restart()
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {7: 2})
        self.assertFalse(any("leaves out" in message for message in gcmd.messages), gcmd.messages)

        gcmd = self.restart()
        self.assertEqual(self.printer.controller.init_reads, 1)
        self.assertEqual(self.printer.slot_reads, [])
        self.assertTrue(any("leaves out 2D." in message for message in gcmd.messages), gcmd.messages)
        self.assertNotIn("cmd_SLOT_RFID_READ", vars(self.printer.slot7))
        self.printer.slot7.cmd_SLOT_RFID_READ("")  # READ_RFID from the slot's menu still reads it
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {7: 2})

        # The spool comes out: the next start reads the slot again.
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})
        self.restart()
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_new_spool_in_a_slot_that_read_no_tag_is_read_at_the_next_start(self):
        """Any change of the slot's inlet sensor while Klipper runs, a spool pulled and another pushed in seconds
        later, puts the slot back in the start-up read."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 1}})
        self.assertEqual(self.tagless_reads(), {7: 2})
        self.printer.reactor.advance(5)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(10)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})
        self.restart()
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_spool_changed_before_the_startup_read_is_read_at_the_next_start(self):
        """INIT_RFID_READ runs 5 s after Klipper is ready, and up to 60 s later while QIDI's Box controller isn't
        ready. A spool swapped in that time is seen from klippy:ready on."""
        self.module()
        self.printer.save_variables.allVariables = {"auto_init_detect": 1, box_rfid.TAGLESS_READS: {7: 2}}
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(1)
        self.printer.slot7.r_endstop_state = 1
        self.printer.reactor.advance(1)
        self.printer.slot7.r_endstop_state = 0
        self.printer.reactor.advance(1)
        self.printer.controller.ready()
        self.printer.commands["INIT_RFID_READ"](Gcmd())
        self.assertEqual(self.printer.slot_reads, ["slot7"])

    def test_a_spool_change_is_kept_until_it_is_saved(self):
        """A change of the inlet that couldn't be saved is saved at the next check."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 2}})
        self.printer.reactor.advance(1)
        save = self.printer.save_variables.cmd_SAVE_VARIABLE

        def failing(gcmd):
            raise OSError("disk full")
        self.printer.save_variables.cmd_SAVE_VARIABLE = failing
        self.printer.slot7.r_endstop_state = 1
        with self.assertLogs(level="ERROR"):
            self.printer.reactor.advance(2)
        self.printer.save_variables.cmd_SAVE_VARIABLE = save
        self.printer.reactor.advance(2)
        self.assertEqual(self.tagless_reads(), {})

    def test_a_left_out_slot_doesnt_stop_the_startup_read_of_the_slots_after_it(self):
        """QIDI's start-up read stops at the first slot read that returns a false value (harness, 2026-12-19). On a
        Plus 5 whose 1A was left out, QIDI read none of 1B to 1D. A left-out slot lets the read go on to the next."""
        self.module()
        self.printer.save_variables.allVariables = {"auto_init_detect": 1, box_rfid.TAGLESS_READS: {6: 2}}
        self.printer.slot6.r_endstop_state = self.printer.slot7.r_endstop_state = 0
        self.reader.tag = Tag("classic", **QIDI_SPOOL)
        self.printer.controller.ready()
        self.printer.commands["INIT_RFID_READ"](Gcmd())
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.rfid.saved, [("slot7", QIDI_SPOOL["block4"])])

    def test_tagged_slots_read_at_every_start(self):
        """A slot whose read named a tag reads at every start, as QIDI's does, so a tagged spool swapped with the
        printer off is still found; a later read that names a tag puts a left-out slot back too."""
        self.start(Tag("classic", **QIDI_SPOOL), variables={box_rfid.TAGLESS_READS: {7: 1}})
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertEqual(self.tagless_reads(), {})
        self.start(Tag("classic", **QIDI_SPOOL), variables=self.printer.save_variables.allVariables)
        self.assertEqual(self.printer.slot_reads, ["slot7"])

        self.start(variables={box_rfid.TAGLESS_READS: {7: 2}})
        self.assertEqual(self.printer.slot_reads, [])
        self.reader.tag = Tag("classic", **QIDI_SPOOL)
        self.printer.slot7.cmd_SLOT_RFID_READ("")
        self.assertEqual(self.tagless_reads(), {})

    def test_a_slot_whose_read_qidi_accepted_reads_at_every_start_though_two_tags_answered(self):
        """On a Plus 5 (2026-12-20) QIDI took 1A's, 1B's and 1D's tags, but the last two polls of each read named
        different tags, and the next start left the three slots out as untagged. A read QIDI accepts is a tagged
        slot's, whichever tag answered last."""
        self.start(variables={box_rfid.TAGLESS_READS: {7: 1}})
        first, second = Tag("classic", **QIDI_SPOOL), Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        reactor = self.printer.reactor

        class Alternating(Reader):  # each poll, 0.3 s apart, finds the other tag
            tag = property(lambda reader: (first, second)[round(reactor.now / 0.3) % 2], lambda reader, tag: None)
        self.reader.__class__ = Alternating
        self.printer.slot7.cmd_SLOT_RFID_READ("")
        self.assertEqual(self.rfid.saved[-1], ("slot7", QIDI_SPOOL["block4"]))
        self.assertEqual(self.tagless_reads(), {})

    def test_the_startup_read_leaves_out_nothing_without_qidis_startup_detection_filament_or_valve_oil_firmware(self):
        """With auto_init_detect off QIDI's start-up read reads nothing and Valve Oil says nothing; a left-out slot
        with no filament at its inlet isn't QIDI's to read. On a Box back on QIDI's firmware Valve Oil doesn't follow
        the slot's reads, so it doesn't leave the slot out."""
        self.module()
        self.printer.save_variables.allVariables = {box_rfid.TAGLESS_READS: {7: 2}}
        self.printer.slot7.r_endstop_state = 0
        self.printer.controller.ready()
        gcmd = Gcmd()
        self.printer.commands["INIT_RFID_READ"](gcmd)
        self.assertEqual(self.printer.slot_reads, [])
        self.assertFalse(any("leaves out" in message for message in gcmd.messages), gcmd.messages)
        gcmd = self.start(variables={box_rfid.TAGLESS_READS: {7: 2}}, inlet=1)
        self.assertEqual(self.printer.slot_reads, [])
        self.assertFalse(any("leaves out" in message for message in gcmd.messages), gcmd.messages)
        gcmd = self.start(variables={box_rfid.TAGLESS_READS: {7: 2}}, firmware="02.03.01.21")
        self.assertEqual(self.printer.slot_reads, ["slot7"])
        self.assertFalse(any("leaves out" in message for message in gcmd.messages), gcmd.messages)

    def test_report_command_saves_the_whole_tag_without_its_uid(self):
        self.module(Tag("ntag", ANYCUBIC))
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_REPORT"](gcmd)
        path, = self.reports()
        report = json.loads(path.read_text())
        self.assertIn("_2D_", path.name)
        self.assertEqual(report["read"]["decoded"], {"format": "anycubic", "brand": "Anycubic",
                                                     "material": "PLA High Speed", "colors": ["E10600"]})
        pages = bytes.fromhex(report["read"]["pages"])
        self.assertEqual(len(pages), 180)
        self.assertEqual(pages[:9], bytes(9))
        self.assertEqual(pages[9:], ANYCUBIC[9:])
        self.assertEqual(report["ident"], {"atqa": "4400", "uid_bytes": 7, "sak": "0400"})
        self.assertIn("Anycubic PLA High Speed", gcmd.messages[-1])
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, bambu=True))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        bambu, = set(self.reports()) - {path}
        report = json.loads(bambu.read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "bambu", "brand": "Bambu", "material": "PLA Silk",
                                                     "colors": ["EC008C", "FF4D0A"]})
        sectors = report["read"]["readable_sectors"]
        self.assertEqual(len(sectors), 16)
        self.assertEqual(sectors["1"]["blocks"][2], BAMBU_BLOCKS[6].hex())
        self.assertNotIn(BAMBU_BLOCKS[9].hex(), json.dumps(report))  # the spool's serial number
        self.assertNotIn("c0ffee42", json.dumps(report))
        self.module(Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"]["material"], "PLA Silk")
        self.assertNotIn(BAMBU_BLOCKS[9].hex(), json.dumps(report))
        self.module()
        with self.assertRaises(CommandError):
            self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7, SECONDS=1))

    def test_test_tool_writes_only_blank_and_qidi_tags_and_reads_them_back(self):
        test = lambda **params: self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, **params))
        # A new NTAG213: the QIDI block and the entry's name, read back, then read by QIDI's poll.
        ntag = Tag("ntag", BLANK_NTAG)
        module = self.module(ntag)
        test(ACTION="SCAN", SECONDS=1)
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["type"], seen["layout"], seen["writable"]), ("ntag213", "blank", True))
        self.assertNotIn(ntag.uid.hex(), json.dumps(module.get_status(0)))
        test(ACTION="WRITE", FILAMENT="QFX00", COLORS="ff0000,00FF00", NAME=1, TAG=seen["tag"])
        result = module.get_status(0)["job"]["result"]
        self.assertTrue(result["verified"])
        self.assertEqual(bytes(ntag.memory[16:32]), box_rfid.qidi_block("QFX00", ["FF0000", "00FF00"]))
        self.assertEqual(self.qidi_read()["data"][:2], b"X\x00")
        # Another printer with that name under another ID gives the slot its own ID.
        self.add_to_library(Mine=entry("QFX07", "Mine"))
        module = self.module(ntag)
        self.assertEqual(self.qidi_read()["data"][:2], b"X\x07")
        # Rewriting without the name clears it, so the ID on the tag counts again.
        test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF")
        self.assertEqual(bytes(ntag.memory[16:64]), box_rfid.qidi_block("QFA90", ["FFFFFF"]) + bytes(32))
        self.add_to_library(Mine=entry("QFX00", "Mine"))
        # A blank MIFARE Classic 1K tag: blocks 4-6, which QIDI's own read takes.
        classic = Tag("classic")
        self.module(classic)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(classic.blocks[4]), box_rfid.qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.qidi_read()["data"], bytes(classic.blocks[4]))
        # A QIDI spool's own tag, in QIDI's original layout and with QIDI's key, is written over.
        spool = Tag("classic", **QIDI_SPOOL)
        self.module(spool)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(spool.blocks[4]), box_rfid.qidi_block("QFA00", ["0000FF"]))
        self.assertEqual(self.qidi_read()["data"], bytes(spool.blocks[4]))
        spool = Tag("classic", block4=QIDI_SPOOL_FF)
        self.module(spool)
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(bytes(spool.blocks[4]), box_rfid.qidi_block("QFA00", ["0000FF"]))
        # Another brand's tag, a Bambu Lab tag, a locked tag, and a QIDI block beside other data are never written.
        for tag in (Tag("ntag", ELEGOO), Tag("ntag", ANYCUBIC), Tag("classic", blocks=BAMBU_BLOCKS, bambu=True),
                    Tag("classic", blocks=BAMBU_BLOCKS, block4=BAMBU_BLOCKS[4]), Tag("classic", key=b"\x12" * 6),
                    Tag("classic", block4=QIDI_SPOOL["block4"], blocks={5: b"\x99" * 16})):
            before = (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()})
            self.module(tag)
            with self.assertRaises(CommandError):
                test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF")
            self.assertEqual(before, (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()}))
        # The operator command writes the slot's own filament with its name, turning an empty slot's
        # spool backward until the tag comes past, and only by hand once filament is fed.
        spool = Tag("ntag", BLANK_NTAG)
        self.module()
        self.printer.jog.on_turn = lambda: setattr(self.reader, "tag", spool)  # the tag comes past
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_WRITE"](gcmd)
        self.assertEqual(bytes(spool.memory[16:64]), box_rfid.qidi_block("QFA90", ["228332"])
                         + box_rfid.name_field("Generic PLA"))
        self.assertEqual(self.printer.jog.moves, [(7, -10.)])
        self.assertIn("Generic PLA", gcmd.messages[-1])
        self.printer.slot7.r_endstop_state = 0
        self.printer.commands["VO_BOX_RFID_WRITE"](Gcmd(SLOT=7, FILAMENT="QFX00", COLORS="000000"))
        self.assertEqual(self.printer.jog.moves, [(7, -10.)])
        self.assertEqual(bytes(spool.memory[16:22]), box_rfid.qidi_block("QFX00", ["000000"])[:6])
        # Limited to one tag, a write leaves every other tag alone.
        other = Tag("ntag", BLANK_NTAG)
        self.module(other)
        with self.assertRaises(CommandError):
            test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", TAG="00000000", SECONDS=1)
        self.assertEqual(bytes(other.memory), BLANK_NTAG.ljust(180, b"\0"))

    def pass_tag_at(self, tag, *ranges):
        """TAG is at the reader while slot 7's spool has turned within any of RANGES (mm, inclusive)."""
        turned = [0.]

        def on_turn():
            turned[0] += box_rfid.TURN_PIECE
            self.reader.tag = tag if any(low <= turned[0] <= high for low, high in ranges) else None
        self.printer.jog.on_turn = on_turn

    def scan(self):
        gcmd = Gcmd(SLOT=7)
        self.printer.commands["VO_BOX_RFID_SCAN"](gcmd)
        return gcmd

    def test_a_scan_turns_an_empty_slots_spool_until_its_tag_comes_past_and_reads_it(self):
        """QIDI's read on insert turns the spool only as far as the filament feeds, and slots whose tag stayed out
        of that arc never read (a Plus 5's 1C and 1D, 2026-12-17 to 2026-12-19). A scan turns the spool on an empty
        slot backward until its tag comes past, stops there, and lets QIDI's own read set the slot."""
        spool = Tag("classic", **QIDI_SPOOL)
        self.module()
        self.pass_tag_at(spool, (300, 320))
        gcmd = self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -300.)])
        self.assertEqual(self.rfid.saved, [("slot7", QIDI_SPOOL["block4"])])
        self.assertEqual(self.printer.events[-1][:2], (box_rfid.SLOT_READ_EVENT, 7))
        self.assertTrue(self.printer.events[-1][2])
        self.assertIn("reads as", gcmd.messages[-1])

    def test_a_scan_that_finds_no_tag_in_a_full_turn_says_to_turn_the_spool_over(self):
        self.module()
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertIn("Turn the spool over", str(raised.exception))
        self.assertEqual(self.rfid.saved, [])

    def test_a_tag_already_at_the_reader_counts_only_once_it_moves(self):
        """A reader serves two slots, so a tag at it before the turn may be the other slot's spool, which doesn't
        turn: it never stops the scan. This spool's own tag, at the reader when the turn starts, leaves and comes
        back a turn later."""
        neighbor = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.module(neighbor)
        self.printer.jog.on_turn = None
        with self.assertRaises(CommandError):
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertEqual(self.rfid.saved, [])

        own = Tag("classic", **QIDI_SPOOL)
        self.module(own)
        self.pass_tag_at(own, (0, 10), (500, 520))
        self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -500.)])
        self.assertEqual(self.rfid.saved, [("slot7", QIDI_SPOOL["block4"])])

    def test_a_tag_at_the_edge_of_the_reader_never_stops_the_scan(self):
        """The other slot's tag at the edge of the reader's field can drop out for a few polls. It counts only once
        it has been gone longer than the spool's own tag takes to come round again, so the scan doesn't stop for it
        and sets nothing from it."""
        neighbor = Tag("classic", uid=bytes.fromhex("0badcafe"), **QIDI_SPOOL)
        self.module(neighbor)
        self.pass_tag_at(neighbor, (0, 100), (160, box_rfid.SCAN_TURN))
        with self.assertRaises(CommandError):
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -box_rfid.SCAN_TURN)])
        self.assertEqual(self.rfid.saved, [])

    def test_a_scan_stops_turning_for_a_read_qidi_starts_and_leaves_it_alone(self):
        """Filament put in the reader's other slot starts QIDI's read there while the spool turns. The turn stops,
        and the scan neither cancels that read nor starts its own."""
        self.module()
        turned = [0.]

        def on_turn():
            turned[0] += box_rfid.TURN_PIECE
            if turned[0] == 100:
                self.rfid.start_rfid_read(self.printer.slot6)
        self.printer.jog.on_turn = on_turn
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -100.)])
        self.assertIn("QIDI started reading slot 2C's tag, so slot 2D's spool stopped turning", str(raised.exception))
        self.assertIs(self.rfid.stepper, self.printer.slot6)
        self.assertIsNotNone(self.rfid.read_rfid_timer)

    def test_a_scan_of_a_blank_tag_points_to_writing_it(self):
        """A blank tag, as a Plus 5's reader 1 found (block 4 all zeros), stops the turn but reads no filament."""
        self.module()
        self.pass_tag_at(Tag("ntag", BLANK_NTAG), (200, 230))
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertEqual(self.printer.jog.moves, [(7, -200.)])
        self.assertIn("VO_BOX_RFID_WRITE SLOT=7", str(raised.exception))
        self.assertEqual(self.rfid.saved, [])

    def test_a_scan_never_turns_a_slot_with_filament(self):
        self.module(Tag("classic", **QIDI_SPOOL))
        self.printer.slot7.r_endstop_state = 0
        with self.assertRaises(CommandError) as raised:
            self.scan()
        self.assertIn("has filament in it", str(raised.exception))
        self.assertEqual((self.printer.jog.moves, self.rfid.saved), ([], []))

    def test_creality_tigertag_and_opentag3d_tags_set_their_filaments(self):
        # Creality: the key from the UID opens sector 1 (as key B here) and the record names Hyper PLA.
        self.assertEqual(box_rfid.creality_key(bytes.fromhex("c0ffee42")), CREALITY_KEY)
        blocks = {4 + i: CREALITY_BLOCKS[16 * i:16 * i + 16] for i in range(3)}
        creality = Tag("classic", key=CREALITY_KEY, block4=blocks[4], blocks=blocks)
        module = self.module(creality)
        hyper = self.library.data["Creality Hyper PLA"]["filament_id"]
        self.assertEqual(self.qidi_read()["data"][:6], hyper[2].encode() + bytes([int(hyper[3:]), 0x11])
                         + bytes.fromhex("ff6600"))
        # A Creality tag is never written over.
        self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, ACTION="SCAN", SECONDS=1))
        self.assertEqual(module.get_status(0)["job"]["tags"][0]["layout"], "creality")
        # TigerTag: Rosa3D, which the database lacks, gives Generic PLA, with the tag's red.
        self.module(Tag("ntag", TIGERTAG))
        self.assertEqual(self.qidi_read()["data"][:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("ff0000"))
        # OpenTag3D: the brand's entry by name, with every color; Bambu Lab is QIDI's Bambu.
        self.add_to_library(**{"Bambu PLA Silk": entry("QFL33", "Bambu")})
        self.module(Tag("ntag", opentag3d("Bambu Lab", "PLA", "Silk", ["112233", "445566"])))
        self.assertEqual(self.qidi_read()["data"][:9], b"L" + bytes([33, 0x12]) + bytes.fromhex("112233445566"))
        self.assertEqual(self.reports(), [])

    def read_pages(self):
        return [frame[1] for frame in self.reader.log if frame[:1] == b"\x30"]

    def test_openspool_tags_set_their_filaments(self):
        """Issue #717: OpenSpool records run past the 128 bytes a slot read took, so the read goes on to the end of a
        JSON NDEF message, and only then; every other tag reads the pages it did."""
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.assertEqual(self.qidi_read()["data"][:6], b"A" + bytes([90, 0x11]) + bytes.fromhex("ffaabb"))
        self.assertEqual(self.read_pages(), list(range(4, 44, 4)))  # 147 bytes from page 4 end on page 40
        for tag in (Tag("ntag", ANYCUBIC), Tag("ntag", opentag3d("Bambu Lab", "PLA", "Silk", ["112233"])),
                    Tag("ntag", BLANK_NTAG), Tag("ntag", ntag215(box_rfid.qidi_block("QFA00", ["FFFFFF"])))):
            self.module(tag)
            self.qidi_read()
            self.assertEqual(self.read_pages(), list(range(4, 36, 4)))
        for path in self.reports():  # the blank tag's
            path.unlink()
        # The Snapmaker U1 extension: a subtype, more colors, with or without "#", and numbers for strings.
        self.module(Tag("ntag", ntag215(openspool(
            protocol="openspool", version="1.0", brand="Bambu", type="PLA", subtype="Silk", color_hex="#EC008C",
            additional_color_hexes=["FF4D0A", "#112233", "445566", "778899"], alpha=255, min_temp=200,
            max_temp=220, bed_min_temp=55, bed_max_temp=60, diameter=1.75, weight=1000))))
        self.assertEqual(self.qidi_read()["data"][:15],
                         b"Z" + bytes([27, 0x14]) + bytes.fromhex("ec008cff4d0a112233445566"))
        # A subtype naming a filament of the brand's, and a tag without a brand, which is Generic's.
        self.add_to_library(**{"QIDI WOOD Rapido": entry("QFA06")})
        self.module(Tag("ntag", ntag215(openspool(protocol="openspool", type="PLA", subtype="WOOD Rapido",
                                                  brand="QIDI", color_hex="8B5A2B"))))
        self.assertEqual(self.qidi_read()["data"][:2], b"A" + bytes([6]))
        self.module(Tag("ntag", ntag215(openspool(protocol="openspool", type="PLA", color_hex="000000"))))
        self.assertEqual(self.qidi_read()["data"][:2], b"A" + bytes([90]))
        self.read_slot()
        self.assertEqual(self.printer.events[-1][4], {"name": "PLA", "vendor": "Generic", "material": "PLA",
                                                     "colors": ["000000"], "format": "openspool"})
        self.assertEqual(self.reports(), [])
        # A tag that leaves mid-read reads as no tag; JSON of another protocol is unknown data.
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.reader.lost_after = 9
        self.assertEqual(self.qidi_read(), {"oid": 21, "status": 0, "data": b""})
        self.module(Tag("ntag", ntag215(openspool(protocol="spoolease", type="PLA", color_hex="000000"))))
        self.assertEqual(self.qidi_read()["data"], bytes(16))
        self.assertEqual([json.loads(path.read_text())["reason"] for path in self.reports()], ["unknown"])
        # A report reads the whole tag and decodes it.
        self.module(Tag("ntag", ntag215(OPENSPOOL_BASIC)))
        self.printer.commands["VO_BOX_RFID_REPORT"](Gcmd(SLOT=7))
        report = json.loads(max(self.reports(), key=lambda p: p.stat().st_mtime_ns).read_text())
        self.assertEqual(report["read"]["decoded"], {"format": "openspool", "brand": "Generic", "material": "PLA",
                                                     "colors": ["FFAABB"]})

    def test_openspool_tags_are_written_to_ntags_with_room_and_read_back(self):
        test = lambda **params: self.printer.commands["VO_BOX_RFID_TEST"](Gcmd(SLOT=7, **params))
        spool = Tag("ntag", ntag215())
        module = self.module(spool)
        gcmd = Gcmd(SLOT=7, FILAMENT="QFZ27", COLORS="ec008c,FF4D0A", FORMAT="OPENSPOOL")
        self.printer.commands["VO_BOX_RFID_WRITE"](gcmd)
        result = module.get_status(0)["job"]["result"]
        self.assertTrue(result["verified"])
        self.assertEqual((module.get_status(0)["job"]["format"], result["reads_as"]), ("openspool", "Bambu PLA Silk"))
        self.assertIn("as OpenSpool", gcmd.messages[-1])
        (_, record_type, payload), = box_rfid.ndef_records(bytes(spool.memory[16:]))
        self.assertEqual(record_type, b"application/json")
        self.assertEqual(json.loads(payload), {
            "protocol": "openspool", "version": "1.0", "type": "PLA", "color_hex": "EC008C", "brand": "Bambu",
            "min_temp": "190", "max_temp": "240", "subtype": "Silk", "additional_color_hexes": ["FF4D0A"]})
        self.assertEqual(self.qidi_read()["data"][:9], b"Z" + bytes([27, 0x12]) + bytes.fromhex("ec008cff4d0a"))
        # An OpenSpool tag is written over in either format.
        test(ACTION="SCAN", SECONDS=1)
        seen, = module.get_status(0)["job"]["tags"]
        self.assertEqual((seen["type"], seen["layout"], seen["writable"]), ("ntag215", "openspool", True))
        test(ACTION="WRITE", FILAMENT="QFA00", COLORS="0000FF", NAME=1)
        self.assertEqual(self.qidi_read()["data"], box_rfid.qidi_block("QFA00", ["0000FF"]))
        # And a QIDI-layout tag in OpenSpool; a filament no entry matches says so.
        self.add_to_library(**{"Mine": {**entry("QFX00", "Mine"), "type": "PEEK"}})
        test(ACTION="WRITE", FILAMENT="QFX00", COLORS="0000FF", FORMAT="OPENSPOOL")
        self.assertIsNone(module.get_status(0)["job"]["result"]["reads_as"])
        self.assertEqual(json.loads(box_rfid.ndef_records(bytes(spool.memory[16:]))[0][2])["brand"], "Mine")
        # A tag that leaves mid-write reads as blank until the write ends, so the next try writes it.
        self.reader.lost_after = len(self.reader.log) + 30
        with self.assertRaises(CommandError):
            test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL", SECONDS=1)
        self.assertEqual(bytes(spool.memory[16:20]), box_rfid.NDEF_EMPTY)
        self.reader.lost_after = None
        test(ACTION="SCAN", SECONDS=1)
        self.assertEqual(module.get_status(0)["job"]["tags"][0]["layout"], "blank")
        test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL")
        self.assertEqual(self.qidi_read()["data"][:2], b"A" + bytes([90]))
        # An NTAG213 has no room, a MIFARE Classic tag holds no NDEF, and lock bits past page 15 stop the write;
        # a QIDI-layout write still fits each of them.
        locked = ntag215()[:0x82 * 4] + b"\x01" + ntag215()[0x82 * 4 + 1:]
        for tag in (Tag("ntag", BLANK_NTAG), Tag("classic"), Tag("ntag", locked)):
            before = (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()})
            module = self.module(tag)
            with self.assertRaises(CommandError):
                test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF", FORMAT="OPENSPOOL")
            self.assertEqual(before, (bytes(tag.memory), {b: bytes(v) for b, v in tag.blocks.items()}))
            refusal = module.get_status(0)["job"]["result"].get("refusal")
            self.assertEqual(refusal, None if tag.memory == bytearray(locked) else "openspool_tag")
            test(ACTION="WRITE", FILAMENT="QFA90", COLORS="FFFFFF")
            self.assertTrue(module.get_status(0)["job"]["result"]["verified"])

    def test_openspool_records_read_back_to_every_shipped_filament(self):
        """The writer puts the rest of a filament's name after its brand and type in subtype, and the reader looks
        for it there, so each filament Valve Oil ships reads back as itself, with room on an NTAG215."""
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database), box_rfid.CATALOG)
        for name, value in entries.items():
            area = box_rfid.openspool_area(name, value, ["FFFFFF"] * 4)
            self.assertLessEqual(len(area), 0x3E * 8, name)
            self.assertEqual(database.match(box_rfid.decode_openspool(area))[1], value["filament_id"], name)

    def test_every_snapmaker_type_and_subtype_sets_a_snapmaker_filament(self):
        """A Snapmaker tag names its filament by type and subtype, and a lookup that missed would fall back to
        another brand's, so each pair the protocol defines finds a Snapmaker filament Valve Oil ships: the one of
        that name, or the brand's plain one of the type."""
        library = json.loads((Path(__file__).parents[3] / "installer/filaments/library.json").read_text())
        entries = {f["name"]: f["entry"] for f in library["filaments"]}
        database = box_rfid.FilamentDatabase(types.SimpleNamespace(
            lookup_object=lambda name, default=None: Library(entries)), str(self.database), box_rfid.CATALOG)
        snapmaker = {name: value["filament_id"] for name, value in entries.items()
                     if value["filament_vendor"] == "Snapmaker"}
        for main, kind in box_rfid.SNAPMAKER_TYPES.items():
            for code, subtype in sorted(box_rfid.SNAPMAKER_SUBTYPES.items()) + [(0, None)]:
                # Block 4: protocol version 1, the MAIN type, the subtype, tray 0, and one color.
                header = bytes.fromhex("0100%02x00%02x0000000100" % (main, code)).ljust(16, b"\0")
                decoded = box_rfid.decode_snapmaker({**SNAPMAKER_BLOCKS, 4: header})
                name, filament_id = database.match(decoded)
                named = "Snapmaker %s" % decoded.material
                expected = named if named in snapmaker else "Snapmaker %s" % kind
                with self.subTest("%s %s" % (kind, subtype)):
                    self.assertEqual(decoded.kind, kind)
                    self.assertEqual((name, filament_id), (expected, snapmaker[expected]))


def fips197_aes128_ecb(key, data, decrypt=False):
    """AES-128-ECB straight from FIPS-197, multiplying in GF(2^8) bit by bit."""
    def gmul(a, b):
        out = 0
        while b:
            if b & 1:
                out ^= a
            a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
            b >>= 1
        return out
    sbox, rsbox = box_rfid.AES_SBOX, box_rfid.AES_RSBOX
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        word = list(words[i - 1])
        if i % 4 == 0:
            word = [sbox[b] for b in word[1:] + word[:1]]
            word[0] ^= rcon
            rcon = gmul(rcon, 2)
        words.append([a ^ b for a, b in zip(words[i - 4], word)])
    round_keys = [sum(words[4 * r:4 * r + 4], []) for r in range(11)]
    mix = ((2, 3, 1, 1), (1, 2, 3, 1), (1, 1, 2, 3), (3, 1, 1, 2))
    unmix = ((14, 11, 13, 9), (9, 14, 11, 13), (13, 9, 14, 11), (11, 13, 9, 14))
    out = b""
    for start in range(0, len(data), 16):
        state = [a ^ b for a, b in zip(data[start:start + 16], round_keys[10 if decrypt else 0])]
        for r in (range(9, -1, -1) if decrypt else range(1, 11)):
            if decrypt:
                state = [rsbox[state[i % 4 + 4 * ((i // 4 - i % 4) % 4)]] for i in range(16)]
                state = [a ^ b for a, b in zip(state, round_keys[r])]
            else:
                state = [sbox[state[i % 4 + 4 * ((i // 4 + i % 4) % 4)]] for i in range(16)]
            if (decrypt and r) or (not decrypt and r < 10):
                matrix = unmix if decrypt else mix
                state = [functools.reduce(operator.xor, (gmul(state[c + k], matrix[row][k]) for k in range(4)))
                         for c in range(0, 16, 4) for row in range(4)]
            if not decrypt:
                state = [a ^ b for a, b in zip(state, round_keys[r])]
        out += bytes(state)
    return out


class CrealityCipherTest(unittest.TestCase):
    def test_creality_keys_and_records_match_fips197_aes(self):
        # Every poll of a Creality, blank, or copied MIFARE tag decrypts in Klipper's main loop, so the cipher uses
        # multiplication tables and remembers recent answers; both must give what AES itself gives.
        rng = random.Random(0xC0FFEE)
        for _ in range(200):
            key, data = rng.randbytes(16), rng.randbytes(48)
            for decrypt in (False, True):
                self.assertEqual(box_rfid.aes128_ecb(key, data, decrypt), fips197_aes128_ecb(key, data, decrypt))
        for _ in range(20):
            uid = rng.randbytes(rng.choice((4, 7)))
            for _ in range(2):
                self.assertEqual(box_rfid.creality_key(uid),
                                 fips197_aes128_ecb(box_rfid.CREALITY_KEYGEN, (uid * 4)[:16])[:6])
        self.assertEqual(box_rfid.creality_key(bytes.fromhex("c0ffee42")), CREALITY_KEY)
        record = box_rfid.decode_creality(CREALITY_BLOCKS, box_rfid.CATALOG)
        for _ in range(2):
            self.assertEqual(box_rfid.decode_creality(bytearray(CREALITY_BLOCKS), box_rfid.CATALOG), record)
        self.assertIsNone(box_rfid.decode_creality(bytes(48), box_rfid.CATALOG))
        self.assertIsNone(box_rfid.decode_creality(bytes(48), box_rfid.CATALOG))


if __name__ == "__main__":
    unittest.main()


class IdentTest(unittest.TestCase):
    def test_another_readers_ident_names_the_tag_as_the_box_does(self):
        """A tag's Spoolman spool is saved by tag_id, so a tag read on the USB reader must hash as it does in a Box
        slot, or its spool would not follow it between them. ident_for builds the Box's select answer."""
        for tag in (Tag("ntag"), Tag("classic")):
            box = Reader(tag).select(None)["data"]
            sak = box_rfid.tag_sak(box)
            built = box_rfid.ident_for(tag.uid, sak)
            self.assertEqual(built, box)
            self.assertEqual(box_rfid.tag_id(built), box_rfid.tag_id(box))
            self.assertEqual(box_rfid.uid_tail(built), box_rfid.uid_tail(box))
            self.assertEqual(box_rfid.uid_bytes(built), tag.uid)
        ten = box_rfid.ident_for(bytes(range(1, 11)), 0x00)
        self.assertEqual(box_rfid.uid_bytes(ten), bytes(range(1, 11)))
        self.assertEqual(box_rfid.tag_sak(ten), 0x00)
        self.assertIsNone(box_rfid.ident_for(b"\x01\x02", 0x00))
