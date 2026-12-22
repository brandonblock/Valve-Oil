#!/usr/bin/env python3
"""Check timed THR transfer recovery and rescue against captured bootloaders.

Each run transfers the patched image through the real bootloader code (check_thr_flashing.NativeBoard) on a timed link
and injects one fault:
  dead, lost-reply  the link drops both directions, or only replies, for a while; the transferring process carries on
  killed            the transferring process dies; a rescue (flash_thr_firmware run_rescue) starts some seconds later
  power             the printer loses power before a packet is sent; the board restarts from what its flash holds, and
                    at boot the unit's catch (installer/system/vo_thr_catch.py) and then a rescue run
  power-after       the same, once the board took the packet and before its reply is recorded
What a rescue at boot does is flash_thr_firmware rescue_plan's choice, from the journal the runs before it left.
Every run must end with the board running the patched or QIDI's stock image, except where the build makes it
impossible, which the report counts separately:
  - a power loss with the application erased, when the rescue at boot can't take the board inside its startup window
    (SECOND, FOURTH, THIRD; FIRST's window outlasts the boot);
  - on FOURTH, which halts when a session goes quiet: the link dead for longer than a session, or the transferring
    process dying without a packet a rescue could resume from.

It also runs power-ons with images made from the patched one that hang, fault, reset in a loop through the watchdog, or
run without ever answering serial, each written completely. A power-on must end in QIDI's stock image whenever its catch
reaches the startup window, also after a power loss, dead link, or dying process during that recovery. One that misses
the window must leave the flash alone, and the next one must recover it. And a power-on with an image that was read back
must leave it alone.
"""
from __future__ import annotations

import argparse
import collections
import json
import struct
from pathlib import Path

import check_open_thr_firmware as application
import check_thr_flashing as native
import flash_thr_firmware as tool
from thr_bootloaders import HALTS, RESTARTS, WAITS, identify_bootloader

UART_SECONDS_PER_BYTE = 10 / 115200
# A reply that follows an erase comes this much later per page erased: 48 pages took 0.63 s on a Max 4's THR.
ERASE_SECONDS_PER_PAGE = 0.013
DURATIONS = (0.5, 3, 6, 9.5, 10.5, 12, 14, 15.5, 17, 25, 40)
QUICK_DURATIONS = (3, 12)
RESCUE_DELAYS = (0.5, 3, 12, 40)
# Seconds from power-on to the catch's first identity request, and to the THR tool's rescue, from cold boots: the kernel
# starts 1.3 s (Smart 5), 1.4 s (Max 4), and 2.0 s (Plus 5) after power-on; the generator's compiled catch sends 1.8 to
# 1.95 s after the kernel, its Python catch (on a printer without gcc) 2.3 to 2.5 s after it, the unit's own catch (when
# the generator didn't run) 3.4 s after it, and the THR tool about 9.6 s after it; then slower boots.
BOOT_DELAYS = ((3.3, 11.0), (3.4, 11.0), (3.7, 11.0), (3.8, 11.0), (3.9, 11.6), (4.5, 11.6), (4.8, 11.0), (8.0, 14.0),
               (20.0, 26.0))
KERNEL_AFTER_POWER = 1.4
HOLD_INTERVAL = 2.0  # installer/system/vo_thr_catch.py
# Seconds a rescue spends finding no application before it waits out any session.
APPLICATION_CHECK = 7.0
# Bootloader SysTick rates relative to the host clock; the startup oscillator is unverified.
SKEWED_RATES = (0.92, 0.97, 1.03, 1.1)


def triggers(image):
    return "start", 0, 1, 17, (len(image) - 1) // 1024, "end"


class Killed(Exception):
    """The transferring process died."""


class Journal:
    """flash_thr_firmware.Journal on the link's clock: sends are recorded at most every SENT_INTERVAL seconds."""

    def __init__(self, link):
        self.link, self.record, self.written = link, {}, None

    def packet(self, image_sha256, next_packet):
        self.record.update(image_sha256=image_sha256, next_packet=next_packet)
        self._write()

    def sent(self):
        if self.written is None or self.link.now - self.written >= tool.Journal.SENT_INTERVAL:
            self._write()

    def _write(self):
        self.written = self.link.now
        self.record.update(sent_at=self.written)


class TimedLink:
    def __init__(self, boot, stock, patched, fault=None, rate=1.0, *, holds=None, loops_after=None):
        """holds: the image on the board, stock unless given. loops_after: seconds after which that image's watchdog
        resets the board."""
        self.boot, self.images = boot, {"stock": stock, "patched": patched}
        if holds is not None:
            self.images["test"] = holds
        self.board = native.NativeBoard(boot, stock if holds is None else holds)
        self.loops_after, self.restart = loops_after, None
        self.erased_at, self.unheld_erases = None, 0
        self.now = 0.0
        self.ticks = 0
        self.state = "bootloader"
        self.queue = bytearray()
        self.fault = fault
        self.window = None
        self.resets = []
        self.rate = rate
        self.erased = False
        self.dead_writer = self.last_packet = False
        self.pending = []  # (time due, reply bytes)

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.advance(seconds)

    def advance(self, seconds):
        self.now += seconds
        target = int(self.now * 1000 * self.rate)
        while self.ticks < target and (self.state == "bootloader" or self.restart is not None):
            self.ticks += 1
            if self.state == "bootloader":
                self.board.advance(1)
                self.settle()
            elif self.ticks >= self.restart:
                self.power_cycle()
        self.ticks = max(self.ticks, target)

    def settle(self):
        if self.board.halts:
            self.state = "halted"
        elif self.board.resets:
            # When it reset, by the board's own ticks: advance() moves the link's clock to the end of its step first.
            self.resets.append(self.ticks / 1000 / self.rate)
            self.board = native.NativeBoard(self.boot, self.board.application(0x18000))
        elif self.board.jumps:
            self.state = self.holds()
            if self.state == "test" and self.loops_after is not None:
                self.restart = self.ticks + int(self.loops_after * 1000 * self.rate)
            if self.state == "bricked" and self.erased_at is not None and self.ticks - self.erased_at <= 1100:
                self.unheld_erases += 1

    def holds(self):
        flash = self.board.application(0x18000)
        return next((name for name, image in self.images.items() if flash.startswith(image)), "bricked")

    def power_cycle(self):
        """Power is lost and comes back, or a watchdog resets the board: it starts its bootloader again over what its
        flash holds."""
        self.restart = self.erased_at = None
        flash = self.board.application(0x18000)
        self.board = native.NativeBoard(self.boot, flash)
        self.state = "bootloader"
        self.queue.clear()
        self.pending.clear()

    def dropping(self, direction):
        if not self.window or not self.window[1] <= self.now < self.window[2]:
            return False
        return self.window[0] == "dead" or direction == "rx"

    def write(self, raw):
        if self.dead_writer:
            raise Killed()
        kind, payload = raw[1], raw[4:-2]
        if self.fault and not self.window:
            mode, trigger, duration = self.fault
            if ((trigger == "start" and kind == 1 and len(payload) == 6)
                    or (trigger == "end" and kind == 1 and len(payload) == 2)
                    or (isinstance(trigger, int) and kind == 2 and int.from_bytes(payload[:4], "big") == trigger)):
                self.window = (mode, self.now, self.now + duration)
                if mode in ("killed", "power"):
                    # The packet that triggers it is never sent.
                    raise Killed()
                self.last_packet = mode == "power-after"
        self.advance(len(raw) * UART_SECONDS_PER_BYTE)
        if self.state == "bootloader" and not self.dropping("tx"):
            erases = len(self.board.erases)
            replies = self.board.receive(raw)
            pages = len(self.board.erases) - erases
            self.erased = self.erased or pages > 0
            if pages > 1:
                self.erased_at = self.ticks
            self.settle()
            if not self.dropping("rx"):
                self.pending.append((self.now + pages * ERASE_SECONDS_PER_PAGE, b"".join(replies)))
        if self.last_packet:
            self.last_packet = False
            raise Killed()
        return len(raw)

    def flush(self):
        pass

    def read(self, count):
        self.advance(0.002)
        due = [entry for entry in self.pending if entry[0] <= self.now]
        self.pending = [entry for entry in self.pending if entry[0] > self.now]
        for _, data in due:
            if not self.dropping("rx"):
                self.queue.extend(data)
        chunk = bytes(self.queue[:count])
        del self.queue[:count]
        return chunk


def catch(link, profile, powered, until):
    """vo_thr_catch.py: identity requests for 1.5 s, then one every HOLD_INTERVAL until the tool's start at `until`;
    what read_catch returns, on the link's clock."""
    client = tool.Bootloader(link, profile, link.clock, link.sleep)
    if not client._identity_probe(1.5):
        link.advance(max(0.0, until - link.now))
        return None
    reply_at = link.now - powered - KERNEL_AFTER_POWER
    while link.now + HOLD_INTERVAL < until:
        link.advance(HOLD_INTERVAL)
        client._send(0, b"\x01\x00")
    link.advance(max(0.0, until - link.now))
    return profile.identity_reply.hex(), reply_at, client.last_sent


def rescue(link, profile, stock, patched, manifest, journal, *, powered=None, caught=None):
    """What run_rescue does with the record's journal, on the emulated board: the bootloader first, then the
    application, then a quiet wait. powered: when the board was powered on, for the rescue at boot."""
    link.dead_writer = False
    record = dict(journal.record)
    mode, wanted = tool.rescue_plan(tool.digest(patched), manifest, record, verified=False, at_boot=powered is not None)
    image = stock if wanted == tool.digest(stock) else patched
    last_sent = record["sent_at"] + tool.JOURNAL_SLACK if powered is None and "sent_at" in record else None
    boot_clock = None if powered is None else lambda: link.now - powered - KERNEL_AFTER_POWER

    def bootloader():
        return tool.Bootloader(link, profile, link.clock, link.sleep, journal=journal, boot_clock=boot_clock)
    client = bootloader()
    try:
        if mode == tool.OVERWRITE:
            result = client.overwrite(image, manifest, caught=caught)
        else:
            result = client.rescue(image, stock, manifest, resume=tool.resume_point(record, (image, stock)),
                                   last_sent=last_sent, caught=caught, erased=tool.erased_point(record, (image, stock)))
        if result is None and link.state not in ("stock", "patched"):
            link.advance(APPLICATION_CHECK)
            heard = client.last_sent if client.last_sent is not None else last_sent
            client = bootloader()
            if mode == tool.OVERWRITE:
                client.overwrite(image, manifest)
            else:
                client.rescue_quiet(image, stock, manifest, last_sent=heard)
    except (TimeoutError, tool.RecoveryFailed):
        pass
    link.advance(12)


def power_on(link, profile, stock, patched, manifest, journal, delays):
    """The printer is turned off and on: the catch, then the rescue at boot."""
    catch_at, tool_at = delays
    link.power_cycle()
    powered = link.now
    link.advance(catch_at)
    caught = catch(link, profile, powered, powered + tool_at)
    rescue(link, profile, stock, patched, manifest, journal, powered=powered, caught=caught)


def run(recovering, boot, stock, patched, manifest, fault, rate=1.0, rescue_delay=None):
    """The state the board ends in, or "bricked-unavoidable" where the build makes recovery impossible."""
    profile = identify_bootloader(boot, admitted=False)
    link = TimedLink(boot, stock, patched, fault, rate)
    journal = Journal(link)
    client = tool.Bootloader(link, profile, link.clock, link.sleep, journal=journal)
    killed = False
    try:
        if recovering:
            client.transfer_recovering(patched, stock, manifest)
        else:
            client.transfer(patched, manifest)
    except (TimeoutError, tool.RecoveryFailed):
        pass
    except Killed:
        killed = True
    unavoidable = False
    if recovering and not killed:
        # The installer reads the board back twelve seconds after the transfer, and rescues it when that fails.
        link.advance(12)
        if link.state not in ("stock", "patched"):
            rescue(link, profile, stock, patched, manifest, journal)
    if killed:
        mode = fault[0]
        if mode != "killed":
            whole = link.holds() != "bricked"
            # Power was lost with the application not whole: only a first contact inside the startup window saves it.
            unavoidable = not whole and rescue_delay[0] >= profile.startup_ticks / 1000 / rate
            power_on(link, profile, stock, patched, manifest, journal, rescue_delay)
        else:
            link.advance(rescue_delay)
            # A FOURTH board in a data session halts once the session goes quiet; a rescue reaches it only through a
            # packet it can take again, before then.
            session = profile.session_ticks / 1000 / rate
            unavoidable = (profile.after_session == HALTS and link.erased
                           and (rescue_delay >= session or tool.resume_point(dict(journal.record), (patched, stock)) is None))
            # A RESTARTS board that was left in a session restarts after it and jumps at the end of its startup window.
            unavoidable = unavoidable or (profile.after_session == RESTARTS and link.erased and rescue_delay
                                          >= (profile.session_ticks + profile.exit_ticks + profile.startup_ticks) / 1000 / rate)
            rescue(link, profile, stock, patched, manifest, journal)
    if link.state == "bootloader":
        link.advance(30)
    if link.state in ("stock", "patched"):
        return link.state
    window = link.window
    if not killed and profile.after_session == HALTS:
        # Without its first packet's acknowledgement nothing tells whether it was written, and the session can't be
        # waited out; likewise once the link stays dead for a whole session.
        unavoidable = (any(event["event"] == "packet0-unacknowledged" for event in client.events)
                       or bool(window and window[0] == "dead" and window[2] - window[1] >= profile.session_ticks / 1000 / rate))
    if (not killed and window and window[0] == "dead" and link.resets
            and window[2] >= link.resets[-1] + profile.startup_ticks / 1000 / rate):
        unavoidable = True
    return "bricked-unavoidable" if unavoidable else "bricked-avoidable"


# ---- images that never answer ------------------------------------------------------------------------------------------------


def broken_images(image):
    """Images that never answer, made from one that does: {name: (image, seconds until its watchdog resets it or
    None)}. Each runs from its reset vector on the emulated STM32F103 first, to show that it does what its name says."""
    entry = (struct.unpack_from("<I", image, 4)[0] & ~1) - application.APP_BASE

    def at_reset(code):
        return image[:entry] + code + image[entry + len(code):]
    # Starts the watchdog and never feeds it: ldr r0, IWDG; ldr r1, 0xcccc; str r1, [r0]; b . (after a nop if unaligned)
    loop = (b"\x00\xbf" if entry % 4 else b"") + struct.pack("<4H2I", 0x4801, 0x4902, 0x6001, 0xe7fe, application.IWDG, 0xcccc)
    serial = struct.pack("<I", application.USART1)
    assert serial in image
    images = {"hangs": at_reset(b"\xfe\xe7"), "faults": at_reset(b"\x00\xde"), "resets": at_reset(loop),
              "silent": image.replace(serial, struct.pack("<I", 0x40004400))}  # USART2, which is wired to nothing
    seen = {}
    for name, data in {"answers": image, **images}.items():
        board = application.Board(data, application.Chip())
        try:
            board.run(200 * application.MS)
            board.tx.clear()
            board.send("identify offset=0 count=40")
            board.run(800 * application.MS)
        except application_errors() as error:
            seen[name] = "faults"
            assert name == "faults", (name, error)
            continue
        unfed = board.clock - board.watchdog_fed
        seen[name] = ("resets" if board.watchdog_on and unfed > application.WATCHDOG_LIMIT else "hangs"
                      if not board.watchdog_on else "answers" if board.tx else "silent")
    assert all(name == what for name, what in seen.items()), seen
    return {name: (data, application.WATCHDOG_LIMIT / application.CLOCK if name == "resets" else None)
            for name, data in images.items()}


def application_errors():
    import unicorn
    return unicorn.UcError


def check_silent(boot, stock, patched, manifest, broken, *, quick):
    """Counts of what ended how; raises on a power-on that didn't end as it must."""
    profile = identify_bootloader(boot, admitted=False)
    startup = profile.startup_ticks / 1000
    # The measured catches, and one in the last second before the application, when every build answers but doesn't stay.
    delays = (*BOOT_DELAYS, (startup + 0.5, startup + 6.0))
    best = BOOT_DELAYS[0]
    counts = collections.Counter()

    def link_for(name, fault=None, rate=1.0):
        """A board the broken image was written to whole, and the journal of that transfer."""
        image, loops_after = broken[name]
        link = TimedLink(boot, stock, patched, fault, rate, holds=image, loops_after=loops_after)
        journal = Journal(link)
        journal.packet(tool.digest(patched), (len(patched) + 1023) // 1024)
        return link, journal

    def finish(link, journal, label, *context):
        """Stock now, or untouched or partly written and stock after one more power-on."""
        assert not link.unheld_erases, ("Erased a board that wasn't held", label, *context)
        first = link.holds() if link.state != "stock" else "stock"
        if first != "stock":
            power_on(link, profile, stock, patched, manifest, journal, best)
        assert link.state == "stock" and not link.unheld_erases, ("Recovery failed", label, *context, link.state)
        counts[label + (": stock" if first == "stock" else ": stock after one more power-on")] += 1
        return first

    for rate in (1.0,) if quick else (1.0, *SKEWED_RATES):
        for name in broken:
            for delay in delays:
                link, journal = link_for(name, rate=rate)
                power_on(link, profile, stock, patched, manifest, journal, delay)
                in_window = delay[0] < startup / rate
                first = finish(link, journal, name + (", caught" if in_window else ", catch too late"), rate, delay)
                # In the window it must work the first time; past it, only a board that keeps resetting gives another.
                assert first == ("stock" if in_window or name == "resets" else "test"), (name, rate, delay, first)
        for delay in delays:
            # The image was read back, and the record is only waiting for Klipper. run_rescue sends nothing more.
            link = TimedLink(boot, stock, patched, rate=rate, holds=patched)
            catch_at, tool_at = delay
            link.advance(catch_at)
            catch(link, profile, 0.0, tool_at)
            link.advance((profile.session_ticks + profile.exit_ticks) / 1000 / tool.Bootloader.MIN_CLOCK_RATE + 3)
            assert link.state == "patched" and not link.erased, ("A power-on changed a good image", rate, delay, link.state)
            counts["read back: kept"] += 1
    for trigger in triggers(stock):
        for delay in [delay for delay in BOOT_DELAYS if delay[0] < startup]:
            # Power is lost in the recovery, and again in the next one.
            link, journal = link_for("hangs")
            for _ in range(2):
                link.fault, link.window = ("power", trigger, 0), None
                try:
                    power_on(link, profile, stock, patched, manifest, journal, delay)
                except Killed:
                    pass
                else:
                    raise AssertionError(("The recovery never reached", trigger))
            link.fault = None
            power_on(link, profile, stock, patched, manifest, journal, delay)
            assert finish(link, journal, "power lost twice in the recovery", trigger, delay) == "stock"
        for delay in QUICK_DURATIONS if quick else RESCUE_DELAYS:
            # The recovery's process dies, and it is run again without a power cycle.
            link, journal = link_for("hangs", ("killed", trigger, 0))
            try:
                power_on(link, profile, stock, patched, manifest, journal, best)
            except Killed:
                pass
            link.fault = None
            link.advance(delay)
            rescue(link, profile, stock, patched, manifest, journal)
            finish(link, journal, "process died in the recovery", trigger, delay)
        for mode in ("dead", "lost-reply"):
            for duration in QUICK_DURATIONS:
                link, journal = link_for("hangs", (mode, trigger, duration))
                power_on(link, profile, stock, patched, manifest, journal, best)
                finish(link, journal, "link " + mode + " in the recovery", trigger, duration)
    return dict(sorted(counts.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", required=True, type=Path)
    parser.add_argument("--patched-image", required=True, type=Path)
    parser.add_argument("--bootloader-backup", required=True, type=Path, action="append",
                        help="captured image of a recoverable build; repeat for several")
    parser.add_argument("--manifest", default=tool.MANIFEST.name, choices=tool.MANIFESTS)
    parser.add_argument("--quick", action="store_true", help="3 s and 12 s faults only")
    parser.add_argument("--silent-only", action="store_true", help="only images that never answer")
    args = parser.parse_args()
    manifest = json.loads((tool.FIRMWARE / args.manifest).read_text())
    stock, patched = (path.read_bytes() for path in (args.stock_image, args.patched_image))
    assert tool.admitted_image(stock, manifest) == manifest["thr"]["stock_sha256"]
    assert tool.admitted_image(patched, manifest) == manifest["thr"]["patched_sha256"]
    broken = broken_images(patched)
    reports, avoidable = [], []
    for path in args.bootloader_backup:
        boot = path.read_bytes()
        profile = identify_bootloader(boot, admitted=False)
        assert profile.recoverable, "Bootloader has no validated recovery profile"
        silent = check_silent(boot, stock, patched, manifest, broken, quick=args.quick)
        if args.silent_only:
            reports.append({"bootloader_sha256": tool.digest(boot), "silent": silent})
            continue

        def link_faults(durations):
            return [None] + [(mode, trigger, duration) for mode in ("dead", "lost-reply")
                             for trigger in triggers(patched) for duration in durations]
        plans = [(1.0, link_faults(QUICK_DURATIONS if args.quick else DURATIONS), True)]
        plans += [(rate, link_faults(QUICK_DURATIONS), False) for rate in SKEWED_RATES]
        report = {"bootloader_sha256": tool.digest(boot), "after_session": profile.after_session, "silent": silent,
                  "clock_rates": {}}
        for rate, rate_faults, compare in plans:
            outcomes = {"transfer_recovering": collections.Counter()}
            if compare:
                outcomes["transfer"] = collections.Counter()
            for fault in rate_faults:
                if compare:
                    outcomes["transfer"][run(False, boot, stock, patched, manifest, fault, rate)] += 1
                outcome = run(True, boot, stock, patched, manifest, fault, rate)
                outcomes["transfer_recovering"][outcome] += 1
                if fault is None:
                    assert outcome == "patched", "Uninterrupted recovering transfer did not install the patched image"
                if outcome == "bricked-avoidable":
                    avoidable.append((path.name, rate, fault))
            report["clock_rates"][str(rate)] = {"faults": len(rate_faults),
                                                "outcomes": {name: dict(counter) for name, counter in outcomes.items()}}
        for mode, delays in (("killed", RESCUE_DELAYS), ("power", BOOT_DELAYS), ("power-after", BOOT_DELAYS)):
            counter = collections.Counter()
            for trigger in triggers(patched):
                for delay in delays:
                    outcome = run(True, boot, stock, patched, manifest, (mode, trigger, 0), rescue_delay=delay)
                    counter[outcome] += 1
                    if outcome == "bricked-avoidable":
                        avoidable.append((path.name, mode, trigger, delay))
            report[mode] = dict(counter)
        reports.append(report)
    print(json.dumps(reports, indent=2))
    assert not avoidable, f"Recovery left a board unusable where it could have been saved: {avoidable}"


if __name__ == "__main__":
    main()
