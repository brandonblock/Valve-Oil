# Z offset measured with a test line, for Valve Oil.
#
# The nozzle probes the bed at 140 C and prints far hotter, so the height the
# print gets isn't quite the one the slicer asks for. With the saved variable
# vo_measure_z_offset on, _VO_MEASURE_START_Z_OFFSET, at the end of the print
# start's filament prep (macros/filament.cfg), measures the difference with
# the nozzle's load cell:
#
#   1. Touch the plate at the points the test line will cross, and at two
#      points beside it.
#   2. Heat to the first layer's temperature and draw one line that comes
#      down evenly toward the plate.
#   3. Cool to the probing temperature, wipe the nozzle at the chute, and
#      touch the line and the two points beside it.
#
# At each point the height asked for, less the line's thickness, is how much
# too low the hot nozzle printed. Their median is the gap error, and the print
# uses it as its Z offset, plus the operator's own adjustment, less the
# nozzle-temperature compensation the start G-code is about to apply with G92.
# Every height is measured from the plate at the same point, so neither the
# plate's texture nor its unevenness outside the mesh counts, and the nozzle's
# length and the probe's own offset drop out.
#
# The line comes down so that it can be checked. Its thickness has to follow
# the height asked for, which a missing line, a blob, or a clogged nozzle
# doesn't. A measurement that fails or can't be trusted leaves the print on
# its saved Z offset, and the console says why. Command errors are caught here
# too, so a failed probe or move doesn't fail the print. Unless the saved
# variable vo_measure_z_offset_pause is 0, print start then pauses at the end
# of its filament prep, so nobody finds out from the first layer.
#
# The heights and moves are the toolhead's own, past the bed mesh, the Z
# offset, and G92, since they're compared with probe touches, which are too.
#
# PROBE zeroes the load cell as soon as Klipper reads the command. Without an
# M400 before it, the zero is taken while the nozzle still presses on the
# plate, and the next touch triggers in the air.
#
# It needs nothing new from the slicer's start G-code. The nozzle size, the
# compensation, and where the first layer is all come from the print file.
#
# VO_MEASURE_Z_OFFSET runs the same measurement between prints and reports it.

import collections
import json
import logging
import math
import os
import re
import statistics

SETTING = "vo_measure_z_offset"
PAUSE_SETTING = "vo_measure_z_offset_pause"
UNMEASURED_MACRO = "_VO_START_UNMEASURED"
ADJUSTMENT = "vo_measured_z_offset_adjustment"
OFFSET_MACRO = "_km_apply_print_offset"
STATE = "vo_measure_z_offset"
TRUE_WORDS = ("1", "true", "yes", "on")
FALSE_WORDS = ("0", "false", "no", "off")

# How each nozzle size draws the line: its width, its first and last height,
# and the speed, in mm and mm/s. Thickness depends on all of them, so they
# aren't settings. Only the 0.4 mm one has been checked on a printer. The
# others are scaled from it. Last, how fast the filament goes in to prime,
# which QIDI's profiles limit to 1 mm3/s of PETG for a 0.2 mm nozzle.
Recipe = collections.namedtuple("Recipe", "width high low speed prime")
RECIPES = {
    0.2: Recipe(0.5, 0.17, 0.09, 8., 0.4),
    0.4: Recipe(1.0, 0.34, 0.12, 8., 1.2),
    0.6: Recipe(1.5, 0.51, 0.18, 6., 1.2),
    0.8: Recipe(2.0, 0.68, 0.24, 4., 1.2),
}

LENGTH = 60.
# Drawn at the first height before the line starts down, from where the
# nozzle is primed.
LEAD = 20.
SEGMENT = 2.5
POINTS = tuple(LENGTH * f for f in (.06, .19, .32, .45, .58, .71, .84, .95))
# The bare plate beside the line, at these points along it.
SIDE_POINTS = (POINTS[1], POINTS[6])
BESIDE = 6.
PRIME = 6.
RETRACT = 1.5
FILAMENT_AREA = 2.405
# Room around the nozzle's path for the primed blob and the line's width.
MARGIN = 3.
# Kept free around the first layer, and around the prime line when the test
# line can't go right in front of it.
PRINT_CLEARANCE = 5.
PRIME_CLEARANCE = 6.
# From the prime line's middle to the test line's. The prime line comes out up
# to 6 mm wide, which leaves about 2 mm between them.
PRIME_GAP = 5.
CHUTE_CLEARANCE = (10., 40.)

# Limits, in mm, from the Plus 5's PLA and PETG lines. There the points beside
# a line moved up to 0.035, which the result takes out, six of a line's eight
# points were within 0.013 of its median, and the slope was 0.83 to 0.97.
SIDE_LIMIT = 0.06
SPREAD_LIMIT = 0.025
SPREAD_POINTS = 6
SLOPE_LIMITS = (0.7, 1.2)
PLATE_LIMIT = 0.15
TOUCH_LIMIT = 0.12
# The most a measured print's height may differ from the saved offset's.
SAVED_LIMIT = 0.1

PROBE_LIFT = 1.5
CLEAR_Z = 10.
TRAVEL_SPEED = 150.
Z_SPEED = 10.
RETRACT_SPEED = 30.
HOLD_SECONDS = 30.


# What the print file says. Every start G-code of Valve Oil's ends with this
# line, and the slicer writes its settings at the file's end.
START_END = (b"SET_PRINT_MAIN_STATUS", b"MAIN_STATUS=printing")
# Klipper's G92 and QIDI's names for it, which add the compensation.
PRIME_LINE = b"_VO_PRIME_LINE_START"
SET_POSITION = (b"G92", b"G92_", b"M1006")
READ_LIMIT = 16 * 1024 * 1024
READ_CHUNK = 16 * 1024
SETTINGS_SIZE = 256 * 1024


class NotMeasured(Exception):
    """Why a measurement can't be used, as the console says it."""


class Cancelled(Exception):
    """The print was cancelled during the measurement."""


def height_at(recipe, along):
    """The height the line is drawn at, ALONG mm from where it starts down."""
    share = min(max(along / LENGTH, 0.), 1.)
    return recipe.high + (recipe.low - recipe.high) * share


def plate_at(plate, along):
    """The plate's height ALONG mm down the line, between its touches."""
    if along <= POINTS[0]:
        return plate[0]
    for i in range(1, len(POINTS)):
        if along <= POINTS[i]:
            share = (along - POINTS[i - 1]) / (POINTS[i] - POINTS[i - 1])
            return plate[i - 1] + (plate[i] - plate[i - 1]) * share
    return plate[-1]


def gap_error(asked, plate, line, side_before, side_after):
    """How much too low the hot nozzle printed, from the heights ASKED for,
    the PLATE touched before drawing and the LINE touched after at the same
    points, and the bare points beside it before and after. Raises
    NotMeasured when they don't look like the line asked for."""
    moved = [after - before for before, after in zip(side_before, side_after)]
    if max(abs(m) for m in moved) > SIDE_LIMIT:
        raise NotMeasured("the plate beside the test line read %.3f mm "
                          "differently afterwards" % max(moved, key=abs))
    shift = statistics.median(moved)
    thickness = [top - bottom - shift for bottom, top in zip(plate, line)]
    # The median slope between pairs of points, which a curled end doesn't
    # pull along.
    slope = statistics.median(
        (thickness[j] - thickness[i]) / (asked[j] - asked[i])
        for i in range(len(asked)) for j in range(i + 1, len(asked)))
    if not SLOPE_LIMITS[0] <= slope <= SLOPE_LIMITS[1]:
        raise NotMeasured("the test line's thickness doesn't follow the "
                          "height it was drawn at")
    errors = [a - t for a, t in zip(asked, thickness)]
    error = statistics.median(errors)
    if sorted(abs(e - error) for e in errors)[SPREAD_POINTS - 1] \
            > SPREAD_LIMIT:
        raise NotMeasured("the test line is uneven")
    return error


# The start of the line's descent, and the direction it runs in.
Spot = collections.namedtuple("Spot", "x y dx dy")


def spot_point(spot, along, beside=0.):
    return (spot.x + spot.dx * along + spot.dy * beside,
            spot.y + spot.dy * along + spot.dx * beside)


def choose_spot(low, high, blocked, near):
    """Where on the plate from LOW to HIGH the line fits clear of every
    BLOCKED (x0, y0, x1, y1), as close to NEAR as it can, or None."""
    along = LEAD + LENGTH + 2 * MARGIN
    across = BESIDE + 2 * MARGIN
    best = None
    for dx, dy in ((1, 0), (0, 1)):
        size = (along, across) if dx else (across, along)
        # A closest free place always lines up with NEAR or with an edge.
        places = []
        for i in (0, 1):
            edges = [low[i], high[i] - size[i], near[i] - size[i] / 2.]
            for box in blocked:
                edges += [box[i] - size[i], box[i + 2]]
            places.append([p for p in edges
                           if low[i] <= p <= high[i] - size[i]])
        for x in places[0]:
            for y in places[1]:
                if overlaps((x, y, x + size[0], y + size[1]), blocked):
                    continue
                distance = ((x + size[0] / 2. - near[0]) ** 2
                            + (y + size[1] / 2. - near[1]) ** 2)
                if best is None or distance < best[0]:
                    best = (distance, Spot(x + MARGIN + dx * LEAD,
                                           y + MARGIN + dy * LEAD, dx, dy))
    return best and best[1]


def overlaps(box, blocked):
    return any(box[0] < b[2] and b[0] < box[2]
               and box[1] < b[3] and b[1] < box[3] for b in blocked)


def front_spot(low, high, blocked, prime_y, middle):
    """The line right in front of the prime line at PRIME_Y, so both come off
    the plate together, or None when it doesn't fit there. The bare points
    beside it are where the prime line goes later."""
    along = LEAD + LENGTH + 2 * MARGIN
    x = min(max(middle - along / 2., low[0]), high[0] - along)
    y = prime_y - PRIME_GAP
    if x < low[0] or y < low[1] or overlaps(
            (x, y - MARGIN, x + along, y + BESIDE + MARGIN), blocked):
        return None
    return Spot(x + MARGIN + LEAD, y, 1, 0)


def _params(words):
    params = {}
    for word in words:
        try:
            params[word[:1].upper().decode("latin-1")] = float(word[1:])
        except ValueError:
            pass
    return params


def _arc_reach(start, end, params, clockwise):
    """The points that bound a G2 or G3 arc: its ends, and its circle's sides
    that it passes."""
    if "I" not in params and "J" not in params:
        return [start, end]
    center = (start[0] + params.get("I", 0.), start[1] + params.get("J", 0.))
    radius = math.hypot(start[0] - center[0], start[1] - center[1])
    if clockwise:
        start, end = end, start
    first = math.atan2(start[1] - center[1], start[0] - center[0])
    sweep = (math.atan2(end[1] - center[1], end[0] - center[0])
             - first) % (2. * math.pi) or 2. * math.pi
    return [start, end] + [
        (center[0] + radius * math.cos(side),
         center[1] + radius * math.sin(side))
        for side in (0., math.pi / 2., math.pi, -math.pi / 2.)
        if (side - first) % (2. * math.pi) < sweep]


def read_first_layer(fd, pos, pause, limit=READ_LIMIT):
    """Read the print file FD from byte POS, in the start G-code, to the end
    of the first layer. Returns how far the rest of the start G-code raises
    the nozzle with G92, the prime line's Y if it says, and the first layer's
    lowest and highest X and Y, or None when the file doesn't say within LIMIT bytes."""
    end = pos + limit
    carry = b""
    started = False
    absolute, absolute_e = True, True
    x = y = z = layer = prime_y = None
    e = raised = 0.
    low, high = [math.inf] * 2, [-math.inf] * 2

    def result():
        return (raised, prime_y, low, high) if low[0] <= high[0] else None
    while pos < end:
        data = os.pread(fd, min(READ_CHUNK, end - pos), pos)
        pos += len(data)
        lines = (carry + data).split(b"\n")
        carry = lines.pop() if data else b""
        for line in lines:
            words = line.split(b";", 1)[0].split()
            if not words:
                continue
            command = words[0].upper()
            if command in (b"G0", b"G1", b"G2", b"G3"):
                params = _params(words[1:])
                start = (x, y)
                if absolute:
                    x, y = params.get("X", x), params.get("Y", y)
                    z = params.get("Z", z)
                else:
                    x, y, z = (
                        None if at is None else at + params.get(axis, 0.)
                        for axis, at in (("X", x), ("Y", y), ("Z", z)))
                if "E" not in params:
                    continue
                if absolute and absolute_e:
                    extruded, e = params["E"] - e, params["E"]
                else:
                    extruded = params["E"]
                arc = command in (b"G2", b"G3")
                # A full circle ends where it starts.
                if not started or extruded <= 0. \
                        or None in (x, y, z) + start \
                        or ((x, y) == start and not arc):
                    continue
                if layer is None:
                    layer = z
                elif z > layer + .001:
                    return result()
                reach = [start, (x, y)]
                if arc:
                    reach = _arc_reach(start, (x, y), params,
                                       command == b"G2")
                for point in reach:
                    for i in (0, 1):
                        low[i] = min(low[i], point[i])
                        high[i] = max(high[i], point[i])
            elif command == b"G90":
                absolute = True
            elif command == b"G91":
                absolute = False
            elif command == b"M82":
                absolute_e = True
            elif command == b"M83":
                absolute_e = False
            elif command in SET_POSITION:
                params = _params(words[1:])
                x, y = params.get("X", x), params.get("Y", y)
                e = params.get("E", e)
                if "Z" in params:
                    if not started and z is not None:
                        raised += z - params["Z"]
                    z = params["Z"]
            elif command == PRIME_LINE:
                for word in words:
                    if word[:2].upper() == b"Y=":
                        prime_y = float(word[2:])
            elif command == START_END[0] and START_END[1] in words:
                started = True
        if not data:
            # A print of one layer ends with the file.
            return result()
        pause()
    return None


def read_settings(fd, names):
    """The slicer's settings NAMES from the print file FD's end."""
    size = os.fstat(fd).st_size
    data = os.pread(fd, SETTINGS_SIZE, max(0, size - SETTINGS_SIZE))
    settings = {}
    for name in names:
        found = re.findall(rb"(?m)^; %s = ([^\r\n]*)" % name.encode(), data)
        if found:
            settings[name] = found[-1].decode("utf-8", "replace").strip()
    return settings


class MeasureZOffset:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.epoch = None
        self.gcode.register_command(
            "_VO_MEASURE_START_Z_OFFSET", self.cmd_START,
            desc="Measure the print's Z offset with a test line, when the "
                 "setting is on")
        self.gcode.register_command(
            "VO_MEASURE_Z_OFFSET", self.cmd_MEASURE,
            desc="Measure the Z offset with a test line between prints and "
                 "report it")

    def get_status(self, eventtime=None):
        # Its presence tells Valve Oil UI and the VO screen the setting works.
        return {}

    # ------------------------------------------------------------- printer
    def _variables(self):
        return self.printer.lookup_object("save_variables").allVariables

    def _macro(self, name, variable, default=None):
        macro = self.printer.lookup_object("gcode_macro " + name, None)
        return getattr(macro, "variables", {}).get(variable, default)

    def _on(self, name, default):
        value = str(self._variables().get(name)).strip().lower()
        return value in TRUE_WORDS or (default and value not in FALSE_WORDS)

    def _saved(self, name):
        try:
            return float(self._variables().get(name, 0.))
        except (TypeError, ValueError):
            return 0.

    def _probing_temperature(self):
        target = float(self._macro("_km_globals",
                                   "start_extruder_probing_temp", 0) or 0)
        return target if target > 0. else 140.

    def _check(self):
        """Stops once the print is cancelled. Klipper ends the scripts that
        were running, but not ones sent after."""
        if getattr(self.gcode, "abort_epoch", None) != self.epoch:
            raise Cancelled()

    def _script(self, *lines):
        self._check()
        self.gcode.run_script_from_command("\n".join(lines))
        self._check()

    def _move(self, x=None, y=None, z=None, extrude=0., speed=TRAVEL_SPEED):
        toolhead = self.printer.lookup_object("toolhead")
        e = toolhead.get_position()[3] + extrude if extrude else None
        toolhead.manual_move([x, y, z, e], speed)

    def _lift(self):
        z = self.printer.lookup_object("toolhead").get_position()[2]
        if z < CLEAR_Z:
            self._move(z=CLEAR_Z, speed=Z_SPEED)

    def _hold(self, seconds):
        end = self.reactor.monotonic() + seconds
        while self.reactor.monotonic() < end:
            self.reactor.pause(min(end, self.reactor.monotonic() + 1.))
            self._check()

    # --------------------------------------------------------- measurement
    def _find_spot(self, print_low=None, print_high=None, prime_y=None):
        """Where the test line goes for a print from PRINT_LOW to PRINT_HIGH
        with its prime line at PRIME_Y, or on an empty plate."""
        mesh = getattr(self.printer.lookup_object("bed_mesh", None), "bmc",
                       None)
        area = getattr(mesh, "orig_config", {})
        low, high = area.get("mesh_min"), area.get("mesh_max")
        if not low or not high:
            raise NotMeasured("the bed mesh has no rectangular area")
        low, high = list(low), list(high)
        # Off the cutter's side of the plate, where the toolhead would press
        # it.
        clear = self._macro("_vo_printer", "cutter_exit_x")
        if clear is not None:
            if float(self._macro("_vo_printer", "cutter_side", 1)) > 0:
                low[0] = max(low[0], float(clear))
            else:
                high[0] = min(high[0], float(clear))
        blocked = []
        left = self._macro("_vo_printer", "chute_window_min_x")
        right = self._macro("_vo_printer", "chute_window_max_x")
        if left is not None and right is not None:
            side, front = CHUTE_CLEARANCE
            blocked.append((float(left) - side, high[1] - front,
                            float(right) + side, high[1] + front))
        if print_low is None:
            print_low, print_high = low, high
        else:
            blocked.append((print_low[0] - PRINT_CLEARANCE,
                            print_low[1] - PRINT_CLEARANCE,
                            print_high[0] + PRINT_CLEARANCE,
                            print_high[1] + PRINT_CLEARANCE))
        near = [(print_low[i] + print_high[i]) / 2. for i in (0, 1)]
        if prime_y is not None:
            spot = front_spot(low, high, blocked, prime_y, near[0])
            if spot is not None:
                return spot
            blocked.append((-math.inf, prime_y - PRIME_CLEARANCE,
                            math.inf, prime_y + PRIME_CLEARANCE))
        spot = choose_spot(low, high, blocked, near)
        if spot is None:
            raise NotMeasured("the plate has no free spot for the test line")
        return spot

    def _touch(self, point, expected, limit):
        """The height the nozzle touches at, tried again once when it's more
        than LIMIT from EXPECTED."""
        probe = self.printer.lookup_object("probe")
        for _ in range(2):
            self._check()
            self._move(z=expected + PROBE_LIFT, speed=Z_SPEED)
            self._move(point[0], point[1])
            self._script("G4 P200", "M400", "PROBE SAMPLES=1")
            result = probe.get_status(self.reactor.monotonic())
            z = result["last_z_result"] - probe.get_offsets()[2]
            self._move(z=max(expected, z) + PROBE_LIFT, speed=Z_SPEED)
            if abs(z - expected) <= limit:
                break
        return z

    def _touch_plate(self, points):
        heights = [self._touch(p, 0., 1.) for p in points]
        for i, point in enumerate(points):
            middle = statistics.median(heights)
            if abs(heights[i] - middle) > PLATE_LIMIT:
                heights[i] = self._touch(point, middle, PLATE_LIMIT)
                if abs(heights[i] - middle) > PLATE_LIMIT:
                    raise NotMeasured("the plate is too uneven at the test "
                                      "line")
        return heights

    def _draw(self, spot, recipe, plate):
        x, y = spot_point(spot, -LEAD)
        self._move(z=plate_at(plate, -LEAD) + recipe.high, speed=Z_SPEED)
        self._move(extrude=PRIME, speed=recipe.prime)
        steps = int(round((LEAD + LENGTH) / SEGMENT))
        for i in range(steps):
            self._check()
            start = i * SEGMENT - LEAD
            end = start + SEGMENT
            x, y = spot_point(spot, end)
            middle = (height_at(recipe, start) + height_at(recipe, end)) / 2.
            self._move(x, y, plate_at(plate, end) + height_at(recipe, end),
                       SEGMENT * recipe.width * middle / FILAMENT_AREA,
                       recipe.speed)
        self._move(extrude=-RETRACT, speed=RETRACT_SPEED)
        self._lift()

    def _measure(self, spot, recipe, temperature):
        """The gap error from one test line. The nozzle is clean, at the
        probing temperature, and in front of the chute."""
        probing = self._probing_temperature()
        line = [spot_point(spot, p) for p in POINTS]
        side = [spot_point(spot, p, BESIDE) for p in SIDE_POINTS]
        self._lift()
        before = self._touch_plate(line + side)
        plate, side_before = before[:len(line)], before[len(line):]
        self._lift()
        x, y = spot_point(spot, -LEAD)
        self._move(x, y)
        self._script("M109 S%g" % temperature)
        self._draw(spot, recipe, plate)
        self._script("OPTIMIZED_MOVE_TO_TRASH", "M106 S255",
                     "M104 S%g" % probing,
                     "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=%g"
                     % max(200., probing + 5.),
                     "VO_WIPE_NOZZLE_DROP PATTERN=MIXED",
                     "TEMPERATURE_WAIT SENSOR=extruder MAXIMUM=%g"
                     % (probing + 5.),
                     "VO_WIPE_NOZZLE_DROP PATTERN=MIXED", "M106 S0")
        # The probe can trigger early for some seconds after the nozzle's
        # temperature changes fast.
        self._hold(HOLD_SECONDS)
        self._script("G90", "_VO_LEAVE_CHUTE")
        self._lift()
        asked = [height_at(recipe, p) for p in POINTS]
        tops = [self._touch(point, low + height, TOUCH_LIMIT)
                for point, low, height in zip(line, plate, asked)]
        side_after = [self._touch(point, low, TOUCH_LIMIT)
                      for point, low in zip(side, side_before)]
        self._lift()
        logging.info("vo_measure_z_offset: %s", json.dumps({
            "spot": spot, "recipe": recipe, "temperature": temperature,
            "asked": asked, "plate": plate, "line": tops,
            "side_before": side_before, "side_after": side_after}))
        return gap_error(asked, plate, tops, side_before, side_after)

    def _run(self, spot, recipe, temperature):
        """_measure, with the G-code state put back and the nozzle clear of
        the plate and the chute after it, whatever happened."""
        self.gcode.run_script_from_command(
            "SAVE_GCODE_STATE NAME=%s\nG90" % STATE)
        try:
            return self._measure(spot, recipe, temperature)
        except self.printer.command_error as e:
            self._check()
            if self.printer.is_shutdown():
                raise
            logging.warning("vo_measure_z_offset: %s", e)
            raise NotMeasured(str(e).split("\n")[0])
        finally:
            # A cancel lifts and parks the toolhead itself.
            if getattr(self.gcode, "abort_epoch", None) == self.epoch \
                    and not self.printer.is_shutdown():
                self._lift()
                self.gcode.run_script_from_command(
                    "M106 S0\nG90\n_VO_LEAVE_CHUTE\n"
                    "RESTORE_GCODE_STATE NAME=%s" % STATE)

    def _recipe(self, nozzle):
        recipe = RECIPES.get(round(nozzle, 2)) if nozzle else None
        if recipe is None:
            raise NotMeasured(
                "there is no test line for a %g mm nozzle" % nozzle if nozzle
                else "the print file doesn't say its nozzle size")
        return recipe

    def _read_print(self):
        """The nozzle size the print was sliced for, how far its start G-code
        raises the nozzle, its prime line's Y, and the lowest and highest X
        and Y it prints on the plate."""
        handle = getattr(self.printer.lookup_object("virtual_sdcard", None),
                         "current_file", None)
        if handle is None:
            raise NotMeasured("the print isn't from a file")
        sdcard = self.printer.lookup_object("virtual_sdcard")
        try:
            settings = read_settings(handle.fileno(), (
                "nozzle_diameter", "print_sequence", "brim_width"))
            layer = read_first_layer(
                handle.fileno(), sdcard.file_position,
                lambda: self.reactor.pause(self.reactor.monotonic()))
            nozzle = float(settings.get("nozzle_diameter", "0").split(",")[0])
            brim = float(settings.get("brim_width", "0"))
        except (OSError, ValueError):
            logging.exception("vo_measure_z_offset: reading the print file")
            raise NotMeasured("the print file couldn't be read")
        self._check()
        if layer is None:
            raise NotMeasured("the print file doesn't show its first layer")
        raised, prime_y, low, high = layer
        if prime_y is None:
            # Where Valve Oil's start G-code puts it, 10 mm in front.
            prime_y = low[1] - 10.
        if settings.get("print_sequence") == "by object":
            # The parts after the first one start on the plate much later in
            # the file.
            exclude = self.printer.lookup_object("exclude_object", None)
            points = [point for part in getattr(exclude, "objects", [])
                      for point in part.get("polygon", [])]
            if not points:
                raise NotMeasured("the print file doesn't show where its "
                                  "parts are")
            for i in (0, 1):
                low[i] = min(low[i], min(p[i] for p in points) - brim)
                high[i] = max(high[i], max(p[i] for p in points) + brim)
        return nozzle, raised, prime_y, low, high

    # ------------------------------------------------------------ commands
    def cmd_START(self, gcmd):
        if not self._on(SETTING, False):
            return
        temperature = gcmd.get_float("TEMP", above=0.)
        self.epoch = getattr(self.gcode, "abort_epoch", None)
        saved = self.printer.lookup_object(
            "gcode_move").get_status()["homing_origin"][2]
        try:
            nozzle, compensation, prime_y, low, high = self._read_print()
            recipe = self._recipe(nozzle)
            spot = self._find_spot(low, high, prime_y)
            self._script("_VO_START_STAGE STAGE=measure_z")
            error = self._run(spot, recipe, temperature)
            self._check()
            measured = error - compensation
            offset = measured + self._saved(ADJUSTMENT)
            if abs(offset - saved) > SAVED_LIMIT:
                raise NotMeasured("it came to %.3f mm, too far from the saved "
                                  "offset" % offset)
        except Cancelled:
            logging.info("vo_measure_z_offset: print cancelled")
            return
        except NotMeasured as e:
            if not self._on(PAUSE_SETTING, True):
                gcmd.respond_info("Z offset not measured: %s. Printing with "
                                  "the saved %.3f mm." % (e, saved))
                return
            self.gcode.run_script_from_command(
                "SET_GCODE_VARIABLE MACRO=%s VARIABLE=pending VALUE=1"
                % UNMEASURED_MACRO)
            gcmd.respond_info(
                "Z offset not measured: %s. The print is paused. Resume to "
                "print with the saved %.3f mm, or cancel the print."
                % (e, saved))
        else:
            # Before the offset, so the print's end never takes the measured
            # offset for one the operator set.
            self.gcode.run_script_from_command(
                "SET_GCODE_VARIABLE MACRO=%s VARIABLE=measured_z_offset "
                "VALUE=%.6f\nSET_GCODE_VARIABLE MACRO=%s "
                "VARIABLE=offset_measured VALUE=1\n"
                "SET_GCODE_OFFSET Z=%.6f MOVE=0"
                % (OFFSET_MACRO, measured, OFFSET_MACRO, offset))
            gcmd.respond_info("Z offset measured: %.3f mm (saved: %.3f mm)"
                              % (offset, saved))

    def _refusal(self):
        print_stats = self.printer.lookup_object("print_stats", None)
        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        if getattr(print_stats, "state", None) in ("printing", "paused",
                                                   "extracting") \
                or (sdcard is not None and sdcard.is_active()):
            return ("The Z offset can't be measured while a print is running "
                    "or paused.")
        dry = self.printer.lookup_object("vo_bed_dry", None)
        if dry is not None and dry.drying():
            return dry.REFUSAL
        return None

    def cmd_MEASURE(self, gcmd):
        refusal = self._refusal()
        if refusal is not None:
            raise gcmd.error(refusal)
        temperature = gcmd.get_float("NOZZLETEMP", 0., minval=0.)
        bed = gcmd.get_float("BEDTEMP", 0., minval=0.)
        nozzle = gcmd.get_float("NOZZLE", 0., minval=0.)
        if not temperature or not bed or not nozzle:
            raise gcmd.error(
                "Give the filament's first layer temperatures and the nozzle "
                "size, such as VO_MEASURE_Z_OFFSET NOZZLETEMP=220 BEDTEMP=60 "
                "NOZZLE=0.4")
        self.epoch = getattr(self.gcode, "abort_epoch", None)
        try:
            recipe = self._recipe(nozzle)
            spot = self._find_spot()
            self._prepare(bed)
            error = self._run(spot, recipe, temperature)
        except Cancelled:
            return
        except NotMeasured as e:
            raise gcmd.error("Z offset not measured: %s." % e)
        finally:
            self.printer.lookup_object("heaters").turn_off_all_heaters()
        # What the start G-code adds with G92 at this temperature.
        compensation = 0.
        if self._macro("_vo_printer", "start_z_compensation", 0):
            compensation = ((temperature - 130.) / 14. - 5.) / 100.
        gcmd.respond_info(
            "Z offset measured: %.3f mm (saved: %.3f mm). Nothing was changed."
            % (error - compensation + self._saved(ADJUSTMENT),
               self._saved("z_offset")))

    def _prepare(self, bed):
        probing = self._probing_temperature()
        self._script("M140 S%g" % bed, "M104 S%g" % probing, "G28", "G90",
                     "G1 Z20 F600",
                     "VO_WIPE_AND_SCRAPE_NOZZLE TARGET=%g" % probing,
                     "M106 S0", "VO_WAIT_BED S=%g" % bed, "_VO_LEAVE_CHUTE")
        if self.printer.lookup_object("z_tilt", None) is not None:
            self._script("Z_TILT_ADJUST", "M400")
        self._script("_VO_HOME_Z_FROM_SAFE_POINT")


def load_config(config):
    return MeasureZOffset(config)
