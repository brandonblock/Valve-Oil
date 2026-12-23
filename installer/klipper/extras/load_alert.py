# The external spool load alert for Valve Oil.
#
# QIDI's external spool load heats the nozzle, then waits in its EXT_BITE or
# EXT_LOAD step, retrying every few seconds, until someone pushes filament
# into the toolhead. Nothing told them it was ready.
#
# While that step runs and the toolhead sensor sees no filament, this module
# plays a tune's call on the beeper: when the wait starts, FIRST_REMINDER
# seconds later, then every REMINDER seconds until REMIND_FOR seconds have
# passed. The RGB light breathes amber for the whole wait. When the sensor
# sees filament, the tune's answer plays and the light shows green for
# GREEN_HOLD seconds, then goes back to what VO_LIGHT_EFFECT last set. A wait
# that ends without filament (Stop, or an error) ends quietly.
#
# Notes play through vo_beeper, which keeps them in order with SET_PIN and
# M300 and at least 100 ms apart, so every note and gap is at least MIN_GAP.
# A beeper that can't change pitch plays the tune's rhythm. They are sent
# HORIZON seconds ahead at most, so a call stops soon after the sensor sees
# filament. Nothing here moves a motor or waits on the toolhead.
#
# A print that pauses without the operator asking gets the same alert: the
# call when the pause settles, FIRST_REMINDER seconds later, then every
# REMINDER seconds until REMIND_FOR seconds have passed, with the light
# breathing amber. The pause settles once Klipper's G-code lock has been free
# for PAUSE_SETTLE seconds, so a pause QIDI's automatic reload or Box
# recovery resumes from by itself, inside the command that paused, gets no
# call. It ends quietly when the print resumes or is cancelled. A load wait
# during the pause, the operator loading the external spool, takes over, and
# the pause plays nothing more. The pause's reason is read as it settles and
# reported in `pause` until the print resumes or is cancelled; the UIs word
# it.
#
# The operator's own pause stays quiet: one from Klipper's pause_resume/pause
# endpoint (Moonraker's Pause, from Valve Oil UI, the VO screen, Fluidd, or
# QIDI's app), or from a console script that is only PAUSE, M601, or M25.
# Any other PAUSE alerts, also one inside a macro the operator ran.
#
# Saved variables:
#   vo_load_alert_tune   a TUNES name (default fanfare), or off
#   vo_load_alert_light  1 (default) uses the RGB light, 0 doesn't
#
# During quiet hours that keep the lights off (vo_quiet_hours), the alert
# leaves the RGB light alone, and a silenced beeper plays no tune.
#
# VO_LOAD_ALERT_TEST [TUNE=] [PART=call|answer|both] plays a tune.

import logging
import time

TUNE_VARIABLE = "vo_load_alert_tune"
LIGHT_VARIABLE = "vo_load_alert_light"
DEFAULT_TUNE = "fanfare"
OFF = "off"
PARTS = ("call", "answer", "both")

# Notes, in Hz.
G4, A4, B4 = 392, 440, 494
C5, D5, E5, F5, G5, A5, B5 = 523, 587, 659, 698, 784, 880, 988
C6 = 1047

# Each tune's call and answer, as (start, length, pitch) with times in ms.
# Every note and every gap is at least 100 ms.
TUNES = {
    # A bugle call up to a held note, answered by a flourish.
    "fanfare": {
        "call": ((0, 120, G4), (220, 120, C5), (440, 120, E5),
                 (660, 300, G5), (1060, 120, E5), (1280, 500, G5)),
        "answer": ((0, 120, C5), (220, 120, E5), (440, 120, G5),
                   (660, 450, C6)),
    },
    # A three-note doorbell, twice, answered by three rising notes.
    "chime": {
        "call": ((0, 300, G5), (400, 300, E5), (800, 600, C5),
                 (1700, 300, G5), (2100, 300, E5), (2500, 600, C5)),
        "answer": ((0, 150, C5), (250, 150, E5), (500, 400, G5)),
    },
    # A cuckoo clock calling three times, answered by the cuckoo turned
    # around.
    "cuckoo": {
        "call": ((0, 250, E5), (350, 400, C5), (1100, 250, E5),
                 (1450, 400, C5), (2200, 250, E5), (2550, 400, C5)),
        "answer": ((0, 250, C5), (350, 400, E5)),
    },
    # Three rising arpeggios to a high note, answered by a level-up.
    "arcade": {
        "call": ((0, 100, C5), (200, 100, E5), (400, 100, G5),
                 (700, 100, D5), (900, 100, F5), (1100, 100, A5),
                 (1400, 100, E5), (1600, 100, G5), (1800, 100, B5),
                 (2100, 400, C6)),
        "answer": ((0, 100, G5), (200, 100, C6), (400, 100, G5),
                   (600, 300, C6)),
    },
    # Chirps up and down, answered by a beep-boop.
    "robot": {
        "call": ((0, 100, A5), (200, 100, E5), (400, 100, C6),
                 (600, 100, G4), (800, 100, D5), (1000, 100, A4),
                 (1200, 300, E5)),
        "answer": ((0, 100, C5), (200, 300, G5)),
    },
    # Three bars of oom-pah-pah, answered by notes falling home.
    "waltz": {
        "call": ((0, 150, C5), (300, 150, E5), (600, 150, E5),
                 (900, 150, B4), (1200, 150, F5), (1500, 150, F5),
                 (1800, 150, C5), (2100, 150, E5), (2400, 300, G5)),
        "answer": ((0, 150, G5), (300, 150, E5), (600, 450, C5)),
    },
}

WAIT_STEPS = ("EXT_BITE", "EXT_LOAD")
SENSOR = "filament_switch_sensor filament_switch_sensor"
BEEPER = "vo_beeper"
IDLE_CHECK = 1.0
WAIT_CHECK = 0.2
PLAY_CHECK = 0.1
# How long the wait must last before it counts, so filament pushed in as the
# nozzle finishes heating gets no call.
SETTLE = 1.0
FIRST_REMINDER = 20.
REMINDER = 45.
REMIND_FOR = 300.
# Beeper changes are scheduled at least LEAD seconds ahead, and no more than
# HORIZON seconds ahead.
LEAD = 0.25
HORIZON = 0.5
MIN_GAP = 0.1
# Between a call and an answer, or a test's call and its answer.
ANSWER_GAP = 0.3
TEST_GAP = 0.9
GREEN_HOLD = 2.0
WAIT_LIGHT = ("NEOPIXEL_ENABLE ENABLE=0\n"
              "NEOPIXEL_MODE M=2 RED=255 GREEN=140 BLUE=0 DIR=1 PERIOD=3000"
              " TICK=20")
DONE_LIGHT = ("NEOPIXEL_ENABLE ENABLE=0\n"
              "NEOPIXEL_MODE M=1 RED=0 GREEN=255 BLUE=0")
RESTORE_LIGHT = "VO_LIGHT_EFFECT"
# How long Klipper's G-code lock must be free before a pause counts.
PAUSE_SETTLE = 1.0
# Console scripts that are the operator's own pause.
OPERATOR_SCRIPTS = ("PAUSE", "M601", "M25")
OPERATOR_ENDPOINTS = ("pause_resume/pause",)
PRINT_STATES = ("printing", "paused")
SPOOL_CHOICE = "gcode_macro _VO_START_SPOOL_CHOICE"
LOAD_RETRY = "gcode_macro _VO_START_LOAD_RETRY"
RETRY_COMMAND = "_VO_START_LOAD_RETRY"
UNMEASURED = "gcode_macro _VO_START_UNMEASURED"
STEP_LOSS = "vo_step_loss_monitor"
STEP_LOSS_ACTIONS = ("pause", "recover")
# QIDI's sub statuses that say why a print paused.
SUB_STATUS_REASONS = {
    "ext_filament_exhausted": "external_runout",
    "box_filament_exhausted": "box_runout",
    "auto_reloading_failed": "reload_failed",
}
LIGHT_COMMANDS = ("NEOPIXEL_ENABLE", "NEOPIXEL_MODE", "VO_LIGHT_EFFECT")
TRUE_WORDS = ("1", "true", "yes", "on", "enable", "enabled")


def tune_events(tune, part, start=0.):
    """The beeper's (time, pitch) changes for a tune's part, from start, with
    0 for off."""
    events = []
    for on_ms, length_ms, hz in TUNES[tune][part]:
        on = start + on_ms / 1000.
        events.append([on, hz])
        events.append([on + length_ms / 1000., 0])
    return events


def part_length(tune, part):
    return max(on + length for on, length, _ in TUNES[tune][part]) / 1000.


class LoadAlert:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.beeper = None
        self.has_light = False
        self.timer = None
        self.watching = False
        # Beeper changes not yet sent, as [print time, pitch].
        self.queue = []
        self.pin_on = False
        self.last_sent = 0.
        self.wait_seen = None
        self.episode = None
        self.last_answer = None
        self.light_lit = False
        self.restore_at = None
        self.pause_resume = None
        self.vendor_pause = None
        # Nonzero while the operator's own pause request runs.
        self.operator = 0
        self.pause_wait = None
        self.retry = None
        # PAUSE commands so far, also ones sent while paused. Print start
        # compares it across the Box load, whose failure only sends PAUSE.
        self.pauses = 0
        self.gcode.register_command("VO_LOAD_ALERT_TEST",
                                    self.cmd_VO_LOAD_ALERT_TEST,
                                    desc=self.cmd_VO_LOAD_ALERT_TEST_help)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler("virtual_sdcard:reset_file",
                                            self._forget_retry)

    def _pending(self, name):
        macro = self.printer.lookup_object(name, None)
        return _truthy(getattr(macro, "variables", {}).get("pending"))

    def _forget_retry(self):
        # The print it belongs to is gone. A later print's resume would home
        # and probe over its part.
        for name in (LOAD_RETRY, UNMEASURED):
            macro = self.printer.lookup_object(name, None)
            if macro is not None:
                macro.variables = dict(macro.variables, pending=0)

    def _ready(self):
        beeper = self.printer.lookup_object(BEEPER, None)
        if beeper is not None and beeper.ready():
            self.beeper = beeper
        handlers = getattr(self.gcode, "ready_gcode_handlers", None) or \
            getattr(self.gcode, "base_gcode_handlers", {})
        self.has_light = all(cmd in handlers for cmd in LIGHT_COMMANDS)
        if self.printer.lookup_object("multi_color_controller", None) is None \
                or self.printer.lookup_object(SENSOR, None) is None:
            logging.info("vo_load_alert: inactive: no QIDI multi-color "
                         "controller or toolhead filament sensor")
        else:
            self.watching = True
            self._wake()
            logging.info("vo_load_alert: active, beeper %s, light %s",
                         "found" if self.beeper else "missing",
                         "found" if self.has_light else "missing")
        self._wrap_pause()
        self._wrap_retry()

    def _wrap_pause(self):
        self.pause_resume = self.printer.lookup_object("pause_resume", None)
        # QIDI's PAUSE macro takes the PAUSE name at klippy:connect, and
        # vo_pause_timeout wraps it at klippy:ready, before or after this.
        pause = self.gcode.register_command("PAUSE", None)
        if self.pause_resume is None or pause is None:
            if pause is not None:
                self.gcode.register_command("PAUSE", pause)
            logging.info("vo_load_alert: no PAUSE; pauses don't alert")
            return
        self.vendor_pause = pause
        self.gcode.register_command(
            "PAUSE", self.cmd_PAUSE,
            desc=getattr(self.gcode, "gcode_help", {}).get("PAUSE"))
        webhooks = self.printer.lookup_object("webhooks", None)
        endpoints = getattr(webhooks, "_endpoints", None)
        if not isinstance(endpoints, dict):
            logging.info("vo_load_alert: Klipper's endpoints not found; the"
                         " operator's pause alerts too")
            return
        for path in OPERATOR_ENDPOINTS:
            if path in endpoints:
                endpoints[path] = self._operator_endpoint(endpoints[path])
        if "gcode/script" in endpoints:
            endpoints["gcode/script"] = self._operator_script(
                endpoints["gcode/script"])

    def _wrap_retry(self):
        # The retry runs from RESUME, not the print file, so a print error's
        # cancel doesn't turn the nozzle off when it raises. Its prep heats it.
        retry = self.gcode.register_command(RETRY_COMMAND, None)
        if retry is None:
            return
        self.retry = retry
        self.gcode.register_command(
            RETRY_COMMAND, self.cmd_retry,
            desc=getattr(self.gcode, "gcode_help", {}).get(RETRY_COMMAND))

    def cmd_retry(self, gcmd):
        try:
            return self.retry(gcmd)
        except Exception:
            if not self.printer.is_shutdown():
                try:
                    self.gcode.run_script_from_command("M104 S0")
                except Exception:
                    logging.exception("vo_load_alert: nozzle off failed")
                gcmd.respond_info("Print start stopped with an error, so the"
                                  " nozzle is off. Resume to try again, or"
                                  " cancel the print.")
            raise

    def _operator_endpoint(self, handler):
        def handle(web_request):
            self.operator += 1
            try:
                return handler(web_request)
            finally:
                self.operator -= 1
        return handle

    def _operator_script(self, handler):
        operator = self._operator_endpoint(handler)

        def handle(web_request):
            try:
                script = web_request.get_str("script")
            except Exception:
                script = None
            if isinstance(script, str) \
                    and script.strip().upper() in OPERATOR_SCRIPTS:
                return operator(web_request)
            return handler(web_request)
        return handle

    # -------------------------------------------------------------- settings
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None),
                       "allVariables", None) or {}

    def _tune(self):
        tune = str(self._variables().get(TUNE_VARIABLE, DEFAULT_TUNE)
                   ).strip().lower()
        return tune if tune in TUNES else None

    def _light_on(self):
        quiet = self.printer.lookup_object("vo_quiet_hours", None)
        if quiet is not None and quiet.lights_dark():
            return False
        raw = self._variables().get(LIGHT_VARIABLE, 1)
        if isinstance(raw, str):
            return raw.strip().lower() in TRUE_WORDS
        try:
            return float(raw) != 0
        except (TypeError, ValueError):
            return True

    # ----------------------------------------------------------------- state
    def _status(self, name, eventtime):
        obj = self.printer.lookup_object(name, None)
        if obj is None or not hasattr(obj, "get_status"):
            return {}
        status = obj.get_status(eventtime)
        return status if hasattr(status, "get") else {}

    def _detected(self, eventtime):
        return self._status(SENSOR, eventtime).get("filament_detected")

    def _paused(self):
        return bool(getattr(self.pause_resume, "is_paused", False))

    def _print_state(self, eventtime):
        return self._status("print_stats", eventtime).get("state")

    def _waiting_step(self, eventtime):
        task = self._status("multi_color_controller", eventtime).get("task")
        return hasattr(task, "get") and task.get("current_step") in WAIT_STEPS

    # ----------------------------------------------------------------- timer
    def _tick(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        try:
            if self.queue:
                self._pump(eventtime)
            if self.watching:
                self._watch(eventtime)
            if self.pause_wait is not None:
                self._watch_pause(eventtime)
            if self.restore_at is not None and eventtime >= self.restore_at:
                self.restore_at = None
                self._light(RESTORE_LIGHT)
                self.light_lit = False
        except Exception:
            logging.exception("vo_load_alert: alert failed")
            self.queue = []
        if self.queue:
            return eventtime + PLAY_CHECK
        if self.episode is not None or self.wait_seen is not None \
                or self.restore_at is not None or self.pause_wait is not None:
            return min(eventtime + WAIT_CHECK, self.restore_at or
                       self.reactor.NEVER)
        return eventtime + IDLE_CHECK if self.watching else self.reactor.NEVER

    def _wake(self):
        if self.timer is None:
            # vo-actor: QIDI's external spool load wait or a pause nobody asked
            # for; plays notes on the beeper only.
            self.timer = self.reactor.register_timer(self._tick,
                                                     self.reactor.NOW)
        else:
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _watch(self, eventtime):
        detected = self._detected(eventtime)
        if self.episode is None:
            if detected is not False or not self._waiting_step(eventtime):
                self.wait_seen = None
                return
            if self.wait_seen is None:
                self.wait_seen = eventtime
                return
            if eventtime - self.wait_seen < SETTLE:
                return
            self._start(eventtime)
            return
        if detected:
            self._finish(eventtime)
            return
        if not self._waiting_step(eventtime):
            self._end(eventtime)
            return
        episode = self.episode
        if eventtime >= episode["next_call"] \
                and eventtime - episode["start"] <= REMIND_FOR:
            if episode["tune"] is not None:
                self._play(episode["tune"], "call", eventtime)
            episode["next_call"] = eventtime + (
                REMINDER if episode["calls"] else FIRST_REMINDER)
            episode["calls"] += 1

    def _start(self, eventtime):
        first_call = eventtime
        # Filament that went in and came back out gets no call straight away.
        if self.last_answer is not None:
            first_call = max(first_call, self.last_answer + FIRST_REMINDER)
        tune = self._tune()
        light = self.has_light and self._light_on()
        self.episode = {"start": eventtime, "next_call": first_call,
                        "calls": 0, "tune": tune, "light": light}
        self.wait_seen = None
        logging.info("vo_load_alert: waiting for filament at the toolhead "
                     "(tune %s, light %s)", tune or OFF,
                     "on" if light else "off")
        if light:
            self.restore_at = None
            self._light(WAIT_LIGHT)
            self.light_lit = True

    def _finish(self, eventtime):
        episode = self.episode
        self.episode = None
        self.last_answer = eventtime
        logging.info("vo_load_alert: filament at the toolhead")
        if episode["tune"] is not None:
            self._cancel()
            self._play(episode["tune"], "answer", eventtime)
        if self.light_lit:
            self._light(DONE_LIGHT)
            self.restore_at = eventtime + GREEN_HOLD

    def _end(self, eventtime):
        self.episode = None
        self._cancel()
        logging.info("vo_load_alert: the wait ended without filament")
        if self.light_lit:
            self.restore_at = None
            self._light(RESTORE_LIGHT)
            self.light_lit = False

    # ----------------------------------------------------------------- pause
    def cmd_PAUSE(self, gcmd):
        self.pauses += 1
        # PAUSE pauses a print that is paused only for its timelapse.
        pauses = self.printer.lookup_object("vo_pause_timeout", None)
        was_paused = self._paused() and not (
            pauses is not None and pauses.print_goes_on())
        operator = self.operator > 0
        step_loss = getattr(self.printer.lookup_object(STEP_LOSS, None),
                            "action", None) in STEP_LOSS_ACTIONS
        try:
            self.vendor_pause(gcmd)
        finally:
            # A load retry can end in a pause of its own, for the Z offset.
            if self._paused() and (not was_paused
                                   or self._pending(UNMEASURED)):
                self._paused_now(operator, step_loss)

    def _paused_now(self, operator, step_loss):
        eventtime = self.reactor.monotonic()
        if operator:
            self.pause_wait = None
            logging.info("vo_load_alert: the operator paused the print")
            return
        if self._print_state(eventtime) not in PRINT_STATES:
            return
        self.pause_wait = {"since": time.time(), "free_since": None,
                           "step_loss": step_loss, "reason": None,
                           "step": "", "start": None, "next_call": None,
                           "calls": 0, "tune": None, "light": False,
                           "taken_over": False}
        self._wake()

    def _watch_pause(self, eventtime):
        wait = self.pause_wait
        if not self._paused() \
                or self._print_state(eventtime) not in PRINT_STATES:
            self._end_pause()
            return
        if wait["reason"] is None:
            if self.gcode.get_mutex().test():
                wait["free_since"] = None
                return
            if wait["free_since"] is None:
                wait["free_since"] = eventtime
                return
            if eventtime - wait["free_since"] < PAUSE_SETTLE:
                return
            self._settle_pause(eventtime)
        if self.episode is not None:
            # A load wait plays its own call and answer.
            wait["taken_over"] = True
        if wait["taken_over"]:
            return
        if eventtime >= wait["next_call"] \
                and eventtime - wait["start"] <= REMIND_FOR:
            if wait["tune"] is not None:
                self._play(wait["tune"], "call", eventtime)
            wait["next_call"] = eventtime + (
                REMINDER if wait["calls"] else FIRST_REMINDER)
            wait["calls"] += 1

    def _settle_pause(self, eventtime):
        wait = self.pause_wait
        wait["reason"], wait["step"] = self._reason(eventtime, wait)
        wait["tune"] = self._tune()
        wait["light"] = self.has_light and self._light_on()
        wait["start"] = wait["next_call"] = eventtime
        logging.info("vo_load_alert: the print paused (%s%s; tune %s,"
                     " light %s)", wait["reason"],
                     " " + wait["step"] if wait["step"] else "",
                     wait["tune"] or OFF, "on" if wait["light"] else "off")
        if wait["light"] and self.episode is None:
            self.restore_at = None
            self._light(WAIT_LIGHT)
            self.light_lit = True

    def _reason(self, eventtime, wait):
        """Why the print paused, and the Box step for box_step."""
        if self._pending(SPOOL_CHOICE):
            return "spool_choice", ""
        if self._pending(UNMEASURED):
            return "z_offset", ""
        runout = self._status("vo_box_runout_continue", eventtime)
        if runout.get("cause") in ("no_slot", "tangled"):
            return runout["cause"], ""
        if self._pending(LOAD_RETRY):
            return "box_step", "BOX_LOAD"
        sub = self._status("print_stats_manager", eventtime).get("sub_status")
        if sub in SUB_STATUS_REASONS:
            return SUB_STATUS_REASONS[sub], ""
        task = self._status("multi_color_controller", eventtime).get("task")
        if hasattr(task, "get") and task.get("is_paused"):
            return "box_step", str(task.get("current_step") or "")
        if wait["step_loss"]:
            return "step_loss", ""
        return "paused_by_print", ""

    def _end_pause(self):
        wait = self.pause_wait
        self.pause_wait = None
        if wait["reason"] is None or wait["taken_over"]:
            return
        logging.info("vo_load_alert: the pause ended")
        self._cancel()
        if self.light_lit and self.episode is None:
            self.restore_at = None
            self._light(RESTORE_LIGHT)
            self.light_lit = False

    # ---------------------------------------------------------------- beeper
    def _play(self, tune, part, eventtime):
        if self.beeper is None:
            return False
        est = self.beeper.print_time(eventtime)
        start = est + LEAD
        if self.queue:
            start = max(start, self.queue[-1][0] + ANSWER_GAP)
        elif self.last_sent:
            start = max(start, self.last_sent + (ANSWER_GAP if part == "answer"
                                                 else MIN_GAP))
        parts = ("call", "answer") if part == "both" else (part,)
        for name in parts:
            self.queue.extend(tune_events(tune, name, start))
            start += part_length(tune, name) + TEST_GAP
        self._pump(eventtime)
        self._wake()
        return True

    def _cancel(self):
        """Drops unsent changes, keeping the one that turns a sounding beeper
        off."""
        if self.pin_on:
            self.queue = [event for event in self.queue if not event[1]][:1]
        else:
            self.queue = []

    def _pump(self, eventtime):
        est = self.beeper.print_time(eventtime)
        # Something held the host up: move what's left later as a whole.
        late = est + LEAD - self.queue[0][0]
        if late > 0.:
            for event in self.queue:
                event[0] += late
        while self.queue and self.queue[0][0] <= est + HORIZON:
            print_time, value = self.queue.pop(0)
            self._send(print_time, value)

    def _send(self, print_time, hz):
        print_time = max(print_time, self.last_sent + MIN_GAP)
        self.last_sent = self.beeper.set(print_time, hz)
        self.pin_on = bool(hz)

    # ----------------------------------------------------------------- light
    def _light(self, script):
        def run(eventtime):
            try:
                self.gcode.run_script(script)
            except Exception:
                logging.exception("vo_load_alert: light command failed")
        # vo-actor: QIDI's external spool load wait or a pause nobody asked
        # for; changes only the RGB light.
        self.reactor.register_callback(run)

    # --------------------------------------------------------------- command
    cmd_VO_LOAD_ALERT_TEST_help = ("Plays an external spool load alert tune:"
                                   " TUNE=%s, PART=call|answer|both"
                                   % "|".join(TUNES))

    def cmd_VO_LOAD_ALERT_TEST(self, gcmd):
        tune = str(gcmd.get("TUNE", self._tune() or DEFAULT_TUNE)
                   ).strip().lower()
        part = str(gcmd.get("PART", "both")).strip().lower()
        if tune not in TUNES:
            raise gcmd.error("VO_LOAD_ALERT_TEST: TUNE must be one of %s"
                             % ", ".join(TUNES))
        if part not in PARTS:
            raise gcmd.error("VO_LOAD_ALERT_TEST: PART must be call, answer,"
                             " or both")
        if self.beeper is None:
            raise gcmd.error("VO_LOAD_ALERT_TEST: this printer has no"
                             " beeper")
        self._cancel()
        self._play(tune, part, self.reactor.monotonic())
        gcmd.respond_info("VO_LOAD_ALERT_TEST: playing %s (%s)"
                          % (tune, part))

    def get_status(self, eventtime):
        wait = self.pause_wait
        pause = None
        if wait is not None and wait["reason"] is not None:
            pause = {"reason": wait["reason"], "step": wait["step"],
                     "since": wait["since"]}
        return {"waiting": self.episode is not None, "pause": pause,
                "pauses": self.pauses}


def _truthy(value):
    if isinstance(value, str):
        return value.strip().lower() in TRUE_WORDS
    try:
        return float(value) != 0
    except (TypeError, ValueError):
        return False


def load_config(config):
    return LoadAlert(config)
