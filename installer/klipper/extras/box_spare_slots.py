# QIDI Box spare slots for Valve Oil: inserts that grab at once, and eject of
# the slots a print doesn't use, during prints too.
#
# Inserting filament into a slot runs QIDI's inlet callback
# (runout_button_callback on the slot's box_stepper), which saves the slot as
# 3 (filament at the inlet) and sends `RELOAD_ALL RFID=1 FIRST=<n>` and `M400`
# through the G-code queue. RELOAD_ALL does nothing while printing, but the
# M400 still waits for every queued toolhead move. Otherwise it runs the slot
# to the hub inside the command, one slot at a time, or with the hub occupied
# grabs it 50 mm. This module takes over both while printing and between
# prints:
#
# - Each slot's inlet callback runs QIDI's own with box_extras.can_load_slot
#   off, so QIDI does its own bookkeeping and sends nothing. Where QIDI would
#   have sent RELOAD_ALL for an insert, the slot is queued here instead.
#   RELOAD_ALL from the console queues its FIRST slot the same way, or
#   without FIRST runs every slot QIDI's would to the hub between prints.
# - Queued slots grab: 50 mm forward with QIDI's do_move(50, 80, 50) profile,
#   the motor off afterwards, saved state 3. Between prints every queued slot
#   grabs at once, starts STAGGER apart. While printing only one of this
#   module's slot moves, grab or eject, runs at a time, in the order they were
#   queued, and none while vo_box_spool_roll turns a spool: QIDI never runs
#   two slot motors together, and the Box's supply and CPU with several on
#   are unmeasured, while a Box that resets mid-print fails the print.
#   Measurements of two to four motors at once would let this be raised.
#   Nothing starts while a QIDI Box task runs or is paused, a tool change is
#   under way, the Box's own button is in use, or QIDI's Box code moves a
#   slot. Queued slots wait for those to clear, and a slot whose inlet clears
#   is dropped.
# - Between prints with saved auto_read_rfid 1 and the hub clear, once every
#   grab has run, each slot inserted between prints runs to the hub and
#   parks, one at a time in slot order, through _VO_BOX_SPARE_SLOT_HUB, which
#   reads its tag on the way as RELOAD_ALL does. A failed run stops the rest.
#   A slot inserted during a print, or with filament at the hub, stays
#   grabbed.
#
# While a print is paused, QIDI's callback and RELOAD_ALL run as on stock, so
# an insert during a runout recovery grabs or loads as QIDI's resume expects.
#
# VO_BOX_SLOT_EJECT SLOT=<n> ejects a slot the running print doesn't use,
# while printing. It queues and returns at once. The slot moves back in
# EJECT_PIECE moves at QIDI's eject speed and acceleration, and the inlet
# sensor is read before each next one is queued. Once it clears, the slot
# moves EJECT_FREE further so the filament is free; if QIDI's Box code needs
# the Box first, that move runs once it's done. When the inlet still reads
# filament once EJECT_LIMIT mm have run, as QIDI's eject limit, the slot is
# saved -1. It saves the slot and slot_not_unload as QIDI's eject does. The
# inlet clearing is recorded here, since QIDI's callback would count it as a
# runout of that slot, and on the Q2 would also stop the Box buffer's feed
# control for the filament printing.
#
# Slots never moved: the slot auto-feed is bound to, slot_sync,
# last_load_slot, the slot at the hub, a slot with filament past its slot
# (saved 1, 2, or -2), a slot geared to the extruder, and a slot another Valve
# Oil module has the motor of. Every slot shares the hub and toolhead endstops,
# whose trigger stops every slot motor, so each of QIDI's slot motions first
# waits for this module's and vo_box_spool_roll's moves to run and hands their
# motors back, taking them back at once after QIDI_WAIT_LIMIT. Eject stops
# queueing pieces while QIDI's Box code needs the Box and carries on once
# it's done. Grabs can't be cut short, so the wait is about 2 s.
#
# Moves run on SlotMover (vo_box_spool_roll), from this module's timer, and
# never touch the toolhead's queue. QIDI's next_cmd_time is left alone, since
# QIDI's do_move dwells the toolhead until it.
#
# print_slots names every slot the running print uses or may switch to: the
# tools the file names, read once per print from its first and last MiB in
# READ_CHUNK pieces (`; used_extruders =` from QIDI Studio, `;
# referenced_tools =`, or the filaments `; filament used [mm] =` gives a
# length; for a 3MF, from the plate's G-code the virtual SD card extracted,
# since its file_path() names the 3MF), each mapped through value_t<tool> (an unmapped tool is slot<tool>
# with QIDI's Box controller), then the slots at the hub, toolhead, and
# auto-feed, then every slot QIDI's automatic reload or Valve Oil's automatic
# runout continue could switch to. Until the file is read, or when it names
# no tools, every tool T0 to T15 counts. Outside a print it's None. Eject
# refuses those slots.
#
# print_tools is the tools the file names, or None. Print start needs them
# before it heats and loads, to ask about a tool with no Box slot, so it sends
# _VO_READ_PRINT_TOOLS, which reads what is left of the file's first and last
# MiB before it returns. tool_filament() gives the type and color the file has
# for a tool.

import logging
import re

from .vo_box_loaded_slot import MOTION_METHODS
from .vo_box_spool_roll import (SlotMover, box_busy, load_motion_queuing,
                                slot_label, status, toolhead_timing)

GRAB_DISTANCE = 50.
GRAB_SPEED = 80.
GRAB_ACCEL = 50.
# Seconds between grab starts, so motors don't all start at one instant. The
# Box supply's inrush with several motors on is unmeasured.
STAGGER = 0.3
EJECT_SPEED = 100.
EJECT_ACCEL = 50.
# Kept short since on Klipper 0.14 a flush of step generation (a tool
# change's extruder sync, SET_PRESSURE_ADVANCE, homing) waits until near the
# end of the last move queued here. 100 mm peaks at about 71 mm/s.
EJECT_PIECE = 100.
# What QIDI's grab pulls in past the inlet sensor, pushed back out.
EJECT_FREE = 50.
EJECT_LIMIT = 3000.
# The next eject piece is queued once the last ends within this many seconds.
APPEND_AHEAD = 1.0
ACTIVE_TIME = 0.1
IDLE_TIME = 1.0
PRINT_SLOTS_REFRESH = 5.
# How long one of QIDI's slot motions waits for this module's moves.
QIDI_WAIT_LIMIT = 30.
QIDI_WAIT_STEP = 0.05
READ_CHUNK = 65536
READ_SPAN = 1 << 20
READ_PAUSE = 0.001
MAX_LINE = 4096
PRINT_STATES = ("printing", "paused")
EMPTY, PARKED, LOADED, AT_INLET, SLOT_FAILED, LOAD_FAILED = 0, 1, 2, 3, -1, -2
FILAMENT, CLEAR = 0, 1
TOOL_LINES = (
    ("used_extruders", re.compile(rb"^;\s*used_extruders\s*=\s*(.*)$")),
    ("referenced_tools", re.compile(rb"^;\s*referenced_tools\s*=\s*(.*)$")),
    ("filament_used", re.compile(rb"^;\s*filament used \[mm\]\s*=\s*(.*)$")),
    ("filament_type", re.compile(rb"^;\s*filament_type\s*=\s*(.*)$")),
    ("filament_colour", re.compile(rb"^;\s*filament_colour\s*=\s*(.*)$")),
)
MISSING = object()


def _slot_number(value):
    value = str(value if value is not None else "").strip().strip("'\"")
    if value.startswith("slot") and value[4:].isdigit():
        return int(value[4:])
    return None


def _text(value):
    return str(value if value is not None else "").strip().strip("'\"") \
        .strip()


def _same(a, b):
    a = re.sub(r"\s+", " ", _text(a)).upper()
    return bool(a) and a == re.sub(r"\s+", " ", _text(b)).upper()


def parse_tools(found):
    """The tools a file's lines name, or None: used_extruders, then
    referenced_tools, then the filaments with a length used."""
    for key in ("used_extruders", "referenced_tools"):
        if key in found:
            tools = set(int(part) for part in re.split(rb"[;,\s]+",
                                                       found[key])
                        if part.isdigit())
            if tools:
                return tools
    if "filament_used" in found:
        tools = set()
        for index, part in enumerate(found["filament_used"].split(b",")):
            try:
                if float(part) > 0.:
                    tools.add(index)
            except ValueError:
                pass
        if tools:
            return tools
    return None


def parse_filament(found, tool):
    """(type, color as #RRGGBB) the file has for TOOL, each "" if unknown."""
    values = []
    for key in ("filament_type", "filament_colour"):
        parts = found.get(key, b"").decode("utf-8", "replace").split(";")
        values.append(_text(parts[tool]) if tool < len(parts) else "")
    kind, color = values
    match = re.match(r"^(#[0-9A-Fa-f]{6})(?:[0-9A-Fa-f]{2})?$", color)
    return kind, match.group(1).upper() if match else ""


def tools_file(sdcard, path):
    """The file to read a print's tools from: PATH, or for a 3MF the plate's
    G-code the virtual SD card extracted, which its file object lists among
    the files it removes on close."""
    current = getattr(sdcard, "current_file", None)
    for extracted in getattr(current, "physical_paths", None) or ():
        if isinstance(extracted, str) and extracted.endswith(".gcode"):
            return extracted
    return path


class FileTools:
    """Reads the tools a print file names from its first and last READ_SPAN
    bytes, READ_CHUNK at a time."""

    def __init__(self, path):
        self.path = path
        self.found = {}
        self.ranges = []
        self.carry = b""
        self.done = False
        try:
            with open(path, "rb") as handle:
                handle.seek(0, 2)
                size = handle.tell()
        except (OSError, TypeError):
            self.done = True
            return
        head = min(size, READ_SPAN)
        self.ranges = [[0, head]]
        if size > head:
            self.ranges.append([max(head, size - READ_SPAN), size])

    def step(self):
        """Read one chunk; True once the file is read."""
        if self.done:
            return True
        start, end = self.ranges[0]
        length = min(READ_CHUNK, end - start)
        try:
            with open(self.path, "rb") as handle:
                handle.seek(start)
                data = handle.read(length)
        except OSError:
            self.done = True
            return True
        self.ranges[0][0] = start + length
        lines = (self.carry + data).split(b"\n")
        self.carry = lines.pop()[-MAX_LINE:]
        if self.ranges[0][0] >= end or not data:
            lines.append(self.carry)
            self.carry = b""
            self.ranges.pop(0)
        for line in lines:
            if not line.startswith(b";"):
                continue
            line = line.rstrip(b"\r")
            for key, pattern in TOOL_LINES:
                match = pattern.match(line)
                if match:
                    self.found[key] = match.group(1)
        if not self.ranges:
            self.done = True
        return self.done

    def tools(self):
        return parse_tools(self.found)


class BoxSpareSlots:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.motion_queuing = load_motion_queuing(config)
        self.slots = {}
        self.movers = {}
        self.extras = None
        self.timer = None
        # Slots waiting to grab, and to run to the hub, in queue order.
        self.grabs = []
        self.hub_runs = []
        # Slots inserted between prints, whose grab may run to the hub.
        self.idle_inserts = set()
        # Slot -> what this module is doing with its motor: "grab" or
        # "eject".
        self.active = {}
        # Slot -> eject progress: mm queued, inlet cleared, free move queued,
        # stopped at EJECT_LIMIT.
        self.ejects = {}
        # Slots with a grab or eject waiting or running, in queue order.
        self.order = []
        self.hub_running = None
        self.ticking = False
        self.qidi_reload_all = None
        self.qidi_motion = 0
        self.last_start = 0.
        self.print_state = None
        self.print_file = None
        self.file_tools = None
        # What the file's lines say (FileTools.found), once it is read.
        self.file_lines = {}
        self.reader = None
        self.print_slots = None
        self.slots_key = None
        self.slots_time = 0.
        self.gcode.register_command(
            "VO_BOX_SLOT_EJECT", self.cmd_VO_BOX_SLOT_EJECT,
            desc="Eject a QIDI Box slot the running print doesn't use")
        self.gcode.register_command(
            "_VO_BOX_SPARE_SLOT_HUB", self.cmd_HUB,
            desc="Run a grabbed QIDI Box slot to the hub and read its tag")
        self.gcode.register_command(
            "_VO_READ_PRINT_TOOLS", self.cmd_READ_PRINT_TOOLS,
            desc="Read which tools the print's file uses")
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("klippy:shutdown",
                                            self._shutdown)

    # ----------------------------------------------------------------- setup
    def _connect(self):
        slots = {}
        for name, obj in self.printer.lookup_objects("box_stepper"):
            number = _slot_number(name.split()[-1])
            if number is None or number > 15 or not hasattr(
                    getattr(obj, "stepper", None), "set_stepper_kinematics"):
                continue
            slots[number] = obj
        extras = self.printer.lookup_object("box_extras", None)
        if not slots or extras is None or not toolhead_timing(
                self.printer.lookup_object("toolhead")):
            logging.info("vo_box_spare_slots: inactive: QIDI Box slots or "
                         "toolhead timing not found")
            return
        self.slots = slots
        self.extras = extras
        wrapped = self._wrap_inlets()
        for obj in slots.values():
            for attr in MOTION_METHODS + ("drip_move",):
                method = getattr(obj, attr, None)
                if callable(method):
                    setattr(obj, attr, self._wrap_motion(method))
        original = self.gcode.register_command("RELOAD_ALL", None)
        self.qidi_reload_all = original
        if original is not None:
            self.gcode.register_command(
                "RELOAD_ALL", self.cmd_RELOAD_ALL,
                desc="Grab a QIDI Box slot's filament (FIRST=<n>)")
        logging.info("vo_box_spare_slots: active, %d slots, inlets of %s, "
                     "%s", len(slots), ", ".join(
                         slot_label(n) for n in wrapped) or "none",
                     "RELOAD_ALL taken" if original else "no RELOAD_ALL")

    def _ready(self):
        if self.slots:
            # vo-actor: queued grabs, ejects, and hub runs; none while
            # box_busy() or the Box's button is in use or QIDI moves a slot;
            # while printing one slot at a time and none while a spool rolls;
            # hub runs only between prints.
            self.timer = self.reactor.register_timer(self._tick,
                                                     self.reactor.NOW)

    def _shutdown(self):
        self.grabs, self.hub_runs, self.ejects, self.order = [], [], {}, []

    def _wrap_inlets(self):
        """Put a wrapper in place of each slot's inlet callback where
        Klipper's buttons call it; the slots found."""
        found = []
        buttons = self.printer.lookup_object("buttons", None)
        for slot, obj in sorted(self.slots.items()):
            original = getattr(obj, "runout_button_callback", None)
            if original is None:
                continue
            for mcu_buttons in list(getattr(buttons, "mcu_buttons",
                                            {}).values()):
                callbacks = getattr(mcu_buttons, "callbacks", None)
                if not isinstance(callbacks, list):
                    continue
                for index, entry in enumerate(callbacks):
                    if len(entry) == 3 and entry[2] == original:
                        callbacks[index] = (entry[0], entry[1],
                                            self._wrap_inlet(slot, obj,
                                                             entry[2]))
                        found.append(slot)
        return found

    # ------------------------------------------------------------- QIDI hooks
    def _wrap_inlet(self, slot, obj, original):
        def callback(eventtime, state):
            try:
                if self._eject_clear(slot, obj, state):
                    return
            except Exception:
                logging.exception("vo_box_spare_slots: %s inlet check "
                                  "failed", slot_label(slot))
            if self._state(eventtime) == "paused":
                # As on stock: QIDI's callback and RELOAD_ALL check only for
                # printing, and a resume after a runout relies on the slot
                # it grabbed or loaded.
                self._drop_grab(slot)
                original(eventtime, state)
                return
            extras = self.extras
            saved = getattr(extras, "can_load_slot", MISSING)
            gate = False
            if saved is not MISSING:
                # QIDI's callback sends RELOAD_ALL only with both set; this
                # module's own hub run turns the first off as RELOAD_ALL does.
                gate = bool(saved or self.hub_running is not None) \
                    and bool(getattr(obj, "slot_not_unload", False)) \
                    and not getattr(obj, "is_drying", False)
                extras.can_load_slot = False
            try:
                original(eventtime, state)
            except Exception:
                logging.exception("vo_box_spare_slots: QIDI's %s inlet "
                                  "callback failed", slot_label(slot))
            finally:
                if saved is not MISSING:
                    extras.can_load_slot = saved
            if gate and state == FILAMENT:
                self._queue_grab(slot)
        return callback

    def _wrap_motion(self, original):
        def motion(*args, **kwargs):
            self.qidi_motion += 1
            try:
                try:
                    self._wait_for_moves()
                except Exception:
                    logging.exception("vo_box_spare_slots: waiting for slot "
                                      "moves failed")
                return original(*args, **kwargs)
            finally:
                self.qidi_motion -= 1
        return motion

    def _roll_mover(self):
        roll = self.printer.lookup_object("vo_box_spool_roll", None)
        mover = getattr(roll, "mover", None)
        return mover if getattr(mover, "held", None) is not None else None

    def _wait_for_moves(self):
        """Hold one of QIDI's slot motions until every move of this module
        and vo_box_spool_roll has run and its motor is handed back, or after
        QIDI_WAIT_LIMIT take the motors back at once."""
        if not self.active and self._roll_mover() is None:
            return
        # No further eject piece is queued while QIDI's motion waits.
        for eject in self.ejects.values():
            eject["more"] = False
        now = self.reactor.monotonic()
        deadline = now + QIDI_WAIT_LIMIT
        logging.info("vo_box_spare_slots: QIDI's Box code waits for %s",
                     ", ".join(slot_label(n) for n in sorted(self.active))
                     or "a spool roll")
        while True:
            self._release_done(now, busy=False)
            roll = self._roll_mover()
            if roll is not None:
                roll.release(now)
                roll = self._roll_mover()
            if not self.active and roll is None:
                return
            if now >= deadline:
                logging.warning("vo_box_spare_slots: %s still moving after "
                                "%.0f s; taking the motors back for QIDI's "
                                "Box code", ", ".join(
                                    slot_label(n) for n in sorted(
                                        self.active)) or "a spool roll",
                                QIDI_WAIT_LIMIT)
                # QIDI's move must land on the motor's own queue.
                self._release_done(now, busy=False, force=True)
                if roll is not None:
                    roll.release(now, force=True)
                return
            now = self.reactor.pause(now + QIDI_WAIT_STEP)

    def _eject_clear(self, slot, obj, state):
        """Record an ejected slot's inlet clearing; True when it's recorded
        here instead of by QIDI's callback."""
        eject = self.ejects.get(slot)
        if eject is None or state != CLEAR:
            return False
        obj.r_endstop_state = state
        eject["clear"] = True
        self._save("slot%d" % slot, EMPTY)
        logging.info("vo_box_spare_slots: %s's inlet cleared",
                     slot_label(slot))
        self._wake()
        return True

    # ----------------------------------------------------------------- state
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _save(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _wake(self):
        if self.timer is not None:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _state(self, eventtime):
        return status(self.printer, "print_stats", eventtime).get("state")

    def _inlet(self, slot):
        """The slot's inlet sensor: True with filament, None if unknown."""
        state = getattr(self.slots[slot], "r_endstop_state", None)
        return None if state is None else state == FILAMENT

    def _hub_clear(self):
        return bool(getattr(self.extras, "b_endstop_state", 0))

    def _held_slots(self):
        """Slots whose filament QIDI's Box code holds: slot_sync,
        last_load_slot, the hub's, and the one auto-feed is bound to."""
        variables = self._variables()
        held = set()
        for name in ("slot_sync", "last_load_slot"):
            held.add(_slot_number(variables.get(name)))
        if not self._hub_clear():
            held.add(_slot_number(variables.get("vo_box_hub_slot")))
        autofeed = self.printer.lookup_object("box_autofeed", None)
        held.add(_slot_number(getattr(autofeed, "bind_stepper", None)))
        held.discard(None)
        return held

    def _motor_free(self, slot):
        """Whether nothing else drives the slot's motor: not the extruder,
        and not another Valve Oil module's motion queue."""
        stepper = self.slots[slot].stepper
        trapq, sk = stepper.get_trapq(), stepper.get_stepper_kinematics()
        foreign_tq, foreign_sk = set(), set()
        extruder = self.printer.lookup_object("extruder", None)
        if hasattr(extruder, "get_trapq"):
            foreign_tq.add(extruder.get_trapq())
        for name in ("vo_box_spool_roll", "vo_box_slot_jog"):
            other = self.printer.lookup_object(name, None)
            if other is not None:
                foreign_tq.add(getattr(other, "trapq", None))
                foreign_sk.add(getattr(other, "sk", None))
        for mover in self.movers.values():
            foreign_tq.add(mover.trapq)
            foreign_sk.add(mover.sk)
        # A motor on no queue, as QIDI leaves one between its own moves, is
        # free; take() and release() hand it back that way.
        foreign_tq.discard(None)
        foreign_sk.discard(None)
        return trapq not in foreign_tq and sk not in foreign_sk

    def _blocked(self, eventtime):
        """Why no slot move may start now, or None."""
        if box_busy(self.printer, eventtime):
            return "the Box is busy"
        # box_extras publishes it on earlier firmware, the controller's
        # operation on the Q2's.
        operation = status(self.printer, "multi_color_controller",
                           eventtime).get("operation")
        if status(self.printer, "box_extras", eventtime).get(
                "box_button_state") or (hasattr(operation, "get") and
                                        operation.get("box_button_state")):
            return "the Box's button is in use"
        if self.qidi_motion or self.hub_running is not None:
            return "a slot is moving to the hub"
        return None

    def holds(self, slot):
        """Whether this module is moving SLOT or about to."""
        return slot in self.active or slot in self.grabs \
            or slot in self.ejects or slot == self.hub_running

    def motors_busy(self):
        """Whether a slot motor is moving for this module, or one of QIDI's
        slot motions waits for or runs after one."""
        return bool(self.active) or self.hub_running is not None \
            or bool(self.qidi_motion)

    # ---------------------------------------------------------- print slots
    def _tool_slot(self, tool, variables):
        number = _slot_number(variables.get("value_t%d" % tool))
        if number is None and not _text(variables.get("value_t%d" % tool)) \
                and self.printer.lookup_object("multi_color_controller",
                                               None) is not None:
            number = tool
        return number

    def _filaments(self, eventtime):
        """(type, filament, vendor, color) for each slot, as
        vo_box_runout_continue compares them."""
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        variables = self._variables()
        result = {}
        for slot in self.slots:
            info = None
            if runout is not None and hasattr(runout, "filament"):
                try:
                    info = runout.filament(slot, eventtime)
                except Exception:
                    logging.exception("vo_box_spare_slots: filament of %s",
                                      slot_label(slot))
            if info is None:
                color = variables.get("color_slot%d" % slot)
                if isinstance(color, list):
                    color = color[0] if color else ""
                info = ("", _text(variables.get("filament_slot%d" % slot)),
                        _text(variables.get("vendor_slot%d" % slot)),
                        _text(color).upper())
            result[slot] = info
        return result

    def compute_print_slots(self, eventtime):
        if self._state(eventtime) not in PRINT_STATES:
            return None
        variables = self._variables()
        # Until the file's tools are known, any tool may be used.
        tools = self.file_tools if self.file_tools is not None \
            else range(16)
        used = set(self._tool_slot(tool, variables) for tool in tools)
        used |= self._held_slots()
        extruder = self.printer.lookup_object("extruder", None)
        if hasattr(extruder, "get_trapq"):
            used |= set(slot for slot, obj in self.slots.items()
                        if obj.stepper.get_trapq() == extruder.get_trapq())
        used = set(slot for slot in used if slot in self.slots)
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        # A runout continues from a loaded slot of the same type, or of the
        # same type and color, as vo_box_runout_continue's setting says.
        mode = runout.mode() if hasattr(runout, "mode") else "pause"
        if used and mode != "pause":
            filaments = self._filaments(eventtime)
            loaded = [slot for slot in self.slots if self._inlet(slot)]
            for slot in list(used):
                mine = filaments[slot]
                for other in loaded:
                    theirs = filaments[other]
                    if _same(mine[0], theirs[0]) and (
                            mode == "type" or (mine[3] and mine[3] == theirs[3])):
                        used.add(other)
        if runout is not None:
            orders = runout.orders()
            for tool in tools:
                slot = self._tool_slot(tool, variables)
                for backup in runout.order_for(tool, slot, orders) or ():
                    if backup in self.slots:
                        used.add(backup)
        return sorted(used)

    def _print_slots_key(self):
        variables = self._variables()
        autofeed = self.printer.lookup_object("box_autofeed", None)
        names = [name for name in variables if name.startswith((
            "value_t", "filament_slot", "color_slot", "vendor_slot"))]
        runout = self.printer.lookup_object("vo_box_runout_continue", None)
        remaining = getattr(runout, "remaining", None) or {}
        return (self.print_state, self.file_tools is None,
                tuple(sorted((tool, slot, tuple(rest))
                             for tool, (slot, rest) in remaining.items())),
                tuple(sorted(self.file_tools or ())),
                tuple((name, repr(variables[name])) for name in sorted(names)),
                tuple(repr(variables.get(name)) for name in (
                    "slot_sync", "last_load_slot", "vo_box_hub_slot",
                    "auto_reload_detect", "vo_box_runout_auto_continue",
                    "vo_box_runout",
                    "box_count", "vo_box_backups")),
                tuple(self._inlet(slot) for slot in sorted(self.slots)),
                self._hub_clear(), getattr(autofeed, "bind_stepper", None))

    def _update_print(self, eventtime):
        state = self._state(eventtime)
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        path = None
        if state in PRINT_STATES:
            file_path = getattr(sdcard, "file_path", None)
            path = file_path() if callable(file_path) else getattr(
                getattr(sdcard, "current_file", None), "name", None)
        if state in PRINT_STATES and (self.print_state not in PRINT_STATES
                                      or path != self.print_file):
            # A new print: its tools are read again.
            self.print_file = path
            self.file_tools = None
            self.file_lines = {}
            self.reader = FileTools(tools_file(sdcard, path)) if path \
                else None
        elif state not in PRINT_STATES:
            self.print_file = self.file_tools = self.reader = None
            self.file_lines = {}
        self.print_state = state
        if self.reader is not None and self.reader.step():
            self.file_tools = self.reader.tools()
            self.file_lines = self.reader.found
            logging.info("vo_box_spare_slots: the print names tools %s",
                         sorted(self.file_tools) if self.file_tools
                         else "none")
            self.reader = None
        key = self._print_slots_key()
        if key != self.slots_key or (state in PRINT_STATES and eventtime
                                     >= self.slots_time + PRINT_SLOTS_REFRESH):
            self.slots_key = key
            self.slots_time = eventtime
            self.print_slots = self.compute_print_slots(eventtime)

    def cmd_READ_PRINT_TOOLS(self, gcmd):
        if not self.slots:
            return
        try:
            self._update_print(self.reactor.monotonic())
            while self.reader is not None:
                # Klipper's other timers run between chunks.
                self.reactor.pause(self.reactor.monotonic() + READ_PAUSE)
                self._update_print(self.reactor.monotonic())
        except Exception:
            # Print start goes on, and a tool with no Box slot pauses the
            # print when the file gets to it.
            logging.exception("vo_box_spare_slots: reading the print's tools"
                              " failed")

    def tool_filament(self, tool):
        """(type, color) the print's file has for TOOL, each "" if unknown."""
        return parse_filament(self.file_lines, tool)

    # ----------------------------------------------------------------- timer
    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        if self.ticking:
            # Klipper may run this timer again while a hub run below waits in
            # run_script. The run under way finishes first.
            return eventtime + ACTIVE_TIME
        self.ticking = True
        try:
            return self._tick_once(eventtime)
        finally:
            self.ticking = False

    def _tick_once(self, eventtime):
        hub = None
        try:
            if self.active:
                # box_busy() reads QIDI's whole Box status, which only the
                # motors this module holds need.
                self._release_done(eventtime,
                                   box_busy(self.printer, eventtime))
            self._update_print(eventtime)
            self._run_ejects(eventtime)
            self._start_moves(eventtime)
            hub = self._next_hub_run(eventtime)
        except Exception:
            logging.exception("vo_box_spare_slots: slot moves failed")
            self.grabs, self.hub_runs = [], []
        if hub is not None:
            # Holds Klipper's G-code queue for the run, as QIDI's RELOAD_ALL
            # does between prints.
            try:
                self.gcode.run_script("_VO_BOX_SPARE_SLOT_HUB SLOT=%d"
                                      % (hub,))
            except Exception:
                logging.exception("vo_box_spare_slots: hub run of %s failed",
                                  slot_label(hub))
                self.hub_runs = []
        busy = self.active or self.grabs or self.ejects or self.hub_runs \
            or self.reader is not None
        return eventtime + (ACTIVE_TIME if busy else IDLE_TIME)

    def _release_done(self, eventtime, busy, force=False):
        """Hand back the motors whose moves have run, or with FORCE every
        motor now."""
        for slot in sorted(self.active):
            mover = self.movers[slot]
            entry = self.active[slot]
            if not force and entry == "eject" and self.ejects.get(
                    slot, {}).get("more"):
                continue
            if not mover.release(eventtime, busy, switch_off=True,
                                 force=force):
                continue
            del self.active[slot]
            if entry == "grab":
                logging.info("vo_box_spare_slots: %s grabbed",
                             slot_label(slot))
                read = _text(self._variables().get("auto_read_rfid")) == "1"
                idle = slot in self.idle_inserts
                self.idle_inserts.discard(slot)
                if idle and read and self._hub_clear() \
                        and slot not in self.hub_runs:
                    self.hub_runs = sorted(self.hub_runs + [slot])
            else:
                self._eject_released(slot, force)

    def _start_moves(self, eventtime):
        """Start the queued grabs and ejects that may start: between prints
        all of them, while printing one at a time in queue order."""
        for slot in list(self.grabs):
            reason = self._grab_refusal(slot)
            if reason is not None:
                self._drop_grab(slot)
                logging.info("vo_box_spare_slots: %s not grabbed: %s",
                             slot_label(slot), reason)
        self.order = [slot for slot in self.order
                      if slot in self.grabs or slot in self.ejects]
        if not self.order or self._blocked(eventtime):
            return
        printing = self._state(eventtime) == "printing"
        if printing and self._roll_mover() is not None:
            return
        for slot in list(self.order):
            if slot in self.active:
                continue
            if printing and self.active:
                return
            if slot in self.ejects:
                self._start_eject(slot, self.ejects[slot], eventtime)
            elif self._motor_free(slot):
                self._start_grab(slot, eventtime)

    # ----------------------------------------------------------------- grabs
    def _queue_grab(self, slot):
        if slot not in self.slots or self.holds(slot):
            return
        self.grabs.append(slot)
        self.order.append(slot)
        if self._state(self.reactor.monotonic()) not in PRINT_STATES:
            self.idle_inserts.add(slot)
        logging.info("vo_box_spare_slots: %s queued to grab",
                     slot_label(slot))
        self._wake()

    def _drop_grab(self, slot):
        if slot in self.grabs:
            self.grabs.remove(slot)
        self.idle_inserts.discard(slot)

    def _grab_refusal(self, slot):
        if not self._inlet(slot):
            return "its inlet is clear"
        if slot in self._held_slots():
            return "QIDI's Box code holds its filament"
        state = self._variables().get("slot%d" % slot)
        if state in (PARKED, LOADED, LOAD_FAILED):
            return "its filament is past the slot"
        return None

    def _start_grab(self, slot, eventtime):
        self.grabs.remove(slot)
        obj = self.slots[slot]
        mover = self._mover(slot)
        start = max(mover.earliest_start(obj, eventtime),
                    self.last_start + STAGGER)
        self.last_start = start
        mover.append(mover.take(slot, obj, start), GRAB_DISTANCE,
                     GRAB_SPEED, GRAB_ACCEL)
        self.active[slot] = "grab"
        if self._variables().get("slot%d" % slot) != AT_INLET:
            self._save("slot%d" % slot, AT_INLET)
        logging.info("vo_box_spare_slots: grabbing %s", slot_label(slot))

    def _mover(self, slot):
        if slot not in self.movers:
            self.movers[slot] = SlotMover(self.printer, self.motion_queuing)
        return self.movers[slot]

    # -------------------------------------------------------------- hub runs
    def _hub_refusal(self, slot, eventtime):
        if self._state(eventtime) in PRINT_STATES:
            return "a print is running"
        if box_busy(self.printer, eventtime):
            return "the Box is busy"
        if not self._hub_clear():
            return "filament is at the hub"
        if not self._inlet(slot):
            return "its inlet is clear"
        if self._variables().get("slot%d" % slot) not in (AT_INLET,
                                                          SLOT_FAILED):
            return "its saved state changed"
        return None

    def _next_hub_run(self, eventtime):
        if not self.hub_runs or self.grabs or self.active \
                or self._blocked(eventtime):
            return None
        reason = self._hub_refusal(self.hub_runs[0], eventtime)
        if reason is not None:
            logging.info("vo_box_spare_slots: %s not run to the hub: %s",
                         ", ".join(slot_label(n) for n in self.hub_runs),
                         reason)
            self.hub_runs = []
            return None
        return self.hub_runs[0]

    def cmd_HUB(self, gcmd):
        try:
            slot = int(gcmd.get("SLOT", "-1"))
        except ValueError:
            return
        # Only a run still waiting, once: the timer may have sent it twice.
        if slot not in self.hub_runs:
            return
        self.hub_runs.remove(slot)
        if slot not in self.slots or self.active or self.hub_running \
                is not None:
            return
        eventtime = self.reactor.monotonic()
        reason = self._hub_refusal(slot, eventtime)
        if reason is not None:
            logging.info("vo_box_spare_slots: %s not run to the hub: %s",
                         slot_label(slot), reason)
            return
        obj = self.slots[slot]
        self.hub_running = slot
        failed = False
        self.extras.can_load_slot = False
        try:
            if _text(self._variables().get("auto_read_rfid")) == "1":
                reader = self.printer.lookup_object(
                    "box_rfid card_reader_%d" % (slot // 2 + 1), None)
                if reader is not None:
                    reader.start_rfid_read(obj)
            logging.info("vo_box_spare_slots: running %s to the hub",
                         slot_label(slot))
            obj.slot_load()
        except Exception:
            logging.exception("vo_box_spare_slots: %s's run to the hub "
                              "failed", slot_label(slot))
            failed = True
        finally:
            self.extras.can_load_slot = True
            self.hub_running = None
        if failed or self._variables().get("slot%d" % slot) != PARKED:
            if self.hub_runs:
                logging.info("vo_box_spare_slots: %s not run to the hub "
                             "after %s's run failed", ", ".join(
                                 slot_label(n) for n in self.hub_runs),
                             slot_label(slot))
            self.hub_runs = []

    def cmd_RELOAD_ALL(self, gcmd):
        if self.qidi_reload_all is not None and self._state(
                self.reactor.monotonic()) == "paused":
            # As on stock while paused, M400 and all.
            first = gcmd.get("FIRST", None)
            if first is not None and first.strip().isdigit():
                self._drop_grab(int(first))
            self.qidi_reload_all(gcmd)
            return
        # QIDI's inlet callback reaches this through run_script() in a
        # reactor callback, where an error would stop Klipper, so it never
        # raises.
        try:
            first = gcmd.get("FIRST", None)
            if first is not None:
                slot = int(first) if first.strip().isdigit() else None
                if slot in self.slots and self._inlet(slot):
                    self._queue_grab(slot)
                return
            eventtime = self.reactor.monotonic()
            if self._state(eventtime) == "printing":
                return
            variables = self._variables()
            for slot in sorted(self.slots):
                if variables.get("slot%d" % slot) in (AT_INLET, SLOT_FAILED) \
                        and self._inlet(slot) and not self.holds(slot):
                    self.hub_runs.append(slot)
            self._wake()
        except Exception:
            logging.exception("vo_box_spare_slots: RELOAD_ALL failed")

    # ---------------------------------------------------------------- ejects
    def cmd_VO_BOX_SLOT_EJECT(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        label = slot_label(slot)
        if slot not in self.slots:
            raise gcmd.error("VO_BOX_SLOT_EJECT: no QIDI Box slot %s."
                             % (label,))
        eventtime = self.reactor.monotonic()
        if self._state(eventtime) != "printing":
            raise gcmd.error(
                "VO_BOX_SLOT_EJECT runs only while a print is printing. "
                "Otherwise eject with EJECT_FILAMENT_CONTROL SLOT=%d."
                % (slot,))
        if self.holds(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: slot %s is moving."
                             % (label,))
        if box_busy(self.printer, eventtime):
            raise gcmd.error("VO_BOX_SLOT_EJECT: the Box is changing tools "
                             "or running a task. Try again once it's done.")
        if not self._inlet(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: slot %s has no filament at "
                             "its inlet." % (label,))
        if getattr(self.slots[slot], "is_drying", False):
            raise gcmd.error("VO_BOX_SLOT_EJECT: QIDI's drying is running, "
                             "so slot %s's inlet sensor isn't read."
                             % (label,))
        used = self.compute_print_slots(eventtime) or []
        if slot in used or not self._motor_free(slot):
            raise gcmd.error("VO_BOX_SLOT_EJECT: the print uses slot %s or "
                             "may switch to it." % (label,))
        self.ejects[slot] = {"moved": 0., "clear": False, "free": False,
                             "failed": False, "more": False}
        self.order.append(slot)
        self._wake()
        gcmd.respond_info("Ejecting Box slot %s." % (label,))

    def _run_ejects(self, eventtime):
        """Queue the next piece of each running eject, a little ahead."""
        for slot in sorted(self.ejects):
            if slot not in self.active:
                continue
            eject = self.ejects[slot]
            obj = self.slots[slot]
            mover = self.movers[slot]
            est = obj.stepper.get_mcu().estimated_print_time(eventtime)
            if mover.held["end"] > est + APPEND_AHEAD:
                continue
            eject["more"] = False
            if not mover.owns():
                continue
            if not eject["clear"] and getattr(obj, "r_endstop_state",
                                              None) == CLEAR:
                eject["clear"] = True
            if eject["clear"]:
                # While QIDI's slot motion waits, the free move runs once it's
                # done (_start_eject).
                if not eject["free"] and not self.qidi_motion:
                    eject["free"] = True
                    self._eject_piece(slot, mover, eventtime, EJECT_FREE)
            elif eject["moved"] < EJECT_LIMIT \
                    and not self._blocked(eventtime):
                length = min(EJECT_PIECE, EJECT_LIMIT - eject["moved"])
                self._eject_piece(slot, mover, eventtime, length)
                eject["moved"] += length

    def _eject_piece(self, slot, mover, eventtime, distance):
        start = max(mover.held["end"],
                    mover.earliest_start(self.slots[slot], eventtime))
        mover.append(start, -distance, EJECT_SPEED, EJECT_ACCEL)
        self.ejects[slot]["more"] = True

    def _start_eject(self, slot, eject, eventtime):
        """Take the slot's motor for its eject's first piece, or to carry on
        after a pause or QIDI's Box code."""
        obj = self.slots[slot]
        if not eject["clear"] and not self._inlet(slot):
            # Cleared while it waited, by hand or before an interruption.
            self._finish_eject(slot, eject)
            return
        if not eject["clear"] and eject["moved"] >= EJECT_LIMIT:
            eject["failed"] = True
            self._finish_eject(slot, eject)
            return
        if self._blocked(eventtime) or not self._motor_free(slot):
            return
        if slot in self._held_slots():
            del self.ejects[slot]
            logging.info("vo_box_spare_slots: %s eject dropped: QIDI's Box "
                         "code took its filament", slot_label(slot))
            return
        obj.slot_not_unload = False
        if not eject["clear"]:
            self._save("slot%d" % slot, AT_INLET)
        mover = self._mover(slot)
        start = mover.take(slot, obj, max(mover.earliest_start(obj,
                                                               eventtime),
                                          self.last_start + STAGGER))
        self.last_start = start
        if eject["clear"]:
            eject["free"] = True
            mover.append(start, -EJECT_FREE, EJECT_SPEED, EJECT_ACCEL)
        else:
            length = min(EJECT_PIECE, EJECT_LIMIT - eject["moved"])
            mover.append(start, -length, EJECT_SPEED, EJECT_ACCEL)
            eject["moved"] += length
        eject["more"] = True
        self.active[slot] = "eject"
        logging.info("vo_box_spare_slots: ejecting %s", slot_label(slot))

    def _eject_released(self, slot, force=False):
        """The eject's motor is handed back, its queued moves run, or with
        FORCE dropped: finish it, or leave it to carry on."""
        eject = self.ejects.get(slot)
        obj = self.slots[slot]
        obj.slot_not_unload = True
        if eject is None:
            return
        if not eject["clear"] and getattr(obj, "r_endstop_state",
                                          None) == CLEAR:
            eject["clear"] = True
        if force:
            # The moves dropped may include the free move.
            eject["free"] = False
        elif eject["clear"] and eject["free"]:
            self._finish_eject(slot, eject)
            return
        elif not eject["clear"] and eject["moved"] >= EJECT_LIMIT:
            # Every piece up to the limit has run with the inlet still
            # reading filament.
            eject["failed"] = True
            self._finish_eject(slot, eject)
            return
        logging.info("vo_box_spare_slots: %s eject waits for the Box",
                     slot_label(slot))

    def _finish_eject(self, slot, eject):
        del self.ejects[slot]
        self.slots[slot].slot_not_unload = True
        label = slot_label(slot)
        if eject["failed"]:
            self._save("slot%d" % slot, SLOT_FAILED)
            message = ("Box slot %s eject stopped after %.0f mm with "
                       "filament still at its inlet sensor."
                       % (label, EJECT_LIMIT))
            logging.warning("vo_box_spare_slots: %s", message)
            self.gcode.respond_raw("!! " + message)
            return
        if self._variables().get("slot%d" % slot) != EMPTY:
            self._save("slot%d" % slot, EMPTY)
        logging.info("vo_box_spare_slots: %s ejected", label)
        self.gcode.respond_info("Box slot %s ejected." % (label,))

    def get_status(self, eventtime):
        moving = set(self.active)
        if self.hub_running is not None:
            moving.add(self.hub_running)
        queued = (set(self.grabs) | set(self.hub_runs) | set(self.ejects)) \
            - moving
        return {"print_slots": self.print_slots,
                "print_tools": None if self.file_tools is None
                else sorted(self.file_tools),
                "moving": sorted(moving), "queued": sorted(queued)}


def load_config(config):
    return BoxSpareSlots(config)
