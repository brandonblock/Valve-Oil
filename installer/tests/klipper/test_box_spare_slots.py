"""vo_box_spare_slots: inserted Box filament grabs at once without holding the print, idle grabs run to the hub for
their tags one at a time, and a slot the print doesn't use can be ejected mid-print. Issue #662."""
from __future__ import annotations

import ast
import math
import os
import tempfile
import types
import unittest
import zipfile
from unittest import mock

from installer.tests.klipper_fakes import CommandError, load_extra

NEVER = 9999999999999999.


class Trapq:
    def __init__(self, name):
        self.name = name
        self.moves = []


class Ffi:
    def __init__(self):
        self.count = 0

    def gc(self, obj, free):
        return obj

    def trapq_alloc(self):
        self.count += 1
        return Trapq("vo-%d" % self.count)

    def cartesian_stepper_alloc(self, axis):
        self.count += 1
        return "vo-sk-%d" % self.count

    def free(self, obj):
        pass

    trapq_free = free

    def trapq_append(self, trapq, start, accel_t, cruise_t, decel_t, pos, y, z, axis_r, ay, az, start_v,
                     cruise_v, accel):
        trapq.moves.append(types.SimpleNamespace(start=start, end=start + accel_t + cruise_t + decel_t,
                                                 distance=axis_r * (cruise_v * (accel_t + decel_t) / 2.
                                                                    + cruise_v * cruise_t),
                                                 peak=cruise_v, accel=accel, pos=pos))

    def trapq_finalize_moves(self, trapq, free_time, clear_history_time):
        pass


def calc_move_time(dist, speed, accel):
    # Klipper's force_move.calc_move_time.
    axis_r = 1. if dist >= 0. else -1.
    dist = abs(dist)
    accel_t = speed / accel
    cruise_t = (dist - accel_t * speed) / speed
    if cruise_t < 0.:
        speed = math.sqrt(dist * accel)
        accel_t = speed / accel
        cruise_t = 0.
    return axis_r, accel_t, cruise_t, speed


class MotionQueuing:
    """Klipper 0.14's motion_queuing: steps are generated up to `generated`."""

    def __init__(self, ffi):
        self.ffi = ffi
        self.generated = 0.
        self.activity = []

    def allocate_trapq(self):
        return self.ffi.trapq_alloc()

    def calc_step_gen_restart(self, est):
        return self.generated

    def note_mcu_movequeue_activity(self, mq_time, is_step_gen=True):
        self.activity.append(mq_time)

    def wipe_trapq(self, trapq):
        pass


def load_modules(ffi, motion_queuing=False):
    extras = types.ModuleType("extras")
    extras.__path__ = []
    force_move = types.ModuleType("extras.force_move")
    force_move.calc_move_time = calc_move_time
    chelper = types.ModuleType("chelper")
    chelper.get_ffi = lambda: (ffi, ffi)
    # Klipper 0.14's motion_queuing, or none as before 0.14, even after a flow test imported Klipper's.
    stand_ins = {"extras": extras, "extras.force_move": force_move, "chelper": chelper,
                 "extras.motion_queuing": types.ModuleType("extras.motion_queuing") if motion_queuing else None}
    roll = load_extra("box_spool_roll", "extras.vo_box_spool_roll", stand_ins=stand_ins)
    loaded = load_extra("box_loaded_slot", "extras.vo_box_loaded_slot", stand_ins=stand_ins)
    stand_ins.update({"extras.vo_box_spool_roll": roll, "extras.vo_box_loaded_slot": loaded})
    return load_extra("box_spare_slots", "extras.vo_box_spare_slots", stand_ins=stand_ins)


class Mcu:
    def __init__(self, printer):
        self.printer = printer

    def estimated_print_time(self, eventtime):
        return eventtime + self.printer.clock_offset


class Stepper:
    def __init__(self, printer, number):
        self.mcu = Mcu(printer)
        self.name = "slot%d" % number
        self.vendor_tq = Trapq("vendor-%d" % number)
        self.trapq = self.vendor_tq
        self.sk = "vendor-sk"

    def get_name(self):
        return self.name

    def get_mcu(self):
        return self.mcu

    def get_trapq(self):
        return self.trapq

    def set_trapq(self, tq):
        old, self.trapq = self.trapq, tq
        return old

    def get_stepper_kinematics(self):
        return self.sk

    def set_stepper_kinematics(self, sk):
        old, self.sk = self.sk, sk
        return old

    def set_position(self, pos):
        pass


class Slot:
    """box_stepper.so's BoxExtruderStepper for one slot, as far as the module touches it (Max 4 01.01.07.02,
    box_stepper.so aedb3ea8..., static-recovered: the inlet callback, slot_load)."""

    def __init__(self, printer, number, inlet):
        self.printer = printer
        self.number = number
        self.stepper = Stepper(printer, number)
        self.stepper_name = "slot%d" % number
        self.r_endstop_state = 0 if inlet else 1
        self.slot_not_unload = True
        self.is_drying = False
        self.next_cmd_time = 0.
        self.homes = []
        self.load_fails = False
        # Runs inside slot_load, as other reactor work can while it waits.
        self.on_load = None

    def runout_button_callback(self, eventtime, state):
        printer = self.printer
        if self.is_drying:
            return
        self.r_endstop_state = state
        if printer.print_state == "printing" and state == 1:
            name = "runout_%d" % self.number
            printer.variables[name] = printer.variables.get(name, 0) + 1
        printer.variables[self.stepper_name] = 0 if state else 3
        if printer.box_extras.can_load_slot and self.slot_not_unload:
            printer.gcode.run_script("RELOAD_ALL RFID=1 FIRST=%d\nM400\n" % self.number)

    def do_home(self, *args):
        self.homes.append(self.printer.reactor.now)

    def slot_load(self):
        printer = self.printer
        self.do_home()
        if self.on_load is not None:
            self.on_load()
        if self.load_fails or not printer.box_extras.b_endstop_state:
            printer.variables[self.stepper_name] = -1
            return
        printer.loads.append((self.number, printer.box_extras.can_load_slot))
        printer.variables[self.stepper_name] = 1
        printer.variables["last_load_slot"] = "slot16"


class Enable:
    def __init__(self):
        self.enabled = False
        self.events = []

    def is_motor_enabled(self):
        return self.enabled

    def motor_enable(self, print_time):
        self.enabled = True
        self.events.append(("on", print_time))

    def motor_disable(self, print_time):
        self.enabled = False
        self.events.append(("off", print_time))


class StepperEnable:
    def __init__(self):
        self.lines = {}

    def lookup_enable(self, name):
        return self.lines.setdefault(name, Enable())


class Toolhead:
    def __init__(self):
        self.print_time = 0.
        self.last_flush_time = 0.
        self.min_restart_time = 0.
        self.kin_flush_delay = 0.001
        self.dwells = []

    def note_mcu_movequeue_activity(self, mq_time, set_step_gen_time=False):
        pass

    def dwell(self, delay):
        self.dwells.append(delay)


class Status:
    def __init__(self, status):
        self.status = status

    def get_status(self, eventtime):
        return self.status


class BoxExtras:
    def __init__(self):
        self.can_load_slot = True
        self.b_endstop_state = 1
        self.status = {"is_tool_change": 0, "box_button_state": 0}

    def get_status(self, eventtime):
        return self.status


class Reader:
    def __init__(self, printer):
        self.printer = printer

    def start_rfid_read(self, stepper):
        self.printer.reads.append(stepper.number)


class Gcode:
    error = CommandError

    def __init__(self, printer):
        self.printer = printer
        self.handlers = {}
        self.scripts = []
        self.responses = []

    def register_command(self, name, func, desc=None):
        if func is None:
            return self.handlers.pop(name, None)
        assert name not in self.handlers, name
        self.handlers[name] = func

    def run_script(self, script):
        self.scripts.append(script)
        for line in script.strip().split("\n"):
            parts = line.split()
            params = dict(part.split("=", 1) for part in parts[1:])
            self.handlers[parts[0]](GCmd(parts[0], params))

    def respond_info(self, msg):
        self.responses.append(msg)

    def respond_raw(self, msg):
        self.responses.append(msg)

    def create_gcode_command(self, cmd, line, params):
        return GCmd(cmd, params)


class GCmd:
    error = CommandError

    def __init__(self, cmd, params):
        self.cmd, self.params = cmd, params
        self.responses = []

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        if name not in self.params:
            if default is None:
                raise CommandError("missing " + name)
            return default
        return int(self.params[name])

    def respond_info(self, msg):
        self.responses.append(msg)


class SaveVariables:
    def __init__(self, variables):
        self.allVariables = variables

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.allVariables[gcmd.get("VARIABLE")] = ast.literal_eval(gcmd.get("VALUE"))


class McuButtons:
    def __init__(self):
        self.callbacks = []


class Buttons:
    def __init__(self, slots):
        self.mcu_buttons = {}
        for number, slot in slots.items():
            mcu = self.mcu_buttons.setdefault("mcu_box%d" % (number // 4 + 1), McuButtons())
            mcu.callbacks.append((1 << len(mcu.callbacks), len(mcu.callbacks), slot.runout_button_callback))


class Reactor:
    NOW = 0.
    NEVER = NEVER

    def __init__(self):
        self.now = 100.
        self.timers = []

    def monotonic(self):
        return self.now

    def register_timer(self, callback, waketime=NEVER):
        timer = types.SimpleNamespace(callback=callback, waketime=waketime)
        self.timers.append(timer)
        return timer

    def update_timer(self, timer, waketime):
        timer.waketime = waketime

    def pause(self, waketime):
        self.advance(waketime)
        return self.now

    def advance(self, until):
        while True:
            due = [t for t in self.timers if t.waketime <= until and not getattr(t, "running", False)]
            if not due:
                self.now = max(self.now, until)
                return
            timer = min(due, key=lambda t: t.waketime)
            self.now = max(self.now, timer.waketime)
            timer.running = True
            try:
                timer.waketime = timer.callback(self.now)
            finally:
                timer.running = False


class RollMover:
    """vo_box_spool_roll's SlotMover turning a spool until `end` (print time)."""

    def __init__(self, printer, end):
        self.printer = printer
        self.held = {"end": end}
        self.trapq, self.sk = "roll-tq", "roll-sk"
        self.forced = False

    def release(self, eventtime, busy=False, switch_off=False, force=False):
        if not force and eventtime + self.printer.clock_offset < self.held["end"]:
            return False
        self.forced = force
        self.held = None
        return True


class Runout:
    """The parts of vo_box_runout_continue that vo_box_spare_slots reads: the runout setting and each slot's
    (type, filament, vendor, color)."""

    def __init__(self, printer, mode):
        self.printer, self.runout_mode = printer, mode

    def mode(self):
        return self.runout_mode

    def filament(self, slot, eventtime):
        variables = self.printer.variables
        return (str(variables.get("type_slot%d" % slot, "")), str(variables.get("filament_slot%d" % slot, "")), "",
                str(variables.get("color_slot%d" % slot, "")))

    def orders(self):
        return {}

    def order_for(self, tool, slot, orders):
        return None


class Printer:
    """One USB QIDI Box, slots 0-3; slot 0 is loaded and printing T0, the rest empty unless given. The file's tools are
    read in the first half second."""

    def __init__(self, *, print_state="printing", inlets=(True, False, False, False), variables=None,
                 motion_queuing=False, file_text=b"; used_extruders = 0\n", runout=None, plate_text=None):
        self.ffi = Ffi()
        self.module = load_modules(self.ffi, motion_queuing)
        self.reactor = Reactor()
        self.clock_offset = 10.
        self.print_state = print_state
        self.variables = {"slot0": 2, "slot1": 0, "slot2": 0, "slot3": 0, "slot_sync": "slot0",
                          "last_load_slot": "slot0", "value_t0": "slot0", "box_count": 1, "auto_read_rfid": 1}
        self.variables.update(variables or {})
        self.loads, self.reads = [], []
        self.gcode = Gcode(self)
        self.gcode.register_command("RELOAD_ALL", lambda gcmd: self.qidi_reloads.append(gcmd.params))
        self.gcode.register_command("M400", lambda gcmd: self.toolhead.dwell(0.))
        self.qidi_reloads = []
        self.toolhead = Toolhead()
        self.stepper_enable = StepperEnable()
        self.box_extras = BoxExtras()
        self.box_extras.b_endstop_state = 0 if print_state in ("printing", "paused") else 1
        self.task = {"flow_id": None, "current_queue": [], "current_step": "", "is_paused": False}
        self.file = None
        self.extracted = None
        current_file = None
        if plate_text is not None:
            # A 3MF prints from the plate G-code the virtual SD card extracts. Its file object names the 3MF and
            # lists the files it extracted, which it removes on close.
            handle, self.file = tempfile.mkstemp(suffix=".gcode.3mf")
            os.close(handle)
            with zipfile.ZipFile(self.file, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("Metadata/plate_1.gcode", plate_text)
            handle, self.extracted = tempfile.mkstemp(suffix="_plate_1.gcode")
            os.write(handle, plate_text)
            os.close(handle)
            current_file = types.SimpleNamespace(name=self.file, physical_paths=[self.extracted, "plate_1.png"])
        elif file_text is not None:
            handle, self.file = tempfile.mkstemp(suffix=".gcode")
            os.write(handle, file_text)
            os.close(handle)
        self.objects = {
            "gcode": self.gcode,
            "toolhead": self.toolhead,
            "stepper_enable": self.stepper_enable,
            "save_variables": SaveVariables(self.variables),
            "print_stats": types.SimpleNamespace(get_status=lambda e: {"state": self.print_state}),
            "multi_color_controller": types.SimpleNamespace(get_status=lambda e: {"task": self.task}),
            "box_extras": self.box_extras,
            "extruder": types.SimpleNamespace(get_trapq=lambda: "extruder-tq"),
            "virtual_sdcard": types.SimpleNamespace(file_path=lambda: self.file, current_file=current_file),
            "box_autofeed": types.SimpleNamespace(bind_stepper="slot0"),
            "box_rfid card_reader_1": Reader(self),
            "box_rfid card_reader_2": Reader(self),
        }
        if runout is not None:
            self.objects["vo_box_runout_continue"] = Runout(self, runout)
        if motion_queuing:
            self.motion_queuing = MotionQueuing(self.ffi)
            self.objects["motion_queuing"] = self.motion_queuing
        self.slots = {n: Slot(self, n, inlet) for n, inlet in enumerate(inlets)}
        for number, slot in self.slots.items():
            self.objects["box_stepper slot%d" % number] = slot
        self.objects["buttons"] = Buttons(self.slots)
        self.handlers = {}
        self.spare = self.module.load_config(types.SimpleNamespace(get_printer=lambda: self))
        self.objects["vo_box_spare_slots"] = self.spare
        for event in ("klippy:connect", "klippy:ready"):
            for callback in self.handlers.get(event, []):
                callback()
        self.run(0.5)

    def close(self):
        for path in (self.file, self.extracted):
            if path:
                os.unlink(path)

    # Klipper's Printer
    def get_reactor(self):
        return self.reactor

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self, module):
        return [(name, obj) for name, obj in self.objects.items() if name.split()[0] == module]

    def load_object(self, config, name):
        return self.objects[name]

    def is_shutdown(self):
        return False

    # What the test does
    def press(self, number, state):
        """The slot's inlet sensor changes; Klipper's buttons call whatever callback is registered for it."""
        mcu = self.objects["buttons"].mcu_buttons["mcu_box%d" % (number // 4 + 1)]
        mcu.callbacks[number % 4][2](self.reactor.now, state)

    def insert(self, *numbers):
        for number in numbers:
            self.press(number, 0)

    def run(self, seconds):
        self.reactor.advance(self.reactor.now + seconds)

    def moves(self, number):
        """The slot's moves on Valve Oil's queues."""
        mover = self.spare.movers.get(number)
        return list(mover.trapq.moves) if mover else []

    def status(self):
        return self.spare.get_status(self.reactor.now)


class GrabTests(unittest.TestCase):
    def printer(self, **kwargs):
        printer = Printer(**kwargs)
        self.addCleanup(printer.close)
        return printer

    def test_insert_while_printing_grabs_without_touching_the_gcode_queue(self):
        # QIDI's insert callback sends RELOAD_ALL and M400 mid-print, and the M400 waits for every queued move.
        printer = self.printer()
        printer.toolhead.print_time = 113.
        printer.insert(2)
        self.assertEqual(printer.gcode.scripts, [])
        self.assertEqual(printer.toolhead.dwells, [])
        self.assertEqual(printer.variables["slot2"], 3)
        self.assertTrue(printer.box_extras.can_load_slot)
        self.assertEqual(printer.status()["queued"], [2])
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])
        (move,) = printer.moves(2)
        self.assertGreater(move.start, 113.)
        self.assertAlmostEqual(move.distance, 50.)
        self.assertAlmostEqual(move.end - move.start, 2.)
        self.assertAlmostEqual(move.peak, 50.)
        printer.run(10.)
        stepper = printer.slots[2].stepper
        self.assertEqual((stepper.get_trapq(), stepper.get_stepper_kinematics()), (stepper.vendor_tq, "vendor-sk"))
        self.assertFalse(printer.stepper_enable.lookup_enable("slot2").enabled)
        self.assertEqual(printer.variables["slot2"], 3)
        self.assertEqual(printer.status(), {"print_slots": [0], "print_tools": [0], "moving": [], "queued": []})
        # A slot grabbed mid-print keeps its tag unread after the print.
        printer.print_state = "complete"
        printer.box_extras.b_endstop_state = 1
        printer.run(5.)
        self.assertEqual((printer.loads, printer.reads, printer.gcode.scripts), ([], [], []))

    def test_several_inserts_grab_together_staggered(self):
        printer = self.printer(print_state="standby", variables={"auto_read_rfid": 0})
        printer.insert(1, 2, 3)
        printer.run(0.2)
        starts = [printer.moves(n)[0].start for n in (1, 2, 3)]
        self.assertEqual(printer.status()["moving"], [1, 2, 3])
        self.assertAlmostEqual(starts[1] - starts[0], self_stagger(printer))
        self.assertAlmostEqual(starts[2] - starts[1], self_stagger(printer))
        self.assertEqual(len({id(printer.spare.movers[n].trapq) for n in (1, 2, 3)}), 3)
        printer.run(10.)
        self.assertEqual(printer.status()["moving"], [])
        self.assertEqual(printer.loads, [])

    def test_idle_inserts_run_to_the_hub_one_at_a_time_for_their_tags(self):
        printer = self.printer(print_state="standby")
        printer.insert(3, 1)
        printer.run(0.2)
        self.assertEqual(printer.loads, [])
        printer.run(10.)
        # Slot order, each through Valve Oil's command, with QIDI's insert gate off while it runs.
        self.assertEqual(printer.reads, [1, 3])
        self.assertEqual(printer.loads, [(1, False), (3, False)])
        self.assertEqual(printer.gcode.scripts, ["_VO_BOX_SPARE_SLOT_HUB SLOT=1", "_VO_BOX_SPARE_SLOT_HUB SLOT=3"])
        self.assertTrue(printer.box_extras.can_load_slot)
        self.assertEqual((printer.variables["slot1"], printer.variables["slot3"]), (1, 1))
        # Every grab had run and handed its motor back before the first hub run.
        last_grab_end = max(printer.moves(n)[0].end for n in (1, 3))
        self.assertGreater(printer.slots[1].homes[0] + printer.clock_offset, last_grab_end)

    def test_idle_insert_is_the_grab_only_without_tag_reads_or_with_filament_at_the_hub(self):
        for name, kwargs, hub in (("RFID read off", {"variables": {"auto_read_rfid": 0}}, 1),
                                  ("hub occupied", {}, 0)):
            with self.subTest(name):
                printer = self.printer(print_state="standby", **kwargs)
                printer.box_extras.b_endstop_state = hub
                printer.insert(2)
                printer.run(10.)
                self.assertEqual(len(printer.moves(2)), 1)
                self.assertEqual((printer.loads, printer.reads, printer.gcode.scripts), ([], [], []))
                self.assertEqual(printer.variables["slot2"], 3)

    def test_a_hub_run_is_sent_once_when_the_timer_runs_again_during_it(self):
        # Stock Klipper runs a timer again when it's woken while its callback waits in run_script.
        printer = self.printer(print_state="standby")

        def again():
            printer.spare._tick(printer.reactor.now)
            printer.gcode.run_script("_VO_BOX_SPARE_SLOT_HUB SLOT=1")
        printer.slots[1].on_load = again
        printer.insert(1, 2)
        printer.run(10.)
        hub_runs = [script for script in printer.gcode.scripts if script.startswith("_VO_BOX_SPARE_SLOT_HUB")]
        self.assertEqual(hub_runs, ["_VO_BOX_SPARE_SLOT_HUB SLOT=1", "_VO_BOX_SPARE_SLOT_HUB SLOT=1",
                                    "_VO_BOX_SPARE_SLOT_HUB SLOT=2"])
        self.assertEqual(printer.loads, [(1, False), (2, False)])
        self.assertEqual(len(printer.slots[1].homes), 1)

    def test_a_failed_hub_run_stops_the_rest(self):
        printer = self.printer(print_state="standby")
        printer.slots[1].load_fails = True
        printer.insert(1, 2)
        printer.run(10.)
        self.assertEqual(printer.variables["slot1"], -1)
        self.assertEqual(printer.gcode.scripts, ["_VO_BOX_SPARE_SLOT_HUB SLOT=1"])
        self.assertEqual(printer.status()["queued"], [])

    def test_grabs_wait_while_the_box_is_busy_and_drop_a_cleared_inlet(self):
        cases = {
            "QIDI task": lambda p, on: p.task.update(flow_id=13 if on else None),
            "paused QIDI task": lambda p, on: p.task.update(is_paused=on),
            "tool change": lambda p, on: p.box_extras.status.update(is_tool_change=int(on)),
            "Box button": lambda p, on: p.box_extras.status.update(box_button_state=int(on)),
        }
        for name, busy in cases.items():
            with self.subTest(name):
                printer = self.printer()
                busy(printer, True)
                printer.insert(2, 3)
                printer.run(5.)
                self.assertEqual(printer.moves(2) + printer.moves(3), [])
                self.assertEqual(printer.status()["queued"], [2, 3])
                printer.press(3, 1)
                busy(printer, False)
                printer.run(0.2)
                self.assertEqual(len(printer.moves(2)), 1)
                self.assertEqual(printer.moves(3), [])
                self.assertEqual(printer.status()["queued"], [])

    def test_the_timer_reads_qidis_box_status_only_while_it_holds_a_motor(self):
        # Reading QIDI's whole Box status every second with nothing moving took about 1% of Klipper's main thread on
        # the Max 4. Handing back a motor QIDI's Box code took still waits while the Box is busy.
        printer = self.printer(print_state="standby", variables={"auto_read_rfid": 0})
        reads = []
        printer.objects["multi_color_controller"] = types.SimpleNamespace(
            get_status=lambda e: reads.append("multi_color_controller") or {"task": printer.task})
        box_status = printer.box_extras.get_status
        printer.box_extras.get_status = lambda e: reads.append("box_extras") or box_status(e)
        printer.run(10.)
        self.assertEqual(reads, [])
        printer.insert(2)
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])
        mover = printer.spare.movers[2]
        printer.task.update(flow_id=13)
        with mock.patch.object(mover, "release", wraps=mover.release) as release:
            printer.run(0.2)
        self.assertTrue(release.call_args_list)
        self.assertTrue(all(call.args[1] is True for call in release.call_args_list))
        printer.task.update(flow_id=None)
        printer.run(10.)
        self.assertEqual(printer.status()["moving"], [])
        reads.clear()
        printer.run(10.)
        self.assertEqual(reads, [])

    def test_insert_while_paused_runs_qidis_reload_as_on_stock(self):
        # QIDI's callback and RELOAD_ALL check only for printing; a resume after a runout relies on them.
        printer = self.printer(print_state="paused", inlets=(True, False, True, True))
        printer.task.update(flow_id=13)
        printer.print_state = "printing"
        printer.insert(3)
        self.assertEqual(printer.status()["queued"], [3])
        printer.print_state = "paused"
        printer.task.update(flow_id=None)
        printer.insert(2)
        printer.gcode.run_script("RELOAD_ALL FIRST=3")
        self.assertEqual(printer.gcode.scripts[0], "RELOAD_ALL RFID=1 FIRST=2\nM400\n")
        self.assertEqual(printer.qidi_reloads, [{"RFID": "1", "FIRST": "2"}, {"FIRST": "3"}])
        self.assertEqual(printer.toolhead.dwells, [0.])
        printer.run(5.)
        self.assertEqual((printer.status()["queued"], printer.moves(2), printer.moves(3)), ([], [], []))

    def test_while_printing_one_slot_moves_at_a_time_in_queue_order(self):
        printer = self.printer(inlets=(True, False, True, False), variables={"slot2": 3})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](GCmd("VO_BOX_SLOT_EJECT", {"SLOT": "2"}))
        printer.insert(3, 1)
        printer.run(0.2)
        self.assertEqual((printer.status()["moving"], printer.status()["queued"]), ([2], [1, 3]))
        printer.run(5.)
        printer.press(2, 1)
        printer.run(20.)
        eject_end = printer.moves(2)[-1].end
        (grab_3,), (grab_1,) = printer.moves(3), printer.moves(1)
        self.assertGreater(grab_3.start, eject_end)
        self.assertGreater(grab_1.start, grab_3.end)
        self.assertEqual(printer.status()["moving"], [])

    def test_while_printing_nothing_starts_during_a_spool_roll(self):
        printer = self.printer()
        roll = RollMover(printer, NEVER)
        printer.objects["vo_box_spool_roll"] = types.SimpleNamespace(mover=roll, trapq=roll.trapq, sk=roll.sk)
        printer.insert(2)
        printer.run(2.)
        self.assertEqual(printer.moves(2), [])
        roll.held = None
        printer.run(0.2)
        self.assertEqual(len(printer.moves(2)), 1)

    def test_a_motor_on_no_queue_grabs(self):
        printer = self.printer()
        printer.slots[2].stepper.trapq = None
        printer.insert(2)
        printer.run(10.)
        self.assertEqual(len(printer.moves(2)), 1)
        self.assertIsNone(printer.slots[2].stepper.trapq)
        self.assertEqual(printer.status()["moving"], [])

    def test_slots_qidi_or_another_module_holds_never_grab(self):
        printer = self.printer(inlets=(True, True, True, True),
                               variables={"slot1": 1, "slot_sync": "slot0", "last_load_slot": "slot0"})
        printer.slots[2].stepper.trapq = "extruder-tq"
        printer.objects["box_autofeed"].bind_stepper = "slot3"
        printer.spare.cmd_RELOAD_ALL(GCmd("RELOAD_ALL", {"FIRST": "0"}))
        printer.spare.cmd_RELOAD_ALL(GCmd("RELOAD_ALL", {"FIRST": "1"}))
        printer.spare.cmd_RELOAD_ALL(GCmd("RELOAD_ALL", {"FIRST": "3"}))
        printer.run(5.)
        self.assertEqual([n for n in range(4) if printer.moves(n)], [])
        # A slot geared to the extruder waits rather than moving.
        printer.variables.update(slot2=3)
        printer.spare.cmd_RELOAD_ALL(GCmd("RELOAD_ALL", {"FIRST": "2"}))
        printer.run(5.)
        self.assertEqual(printer.moves(2), [])

    def test_console_reload_all_queues_its_slot_and_never_raises(self):
        printer = self.printer(inlets=(True, False, True, False))
        printer.gcode.run_script("RELOAD_ALL FIRST=2")
        for bad in ("RELOAD_ALL FIRST=x", "RELOAD_ALL FIRST=9"):
            printer.gcode.run_script(bad)
        self.assertEqual(printer.qidi_reloads, [])
        self.assertEqual(printer.status()["queued"], [2])

    def test_insert_during_drying_or_an_eject_sends_nothing(self):
        printer = self.printer(print_state="standby")
        printer.slots[2].is_drying = True
        printer.insert(2)
        printer.slots[3].slot_not_unload = False
        printer.insert(3)
        printer.run(5.)
        self.assertEqual((printer.status()["queued"], printer.moves(2), printer.moves(3)), ([], [], []))
        self.assertEqual(printer.gcode.scripts, [])

    def test_klipper_0_14_starts_after_generated_steps(self):
        printer = self.printer(motion_queuing=True)
        printer.motion_queuing.generated = 140.
        printer.insert(2)
        printer.run(0.2)
        (move,) = printer.moves(2)
        self.assertGreater(move.start, 140.)
        self.assertIn(move.end, printer.motion_queuing.activity)


def self_stagger(printer):
    return printer.module.STAGGER


class QidiMotionTests(unittest.TestCase):
    def test_qidi_slot_motion_waits_for_a_grab_to_finish(self):
        printer = Printer(print_state="standby", variables={"auto_read_rfid": 0})
        printer.insert(2)
        printer.run(0.2)
        (grab,) = printer.moves(2)
        printer.slots[3].do_home()
        # The slot's motor is handed back before QIDI moves another slot, since a hub trigger stops them all.
        self.assertGreater(printer.slots[3].homes[0] + printer.clock_offset, grab.end)
        self.assertEqual(printer.status()["moving"], [])

    def test_qidi_slot_motion_waits_for_a_spool_roll(self):
        printer = Printer(print_state="standby")
        end = printer.reactor.now + printer.clock_offset + 1.5
        roll = RollMover(printer, end)
        printer.objects["vo_box_spool_roll"] = types.SimpleNamespace(mover=roll, trapq=roll.trapq, sk=roll.sk)
        printer.slots[3].do_home()
        self.assertGreaterEqual(printer.slots[3].homes[0] + printer.clock_offset, end)
        self.assertIsNone(roll.held)
        self.assertFalse(roll.forced)

    def test_qidi_takes_the_motors_back_when_its_wait_runs_out(self):
        printer = Printer(print_state="standby", variables={"auto_read_rfid": 0})
        printer.insert(2)
        printer.run(0.2)
        with mock.patch.object(printer.module, "QIDI_WAIT_LIMIT", 0.5):
            printer.slots[3].do_home()
        (grab,) = printer.moves(2)
        self.assertLess(printer.slots[3].homes[0] + printer.clock_offset, grab.end)
        stepper = printer.slots[2].stepper
        self.assertEqual((stepper.get_trapq(), stepper.get_stepper_kinematics()), (stepper.vendor_tq, "vendor-sk"))
        self.assertEqual(printer.status()["moving"], [])

    def test_eject_stops_for_qidi_and_carries_on_after(self):
        printer = Printer(inlets=(True, False, True, False), variables={"slot2": 3})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](GCmd("VO_BOX_SLOT_EJECT", {"SLOT": "2"}))
        printer.run(0.2)
        printer.task.update(flow_id=13)
        printer.slots[0].do_home()
        pieces = len(printer.moves(2))
        self.assertGreater(printer.slots[0].homes[0] + printer.clock_offset, printer.moves(2)[-1].end)
        self.assertFalse(printer.spare.movers[2].owns())
        self.assertTrue(printer.slots[2].slot_not_unload)
        printer.run(10.)
        self.assertEqual(len(printer.moves(2)), pieces)
        self.assertEqual(printer.status()["queued"], [2])
        printer.task.update(flow_id=None)
        printer.run(1.)
        self.assertGreater(len(printer.moves(2)), pieces)
        self.assertFalse(printer.slots[2].slot_not_unload)


class EjectTests(unittest.TestCase):
    def printer(self, **kwargs):
        kwargs.setdefault("inlets", (True, False, True, False))
        variables = {"slot2": 3}
        variables.update(kwargs.pop("variables", {}))
        printer = Printer(variables=variables, **kwargs)
        self.addCleanup(printer.close)
        return printer

    def eject(self, printer, slot):
        gcmd = GCmd("VO_BOX_SLOT_EJECT", {"SLOT": str(slot)})
        printer.gcode.handlers["VO_BOX_SLOT_EJECT"](gcmd)
        return gcmd

    def test_eject_backs_out_until_the_inlet_clears_then_frees_the_filament(self):
        printer = self.printer()
        gcmd = self.eject(printer, 2)
        self.assertEqual(printer.status()["queued"], [2])
        printer.run(0.2)
        self.assertEqual(printer.status()["moving"], [2])
        self.assertFalse(printer.slots[2].slot_not_unload)
        self.assertEqual(printer.variables["slot2"], 3)
        printer.run(6.)
        printer.press(2, 1)
        printer.run(20.)
        moves = printer.moves(2)
        self.assertTrue(all(move.distance < 0 and move.accel == 50. for move in moves))
        # 100 mm pieces at QIDI's 100 mm/s and 50 mm/s^2 peak at about 71 mm/s.
        self.assertTrue(all(abs(move.distance) <= 100.001 for move in moves))
        self.assertAlmostEqual(max(move.peak for move in moves), math.sqrt(100. * 50.))
        self.assertAlmostEqual(moves[-1].distance, -printer.module.EJECT_FREE)
        self.assertEqual(printer.variables["slot2"], 0)
        # Not counted as a runout, as QIDI's callback would.
        self.assertNotIn("runout_2", printer.variables)
        self.assertTrue(printer.slots[2].slot_not_unload)
        self.assertFalse(printer.stepper_enable.lookup_enable("slot2").enabled)
        self.assertEqual(printer.status(), {"print_slots": [0], "print_tools": [0], "moving": [], "queued": []})
        self.assertEqual(printer.toolhead.dwells, [])
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)
        self.assertEqual(gcmd.responses, ["Ejecting Box slot 1C."])

    def test_eject_that_never_clears_stops_at_qidis_limit(self):
        printer = self.printer()
        self.eject(printer, 2)
        printer.run(400.)
        moved = -sum(move.distance for move in printer.moves(2))
        self.assertAlmostEqual(moved, printer.module.EJECT_LIMIT)
        self.assertEqual(printer.variables["slot2"], -1)
        self.assertTrue(printer.slots[2].slot_not_unload)
        self.assertTrue(any(line.startswith("!! Box slot 1C eject stopped") for line in printer.gcode.responses))
        self.assertEqual(printer.status()["queued"], [])

    def test_qidi_motion_during_the_last_piece_frees_the_filament_after(self):
        printer = self.printer()
        self.eject(printer, 2)
        printer.run(3.)
        printer.press(2, 1)
        printer.task.update(flow_id=13)
        printer.slots[0].do_home()
        self.assertNotEqual(printer.moves(2)[-1].distance, -printer.module.EJECT_FREE)
        self.assertEqual(printer.status()["queued"], [2])
        printer.task.update(flow_id=None)
        printer.run(10.)
        self.assertAlmostEqual(printer.moves(2)[-1].distance, -printer.module.EJECT_FREE)
        self.assertGreater(printer.moves(2)[-1].start, printer.slots[0].homes[0] + printer.clock_offset)
        self.assertEqual(printer.variables["slot2"], 0)
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)
        self.assertEqual(printer.status()["queued"], [])

    def test_an_inlet_that_clears_during_the_last_piece_is_ejected_not_failed(self):
        printer = self.printer()
        self.eject(printer, 2)
        limit = printer.module.EJECT_LIMIT
        while True:
            printer.run(0.05)
            moves = printer.moves(2)
            # Past the point where the next piece would have been queued.
            if -sum(m.distance for m in moves) >= limit \
                    and printer.reactor.now + printer.clock_offset > moves[-1].end - 0.9:
                break
        printer.press(2, 1)
        printer.run(10.)
        self.assertEqual(printer.variables["slot2"], 0)
        self.assertAlmostEqual(printer.moves(2)[-1].distance, -printer.module.EJECT_FREE)
        self.assertFalse(any(line.startswith("!!") for line in printer.gcode.responses))
        self.assertIn("Box slot 1C ejected.", printer.gcode.responses)

    def test_an_eject_before_the_file_is_read_refuses_an_unmapped_tools_slot(self):
        # With QIDI's Box controller an unmapped T2 prints from slot 2.
        printer = self.printer(file_text=None)
        self.assertEqual(printer.status()["print_slots"], [0, 1, 2, 3])
        with self.assertRaises(CommandError):
            self.eject(printer, 2)

    def test_eject_refuses_slots_the_print_may_use_and_outside_printing(self):
        cases = {
            "not printing": ({"print_state": "paused"}, 2),
            "the loaded slot": ({}, 0),
            "no filament at the inlet": ({}, 1),
            "a slot a tool maps": ({"variables": {"value_t1": "slot2"}, "file_text": b"; used_extruders = 0;1\n"}, 2),
            "a runout would continue from it": (
                {"runout": "type_color", "variables": {"type_slot0": "PLA", "color_slot0": 3,
                                                       "type_slot2": "PLA", "color_slot2": 3}}, 2),
            "a tool change": ({}, 2),
        }
        for name, (kwargs, slot) in cases.items():
            with self.subTest(name):
                printer = self.printer(**kwargs)
                if name == "a tool change":
                    printer.box_extras.status["is_tool_change"] = 1
                with self.assertRaises(CommandError):
                    self.eject(printer, slot)
                printer.run(5.)
                self.assertEqual(printer.moves(slot), [])


class PrintSlotsTests(unittest.TestCase):
    def printer(self, text, **kwargs):
        printer = Printer(file_text=text, **kwargs)
        self.addCleanup(printer.close)
        printer.run(5.)
        return printer

    def test_the_file_names_the_tools_and_value_t_maps_them(self):
        variables = {"value_t0": "slot0", "value_t1": "slot3", "value_t2": "slot2", "slot_sync": "slot0"}
        cases = {
            "QIDI Studio": b"; used_extruders = 0;2\nG1 X1\n",
            "OrcaSlicer": b"G1 X1\n; filament used [mm] = 120.5,0.00,33.1\n",
            "PrusaSlicer": b"; referenced_tools = 0,2\nG1 X1\n",
        }
        for name, text in cases.items():
            with self.subTest(name):
                printer = self.printer(text, variables=variables)
                self.assertEqual(printer.status()["print_slots"], [0, 2])

    def test_a_3mf_is_read_from_its_extracted_plate(self):
        # OrcaSlicer's plate G-code in a 3MF gives every filament's length in its config block.
        plate = b"; generated by OrcaSlicer 2.5.4\nG1 X1\n; filament used [mm] = 0.00, 748.72, 0.00, 0.00\n" * 50
        printer = Printer(file_text=None, plate_text=plate, variables={"value_t1": "slot1"})
        self.addCleanup(printer.close)
        printer.run(5.)
        self.assertEqual(printer.status()["print_slots"], [0, 1])

    def test_without_tools_every_tool_counts(self):
        # T1 maps to slot 3, and the unmapped T2 and T3 print from slots 2 and 3.
        printer = self.printer(b"G1 X1\n", variables={"value_t1": "slot3", "value_t2": "", "value_t3": ""})
        self.assertEqual(printer.status()["print_slots"], [0, 2, 3])

    def test_large_file_is_read_at_its_ends_only(self):
        middle = b"; used_extruders = 3\n"
        text = b"; HEADER\n" + b"G1 X1 Y1\n" * 200000 + middle + b"G1 X1 Y1\n" * 200000 + b"; used_extruders = 1\n"
        printer = self.printer(text, variables={"value_t1": "slot1", "value_t3": "slot3"})
        self.assertEqual(printer.status()["print_slots"], [0, 1])

    def test_slots_a_runout_could_switch_to_count(self):
        """Same type and color: a slot of the same type in another color stays free until it's edited to match."""
        variables = {"type_slot0": "PLA", "color_slot0": 3, "type_slot1": "pla", "color_slot1": 3,
                     "type_slot2": "PLA", "color_slot2": 4}
        printer = self.printer(b"; used_extruders = 0\n", variables=variables, inlets=(True, True, True, False),
                               runout="type_color")
        self.assertEqual(printer.status()["print_slots"], [0, 1])
        # A filament edit is picked up.
        printer.variables["color_slot2"] = 3
        printer.run(2.)
        self.assertEqual(printer.status()["print_slots"], [0, 1, 2])

    def test_same_type_counts_every_color_and_pause_none(self):
        variables = {"type_slot0": "PLA", "color_slot0": 3, "type_slot1": "PLA", "color_slot1": 4,
                     "type_slot2": "PETG", "color_slot2": 3}
        for mode, slots in (("type", [0, 1]), ("pause", [0])):
            with self.subTest(mode):
                printer = self.printer(b"; used_extruders = 0\n", variables=variables,
                                       inlets=(True, True, True, False), runout=mode)
                self.assertEqual(printer.status()["print_slots"], slots)

    def test_outside_a_print_there_are_none(self):
        printer = Printer(print_state="standby")
        printer.run(2.)
        self.assertIsNone(printer.status()["print_slots"])


if __name__ == "__main__":
    unittest.main()
