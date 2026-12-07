# Log-only tracer for surveying a QIDI printer, installed and removed by
# survey_printer.py. It changes no motion. At klippy:ready it records what the
# printer runs, then logs to ~/printer_data/logs/vo_survey_trace.log:
#
# - a dump of every printer object (class, module, whether QIDI compiled it),
#   the attributes of QIDI's objects, every G-code command and webhooks
#   endpoint with the module that handles it, and the event handlers
# - every G-code command, nested under the command or QIDI method that ran
#   it, with its duration; a print file's own G0-G3 moves are only counted
# - every webhooks request other than status queries (the touchscreen's and
#   Fluidd's commands)
# - every call into QIDI's objects (compiled modules and QIDI's Box Python
#   modules) and into the QIDI objects they hold, with arguments and result
# - homing: the rails, endstops, and trigger positions of each homing move
# - every stepper's position, rotation distance, and the motion queue it
#   follows (the toolhead, an extruder, or its own), sampled while anything
#   moves: 10 times a second, or twice a second in a print outside a command
# - changes in filament sensors, print and pause state, heater targets, fan
#   speeds, saved variables, and each QIDI object's status
#
# Writes are buffered and flushed twice a second; the log stops at MAX_BYTES.
# Each line starts with the Unix time and the local time; a "[gN]" tag names
# the reactor greenlet, since QIDI's flows run alongside each other.

import json
import logging
import os
import sys
import time

try:
    import greenlet
except ImportError:  # pragma: no cover - Klipper always has it
    greenlet = None

LOG = os.path.expanduser("~/printer_data/logs/vo_survey_trace.log")
MAX_BYTES = 64 * 1024 * 1024
FLUSH_INTERVAL = 0.5
SAMPLE_INTERVAL = 0.1
PRINTING_SAMPLE_INTERVAL = 0.5
STATUS_INTERVAL = 0.5
# A QIDI status read slower than this is dropped from the status watch.
SLOW_STATUS = 0.02
# Logged calls per name per second: commands a print file runs, and the
# commands and methods run inside another command or method.
TOP_RATE = 20
NESTED_RATE = 400
FILE_MOVES = ("G0", "G1", "G2", "G3")
# Status reads: Moonraker, the touchscreen, and Fluidd poll them constantly.
QUIET_ENDPOINTS = ("info", "list_endpoints", "objects/list", "objects/query",
                   "objects/subscribe", "gcode/help",
                   "gcode/subscribe_output", "query_endstops/status",
                   "motion_report/dump_stepper", "motion_report/dump_trapq",
                   "register_remote_method", "pause_resume/status")
# QIDI's own Python modules; QIDI's compiled modules are found by their file.
VENDOR_PY_MODULES = ("box_config", "box485", "box_heater_fan")
SKIP_METHODS = ("get_status",)
# Called continuously while idle (status building, fan callbacks): run muted.
MUTED_METHODS = ("_safe_int", "_get_saved_slot_filament_data",
                 "_clone_filament_info", "_build_filament_info",
                 "_build_empty_box_status", "_slot_label",
                 "_refresh_boxes_object_cache", "_build_boxes_status",
                 "_build_auto_refill", "callback",
                 "_sync_limit_to_active_dev", "_normalize_limit_state",
                 "_get_json_filament_info_item")
WATCHED_PREFIXES = ("filament_switch_sensor", "filament_motion_sensor",
                    "print_stats", "pause_resume", "idle_timeout",
                    "webhooks", "exclude_object")
TARGET_PREFIXES = ("extruder", "heater_bed", "heater_generic")
FAN_PREFIXES = ("fan", "fan_generic", "heater_fan", "controller_fan")
# Seconds after klippy:ready at which QIDI's objects are scanned again for
# helpers they create late, and command tables for late registrations.
RESCANS = (5., 30., 60., 120.)
MARK = "_vo_survey_wrapped"


def _fmt(value):
    try:
        names = [name for _endstop, name in value]
        if names and all(isinstance(n, str) for n in names):
            return "endstops%s" % (names,)
    except Exception:
        pass
    try:
        text = repr(value)
    except Exception:
        return "<%s>" % (type(value).__name__,)
    if "object at 0x" in text or len(text) > 300:
        return "<%s>" % (type(value).__name__,)
    return text


def _module_of(value):
    func = getattr(value, "__func__", value)
    owner = getattr(value, "__self__", None)
    module = getattr(func, "__module__", None)
    if module is None and owner is not None:
        module = type(owner).__module__
    name = getattr(func, "__qualname__", None) or getattr(
        func, "__name__", type(value).__name__)
    return "%s.%s" % (module, name)


class Log:
    def __init__(self, path, max_bytes):
        self.handle = open(path, "a")
        self.size = os.path.getsize(path)
        self.max_bytes = max_bytes
        self.lines = []
        self.full = False

    def write(self, line):
        if self.full:
            return
        now = time.time()
        text = "%.3f %s.%03d %s\n" % (
            now, time.strftime("%H:%M:%S", time.localtime(now)),
            int(now * 1000) % 1000, line)
        self.size += len(text)
        if self.size > self.max_bytes:
            self.full = True
            text = "%.3f log full at %d bytes; nothing more is logged\n" % (
                now, self.max_bytes)
        self.lines.append(text)
        if len(self.lines) >= 2000:
            self.flush()

    def flush(self):
        # Swapped first: a QIDI thread may write while this one flushes.
        lines, self.lines = self.lines, []
        if lines and self.handle is not None:
            self.handle.write("".join(lines))
            self.handle.flush()

    def close(self):
        self.flush()
        if self.handle is not None:
            self.handle.close()
            self.handle = None


class SurveyTrace:
    def __init__(self, config, log_path=LOG, max_bytes=MAX_BYTES):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.log = Log(log_path, max_bytes)
        self.depths = {}
        self.greenlets = {}
        self.quiet = 0
        self.rate = {}
        self.file_moves = 0
        self.steppers = {}
        self.wrapped_objects = set()
        self.last_positions = None
        self.last_status = {}
        self.pending_status = {}
        self.status_logged = {}
        self.slow_status = set()
        self.vendor_modules = set()
        self.printing = False
        self.gcode = None
        self.rescans = list(RESCANS)
        self.ready_time = None
        for event, handler in (
                ("klippy:ready", self._ready),
                ("klippy:shutdown", self._shutdown),
                ("klippy:disconnect", self._disconnect),
                ("homing:home_rails_begin", self._rails_begin),
                ("homing:home_rails_end", self._rails_end),
                ("homing:homing_move_begin", self._move_begin),
                ("homing:homing_move_end", self._move_end)):
            self.printer.register_event_handler(event, handler)
        self.write("---- klippy start (python %s)" % (sys.version.split()[0],))

    # ------------------------------------------------------------- output
    def _greenlet(self):
        if greenlet is None:
            return 0
        current = id(greenlet.getcurrent())
        if current not in self.greenlets:
            self.greenlets[current] = len(self.greenlets)
        return self.greenlets[current]

    def _depth(self):
        return self.depths.get(self._greenlet(), 0)

    def _enter(self):
        g = self._greenlet()
        self.depths[g] = self.depths.get(g, 0) + 1

    def _leave(self):
        g = self._greenlet()
        self.depths[g] = max(0, self.depths.get(g, 0) - 1)

    def write(self, line, depth=None):
        if depth is None:
            depth = self._depth()
        self.log.write("[g%d] %s%s" % (self._greenlet(), "  " * depth, line))

    def _should_log(self, label, nested):
        now = time.time()
        window, count, dropped = self.rate.get(label, (now, 0, 0))
        if now - window >= 1.0:
            if dropped:
                self.write("(%s: %d more not logged)" % (label, dropped))
            window, count, dropped = now, 0, 0
        count += 1
        ok = count <= (NESTED_RATE if nested else TOP_RATE)
        if not ok:
            dropped += 1
        self.rate[label] = (window, count, dropped)
        return ok

    def get_status(self, eventtime):
        # Klipper lists only objects with a status; the survey checks this.
        return {"ready": self.ready_time is not None,
                "log_bytes": self.log.size, "log_full": self.log.full}

    # ------------------------------------------------------------- events
    def _shutdown(self):
        self.write("klippy shutdown: %s" % (
            _fmt(self.printer.get_state_message()),))
        self.log.flush()

    def _disconnect(self):
        self.write("klippy disconnect")
        self.log.close()

    def _toolhead_position(self):
        try:
            toolhead = self.printer.lookup_object("toolhead")
            return [round(v, 3) for v in toolhead.get_position()]
        except Exception:
            return None

    def _rails_begin(self, homing_state, rails):
        try:
            names = [rail.get_name() for rail in rails]
            axes = homing_state.get_axes()
        except Exception:
            names, axes = _fmt(rails), None
        self.write("homing rails %s axes %s from %s" % (
            names, axes, self._toolhead_position()))

    def _rails_end(self, homing_state, rails):
        try:
            adjusted = {}
            for rail in rails:
                for stepper in rail.get_steppers():
                    name = stepper.get_name()
                    adjusted[name] = round(
                        homing_state.get_stepper_trigger_position(name), 3)
        except Exception:
            adjusted = None
        self.write("homing rails done, triggers %s at %s" % (
            adjusted, self._toolhead_position()))

    def _move_begin(self, hmove):
        try:
            endstops = [name for _es, name in hmove.get_mcu_endstops()]
        except Exception:
            endstops = None
        self.write("homing move with %s from %s" % (
            endstops, self._toolhead_position()))

    def _move_end(self, hmove):
        positions = []
        for sp in getattr(hmove, "stepper_positions", ()) or ():
            try:
                positions.append({"stepper": sp.stepper_name,
                                  "start": sp.start_pos,
                                  "trigger": sp.trig_pos,
                                  "halt": sp.halt_pos})
            except Exception:
                pass
        self.write("homing move done %s at %s" % (
            json.dumps(positions), self._toolhead_position()))

    # ---------------------------------------------------------- wrapping
    def _wrap_method(self, label, original):
        def traced(*args, **kwargs):
            nested = self._depth() > 0
            log = not self.quiet and self._should_log(label, nested)
            if log:
                shown = ", ".join([_fmt(a) for a in args]
                                  + ["%s=%s" % (k, _fmt(v))
                                     for k, v in kwargs.items()])
                self.write("> %s(%s)" % (label, shown))
            start = time.time()
            self._enter()
            try:
                result = original(*args, **kwargs)
            except BaseException as exc:
                self._leave()
                self.write("< %s raised %r after %.3fs"
                           % (label, exc, time.time() - start))
                raise
            self._leave()
            if log:
                self.write("< %s -> %s after %.3fs"
                           % (label, _fmt(result), time.time() - start))
            return result
        setattr(traced, MARK, True)
        return traced

    def _mute(self, original):
        def muted(*args, **kwargs):
            self.quiet += 1
            try:
                return original(*args, **kwargs)
            finally:
                self.quiet -= 1
        setattr(muted, MARK, True)
        return muted

    def _is_vendor(self, obj):
        module = type(obj).__module__ or ""
        short = module.rsplit(".", 1)[-1]
        return short in self.vendor_modules or short in VENDOR_PY_MODULES

    def _wrap_object(self, label, obj):
        if id(obj) in self.wrapped_objects:
            return None
        self.wrapped_objects.add(id(obj))
        getter = getattr(obj, "get_status", None)
        if callable(getter) and not getattr(getter, MARK, False):
            try:
                obj.get_status = self._mute(getter)
            except Exception:
                pass
        lookup = getattr(obj, "get_value_by_key", None)
        if callable(lookup) and not getattr(lookup, MARK, False):
            def get_value_by_key(*args, **kwargs):
                value = lookup(*args, **kwargs)
                if not self.quiet:
                    self.write("key %s.%s -> %s" % (label, _fmt(args),
                                                    _fmt(value)))
                return value
            setattr(get_value_by_key, MARK, True)
            try:
                obj.get_value_by_key = get_value_by_key
            except Exception:
                pass
        wrapped = []
        for method in dir(obj):
            if method.startswith("__") or method in SKIP_METHODS \
                    or method == "get_value_by_key":
                continue
            try:
                original = getattr(obj, method)
            except Exception:
                continue
            if getattr(original, MARK, False):
                continue
            # Only bound methods of this object. cffi pointers (trapq, stepper
            # kinematics) report callable() too and must never be replaced.
            kind = type(original).__name__
            bound = kind in ("method", "builtin_function_or_method") \
                and getattr(original, "__self__", None) is obj
            if not (bound or kind == "function"):
                continue
            try:
                if method in MUTED_METHODS:
                    setattr(obj, method, self._mute(original))
                    continue
                setattr(obj, method,
                        self._wrap_method("%s.%s" % (label, method), original))
                wrapped.append(method)
            except Exception as exc:
                self.write("cannot wrap %s.%s: %r" % (label, method, exc))
        return wrapped

    def _helpers(self, obj):
        """QIDI objects an object holds directly or in a list or dict."""
        try:
            values = list(vars(obj).items())
        except TypeError:
            return []
        found = []
        for attr, value in values:
            items = [(attr, value)]
            if isinstance(value, (list, tuple)):
                items = [("%s[%d]" % (attr, i), v) for i, v in enumerate(value)]
            elif isinstance(value, dict):
                items = [("%s[%r]" % (attr, k), v) for k, v in value.items()]
            for name, item in items[:64]:
                if item is not obj and self._is_vendor(item) \
                        and id(item) not in self.wrapped_objects:
                    found.append((name, item))
        return found

    def _wrap_vendor_objects(self):
        for name, obj in self.printer.lookup_objects():
            if not self._is_vendor(obj):
                continue
            label = name.replace(" ", ":")
            wrapped = self._wrap_object(label, obj)
            if wrapped is not None:
                self.write("wrapped %s (%s) %s" % (
                    name, type(obj).__name__, wrapped))
            for attr, helper in self._helpers(obj):
                sub = "%s.%s" % (label, attr)
                self.write("wrapped %s (%s) %s" % (
                    sub, type(helper).__name__,
                    self._wrap_object(sub, helper)))

    def _wrap_command(self, cmd, func):
        def traced(gcmd):
            depth = self._depth()
            if depth == 0 and cmd in FILE_MOVES:
                self.file_moves += 1
                return func(gcmd)
            log = self._should_log("cmd " + cmd, depth > 0)
            if log:
                self.write("> %s" % (gcmd.get_commandline(),))
            start = time.time()
            self._enter()
            try:
                func(gcmd)
            except BaseException as exc:
                self._leave()
                self.write("< %s raised %r after %.3fs"
                           % (cmd, exc, time.time() - start))
                raise
            self._leave()
            elapsed = time.time() - start
            if log and elapsed >= 0.05:
                self.write("< %s after %.3fs" % (cmd, elapsed))
        setattr(traced, MARK, True)
        return traced

    def _wrap_commands(self):
        count = 0
        for table in (self.gcode.ready_gcode_handlers,
                      self.gcode.base_gcode_handlers):
            for cmd, func in list(table.items()):
                if func is None or getattr(func, MARK, False):
                    continue
                table[cmd] = self._wrap_command(cmd, func)
                count += 1
        return count

    def _wrap_endpoint(self, path, callback):
        def traced(web_request):
            log = self._should_log("endpoint " + path, False)
            if log:
                self.write("> endpoint %s %s" % (
                    path, _fmt(getattr(web_request, "params", None))))
            start = time.time()
            self._enter()
            try:
                return callback(web_request)
            except BaseException as exc:
                self.write("< endpoint %s raised %r" % (path, exc))
                raise
            finally:
                self._leave()
                elapsed = time.time() - start
                if log and elapsed >= 0.05:
                    self.write("< endpoint %s after %.3fs" % (path, elapsed))
        setattr(traced, MARK, True)
        return traced

    def _wrap_endpoints(self):
        webhooks = self.printer.lookup_object("webhooks", None)
        endpoints = getattr(webhooks, "_endpoints", None)
        if not isinstance(endpoints, dict):
            return 0
        count = 0
        for path, callback in list(endpoints.items()):
            if path in QUIET_ENDPOINTS or getattr(callback, MARK, False):
                continue
            endpoints[path] = self._wrap_endpoint(path, callback)
            count += 1
        return count

    # ------------------------------------------------------------- setup
    def _ready(self):
        try:
            self._setup()
        except Exception:
            logging.exception("vo_survey_trace: setup failed")
            self.write("setup failed; see klippy.log")

    def _setup(self):
        self.ready_time = self.reactor.monotonic()
        self.vendor_modules = set()
        klippy = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name, module in list(sys.modules.items()):
            path = getattr(module, "__file__", None) or ""
            # QIDI's compiled modules sit in Klipper's own folder; klippy-env's
            # site-packages (cffi, greenlet) are not QIDI's.
            if path.endswith(".so") and os.path.abspath(path).startswith(
                    klippy + os.sep):
                self.vendor_modules.add(name.rsplit(".", 1)[-1])
        self.write("dump vendor_modules %s" % (
            json.dumps(sorted(self.vendor_modules)),))
        self.gcode = self.printer.lookup_object("gcode")
        self._dump()
        self.gcode.register_output_handler(
            lambda msg: self.write("response %r" % (msg,), depth=0))
        self._wrap_vendor_objects()
        self.write("wrapped %d commands, %d endpoints" % (
            self._wrap_commands(), self._wrap_endpoints()))
        self._find_steppers()
        self.reactor.register_timer(self._flush, self.reactor.NOW)
        self.reactor.register_timer(self._sample, self.reactor.NOW)
        self.reactor.register_timer(self._status, self.reactor.NOW)
        self.reactor.register_timer(self._rescan, self.reactor.NOW)
        self.write("ready")

    def _dump(self):
        try:
            args = dict(self.printer.get_start_args())
            args.pop("gcode_fd", None)
            self.write("dump start_args %s" % (json.dumps(args, default=str),))
        except Exception as exc:
            self.write("dump start_args failed: %r" % (exc,))
        objects = {}
        for name, obj in self.printer.lookup_objects():
            module = type(obj).__module__
            objects[name] = {"class": type(obj).__name__, "module": module,
                             "vendor": self._is_vendor(obj)}
            if objects[name]["vendor"]:
                attrs = {}
                for attr in dir(obj):
                    if attr.startswith("__"):
                        continue
                    try:
                        value = getattr(obj, attr)
                    except Exception:
                        continue
                    attrs[attr] = "<method>" if callable(value) else _fmt(value)
                objects[name]["attrs"] = attrs
        self.write("dump objects %s" % (json.dumps(objects, sort_keys=True),))
        commands = {}
        helps = getattr(self.gcode, "gcode_help", {})
        for cmd, func in self.gcode.ready_gcode_handlers.items():
            commands[cmd] = {"handler": _module_of(func),
                             "help": helps.get(cmd)}
        self.write("dump commands %s" % (json.dumps(commands, sort_keys=True),))
        mux = {}
        for cmd, (key, values) in getattr(self.gcode, "mux_commands", {}).items():
            mux[cmd] = {"key": key, "values": {str(v): _module_of(f)
                                               for v, f in values.items()}}
        self.write("dump mux_commands %s" % (json.dumps(mux, sort_keys=True),))
        webhooks = self.printer.lookup_object("webhooks", None)
        endpoints = getattr(webhooks, "_endpoints", {}) or {}
        self.write("dump endpoints %s" % (json.dumps(
            {path: _module_of(cb) for path, cb in endpoints.items()},
            sort_keys=True),))
        handlers = getattr(self.printer, "event_handlers", {}) or {}
        self.write("dump event_handlers %s" % (json.dumps(
            {event: [_module_of(cb) for cb in cbs]
             for event, cbs in handlers.items()}, sort_keys=True),))
        timers = getattr(self.reactor, "_timers", ()) or ()
        self.write("dump timers %s" % (json.dumps(
            sorted(_module_of(getattr(t, "callback", t)) for t in timers)),))

    def _find_steppers(self):
        found = {}
        force_move = self.printer.lookup_object("force_move", None)
        for name, stepper in (getattr(force_move, "steppers", {}) or {}).items():
            found[name] = stepper
        for name, obj in self.printer.lookup_objects():
            candidates = []
            holder = getattr(obj, "extruder_stepper", None)
            if holder is not None:
                candidates.append(getattr(holder, "stepper", None))
            if self._is_vendor(obj):
                try:
                    values = list(vars(obj).values())
                except TypeError:
                    values = []
                for value in values:
                    if isinstance(value, (list, tuple)):
                        candidates.extend(value)
                    else:
                        candidates.append(value)
            for stepper in candidates:
                if hasattr(stepper, "get_mcu_position") and hasattr(
                        stepper, "get_name"):
                    try:
                        found.setdefault(stepper.get_name(), stepper)
                    except Exception:
                        pass
        self.steppers = found
        self.write("steppers sampled %s" % (sorted(found),))

    # ----------------------------------------------------------- timers
    def _flush(self, eventtime):
        self.log.flush()
        return eventtime + FLUSH_INTERVAL

    def _rescan(self, eventtime):
        if self.ready_time is None or not self.rescans:
            return self.reactor.NEVER
        if eventtime - self.ready_time < self.rescans[0]:
            return self.ready_time + self.rescans[0]
        self.rescans.pop(0)
        try:
            self._wrap_vendor_objects()
            commands, endpoints = self._wrap_commands(), self._wrap_endpoints()
            if commands or endpoints:
                self.write("wrapped %d late commands, %d late endpoints" % (
                    commands, endpoints))
            self._find_steppers()
        except Exception as exc:
            self.write("rescan failed: %r" % (exc,))
        if not self.rescans:
            return self.reactor.NEVER
        return self.ready_time + self.rescans[0]

    def _queue_names(self):
        names = {}
        try:
            names[self.printer.lookup_object("toolhead").get_trapq()] = \
                "toolhead"
        except Exception:
            pass
        for name, obj in self.printer.lookup_objects():
            if name.startswith("extruder") and " " not in name:
                try:
                    names[obj.get_trapq()] = name
                except Exception:
                    pass
        return names

    def _positions(self):
        queues = self._queue_names()
        values = {}
        for name, stepper in self.steppers.items():
            entry = {}
            try:
                entry["pos"] = round(stepper.get_commanded_position(), 3)
            except Exception:
                pass
            try:
                entry["rd"] = round(stepper.get_rotation_distance()[0], 5)
            except Exception:
                pass
            try:
                queue = stepper.get_trapq()
                entry["on"] = next((n for q, n in queues.items() if q == queue),
                                   None if not queue else "own")
            except Exception:
                pass
            values[name] = entry
        values["toolhead"] = self._toolhead_position()
        return values

    def _sample(self, eventtime):
        try:
            values = self._positions()
            if values != self.last_positions:
                values["file_moves"] = self.file_moves
                self.write("pos %s" % (json.dumps(values, sort_keys=True),),
                           depth=0)
                del values["file_moves"]
            self.last_positions = values
        except Exception as exc:
            self.write("sample failed: %r" % (exc,))
            return self.reactor.NEVER
        busy = any(self.depths.values())
        if self.printing and not busy:
            return eventtime + PRINTING_SAMPLE_INTERVAL
        return eventtime + SAMPLE_INTERVAL

    def _read_status(self, name, obj, eventtime):
        getter = getattr(obj, "get_status", None)
        if not callable(getter):
            return None
        start = time.time()
        status = getter(eventtime)
        if self._is_vendor(obj) and time.time() - start > SLOW_STATUS:
            self.slow_status.add(name)
            self.write("status %s took %.3fs; no longer watched" % (
                name, time.time() - start))
        return status

    def _status(self, eventtime):
        try:
            current = {}
            for name, obj in self.printer.lookup_objects():
                if name in self.slow_status:
                    continue
                if self._is_vendor(obj) or name.startswith(WATCHED_PREFIXES):
                    status = self._read_status(name, obj, eventtime)
                    if isinstance(status, dict):
                        for key, value in status.items():
                            current["%s.%s" % (name, key)] = value
                elif name.startswith(TARGET_PREFIXES):
                    status = self._read_status(name, obj, eventtime) or {}
                    if "target" in status:
                        current[name + ".target"] = status["target"]
                elif name.split(" ")[0] in FAN_PREFIXES:
                    status = self._read_status(name, obj, eventtime) or {}
                    if "speed" in status:
                        current[name + ".speed"] = round(status["speed"], 3)
            saved = self.printer.lookup_object("save_variables", None)
            if saved is not None:
                variables = saved.get_status(eventtime).get("variables", {})
                for key, value in variables.items():
                    current["save_variables." + key] = value
            self.printing = current.get("print_stats.state") == "printing"
            now = time.time()
            for key, value in current.items():
                text = json.dumps(value, default=str, sort_keys=True)
                if self.last_status.get(key) == text:
                    self.pending_status.pop(key, None)
                    continue
                if now - self.status_logged.get(key, 0.) < 1.:
                    self.pending_status[key] = text
                    continue
                self.write("status %s %s" % (key, text[:600]), depth=0)
                self.last_status[key] = text
                self.status_logged[key] = now
                self.pending_status.pop(key, None)
            for key, text in list(self.pending_status.items()):
                if now - self.status_logged.get(key, 0.) >= 1.:
                    self.write("status %s %s" % (key, text[:600]), depth=0)
                    self.last_status[key] = text
                    self.status_logged[key] = now
                    del self.pending_status[key]
        except Exception as exc:
            self.write("status failed: %r" % (exc,))
            return self.reactor.NEVER
        return eventtime + STATUS_INTERVAL


def load_config(config):
    return SurveyTrace(config)
