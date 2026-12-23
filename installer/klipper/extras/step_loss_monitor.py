# X/Y step-loss monitor for Valve Oil.
#
# The Max 4's X and Y closed-loop drivers report their position error: the
# commanded angle minus the encoder angle, 51200 counts per motor turn. A
# motor that slips under load falls behind by whole electrical cycles of 1024
# counts (4 full steps, 0.78 mm of belt at rotation_distance 39) and the
# driver keeps that offset; it reports it but never moves to remove it, and
# QIDI's software never reads it. Homing slips the same way against the frame,
# so each home leaves its own whole-cycle offset.
#
# This module asks each driver for its position error (function 0x39, the only
# query it sends) through QIDI's cl_interface queue, one request at a time,
# while X and Y are homed and enabled. It records a baseline per motor at rest
# after each home, and reports a slip when two reads in a row sit at least
# three quarters of a cycle from it. The slip shows in the console and in
# Fluidd's warning banner until X and Y are homed again or the position is
# corrected.
#
# A slip during print start cancels the print: the start sequence runs as one
# command, so a pause would wait for all of it, leveling and meshing included.
# A slip later in a print pauses it, or, with `vo_step_loss_recovery` on,
# runs _VO_STEP_LOSS_RECOVER once per print: it lifts the nozzle, and
# VO_STEP_LOSS_CORRECT moves Klipper's X/Y position by the slip the motors
# report, so the print carries on where it was. A second slip, or a failed
# correction, pauses.
#
# A cutter strike (vo_cold_cut) pushes the toolhead against the cutter's
# lever, which can leave a motor's position error a whole number of cycles
# off while the toolhead stays where Klipper has it. On the Max 4 in issue
# #450, stepper_x took -2048 counts at every cut, and the X/Y homes after two
# of those cuts found the toolhead within 0.1 mm of where it was before. The
# monitor stops reading from the strike's start until its last move has
# ended, then takes a new baseline at rest, as after a home. A slip during
# the strike itself isn't reported.
#
# The monitor is on unless the saved variable `vo_step_loss_monitor` is set
# false and recovery is off. On printers without QIDI's closed-loop drivers it
# does nothing.
#
# QIDI's closed_loop module writes `$0x<function>` to klippy.log for every
# reply from a driver. The monitor's reads, about five a second, made the
# `$0x39` lines two thirds of klippy.log's lines on a Max 4 during a
# resonance test, and each cost the main loop a log record. On closed-loop
# printers the monitor gives that module a `logging` that drops exactly that
# line before Python's logging sees it and passes every other call on. The
# replies still reach every `cl:x` and `cl:y` handler, this monitor's
# included.

import logging
import sys
import time

ENABLE_VARIABLE = "vo_step_loss_monitor"
RECOVERY_VARIABLE = "vo_step_loss_recovery"
RECOVER_MACRO = "_VO_STEP_LOSS_RECOVER"
RECOVER_STATE = "_vo_step_loss_recover"
RECOVERIES_PER_PRINT = 1
STEPPERS = ("x", "y")
READ_POSITION_ERROR = 0x39
CYCLE = 1024
COUNTS_PER_TURN = 51200
SLIP_THRESHOLD = 768
CONFIRM_READS = 2
POLL_INTERVAL = 0.25
# After a read over the threshold, that motor is read again this long after
# the reply instead of on its next turn. On the Max 4, motion alone moved the
# position error by up to 455 counts, at 565 mm/s and up to 30,000 mm/s^2
# (lag trace, 2026-12-07), which is over half the threshold, so the second
# read waits for the move to change rather than following at once.
CONFIRM_GAP = 0.1
REPLY_TIMEOUT = 0.5
IDLE_INTERVAL = 1.0
# How long VO_STEP_LOSS_CORRECT waits, once the toolhead stops, for
# CONFIRM_READS fresh reads of each motor.
SETTLE_TIMEOUT = 5.0
SETTLE_POLL = 0.05
# After a step underrun during X/Y motion (vo_klipper_health), both motors
# are read, the first this long after it so the late steps have run.
UNDERRUN_EVENT = "vo_klipper_health:underrun"
UNDERRUN_READ_DELAY = 0.1
# A slip report names the main-loop blocks and step underruns this long
# before the first read over the threshold.
CONTEXT_WINDOW = 5.
STRIKE_BEGIN_EVENT = "vo_cold_cut:strike_begin"
# Sent after RESET_MOTOR_POSITION_ERROR, for vo_phase_correction.
RESET_EVENT = "vo_step_loss_monitor:position_error_reset"
STRIKE_END_EVENT = "vo_cold_cut:strike_end"
# How long after a strike's last move ends before the motors are read again.
STRIKE_SETTLE = 0.25
TRUE_WORDS = ("1", "true", "yes", "on", "enable", "enabled")


def _is_true(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in TRUE_WORDS
    return False


def query_frame(addr):
    """The driver's position-error query: FA addr 39 sum8."""
    frame = [0xfa, addr, READ_POSITION_ERROR]
    return bytes(frame + [sum(frame) & 0xff])


def parse_reply(data):
    """Position error from a `FB addr 39 int32 sum8` reply, else None."""
    data = bytes(data)
    if len(data) != 8 or data[0] != 0xfb or data[2] != READ_POSITION_ERROR \
            or sum(data[:-1]) & 0xff != data[-1]:
        return None
    return int.from_bytes(data[3:7], "big", signed=True)


# QIDI's compiled closed_loop module, as Klipper imports it, and the line it
# logs for each position-error reply, `logging.info("$0x39")` (closed_loop.so
# in QIDI's Max 4 firmware 01.01.06.05 and 01.01.07.01).
CLOSED_LOOP_MODULE = "extras.closed_loop"
REPLY_LINE = "$0x%02x" % READ_POSITION_ERROR


class QuietClosedLoopLogging:
    """The logging module as QIDI's closed_loop sees it, without the line
    for each position-error reply. Everything else goes to logging."""

    vo_quiet = True

    def __init__(self, module):
        self.module = module

    def info(self, msg, *args, **kwargs):
        if msg != REPLY_LINE:
            self.module.info(msg, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.module, name)


def quiet_closed_loop_log():
    """Give QIDI's closed_loop module a logging that leaves out the
    position-error reply lines. Cython looks a module's globals up by name at
    each use, so its compiled code calls this one from then on. True when it
    is in place, also from an earlier Klipper start in this process."""
    module = sys.modules.get(CLOSED_LOOP_MODULE)
    current = getattr(module, "logging", None)
    if getattr(current, "vo_quiet", False):
        return True
    # A module whose logging isn't Python's own isn't the one this is for.
    if current is not logging:
        return False
    module.logging = QuietClosedLoopLogging(current)
    return True


class StepLossMonitor:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.cl = self.toolhead = self.motion_report = self.mcu = None
        self.print_stats = self.stepper_enable = self.variables = None
        self.homing_override = self.status_manager = self.sdcard = None
        self.health = self.resonance = self.kin = None
        self.enables = []
        self.corexy = False
        self.addrs = {}
        self.rotation_distance = {}
        self.homing = False
        # A cutter strike in progress, and the print time its moves end.
        self.striking = False
        self.strike_end = None
        self.next_stepper = 0
        # (stepper, send time) of the request in flight.
        self.waiting = None
        self.baseline = {}
        self.over = {}
        # Send times of each motor's last read within the threshold and of
        # its first read over it.
        self.last_within = {}
        self.first_over = {}
        # Motors to read after a step underrun, from underrun_due.
        self.underrun_reads = []
        self.underrun_due = None
        # The motor whose last read was over the threshold, read next.
        self.confirm = None
        # Cycles each motor slipped since X and Y were last homed, and the
        # axes homed since the last slip.
        self.slipped = {}
        self.rehomed = set()
        self.message = None
        self.timer = None
        # The pause, cancel, or recovery queued for a slip, until it has run.
        self.action = None
        self.cancellation = None
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_changed)
        self.recoveries = 0
        # Reads of each motor sent since fresh_since, while a correction waits.
        self.fresh_since = None
        self.fresh = {}
        for name in STEPPERS:
            self.printer.register_event_handler(
                "cl:" + name, self._make_rx_handler(name))
        self.printer.register_event_handler(
            "homing:home_rails_begin", self._homing_begin)
        self.printer.register_event_handler(
            "homing:home_rails_end", self._homing_end)
        self.printer.register_event_handler(
            STRIKE_BEGIN_EVENT, self._strike_begin)
        self.printer.register_event_handler(
            STRIKE_END_EVENT, self._strike_end)
        self.printer.register_event_handler(UNDERRUN_EVENT, self._underrun)
        self.printer.register_event_handler("klippy:ready", self._ready)

    # ----------------------------------------------------------------- setup
    def _ready(self):
        cl = self.printer.lookup_object("cl_interface", None)
        addrs = getattr(cl, "name2addr", None)
        if not callable(getattr(cl, "send_command", None)) \
                or not isinstance(addrs, dict) \
                or not all(name in addrs for name in STEPPERS):
            logging.info("vo_step_loss_monitor: no QIDI closed-loop X/Y"
                         " drivers; monitor off")
            return
        if quiet_closed_loop_log():
            logging.info("vo_step_loss_monitor: QIDI's closed_loop position"
                         " error reply lines (%s) are left out of klippy.log",
                         REPLY_LINE)
        self.cl = cl
        self.addrs = {name: addrs[name] for name in STEPPERS}
        lookup = self.printer.lookup_object
        self.toolhead = lookup("toolhead")
        self.motion_report = lookup("motion_report", None)
        self.mcu = lookup("mcu")
        self.print_stats = lookup("print_stats", None)
        self.stepper_enable = lookup("stepper_enable", None)
        self.variables = lookup("save_variables", None)
        self.homing_override = lookup("homing_override", None)
        self.status_manager = lookup("print_stats_manager", None)
        self.sdcard = lookup("virtual_sdcard", None)
        self.health = lookup("vo_klipper_health", None)
        self.resonance = getattr(lookup("vo_resonance_sweep", None),
                                 "progress", None)
        # The correction assumes CoreXY: stepper_x drives X+Y, stepper_y X-Y.
        self.kin = self.toolhead.get_kinematics()
        self.corexy = type(self.kin).__name__ == "CoreXYKinematics"
        # The X and Y motors' enable lines, looked up once for the poll.
        self.enables = []
        if self.stepper_enable is not None:
            for name in STEPPERS:
                try:
                    self.enables.append(self.stepper_enable.lookup_enable(
                        "stepper_" + name))
                except Exception:
                    pass
        for name in STEPPERS:
            stepper = self._stepper(name)
            if stepper is not None:
                self.rotation_distance[name] = \
                    stepper.get_rotation_distance()[0]
        reset = self.gcode.register_command("RESET_MOTOR_POSITION_ERROR",
                                            None)
        if reset is not None:
            self.gcode.register_command(
                "RESET_MOTOR_POSITION_ERROR",
                lambda gcmd: self._reset_position_error(reset, gcmd),
                desc=self.gcode.gcode_help.get("RESET_MOTOR_POSITION_ERROR"))
        self.gcode.register_command(
            "VO_STEP_LOSS_CORRECT", self.cmd_VO_STEP_LOSS_CORRECT,
            desc="Moves Klipper's X/Y position by the slip the X and Y motors"
                 " report")
        self.timer = self.reactor.register_timer(self._tick, self.reactor.NOW)

    def _stepper(self, name):
        kin = self.toolhead.get_kinematics()
        for stepper in kin.get_steppers():
            if stepper.get_name() == "stepper_" + name:
                return stepper
        return None

    # ----------------------------------------------------------------- state
    def _variable(self, name, default=False):
        if self.variables is None:
            return default
        # save_variables' status holds this dict, among a hundred others
        # the poll doesn't read.
        variables = getattr(self.variables, "allVariables", None)
        if not isinstance(variables, dict):
            try:
                variables = self.variables.get_status(0.).get("variables")
            except Exception:
                variables = None
            if not isinstance(variables, dict):
                variables = {}
        if name not in variables:
            return default
        return _is_true(variables[name])

    def _enabled(self):
        # Recovery needs the monitor's reads, so it keeps the monitor on.
        return (self._variable(ENABLE_VARIABLE, default=True)
                or self._recovery_enabled())

    def _recovery_enabled(self):
        return self.corexy and self._variable(RECOVERY_VARIABLE)

    def _xy_ready(self, eventtime):
        # The kinematics' status, not the toolhead's, which adds a dozen
        # values to it.
        homed = self.kin.get_status(eventtime).get("homed_axes", "")
        if "x" not in homed or "y" not in homed:
            return False
        for enable in self.enables:
            if not enable.is_motor_enabled():
                return False
        return True

    def _busy(self):
        if self.homing or getattr(self.homing_override, "in_script", False):
            return True
        upgrading = getattr(self.cl, "is_any_upgrading", None)
        return callable(upgrading) and bool(upgrading())

    def _in_strike(self, eventtime):
        if self.striking:
            return True
        if self.strike_end is None:
            return False
        if self.mcu.estimated_print_time(eventtime) \
                < self.strike_end + STRIKE_SETTLE:
            return True
        self.strike_end = None
        return False

    def _at_rest(self, start, end):
        if self.motion_report is None:
            return False
        # Klipper 0.14 renamed motion_report's trapqs to dtrapqs.
        trapqs = getattr(self.motion_report, "dtrapqs", None)
        if trapqs is None:
            trapqs = getattr(self.motion_report, "trapqs", {})
        trapq = trapqs.get("toolhead")
        if trapq is None:
            return False
        for eventtime in (start, end):
            print_time = self.mcu.estimated_print_time(eventtime)
            pos, velocity = trapq.get_trapq_position(print_time)
            if pos is not None and velocity:
                return False
        return True

    def _print_state(self, eventtime):
        if self.print_stats is None:
            return None
        # Its status also works out the filament used, for one word.
        return self.print_stats.state

    def _printing(self, eventtime):
        if self._print_state(eventtime) == "printing":
            return True
        # Paused for a timelapse's picture, the print goes on by itself.
        pauses = self.printer.lookup_object("vo_pause_timeout", None)
        return pauses is not None and pauses.timelapse_paused()

    def _print_starting(self, eventtime):
        if self.status_manager is None:
            return False
        status = self.status_manager.get_status(eventtime)
        return status.get("main_status") == "print_start"

    def _clear_baseline(self):
        # A reply to a read sent before a home or reset would carry the old
        # offset.
        self.waiting = None
        self.confirm = None
        self.baseline = {}
        self.over = {}
        self.last_within = {}
        self.first_over = {}

    def _clear_slips(self):
        self.slipped = {}
        self.message = None

    # --------------------------------------------------------------- events
    def _homing_begin(self, homing_state, rails):
        self.homing = True
        self._clear_baseline()

    def _homing_end(self, homing_state, rails):
        self.homing = False
        self._clear_baseline()
        self.rehomed.update("xyz"[axis] for axis in homing_state.get_axes()
                            if axis < 3)
        if self.slipped and {"x", "y"} <= self.rehomed:
            self._clear_slips()

    def _strike_begin(self):
        self.striking = True
        self._clear_baseline()

    def _strike_end(self, end_print_time=None):
        self.striking = False
        self.strike_end = end_print_time
        self._clear_baseline()

    def _underrun(self, eventtime, late, axes):
        """The boards ran out of steps and ran the late ones at once, which
        can slip the motors: read both soon instead of on their turns."""
        if self.timer is None or not {"X", "Y"} & set(axes):
            return
        self.underrun_reads = list(STEPPERS)
        self.underrun_due = eventtime + UNDERRUN_READ_DELAY
        if self.waiting is None:
            self.reactor.update_timer(self.timer, self.underrun_due)

    def _reset_position_error(self, original, gcmd):
        try:
            return original(gcmd)
        finally:
            self._clear_baseline()
            # The reset turns the drivers' current off briefly, which moves
            # the coil angle phase correction reads from them.
            self.printer.send_event(RESET_EVENT)

    # -------------------------------------------------------------- polling
    def _tick(self, eventtime):
        try:
            return self._poll(eventtime)
        except Exception:
            logging.exception("vo_step_loss_monitor: poll failed")
            self.waiting = None
            return eventtime + IDLE_INTERVAL

    def _poll(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        if self._print_state(eventtime) not in ("printing", "paused"):
            self.recoveries = 0
        if not self._enabled() or not self._xy_ready(eventtime):
            self.waiting = None
            self.underrun_reads = []
            self._clear_baseline()
            return eventtime + IDLE_INTERVAL
        if self._busy() or self._in_strike(eventtime):
            self.waiting = None
            self.underrun_reads = []
            self.confirm = None
            return eventtime + POLL_INTERVAL
        if self.waiting is not None \
                and eventtime < self.waiting[1] + REPLY_TIMEOUT:
            return self.waiting[1] + REPLY_TIMEOUT
        if self.underrun_reads:
            if eventtime < self.underrun_due:
                return self.underrun_due
            name = self.underrun_reads.pop(0)
        elif self.confirm is not None:
            name, self.confirm = self.confirm, None
        else:
            name = STEPPERS[self.next_stepper % len(STEPPERS)]
            self.next_stepper += 1
        self.waiting = (name, eventtime)
        self.cl.send_command(self.addrs[name], query_frame(self.addrs[name]))
        return eventtime + REPLY_TIMEOUT

    def _make_rx_handler(self, name):
        def handler(data):
            try:
                self._rx(name, data)
            except Exception:
                logging.exception("vo_step_loss_monitor: reply failed")
        return handler

    def _rx(self, name, data):
        waiting = self.waiting
        if waiting is None or waiting[0] != name:
            return
        value = parse_reply(data)
        if value is None:
            return
        self.waiting = None
        now = self.reactor.monotonic()
        if self.timer is not None:
            waketime = waiting[1] + POLL_INTERVAL
            if self.underrun_reads:
                waketime = min(waketime, max(now, self.underrun_due))
            self.reactor.update_timer(self.timer, waketime)
        self._check(name, value, waiting[1], now)
        if self.over.get(name) and self.timer is not None:
            self.confirm = name
            waketime = min(waketime, now + CONFIRM_GAP)
            self.reactor.update_timer(self.timer, waketime)
        if self.fresh_since is not None and waiting[1] >= self.fresh_since:
            self.fresh[name] = self.fresh.get(name, 0) + 1

    def _check(self, name, value, sent, received):
        baseline = self.baseline.get(name)
        if baseline is None:
            if self._at_rest(sent, received):
                self.baseline[name] = value
                self.last_within[name] = sent
            return
        deviation = value - baseline
        if abs(deviation) < SLIP_THRESHOLD:
            self.over[name] = 0
            self.last_within[name] = sent
            return
        self.over[name] = self.over.get(name, 0) + 1
        if self.over[name] == 1:
            self.first_over[name] = sent
        if self.over[name] < CONFIRM_READS:
            return
        self.over[name] = 0
        cycles = int(round(deviation / float(CYCLE)))
        self.baseline[name] = baseline + cycles * CYCLE
        self.slipped[name] = self.slipped.get(name, 0) + cycles
        self.rehomed = set()
        self._report(name, cycles, received,
                     self.first_over.get(name, sent),
                     self.last_within.get(name))

    def _print_changed(self, old, new):
        # The SD reset clears the file, not the reason it stopped.
        if new in ("extracting", "printing", "complete", "error"):
            self.cancellation = None
        elif new in ("cancelled", "standby"):
            # QIDI's do_cancel ends in cancelled. Without a loaded file it
            # doesn't, and CANCEL_PRINT's SD reset goes on to standby.
            self._cancelled()

    def _cancelled(self):
        if self.cancellation is not None \
                and "cancelled" not in self.cancellation:
            self.cancellation = dict(self.cancellation, cancelled=time.time())

    def _belt_mm(self, name, cycles):
        distance = self.rotation_distance.get(name)
        if distance:
            return abs(cycles) * CYCLE * distance / COUNTS_PER_TURN

    def _size(self, name, cycles):
        size = "%d step cycle%s" % (abs(cycles), "" if abs(cycles) == 1
                                    else "s")
        distance = self._belt_mm(name, cycles)
        if distance:
            size += " (%.1f mm of belt)" % (distance,)
        return size

    def _summary(self):
        """The net slip of each motor since X and Y were last homed."""
        slips = ["stepper_%s %s" % (name, self._size(name, self.slipped[name]))
                 for name in STEPPERS if self.slipped.get(name)]
        if not slips:
            return None
        return ("Since X and Y were last homed, %s slipped, so the toolhead is"
                " no longer where Klipper thinks it is. Home X and Y before"
                " moving it again." % (" and ".join(slips),))

    def _context(self, first_over, until):
        """What held Klipper in the CONTEXT_WINDOW before the slip was first
        read, on Valve Oil's Klipper; empty where that isn't known. Events
        recorded up to the report count too: an underrun is recorded when
        Klipper gets to check it, which can be after the slip's first read
        (both motors of a 2.5 s block on the Max 4, 2026-12-07)."""
        recent = getattr(self.health, "recent_events", None)
        if not callable(recent):
            return ""
        try:
            blocks, underruns = recent(first_over - CONTEXT_WINDOW,
                                       max(first_over, until))
        except Exception:
            logging.exception("vo_step_loss_monitor: slip context")
            return ""
        if blocks is None:
            return ""
        longest = max([duration for _end, duration in blocks] or [0.])
        before = "In the %d s before it" % (CONTEXT_WINDOW,)
        if underruns:
            late = max(late for _time, late, _axes in underruns)
            held = (" Klipper's main loop was held for %.2f s and"
                    % (longest,)) if longest else ""
            return ("%s,%s the boards ran out of steps, the next ones %d ms"
                    " late, which can slip the motors."
                    % (before, held, round(late * 1000.)))
        if longest:
            return ("%s, Klipper's main loop was held for at most %.2f s and"
                    " the boards didn't run out of steps." % (before, longest))
        return ("%s, Klipper's main loop wasn't held for 0.1 s or more and the"
                " boards didn't run out of steps." % (before,))

    def _resonance_note(self, last_within, first_over):
        """Which resonance test, and which of its frequencies, the slip came
        in; empty outside a test."""
        during = getattr(self.resonance, "during", None)
        if not callable(during):
            return ""
        try:
            start = self.mcu.estimated_print_time(
                first_over if last_within is None else last_within)
            end = self.mcu.estimated_print_time(first_over)
            test = during(start, end)
        except Exception:
            logging.exception("vo_step_loss_monitor: resonance test check")
            return ""
        if test is None:
            return ""
        axis, low, high = test
        axis = (axis or "").upper() if axis in ("x", "y", "z") else axis
        where = "the resonance test on %s" % (axis,) if axis \
            else "a resonance test"
        if low is None:
            return ("It happened during %s, so the test's results may be"
                    " wrong." % (where,))
        if int(low) == int(high):
            span = "at %d Hz" % (low,)
        else:
            span = "between %d and %d Hz" % (low, high)
        return ("It happened during %s, %s, so the test's results above"
                " %d Hz may be wrong." % (where, span, low))

    def _report(self, name, cycles, eventtime, first_over=None,
                last_within=None):
        printing = self._printing(eventtime)
        self.message = self._summary()
        event = ("The stepper_%s motor slipped %s, so the toolhead is no"
                 " longer where Klipper thinks it is. Home X and Y before"
                 " moving it again." % (name, self._size(name, cycles)))
        if first_over is None:
            first_over = eventtime
        context = self._context(first_over, eventtime)
        resonance = self._resonance_note(last_within, first_over)
        if resonance:
            context = (context + " " + resonance).strip()
        logging.warning("vo_step_loss_monitor: %s Position error %+d counts"
                        " from its baseline.%s", event, cycles * CYCLE,
                        " " + context if context else "")
        action = self.action
        if printing and action is None:
            started = getattr(self.print_stats, "print_start_time", None)
            cancellation = None
            if self._print_starting(eventtime):
                action = "cancel"
                now = time.time()
                cancellation = {
                    "filename": getattr(self.print_stats, "filename", ""),
                    "motor": name, "cycles": abs(cycles),
                    "belt_mm": self._belt_mm(name, cycles), "slipped": now,
                    "started": (now - (eventtime - started)
                                if started is not None else None),
                }
            elif self._recovery_enabled() \
                    and self.recoveries < RECOVERIES_PER_PRINT:
                action = "recover"
            else:
                action = "pause"
            self.action = action
            # vo-actor: a confirmed slip while printing; pauses, cancels, or
            # recovers only while the print still prints, or is paused only for
            # a timelapse.
            self.reactor.register_callback(
                lambda e: self._run_action(action, started, cancellation))
        if action == "cancel":
            event += " The print is cancelled."
        elif action == "recover":
            event = ("The stepper_%s motor slipped %s. Correcting the"
                     " toolhead position and continuing the print."
                     % (name, self._size(name, cycles)))
        elif action == "pause":
            event += " The print is paused."
        if context:
            event += " " + context
        self.gcode.respond_raw("!! " + event)

    def _run_action(self, action, started, cancellation):
        try:
            if action == "cancel":
                if started == getattr(self.print_stats, "print_start_time", None):
                    self._cancel(cancellation)
            elif action == "recover":
                self._recover()
            else:
                self._pause()
        finally:
            # A print still running wasn't cancelled, so there is nothing to
            # report. One that stopped keeps its report.
            if cancellation is not None and self.cancellation is cancellation:
                if getattr(self.print_stats, "state", None) in (
                        "cancelled", "standby"):
                    self._cancelled()
                else:
                    self.cancellation = None
            self.action = None

    def _pause(self):
        if not self._printing(self.reactor.monotonic()):
            return
        try:
            self.gcode.run_script("PAUSE")
        except Exception:
            logging.exception("vo_step_loss_monitor: PAUSE failed")

    def _cancel(self, cancellation):
        # As Fluidd's and the screen's cancel: QIDI's virtual_sdcard cancel
        # also breaks heater waits and the running G-code, so the cancel
        # doesn't wait for the rest of the start sequence.
        if not self._printing(self.reactor.monotonic()):
            return
        self.cancellation = cancellation
        try:
            if self.sdcard is not None and self.sdcard.is_active():
                self.sdcard.do_cancel()
            if self._recovery_enabled():
                self._try_script("VO_STEP_LOSS_CORRECT")
            self.gcode.run_script("CANCEL_PRINT")
        except Exception:
            logging.exception("vo_step_loss_monitor: cancel failed")

    def _recover(self):
        if not self._printing(self.reactor.monotonic()):
            return
        self.recoveries += 1
        if not self._try_script(RECOVER_MACRO):
            self.gcode.respond_raw(
                "!! The toolhead position couldn't be corrected after the"
                " slip. The print is paused.")
            self._try_script("RESTORE_GCODE_STATE NAME=" + RECOVER_STATE)
            self._pause()
        elif self.slipped:
            self.gcode.respond_raw(
                "!! A motor slipped again while the position was being"
                " corrected. The print is paused.")
            self._pause()

    def _try_script(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:
            logging.exception("vo_step_loss_monitor: %s failed", script)
            return False
        return True

    # ------------------------------------------------------------ correction
    def cmd_VO_STEP_LOSS_CORRECT(self, gcmd):
        if not self._enabled():
            raise gcmd.error("The X/Y step-loss monitor is off.")
        if not self.corexy or set(self.rotation_distance) != set(STEPPERS):
            raise gcmd.error("VO_STEP_LOSS_CORRECT needs CoreXY X and Y"
                             " steppers.")
        # Any other exception from a command shuts Klipper down.
        try:
            self._correct(gcmd)
        except gcmd.error:
            raise
        except Exception:
            logging.exception("vo_step_loss_monitor: correction failed")
            raise gcmd.error("The slip couldn't be corrected; see"
                             " klippy.log.")

    def _correct(self, gcmd):
        self.toolhead.wait_moves()
        self._settle(gcmd)
        cycles = {name: self.slipped.get(name, 0) for name in STEPPERS}
        if not any(cycles.values()):
            gcmd.respond_info("No X/Y motor slip to correct.")
            return
        # A motor that slipped is behind where it was told to be, by whole
        # cycles; a positive error is behind in the direction +X turns it.
        a, b = (cycles[name] * CYCLE * self.rotation_distance[name]
                / COUNTS_PER_TURN for name in STEPPERS)
        dx, dy = -(a + b) / 2., -(a - b) / 2.
        pos = self.toolhead.get_position()
        self.toolhead.set_position([pos[0] + dx, pos[1] + dy] + pos[2:])
        self._clear_slips()
        message = ("Moved Klipper's position by X%+.2f Y%+.2f mm for the slip"
                   " (stepper_x %+d, stepper_y %+d step cycles)."
                   % (dx, dy, cycles["x"], cycles["y"]))
        logging.info("vo_step_loss_monitor: %s", message)
        gcmd.respond_info(message)

    def _settle(self, gcmd):
        """Waits for fresh reads of both motors at rest."""
        self.fresh_since = self.reactor.monotonic()
        self.fresh = {}
        deadline = self.fresh_since + SETTLE_TIMEOUT
        try:
            while not (all(self.fresh.get(name, 0) >= CONFIRM_READS
                           and name in self.baseline for name in STEPPERS)
                       and not any(self.over.values())):
                now = self.reactor.monotonic()
                if now > deadline or self.printer.is_shutdown():
                    raise gcmd.error("The X and Y motors didn't report their"
                                     " position; the slip isn't corrected.")
                self.reactor.pause(now + SETTLE_POLL)
        finally:
            self.fresh_since = None

    def get_status(self, eventtime=None):
        return {
            "monitoring": bool(self.baseline),
            "slipped_cycles": dict(self.slipped),
            "cancellation": self.cancellation,
            "message": self.message,
        }


def load_config(config):
    return StepLossMonitor(config)
