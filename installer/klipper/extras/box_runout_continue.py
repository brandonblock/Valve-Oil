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
# every loaded slot is offered. The slot QIDI's reload would pick (same
# filament, color, and vendor) comes first, and after a Box slot runout the
# external spool last. The status reports the list, so Valve Oil UI and the
# VO screen show the same choices, and any other slot is refused. The
# temperatures stay the print's.
#
# Use QIDI Box goes back when the print ends: vo_box_off_for_external_tool
# turns it back on, as for the print start's choice, and
# vo_box_on_for_runout turns it back off.
#
# A paused print continues only from a runout. While a continue runs,
# `continuing` names its slot.

import logging
import os
import re

BOX_RUNOUTS = ("box_filament_exhausted", "auto_reloading_failed")
EXTERNAL_RUNOUT = "ext_filament_exhausted"
# Main statuses that end a paused print: a resume, a cancel, or another
# print. Not "ready", which QIDI sets after any command error, such as a
# load that failed while the print stays paused.
PAUSE_ENDS = ("printing", "print_start", "cancelling", "print_completing")
EXTERNAL_SLOT = 16
SENSOR = "filament_switch_sensor filament_switch_sensor"
FILAMENT_LIST = "officiall_filas_list.cfg"
BOX_ON_FOR_RUNOUT = "vo_box_on_for_runout"
BOX_OFF_FOR_EXTERNAL = "vo_box_off_for_external_tool"
WATCH_TIME = 1.0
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
        self.continuing = None
        self.error = ""
        self.qidi_errors = []
        # The external spool's load, while it waits to resume the print.
        self.external_load = None
        self.timer = None
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats_manager:sub_stats_changed", self._sub_status)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        self.gcode.register_command(
            "VO_RUNOUT_CONTINUE", self.cmd_VO_RUNOUT_CONTINUE,
            desc="Continue a print paused by a runout from Box slot SLOT=<n>,"
                 " or the external spool with SLOT=16")

    def _ready(self):
        lookup = self.printer.lookup_object
        self.pause_resume = lookup("pause_resume", None)
        self.print_stats = lookup("print_stats", None)
        self.status_manager = lookup("print_stats_manager", None)
        self.save_vars = lookup("save_variables", None)
        self.gcode.register_output_handler(self._output)

    # ----------------------------------------------------------- tracking
    def _sub_status(self, old, new):
        if new in BOX_RUNOUTS:
            self.runout_seen = "box"
        elif new == EXTERNAL_RUNOUT:
            self.runout_seen = "external"

    def _main_status(self, old, new):
        if new in PAUSE_ENDS:
            self.runout_seen = None

    def _output(self, msg):
        if self.continuing is not None and msg.startswith("!!"):
            self.qidi_errors.append(msg[2:].strip())

    # -------------------------------------------------------------- state
    def variables(self):
        return getattr(self.save_vars, "allVariables", None) or {}

    def _now(self):
        return self.reactor.monotonic()

    def _paused(self):
        return bool(getattr(self.pause_resume, "is_paused", False))

    def _status(self, name, eventtime):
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

    def runout_slot(self, source):
        if source == "external":
            return EXTERNAL_SLOT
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
        extra = self._status("multi_color_controller", eventtime).get("extra")
        return (self._status("box_extras", eventtime).get("boxes"),
                extra.get("filament_info") if hasattr(extra, "get") else None)

    def filament(self, number, eventtime, resolved=None):
        """(type, filament, vendor, color) QIDI has for a slot, each "" when
        unknown: the resolved filament of 01.01.07.01 on, else the IDs saved
        by earlier firmware through QIDI's filament list."""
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
        """(slots offered in order, the one QIDI's reload would pick or None,
        the family that ran out)."""
        resolved = self._resolved(eventtime)
        ran_slot = self.runout_slot(source)
        ran_out = ("", "", "", "") if ran_slot is None \
            else self.filament(ran_slot, eventtime, resolved)
        wanted = family(ran_out[0])
        offered, suggested = [], None
        for number in range(self.box_count() * 4):
            if not self.inlet_filament(number):
                continue
            filament = self.filament(number, eventtime, resolved)
            if wanted and family(filament[0]) != wanted:
                continue
            offered.append(number)
            same = ran_out[1] and ran_out[3] and filament[1:] == ran_out[1:]
            if suggested is None and same and number != ran_slot:
                suggested = number
        if suggested is not None:
            offered.remove(suggested)
            offered.insert(0, suggested)
        if source == "box":
            offered.append(EXTERNAL_SLOT)
        return offered, suggested, wanted

    def get_status(self, eventtime):
        source = self.runout_source()
        if source is None and self.continuing is None:
            self.error = ""
        tool = self.tool() if source else None
        slot = self.runout_slot(source) if source else None
        choices, suggested, wanted = (self.choices(source, eventtime)
                                      if source else ([], None, ""))
        return {
            "runout": source is not None,
            "source": source or "",
            "tool": -1 if tool is None else tool,
            "runout_slot": -1 if slot is None else slot,
            "family": wanted,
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
        source = self.runout_source()
        if source is None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: the print isn't paused"
                             " for a spool that ran out.")
        eventtime = self._now()
        label = slot_label(number)
        if number == EXTERNAL_SLOT:
            if source != "box":
                raise gcmd.error("VO_RUNOUT_CONTINUE: the external spool ran"
                                 " out. Load it and resume, or choose a Box"
                                 " slot.")
            self._continue_external(gcmd)
            return
        if number >= self.box_count() * 4:
            raise gcmd.error("VO_RUNOUT_CONTINUE: slot %d isn't on a"
                             " connected Box." % (number,))
        if not self.inlet_filament(number):
            raise gcmd.error("VO_RUNOUT_CONTINUE: %s has no filament at its"
                             " inlet. Load a spool into it first." % (label,))
        choices, _, wanted = self.choices(source, eventtime)
        if number not in choices:
            kind = self.filament(number, eventtime)[0]
            raise gcmd.error(
                "VO_RUNOUT_CONTINUE: %s holds %s, not %s like the filament"
                " that ran out." % (label, kind or "a filament with no type",
                                    wanted))
        tool = self.tool()
        if tool is None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: QIDI hasn't recorded which"
                             " tool is printing, so the print can't continue"
                             " from another slot.")
        self._continue_slot(gcmd, source, tool, number)

    def _continue_slot(self, gcmd, source, tool, number):
        label = slot_label(number)
        variables = self.variables()
        previous = variables.get("value_t%d" % (tool,))
        target = "slot%d" % (number,)
        box_was_off = _text(variables.get("enable_box", 0)) != "1"
        self.error = ""
        self.qidi_errors = []
        self.continuing = number
        logging.info("vo_box_runout_continue: T%d continues from %s (was %r)"
                     " after a %s runout", tool, target, previous, source)
        gcmd.respond_info("Continuing the print from %s." % (label,))
        failure = None
        try:
            if previous != target:
                self._save("value_t%d" % (tool,), target)
            if box_was_off:
                self._box_on_for_runout()
            self.gcode.run_script_from_command("RESUME")
        except self.printer.command_error as e:
            failure = str(e)
        finally:
            self.continuing = None
        if not self._paused():
            # Resumed from the new slot, even if something after it failed.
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
            self.reactor.register_callback(self._resume)
            return self.reactor.NEVER
        self._load_done()
        if load["box_was_on"]:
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
