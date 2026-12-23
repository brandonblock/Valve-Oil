# Valve Oil print guard: no print, Box drying, bed dry, or calibration starts
# while Valve Oil's installer runs.
#
# An installer run (install, update, uninstall, the hourly update check on a
# printer with automatic updates) holds ~/printer_data/.vo_installer.lock
# exclusively, checks that the printer is idle, and then changes files and
# restarts Klipper. A print that starts after that check would be cut off.
# So the commands that start a print, Box drying, or a bed dry take the same
# lock shared, without waiting, and keep it while QIDI's code selects or
# extracts the file and schedules the print. If an installer run holds it,
# they stop with an error; if they hold it, the installer can't start, and
# once they return it sees the print (virtual_sdcard.is_active) or the
# heaters' targets.
#
# A calibration (CALIBRATIONS) runs inside its command, so it holds the lock
# until it has finished, and no update restarts Klipper partway through it.
# Commands not listed are seen by the installer's idle check
# (installer/runtime/safety.py command_running) once they move.
#
# A QIDI firmware update restarts the services and the host and doesn't hold
# the lock in between, so its pending record also stops a start.
#
# M24 on a paused print, which resumes it, isn't held up: the installer
# doesn't run while a print does.
#
# Nor does a print start while vo_probe_offset_notice holds a probe Z offset
# reset the operator hasn't acknowledged, since the nozzle sits at a different
# height than the operator last printed with. Box drying still starts.
#
# Nor does a print start, or the power-loss resume, while vo_bed_dry dries
# filament on the bed, since the spools sit where the print would go.
#
# QIDI's power-loss resume heats, homes X and Y, and prints straight away. A
# print that was paused for a runout when the power went off, or when Klipper
# stopped, has no filament at the toolhead, and resumed that way printed
# nothing until the toolhead switch paused it again. So the resume doesn't
# start while the toolhead's filament switch sees no filament.
#
# While a print runs or is paused, the operator's homing, probing, mesh, tilt,
# and Z-moving commands are refused (OPERATOR_MOVES): G28, G29,
# BED_MESH_CALIBRATE, Z_TILT_ADJUST, QIDI's MOVE_SCREW1 to 4 and M4029 to
# M4032, and the calibrations and nozzle tools that home or probe. Each moves
# the toolhead the print is using, homes Z onto the part, or leaves Z where the
# print's next line doesn't expect it. While the print runs, and not while it
# is paused, so are a park, QIDI's nozzle cleaning and cut, a G91, and a G92
# that sets X, Y, or Z. A paused print's RESUME goes back to the print and puts
# its frame back, so parking, cleaning the nozzle, cutting filament, and
# jogging the toolhead aside while paused still work.
#
# The operator's own macros (vo_user_macros) are refused while a print runs
# or is paused too. Valve Oil can't tell what one does, and one that moves
# the axes, such as a rail lubrication run, moves the toolhead the print is
# using.
#
# QIDI's TOOL_CHANGE_START, sent by the operator during a print, dropped the
# print's moves from then on, and print start's levelling then probed from
# the chute, on the Plus 5 across the rear window's corner. Only the print
# file sends it, so the operator's is refused while a print runs or is paused.
#
# Klipper's virtual_sdcard drops the loaded print before M23,
# SDCARD_PRINT_FILE, QIDI's SDCARD_POWER_OFF_CONTINUES_PINT_FILE, or
# SDCARD_RESET_FILE loads or resets a file. It refuses them only while it is
# reading the file, so a paused print was dropped without the cancel. Its
# heaters stayed on until the pause timeout, and a print started over it kept
# its pause, so the new print's own pauses, a runout's included, didn't stop
# it. From anyone, a macro and QIDI's code included, they are refused while a
# print runs, is paused, or is extracting, as a malformed one dropped the print
# too. Valve Oil UI's, the VO screen's, and Fluidd's Done or reset send
# SDCARD_RESET_FILE after a print has ended.
#
# QIDI's RESUME_PRINT is the last step of a resume. Valve Oil's RESUME and
# QIDI's TRY_RESUME_PRINT call it once filament is at the toolhead, loading it
# from the Box first. Sent by the operator on a runout pause, it resumed with
# no filament. So it applies RESUME's check and is refused while the toolhead's
# filament switch sees no filament, unless the operator turned external-spool
# runout pausing off (VO_FILAMENT_SENSOR ENABLE=0) and Use QIDI Box is off, as
# RESUME then resumes without the check.
#
# Klipper's Z_TILT_ADJUST, BED_MESH_CALIBRATE, and SCREWS_TILT_CALCULATE
# travel straight from where the toolhead is to their first probe point. From
# the chute that went diagonally through the area behind the bed, on the Plus 5
# through the chute's surround left of X75. Valve Oil's own levelling leaves
# the chute first (_VO_LEAVE_CHUTE), and now every caller's does, the operator's
# and QIDI's macros included: with X and Y homed, the toolhead comes straight
# forward to the bed's rear edge before the command runs. Unhomed, the command
# runs as before and Klipper refuses its moves.
#
# The operator's commands are the scripts Klipper's gcode/script endpoint gets
# from Moonraker: Valve Oil UI, the VO screen, QIDI's touchscreen, and Fluidd's
# console. A script with a refused line runs none of its lines, so a refused
# G91 doesn't leave the jog after it to run. Commands the print file sends, and
# commands a macro or QIDI's code sends inside a command (print start's G28 and
# mesh, a Box flow's homing, RESUME's homing after a slip), never pass through
# here.

import errno
import fcntl
import logging
import os
import re

PRINT_COMMANDS = ("SDCARD_PRINT_FILE", "SDCARD_POWER_OFF_CONTINUES_PINT_FILE",
                  "M24")
# Klipper's and Valve Oil's commands that measure or calibrate the printer.
CALIBRATIONS = ("AXES_MAP_CALIBRATION", "AXES_SHAPER_CALIBRATION",
                "AXIS_TWIST_COMPENSATION_CALIBRATE", "BED_MESH_CALIBRATE",
                "BED_SCREWS_ADJUST", "COMPARE_BELTS_RESPONSES",
                "CREATE_VIBRATIONS_PROFILE", "EXCITATE_AXIS_AT_FREQ",
                "MANUAL_PROBE", "MPC_CALIBRATE", "PID_CALIBRATE", "PROBE_ACCURACY",
                "PROBE_CALIBRATE", "SCREWS_TILT_CALCULATE",
                "SHAPER_CALIBRATE", "TEST_RESONANCES", "VO_BED_SOAK",
                "VO_CHOPPER_TUNING_CALIBRATE", "VO_CHOPPER_TUNING_VERIFY",
                "VO_CORNER_BED_SCREW_CHECK", "VO_MEASURE_Z_OFFSET",
                "VO_PHASE_CORRECTION_CALIBRATE",
                "VO_PHASE_CORRECTION_VERIFY", "VO_PROBE_ACCURACY_CENTER",
                "Z_TILT_ADJUST")
COMMANDS = PRINT_COMMANDS + ("BOX_START_DRYING", "ENABLE_BOX_DRY",
                             "VO_BED_DRY") + CALIBRATIONS
# Klipper's commands that drop the loaded print before they load or reset one.
FILE_LOADS = ("M23", "SDCARD_PRINT_FILE",
              "SDCARD_POWER_OFF_CONTINUES_PINT_FILE", "SDCARD_RESET_FILE")
RESUME_COMMAND = "SDCARD_POWER_OFF_CONTINUES_PINT_FILE"
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
INSTALLER_LOCK = ".vo_installer.lock"
FIRMWARE_UPDATE_RECORD = ".vo_firmware_update_pending.json"
# The operator's commands refused while a print runs or is paused: homing,
# probing, leveling, and calibrations that home. MOVE_SCREW is QIDI's
# move_screw1 to 4. QIDI's TRY_INTO_EXTRUDER and FILAMENT_IN_OUT_HOTEND are
# steps of its RS-485 Box tool change, which sends them inside a command. They
# extrude where the toolhead is, and TRY_INTO_EXTRUDER sweeps it across the bed.
# QIDI's TOOL_CHANGE_START marks the print file's filament change. For a change
# between two tools on one Box slot it moves to the chute and drops every move
# until the file's TOOL_CHANGE_END. With the motors off (M18, M84) the printer
# loses its position, so the print's next move cancels it, or its next pause
# homes Z onto the part.
OPERATOR_MOVES = ("G28", "G29", "BED_MESH_CALIBRATE", "Z_TILT_ADJUST",
                  "M4029", "M4030", "M4031", "M4032", "M901", "PROBE",
                  "PROBE_ACCURACY", "OPTIMIZED_PRINT_START_HOME",
                  "PREPARE_FILAMENT_DRY", "RESTORE_FACTORY_SETTINGS",
                  "SCREWS_TILT_CALCULATE", "VO_PROBE_ACCURACY_CENTER",
                  "VO_CORNER_BED_SCREW_CHECK", "VO_MEASURE_Z_OFFSET",
                  "VO_WIPE_AND_SCRAPE_NOZZLE",
                  "TRY_INTO_EXTRUDER", "FILAMENT_IN_OUT_HOTEND",
                  "TOOL_CHANGE_START", "M18", "M84")
OPERATOR_MOVE_PREFIXES = ("MOVE_SCREW",)
# Refused only while the print runs: they move the toolhead the print is
# using, or change where its next moves go. Paused, the operator may park,
# clean the nozzle, cut filament, and jog, and RESUME goes back to the print.
OPERATOR_RUNNING_MOVES = ("PARK", "G27", "CLEAR_NOZZLE", "CLEAR_NOZZLE_PLR",
                          "CUT_FILAMENT_1")
OPERATOR_FRAME = ("G91", "G92")
# Refused while a print runs or is paused: they end the print without the cancel.
# PRINT_END also turns the motors off.
OPERATOR_PRINT_END = ("SDCARD_RESET_FILE", "PRINT_END")
OPERATOR_RESUME = "RESUME_PRINT"
# Probing that travels to its points from wherever the toolhead is.
LEAVE_CHUTE_FIRST = ("Z_TILT_ADJUST", "BED_MESH_CALIBRATE",
                     "SCREWS_TILT_CALCULATE")
LEAVE_CHUTE = ("SAVE_GCODE_STATE NAME=vo_leave_chute\n_VO_KNOWN_FRAME\n"
               "_VO_LEAVE_CHUTE\nRESTORE_GCODE_STATE NAME=vo_leave_chute")
# Pauses the print until the video is made, which the operator doesn't need.
TIMELAPSE_RENDER = "TIMELAPSE_RENDER"
RENDER_REFUSED = ("TIMELAPSE_RENDER can't run while a print is running or "
                  "paused. Use Render on Valve Oil UI's Timelapse page.")
USER_MACRO = ("%s is a macro you added, and it could move the toolhead the "
              "print is using. Run it after the print ends.")
NO_FILAMENT = ("Load filament before resuming the print. The toolhead's "
               "filament sensor sees none.")
# Klipper's own split of a line into its command and parameters (gcode.py).
ARGS = re.compile('([A-Z_]+|[A-Z*])')


class PrintGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        config_file = self.printer.get_start_args()["config_file"]
        data = os.path.dirname(os.path.dirname(os.path.abspath(config_file)))
        self.lock_path = os.path.join(data, INSTALLER_LOCK)
        self.record_path = os.path.join(data, FIRMWARE_UPDATE_RECORD)
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        for name in COMMANDS:
            original = self.gcode.register_command(name, None)
            if original is not None:
                self.gcode.register_command(name, self._guarded(name, original),
                                            desc=self.gcode.gcode_help.get(name))
        # After the installer's guard, so a print in progress is kept before
        # that guard lets a command through for it.
        for name in FILE_LOADS:
            original = self.gcode.register_command(name, None)
            if original is not None:
                self.gcode.register_command(name, self._keeping_print(name, original),
                                            desc=self.gcode.gcode_help.get(name))
        for name in LEAVE_CHUTE_FIRST:
            original = self.gcode.register_command(name, None)
            if original is not None:
                self.gcode.register_command(name, self._leaving_chute(original),
                                            desc=self.gcode.gcode_help.get(name))
        webhooks = self.printer.lookup_object("webhooks", None)
        endpoints = getattr(webhooks, "_endpoints", None)
        if not isinstance(endpoints, dict) or "gcode/script" not in endpoints:
            logging.info("vo_print_guard: Klipper's gcode/script endpoint not "
                         "found; the operator's moves aren't guarded")
            return
        endpoints["gcode/script"] = self._operator_script(
            endpoints["gcode/script"])

    def _print_active(self):
        print_stats = self.printer.lookup_object("print_stats", None)
        sd = self.printer.lookup_object("virtual_sdcard", None)
        # print_stats' state, not its status, which also works out the
        # filament used.
        return ((print_stats is not None and print_stats.state
                 in ("printing", "paused", "extracting"))
                or (sd is not None and sd.is_active()))

    def _paused(self):
        pause_resume = self.printer.lookup_object("pause_resume", None)
        return bool(getattr(pause_resume, "is_paused", False))

    def _operator_script(self, handler):
        def handle(web_request):
            try:
                script = web_request.get_str("script")
            except Exception:
                script = None
            if isinstance(script, str) and self._print_active():
                refused = self._refused(script)
                if refused is not None:
                    logging.info("vo_print_guard: refused the operator's %s "
                                 "during a print", refused[0])
                    self.gcode.respond_raw("!! %s" % (refused[1],))
                    raise self.printer.command_error(refused[1])
            return handler(web_request)
        return handle

    def _refused(self, script):
        """(command, message) for the first line of an operator's script
        that can't run during the print, or None."""
        running = not self._paused()
        user_macros = self.printer.lookup_object("vo_user_macros", None)
        for line in script.split("\n"):
            line = line.strip()
            comment = line.find(";")
            if comment >= 0:
                line = line[:comment]
            parts = ARGS.split(line.upper())
            if len(parts) >= 5 and parts[1] == "N" and not parts[0]:
                parts = [""] + parts[3:]
            if len(parts) < 3:
                continue
            command = (parts[0] + parts[1] + parts[2]).strip()
            if command == TIMELAPSE_RENDER:
                return command, RENDER_REFUSED
            if command in OPERATOR_MOVES or command in OPERATOR_PRINT_END \
                    or command.startswith(OPERATOR_MOVE_PREFIXES):
                return command, ("%s can't run while a print is running or "
                                 "paused. Cancel the print first." % (command,))
            if user_macros is not None and user_macros.is_user_macro(command):
                return command, USER_MACRO % (command,)
            if command == OPERATOR_RESUME and not running \
                    and self.resume_without_filament():
                return command, NO_FILAMENT
            if running and command in OPERATOR_RUNNING_MOVES:
                return command, ("%s can't run while a print is running. "
                                 "Pause the print first." % (command,))
            # A bare G92 sets every axis, and G92 E0 sets only the extruder.
            letters = set(parts[3::2])
            if running and command in OPERATOR_FRAME and (
                    command == "G91" or not letters
                    or letters & {"X", "Y", "Z"}):
                return command, ("%s can't run while a print is running. "
                                 "Pause the print first." % (command,))
        return None

    def _toolhead_empty(self):
        """Whether the toolhead's filament switch sees no filament; False on a
        printer without one."""
        sensor = self.printer.lookup_object(TOOLHEAD_SENSOR, None)
        if sensor is None:
            return False
        status = sensor.get_status(self.printer.get_reactor().monotonic())
        return not status.get("filament_detected", True)

    def resume_without_filament(self):
        """Whether a resume would go back to the print with no filament at
        the toolhead, as Valve Oil's RESUME checks."""
        if not self._toolhead_empty():
            return False
        save_vars = self.printer.lookup_object("save_variables", None)
        variables = getattr(save_vars, "allVariables", None) or {}
        sensor = self.printer.lookup_object("gcode_macro VO_FILAMENT_SENSOR",
                                            None)
        checks = getattr(sensor, "variables", {}).get("pause_enabled", 1)
        return str(variables.get("enable_box", 0)) == "1" or str(checks) != "0"

    def _leaving_chute(self, original):
        def handler(gcmd):
            toolhead = self.printer.lookup_object("toolhead")
            homed = toolhead.get_status(
                self.printer.get_reactor().monotonic())["homed_axes"]
            if "x" in homed and "y" in homed:
                self.gcode.run_script_from_command(LEAVE_CHUTE)
            return original(gcmd)
        return handler

    def _keeping_print(self, name, original):
        def handler(gcmd):
            if self._print_active():
                logging.info("vo_print_guard: %s refused: a print is in progress", name)
                raise gcmd.error("%s can't run while a print is running or paused. "
                                 "Cancel the print first." % (name,))
            return original(gcmd)
        return handler

    def _guarded(self, name, original):
        def handler(gcmd):
            if self._print_active():
                return original(gcmd)
            try:
                handle = os.open(self.lock_path, os.O_RDONLY | os.O_CREAT | os.O_CLOEXEC, 0o644)
            except OSError:
                logging.exception("vo_print_guard: can't open %s", self.lock_path)
                raise gcmd.error("Valve Oil can't tell whether its installer is running. Check klippy.log.")
            try:
                try:
                    fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES):
                        raise
                    logging.info("vo_print_guard: %s refused: installer running", name)
                    raise gcmd.error("Valve Oil's installer is running. Start again when it has finished.")
                if os.path.lexists(self.record_path):
                    logging.info("vo_print_guard: %s refused: firmware update pending", name)
                    raise gcmd.error("A QIDI firmware update hasn't finished. Finish it with Update now "
                                     "or ./install.sh first.")
                dry = self.printer.lookup_object("vo_bed_dry", None)
                if name in PRINT_COMMANDS and dry is not None and dry.drying():
                    logging.info("vo_print_guard: %s refused: filament drying on the bed", name)
                    raise gcmd.error(dry.REFUSAL)
                notice = self.printer.lookup_object("vo_probe_offset_notice", None)
                if name in PRINT_COMMANDS and notice is not None and notice.pending():
                    logging.info("vo_print_guard: %s refused: probe offset reset not acknowledged", name)
                    raise gcmd.error("Valve Oil reset the probe's Z offset to QIDI's value, which changes how high "
                                     "the nozzle prints. Acknowledge it in Valve Oil UI, on the VO screen, or in "
                                     "Fluidd, or with VO_PROBE_OFFSET_ACKNOWLEDGE, then start the print again.")
                if name == RESUME_COMMAND and self._toolhead_empty():
                    logging.info("vo_print_guard: %s refused: no filament at the toolhead", name)
                    raise gcmd.error(NO_FILAMENT)
                return original(gcmd)
            finally:
                os.close(handle)
        return handler


def load_config(config):
    return PrintGuard(config)
