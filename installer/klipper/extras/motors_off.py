# Motors off between prints for Valve Oil.
#
# QIDI turns the motors off at the end of a print and when Klipper's idle
# timeout runs out, which QIDI sets to 12 hours. After a home, a manual move,
# or a calibration the motors stay powered until then. The mainboard fan is a
# controller_fan that runs while the Z motors are on (60% on the Max 4), so it
# runs for those 12 hours too.
#
# This module runs M84 once nothing has run for the minutes in the
# vo_motors_off_minutes saved variable (0, 5, 10, 30, or 60; 5 by default; 0
# never), unless a print is running or paused. Heaters and fans are left as they are,
# and so is QIDI's idle timeout, which still turns the heaters off after 12
# hours. M84 turns the motors off where they are: the bed isn't moved first,
# as at the end of a print.
#
# Klipper's idle_timeout reports Ready half a second after the last move or
# command and Printing again at the next one, which restarts the count. When
# the time runs out it also waits while a G-code command runs, a manual Z
# calibration (TESTZ) is open, QIDI's Box code runs a flow or a tool change,
# or a Box slot motor is still moving, including vo_box_spool_roll's turns,
# which don't go through the toolhead.

import logging

MINUTES_VARIABLE = "vo_motors_off_minutes"
DEFAULT_MINUTES = 5.
# What Valve Oil UI and the VO screen offer; 0 never turns the motors off.
MINUTE_CHOICES = (0., 5., 10., 30., 60.)
RETRY_TIME = 2.
# Klipper's print_stats states with a print in progress.
PRINT_STATES = ("printing", "paused")


class MotorsOff:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.minutes = DEFAULT_MINUTES
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("idle_timeout:ready",
                                            self._idle_ready)
        self.printer.register_event_handler("idle_timeout:printing",
                                            self._printing)

    def _ready(self):
        self.timer = self.reactor.register_timer(self._check)

    def _saved_minutes(self):
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        value = variables.get(MINUTES_VARIABLE, DEFAULT_MINUTES)
        try:
            minutes = float(value)
        except (TypeError, ValueError):
            minutes = -1.
        if minutes not in MINUTE_CHOICES:
            logging.info("vo_motors_off: %s=%r is not 0, 5, 10, 30, or 60;"
                         " using %g", MINUTES_VARIABLE, value,
                         DEFAULT_MINUTES)
            return DEFAULT_MINUTES
        return minutes

    def _idle_ready(self, print_time):
        if self.timer is None:
            return
        self.minutes = self._saved_minutes()
        if not self.minutes:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            return
        self.reactor.update_timer(
            self.timer, self.reactor.monotonic() + self.minutes * 60.)

    def _printing(self, print_time):
        if self.timer is not None:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)

    def _status(self, name, eventtime):
        obj = self.printer.lookup_object(name, None)
        if obj is None or not hasattr(obj, "get_status"):
            return {}
        status = obj.get_status(eventtime)
        return status if hasattr(status, "get") else {}

    def _print_in_progress(self, eventtime):
        if self._status("print_stats", eventtime).get("state") \
                in PRINT_STATES:
            return True
        if getattr(self.printer.lookup_object("pause_resume", None),
                   "is_paused", False):
            return True
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        return sdcard is not None and sdcard.is_active()

    def _busy(self, eventtime):
        """Whether something may still need the motors on shortly."""
        if self.gcode.get_mutex().test():
            return True
        if self._status("manual_probe", eventtime).get("is_active"):
            return True
        task = self._status("multi_color_controller", eventtime).get("task")
        if hasattr(task, "get") and (task.get("is_paused")
                                     or task.get("flow_id") not in (None, 0)
                                     or task.get("current_queue")
                                     or task.get("current_step")):
            return True
        if self._status("box_extras", eventtime).get("is_tool_change"):
            return True
        if self._status("vo_box_spool_roll", eventtime).get("rolling"):
            return True
        for _, obj in self.printer.lookup_objects("box_stepper"):
            stepper = getattr(obj, "stepper", None)
            end = getattr(obj, "next_cmd_time", 0.)
            if stepper is None or not isinstance(end, (int, float)):
                continue
            if stepper.get_mcu().estimated_print_time(eventtime) < end:
                return True
        return False

    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        # Printing means something ran since; Idle means QIDI's idle timeout
        # has run, and its M84 with it. Both wait for the next Ready.
        if self._status("idle_timeout", eventtime).get("state") != "Ready" \
                or self._print_in_progress(eventtime):
            return self.reactor.NEVER
        steppers = self._status("stepper_enable", eventtime).get("steppers")
        if not hasattr(steppers, "values") or not any(steppers.values()):
            return self.reactor.NEVER
        if self._busy(eventtime):
            return eventtime + RETRY_TIME
        minutes = self.minutes
        logging.info("vo_motors_off: idle for %g minutes, motors off",
                     minutes)
        try:
            # M84 through G-code, so QIDI's homed flag on the Plus 5 and
            # Smart 5 is cleared as with any other motors off.
            self.gcode.run_script("M84")
        except Exception:
            logging.exception("vo_motors_off: M84 failed")
            return eventtime + RETRY_TIME
        self.gcode.respond_info(
            "Motors off after %g minutes with nothing running." % (minutes,))
        return self.reactor.NEVER

    def get_status(self, eventtime):
        # Klipper lists only objects with a status, and Valve Oil UI and the
        # VO screen show the setting only when this module is listed.
        return {}


def load_config(config):
    return MotorsOff(config)
