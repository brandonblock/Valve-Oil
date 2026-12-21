# Bed mesh area and probe count for Valve Oil.
#
# The saved variables vo_bed_mesh_min, vo_bed_mesh_max, and
# vo_bed_mesh_probe_count, each a list of an X and a Y value, set
# [bed_mesh] mesh_min, mesh_max, and probe_count in the config Klipper has
# read, before the bed mesh is built. Klipper loads sections in the order they
# first appear, includes in place, and printer.cfg includes vo-macros/*.cfg,
# where this module's section is, long before [bed_mesh]. QIDI's package puts
# printer.cfg back to stock at every firmware update and keeps
# saved_variables.cfg, so the saved values outlast it. Unset, or None, leaves
# the configured value. A change applies at Klipper's next start.
#
# Klipper refuses to start on a mesh it can't build, and a probe point off the
# plate fails the print start that probes it, so the saved values are held to
# what the configured mesh allows:
# - The area stays inside the configured mesh_min and mesh_max, QIDI's area
#   unless the operator changed it, and spans at least MIN_SPAN mm each way.
#   A saved corner outside the area, or an area that would be too small, is
#   ignored for both corners.
# - Each probe count is a whole number Klipper takes for the configured
#   algorithm: 3 to 6 for lagrange, 4 to MAX_PROBE_COUNT for bicubic, or to
#   the configured count where that is more.
# - Klipper refuses points under 1 mm apart, after rounding down. Points
#   under MIN_SPACING apart leave the configured count, then the configured
#   area. At MIN_SPAN, a count within MAX_PROBE_COUNT is always far enough.
# An ignored value is logged, and the configured one is used.
#
# A round bed, or a relative_reference_index, zero_reference_position, or
# faulty_region that has to lie inside the mesh, leaves [bed_mesh] as
# configured, as does a [bed_mesh] Klipper loaded before this section.
#
# Its status is the configured values, the probe count limits, and the
# smallest side of the area, which Valve Oil UI and the VO screen offer the
# settings within, and under "mesh" the mesh_min, mesh_max, and probe_count
# Klipper uses, which the adaptive mesh (vo-macros/bed_mesh.cfg) adapts. It is
# empty when the settings can't apply.

import logging
import math

SECTION = "bed_mesh"
VARIABLES = {"mesh_min": "vo_bed_mesh_min", "mesh_max": "vo_bed_mesh_max",
             "probe_count": "vo_bed_mesh_probe_count"}
MAX_PROBE_COUNT = 11
MIN_SPACING = 2.
MIN_SPAN = MIN_SPACING * (MAX_PROBE_COUNT - 1)
# Klipper's lagrange takes at most 6 points a side; bicubic needs at least 4.
PROBE_COUNT_LIMITS = {"lagrange": (3, 6), "bicubic": (4, MAX_PROBE_COUNT)}
# Options that place something inside the mesh, which a smaller mesh or other
# point count could leave outside it.
INSIDE_MESH = ("mesh_radius", "relative_reference_index",
               "zero_reference_position")


def _pair(value, integer=False, configured=False):
    """A saved [x, y], or a configured "x,y", where one value counts for both
    as Klipper reads probe_count. None for anything else."""
    if configured:
        value = [part.strip() for part in value.split(",")]
    if not isinstance(value, (list, tuple)) or len(value) not in (
            (1, 2) if configured else (2,)):
        return None
    out = []
    for item in value:
        if isinstance(item, bool):
            return None
        try:
            number = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(number):
            return None
        if integer:
            if number != int(number):
                return None
            number = int(number)
        out.append(number)
    return out * 2 if len(out) == 1 else out


def _text(pair):
    return ",".join("%d" % v if v == int(v) else repr(float(v)) for v in pair)


def _grid_text(grid):
    return "%s points from %s to %s" % (
        "x".join(str(n) for n in grid[2]), _text(grid[0]), _text(grid[1]))


class BedMeshGrid:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.status = {}
        variables = {}
        if config.has_section("save_variables"):
            save_vars = self.printer.load_object(config, "save_variables")
            variables = getattr(save_vars, "allVariables", None) or {}
        self._apply(config.fileconfig, variables)

    def get_status(self, eventtime=None):
        return self.status

    def _configured(self, fileconfig):
        """The configured mesh_min, mesh_max, probe_count, and algorithm, or
        None, logged, when the settings can't apply."""
        if not fileconfig.has_section(SECTION):
            logging.info("vo_bed_mesh_grid: no [%s]; left alone", SECTION)
            return None
        if self.printer.lookup_object(SECTION, None) is not None:
            logging.warning("vo_bed_mesh_grid: [%s] loaded before"
                            " [vo_bed_mesh_grid]; left as configured", SECTION)
            return None
        options = fileconfig.options(SECTION)
        inside = [o for o in options
                  if o in INSIDE_MESH or o.startswith("faulty_region_")]
        if inside:
            logging.info("vo_bed_mesh_grid: [%s] sets %s; left as configured",
                         SECTION, ", ".join(inside))
            return None
        get = lambda option: fileconfig.get(SECTION, option, fallback=None)
        configured = {"mesh_min": _pair(get("mesh_min") or "",
                                        configured=True),
                      "mesh_max": _pair(get("mesh_max") or "",
                                        configured=True),
                      "probe_count": _pair(get("probe_count") or "3",
                                           integer=True, configured=True)}
        algorithm = (get("algorithm") or "lagrange").strip().lower()
        if None in configured.values() or algorithm not in PROBE_COUNT_LIMITS:
            logging.info("vo_bed_mesh_grid: [%s] isn't a rectangular mesh"
                         " this reads; left as configured", SECTION)
            return None
        return configured, algorithm

    def _apply(self, fileconfig, variables):
        found = self._configured(fileconfig)
        if found is None:
            return
        configured, algorithm = found
        low, high = PROBE_COUNT_LIMITS[algorithm]
        if algorithm == "bicubic":
            high = max([high] + configured["probe_count"])
        self.status = dict(configured, probe_count_limits=[low, high],
                           min_span=MIN_SPAN)
        saved = {}
        for option, name in VARIABLES.items():
            value = variables.get(name)
            if value is None:
                continue
            pair = _pair(value, integer=option == "probe_count")
            if pair is None or option == "probe_count" and not all(
                    low <= n <= high for n in pair):
                logging.warning("vo_bed_mesh_grid: %s=%r is not used; [%s]"
                                " keeps %s: %s", name, value, SECTION, option,
                                _text(configured[option]))
                continue
            saved[option] = pair
        area = [saved.get(option, configured[option])
                for option in ("mesh_min", "mesh_max")]
        lowest, highest = configured["mesh_min"], configured["mesh_max"]
        if ("mesh_min" in saved or "mesh_max" in saved) and not all(
                lowest[i] <= area[0][i] and area[1][i] <= highest[i]
                and area[1][i] - area[0][i] >= MIN_SPAN for i in (0, 1)):
            logging.warning("vo_bed_mesh_grid: the saved mesh area %s to %s"
                            " is not inside %s to %s at %g mm or more a side;"
                            " [%s] keeps its area", _text(area[0]),
                            _text(area[1]), _text(lowest), _text(highest),
                            MIN_SPAN, SECTION)
            saved.pop("mesh_min", None)
            saved.pop("mesh_max", None)
        # A saved count, then a saved area, gives way to the configured one
        # until the points are far enough apart.
        for dropped in (("probe_count",), ("mesh_min", "mesh_max")):
            grid = [saved.get(option, configured[option])
                    for option in ("mesh_min", "mesh_max", "probe_count")]
            if all(grid[1][i] - grid[0][i] >= MIN_SPACING * (grid[2][i] - 1)
                   for i in (0, 1)):
                break
            if any(option in saved for option in dropped):
                logging.warning("vo_bed_mesh_grid: %s puts probe points under"
                                " %g mm apart; [%s] keeps its %s",
                                _grid_text(grid), MIN_SPACING, SECTION,
                                " and ".join(dropped))
                for option in dropped:
                    saved.pop(option, None)
        for option, pair in saved.items():
            fileconfig.set(SECTION, option, _text(pair))
            logging.info("vo_bed_mesh_grid: [%s] %s: %s (%s in the config)",
                         SECTION, option, _text(pair),
                         _text(configured[option]))
        self.status["mesh"] = {option: saved.get(option, configured[option])
                               for option in VARIABLES}


def load_config(config):
    return BedMeshGrid(config)
