"""What the Klipper module tests share: loading a module as Klipper would, and the Klipper stand-ins that are the
same in every test. Printers, toolheads, and G-code commands differ by what each module reads, so they stay with
their tests."""
from __future__ import annotations

import importlib.util
import sys
import types

from installer.tests.helpers import REPO_ROOT, load_source

EXTRAS_ROOT = REPO_ROOT / "installer/klipper/extras"
KLIPPY = REPO_ROOT / "klipper/klippy"
NEVER = 9999999999999999.


def load_extra(name: str, module_name: str | None = None, *, stand_ins: dict | None = None):
    """Import Valve Oil's Klipper module installer/klipper/extras/<name>.py, as vo_<name> unless named. It finds
    Klipper's own configfile, whether or not a test before it in the same process put Klipper's folder on sys.path."""
    stand_ins = dict(stand_ins or {})
    if "configfile" not in stand_ins:
        stand_ins["configfile"] = (sys.modules.get("configfile") or sys.modules.get("vo_test_configfile")
                                   or load_source("vo_test_configfile", KLIPPY / "configfile.py"))
        sys.modules.setdefault("vo_test_configfile", stand_ins["configfile"])
    return load_source(module_name or f"vo_{name}", EXTRAS_ROOT / f"{name}.py", stand_ins=stand_ins)


def load_heaters(package: str):
    """Valve Oil's Klipper tree's extras/heaters.py and the control_mpc.py it imports, as modules of `package`."""
    control_mpc = load_source(f"{package}.control_mpc", KLIPPY / "extras/control_mpc.py")
    heaters = load_source(f"{package}.heaters", KLIPPY / "extras/heaters.py", stand_ins={
        package: types.SimpleNamespace(control_mpc=control_mpc), f"{package}.control_mpc": control_mpc})
    return heaters, control_mpc


def load_vo_klippy(module_name: str):
    """Valve Oil's Klipper tree's vo_klippy.py, with the tree's chelper package, whose FFI opens vo_klippy.so. That
    package stays imported as vo_test_chelper, so its prepared declarations (_chelper_cdef.py) load when first asked
    for. Needs cffi."""
    chelper = sys.modules.get("vo_test_chelper")
    if chelper is None:
        spec = importlib.util.spec_from_file_location("vo_test_chelper", KLIPPY / "chelper/__init__.py",
                                                      submodule_search_locations=[str(KLIPPY / "chelper")])
        chelper = importlib.util.module_from_spec(spec)
        sys.modules["vo_test_chelper"] = chelper
        spec.loader.exec_module(chelper)
    return load_source(module_name, KLIPPY / "vo_klippy.py", stand_ins={"chelper": chelper})


def vo_klippy_without_library(module_name: str = "vo_test_vo_klippy_absent", loaded=None):
    """vo_klippy.py on a Klipper without vo_klippy.so, or with `loaded` as its (ffi, lib): get_lib() gives it, and
    generate_test uses it."""
    module = load_source(module_name, KLIPPY / "vo_klippy.py", stand_ins={"chelper": types.ModuleType("chelper")})
    module.get_lib = lambda: loaded
    return module


class CommandError(Exception):
    """Klipper's gcode.CommandError."""


class ConfigError(Exception):
    """Klipper's printer.config_error."""


class BeeperMcu:
    """The beeper's MCU, its print time a fixed offset from the host's clock."""

    OFFSET = 1000.

    def estimated_print_time(self, eventtime):
        return eventtime + self.OFFSET


class _McuPin:
    def __init__(self, mcu):
        self.mcu = mcu

    def get_mcu(self):
        return self.mcu


class _Gcrq:
    def __init__(self, pin):
        self.pin = pin

    def send_async_request(self, value, print_time=None):
        self.pin.record(print_time, value)


class BeeperPin:
    """QIDI's beeper pin as Valve Oil drives it: [pwm_cycle_time beeper] (pwm), or [output_pin beeper] as Klipper 0.14
    has it (v014, through gcrq) or as QIDI's older Klipper does (old). sent holds each change as (print time, value,
    print time the host was at), and cycles each change's cycle time, None on an on/off pin."""

    PWM, V014, OLD = "pwm", "v014", "old"

    def __init__(self, reactor, kind=PWM):
        self.reactor, self.kind = reactor, kind
        self.section = "pwm_cycle_time beeper" if kind == self.PWM else "output_pin beeper"
        self.mcu_pin = _McuPin(BeeperMcu())
        self.sent, self.cycles = [], []
        if kind == self.PWM:
            self.last_cycle_time = 0.1
        elif kind == self.V014:
            self.gcrq = _Gcrq(self)

    def record(self, print_time, value, cycle=None):
        self.sent.append((print_time, value, self.mcu_pin.mcu.estimated_print_time(self.reactor.now)))
        self.cycles.append(cycle)

    def __getattr__(self, name):
        if name == "_set_pin" and self.kind == self.PWM:
            def set_pin(print_time, value, cycle_time):
                self.last_cycle_time = cycle_time
                self.record(print_time, value, cycle_time)
            return set_pin
        if name == "_set_pin" and self.kind == self.OLD:
            return lambda print_time, value: self.record(print_time, value)
        raise AttributeError(name)


class Timer:
    def __init__(self, callback, waketime):
        self.callback, self.waketime = callback, waketime


class Reactor:
    """Klipper's reactor with a clock the test moves: timers and callbacks are kept for the test to run."""

    NOW, NEVER = 0., NEVER

    def __init__(self):
        self.now = 100.
        self.timers = []
        self.callbacks = []
        self.on_pause = None

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        timer = Timer(callback, waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def register_callback(self, callback):
        self.callbacks.append(callback)

    def register_async_callback(self, callback):
        self.callbacks.append(callback)

    def pause(self, waketime):
        self.on_pause(waketime)
        return self.now

    def completion(self):
        return Completion(self)


class Completion:
    """Klipper's reactor completion. wait() returns once complete() has run, or at waketime, and the test's clock
    moves in steps of STEP while it waits, each step a pause."""

    STEP = .001

    def __init__(self, reactor):
        self.reactor, self.done, self.result = reactor, False, None

    def test(self):
        return self.done

    def complete(self, result):
        self.done, self.result = True, result

    def wait(self, waketime=NEVER, waketime_result=None):
        while not self.done and self.reactor.now < waketime:
            self.reactor.pause(min(waketime, self.reactor.now + self.STEP))
        return self.result if self.done else waketime_result


# A Box auto-feed's feed, from its first step to its last (18 mm at 40 mm/s), and the wait after its last step, or
# after an abort, before the Box puts the slot's step clock back, in seconds.
FEED_TIME = .5
FEED_RESTORE = .01


class _Command:
    """A command box_autofeed keeps for a Box MCU: send() runs it on the Box."""

    def __init__(self, run):
        self.run = run

    def send(self, data=(), minclock=0, reqclock=0):
        self.run(list(data))


class _FeedDevice:
    """One USB Box's auto-feed as Box firmware 02.03.01.21 runs it (states 0 idle, 1 armed, 2 feeding, 3 the 10 ms
    after a feed, 5 aborted), stepping whichever slot it is set up on, on the Box's own clock."""

    def __init__(self, autofeed, oid):
        self.autofeed, self.oid = autofeed, oid
        self.state, self.slot, self.limit = 0, None, 0
        self.saved, self.due = None, None
        self.record = {"oid": oid, "cmd_mcb_abort": _Command(lambda data: self.abort()),
                       "cmd_set_limit_a": _Command(lambda data: self.set_limit(data[1]))}

    def advance(self):
        now = self.autofeed.reactor.monotonic()
        while self.due is not None and self.due <= now:
            when, self.due = self.due, None
            if self.state == 2:
                self.state, self.due = 3, when + FEED_RESTORE
            elif self.state in (3, 5):
                self.autofeed.offsets[self.slot] = self.saved
                self.state = 1 if self.state == 3 else 0
                self._feed(when)

    def _feed(self, when):
        # Armed with the buffer signal set, the Box saves the slot's step clock and steps it on its own.
        if self.state == 1 and self.limit and self.slot is not None:
            self.saved = self.autofeed.offsets.get(self.slot, 0.)
            self.autofeed.offsets[self.slot] = self.saved + FEED_TIME
            self.state, self.due = 2, when + FEED_TIME
            self.autofeed.feeds += 1

    def set_limit(self, value):
        self.advance()
        self.limit = value
        self._feed(self.autofeed.reactor.monotonic())

    def configure(self, slot):
        # mcb_config_stepper: idle on the new slot, with nothing put back.
        self.advance()
        self.state, self.slot, self.due = 0, slot, None

    def arm(self):
        self.advance()
        self.state, self.due = 1, None
        self._feed(self.autofeed.reactor.monotonic())

    def abort(self):
        self.advance()
        self.autofeed.aborts += 1
        if self.state == 2:
            self.state, self.due = 5, self.autofeed.reactor.monotonic() + FEED_RESTORE
        elif self.state == 1:
            self.state, self.due = 0, None


# Feeds in a row ending with the buffer still asking for filament before QIDI's Box code calls the spool tangled.
WRAP_FEEDS = 8


class BoxAutoFeed:
    """QIDI's box_autofeed with one Box auto-feed per Box MCU, as the harness ran box_autofeed.so on the Max 4
    01.01.07.01 and the Plus 5 and Smart 5 01.01.02.01: auto_start sets a slot up and arms it with the buffer signal
    QIDI last read, auto_abort aborts only while it names an armed slot, and the buffer switch is relayed to the Box
    last set up. offsets has how far each slot's step clock on its Box is ahead of Klipper's, in seconds."""

    def __init__(self, reactor, box_steppers):
        self.reactor, self.box_steppers = reactor, dict(box_steppers)
        self.offsets, self.feeds, self.aborts, self.arms = {}, 0, 0, []
        self.box_shut_down = False
        self.bind_stepper, self.active_slot, self.stepper_dev, self.limit_a_state = "slot-1", None, None, 0
        # Feeds in a row that ended with the buffer still asking for filament, and the printer, which wrap detection
        # reads and pauses.
        self.wrapping_num, self.printer = 0, None
        # Sends a QIDI error code to the console as `!! Code:<code>; Message:<message>`.
        self.report = None
        self._dev_by_mcu, self._devices = {}, {}
        for box_stepper in self.box_steppers.values():
            mcu = box_stepper.stepper.get_mcu()
            if mcu not in self._devices:
                self._devices[mcu] = _FeedDevice(self, 22 + len(self._devices))
                self._dev_by_mcu[mcu] = self._devices[mcu].record

    def device(self, slot):
        device = self._devices[self.box_steppers[slot].stepper.get_mcu()]
        device.advance()
        return device

    def offset(self, slot):
        """How far SLOT's step clock on its Box is now ahead of Klipper's, in seconds."""
        self.device(slot)
        return self.offsets.get(slot, 0.)

    def auto_start(self, v, a, lmax, direction, sync_stepper):
        slot = sync_stepper.stepper_name
        device = self.device(slot)
        self.arms.append((slot, v, a, lmax, direction))
        device.configure(slot)
        device.set_limit(self.limit_a_state)
        device.arm()
        self.bind_stepper = self.active_slot = slot
        self.stepper_dev = device
        self.wrapping_num = 0

    def auto_abort(self):
        if self.bind_stepper in self.box_steppers:
            self.stepper_dev.abort()
            disable = getattr(self.box_steppers[self.bind_stepper], "disable_stepper", None)
            if disable is not None:
                disable()
        self.bind_stepper = "slot-1"

    def feed_done(self, wants_feed):
        """MCB_DONE from the Box at the end of a feed (harness, 2026-12-16, box_autofeed.so of the Max 4 01.01.07.x,
        the Plus 5 01.01.02.x and the Smart 5): _on_done counts a feed that ends with the buffer switch still asking for
        filament (limit_state 1) and sets the count back to 0 for one that ends satisfied. From the WRAP_FEEDS-th in a
        row, whatever the time between them, each schedules wrapping_operate in a reactor callback. auto_start sets the
        count back to 0; auto_abort doesn't."""
        if not wants_feed:
            self.wrapping_num = 0
            return
        self.wrapping_num += 1
        if self.wrapping_num >= WRAP_FEEDS:
            self.reactor.register_callback(lambda eventtime: self.wrapping_operate())

    def wrapping_operate(self):
        """QIDI's wrap handling (harness, 2026-12-16, as feed_done): with no slot bound, nothing. Otherwise the count
        goes back to 0, auto_abort unbinds the slot, and its motor is switched off. Then, while print_stats is printing
        or pause_resume is paused, with filament at the slot's inlet, `!! Code:QDE_004_013; ...` through respond_raw,
        the slot untied from the extruder, pause_resume.send_pause_command(), and run_script("PAUSE\\n\\nM400"). Outside a
        print the message and the untie, with no pause; with the inlet clear, only the untie. Nothing is saved and no
        sub status is set."""
        slot = self.bind_stepper
        if slot not in self.box_steppers:
            return
        box_stepper = self.box_steppers[slot]
        self.wrapping_num = 0
        self.auto_abort()
        printer = self.printer
        state = printer.lookup_object("print_stats").get_status(self.reactor.monotonic())["state"]
        pause_resume = printer.lookup_object("pause_resume")
        active = state == "printing" or pause_resume.is_paused
        if box_stepper.r_endstop_state == 0 or not active:
            self.report("QDE_004_013")
        box_stepper.sync_unbind_extruder()
        if active and box_stepper.r_endstop_state == 0:
            pause_resume.send_pause_command()
            printer.lookup_object("gcode").run_script("PAUSE\n\nM400")

    def buffer(self, wants_feed):
        """The Box buffer switch changes; QIDI keeps what it read and relays it to the Box last set up."""
        self.limit_a_state = int(wants_feed)
        if self.stepper_dev is not None:
            self.stepper_dev.set_limit(self.limit_a_state)

    def cmd_SET_LIMIT_A(self, gcmd):
        """SET_LIMIT_A STATE=: overwrites what QIDI read from the buffer switch, and relays it the same way."""
        self.buffer(int(gcmd.get("STATE")))

    def reset_step_clock(self, slot):
        """Klipper's note_homing_end for a slot's stepper; the Box shuts down if the slot is stepping."""
        device = self.device(slot)
        if device.slot == slot and device.state == 2:
            self.box_shut_down = True
        else:
            self.offsets[slot] = 0.
