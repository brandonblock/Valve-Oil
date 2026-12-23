#!/usr/bin/env python3
"""Check the open toolhead board (THR) firmware against QIDI's THR image, without a board.

Compares the two data dictionaries, then runs both images from their reset vectors on an emulated STM32F103 and talks
to them over the emulated serial port as Klipper does. A modelled CS1237 is wired to the load cell pins, and can answer
late, answer nonsense, stop answering, or never answer. Give it the open image and the QIDI release the THR manifest
pins. Needs firmware/check-requirements.txt.
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "klipper/klippy"))

import msgproto  # noqa: E402  (Klipper's own message protocol)

STOCK_MANIFEST = ROOT / "firmware/thr-02.02.01.08.json"
APP_BASE, FLASH_END, RAM_BASE = 0x08008000, 0x08020000, 0x20000000
CLOCK = 72_000_000
MS = CLOCK // 1000
WATCHDOG_LIMIT = 500 * MS
USART1, GPIOA, GPIOB, GPIOC, RCC, AFIO, IWDG = (0x40013800, 0x40010800, 0x40010C00, 0x40011000, 0x40021000, 0x40010000,
                                                0x40003000)
ADC1, SPI2, PWR = 0x40012400, 0x40003800, 0x40007000
FLASH_ACR, SYSTICK, ICSR, AIRCR, CYCCNT = 0x40022000, 0xE000E010, 0xE000ED04, 0xE000ED0C, 0xE0001004
SCLK, DOUT = 3, 4  # PB3 and PB4
RETURN = 0x0801FFF0
REASON_HIT, REASON_ERROR, REASON_TIMEOUT = 1, 5, 4  # What QIDI's host module sends
ZERO_COUNTS, HIT_COUNTS = -939_000, -939_000 + 40_000  # 80 microvolts is 34,360 counts
QIDI_CONFIG = 0x3C  # 1280 readings a second, gain 128, channel A
# Stock commands the open image doesn't have, with why no printer needs them (design.md of the change has the full list).
LEFT_OUT = {
    "config_hx711", "query_hx711", "query_hx711_read", "query_hx711_zero", "query_hx711_home_state", "hx711_setup_home",
    "config_static_out", "queue_static_out",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


class Chip:
    """A CS1237 on SCLK and DOUT, following its datasheet and what a Plus 5's THR read from one: a new reading every
    period pulls DOUT low, 27 clocks read it and leave DOUT high, and 46 clocks also carry a register command. It powers
    up at 10 readings a second.

    The chip has a new reading whether or not the last one was read, or is being read. For UPDATE before it, DOUT is
    high and clocks do nothing. The next clock after that shifts out the new reading's first bit."""

    PERIODS = (CLOCK // 10, CLOCK // 40, CLOCK // 640, CLOCK // 1280)
    UPDATE = round(26.13e-6 * CLOCK)  # t8 in the datasheet

    def __init__(self, counts=lambda clock: ZERO_COUNTS, dies_at=None, stuck_low=False, keeps_config=True):
        self.counts, self.dies_at, self.stuck_low, self.keeps_config = counts, dies_at, stuck_low, keeps_config
        self.config, self.edges, self.command, self.incoming = 0x0C, 0, 0, 0
        self.word, self.next_at, self.out, self.updating = 0, self.PERIODS[0], 1, True
        self.high_since, self.driven, self.problems, self.reads, self.cut_short = None, False, [], 0, 0

    def dead(self, clock: int) -> bool:
        return self.dies_at is not None and clock >= self.dies_at

    def period(self) -> int:
        return self.PERIODS[(self.config >> 4) & 3]

    def advance(self, clock: int) -> None:
        while clock >= self.next_at - self.UPDATE:
            if not self.updating:
                self.updating, self.out = True, 1
                self.reads += self.edges == 27  # 27 clocks and no 28th were a read
                self.cut_short += self.edges not in (0, 27)
            if clock < self.next_at:
                break
            self.word = ((self.counts(self.next_at) & 0xFFFFFF) << 3) | 1
            self.updating, self.out, self.edges, self.command = False, 0, 0, 0
            self.next_at += self.period()

    def level(self, clock: int) -> int:
        if self.dead(clock):
            return 1  # Pulled up
        if self.stuck_low:
            return 0
        self.advance(clock)
        return self.out

    def drives(self) -> bool:
        return not 29 <= self.edges < (46 if self.command == 0x65 else 37)

    def sclk(self, clock: int, high: bool, driven: int | None) -> None:
        """An SCLK edge, with the level the board drives DOUT to, or None when it is an input."""
        if self.dead(clock) or self.stuck_low:
            return
        self.advance(clock)
        if not high:
            if self.high_since is not None and clock - self.high_since > CLOCK // 10_000:
                self.problems.append("SCLK stayed high for 100us, which powers the chip down")
            if not self.updating:
                if self.edges >= 29 and driven is not None:
                    if 30 <= self.edges <= 36:
                        self.command = (self.command << 1) | driven
                    elif 38 <= self.edges <= 45:
                        self.incoming = (self.incoming << 1) | driven
                if self.edges == 46:
                    self.finish(clock)
            self.high_since = None
            return
        self.high_since = clock
        if self.updating or self.edges == 46:
            return
        self.edges += 1
        if self.edges <= 27:
            self.out = (self.word >> (27 - self.edges)) & 1
        elif self.edges == 28:
            self.command = self.incoming = 0
        elif 38 <= self.edges <= 45 and self.command == 0x56:
            self.out = (self.config >> (45 - self.edges)) & 1
        elif self.edges == 46:
            self.out = 1

    def finish(self, clock: int) -> None:
        self.reads += 1
        self.edges = 27
        if self.command == 0x65 and self.keeps_config:
            self.config = self.incoming & 0x7F
            self.next_at = clock + self.period()
        self.command = 0


class Shutdown(Exception):
    pass


class Board:
    """One THR image running from its reset vector. Interrupts are taken between short runs of instructions."""

    def __init__(self, image: bytes, chip: Chip, reset_flags: int = 0x0C000000, bootloader: bytes = b""):
        import unicorn
        from unicorn import arm_const

        self.u, self.a, self.image, self.chip = unicorn, arm_const, image, chip
        self.clock, self.tx, self.rx = 0, bytearray(), []
        self.systick_at, self.pending, self.sleeping, self.nested = None, False, False, None
        self.watchdog_fed, self.watchdog_gap, self.watchdog_on = 0, 0, False
        self.messages, self.parser, self.seq, self.idle_clock = [], msgproto.MessageParser(), 0, 0
        self.reset_request = None
        self.writes: list[tuple[int, int]] = []  # Peripheral registers
        self.voltage = lambda channel, conversion: 0  # What the converter finds, by channel and conversion number
        self.conversions = 0
        uc = self.uc = unicorn.Uc(unicorn.UC_ARCH_ARM, unicorn.UC_MODE_THUMB | unicorn.UC_MODE_MCLASS)
        uc.mem_map(0x08000000, 0x20000)
        uc.mem_write(APP_BASE, image)
        uc.mem_map(RAM_BASE, 0x8000)
        uc.mem_map(0x40000000, 0x30000)
        uc.mem_map(0x1FFFF000, 0x1000)
        uc.mem_map(0xE0000000, 0x100000)
        for address, value in ((RCC + 0x24, reset_flags), (USART1, 0xC0), (GPIOA, 0x44444444), (GPIOA + 4, 0x44444444),
                               (GPIOB, 0x44444444), (GPIOB + 4, 0x44444444), (GPIOC, 0x44444444),
                               (GPIOC + 4, 0x44444444)):
            self.write(address, value)
        for low, high in ((0x40000000, 0x4002FFFF), (0xE0000000, 0xE00FFFFF)):
            uc.hook_add(unicorn.UC_HOOK_MEM_READ, self.on_read, begin=low, end=high)
            uc.hook_add(unicorn.UC_HOOK_MEM_WRITE, self.on_write, begin=low, end=high)
        for offset in range(0, len(image) - 1, 2):
            if image[offset:offset + 2] == b"\x30\xbf":
                uc.hook_add(unicorn.UC_HOOK_CODE, self.on_wfi, begin=APP_BASE + offset, end=APP_BASE + offset)
        self.started, self.app_entry = None, struct.unpack_from("<I", image, 4)[0]
        uc.hook_add(unicorn.UC_HOOK_CODE, self.on_start, begin=self.app_entry & ~1, end=self.app_entry & ~1)
        self.vectors = bootloader or image  # Whose interrupts run
        if bootloader:
            uc.mem_write(0x08000000, bootloader)
        stack, entry = struct.unpack_from("<II", self.vectors)
        uc.reg_write(arm_const.UC_ARM_REG_SP, stack)
        self.pc = entry | 1

    def write(self, address: int, value: int) -> None:
        self.uc.mem_write(address, struct.pack("<I", value & 0xFFFFFFFF))

    def read(self, address: int) -> int:
        return struct.unpack("<I", self.uc.mem_read(address, 4))[0]

    def on_wfi(self, uc, address, size, data):
        self.sleeping = True
        uc.emu_stop()

    def on_start(self, uc, address, size, data):
        self.vectors = self.image
        if self.started is None:
            self.started = len(self.writes)

    def dout_driven(self) -> int | None:
        if not (self.read(GPIOB) >> (4 * DOUT)) & 3:
            return None
        return (self.read(GPIOB + 0x0C) >> DOUT) & 1

    def on_read(self, uc, access, address, size, value, data):
        if address == CYCCNT:
            self.clock += 8
            self.write(CYCCNT, self.clock)
        elif address == USART1:
            self.write(USART1, 0xC0 | (0x20 if self.rx else 0))
        elif address == USART1 + 4:
            self.write(USART1 + 4, self.rx.pop(0) if self.rx else 0)
        elif address == RCC:
            on = self.read(RCC)
            self.write(RCC, on | ((on & 0x01010001) << 1))
        elif address == RCC + 4:
            wanted = self.read(RCC + 4)
            self.write(RCC + 4, (wanted & ~0xC) | ((wanted & 3) << 2))
        elif address == PWR + 4:
            self.write(PWR + 4, self.read(PWR) & 0x30000)  # A GD32F303 power mode the bootloader waits for
        elif address & ~3 == GPIOB + 8:
            driven = self.dout_driven()
            level = self.chip.level(self.clock) if driven is None else driven
            self.write(GPIOB + 8, (self.read(GPIOB + 0x0C) & ~(1 << DOUT)) | (level << DOUT))
        elif address == ADC1 + 8:
            self.write(ADC1 + 8, self.read(ADC1 + 8) & ~0xC)  # Calibration ends at once
        elif address == SPI2 + 8:
            self.write(SPI2 + 8, 0x3)  # So does a transfer

    def on_write(self, uc, access, address, size, value, data):
        value &= (1 << (8 * size)) - 1
        if address < 0x40030000:
            self.writes.append((address, value))
        if address == CYCCNT:
            self.clock = value
        elif address == USART1 + 4:
            self.tx.append(value & 0xFF)
        elif address == ADC1 + 8 and value & (1 << 22):
            self.write(ADC1 + 0x4C, self.voltage(self.read(ADC1 + 0x34) & 0x1F, self.conversions))
            self.conversions += 1
            self.write(ADC1, 0x12)  # And a conversion
        elif address == SYSTICK + 8:
            load = self.read(SYSTICK + 4) & 0xFFFFFF
            self.systick_at = self.clock + load + 1 if load else None
        elif address == ICSR:
            self.pending = self.pending or bool(value & (1 << 26))
        elif address == AIRCR and value & 4:
            self.reset_request = value
            uc.emu_stop()
        elif address == IWDG:
            if self.watchdog_on:
                self.watchdog_gap = max(self.watchdog_gap, self.clock - self.watchdog_fed)
            self.watchdog_on, self.watchdog_fed = True, self.clock
        elif address in (GPIOA + 0x10, GPIOB + 0x10, GPIOC + 0x10, GPIOB + 0x14):
            port = address & ~0x3FF
            before = self.read(port + 0x0C)
            if address & 0xFF == 0x14:
                after = before & ~value
            else:
                after = (before & ~(value >> 16)) | (value & 0xFFFF)
            self.write(port + 0x0C, after)
            if port == GPIOB and (before ^ after) >> SCLK & 1:
                driven = self.dout_driven()
                if driven is not None and self.chip.drives() and not self.chip.dead(self.clock):
                    self.chip.problems.append(f"The board drove DOUT after clock {self.chip.edges}")
                self.chip.sclk(self.clock, bool(after >> SCLK & 1), driven)

    def interrupt(self) -> int | None:
        """The vector to take now, serial first as both images prioritise it."""
        if self.uc.reg_read(self.a.UC_ARM_REG_PRIMASK) & 1 or self.nested:
            return None
        control = self.read(USART1 + 0x0C)
        if (self.rx and control & 0x20) or control & 0x80:
            return 16 + 37
        if self.systick_at is not None and self.clock >= self.systick_at:
            load = self.read(SYSTICK + 4) & 0xFFFFFF
            self.systick_at, self.pending = self.clock + load + 1 if load else None, True
        if self.pending:
            self.pending = False
            return 15
        return None

    def registers(self) -> list[int]:
        a = self.a
        return [a.UC_ARM_REG_SP, a.UC_ARM_REG_LR, a.UC_ARM_REG_XPSR] + [getattr(a, f"UC_ARM_REG_R{n}") for n in range(13)]

    def run(self, cycles: int) -> None:
        """Run for a number of clock cycles."""
        until, a = self.clock + cycles, self.a
        while self.clock < until:
            if self.sleeping and not self.interrupt_due():
                step = min(until, self.systick_at if self.systick_at is not None else until)
                self.clock = max(self.clock, step)
                if self.clock >= until:
                    break
                continue
            vector = self.interrupt()
            if vector is not None:
                self.sleeping = False
                self.nested = (self.pc, [(reg, self.uc.reg_read(reg)) for reg in self.registers()])
                self.uc.reg_write(a.UC_ARM_REG_LR, RETURN | 1)
                self.pc = struct.unpack_from("<I", self.vectors, 4 * vector)[0]
            self.uc.emu_start(self.pc | 1, RETURN, count=100)
            self.clock += 110
            self.pc = self.uc.reg_read(a.UC_ARM_REG_PC)
            if self.pc == RETURN:
                self.pc, saved = self.nested
                self.nested = None
                for reg, value in saved:
                    self.uc.reg_write(reg, value)
            elif self.sleeping:
                self.nested = None  # A shutdown in an interrupt goes back to the main loop
                self.pc += 2

    def interrupt_due(self) -> bool:
        control = self.read(USART1 + 0x0C)
        return bool((self.rx and control & 0x20) or control & 0x80 or self.pending
                    or (self.systick_at is not None and self.clock >= self.systick_at))

    # The host's side of the serial port

    def collect(self) -> list[dict]:
        found = []
        while True:
            while self.tx and self.tx[0] == 0x7E:
                del self.tx[0]
            length = self.parser.check_packet(self.tx) if self.tx else 0
            if length <= 0:
                require(length == 0, f"The board sent a broken block: {bytes(self.tx[:64])!r}")
                break
            block = bytes(self.tx[:length])
            del self.tx[:length]
            if length > msgproto.MESSAGE_MIN:
                pos = msgproto.MESSAGE_HEADER_SIZE
                while pos < length - msgproto.MESSAGE_TRAILER_SIZE:
                    msgid, _ = self.parser.msgid_parser.parse(block, pos)
                    message = self.parser.messages_by_id.get(msgid, self.parser.unknown)
                    params, pos = message.parse(block, pos)
                    params["#name"], params["#clock"] = message.name, self.clock
                    found.append(params)
        self.messages += found
        return found

    def send(self, *commands: str, gap: int = MS) -> None:
        for command in commands:
            payload = self.parser.create_command(command)
            block = [msgproto.MESSAGE_MIN + len(payload), msgproto.MESSAGE_DEST | self.seq, *payload]
            self.rx += [*block, *msgproto.crc16_ccitt(block), msgproto.MESSAGE_SYNC]
            self.seq = (self.seq + 1) & msgproto.MESSAGE_SEQ_MASK
            self.run(gap)

    def ask(self, command: str, reply: str, limit: int = 400 * MS) -> dict:
        start = len(self.messages)
        self.send(command)
        end = self.clock + limit
        while True:
            self.collect()
            for message in self.messages[start:]:
                if message.get("#name") == "shutdown":
                    raise Shutdown(message["static_string_id"], message["#clock"])
                if message.get("#name") == reply:
                    return message
            require(self.clock < end, f"No {reply} for `{command}`")
            self.run(MS // 2)

    def shutdown_reason(self) -> str | None:
        self.collect()
        return next((m["static_string_id"] for m in self.messages if m.get("#name") == "shutdown"), None)

    def outputs(self) -> list[tuple]:
        """What the board reported with output() since this was last asked, as (text, events, worst lateness)."""
        self.collect()
        found, self.messages = [m["#msg"] for m in self.messages if m["#name"] == "#output"], []
        reports = [re.fullmatch(r"(.*), events=(\d+) worst_late_us=(\d+)", text) for text in found]
        return [(match[1], int(match[2]), int(match[3])) if match else (text,) for match, text in zip(reports, found)]

    def connect(self) -> bytes:
        self.run(5 * MS)
        data = b""
        while True:
            chunk = self.ask(f"identify offset={len(data)} count=40", "identify_response")["data"]
            data += bytes(chunk)
            if len(chunk) < 40:
                break
        self.parser = msgproto.MessageParser()
        self.parser.process_identify(data)
        return data

    def configure(self, *extra: str) -> None:
        self.send("allocate_oids count=6", "config_cs1237 oid=0 dout_pin=PB4 sclk_pin=PB3", "config_trsync oid=1", *extra,
                  "finalize_config crc=1")
        state = self.ask("get_config", "config")
        require(state["is_config"] == 1 and not state["is_shutdown"], "The board refused its configuration")

    def begin(self) -> int:
        return self.ask(f"query_cs1237_begin oid=0 config={QIDI_CONFIG}", "query_cs1237_begin_read", 1000 * MS)["config"]

    def zero(self) -> int:
        return struct.unpack("<i", self.ask("query_cs1237_zero oid=0", "query_cs1237_zero_read")["data"])[0]

    def home(self, threshold: int = 80, lead: int = 20 * MS, expire: int = 2000 * MS, gap: int = MS,
             report_ticks: int = 10 * MS, age: int = 0) -> int:
        """Start homing as QIDI's host module does, and return the clock it counts from. The board gets that clock `age`
        ticks older."""
        start = self.clock + lead
        self.send(f"trsync_start oid=1 report_clock={start & 0xFFFFFFFF} report_ticks={report_ticks}"
                  f" expire_reason={REASON_TIMEOUT}",
                  f"trsync_set_timeout oid=1 clock={(start + expire) & 0xFFFFFFFF}", "query_cs1237 oid=0 rest_ticks=3600",
                  f"cs1237_setup_home oid=0 clock={(start - age) & 0xFFFFFFFF} threshold={threshold} trsync_oid=1"
                  f" trigger_reason={REASON_HIT} error_reason={REASON_ERROR} filter=90", gap=gap)
        return start

    def homing_result(self, limit: int) -> tuple[int, int] | None:
        """The trsync's reason and when the host heard it, or None."""
        end, start = self.clock + limit, len(self.messages)
        while self.clock < end:
            self.run(MS)
            self.collect()
            for message in self.messages[start:]:
                if message.get("#name") == "trsync_state" and not message["can_trigger"]:
                    return message["trigger_reason"], message["#clock"]
        return None

    def end_homing(self) -> int:
        self.send("cs1237_setup_home oid=0 clock=0 threshold=0 trsync_oid=0 trigger_reason=0 error_reason=0 filter=0")
        state = self.ask("query_cs1237_home_state oid=0", "cs1237_home_state")
        self.send("query_cs1237 oid=0 rest_ticks=0")
        require(not state["homing"], "Homing was still armed after the host ended it")
        return state["trigger_clock"]


def ready_board(image: bytes, chip: Chip, *extra: str) -> Board:
    board = Board(image, chip)
    board.connect()
    board.configure(*extra)
    require(board.begin() == QIDI_CONFIG, "The chip didn't take QIDI's configuration")
    require(board.zero() == ZERO_COUNTS & 0xFFFFFF, "The zero isn't the reading at rest")
    return board


def finish(board: Board, ours: bool = True) -> None:
    require(board.shutdown_reason() is None, f"The board shut down with {board.shutdown_reason()}")
    require(not ours or not board.chip.problems, "; ".join(sorted(set(board.chip.problems))))
    require(board.watchdog_on and board.watchdog_gap < WATCHDOG_LIMIT, "The board left its watchdog too long")


def step_at(clock: int, counts: int = HIT_COUNTS):
    return lambda now: counts if now >= clock else ZERO_COUNTS


def check_dictionaries(stock: msgproto.MessageParser, image: msgproto.MessageParser) -> None:
    def formats(parser, kind):
        return {fmt.split()[0]: fmt for _, msgtype, fmt in parser.get_messages() if msgtype == kind}

    for kind in ("command", "response"):
        ours, theirs = formats(image, kind), formats(stock, kind)
        missing = sorted(set(theirs) - set(ours))
        changed = sorted(name for name in set(theirs) & set(ours) if theirs[name] != ours[name])
        print(f"{kind}s: {len(theirs)} in QIDI's image, {len(set(theirs) & set(ours)) - len(changed)} the same here")
        print("  not here:", ", ".join(missing) or "none")
        require(not changed, f"{kind}s with another format: {changed}")
        require(kind != "command" or set(missing) <= LEFT_OUT, f"Commands missing: {sorted(set(missing) - LEFT_OUT)}")
    ours, theirs = image.get_constants(), stock.get_constants()
    for name in sorted(set(ours) | set(theirs)):
        if ours.get(name) != theirs.get(name):
            print(f"  constant {name}: {theirs.get(name)} in QIDI's image, {ours.get(name)} here")
    for name in ("CLOCK_FREQ", "SERIAL_BAUD", "ADC_MAX", "PWM_MAX", "RECEIVE_WINDOW", "STATS_SUMSQ_BASE", "BUS_PINS_spi2",
                 "RESERVE_PINS_serial", "STEPPER_BOTH_EDGE"):
        require(ours[name] == theirs[name], f"{name} differs from QIDI's image")
    for name in ("spi_bus", "i2c_bus", "thermocouple_type", "pin"):
        require(image.get_enumerations()[name] == stock.get_enumerations()[name], f"{name} differs from QIDI's image")


REGISTERS = {
    "RCC_CR": RCC, "RCC_CFGR": RCC + 4, "RCC_AHBENR": RCC + 0x14, "RCC_APB2ENR": RCC + 0x18, "RCC_APB1ENR": RCC + 0x1C,
    "FLASH_ACR": FLASH_ACR, "AFIO_MAPR": AFIO + 4, "USART1_BRR": USART1 + 8, "USART1_CR1": USART1 + 0x0C,
    "GPIOB_CRL": GPIOB, "IWDG_PR": IWDG + 4, "IWDG_RLR": IWDG + 8, "SYSTICK_CTRL": SYSTICK,
}


class Checks:
    """Each check_ method describes what it saw, or raises. `stock` is QIDI's image, to compare with."""

    def __init__(self, stock: bytes, image: bytes, bootloaders: list[bytes]):
        self.stock, self.image, self.bootloaders = stock, image, bootloaders

    def both(self, scenario):
        return scenario(self.stock), scenario(self.image)

    def check_1_size(self) -> str:
        stack, entry = struct.unpack_from("<II", self.image)
        stock_stack = struct.unpack_from("<I", self.stock)[0]
        require(APP_BASE < entry < APP_BASE + len(self.image), "The image isn't linked at QIDI's application address")
        require(APP_BASE + len(self.image) <= FLASH_END, "The image is larger than the application's flash")
        require(stack == stock_stack, f"The stack starts at {stack:#x}, and QIDI's at {stock_stack:#x}")
        return (f"{len(self.image)} bytes at {APP_BASE:#x} of the {FLASH_END - APP_BASE} there, QIDI's is"
                f" {len(self.stock)}; both use RAM up to {stack:#x}")

    def check_2_boot_and_dictionary(self) -> str:
        boards = []
        for image in (self.stock, self.image):
            board = Board(image, Chip())
            board.connect()
            board.configure()
            boards.append(board)
        check_dictionaries(*(board.parser for board in boards))
        slots = [board.ask("get_config", "config")["move_count"] for board in boards]
        return f"{boards[1].parser.version} answered identify over serial, move queue {slots[1]} against QIDI's {slots[0]}"

    def check_3_registers(self) -> str:
        """The clock, flash, serial, and watchdog setup each image leaves."""
        def registers(image):
            board = Board(image, Chip())
            board.connect()
            board.configure()
            return {name: board.read(address) for name, address in REGISTERS.items()}
        stock, ours = self.both(registers)
        differ = [f"{name} {stock[name]:#x} is {ours[name]:#x} here" for name in REGISTERS if stock[name] != ours[name]]
        for name in ("RCC_CFGR", "FLASH_ACR", "USART1_BRR", "AFIO_MAPR"):
            require(stock[name] == ours[name], "; ".join(differ))
        return "; ".join(differ) or "the same as QIDI's"

    def check_4_boot_reason(self) -> str:
        def reason(image):
            board = Board(image, Chip(), reset_flags=0x24000000)
            board.connect()
            reply = board.ask("get_boot_reason", "send_boot_reason")
            return reply["flag"], reply["reg"]
        stock, ours = self.both(reason)
        require(stock == ours, f"QIDI's image answers {stock} and this one {ours}")
        return f"both answer {ours}"

    def check_4_reset(self) -> str:
        """The transfer tools reach QIDI's bootloader by asking the application to reset the board."""
        def reset(image):
            board = Board(image, Chip())
            board.connect()
            start = len(board.writes)
            board.send("reset")
            return board.reset_request, [write for write in board.writes[start:]
                                         if write[0] != IWDG and not USART1 <= write[0] < USART1 + 0x400]
        stock, ours = self.both(reset)
        require(ours[0] == 0x05FA0004, f"`reset` wrote {ours[0]} to the reset register")
        require(stock == ours, f"QIDI's image did {stock} and this one {ours}")
        return "`reset` resets the board as QIDI's image does"

    def check_5_heater_pin(self) -> str:
        """The MAX6675's SPI bus must leave the heater's PB15 alone."""
        def used(image):
            board = Board(image, Chip())
            board.connect()
            board.configure("config_digital_out oid=2 pin=PB15 value=0 default_value=0 max_duration=0",
                            "config_spi oid=3 pin=PB12 cs_active_high=0",
                            "spi_set_bus oid=3 spi_bus=spi2 mode=0 rate=4000000")
            board.ask("spi_transfer oid=3 data=0000", "spi_transfer_response")
            return board.read(GPIOB + 4) >> 28, [write for write in board.writes if SPI2 <= write[0] < SPI2 + 0x400]
        stock, ours = self.both(used)
        require(ours[0] & 0b1100 == 0, f"spi2 took PB15 (mode {ours[0]:#x})")
        require(stock == ours, f"QIDI's image gave {stock} and this one {ours}")
        return "PB15 stays a plain output, and SPI2 is set up as QIDI's image does"

    def analog(self, image: bytes, pin: str, voltage) -> Board:
        """A board that has started reading a pin as Klipper does, with the Smart 5's hotend limits (0 to 315 C)."""
        board = Board(image, Chip())
        board.voltage = voltage
        board.connect()
        board.configure(f"config_analog_in oid=2 pin={pin}")
        board.send(f"query_analog_in oid=2 clock={board.clock + 20 * MS} sample_ticks={MS} sample_count=8"
                   f" rest_ticks={300 * MS} min_value=640 max_value=32240 range_check_count=4")
        return board

    def check_5_chip_temperature(self) -> str:
        """The converter's only use on a printer with a thermocouple hotend."""
        def used(image):
            board = self.analog(image, "ADC_TEMPERATURE", lambda channel, conversion: 1746 + 200 * (conversion == 3))
            board.run(400 * MS)
            finish(board, image is self.image)
            return ([m["value"] for m in board.messages if m["#name"] == "analog_in_state"],
                    [write for write in board.writes if ADC1 <= write[0] < ADC1 + 0x400])
        stock, ours = self.both(used)
        require(ours[0] == [8 * 1746 + 200, 8 * 1746], f"The readings are {ours[0]}")
        require(stock == ours, f"QIDI's image gave {stock} and this one {ours}")
        return f"the same readings, and the same {len(ours[1])} writes to the converter, as QIDI's image"

    def check_5_thermistor(self) -> str:
        """The Smart 5 reads its hotend thermistor on PA4, where about 0.6% of conversions hit a spike of up to 290
        counts either way."""
        spikes = {1: 290, 3: -290, 8: 120, 23: -290, 24: 290, 40: -40}

        def readings(image):
            board = self.analog(image, "PA4", lambda channel, conversion: 3500 + spikes.get(conversion, 0))
            board.run(1000 * MS)
            finish(board, image is self.image)
            return [m["value"] - 8 * 3500 for m in board.messages if m["#name"] == "analog_in_state"]
        stock, ours = self.both(readings)
        require(any(stock), "The spikes didn't reach QIDI's image, so this shows nothing")
        require(len(ours) == len(stock) and not any(ours), f"Spikes moved the readings by {ours}")
        return f"{len(ours)} readings with spikes are exact, and QIDI's image is off by up to {max(map(abs, stock))}"

    def check_5_thermistor_fault(self) -> str:
        """A shorted or open thermistor shuts the board down at the fourth reading, as with QIDI's image."""
        notes = []
        for name, level in (("shorted", 0), ("open", 4095)):
            def stopped(image, level=level):
                board = self.analog(image, "PA4", lambda channel, conversion: 3500)
                board.run(100 * MS)
                fault = board.clock
                board.voltage = lambda channel, conversion: level
                while board.shutdown_reason() is None:
                    require(board.clock - fault < 2000 * MS, f"{name}: the board kept going")
                    board.run(MS // 20)
                return (board.clock - fault) / MS
            stock, ours = self.both(stopped)
            require(ours - stock < 0.5, f"{name}: {ours:.2f} ms to shut down, and QIDI's image takes {stock:.2f}")
            notes.append(f"{name} in {ours:.2f} ms (QIDI's {stock:.2f})")
        return ", ".join(notes)

    def check_6_readings(self) -> str:
        def replies(image):
            board = ready_board(image, Chip())
            found = [bytes(board.ask(command, reply)["data"]) for command, reply in (
                ("query_cs1237_zero oid=0", "query_cs1237_zero_read"),
                ("query_cs1237_zero_read_only oid=0", "query_cs1237_zero_read_o"),
                ("query_cs1237_read oid=0 reg=0 read_len=0", "query_cs1237_data"))]
            found.append(board.ask("query_cs1237_config_r oid=0", "query_cs1237_zero_config_read")["config"])
            finish(board, image is self.image)
            return found
        stock, ours = self.both(replies)
        require(stock == ours, f"QIDI's image answers {stock} and this one {ours}")
        return "configuration, zero, and readings are the same bytes as QIDI's"

    def check_7_first_reading(self) -> str:
        """A reading asked for before there has been one, which QIDI's image answers with no data."""
        def first(image):
            board = Board(image, Chip())
            board.connect()
            board.configure()
            return len(board.ask("query_cs1237_read oid=0 reg=0 read_len=0", "query_cs1237_data")["data"])
        stock, ours = self.both(first)
        require(ours == 4, f"The reply holds {ours} bytes")
        return f"{ours} bytes, and {stock} from QIDI's image"

    def check_8_homing_hit(self) -> str:
        notes = []
        for name, counts in (("pushed up", HIT_COUNTS), ("pushed down", ZERO_COUNTS - 40_000)):
            delays = []
            for image in (self.stock, self.image):
                chip = Chip()
                board = ready_board(image, chip)
                hit = board.home() + 100 * MS
                chip.counts = step_at(hit, counts)
                result = board.homing_result(300 * MS)
                require(result is not None and result[0] == REASON_HIT, f"{name}: the trsync got {result}")
                delays.append(((board.end_homing() - hit) & 0xFFFFFFFF) / MS)
                finish(board, image is self.image)
            require(0 <= delays[1] < 1, f"{name}: the trigger came {delays[1]:.2f} ms after contact")
            notes.append(f"{name} {delays[1]:.2f} ms after contact (QIDI's {delays[0]:.2f})")
        return ", ".join(notes)

    def check_9_homing_no_hit(self) -> str:
        """Contact before the homing clock, or below the threshold, doesn't trigger."""
        chip = Chip()
        board = ready_board(self.image, chip)
        start = board.home(lead=60 * MS)
        chip.counts = lambda now: HIT_COUNTS if now < start - 10 * MS else ZERO_COUNTS + 34_000
        result = board.homing_result(300 * MS)
        require(result is None, f"The trsync got {result}")
        board.end_homing()
        finish(board)
        return "readings before the start clock and 0.8 microvolts under the threshold don't trigger"

    def check_9_long_homing(self) -> str:
        """A first touch from a low bed moves for longer than the 29.8 s that two 32-bit clocks compare right for. A
        homing clock sent 29.6 s old is what the board has that far into the move."""
        age, notes = 29_600 * MS, []
        for name, image, reason in (("contact", self.stock, REASON_HIT), ("contact", self.image, REASON_HIT),
                                    ("a dead chip", self.image, REASON_ERROR)):
            chip = Chip()
            board = ready_board(image, chip)
            at = board.home(age=age) + 500 * MS
            if reason == REASON_HIT:
                chip.counts = step_at(at)
            else:
                chip.dies_at = at
            result = board.homing_result(800 * MS)
            require(result is not None and result[0] == reason, f"{name} 30.1 s into a move: the trsync got {result}")
            took = (result[1] - at) / MS
            require(took < 15, f"{name} 30.1 s into a move stopped it after {took:.0f} ms")
            board.end_homing()
            finish(board, image is self.image)
            notes.append(f"{name} {took:.0f} ms" + " on QIDI's image" * (image is self.stock))
        return "30.1 s into a move, it stops on " + ", ".join(notes)

    def failure(self, chip: Chip, fail, image: bytes) -> float | None:
        """Milliseconds from a failure 100 ms into homing until the trsync triggers with the error reason."""
        board = ready_board(image, chip)
        at = board.home() + 100 * MS
        fail(chip, at)
        result = board.homing_result(400 * MS)
        if result is None:
            return None
        require(result[0] == REASON_ERROR, f"The trsync got {result}")
        board.end_homing()
        require(board.shutdown_reason() is None, "The board shut down")
        return (result[1] - at) / MS

    def check_a_homing_failures(self) -> str:
        """A chip that fails while Z homes stops the move, which QIDI's host module reports as a sensor error."""
        def dies(chip, at):
            chip.dies_at = at
        def slows(chip, at):  # A power dip puts the chip back to 10 readings a second
            chip.counts = lambda now: (setattr(chip, "config", 0x0C) if now >= at else None) or ZERO_COUNTS
        def reads(counts):
            def fail(chip, at):
                chip.counts = step_at(at, counts)
            return fail
        notes = []
        for name, fail in (("stops answering", dies), ("resets itself", slows), ("reads only 0", reads(0)),
                           ("reads only 1s", reads(-1)), ("reads its limit", reads(0x7FFFFF))):
            took = self.failure(Chip(), fail, self.image)
            require(took is not None and took < 15, f"{name}: homing went on for {took} ms")
            notes.append(f"{name} {took:.0f} ms")
        require(self.failure(Chip(), dies, self.stock) is None, "QIDI's image also stops when the chip stops answering")
        return ", ".join(notes) + "; QIDI's image goes on homing when the chip stops answering"

    def check_b_misread(self) -> str:
        """One reading that goes away under the read isn't contact."""
        chip = Chip()
        board = ready_board(self.image, chip)
        at, spoiled = board.home() + 100 * MS, []
        plain = chip.sclk

        def sclk(clock, high, driven):
            if high and clock > at and chip.edges == 9 and len(spoiled) < 3:
                spoiled.append(clock)
                chip.word = 0xFFFFFFFF
            plain(clock, high, driven)
        chip.sclk = sclk
        result = board.homing_result(200 * MS)
        require(len(spoiled) == 3 and result is None, f"The trsync got {result}")
        board.end_homing()
        finish(board)
        return "readings spoiled part way through are dropped"

    def check_b_out_of_step(self) -> str:
        """The chip's next reading comes whether or not the last was read. A read that starts just before it holds
        parts of both, or ones. A Plus 5's THR sent these four among 200 readings each of open-valve-oil.1 and of QIDI's
        image, which has the last."""
        fields, period, one_shots, starts = (0xED7FFF, 0xFFFED4, 0xFFFFB5, 0xEFFFFF), Chip.PERIODS[3], 2000, 300
        rest = 0xED4AB2  # What that load cell read at rest

        def board_at_rest(image):
            chip = Chip(lambda clock: rest)
            board = Board(image, chip)
            board.connect()
            board.configure()
            board.begin()
            return board

        def value(message):
            return int.from_bytes(message["data"][:3], "little")

        def single(image):
            """One reading at a time, at every phase of the chip's period."""
            board, spoiled = board_at_rest(image), []
            board.ask("query_cs1237_zero oid=0", "query_cs1237_zero_read")
            for phase in range(one_shots):
                board.run(phase * 259 % period)
                reading = value(board.ask("query_cs1237_read oid=0 reg=0 read_len=0", "query_cs1237_data"))
                spoiled += [reading] * (reading != rest)
                board.messages.clear()
            finish(board, image is self.image)
            return spoiled

        def zeros(image):
            board = board_at_rest(image)
            for phase in range(starts // 2):
                board.run(phase * 259 % period)
                zero = value(board.ask("query_cs1237_zero oid=0", "query_cs1237_zero_read"))
                require(zero == rest, f"A zero was {zero:#x}")
                board.messages.clear()
            finish(board, image is self.image)

        def homing(image, lead, stall=0.0):
            """How often homing ends with nothing on the nozzle, from `lead` before homing counts readings, and with the
            board's main loop held up for `stall` ms, so that a read starts late."""
            board, ended = board_at_rest(image), 0
            board.ask("query_cs1237_zero oid=0", "query_cs1237_zero_read")
            for phase in range(starts):
                board.run(MS + phase * 259 % period)
                board.home(lead=lead, gap=0, report_ticks=0)
                if stall:
                    board.run(lead + 2 * MS + phase * 259 % period)
                    while board.chip.high_since is not None:
                        board.run(200)  # Not while SCLK is high, when the board has interrupts off
                    board.clock += round(stall * MS)
                ended += board.homing_result(lead + 4 * MS) is not None
                board.end_homing()
                board.send("trsync_trigger oid=1 reason=2")
                board.collect()
                board.messages.clear()
            finish(board, image is self.image)
            return ended

        stock, ours = self.both(single)
        require(not ours, f"Spoiled readings: {[hex(reading) for reading in ours[:9]]}")
        require(stock and set(stock) & set(fields), f"The model doesn't give the readings a board had: {stock[:9]}")
        zeros(self.stock)
        zeros(self.image)
        found = [(homing(self.stock, *case), homing(self.image, *case)) for case in ((0,), (5 * MS,), (5 * MS, 0.72))]
        require(not any(ours for _, ours in found), f"Homing ended with nothing on the nozzle: {found}")
        return (f"no spoiled reading in {one_shots} at every phase (QIDI's {len(stock)}), and no false contact in"
                f" {starts} homing starts each (QIDI's {found[0][0]} when homing counts from the first reading,"
                f" {found[1][0]} from 5 ms later, {found[2][0]} when reads are held up 0.72 ms)")

    def check_c_never_answers(self) -> str:
        took = []
        for command, reply in ((f"query_cs1237_begin oid=0 config={QIDI_CONFIG}", "query_cs1237_begin_read"),
                               ("query_cs1237_zero oid=0", "query_cs1237_zero_read"),
                               ("query_cs1237_config_r oid=0", "query_cs1237_zero_config_read"),
                               ("query_cs1237_read oid=0 reg=0 read_len=0", "query_cs1237_data")):
            for chip in (Chip(dies_at=0),) + ((Chip(stuck_low=True),) if "zero oid" in command else ()):
                board = Board(self.image, chip)
                board.connect()
                board.configure()
                start = board.clock
                try:
                    board.ask(command, reply)
                except Shutdown as stop:
                    require(stop.args[0] == "CS1237 timeout", f"`{command}` ended with {stop.args[0]}")
                    took.append((stop.args[1] - start) / MS)
                else:
                    raise ValueError(f"`{command}` was answered with no chip")
                board.run(1000 * MS)
                board.ask("get_config", "config")
                require(board.watchdog_gap < WATCHDOG_LIMIT, "The watchdog would have reset the board")
        require(max(took) < 160, f"The longest wait was {max(took):.0f} ms")
        return f"`CS1237 timeout` after {min(took):.0f} to {max(took):.0f} ms, and the board still answers"

    def check_d_unusable_readings(self) -> str:
        """Homing at the wrong gain, or with nothing to compare readings with, would find contact anywhere."""
        for name, keeps_config, zero in (("settings the chip didn't keep", False, True), ("no zero", True, False)):
            chip = Chip(keeps_config=keeps_config)
            board = Board(self.image, chip)
            board.connect()
            board.configure()
            require(board.begin() == chip.config, "The board didn't report what the chip holds")
            if zero:
                board.ask("query_cs1237_zero oid=0", "query_cs1237_zero_read", 2000 * MS)
            chip.counts = lambda now: HIT_COUNTS
            board.home()
            result = board.homing_result(300 * MS)
            require(result is not None and result[0] == REASON_ERROR, f"{name}: the trsync got {result}")
        return "homing without a zero, or on a chip that didn't keep its settings, ends with the error reason"

    def check_e_late_timer(self) -> str:
        """An event that arrives late runs late, as on QIDI's image, and this image says so once."""
        def late(image, send):
            board = Board(image, Chip())
            board.connect()
            board.configure("config_digital_out oid=2 pin=PC13 value=0 default_value=0 max_duration=0",
                            "config_stepper oid=3 step_pin=PA8 dir_pin=PA9 invert_step=0 step_pulse_ticks=144")
            board.run(1100 * MS)
            board.outputs()
            send(board)
            require(board.shutdown_reason() is None, f"The board shut down with {board.shutdown_reason()}")
            return board

        def single(board):
            board.send(f"queue_digital_out oid=2 clock={(board.clock - 20 * MS) & 0xFFFFFFFF} on_ticks=1")
            board.run(20 * MS)
            require((board.read(GPIOC + 0x0C) >> 13) & 1 == 1, "The late event didn't run")
            board.run(1200 * MS)
        stock, ours = (late(image, single).outputs() for image in (self.stock, self.image))
        require(stock == [], f"QIDI's image reported a single late event: {stock}")
        require(len(ours) == 1 and ours[0][0] == "Timer too close" and ours[0][1] == 1 and 20_000 <= ours[0][2] < 22_000,
                f"One event 20 ms late was reported as {ours}")

        def steps(board):
            # Steps that arrive 100 ms late in 60 lots for 3 seconds
            for _ in range(60):
                start = board.clock - 100 * MS
                board.send("set_next_step_dir oid=3 dir=0", f"reset_step_clock oid=3 clock={start & 0xFFFFFFFF}",
                           f"queue_step oid=3 interval={MS} count=20 add=0")
                board.run(47 * MS)
            board.run(1200 * MS)
            require(board.ask("stepper_get_position oid=3", "stepper_position")["pos"] in (1200, -1200), "Steps were lost")
        burst = late(self.image, steps)
        reports = burst.outputs()
        seconds = burst.clock / CLOCK - 1.1
        require(3 <= len(reports) <= seconds + 1, f"{len(reports)} reports in {seconds:.1f} s: {reports}")
        require(sum(report[1] for report in reports) >= 60 and all(99_000 <= report[2] < 110_000 for report in reports),
                f"The reports don't add up to the late steps: {reports}")
        flood = len(late(self.stock, steps).outputs())

        def homing(image, send):
            chip = Chip()
            board = ready_board(image, chip, "config_digital_out oid=2 pin=PC13 value=0 default_value=0 max_duration=0")
            board.run(1100 * MS)
            board.outputs()
            hit = board.home() + 100 * MS
            chip.counts = step_at(hit)
            board.run(40 * MS)
            send(board)
            result = board.homing_result(300 * MS)
            trigger = ((board.end_homing() - hit) & 0xFFFFFFFF) / MS
            finish(board, image is self.image)
            return result, trigger, board
        # A late event that has nothing to do with the move leaves homing alone.
        result, trigger, board = homing(self.image, lambda board: board.send(
            f"queue_digital_out oid=2 clock={(board.clock - 20 * MS) & 0xFFFFFFFF} on_ticks=1"))
        require(result is not None and result[0] == REASON_HIT and trigger < 1, f"Homing gave {result} {trigger:.2f} ms after")
        board.run(1200 * MS)
        require(len(board.outputs()) == 1, "The late event during homing wasn't reported once")
        # A renewal of the move's time limit that arrives after that limit ends the move at once.
        for image in (self.stock, self.image):
            sent = []

            def expired(board, sent=sent):
                sent.append(board.clock)
                board.send(f"trsync_set_timeout oid=1 clock={(board.clock - 20 * MS) & 0xFFFFFFFF}")
            result, _, board = homing(image, expired)
            require(result is not None and result[0] == REASON_TIMEOUT and result[1] - sent[0] < 5 * MS,
                    f"A late time limit gave {result}")
        return (f"a single event is reported once (QIDI's image says nothing), {seconds:.1f} s of late steps give "
                f"{len(reports)} reports (QIDI's {flood}), and homing still stops on contact and on a late time limit")

    def check_e_time_limits(self) -> str:
        """The limits that stop a heater or a move when Klipper goes quiet are upstream's."""
        limit, cycle = 300 * MS, 50 * MS

        def heater(image, update):
            board = Board(image, Chip())
            board.connect()
            board.configure(f"config_digital_out oid=2 pin=PB15 value=0 default_value=0 max_duration={limit}",
                            f"set_digital_out_pwm_cycle oid=2 cycle_ticks={cycle}")
            at = board.clock + 10 * MS
            for index in range(4):
                board.send(f"queue_digital_out oid=2 clock={at & 0xFFFFFFFF} on_ticks={cycle // 2}")
                board.run(200 * MS)
                at += 200 * MS
            require(board.shutdown_reason() is None, "The heater was cut while its updates came")
            last = update(board, at - 200 * MS)
            heats = False
            while board.shutdown_reason() is None:
                require(board.clock < last + limit + 100 * MS, "The heater stayed on without updates")
                board.run(MS)
                heats = heats or bool(board.read(GPIOB + 0x0C) >> 15 & 1)
            require(heats, "The heater wasn't on")
            took = (board.clock - last) / MS
            board.run(200 * MS)
            require(not board.read(GPIOB + 0x0C) >> 15 & 1, "The heater is on after the shutdown")
            return board.shutdown_reason(), took

        def late_update(board, last):
            at = board.clock - 20 * MS
            board.send(f"queue_digital_out oid=2 clock={at & 0xFFFFFFFF} on_ticks={cycle // 2}")
            return at
        notes = []
        for name, update in (("stop", lambda board, last: last), ("stop after a late one", late_update)):
            stock, ours = self.both(lambda image, update=update: heater(image, update))
            require(stock[0] == ours[0] == "Missed scheduling of next digital out event", f"{name}: {stock}, {ours}")
            # After a late update QIDI's image counts the limit from when it ran, and upstream from when it was due.
            require(ours[1] < limit / MS + 5 and ours[1] < stock[1] + 5, f"{name}: {stock}, {ours}")
            notes.append(f"heater off {ours[1]:.0f} ms after the last update when they {name}")
        for image in (self.stock, self.image):
            board = ready_board(image, Chip())
            start = board.home(expire=100 * MS)
            result = board.homing_result(300 * MS)
            require(result is not None and result[0] == REASON_TIMEOUT and result[1] - start < 105 * MS,
                    f"A move with no renewals gave {result}")
        return ", ".join(notes) + f" (limit {limit // MS} ms), and a move with no renewals stops at its limit, as on QIDI's image"

    def check_f_bootloader(self) -> str:
        """QIDI's bootloader hands over with its own clocks and serial port running. Both images must end up the same."""
        def start(image, bootloader):
            board = Board(image, Chip(), bootloader=bootloader)
            while board.started is None:
                require(board.clock < 30 * CLOCK, "The bootloader didn't start the application")
                board.run(50 * MS)
            board.run(50 * MS)
            board.tx.clear()
            board.rx.clear()
            board.connect()
            clocks = [write for write in board.writes[board.started:] if write[0] in (RCC, RCC + 4, FLASH_ACR)]
            return clocks, {name: board.read(address) for name, address in REGISTERS.items()}
        for bootloader in self.bootloaders:
            stock, ours = start(self.stock, bootloader), start(self.image, bootloader)
            require(stock == ours, f"QIDI's image gave {stock} and this one {ours}")
        if not self.bootloaders:
            return "not checked without --bootloader-backup"
        return f"{len(self.bootloaders)} captured bootloader(s) start both images, with the same clock changes and setup"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True, type=Path,
                        help="firmware/thr-open/<version>.bin, or klipper.bin from scripts/build_open_thr_firmware.py")
    parser.add_argument("--stock-archive", required=True, type=Path, help="QIDI's Max 4 release that the THR manifest pins")
    parser.add_argument("--bootloader-backup", action="append", default=[], type=Path,
                        help="a THR's captured 32 KiB bootloader.bin, to start both images with (repeatable)")
    args = parser.parse_args()
    manifest = json.loads(STOCK_MANIFEST.read_text())
    with zipfile.ZipFile(args.stock_archive) as release:
        stock = release.read(manifest["thr"]["member"])
    image = args.image.read_bytes()
    checks = Checks(stock, image, [path.read_bytes() for path in args.bootloader_backup])
    failed = []
    for name in [name for name in dir(checks) if name.startswith("check_")]:
        try:
            print(f"{name[6:].replace('_', ' ')}: {getattr(checks, name)() or 'as expected'}", flush=True)
        except (ValueError, Shutdown) as error:
            failed.append(name)
            print(f"{name[6:].replace('_', ' ')}: FAILED, {error}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
