# X/Y lag tracer for the Max 4, for development. Installed with
# scripts/xy_lag_trace/xy_lag_trace.sh, it adds two commands:
#
# DEV_XY_LAG_TRACE ACTION=START|STOP
#   Reads both closed-loop X/Y motors' position error (function 0x39) as fast
#   as QIDI's cl_interface answers, one request in flight, alternating
#   motors, and writes each reply to ~/printer_data/logs/dev_xy_lag_trace.log
#   with its deviation from a baseline read at rest and the toolhead's
#   velocity and acceleration when it was sent. STOP prints the largest
#   deviations. The step-loss monitor's slip threshold is 768 counts; this
#   measures how close motion alone comes to it. Needs X and Y homed and the
#   step-loss monitor off, since the monitor's reads and these can't tell
#   their replies apart.
#
# DEV_BLOCK_LOOP SECONDS=<s> [AFTER=<s>] [HZ=<hz>]
#   Holds Klipper's main loop for SECONDS, AFTER seconds from now, or once a
#   running resonance test reaches HZ on the toolhead (from
#   vo_resonance_sweep's record). It's scheduled because SHAPER_CALIBRATE
#   holds the G-code queue while it runs. With HZ, run it just before the
#   test; a test that already ran doesn't count. This is what issue #454 used to
#   force a step underrun. klippy.log gets the step lead (steps generated and
#   moves planned ahead of the boards) before and after the block, and for
#   each late step generation that follows (Valve Oil's Klipper), the lead and
#   the main-loop blocks of 0.1 s or more in the 5 s before it.
#
# On Valve Oil's Klipper it also logs each catch-up, a step generation that
# tops up a short step lead (each motion start, and after a block), to
# klippy.log: how soon its first steps were due, when its first steps and
# when all of them reached the serial queue, and how far ahead they went.
#
# It sends the drivers nothing but the position-error query.

import logging
import os
import time

LOG = os.path.expanduser("~/printer_data/logs/dev_xy_lag_trace.log")
STEPPERS = ("x", "y")
READ_POSITION_ERROR = 0x39
SLIP_THRESHOLD = 768
REPLY_TIMEOUT = 0.5
BLOCK_LIMIT = 5.
HZ_POLL = 0.05
# A step generation of more than this beyond the steps already generated, or
# beyond the boards' clock, is a catch-up; batches are 0.25 s.
CATCH_UP_SPAN = 0.3
# Acceleration buckets the summary reports, mm/s^2.
ACCEL_BUCKETS = (0., 2500., 7500., 15000., 25000.)


def query_frame(addr):
    frame = [0xfa, addr, READ_POSITION_ERROR]
    return bytes(frame + [sum(frame) & 0xff])


def parse_reply(data):
    data = bytes(data)
    if len(data) != 8 or data[0] != 0xfb or data[2] != READ_POSITION_ERROR \
            or sum(data[:-1]) & 0xff != data[-1]:
        return None
    return int.from_bytes(data[3:7], "big", signed=True)


def motion_at(moves, print_time):
    """(velocity, acceleration) of the toolhead at a print time from the
    moves around it; (0, 0) between moves."""
    for move in moves:
        rel = print_time - move.print_time
        if 0. <= rel <= move.move_t:
            return move.start_v + move.accel * rel, move.accel
    return 0., 0.


def bucket(accel):
    label = ACCEL_BUCKETS[0]
    for edge in ACCEL_BUCKETS:
        if abs(accel) >= edge:
            label = edge
    return label


class XYLagTrace:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.cl = self.mcu = self.toolhead = self.motion_report = None
        self.motion_queuing = self.health = None
        self.addrs = {}
        self.running = False
        self.homing = False
        self.waiting = None
        self.next = 0
        self.baseline = {}
        self.counts = {}
        self.handle = None
        self.timer = None
        self.restart_time = 0.
        self.catch_up = None
        for name in STEPPERS:
            self.printer.register_event_handler(
                "cl:" + name, lambda data, name=name: self._rx(name, data))
        self.printer.register_event_handler(
            "homing:home_rails_begin", self._homing_begin)
        self.printer.register_event_handler(
            "homing:home_rails_end", self._homing_end)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "vo_motion_queuing:late_step_gen", self._late_step_gen)
        self.printer.register_event_handler(
            "toolhead:sync_print_time", self._sync_print_time)
        self.gcode.register_command(
            "DEV_XY_LAG_TRACE", self.cmd_DEV_XY_LAG_TRACE,
            desc="Development: log the X/Y motors' position error while moving")
        self.gcode.register_command(
            "DEV_BLOCK_LOOP", self.cmd_DEV_BLOCK_LOOP,
            desc="Development: hold Klipper's main loop to force a step"
                 " underrun")

    def _ready(self):
        lookup = self.printer.lookup_object
        cl = lookup("cl_interface", None)
        addrs = getattr(cl, "name2addr", None)
        if callable(getattr(cl, "send_command", None)) \
                and isinstance(addrs, dict) \
                and all(name in addrs for name in STEPPERS):
            self.cl = cl
            self.addrs = {name: addrs[name] for name in STEPPERS}
        self.mcu = lookup("mcu")
        self.toolhead = lookup("toolhead")
        self.motion_report = lookup("motion_report", None)
        self.motion_queuing = lookup("motion_queuing", None)
        self.health = lookup("vo_klipper_health", None)
        self.timer = self.reactor.register_timer(self._poll)
        self._time_catch_ups()

    # ----------------------------------------------------------------- trace
    def _write(self, line):
        now = time.time()
        self.handle.write("%.3f %s\n" % (now, line))

    def _homing_begin(self, homing_state, rails):
        self.homing = True
        self.waiting = None

    def _homing_end(self, homing_state, rails):
        self.homing = False
        # A home leaves each motor a new whole-cycle offset.
        if self.running:
            self.baseline = {}

    def _moves(self, print_time):
        dumps = getattr(self.motion_report, "dtrapqs", None) \
            or getattr(self.motion_report, "trapqs", {})
        dump = dumps.get("toolhead")
        if dump is None:
            return []
        return dump.extract_trapq(print_time - 1e-6, print_time + 1e-6)[0]

    def _poll(self, eventtime):
        if not self.running:
            return self.reactor.NEVER
        if self.homing:
            return eventtime + REPLY_TIMEOUT
        if self.waiting is not None \
                and eventtime < self.waiting[1] + REPLY_TIMEOUT:
            return self.waiting[1] + REPLY_TIMEOUT
        name = STEPPERS[self.next % len(STEPPERS)]
        self.next += 1
        self.waiting = (name, eventtime)
        self.cl.send_command(self.addrs[name], query_frame(self.addrs[name]))
        return eventtime + REPLY_TIMEOUT

    def _rx(self, name, data):
        waiting = self.waiting
        if not self.running or waiting is None or waiting[0] != name:
            return
        value = parse_reply(data)
        if value is None:
            return
        self.waiting = None
        now = self.reactor.monotonic()
        sent = waiting[1]
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        print_time = self.mcu.estimated_print_time(sent)
        velocity, accel = motion_at(self._moves(print_time), print_time)
        if name not in self.baseline:
            if velocity == 0. and accel == 0.:
                self.baseline[name] = value
            return
        deviation = value - self.baseline[name]
        self._write("%s %d %+d v=%.1f a=%.0f reply_ms=%.1f" % (
            name, value, deviation, velocity, accel, (now - sent) * 1000.))
        key = (name, bucket(accel))
        count, largest = self.counts.get(key, (0, 0))
        self.counts[key] = (count + 1, max(largest, abs(deviation)))

    def _summary(self):
        lines = []
        for name in STEPPERS:
            rows = sorted((edge, count, largest) for (n, edge), (count, largest)
                          in self.counts.items() if n == name)
            if not rows:
                lines.append("stepper_%s: no reads after its baseline" % (name,))
                continue
            largest = max(row[2] for row in rows)
            lines.append("stepper_%s: largest deviation %d counts (%d%% of the"
                         " %d slip threshold) over %d reads" % (
                             name, largest, round(100. * largest
                                                  / SLIP_THRESHOLD),
                             SLIP_THRESHOLD, sum(row[1] for row in rows)))
            for edge, count, largest in rows:
                lines.append("  accel >= %.0f mm/s^2: %d reads, largest %d"
                             % (edge, count, largest))
        return "\n".join(lines)

    def cmd_DEV_XY_LAG_TRACE(self, gcmd):
        action = gcmd.get("ACTION", "").upper()
        if action == "STOP":
            if not self.running:
                raise gcmd.error("The X/Y lag trace isn't running.")
            self.toolhead.wait_moves()
            self.running = False
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            summary = self._summary()
            self._write("stop\n" + summary)
            self.handle.close()
            self.handle = None
            gcmd.respond_info(summary)
            return
        if action != "START":
            raise gcmd.error("Use DEV_XY_LAG_TRACE ACTION=START or"
                             " ACTION=STOP.")
        if self.cl is None:
            raise gcmd.error("No QIDI closed-loop X/Y drivers.")
        if self.running:
            raise gcmd.error("The X/Y lag trace is already running.")
        variables = self.printer.lookup_object("save_variables", None)
        saved = getattr(variables, "allVariables", {}) or {}
        if str(saved.get("vo_step_loss_monitor", 1)).strip().lower() \
                not in ("0", "false", "off", "no"):
            raise gcmd.error("Turn the step-loss monitor off first:"
                             " SAVE_VARIABLE VARIABLE=vo_step_loss_monitor"
                             " VALUE=0")
        homed = self.toolhead.get_status(
            self.reactor.monotonic()).get("homed_axes", "")
        if "x" not in homed or "y" not in homed:
            raise gcmd.error("Home X and Y first.")
        self.toolhead.wait_moves()
        self.handle = open(LOG, "a", buffering=1)
        self._write("start")
        self.baseline = {}
        self.counts = {}
        self.waiting = None
        self.running = True
        self.reactor.update_timer(self.timer, self.reactor.NOW)
        gcmd.respond_info("X/Y lag trace started; it logs to ~/printer_data/"
                          "logs/dev_xy_lag_trace.log.")

    # ------------------------------------------------------------ main loop
    def _lead(self, eventtime):
        """Steps generated, steps the toolhead asked for, and moves planned,
        each in seconds ahead of the boards."""
        est = self.mcu.estimated_print_time(eventtime)
        mq = self.motion_queuing
        parts = ["est=%.3f" % (est,)]
        for label, value in (
                ("steps", getattr(mq, "last_step_gen_time", None)),
                ("asked", getattr(mq, "need_step_gen_time", None)),
                ("planned", getattr(self.toolhead, "print_time", None))):
            if value is not None:
                parts.append("%s=%+.3f" % (label, value - est))
        parts.append("kin_flush_delay=%s" % (
            getattr(mq, "kin_flush_delay", None),))
        parts.append("state=%r" % (
            getattr(self.toolhead, "special_queuing_state", None),))
        return " ".join(parts)

    def _late_step_gen(self, start, est):
        now = self.reactor.monotonic()
        watcher = getattr(self.health, "block_watcher", None)
        blocks = [(now - end, duration) for end, duration
                  in list(getattr(watcher, "history", ()))
                  if end >= now - 5.]
        logging.warning(
            "dev_xy_lag_trace: late step generation from %.3f, boards at"
            " %.3f (%.0f ms); now %s; blocks in the last 5 s (ended s ago,"
            " length): %s", start, est, (est - start) * 1000.,
            self._lead(now), ", ".join("%.2f %.2f" % (ago, length)
                                       for ago, length in blocks) or "none")

    # ------------------------------------------------------------ catch-ups
    def _sync_print_time(self, curtime, est_print_time, print_time):
        # Motion restarting after the toolhead was still: its first steps
        # are due at print_time.
        self.restart_time = print_time

    def _time_catch_ups(self):
        """Wrap motion_queuing's step generation call (Valve Oil's Klipper)
        to time catch-ups. A catch-up made in two calls, the first part and
        then the rest, is logged once, after the second."""
        mq = self.motion_queuing
        gen_steps = getattr(mq, "steppersyncmgr_gen_steps", None)
        if gen_steps is None or not hasattr(mq, "last_step_gen_time"):
            return

        def timed(*args):
            start = time.monotonic()
            est = self.mcu.estimated_print_time(self.reactor.monotonic())
            last = mq.last_step_gen_time
            ret = gen_steps(*args)
            try:
                self._generated(start, time.monotonic(), est, last, args[2],
                                len(args) > 4 and bool(args[4]))
            except Exception:
                logging.exception("dev_xy_lag_trace: catch-up timing")
            return ret
        mq.steppersyncmgr_gen_steps = timed

    def _generated(self, start, end, est, last, step_gen_time, partial):
        first = self.catch_up
        if first is not None:
            self.catch_up = None
            self._log_catch_up(first, end, step_gen_time)
            return
        if not partial and step_gen_time - max(last, est) <= CATCH_UP_SPAN:
            return
        record = (start, end, est, max(last, self.restart_time),
                  step_gen_time)
        if partial:
            self.catch_up = record
            return
        self._log_catch_up(record, end, step_gen_time)

    def _log_catch_up(self, first, end, step_gen_time):
        start, first_end, est, due, first_to = first
        due_ms = (due - est) * 1000.
        first_ms = (first_end - start) * 1000.
        logging.warning(
            "dev_xy_lag_trace: catch-up: first steps due in %.0f ms, sent"
            " after %.1f ms (to +%.3f s), all sent after %.1f ms (to +%.3f s),"
            " %.0f ms to spare", due_ms, first_ms, first_to - est,
            (end - start) * 1000., step_gen_time - est, due_ms - first_ms)

    def _block(self, seconds):
        logging.warning("dev_xy_lag_trace: holding the main loop for %.2f s;"
                        " %s", seconds, self._lead(self.reactor.monotonic()))
        time.sleep(seconds)
        logging.warning("dev_xy_lag_trace: released; %s",
                        self._lead(self.reactor.monotonic()))

    def cmd_DEV_BLOCK_LOOP(self, gcmd):
        seconds = gcmd.get_float("SECONDS", above=0., maxval=BLOCK_LIMIT)
        after = gcmd.get_float("AFTER", None, minval=0.)
        hz = gcmd.get_float("HZ", None, above=0.)
        if (after is None) == (hz is None):
            raise gcmd.error("Give one of AFTER or HZ.")
        if after is not None:
            def fire(eventtime):
                self._block(seconds)
                return self.reactor.NEVER
            self.reactor.register_timer(fire, self.reactor.monotonic() + after)
            gcmd.respond_info("The main loop will be held for %.2f s in %.1f s."
                              % (seconds, after))
            return
        progress = getattr(self.printer.lookup_object(
            "vo_resonance_sweep", None), "progress", None)
        if progress is None:
            raise gcmd.error("HZ needs vo_resonance_sweep's test record.")
        earlier = progress.test

        def watch(eventtime):
            test = progress.test
            if test is not None and test is not earlier:
                now = self.mcu.estimated_print_time(eventtime)
                if any(freq >= hz and mark <= now
                       for mark, freq in test["marks"]):
                    self._block(seconds)
                    return self.reactor.NEVER
            return eventtime + HZ_POLL
        self.reactor.register_timer(watch, self.reactor.NOW)
        gcmd.respond_info("The main loop will be held for %.2f s when a"
                          " resonance test reaches %.0f Hz." % (seconds, hz))


def load_config(config):
    return XYLagTrace(config)
