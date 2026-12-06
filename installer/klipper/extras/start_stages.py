# The print start's stages, for Valve Oil UI and the VO screen.
#
# QIDI's print_stats_manager has a sub status during the start, but it takes
# only eight values there, checked against a fixed list. Homing, the heating
# waits, the Z home after leveling, heating the nozzle for the first layer,
# and the prime line go unreported or under another stage's name, and
# nothing says what comes next. Valve Oil's start macros and start G-code
# report each stage here instead:
#
#   _VO_START_STAGE PLAN=<stage>[:<detail>],...  the stages still to come
#   _VO_START_STAGE STAGE=<stage> [DETAIL=<text>]  the stage starting now
#   _VO_START_STAGE DONE=1                        the start is over
#
# A PLAN replaces the stages after the current one and keeps the ones done
# and the current one, so a stage already done isn't planned again. A STAGE
# further down the list becomes current and the planned stages it passes
# are dropped, since they didn't run. A stage already done or current
# changes nothing but its detail, and one not planned goes after the
# current one. Reports are taken only while a print runs.
#
# The stages are cleared when the start ends: DONE, QIDI's main status
# leaving print_start for anything but a pause (printing at the end of the
# start, cancelling, or ready after an error), the print no longer running,
# a new start, or a shutdown. Nothing here waits, moves, or reads another
# object's status; a report is a few list operations on Klipper's main loop.

import logging

RUNNING = ("printing", "paused")
START = "print_start"
# QIDI's main status during a pause in the start; the start goes on after
# the resume.
PAUSING = "pausing"
MAX_DETAIL = 64


def _name(text):
    return str(text or "").strip().lower()


class StartStages:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.print_stats = None
        self.stages = []
        self.current = -1
        self.details = {}
        self.status = self._make_status()
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:shutdown", self._clear)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        self.printer.register_event_handler(
            "print_stats:printer_stats_changed", self._print_state)
        self.gcode.register_command(
            "_VO_START_STAGE", self.cmd_VO_START_STAGE,
            desc="Report the print start's stage, or the stages to come, "
                 "for Valve Oil UI")

    def _connect(self):
        self.print_stats = self.printer.lookup_object("print_stats", None)

    # ------------------------------------------------------------- state
    def _running(self):
        if self.print_stats is None:
            return False
        return getattr(self.print_stats, "state", None) in RUNNING

    def _make_status(self):
        return {"stages": list(self.stages), "current": self.current,
                "details": dict(self.details)}

    def _changed(self):
        self.status = self._make_status()

    def _clear(self, *args):
        if not self.stages and self.current < 0:
            return
        self.stages = []
        self.current = -1
        self.details = {}
        self._changed()

    def _main_status(self, old, new):
        if new == START:
            # A new start; nothing from an earlier one carries over.
            self._clear()
        elif old == START and new != PAUSING:
            self._clear()

    def _print_state(self, old, new):
        if new not in RUNNING:
            self._clear()

    # ----------------------------------------------------------- updates
    def _plan(self, text):
        kept = self.stages[:self.current + 1]
        planned = []
        for entry in text.split(","):
            name, _, detail = entry.partition(":")
            name = _name(name)
            if not name or name in kept or name in planned:
                continue
            planned.append(name)
            if detail.strip():
                self.details[name] = detail.strip()[:MAX_DETAIL]
        self.stages = kept + planned

    def _stage(self, name, detail):
        if detail is not None:
            self.details[name] = detail[:MAX_DETAIL]
        if name in self.stages[:self.current + 1]:
            return
        if name in self.stages:
            index = self.stages.index(name)
            del self.stages[self.current + 1:index]
        else:
            self.stages.insert(self.current + 1, name)
        self.current += 1
        logging.info("vo_start_stages: %s", name)

    def get_status(self, eventtime=None):
        # A start that ended without saying so: the print stopped.
        if self.stages and not self._running():
            self._clear()
        return self.status

    # ----------------------------------------------------------- command
    def cmd_VO_START_STAGE(self, gcmd):
        if gcmd.get_int("DONE", 0):
            self._clear()
            return
        if not self._running():
            return
        plan = gcmd.get("PLAN", None)
        stage = _name(gcmd.get("STAGE", ""))
        if plan is None and not stage:
            raise gcmd.error("_VO_START_STAGE needs PLAN=, STAGE=, or DONE=1")
        if plan is not None:
            self._plan(plan)
        if stage:
            self._stage(stage, gcmd.get("DETAIL", None))
        self._changed()


def load_config(config):
    return StartStages(config)
