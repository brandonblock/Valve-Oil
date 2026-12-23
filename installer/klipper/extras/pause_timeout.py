# Paused-print timeout for Valve Oil.
#
# QIDI's PAUSE turns the nozzle off and sets Klipper's idle timeout to 72
# hours. When that runs out, printer.cfg's idle G-code turns the bed, chamber,
# Box heaters, and fans off, but the print stays paused, and QIDI's
# _KM_IDLE_TIMEOUT records the nozzle's target, by then 0, as the temperature
# to resume at.
#
# This module sets the idle timeout PAUSE leaves to vo_pause_timeout_hours
# (72 by default, as QIDI's), and when the idle timeout runs out on a paused
# print, cancels the print as Fluidd's cancel does.
#
# Klipper reports a print as paused until RESUME's last step, after it heats
# the nozzle, purges, and wipes, which can take minutes. This module also
# reports `resuming` while RESUME runs, so Valve Oil UI can show it.
#
# QIDI's timelapse macros pause with Klipper's own PAUSE and resume with its
# own RESUME: TIMELAPSE_RENDER until the video is made, and
# TIMELAPSE_TAKE_FRAME, with Park Head on, for each picture. Their delayed
# G-code waits for Moonraker, then resumes whatever is paused. The RESUME macro
# goes back to what QIDI's PAUSE macro saved, so in a timelapse's pause it moved
# to an earlier pause's height or to 0, and wiped behind the Smart 5's bed. A
# PAUSE or a runout then did nothing, as the print was already paused, and the
# timelapse resumed the print. A hyperlapse, which takes pictures from a timer,
# and a wait left by a cancelled print resumed a print QIDI's PAUSE had paused,
# with the nozzle off.
#
# The delayed G-code now acts only while the timelapse's own pause lasts, and a
# paused print takes no parked picture. RESUME in a timelapse's pause resumes as
# the timelapse does. PAUSE does that and then pauses, and so does RESUME when
# the print can't go on as it is, with no filament or a cold nozzle, so that
# QIDI's resume heats and purges. A video made after PRINT_END pauses with the
# nozzle already off. PAUSE does nothing then, since QIDI's homes, and Z would
# come down on the finished part, and RESUME only ends the wait.
#
# printer.cfg's idle G-code starts with `M118 Pause Timeout: Turn off heaters`
# whether a print is paused or the printer has simply sat idle for 12 hours,
# which read as if a print had been paused. That line now says how long
# nothing ran and what was turned off, and klippy.log records it. The rest of
# QIDI's idle G-code runs as before.

import logging

HOURS_VARIABLE = "vo_pause_timeout_hours"
DEFAULT_HOURS = 72.
QIDI_IDLE_MESSAGE = "M118 Pause Timeout: Turn off heaters"
TAKE_FRAME = "TIMELAPSE_TAKE_FRAME"
RENDER = "TIMELAPSE_RENDER"
# The timelapse macros that pause: the variable that keeps each one waiting,
# and the delayed G-code that resumes the print once it's False.
TIMELAPSE_PAUSES = {
    TAKE_FRAME: ("takingframe", "_WAIT_TIMELAPSE_TAKE_FRAME"),
    RENDER: ("render", "_WAIT_TIMELAPSE_RENDER"),
}
IDLE_MESSAGE = ("Nothing has run for %g hours, so the heaters and the part"
                " fan are off.")
TIMELAPSE_WAIT = "_VO_TIMELAPSE_WAIT"


class TimelapseWait:
    """A timelapse's delayed G-code. Klipper renders it when its timer fires,
    before it has the G-code lock, so it runs a command that looks again."""

    def __init__(self, name):
        self.name = name

    def render(self, context=None):
        return "%s MACRO=%s" % (TIMELAPSE_WAIT, self.name)


class IdleGcode:
    """printer.cfg's idle G-code, with QIDI's message line replaced."""

    def __init__(self, template, idle_timeout):
        self.template = template
        self.idle_timeout = idle_timeout

    def render(self, context=None):
        if context is None:
            script = self.template.render()
        else:
            script = self.template.render(context)
        hours = getattr(self.idle_timeout, "idle_timeout", 0.) / 3600.
        message = IDLE_MESSAGE % (round(hours, 2),)
        lines = script.split("\n")
        replaced = False
        for index, line in enumerate(lines):
            if line.strip() == QIDI_IDLE_MESSAGE:
                lines[index] = "M118 " + message
                replaced = True
        if replaced:
            logging.info("vo_pause_timeout: %s", message)
        return "\n".join(lines)


class PauseTimeout:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.pause_resume = self.sdcard = self.idle_timeout = None
        self.variables = self.vendor_pause = self.vendor_resume = None
        self.resuming = False
        # The timelapse macro whose pause the print is in, unless it has ended
        # since, and the nozzle's target when it paused.
        self.timelapse = None
        self.timelapse_target = 0.
        # That pause came after the end of the print.
        self.timelapse_after_print = False
        self.waits = {}
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("idle_timeout:idle", self._idle)

    def _ready(self):
        lookup = self.printer.lookup_object
        self.pause_resume = lookup("pause_resume", None)
        self.sdcard = lookup("virtual_sdcard", None)
        self.idle_timeout = lookup("idle_timeout", None)
        template = getattr(self.idle_timeout, "idle_gcode", None)
        if callable(getattr(template, "render", None)):
            self.idle_timeout.idle_gcode = IdleGcode(template,
                                                     self.idle_timeout)
        self.variables = lookup("save_variables", None)
        # QIDI's and Valve Oil's RESUME macros take the RESUME name at
        # klippy:connect too.
        resume = self.gcode.register_command("RESUME", None)
        if resume is not None:
            self.vendor_resume = resume
            self.gcode.register_command(
                "RESUME", self.cmd_RESUME,
                desc=self.gcode.gcode_help.get("RESUME"))
        # QIDI's PAUSE macro takes the PAUSE name at klippy:connect.
        pause = self.gcode.register_command("PAUSE", None)
        if self.pause_resume is None or pause is None:
            if pause is not None:
                self.gcode.register_command("PAUSE", pause)
            logging.info("vo_pause_timeout: no PAUSE; timeout unchanged")
            return
        self.vendor_pause = pause
        self.gcode.register_command(
            "PAUSE", self.cmd_PAUSE, desc=self.gcode.gcode_help.get("PAUSE"))
        for name in TIMELAPSE_PAUSES:
            wait = lookup("delayed_gcode " + TIMELAPSE_PAUSES[name][1], None)
            original = self.gcode.register_command(name, None)
            if original is None:
                continue
            if wait is None:
                self.gcode.register_command(name, original)
                continue
            self.waits[name] = wait.timer_gcode
            wait.timer_gcode = TimelapseWait(name)
            self.gcode.register_command(
                name, self._timelapse_macro(name, original),
                desc=self.gcode.gcode_help.get(name))
        if self.waits:
            self.gcode.register_command(TIMELAPSE_WAIT, self.cmd_TIMELAPSE_WAIT)

    # -------------------------------------------------------- timelapse pauses
    def _timelapse_macro(self, name, original):
        def run(gcmd):
            if self.pause_resume.is_paused:
                if name == TAKE_FRAME and self._macro(name)["park"]["enable"]:
                    return
            else:
                self.timelapse = name
                self.timelapse_target = self._extruder().get_heater().target_temp
                self.timelapse_after_print = self._print_over(name)
            original(gcmd)
        return run

    def _macro(self, name):
        return self.printer.lookup_object("gcode_macro " + name).variables

    def _extruder(self):
        return self.printer.lookup_object("toolhead").get_extruder()

    def timelapse_paused(self):
        """Whether the print is paused only for the timelapse."""
        return self.timelapse is not None and self.pause_resume.is_paused

    def print_goes_on(self):
        """Whether the print is paused only for the timelapse and has more to
        print, rather than waiting for its video after PRINT_END."""
        return self.timelapse_paused() and not self.timelapse_after_print

    def _print_over(self, name):
        """Whether the print has ended as the timelapse pauses: the nozzle is
        off for the video, or the motors are off, except in a print's start,
        which hasn't homed or heated yet."""
        now = self.reactor.monotonic()
        homed = self.printer.lookup_object("toolhead").get_status(
            now)["homed_axes"]
        manager = self.printer.lookup_object("print_stats_manager", None)
        if manager is not None \
                and manager.get_status(now).get("main_status") == "print_start":
            return False
        return not set("xyz") <= set(homed) \
            or name == RENDER and not self.timelapse_target

    def _from_print_file(self):
        """Whether the line of the print file that made the timelapse's pause
        still runs, so the print can't be resumed yet."""
        return self.sdcard is not None and self.sdcard.is_cmd_from_sd()

    def cmd_TIMELAPSE_WAIT(self, gcmd):
        name = gcmd.get("MACRO")
        if not self.timelapse_paused() or self.timelapse != name:
            return
        if self._macro(name)[TIMELAPSE_PAUSES[name][0]]:
            self.gcode.run_script_from_command(self.waits[name].render())
        else:
            self._end_timelapse_pause()

    def _end_timelapse_pause(self):
        """Resume the print as the timelapse does."""
        name = self.timelapse
        self.gcode.run_script_from_command(
            "SET_GCODE_VARIABLE MACRO=%s VARIABLE=%s VALUE=False"
            % (name, TIMELAPSE_PAUSES[name][0]))
        if self.sdcard is not None:
            # Until the print loop has stopped after the macro's own line, a
            # resume fails with "SD busy".
            self.sdcard.do_pause()
        # The timelapse may resume with the RESUME macro.
        self.timelapse = None
        try:
            self.gcode.run_script_from_command(self.waits[name].render())
        except Exception:
            if self.pause_resume.is_paused:
                self.timelapse = name
            raise

    def _can_print_on(self):
        heater = self._extruder().get_heater()
        guard = self.printer.lookup_object("vo_print_guard", None)
        # A print's start can take a picture before it heats the nozzle.
        hot = heater.target_temp > 0. and heater.can_extrude
        return (hot or not self.timelapse_target) \
            and not (guard is not None and guard.resume_without_filament())

    def _hours(self):
        variables = getattr(self.variables, "allVariables", None) or {}
        value = variables.get(HOURS_VARIABLE, DEFAULT_HOURS)
        try:
            hours = float(value)
        except (TypeError, ValueError):
            hours = 0.
        if not 0. < hours < float("inf"):
            logging.info("vo_pause_timeout: %s=%r is not a positive number"
                         " of hours; using %g", HOURS_VARIABLE, value,
                         DEFAULT_HOURS)
            return DEFAULT_HOURS
        return hours

    def cmd_PAUSE(self, gcmd):
        if self.timelapse_paused():
            if not self.print_goes_on():
                gcmd.respond_info("The print has finished and waits only for"
                                  " its timelapse video.")
                return
            if self._from_print_file():
                gcmd.respond_info("PAUSE did nothing, because the same line of"
                                  " the print file paused the print for the"
                                  " timelapse.")
                return
            if not self._extruder().get_heater().target_temp:
                # The target QIDI's PAUSE saves for the resume.
                self.gcode.run_script_from_command(
                    "M104 S%.0f" % (self.timelapse_target,))
            self._end_timelapse_pause()
        self.timelapse = None
        was_paused = self.pause_resume.is_paused
        try:
            self.vendor_pause(gcmd)
        finally:
            # Also after a PAUSE that stopped with an error once paused, which
            # skipped QIDI's 72 hours and left printer.cfg's 12.
            if self.pause_resume.is_paused and not was_paused:
                self.gcode.run_script_from_command(
                    "SET_IDLE_TIMEOUT TIMEOUT=%.0f"
                    % max(1., self._hours() * 3600.))

    def cmd_RESUME(self, gcmd):
        if self.timelapse_paused():
            if self._from_print_file():
                return
            if not self.print_goes_on() or self._can_print_on():
                self._end_timelapse_pause()
                return
            self.cmd_PAUSE(self.gcode.create_gcode_command(
                "PAUSE", "PAUSE", {}))
        # Cleared however RESUME ends, so a resume that stops with an error
        # doesn't stay shown as resuming.
        self.resuming = True
        try:
            self.vendor_resume(gcmd)
        finally:
            self.resuming = False

    def get_status(self, eventtime):
        return {"resuming": self.resuming,
                "timelapse": self.timelapse_paused()}

    def _idle(self, print_time):
        if self.pause_resume is not None and self.pause_resume.is_paused:
            # vo-actor: idle_timeout going idle while paused; cancels only a
            # print that is still paused.
            self.reactor.register_callback(self._cancel)

    def _cancel(self, eventtime):
        if not self.pause_resume.is_paused:
            return
        hours = getattr(self.idle_timeout, "idle_timeout", 0.) / 3600.
        self.gcode.respond_info(
            "The print was paused with nothing running for %g hours, so it's"
            " cancelled. Change how long with %s." % (hours, HOURS_VARIABLE))
        # As Fluidd's cancel: end the file print, then run CANCEL_PRINT.
        try:
            if self.sdcard is not None and (
                    self.sdcard.is_active()
                    or getattr(self.pause_resume, "sd_paused", False)):
                self.sdcard.do_cancel()
            self.gcode.run_script("CANCEL_PRINT")
            return
        except Exception:
            logging.exception("vo_pause_timeout: CANCEL_PRINT failed")
        # QIDI's CANCEL_PRINT moves the toolhead; if it couldn't, cancel
        # without moving so the printer doesn't stay paused.
        try:
            self.gcode.run_script("VO_CANCEL_PRINT_ON_ERROR")
        except Exception:
            logging.exception(
                "vo_pause_timeout: VO_CANCEL_PRINT_ON_ERROR failed")


def load_config(config):
    return PauseTimeout(config)
