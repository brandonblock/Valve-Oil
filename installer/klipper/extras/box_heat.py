# Timed QIDI Box heat for Valve Oil.
#
# QIDI's Box drying heats a Box for a number of hours, and its timer turns
# every slot of the Box every 300 s with RUN_STEPPER and G4 P5000, sent
# through run_script_from_command. In a print those dwells stop the print,
# and a turn that lands during a homing move shuts Klipper down.
#
# This module runs QIDI's drying commands itself, so QIDI's drying and its
# timer never start: BOX_START_DRYING and BOX_STOP_DRYING on firmware
# 01.01.07 and the Plus 5's and Smart 5's 01.01.02, ENABLE_BOX_DRY and
# DISABLE_BOX_DRY on the Max 4's 01.01.06. A drying start sets the Box
# heater's target, as SET_HEATER_TEMPERATURE does, and the target goes back
# to 0 once the time has run. That's all drying adds over Box heat, so it's
# safe during a print, and vo_box_spool_roll turns the spools of empty
# slots, as for any Box heat.
#
# Each Box has at most one end time. A target of 0, from any command, ends
# it. Any other target keeps it, so the operator can change the temperature
# of a timed heat. A print's end (QIDI's PRINT_END runs TURN_OFF_HEATERS),
# DISABLE_BOX_HEATER, and the idle timeout's _KM_IDLE_TIMEOUT turn Box
# heaters off on their own schedule, not the operator's, so a Box on a timer
# keeps its target through them. Nothing is saved: Klipper starts every
# heater at 0, so after a restart or a power cut no Box heats until an
# operator starts it.
#
# The status reports, per Box from Box 1, when its heat ends, in seconds
# since the epoch, or None.

import logging
import time

# Each start command and the parameter holding its hours, with QIDI's default.
START_COMMANDS = {"BOX_START_DRYING": ("TIME", None),
                  "ENABLE_BOX_DRY": ("END_TIME", 8)}
STOP_COMMANDS = ("BOX_STOP_DRYING", "DISABLE_BOX_DRY")
KEEP_COMMANDS = ("PRINT_END", "DISABLE_BOX_HEATER", "_KM_IDLE_TIMEOUT")
CHECK_TIME = 1.


class BoxHeat:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.heaters = []
        # Box number -> (reactor time the heat ends, the same as epoch time).
        self.ends = {}
        self.end_times = []
        # Box number -> target, for timed Boxes inside a KEEP_COMMANDS
        # command, and how deep those commands are nested.
        self.kept = {}
        self.keeping = 0
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        if self.printer.lookup_object("box_extras", None) is None:
            logging.info("vo_box_heat: inactive: no QIDI Box")
            return
        heaters = self.printer.lookup_object("heaters")
        number = 1
        while ("heater_box%d" % number) in getattr(heaters, "heaters", {}):
            self.heaters.append(heaters.lookup_heater("heater_box%d" % number))
            number += 1
        if not self.heaters:
            logging.info("vo_box_heat: inactive: no Box heaters")
            return
        self.end_times = [None] * len(self.heaters)
        self.timer = self.reactor.register_timer(self._check)
        taken = []
        for name, (hours, default) in START_COMMANDS.items():
            if self._take(name, self._start_handler(hours, default),
                          self.cmd_start_help):
                taken.append(name)
        for name in STOP_COMMANDS:
            if self._take(name, self.cmd_stop, self.cmd_stop_help):
                taken.append(name)
        for name in KEEP_COMMANDS:
            original = self.gcode.register_command(name, None)
            if original is not None:
                self.gcode.register_command(
                    name, self._keeping(original),
                    desc=self.gcode.gcode_help.get(name))
        logging.info("vo_box_heat: active, %d Boxes, on %s",
                     len(self.heaters), ", ".join(taken) or "no commands")

    def _take(self, name, handler, desc):
        """Registers a handler in place of QIDI's, which is never called."""
        if self.gcode.register_command(name, None) is None:
            return False
        self.gcode.register_command(name, handler, desc=desc)
        return True

    def _box(self, gcmd):
        return gcmd.get_int("BOX", minval=1, maxval=len(self.heaters))

    cmd_start_help = "Heat a QIDI Box for a number of hours"

    def _start_handler(self, hours_param, default):
        def handler(gcmd):
            box = self._box(gcmd)
            temp = gcmd.get_float("TEMP", above=0.)
            if default is None:
                hours = gcmd.get_int(hours_param, minval=1)
            else:
                hours = gcmd.get_int(hours_param, default, minval=1)
            self.start(box, temp, hours)
            gcmd.respond_info("Box %d heats to %.0f °C for %d hours."
                              % (box, temp, hours))
        return handler

    def start(self, box, temp, hours):
        heater = self.heaters[box - 1]
        self.printer.lookup_object("heaters").set_temperature(heater, temp)
        now = self.reactor.monotonic()
        seconds = hours * 3600.
        self.ends[box] = (now + seconds, time.time() + seconds)
        self._publish()
        self.reactor.update_timer(self.timer, now + CHECK_TIME)
        logging.info("vo_box_heat: Box %d heats to %.0f C for %d hours",
                     box, temp, hours)

    cmd_stop_help = "Turn a QIDI Box's heat off"

    def cmd_stop(self, gcmd):
        box = self._box(gcmd)
        self.printer.lookup_object("heaters").set_temperature(
            self.heaters[box - 1], 0.)
        self.kept.pop(box, None)
        if self.ends.pop(box, None) is not None:
            self._publish()
            logging.info("vo_box_heat: Box %d stopped", box)

    def _keeping(self, original):
        """Runs a command that turns Box heaters off, then puts back the
        targets of the Boxes on a timer."""
        def handler(gcmd):
            eventtime = self.reactor.monotonic()
            for box in self.ends:
                target = self.heaters[box - 1].get_temp(eventtime)[1]
                if target and box not in self.kept:
                    self.kept[box] = target
            self.keeping += 1
            try:
                return original(gcmd)
            finally:
                self.keeping -= 1
                if not self.keeping:
                    kept, self.kept = self.kept, {}
                    self._restore(kept)
        return handler

    def _restore(self, kept):
        eventtime = self.reactor.monotonic()
        for box, target in sorted(kept.items()):
            heater = self.heaters[box - 1]
            if box in self.ends and not heater.get_temp(eventtime)[1]:
                heater.set_temp(target)
                logging.info("vo_box_heat: Box %d kept at %.0f C on its "
                             "timer", box, target)

    def _check(self, eventtime):
        changed = False
        for box, (end, _epoch) in list(self.ends.items()):
            heater = self.heaters[box - 1]
            if eventtime >= end:
                heater.set_temp(0.)
                logging.info("vo_box_heat: Box %d's time ran out", box)
                self.gcode.respond_info(
                    "Box %d's heat turned off as its time ran out." % box)
            elif heater.get_temp(eventtime)[1] or box in self.kept:
                continue
            else:
                logging.info("vo_box_heat: Box %d's heater was turned off",
                             box)
            del self.ends[box]
            self.kept.pop(box, None)
            changed = True
        if changed:
            self._publish()
        return eventtime + CHECK_TIME if self.ends else self.reactor.NEVER

    def _publish(self):
        self.end_times = [
            round(self.ends[box][1]) if box in self.ends else None
            for box in range(1, len(self.heaters) + 1)]

    def get_status(self, eventtime):
        return {"end_times": self.end_times}


def load_config(config):
    return BoxHeat(config)
