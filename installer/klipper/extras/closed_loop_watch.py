# Closed-loop driver watch for Valve Oil.
#
# The Max 4's X and Y closed-loop drivers report their firmware version and
# state to QIDI's closed_loop module, which publishes them as the Klipper
# status `closed_loop x` and `closed_loop y`. Until a driver answers, its
# stepper_version is null and its stepper_state "not ready". At each Klipper
# start that lasts about 6 s past ready. A driver that stays that way has no
# power, a loose cable, or a fault: closed_loop marks a driver that reports a
# fault status as not ready, with no message.
#
# QIDI's 01.01.07.02 touchscreen app raised "Closed-loop motor firmware
# version error" for any driver without a version, the 6 s at each start
# included, and Valve Oil's patch of the app stops that error
# (installer/runtime/qidiclient_firmware_popup.py). This module says it
# instead, once it means something: a driver without a version, or not ready,
# for GRACE seconds, apart from while its firmware is being updated. It writes
# one vo_closed_loop_watch line to klippy.log and the console, and
# vo_printer_warnings shows it in Fluidd and Valve Oil UI until the driver
# answers. A driver that answers again gets a line saying when.
#
# On printers without QIDI's closed-loop drivers it does nothing.

import logging

AXES = ("x", "y")
CHECK_INTERVAL = 5.
GRACE = 30.
NOT_READY = "not ready"


class ClosedLoopWatch:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.drivers = {}
        self.since = {}
        self.warned = set()
        self.failed = False
        self.message = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        self.drivers = {}
        for axis in AXES:
            driver = self.printer.lookup_object("closed_loop " + axis, None)
            if driver is not None:
                self.drivers[axis] = driver
        if not self.drivers:
            return
        # A driver has had no chance to answer before Klipper is ready, so
        # the grace period starts here.
        now = self.reactor.monotonic()
        self.since = {axis: now for axis in self.drivers}
        self.reactor.register_timer(self._tick, now + CHECK_INTERVAL)

    def _tick(self, eventtime):
        try:
            self._check(eventtime)
            self.failed = False
        except Exception:
            if not self.failed:
                logging.exception("vo_closed_loop_watch: check failed")
            self.failed = True
        return eventtime + CHECK_INTERVAL

    def _check(self, eventtime):
        for axis, driver in self.drivers.items():
            status = driver.get_status(eventtime)
            version = status.get("stepper_version")
            state = status.get("stepper_state")
            upgrade = status.get("upgrade_status") or {}
            answering = bool(version) and state != NOT_READY
            if answering or upgrade.get("is_upgrading"):
                if axis in self.warned:
                    logging.info("vo_closed_loop_watch: %s closed-loop driver"
                                 " answered after %.0f s: version %s, state %s",
                                 axis.upper(), eventtime - self.since[axis],
                                 version, state)
                    self.gcode.respond_info(
                        "The %s closed-loop motor driver is answering again."
                        % axis.upper())
                    self.warned.discard(axis)
                self.since[axis] = None
                continue
            if self.since.get(axis) is None:
                self.since[axis] = eventtime
            if axis not in self.warned \
                    and eventtime - self.since[axis] >= GRACE:
                self.warned.add(axis)
                logging.warning("vo_closed_loop_watch: %s closed-loop driver"
                                " not answering for %.0f s: version %s,"
                                " state %s", axis.upper(),
                                eventtime - self.since[axis], version, state)
                self.gcode.respond_raw("!! " + self._text([axis]))
        self.message = self._text(sorted(self.warned)) if self.warned else None

    def _text(self, axes):
        names = " and ".join(axis.upper() for axis in axes)
        plural = len(axes) > 1
        return ("The %s closed-loop motor %s %s been silent or not ready for"
                " over %d seconds. Check the %s %s, then turn the printer off"
                " and on." % (
                    names, "drivers" if plural else "driver",
                    "have" if plural else "has", GRACE, names,
                    "motors' cables" if plural else "motor's cable"))

    def get_status(self, eventtime=None):
        return {"not_answering": sorted(self.warned)}


def load_config(config):
    return ClosedLoopWatch(config)
