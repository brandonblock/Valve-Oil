# Continue a print paused by a runout from another spool.
#
# When a Box slot runs out and QIDI's automatic reload doesn't take over,
# the print pauses with the sub status box_filament_exhausted (or
# auto_reloading_failed after a reload that failed). When the external spool
# runs out, it pauses with ext_filament_exhausted. QIDI's resume with the Box
# enabled reads the running tool (extrude_state) and loads the slot saved as
# its value_t<tool>, unloading last_load_slot first when filament is still
# at the hub. So the operator could only refill what ran out or cancel.
#
# VO_RUNOUT_CONTINUE SLOT=<n> continues from Box slot n, or from the
# external spool with SLOT=16:
#
# - A Box slot: it saves slot n as the running tool's value_t<tool> and runs
#   RESUME, so the slot loads through QIDI's resume and the rest of the print
#   uses it for that tool. After an external spool runout it first turns Use
#   QIDI Box on for the rest of the print. If the slot doesn't load, the
#   tool's slot and Use QIDI Box go back to what they were, the print stays
#   paused, and `error` says why, with QIDI's error codes.
# - The external spool, after a Box slot runout: it records the external
#   spool as loaded, turns Use QIDI Box off for the rest of the print, as the
#   print start's external spool choice does, and starts QIDI's external
#   spool load, which waits for the operator to push filament into the
#   toolhead. Once it's loaded, the print resumes. QIDI's own record of the
#   external spool fails on several builds during a print (see
#   vo_box_flow_recovery), so it's saved here first.
#
# Which slots are offered: those with filament at the inlet whose material
# family matches the filament that ran out, in any color. A family is the
# filament's type without a trailing +, a filler (-CF, -GF), an -AERO
# variant, or a support -S, with PET counted as PETG and every nylon as PA,
# so PLA-CF continues from PLA. When the filament that ran out has no type,
# every loaded slot is offered. A slot's type, filament, and vendor come from
# the filament library's entry for the ID QIDI saved for it, and from QIDI's
# own data when the library can't be read or lacks the ID. The slot QIDI's
# reload would pick (same filament, color, and vendor) comes first, and after
# a Box slot runout the external spool last. The status reports the list, so
# Valve Oil UI and the VO screen show the same choices, and any other slot is
# refused. The temperatures stay the print's.
#
# Use QIDI Box goes back when the print ends: vo_box_off_for_external_tool
# turns it back on, as for the print start's choice, and
# vo_box_on_for_runout turns it back off.
#
# A tool with no Box slot: a file sliced with more filaments than the Box has
# slots names tools whose slot is on no connected Box, such as T4 with one
# Box, and so does a tool set to the external spool beside tools on the Box.
# QIDI's tool change can't load it, and its resume shut Klipper down (issue
# #903). The print pauses to ask which slot to print the tool from, with
# `cause` "no_slot", and VO_RUNOUT_CONTINUE answers for one tool:
#
# - At print start, _VO_START_ASK_SLOTS TOOLS=<n,n> names every such tool the
#   file uses, before anything loads. They are asked about one at a time, and
#   after the last one the print start goes on (_VO_START_LOAD_RETRY).
# - When a print's tool change gets to one, or the saved tool of a paused
#   print has no slot by the time it resumes, VO_RUNOUT_CONTINUE loads the
#   chosen slot and resumes, as after a runout.
#
# The slots offered hold the family of the filament the file has for the tool,
# or every loaded slot when the file doesn't say, and then the loaded slots
# with no material set, since the operator can see the spool. The external
# spool isn't offered: it can't take over from a Box slot during a print, and
# with its filament at the toolhead print start asks its own question first.
# RESUME and QIDI's resume commands ask again and leave the print paused.
#
# A paused print continues only from a runout or such a tool. While a continue
# runs, `continuing` names its slot.
#
# What happens when a Box slot runs out is one setting, the saved variable
# vo_box_runout: "pause", "type" (another loaded slot with the same filament
# type, PLA to PLA, not PLA-CF or PLA-S, in any color and from any vendor) or
# "type_color" (the same type and the same color). A slot's saved backup order
# (below) comes before it. Until it's saved it follows the two settings it
# replaced: vo_box_runout_auto_continue 1 is "type", QIDI's auto_reload_detect
# 1 "type_color", else "pause"; Klipper's first start saves it.
#
# A Box slot runout is the toolhead sensor's. The print uses the filament
# left in the tube and pauses when the toolhead sensor clears. QIDI's USB Box
# code instead starts watching when the hub sensor clears mid-print, with
# auto_reload_detect on, and after another 650 mm of extrusion (550 mm on the
# Plus 5 and Smart 5) sends AUTO_RELOAD_FUNC SLOT=<slot>, whose handler
# pauses and purges the rest at the chute (harness, 2026-12-14, all four
# printers). Valve Oil takes that command and does nothing, so the print
# carries on until the toolhead runs out. With the toolhead sensor off nothing
# pauses, as the operator chose.
#
# Once the tail leaves the slot's drive, the Box's feeds no longer move it, so
# eight in a row leave the buffer asking and QIDI's wrap check runs. With the
# inlet clear it only unties the slot and stops auto-feed, so the extruder
# pulls the rest (harness, 2026-12-16, box_autofeed.so on the Max 4
# 01.01.07.02). That is every runout, not a held tail. Pausing there stopped
# runouts at the Box, and the slot's unload couldn't reach the tail (issue
# #799, Max 4 field log, 2026-12-18).
#
# auto_reload_detect stays on, which Klipper's start saves with a USB Box,
# because with it QIDI's tool change purges a slot that ran out before the
# toolhead did, which nothing can pull back to the Box. QIDI's code then
# stops on its loaded_stepper bug and vo_box_flow_recovery pauses the print
# and moves the slot's tools with move_tools().
#
# When the toolhead sensor runs out, VO_FILAMENT_SENSOR_RUNOUT pauses with
# box_filament_exhausted and the backup order or the setting continues the print by
# itself once Klipper's G-code lock is free, so the pause alert stays quiet
# when it loads. It never picks the external spool, needs the filament that
# ran out to have a type, and tries once per runout. After QIDI's own reload
# failed (auto_reloading_failed), after its load fails, or with nothing to
# pick, the print stays paused for the operator, and `error` says why.
#
# VO_BOX_BACKUPS SLOT=<n> ORDER=<a,b,...> saves Box slot n's backups between
# prints, in vo_box_backups. A runout of a slot with a saved order continues
# from its first listed slot that still holds the same type, whatever the
# setting says. The rest of the order follows the tool to that slot, so its
# next runout takes the next listed slot, and with none left the print
# pauses. When the operator picks a slot after an ordered runout, the order
# carries on after the picked slot, and when that slot isn't listed its next
# runout pauses. A new print starts from the saved orders again.
#
# A tangled spool: QIDI's USB Box code pauses the print with
# `!! Code:QDE_004_013` when the Box can't fill the buffer, as when a spool is
# wrapped or snagged and won't turn. Its filament is still at the toolhead, so
# no sub status says why. That pause counts as a runout of the tool's slot
# here, with `cause` "tangled": the backup order or the runout setting
# continues the print by itself, and the operator can pick a slot, as after a
# runout, but not the external spool. Continuing first unloads the tangled
# slot and goes on only when the toolhead and hub sensors then read clear;
# otherwise the print stays paused and `error` says why.
#
# The slot is saved as Tangled in vo_box_tangled until the operator clears it
# with VO_BOX_TANGLE_CLEAR SLOT=<n>, or resumes the print from it, having
# freed its filament. A Tangled slot is treated as one that ran out: it isn't
# offered or picked, a Box load of it is refused, and it ejects as usual.
#
# A Box load during any paused print (LOAD_FILAMENT_CONTROL of a Box slot,
# from the Box card) moves the running tool to the slot it loaded, as picking
# it after a runout does. QIDI's resume would otherwise unload it and load the
# tool's old slot again.

import logging
import os
import re
import sys

BOX_RUNOUTS = ("box_filament_exhausted", "auto_reloading_failed")
EXTERNAL_RUNOUT = "ext_filament_exhausted"
# Main statuses that end a paused print: a resume, a cancel, or another
# print. Not "ready", which QIDI sets after any command error, such as a
# load that failed while the print stays paused.
PAUSE_ENDS = ("printing", "print_start", "cancelling", "print_completing")
EXTERNAL_SLOT = 16
SLOT_KEYS = frozenset(str(n) for n in range(EXTERNAL_SLOT))
SENSOR = "filament_switch_sensor filament_switch_sensor"
FILAMENT_LIST = "officiall_filas_list.cfg"
BOX_ON_FOR_RUNOUT = "vo_box_on_for_runout"
BOX_OFF_FOR_EXTERNAL = "vo_box_off_for_external_tool"
AUTO_CONTINUE = "vo_box_runout_auto_continue"
MODE = "vo_box_runout"
MODES = ("pause", "type", "type_color")
BACKUPS = "vo_box_backups"
TANGLED = "vo_box_tangled"
# QIDI's USB Box code reports a spool the Box can't feed with this, then
# pauses the print.
WRAP_CODE = "QDE_004_013"
# How soon after QIDI reports a tangle its pause counts as the tangle's.
TANGLE_PAUSE_WITHIN = 60.
# The sub status of a plain Box runout, the one an automatic continue follows.
BOX_RUNOUT = "box_filament_exhausted"
WATCH_TIME = 1.0
LOAD_RETRY = "gcode_macro _VO_START_LOAD_RETRY"
SPOOL_CHOICE = "gcode_macro _VO_START_SPOOL_CHOICE"
UNMEASURED = "gcode_macro _VO_START_UNMEASURED"
# Print starts that RESUME continues: a failed Box load, and a Z offset that
# couldn't be measured.
START_PAUSES = (LOAD_RETRY, UNMEASURED)
# The external spool's load steps that wait for filament.
WAIT_STEPS = ("EXT_BITE", "EXT_LOAD")
NYLONS = ("PA", "PA6", "PA11", "PA12", "ULTRAPA", "PAHT")


def slot_label(number):
    """Name a slot the way the QIDI Box card does: 5 is 2B."""
    if number == EXTERNAL_SLOT:
        return "the external spool"
    return "%d%s" % (number // 4 + 1, "ABCD"[number % 4])


def family(kind):
    """A filament type's material family, or "" for none: PLA-CF, PLA+, and
    PLA-S are PLA; PET-CF is PETG; PAHT-GF and UltraPA-CF25 are PA."""
    kind = re.sub(r"\s+", " ", str(kind or "")).strip().upper()
    if not kind:
        return ""
    kind = re.sub(r"-AERO\b.*$", "", kind)
    kind = re.sub(r"-[CG]F\d*$", "", kind)
    kind = re.sub(r"-S$", "", kind)
    kind = kind.rstrip("+").strip()
    if kind == "PET":
        return "PETG"
    if kind in NYLONS:
        return "PA"
    return kind


def same_type(a, b):
    """Whether two filament types are the same, ignoring case and spacing."""
    a = re.sub(r"\s+", " ", str(a or "")).strip().upper()
    return bool(a) and a == re.sub(r"\s+", " ", str(b or "")).strip().upper()


def _truthy(value):
    return _text(value).lower() in ("1", "true", "yes", "on")


def _slot_number(value):
    value = _text(value)
    if value.startswith("slot") and value[4:].isdigit():
        return int(value[4:])
    return None


def _text(value):
    if value is None:
        return ""
    return str(value).strip().strip("'\"").strip()


class BoxRunoutContinue:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.pause_resume = self.print_stats = self.status_manager = None
        self.save_vars = None
        config_file = self.printer.get_start_args().get("config_file") \
            if hasattr(self.printer, "get_start_args") else None
        self.list_path = (os.path.join(os.path.dirname(config_file),
                                       FILAMENT_LIST)
                          if config_file else None)
        self.list_stamp = None
        self.list_sections = {}
        # "box" or "external" when the sub status shows a runout, cleared
        # when the print resumes or ends. QIDI's print_stats_manager clears
        # the sub status on any command error, as a failed load raises, so it
        # can't be read again for a second try.
        self.runout_seen = None
        # "tangled" while the print is paused by a tangled spool, else None.
        self.cause = None
        # (tool, slot, eventtime) QIDI reported tangled, until the pause it
        # causes. QIDI pauses once Klipper's G-code lock is free, which can be
        # after a resume that was loading when it found the tangle.
        self.tangle_seen = None
        # The slot that ran out or is tangled, from when the print paused, as
        # a load during the pause moves the tool to another slot.
        self.ran_slot = None
        self.tangled_tool = None
        self.continuing = self.load_tool = None
        # The tools print start asked a slot for, while its pause lasts.
        self.start_tools = []
        self.error = ""
        self.qidi_errors = []
        # The external spool's load, while it waits to resume the print.
        self.external_load = None
        # A queued choice belongs to exactly one pause and tool mapping.
        self.pause_id = 0
        self.auto_due = None
        # tool -> (current physical slot, untried suffix). An empty suffix
        # still overrides every other source's order until this print ends.
        self.remaining = {}
        # The last backup candidates, and what they were computed from.
        self.candidates_key = None
        self.candidates = {}
        self.gcode.register_command(
            "VO_BOX_BACKUPS", self.cmd_VO_BOX_BACKUPS,
            desc="Set the backup slots for SLOT in ORDER, or ORDER=clear")
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats_manager:sub_stats_changed", self._sub_status)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        # Klipper resets the print file before every print, however the last
        # one ended, which a main status doesn't always show.
        self.printer.register_event_handler(
            "virtual_sdcard:reset_file", self._reset_file)
        self.gcode.register_command(
            "VO_RUNOUT_CONTINUE", self.cmd_VO_RUNOUT_CONTINUE,
            desc="Continue a print paused by a runout from Box slot SLOT=<n>,"
                 " or the external spool with SLOT=16")
        self.gcode.register_command(
            "_VO_ASK_TOOL_SLOT", self.cmd__VO_ASK_TOOL_SLOT,
            desc="Say which tool has no Box slot and how to choose one")
        self.gcode.register_command(
            "_VO_START_ASK_SLOTS", self.cmd__VO_START_ASK_SLOTS,
            desc="Ask for a Box slot for each of the print's TOOLS=<n,n>")
        self.gcode.register_command(
            "_VO_RUNOUT_AUTO_CONTINUE", self.cmd__VO_RUNOUT_AUTO_CONTINUE,
            desc="Continue a print paused by a Box slot runout from the slot"
                 " its backup order or vo_box_runout picks")
        self.gcode.register_command(
            "_VO_BOX_TANGLE_PAUSE", self.cmd__VO_BOX_TANGLE_PAUSE,
            desc="Mark the slot QIDI found tangled and continue the print"
                 " from the slot its backup order or vo_box_runout picks")
        self.gcode.register_command(
            "VO_BOX_TANGLE_CLEAR", self.cmd_VO_BOX_TANGLE_CLEAR,
            desc="Clear Box slot SLOT=<n>'s Tangled mark once its filament"
                 " is free")

    def _ready(self):
        lookup = self.printer.lookup_object
        self.pause_resume = lookup("pause_resume", None)
        self.print_stats = lookup("print_stats", None)
        self.status_manager = lookup("print_stats_manager", None)
        self.save_vars = lookup("save_variables", None)
        self.gcode.register_output_handler(self._output)
        self.resume_print = self.gcode.register_command("RESUME_PRINT", None)
        if self.resume_print is not None:
            self.gcode.register_command(
                "RESUME_PRINT", self.cmd_RESUME_PRINT,
                desc=self.gcode.gcode_help.get("RESUME_PRINT"))
        self.load_filament = self.gcode.register_command(
            "LOAD_FILAMENT_CONTROL", None)
        if self.load_filament is not None:
            self.gcode.register_command(
                "LOAD_FILAMENT_CONTROL", self.cmd_LOAD_FILAMENT_CONTROL,
                desc=self.gcode.gcode_help.get("LOAD_FILAMENT_CONTROL"))
        if self.gcode.register_command("AUTO_RELOAD_FUNC", None) is not None:
            self.gcode.register_command(
                "AUTO_RELOAD_FUNC", self.cmd_AUTO_RELOAD_FUNC,
                desc=self.gcode.gcode_help.get("AUTO_RELOAD_FUNC"))
        if self.printer.lookup_object("box_extras", None) is not None:
            # vo-actor: Klipper start with a QIDI Box; only saves the runout
            # setting.
            self.reactor.register_callback(self._adopt_setting)

    def cmd_AUTO_RELOAD_FUNC(self, gcmd):
        # QIDI's distance-based runout. The toolhead sensor takes it instead.
        logging.info("vo_box_runout_continue: ignored QIDI's %s; the toolhead"
                     " sensor takes the runout", gcmd.get_commandline())

    def _adopt_setting(self, eventtime):
        """Save the runout setting the first time, from the settings it
        replaced, and keep QIDI's auto reload on, so its tool change purges a
        slot that ran out."""
        variables = self.variables()
        script = []
        if _text(variables.get(MODE)) not in MODES:
            script.append("SAVE_VARIABLE VARIABLE=%s VALUE='\"%s\"'"
                          % (MODE, self.mode()))
        if not _truthy(variables.get("auto_reload_detect")):
            script.append("SAVE_VARIABLE VARIABLE=auto_reload_detect VALUE=1")
        if script:
            try:
                self.gcode.run_script("\n".join(script))
            except Exception:
                logging.exception("vo_box_runout_continue: saving the runout"
                                  " setting failed")

    def move_tools(self, ran):
        """Map every tool on Box slot `ran`, which ran out, to the slot the
        backup order or the runout setting picks: (the slot, "") or (None,
        why nothing was picked)."""
        variables = self.variables()
        tools = [t for t in range(16)
                 if _slot_number(variables.get("value_t%d" % (t,))) == ran]
        tool = self.tool()
        if tool not in tools:
            tool = tools[0] if tools else None
        number, rest, reason = self.pick(ran, tool, self._now())
        if number is None:
            return None, reason
        for t in tools:
            self._save("value_t%d" % (t,), "slot%d" % (number,))
        if rest is not None and tool is not None:
            self.remaining[tool] = (number, rest)
        logging.info("vo_box_runout_continue: %s ran out; T%s now use slot%d",
                     slot_label(ran), ",".join(str(t) for t in tools),
                     number)
        return number, ""

    # ----------------------------------------------------------- tracking
    def _sub_status(self, old, new):
        if new not in BOX_RUNOUTS and new != EXTERNAL_RUNOUT:
            return
        first = self.runout_seen is None
        self.runout_seen = "external" if new == EXTERNAL_RUNOUT else "box"
        if first:
            self.ran_slot = self.runout_slot(self.runout_seen)
        if new != BOX_RUNOUT:
            # Never infer a safe retry from a vendor failure.
            self.auto_due = None
        elif first and self.auto_enabled() and self.continuing is None:
            self.auto_due = (self.tool(), self.runout_slot("box"))
            pause = self.pause_id
            # vo-actor: a Box runout's pause; the continue runs only for that
            # same pause, tool, and slot, with no continue already running.
            self.reactor.register_callback(
                lambda eventtime: self._auto_continue(pause))

    def _reset_file(self):
        self.remaining.clear()
        self.tangle_seen = None
        self._end_pause()

    def _end_pause(self):
        self.pause_id += 1
        self.runout_seen = self.auto_due = self.cause = None
        self.ran_slot = None
        self.start_tools = []

    def _main_status(self, old, new):
        if new in ("print_start", "cancelling", "print_completing"):
            self.remaining.clear()
            self.tangle_seen = None
        if new in PAUSE_ENDS:
            self._end_pause()
        elif new == "pausing" and self.tangle_seen is not None:
            seen, self.tangle_seen = self.tangle_seen, None
            if self._now() - seen[2] > TANGLE_PAUSE_WITHIN \
                    or self.runout_seen is not None \
                    or self.continuing is not None:
                return
            # QIDI's pause after it reported a tangled spool.
            self.runout_seen = "box"
            self.cause = "tangled"
            self.tangled_tool, self.ran_slot = seen[:2]
            pause = self.pause_id
            # vo-actor: QIDI's pause for a tangled Box slot; marks the slot
            # and continues only for that same pause, while still paused,
            # with the tool still on that slot and no continue running.
            self.reactor.register_callback(
                lambda eventtime: self._run(
                    "_VO_BOX_TANGLE_PAUSE PAUSE_ID=%d" % pause))

    def _wrap_reported(self):
        """QIDI found the slot it feeds tangled. During a print it pauses
        next, also when it found it during a resume's load; between prints
        it reports it and does nothing more."""
        state = self._status("print_stats", self._now()).get("state")
        tool = self.tool()
        if state not in ("printing", "paused") or tool is None \
                or self.box_count() == 0:
            return
        slot = self.tool_slot(tool)
        if slot >= self.box_count() * 4:
            return
        self.tangle_seen = (tool, slot, self._now())
        logging.info("vo_box_runout_continue: QIDI reported %s tangled",
                     slot_label(slot))

    def _auto_continue(self, pause):
        self._run("_VO_RUNOUT_AUTO_CONTINUE PAUSE_ID=%d" % pause)

    def _run(self, script):
        try:
            self.gcode.run_script(script)
        except Exception:
            logging.exception("vo_box_runout_continue: the automatic"
                              " continue failed")

    def _output(self, msg):
        if not msg.startswith("!!"):
            return
        if self.continuing is not None:
            self.qidi_errors.append(msg[2:].strip())
        if WRAP_CODE in msg:
            self._wrap_reported()

    # -------------------------------------------------------------- state
    def variables(self):
        return getattr(self.save_vars, "allVariables", None) or {}

    def mode(self):
        variables = self.variables()
        saved = _text(variables.get(MODE))
        if saved in MODES:
            return saved
        if _truthy(variables.get(AUTO_CONTINUE)):
            return "type"
        if _truthy(variables.get("auto_reload_detect")):
            return "type_color"
        return "pause"

    def auto_enabled(self):
        return self.active_order(self.orders()) is not None \
            or self.mode() != "pause"

    def pick(self, ran, tool, eventtime):
        """(the slot to continue from after `ran` ran out, or None; the
        order's rest when the order picked it, else None; why nothing was
        picked). An order, even one used up, comes before the setting."""
        resolved = self._resolved(eventtime)
        kind, _, _, color = self.filament(ran, eventtime, resolved)
        orders = self.orders()
        order = self.order_for(tool, ran, orders) if tool is not None \
            else orders.get(str(ran))
        available = self.available_types(eventtime)
        if order is not None:
            for index, number in enumerate(order):
                if number != ran and same_type(available.get(number), kind):
                    return number, order[index + 1:], ""
            return None, None, "No loaded %s backup remains." % (
                kind or "matching",)
        mode = self.mode()
        if mode == "pause":
            return None, None, ""
        if not kind:
            return None, None, ("%s has no filament set, so no slot holds the"
                                " same filament type." % slot_label(ran))
        for number in self._match_first(ran, eventtime, resolved):
            if number == ran or not same_type(available.get(number), kind):
                continue
            if mode == "type_color" and (not color or self.filament(
                    number, eventtime, resolved)[3] != color):
                continue
            return number, None, ""
        if mode == "type_color":
            return None, None, ("No other loaded slot holds %s in that color."
                                % (kind,))
        return None, None, "No other loaded slot holds %s." % (kind,)

    def _match_first(self, ran, eventtime, resolved):
        """Box slots in order, with any holding the same filament, vendor,
        and color as `ran` first."""
        ran_out = self.filament(ran, eventtime, resolved)
        numbers = list(range(self.box_count() * 4))
        if ran_out[1] and ran_out[3]:
            numbers.sort(key=lambda n: self.filament(
                n, eventtime, resolved)[1:] != ran_out[1:])
        return numbers

    def orders(self):
        saved = self.variables().get(BACKUPS, {})
        if not isinstance(saved, dict):
            return {}
        return {key: order for key, order in saved.items()
                if isinstance(key, str) and key in SLOT_KEYS
                and isinstance(order, list) and 0 < len(order) < EXTERNAL_SLOT
                and all(type(n) is int and 0 <= n < EXTERNAL_SLOT
                        and str(n) != key for n in order)
                and len(set(order)) == len(order)}

    def tangled(self):
        """The Box slots saved as Tangled."""
        saved = self.variables().get(TANGLED, [])
        if not isinstance(saved, list):
            return set()
        return {n for n in saved if type(n) is int and 0 <= n < EXTERNAL_SLOT}

    def _save_tangled(self, slots):
        self.gcode.run_script_from_command(
            "SAVE_VARIABLE VARIABLE=%s VALUE=\"%s\"" % (TANGLED, sorted(slots)))

    def order_for(self, tool, slot, orders):
        current = self.remaining.get(tool)
        if current and current[0] == slot:
            return current[1]
        return orders.get(str(slot))

    def active_order(self, orders):
        if not orders and not self.remaining:
            return None
        tool = self.tool()
        if tool is not None:
            return self.order_for(tool, self.tool_slot(tool), orders)
        return None

    def backup_editable(self, eventtime):
        state = self._status("print_stats", eventtime).get("state")
        return (state in ("standby", "complete", "cancelled", "error")
                and not self._paused() and self.continuing is None
                and self.box_count() > 0)

    def available_types(self, eventtime):
        spare = self._status("vo_box_spare_slots", eventtime)
        busy = set(spare.get("moving", ())) | set(spare.get("queued", ()))
        resolved = self._resolved(eventtime)
        tangled = self.tangled()
        types = {}
        for n in range(self.box_count() * 4):
            if n not in busy and n not in tangled and self.inlet_filament(n):
                kind = self.filament(n, eventtime, resolved)[0]
                if kind:
                    types[n] = kind
        return types

    def backup_candidates(self, eventtime):
        """Each Box slot's possible backups. Klipper asks for the status
        several times a second, so they're worked out again only when an
        inlet, a slot's filament, or a spare slot's move changes."""
        slots = range(self.box_count() * 4)
        variables = self.variables()
        spare = self._status("vo_box_spare_slots", eventtime)
        try:
            info = os.stat(self.list_path)
            stamp = (info.st_mtime_ns, info.st_size)
        except (OSError, TypeError):
            stamp = None
        boxes, external = self._resolved(eventtime)
        if isinstance(boxes, list):
            boxes = [box.get("filament_info") if hasattr(box, "get") else None
                     for box in boxes]
        # Text, since QIDI's status may change in place. QIDI's Box status
        # also holds each Box's temperature, which changes every second, so
        # the key takes only the slots' filaments from it.
        key = (tuple(self.inlet_filament(n) for n in slots),
               tuple(spare.get("moving", ())), tuple(spare.get("queued", ())),
               tuple(repr(variables.get(name % (n,))) for n in slots
                     for name in ("filament_slot%d", "vendor_slot%d",
                                  "color_slot%d")),
               tuple(sorted(self.tangled())), stamp, repr(boxes),
               repr(external))
        if key != self.candidates_key:
            self.candidates_key = key
            self.candidates = self._backup_candidates(eventtime)
        return self.candidates

    def _backup_candidates(self, eventtime):
        groups = {}
        for n, kind in self.available_types(eventtime).items():
            groups.setdefault(" ".join(kind.upper().split()), []).append(n)
        return {str(n): [other for other in group if other != n]
                for group in groups.values() for n in group}

    def cmd_VO_BOX_BACKUPS(self, gcmd):
        now = self._now()
        if not self.backup_editable(now):
            raise gcmd.error("Choose Box backups between prints.")
        slot = gcmd.get_int("SLOT", minval=0, maxval=self.box_count() * 4 - 1)
        key = str(slot)
        orders = self.orders()
        raw = gcmd.get("ORDER")
        if raw.lower() == "clear":
            orders.pop(key, None)
        else:
            parts = raw.split(",")
            candidates = self.backup_candidates(now).get(key, [])
            if (len(parts) > len(candidates) or len(set(parts)) != len(parts)
                    or any(n not in SLOT_KEYS or int(n) not in candidates
                           for n in parts)):
                raise gcmd.error("Choose different loaded Box slots of the"
                                 " same filament type as %s." % slot_label(slot))
            orders[key] = [int(n) for n in parts]
        self.gcode.run_script_from_command(
            'SAVE_VARIABLE VARIABLE=%s VALUE="%s"' % (BACKUPS, orders))

    def _now(self):
        return self.reactor.monotonic()

    def _paused(self):
        return bool(getattr(self.pause_resume, "is_paused", False))

    def _status(self, name, eventtime):
        # Asked for this module's status in Klipper's subscription pass, the
        # status the pass reads, so QIDI's Box status, which takes
        # milliseconds, is read once a pass rather than again here. It's the
        # pass's own, so it's only read.
        current = getattr(sys.modules.get("webhooks"), "status_pass", None)
        if current is not None and current[0] == eventtime:
            status = current[1](name)
        else:
            obj = self.printer.lookup_object(name, None)
            if obj is None or not hasattr(obj, "get_status"):
                return {}
            status = obj.get_status(eventtime)
        return status if hasattr(status, "get") else {}

    def box_count(self):
        try:
            count = int(self.variables().get("box_count", 0))
        except (TypeError, ValueError):
            return 0
        if self.printer.lookup_object("multi_color_controller", None) is None:
            return 0
        return max(0, min(count, 4))

    def runout_source(self):
        """"box" or "external" while the print is paused by a runout this can
        continue from, else None. An external spool runout needs a Box."""
        state = None
        if self.print_stats is not None:
            state = self.print_stats.get_status(self._now()).get("state")
        if state not in ("printing", "paused"):
            self.runout_seen = None
        if not self._paused():
            return None
        if self.tool_without_slot() is not None:
            return "box"
        sub = getattr(self.status_manager, "current_sub_status", None)
        source = self.runout_seen or (
            "box" if sub in BOX_RUNOUTS else
            "external" if sub == EXTERNAL_RUNOUT else None)
        if source == "external" and not self.box_count():
            return None
        return source

    def tool(self):
        try:
            tool = int(self.variables().get("extrude_state", -1))
        except (TypeError, ValueError):
            return None
        return tool if 0 <= tool < 16 else None

    def tool_slot(self, tool):
        variables = self.variables()
        number = _slot_number(variables.get("value_t%d" % (tool,)))
        return tool if number is None else number

    def _off_box(self, tool):
        """The slot TOOL is mapped to when it's on no connected Box and Use
        QIDI Box is on, else None."""
        recovery = self.printer.lookup_object("vo_box_flow_recovery", None)
        check = getattr(recovery, "tool_off_box", None)
        return check(tool) if callable(check) else None

    def _pending(self, macro):
        return _truthy(getattr(self.printer.lookup_object(macro, None),
                               "variables", {}).get("pending"))

    def _start_tool(self):
        """The first tool print start waits on a slot for, or None. Use QIDI
        Box may still be off here, until the prep turns it on."""
        variables = self.variables()
        if not self.start_tools or not self._paused() \
                or not self._pending(LOAD_RETRY) \
                or "1" not in (_text(variables.get("enable_box")),
                               _text(variables.get(BOX_OFF_FOR_EXTERNAL))):
            return None
        for tool in self.start_tools:
            slot = self.tool_slot(tool)
            if slot >= self.box_count() * 4 or self.printer.lookup_object(
                    "box_stepper slot%d" % (slot,), None) is None:
                return tool
        return None

    def tool_without_slot(self):
        """The tool a paused print needs a Box slot for before it can go on,
        or None."""
        if not self._paused() or self._pending(SPOOL_CHOICE) \
                or self._pending(UNMEASURED):
            return None
        if self._pending(LOAD_RETRY):
            return self._start_tool()
        tool = self.tool()
        return tool if tool is not None and self._off_box(tool) is not None \
            else None

    def _file_filament(self, tool):
        """(type, "", "", color) the print's file has for TOOL."""
        spare = self.printer.lookup_object("vo_box_spare_slots", None)
        kind, color = spare.tool_filament(tool) \
            if hasattr(spare, "tool_filament") else ("", "")
        return kind, "", "", color

    def runout_slot(self, source):
        if source == "external":
            return EXTERNAL_SLOT
        if self.ran_slot is not None:
            return self.ran_slot
        tool = self.tool()
        return None if tool is None else self.tool_slot(tool)

    def inlet_filament(self, number):
        """The slot's inlet sensor: True with filament, None if unknown.
        box_stepper publishes it as runout_button, 0 with filament."""
        stepper = self.printer.lookup_object(
            "box_stepper slot%d" % (number,), None)
        get_status = getattr(stepper, "get_status", None)
        if not callable(get_status):
            return None
        button = get_status(self._now()).get("runout_button")
        return None if button is None else button == 0

    def _toolhead_filament(self):
        sensor = self.printer.lookup_object(SENSOR, None)
        present = getattr(getattr(sensor, "runout_helper", None),
                          "filament_present", None)
        return None if present is None else bool(present)

    def _hub_filament(self):
        extras = self.printer.lookup_object("box_extras", None)
        state = getattr(extras, "b_endstop_state", None)
        return None if state is None else not state

    # ---------------------------------------------------------- filaments
    def _filament_list(self):
        """QIDI's officiall_filas_list.cfg as {section: {key: value}}, read
        again when it changes."""
        try:
            info = os.stat(self.list_path)
            stamp = (info.st_mtime_ns, info.st_size)
        except (OSError, TypeError):
            return {}
        if stamp != self.list_stamp:
            sections, section = {}, None
            try:
                with open(self.list_path, encoding="utf-8",
                          errors="replace") as handle:
                    for raw in handle:
                        line = raw.strip()
                        if not line or line.startswith(("#", ";")):
                            continue
                        header = re.match(r"^\[(.+)\]$", line)
                        if header:
                            section = sections.setdefault(
                                header.group(1).strip(), {})
                        elif section is not None and "=" in line:
                            key, value = line.split("=", 1)
                            section[key.strip()] = _text(value)
            except OSError:
                return {}
            self.list_stamp, self.list_sections = stamp, sections
        return self.list_sections

    def _resolved(self, eventtime):
        """QIDI's resolved filaments, 01.01.07.01 on: (the Boxes', the
        external spool's), read once for every slot."""
        # The controller's extra is its external spool adapter's status. The
        # adapter's own is a small part of the controller's, which Klipper
        # asks for several times a second here.
        adapter = getattr(self.printer.lookup_object(
            "multi_color_controller", None), "extre", None)
        if callable(getattr(adapter, "get_status", None)):
            extra = adapter.get_status(eventtime)
        else:
            extra = self._status("multi_color_controller", eventtime).get(
                "extra")
        return (self._status("box_extras", eventtime).get("boxes"),
                extra.get("filament_info") if hasattr(extra, "get") else None)

    def filament(self, number, eventtime, resolved=None):
        """(type, filament, vendor, color) of a slot's filament, each "" when
        unknown: the filament library's entry for the ID QIDI saved, else
        QIDI's own. The color is always QIDI's."""
        qidi = self._qidi_filament(number, eventtime, resolved)
        library = self.printer.lookup_object("vo_filament_library", None)
        found = library.by_id(_text(self.variables().get(
            "filament_slot%d" % (number,)))) if library is not None else None
        if not found or not _text(found["entry"].get("type")):
            return qidi
        vendor = _text(found["entry"].get("filament_vendor"))
        name = found["name"]
        if vendor and name.startswith(vendor + " "):
            name = name[len(vendor) + 1:]  # as QIDI's filament_str
        return (_text(found["entry"]["type"]), name, vendor, qidi[3])

    def _qidi_filament(self, number, eventtime, resolved=None):
        """(type, filament, vendor, color) QIDI has for a slot: the resolved
        filament of 01.01.07.01 on, else the IDs saved by earlier firmware
        through QIDI's filament list."""
        boxes, external = resolved or self._resolved(eventtime)
        info = None
        if number == EXTERNAL_SLOT:
            info = external
        else:
            box = number // 4
            infos = boxes[box].get("filament_info") \
                if isinstance(boxes, list) and box < len(boxes) \
                and hasattr(boxes[box], "get") else None
            if isinstance(infos, list):
                index = number % 4
                found = [i for i in infos if hasattr(i, "get")
                         and i.get("index") == index]
                info = found[0] if found else (
                    infos[index] if index < len(infos) else None)
        if hasattr(info, "get") and _text(info.get("filament_type")):
            color = info.get("color_rgb_str")
            if isinstance(color, list):
                color = color[0] if color else ""
            return (_text(info.get("filament_type")),
                    _text(info.get("filament_str")),
                    _text(info.get("vendor_str")), _text(color).upper())
        variables = self.variables()
        filament_id = _text(variables.get("filament_slot%d" % (number,)))
        listed = self._filament_list()
        entry = listed.get("fila" + filament_id) \
            if filament_id.isdigit() else None
        entry = entry or {}
        vendor = _text(variables.get("vendor_slot%d" % (number,)))
        color = variables.get("color_slot%d" % (number,))
        if isinstance(color, list):
            color = color[0] if color else ""
        color = _text(color)
        return (_text(entry.get("type")),
                _text(entry.get("filament")) or filament_id,
                listed.get("vendor_list", {}).get(vendor, vendor),
                listed.get("colordict", {}).get(color, color).upper())

    def choices(self, source, eventtime):
        """(slots offered in order, the one the runout setting or the order
        would pick or None, the family that ran out)."""
        resolved = self._resolved(eventtime)
        no_slot = self.tool_without_slot()
        ran_slot = None if no_slot is not None else self.runout_slot(source)
        ran_out = self._file_filament(no_slot) if no_slot is not None \
            else ("", "", "", "") if ran_slot is None \
            else self.filament(ran_slot, eventtime, resolved)
        wanted = family(ran_out[0])
        tangled = self.tangled()
        offered, unset = [], []
        for number in range(self.box_count() * 4):
            if number in tangled or not self.inlet_filament(number):
                continue
            filament = self.filament(number, eventtime, resolved)
            if no_slot is not None and not family(filament[0]):
                unset.append(number)
                continue
            if wanted and family(filament[0]) != wanted:
                continue
            offered.append(number)
        offered += unset
        suggested = None
        if source == "box" and ran_slot is not None:
            suggested = self.pick(ran_slot, self.tool(), eventtime)[0]
            if suggested not in offered:
                suggested = None
        if suggested is not None:
            offered.remove(suggested)
            offered.insert(0, suggested)
        if source == "box" and self.cause != "tangled" and no_slot is None:
            # The tangled slot's filament is still in the toolhead, which the
            # external spool's load needs clear.
            offered.append(EXTERNAL_SLOT)
        return offered, suggested, wanted

    def get_status(self, eventtime):
        source = self.runout_source()
        if source is None and self.continuing is None:
            self.error = ""
        no_slot = self.tool_without_slot() if source else None
        tool = no_slot if no_slot is not None \
            else self.tool() if source else None
        slot = self.tool_slot(no_slot) if no_slot is not None \
            else self.runout_slot(source) if source else None
        choices, suggested, wanted = (self.choices(source, eventtime)
                                      if source else ([], None, ""))
        editable = self.backup_editable(eventtime)
        orders = self.orders()
        return {
            "backup_orders": orders,
            "backup_candidates": self.backup_candidates(eventtime) if editable else {},
            "backup_editable": editable,
            "ordered_runout": self.active_order(orders) is not None,
            "mode": self.mode(),
            "runout": source is not None,
            "source": source or "",
            "cause": "" if source is None
            else "no_slot" if no_slot is not None
            else self.cause or "runout",
            "tangled": sorted(self.tangled()),
            "tool": -1 if tool is None else tool,
            "runout_slot": -1 if slot is None else slot,
            "family": wanted,
            "color": "" if no_slot is None
            else self._file_filament(no_slot)[3],
            "choices": choices,
            "suggested": -1 if suggested is None else suggested,
            "continuing": -1 if self.continuing is None else self.continuing,
            "error": self.error,
        }

    # ------------------------------------------------------------ command
    def cmd_VO_RUNOUT_CONTINUE(self, gcmd):
        number = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT)
        if self.continuing is not None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: already continuing from %s."
                             % (slot_label(self.continuing),))
        self._refuse_while_loading(gcmd)
        source = self.runout_source()
        if source is None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: the print isn't paused"
                             " for a spool that ran out or a tool with no Box"
                             " slot.")
        eventtime = self._now()
        label = slot_label(number)
        no_slot = self.tool_without_slot()
        if number == EXTERNAL_SLOT:
            if no_slot is not None:
                raise gcmd.error("VO_RUNOUT_CONTINUE: choose a Box slot for"
                                 " T%d." % (no_slot,))
            if source != "box":
                raise gcmd.error("VO_RUNOUT_CONTINUE: the external spool ran"
                                 " out. Load it and resume, or choose a Box"
                                 " slot.")
            if self.cause == "tangled":
                raise gcmd.error("VO_RUNOUT_CONTINUE: the tangled slot's"
                                 " filament is still in the toolhead. Choose"
                                 " a Box slot.")
            self._continue_external(gcmd)
            return
        if number >= self.box_count() * 4:
            raise gcmd.error("VO_RUNOUT_CONTINUE: slot %d isn't on a"
                             " connected Box." % (number,))
        if not self.inlet_filament(number):
            raise gcmd.error("VO_RUNOUT_CONTINUE: %s has no filament at its"
                             " inlet. Load a spool into it first." % (label,))
        if number in self.tangled():
            raise gcmd.error("VO_RUNOUT_CONTINUE: %s is marked Tangled. Free"
                             " its filament and clear it first." % (label,))
        choices, _, wanted = self.choices(source, eventtime)
        if number not in choices:
            kind = self.filament(number, eventtime)[0]
            raise gcmd.error(
                "VO_RUNOUT_CONTINUE: %s holds %s, not %s like the filament"
                " %s." % (label, kind or "a filament with no type", wanted,
                          "that ran out" if no_slot is None
                          else "the file has for T%d" % (no_slot,)))
        if no_slot is not None and self._start_tool() is not None:
            self._start_slot(gcmd, no_slot, number)
            return
        tool = self.tool()
        if tool is None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: QIDI hasn't recorded which"
                             " tool is printing, so the print can't continue"
                             " from another slot.")
        self._continue_slot(gcmd, source, tool, number)

    def cmd__VO_START_ASK_SLOTS(self, gcmd):
        tools = [int(part) for part in gcmd.get("TOOLS").split(",")
                 if part.strip().isdigit()]
        self.start_tools = tools
        logging.info("vo_box_runout_continue: print start asks for a slot"
                     " for %s", ", ".join("T%d" % (t,) for t in tools))
        self._ask(gcmd, tools[0] if tools else None)

    def cmd__VO_ASK_TOOL_SLOT(self, gcmd):
        tool = self.tool_without_slot()
        # A tool change asks before it pauses the print.
        self._ask(gcmd, self.tool() if tool is None else tool)

    def _ask(self, gcmd, tool):
        if tool is None:
            return
        kind = self._file_filament(tool)[0]
        gcmd.respond_info(
            "T%d%s has no QIDI Box slot on this printer, so the print is"
            " paused. Choose the slot to print it from in Valve Oil UI or on"
            " the printer's screen, or send VO_RUNOUT_CONTINUE SLOT=<n>,"
            " where 1A is 0 and 1D is 3."
            % (tool, " (%s)" % (kind,) if kind else ""))

    def _start_slot(self, gcmd, tool, number):
        """Print start's tool TOOL prints from Box slot NUMBER. The print
        start goes on once every tool it asked about has a slot."""
        self._save("value_t%d" % (tool,), "slot%d" % (number,))
        logging.info("vo_box_runout_continue: T%d prints from slot%d", tool,
                     number)
        gcmd.respond_info("T%d prints from %s." % (tool, slot_label(number)))
        following = self._start_tool()
        if following is not None:
            self._ask(gcmd, following)
            return
        self.gcode.run_script_from_command("RESUME")

    def cmd__VO_RUNOUT_AUTO_CONTINUE(self, gcmd):
        if gcmd.get_int("PAUSE_ID", -1) != self.pause_id:
            return
        due, self.auto_due = self.auto_due, None
        if (due != (self.tool(), self.runout_slot("box"))
                or self.continuing is not None or not self.auto_enabled()
                or self.runout_source() != "box"):
            return
        tool = self.tool()
        if tool is None:
            self._auto_stopped(gcmd, "QIDI hasn't recorded which tool is"
                               " printing.")
            return
        self._auto_pick(gcmd, tool, "ran out")

    def cmd__VO_BOX_TANGLE_PAUSE(self, gcmd):
        if gcmd.get_int("PAUSE_ID", -1) != self.pause_id \
                or self.cause != "tangled" or not self._paused():
            return
        tool, slot = self.tangled_tool, self.ran_slot
        label = slot_label(slot)
        self._save_tangled(self.tangled() | {slot})
        logging.info("vo_box_runout_continue: %s marked Tangled", label)
        gcmd.respond_info("The Box couldn't feed %s, so the print paused and"
                          " %s is marked Tangled." % (label, label))
        if (tool != self.tool() or self.tool_slot(tool) != slot
                or self.continuing is not None or not self.auto_enabled()):
            return
        self._auto_pick(gcmd, tool, "is tangled")

    def _auto_pick(self, gcmd, tool, what):
        ran_slot = self.tool_slot(tool)
        ran_label = slot_label(ran_slot)
        number, rest, reason = self.pick(ran_slot, tool, self._now())
        if number is None:
            self._auto_stopped(gcmd, reason)
            return
        if rest is not None:
            gcmd.respond_info("%s %s. Continuing from backup %s."
                              % (ran_label, what, slot_label(number)))
        else:
            gcmd.respond_info("%s %s. Continuing from %s automatically."
                              % (ran_label, what, slot_label(number)))
        self._continue_slot(gcmd, "box", tool, number)

    def _auto_stopped(self, gcmd, reason):
        self.error = ("The print didn't continue automatically, so it's"
                      " paused. " + reason)
        logging.info("vo_box_runout_continue: %s", self.error)
        gcmd.respond_info(self.error)

    def _refuse_while_loading(self, gcmd):
        flows = self.printer.lookup_object("vo_box_flow_recovery", None)
        if hasattr(flows, "refuse_while_loading"):
            flows.refuse_while_loading(gcmd)

    def cmd_RESUME_PRINT(self, gcmd):
        self._refuse_while_loading(gcmd)
        if self._start_retry_pending():
            # Print start stopped at a failed Box load. Carrying on from here
            # would print without its purge, leveling, and mesh, and leave
            # the retry to rerun them over the part at a later pause. RESUME
            # runs the retry; VO's RESUME never sends RESUME_PRINT then. The
            # same goes for a start paused for its Z offset.
            logging.info("vo_box_runout_continue: RESUME_PRINT while print"
                         " start is paused; running RESUME")
            self.gcode.run_script_from_command("RESUME")
            return None
        if self.tool_without_slot() is not None:
            # The file's tool never loaded, so going on would print it with
            # the last tool's filament.
            self.gcode.run_script_from_command("_VO_ASK_TOOL_SLOT")
            return None
        # TRY_RESUME_PRINT loads first, then calls this macro to return to
        # the part. Checking after RESUME returns would be too late.
        number = self.continuing
        if number is not None and number != EXTERNAL_SLOT:
            loaded = self._status("box_extras", self._now()).get("loaded_slot")
            present = self._toolhead_filament()
            logging.info("vo_box_runout_continue: expected slot%d, loaded %s,"
                         " toolhead filament %s", number, loaded, present)
            if (_slot_number(loaded) != number or not present
                    or self.tool() != self.load_tool or not self._paused()
                    or self.tool_slot(self.load_tool) != number
                    or self.printer.is_shutdown()):
                raise gcmd.error("Couldn't confirm filament from %s at the"
                                 " toolhead." % slot_label(number))
        tool = self.tool()
        slot = None if tool is None else self.tool_slot(tool)
        result = self.resume_print(gcmd)
        tangled = self.tangled()
        if slot in tangled and not self._paused():
            # The operator freed its filament and resumed from it.
            tangled.discard(slot)
            self._save_tangled(tangled)
            logging.info("vo_box_runout_continue: the print resumed from %s,"
                         " so it's no longer Tangled", slot_label(slot))
        return result

    def _start_retry_pending(self):
        resume = self.printer.lookup_object("gcode_macro RESUME", None)
        return (self._paused() and not getattr(resume, "in_script", False)
                and any(self._pending(name) for name in START_PAUSES))

    def cmd_VO_BOX_TANGLE_CLEAR(self, gcmd):
        number = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT - 1)
        tangled = self.tangled()
        if number not in tangled:
            gcmd.respond_info("%s isn't marked Tangled." % slot_label(number))
            return
        tangled.discard(number)
        self._save_tangled(tangled)
        logging.info("vo_box_runout_continue: %s cleared of Tangled",
                     slot_label(number))
        gcmd.respond_info("%s is no longer marked Tangled." % slot_label(number))

    def cmd_LOAD_FILAMENT_CONTROL(self, gcmd):
        number = gcmd.get_int("SLOT", None)
        box_slot = number is not None and 0 <= number < EXTERNAL_SLOT
        if box_slot and number in self.tangled():
            raise gcmd.error("%s is marked Tangled. Free its filament and"
                             " clear Tangled before loading it."
                             % slot_label(number))
        tool = self.tool()
        # While print start asks, the saved tool is still an earlier print's.
        follow = (box_slot and tool is not None and self.continuing is None
                  and self._start_tool() is None
                  and self._paused() and self._status(
                      "print_stats", self._now()).get("state") == "paused")
        result = self.load_filament(gcmd)
        if follow:
            self._follow_load(gcmd, tool, number)
        return result

    def _follow_load(self, gcmd, tool, number):
        """After a Box load during a paused print, the running tool prints
        from the slot it loaded, so QIDI's resume doesn't swap it back."""
        loaded = _slot_number(self._status(
            "box_extras", self._now()).get("loaded_slot"))
        old = self.tool_slot(tool)
        if (loaded != number or old == number or not self._toolhead_filament()
                or not self._paused() or self.tool() != tool):
            return
        order = self.order_for(tool, old, self.orders())
        self._save("value_t%d" % (tool,), "slot%d" % (number,))
        if order is not None:
            # As a pick after a runout: the order carries on after the slot,
            # or ends at an unlisted one.
            rest = order[order.index(number) + 1:] if number in order else []
            self.remaining[tool] = (number, rest)
        logging.info("vo_box_runout_continue: T%d now uses slot%d, loaded"
                     " during the pause (was slot%d)", tool, number, old)
        gcmd.respond_info("T%d prints from %s for the rest of the print."
                          % (tool, slot_label(number)))

    def _continue_slot(self, gcmd, source, tool, number):
        label = slot_label(number)
        variables = self.variables()
        previous = variables.get("value_t%d" % (tool,))
        target = "slot%d" % (number,)
        box_was_off = _text(variables.get("enable_box", 0)) != "1"
        # A tool with no slot had no spool to back up.
        order = None if self.tool_without_slot() is not None \
            else self.order_for(tool, self.tool_slot(tool), self.orders())
        self.error = ""
        self.qidi_errors = []
        self.auto_due = None
        self.continuing = number
        self.load_tool = tool
        logging.info("vo_box_runout_continue: T%d continues from %s (was %r,"
                     " source %s)", tool, target, previous, source)
        gcmd.respond_info("Continuing the print from %s." % (label,))
        loaded = _slot_number(variables.get("last_load_slot"))
        if self.cause == "tangled" and loaded != number and (
                self._toolhead_filament() or self._hub_filament()):
            self._unload_tangled(gcmd, tool)
        failure = None
        try:
            if self.resume_print is None:
                raise gcmd.error("RESUME_PRINT is unavailable.")
            if previous != target:
                self._save("value_t%d" % (tool,), target)
            if box_was_off:
                self._box_on_for_runout()
            self.gcode.run_script_from_command("RESUME")
        except self.printer.command_error as e:
            failure = str(e)
        finally:
            self.continuing = self.load_tool = None
        if not self._paused():
            # Resumed from the new slot, even if something after it failed.
            if order is not None:
                # The order goes on after the slot, or ends at an unlisted
                # one, so the next runout pauses.
                rest = order[order.index(number) + 1:] if number in order \
                    else []
                self.remaining[tool] = (number, rest)
            if failure is not None:
                raise gcmd.error(failure)
            return
        # QIDI's resume says only "Printer resume failed" when a load fails;
        # its error codes say why.
        reasons = [failure] if failure else []
        reasons += [m for m in self.qidi_errors if m not in reasons]
        if not self.printer.is_shutdown():
            try:
                if previous != target:
                    if previous is None:
                        previous = "slot%d" % (tool,)
                    self._save("value_t%d" % (tool,), previous)
                if box_was_off:
                    self._box_back_off()
            except self.printer.command_error:
                logging.exception("vo_box_runout_continue: restoring T%d's"
                                  " slot or Use QIDI Box failed", tool)
        self.error = "%s didn't load, so the print is still paused." % (label,)
        if reasons:
            self.error += " " + "; ".join(reasons)
        logging.info("vo_box_runout_continue: %s", self.error)
        raise gcmd.error("VO_RUNOUT_CONTINUE: " + self.error)

    def _unload_tangled(self, gcmd, tool):
        """Unload the tangled slot before another loads, and stop, with the
        print still paused, unless the toolhead and hub then read clear."""
        slot = _slot_number(self.variables().get("last_load_slot"))
        if slot is None or slot >= self.box_count() * 4:
            slot = self.tool_slot(tool)
        label = slot_label(slot)
        failure = None
        try:
            self.gcode.run_script_from_command(
                "UNLOAD_FILAMENT_CONTROL SLOT=%d" % (slot,))
        except self.printer.command_error as e:
            failure = str(e)
        toolhead, hub = self._toolhead_filament(), self._hub_filament()
        logging.info("vo_box_runout_continue: unloaded tangled %s: toolhead"
                     " filament %s, hub filament %s, error %s", label,
                     toolhead, hub, failure)
        if failure is None and toolhead is False and hub is False:
            return
        reasons = [failure] if failure else []
        reasons += [m for m in self.qidi_errors if m not in reasons]
        for name, present in (("toolhead", toolhead), ("Box hub", hub)):
            if present is None:
                reasons.append("The %s sensor can't be read." % (name,))
            elif present:
                reasons.append("The %s sensor still sees filament." % (name,))
        self.continuing = self.load_tool = None
        self.error = "%s didn't unload, so the print is still paused. %s" % (
            label, " ".join(r.rstrip(".") + "." for r in reasons))
        logging.info("vo_box_runout_continue: %s", self.error)
        raise gcmd.error("VO_RUNOUT_CONTINUE: " + self.error)

    def _continue_external(self, gcmd):
        if self._toolhead_filament():
            raise gcmd.error("VO_RUNOUT_CONTINUE: the toolhead sensor still"
                             " sees filament. Unload it first.")
        if self._hub_filament():
            raise gcmd.error("VO_RUNOUT_CONTINUE: filament is still at the"
                             " Box hub. Unload it first.")
        variables = self.variables()
        box_was_on = _text(variables.get("enable_box", 0)) == "1"
        self.error = ""
        self.qidi_errors = []
        logging.info("vo_box_runout_continue: continuing from the external"
                     " spool after a Box slot runout")
        gcmd.respond_info("Continuing the print from the external spool."
                          " Push its filament into the toolhead when the"
                          " nozzle is hot.")
        try:
            self.gcode.run_script_from_command(
                "SAVE_VARIABLE VARIABLE=last_load_slot VALUE='\"slot16\"'")
            if box_was_on:
                self._box_off_for_external()
            self.gcode.run_script_from_command(
                "LOAD_FILAMENT_CONTROL SLOT=%d" % (EXTERNAL_SLOT,))
        except self.printer.command_error as e:
            if box_was_on and not self.printer.is_shutdown():
                self._box_back_on()
            self.error = ("The external spool's load didn't start, so the"
                          " print is still paused. %s" % (e,))
            raise gcmd.error("VO_RUNOUT_CONTINUE: " + self.error)
        self.auto_due = None
        self.continuing = EXTERNAL_SLOT
        self.external_load = {"box_was_on": box_was_on}
        if self.timer is None:
            self.timer = self.reactor.register_timer(self._watch_load)
        self.reactor.update_timer(self.timer, self._now() + WATCH_TIME)

    def _watch_load(self, eventtime):
        load = self.external_load
        if load is None or self.printer.is_shutdown():
            return self.reactor.NEVER
        if not self._paused():
            # Resumed some other way.
            self._load_done()
            return self.reactor.NEVER
        task = self._status("multi_color_controller", eventtime).get("task")
        running = hasattr(task, "get") and bool(
            task.get("current_step") or task.get("current_queue")
            or task.get("is_paused"))
        if running:
            return eventtime + WATCH_TIME
        if self._toolhead_filament():
            # vo-actor: the external spool's load; resumes only while still
            # paused, with QIDI's load task done and filament at the toolhead.
            self.reactor.register_callback(self._resume)
            return self.reactor.NEVER
        self._load_done()
        if load["box_was_on"]:
            # vo-actor: the external spool's failed load while paused; only
            # saves Use QIDI Box back on.
            self.reactor.register_callback(self._box_back_on)
        self.error = ("The external spool didn't load, so the print is still"
                      " paused.")
        logging.info("vo_box_runout_continue: %s", self.error)
        return self.reactor.NEVER

    def _load_done(self):
        self.external_load = None
        self.continuing = None

    def _resume(self, eventtime):
        try:
            self.gcode.run_script("RESUME")
        except Exception as e:
            logging.exception("vo_box_runout_continue: RESUME failed")
            self.error = ("The external spool loaded, but the print didn't"
                          " resume. %s" % (e,))
        finally:
            self._load_done()
        if self._paused() and not self.error:
            self.error = ("The external spool loaded, but the print didn't"
                          " resume.")

    # ---------------------------------------------------- Use QIDI Box
    def _box_on_for_runout(self):
        """Use QIDI Box on for the rest of the print. When the print start
        turned it off for the external spool, the print end turns it back on
        anyway; otherwise vo_box_on_for_runout turns it off then."""
        variables = self.variables()
        self._save_base("enable_box", 1)
        if _text(variables.get(BOX_OFF_FOR_EXTERNAL, 0)) != "1":
            self._save_base(BOX_ON_FOR_RUNOUT, 1)

    def _box_back_off(self):
        self._save_base("enable_box", 0)
        if _text(self.variables().get(BOX_ON_FOR_RUNOUT, 0)) == "1":
            self._save_base(BOX_ON_FOR_RUNOUT, 0)

    def _box_off_for_external(self):
        self._save_base("enable_box", 0)
        self._save_base(BOX_OFF_FOR_EXTERNAL, 1)

    def _box_back_on(self, eventtime=None):
        """Use QIDI Box back on after the external spool's load didn't start
        (inside the command) or didn't finish (from a callback)."""
        script = ("_VO_SAVE_VARIABLE_BASE VARIABLE=enable_box VALUE=1\n"
                  "_VO_SAVE_VARIABLE_BASE VARIABLE=%s VALUE=0"
                  % (BOX_OFF_FOR_EXTERNAL,))
        try:
            if eventtime is None:
                self.gcode.run_script_from_command(script)
            else:
                self.gcode.run_script(script)
        except Exception:
            logging.exception("vo_box_runout_continue: turning Use QIDI Box"
                              " back on failed")

    def _save(self, name, value):
        self.gcode.run_script_from_command(
            "SAVE_VARIABLE VARIABLE=%s VALUE='\"%s\"'" % (name, value))

    def _save_base(self, name, value):
        # Valve Oil's SAVE_VARIABLE treats a client's enable_box as replacing
        # the print start's choice; this is part of that choice.
        self.gcode.run_script_from_command(
            "_VO_SAVE_VARIABLE_BASE VARIABLE=%s VALUE=%d" % (name, value))


def load_config(config):
    return BoxRunoutContinue(config)
