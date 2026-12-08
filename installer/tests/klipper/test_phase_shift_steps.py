"""Valve Oil's Klipper changes a corrected motor's steps only where phase correction asks, as batch-mode step streams.

The phase correction filter (klipper/klippy/chelper/phase_shift.c, test_phase_shift.py) shifts when step pulses land.
These tests run this tree's Klipper in batch mode (`klippy.py -o`) on a Plus 5-like CoreXY config with input shaping,
and decode the step streams it would send. A test module (fixtures/phase_shift/vo_test_phase_shift.py) installs the
filter through MCU_stepper.set_position_filter() and mutes it for homing moves as a phase correction module must.
- zero tables at a 2 us step compression error give the same stream as no filter at 2 us
- removing the filter gives the stream of a stepper that never had one
- a constant H4 table shifts the steps, and keeps doing so after SET_INPUT_SHAPER, SET_KINEMATIC_POSITION and FORCE_MOVE
- homing and probing moves are unshifted with the filter muted, and the moves after them are shifted again
Batch mode needs Linux (the C helper uses Linux headers), a C compiler, cffi and greenlet, as on the printers."""
from __future__ import annotations

import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from installer.tests.helpers import FIXTURES_ROOT, REPO_ROOT

KLIPPY = REPO_ROOT / "klipper/klippy"
TEST_MODULE = FIXTURES_ROOT / "phase_shift/vo_test_phase_shift.py"
CLOCK_FREQ = 168000000
MISSING = [name for name in ("cffi", "greenlet", "serial") if importlib.util.find_spec(name) is None]
CAN_RUN = sys.platform.startswith("linux") and shutil.which("gcc") is not None and not MISSING
WHY_NOT = "batch mode needs Linux, gcc, cffi, greenlet and pyserial"
STEP_DIST = 39. / 200 / 32      # the Plus 5's X/Y: rotation_distance 39, 32 microsteps

COMMANDS = [
    "allocate_oids count=%c", "clear_shutdown", "config_digital_out oid=%c pin=%u value=%c default_value=%c "
    "max_duration=%u", "config_endstop oid=%c pin=%c pull_up=%c", "config_stepper oid=%c step_pin=%c dir_pin=%c "
    "invert_step=%c step_pulse_ticks=%u", "config_trsync oid=%c", "debug_nop", "emergency_stop",
    "endstop_home oid=%c clock=%u sample_ticks=%u sample_count=%c rest_ticks=%u pin_value=%c trsync_oid=%c "
    "trigger_reason=%c", "endstop_query_state oid=%c", "finalize_config crc=%u", "get_clock", "get_config",
    "get_uptime", "identify offset=%u count=%c", "queue_digital_out oid=%c clock=%u on_ticks=%u",
    "queue_step oid=%c interval=%u count=%hu add=%hi", "reset", "reset_step_clock oid=%c clock=%u",
    "set_digital_out pin=%u value=%c", "set_digital_out_pwm_cycle oid=%c cycle_ticks=%u",
    "set_next_step_dir oid=%c dir=%c", "stepper_get_position oid=%c",
    "stepper_stop_on_trigger oid=%c trsync_oid=%c", "trsync_set_timeout oid=%c clock=%u",
    "trsync_start oid=%c report_clock=%u report_ticks=%u expire_reason=%c", "trsync_trigger oid=%c reason=%c",
    "update_digital_out oid=%c value=%c",
]
RESPONSES = [
    "clock clock=%u", "config is_config=%c crc=%u is_shutdown=%c move_count=%hu",
    "endstop_state oid=%c homing=%c next_clock=%u pin_value=%c", "identify_response offset=%u data=%.*s",
    "is_shutdown static_string_id=%hu", "shutdown clock=%u static_string_id=%hu", "starting",
    "stats count=%u sum=%u sumsq=%u", "stepper_position oid=%c pos=%i",
    "trsync_state oid=%c can_trigger=%c trigger_reason=%c clock=%u", "uptime high=%u clock=%u",
]

CONFIG = """
[mcu]
serial: /dev/null

[printer]
kinematics: corexy
max_velocity: 600
max_accel: 20000
max_z_velocity: 20
max_z_accel: 500
square_corner_velocity: 8

[stepper_x]
step_pin: PC14
dir_pin: !PC13
enable_pin: !PC15
microsteps: 32
rotation_distance: 39
endstop_pin: PB8
position_min: -7
position_endstop: 325
position_max: 326
homing_speed: 50
homing_retract_dist: 0
homing_positive_dir: True

[stepper_y]
step_pin: PB4
dir_pin: PB3
enable_pin: !PB5
microsteps: 32
rotation_distance: 39
endstop_pin: PC0
position_min: -5
position_endstop: -3
position_max: 340
homing_speed: 50
homing_retract_dist: 0
homing_positive_dir: False

[stepper_z]
step_pin: PC10
dir_pin: !PA15
enable_pin: !PC11
microsteps: 128
rotation_distance: 4
endstop_pin: PA0
position_endstop: 0
position_max: 310
position_min: -5

[probe]
pin: PA1
z_offset: 0
speed: 5

[input_shaper]
shaper_type_x: ei
shaper_freq_x: 72.4
shaper_type_y: mzv
shaper_freq_y: 49.4

[force_move]
enable_force_move: True

[vo_test_phase_shift]
"""

# Moves at speeds inside and above the correction's range, a reversal, diagonal moves that run one CoreXY motor only,
# and the commands that replace the stepper's kinematics.
MOVES = """
G1 X150 Y60 F6000
G1 X240 Y240 F5700
G1 X60 Y240 F3000
G1 X150 Y150 F18000
G1 X200 Y200 F1200
G1 X150 Y150 F1200
"""


def gcode(setup: str, body: str) -> str:
    return ("SET_KINEMATIC_POSITION X=150 Y=150 Z=10\nG90\nG4 P100\n" + setup + "\n" + body
            # Batch mode may exit before the last steps are written; a dwell keeps them in the output
            + "\nM400\nG4 P3000\nM400\n")


def make_dictionary() -> dict:
    pins = {f"P{port}0": [i * 16, 16] for i, port in enumerate("ABCDEFGH")}
    return {"version": "vo-test", "build_versions": "", "app": "Klipper", "license": "GNU GPLv3",
            "commands": {fmt: i + 10 for i, fmt in enumerate(COMMANDS)},
            "responses": {fmt: i + 80 for i, fmt in enumerate(RESPONSES)},
            "config": {"CLOCK_FREQ": CLOCK_FREQ, "MCU": "stm32f401xc", "STATS_SUMSQ_BASE": 256,
                       "STEPPER_STEP_BOTH_EDGE": 1, "RECEIVE_WINDOW": 192},
            "enumerations": {"pin": pins}}


class Tree:
    """A test copy of klipper/klippy with the test module, whose C helper builds on its first run."""

    def __init__(self, root: Path):
        self.root = root
        shutil.copytree(KLIPPY, root / "klippy", ignore=shutil.ignore_patterns("c_helper.so", "__pycache__"))
        shutil.copy(TEST_MODULE, root / "klippy/extras/vo_test_phase_shift.py")
        # klippy.py imports QIDI's compiled box_detect and pyudev, which this configuration doesn't use
        (root / "klippy/extras/box_detect.py").write_text("")
        (root / "klippy/pyudev.py").write_text("")
        (root / "printer.cfg").write_text(CONFIG)
        (root / "mcu.dict").write_text(json.dumps(make_dictionary()))
        self.runs = 0

    def run(self, text: str) -> tuple[dict, str, str]:
        """Run G-code. Returns ({step pin: [(clock, dir)]}, every command sent in order, the log)."""
        self.runs += 1
        name = f"run{self.runs}"
        (self.root / f"{name}.gcode").write_text(text)
        serial, log = self.root / f"{name}.serial", self.root / f"{name}.log"
        # Batch mode can exit before a large output is fully written. A complete one ends with the motor-off commands
        # sent at exit, so a cut one is run again.
        for _ in range(5):
            # klippy appends to its log, and a run again must not count the cut run's lines.
            log.unlink(missing_ok=True)
            result = subprocess.run([sys.executable, "klippy/klippy.py", "printer.cfg", "-i", f"{name}.gcode",
                                     "-o", str(serial), "-d", "mcu.dict", "-l", str(log)],
                                    cwd=self.root, capture_output=True, text=True, timeout=600)
            log_text = log.read_text() if log.exists() else ""
            if result.returncode or re.search(r"Invalid sequence|stepcompress o=|Internal error|Traceback", log_text):
                raise AssertionError(
                    f"klippy failed ({result.returncode}):\n{result.stderr[-3000:]}\n{log_text[-5000:]}")
            dump = subprocess.run([sys.executable, "klippy/parsedump.py", "mcu.dict", str(serial)], cwd=self.root,
                                  capture_output=True, text=True, check=True).stdout
            if dump.rstrip().splitlines()[-1].startswith("queue_digital_out"):
                return decode_steps(dump), dump, log_text
        raise AssertionError(f"{name}'s output was cut short five times")


def by_oid(dump: str) -> dict:
    """Each stepper's commands in order: the step output. How different objects' commands interleave, and the clocks
    of other objects' commands, can depend on host timing in batch mode, so they aren't compared.
    stepper_stop_on_trigger names a stepper but goes out on the trsync's queue when a homing move starts, so where it
    lands among the stepper's step commands depends on how far step generation had got. Those are kept apart, in order,
    under ("stop", oid)."""
    steppers = set(int(m) for m in re.findall(r"config_stepper oid=(\d+)", dump))
    out: dict = {}
    for line in dump.splitlines():
        m = re.search(r"\boid=(\d+)", line)
        if m and int(m.group(1)) in steppers:
            oid = int(m.group(1))
            key = ("stop", oid) if "stepper_stop_on_trigger" in line else oid
            out.setdefault(key, []).append(line.strip())
    return out


def decode_steps(dump: str) -> dict:
    """Step clocks and directions per step pin, decoded as the MCU runs queue_step."""
    pins, clocks, dirs, steps = {}, {}, {}, {}
    for line in dump.splitlines():
        m = re.match(r"\s*(?:\S+\s+)?(config_stepper|reset_step_clock|set_next_step_dir|queue_step) (.*)", line)
        if not m:
            continue
        kv = dict(item.split("=", 1) for item in m.group(2).split())
        oid = int(kv["oid"])
        if m.group(1) == "config_stepper":
            pins[oid] = kv["step_pin"]
            steps[kv["step_pin"]] = []
        elif m.group(1) == "reset_step_clock":
            clocks[oid] = int(kv["clock"])
        elif m.group(1) == "set_next_step_dir":
            dirs[oid] = int(kv["dir"])
        else:
            interval, count, add = int(kv["interval"]), int(kv["count"]), int(kv["add"])
            add = add - 65536 if add >= 32768 else add
            clock = clocks.get(oid, 0)
            for _ in range(count):
                clock += interval
                steps[pins[oid]].append((clock, dirs.get(oid, 0)))
                interval += add
            clocks[oid] = clock
    return steps


@unittest.skipUnless(CAN_RUN, WHY_NOT)
class PhaseShiftStepsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tree = Tree(Path(cls.tmp.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def run_gcode(self, setup: str, body: str = MOVES) -> dict:
        return self.tree.run(gcode(setup, body))[0]

    def at(self, value: float, *, h=4, mag=0.004, stepper="stepper_x") -> str:
        return (f"TEST_MAX_ERROR STEPPER={stepper} VALUE={value}\n"
                f"TEST_PHASE_SHIFT STEPPER={stepper} H={h} MAG={mag} PHA=0.3 MSCNT=100")

    def assert_same_travel(self, a: list, b: list) -> None:
        """The same net travel. Where a shift moves a turnaround across a microstep boundary, the stream gains or loses
        a step pair, as upstream's wrapper does."""
        self.assertEqual(sum(1 if d else -1 for _, d in a), sum(1 if d else -1 for _, d in b))
        self.assertLessEqual(abs(len(a) - len(b)), 8 + len(b) // 50000)

    def test_zero_tables_at_2us_match_no_filter_at_2us(self) -> None:
        two_us = "TEST_MAX_ERROR STEPPER=stepper_x VALUE=0.000002\nTEST_MAX_ERROR STEPPER=stepper_y VALUE=0.000002"
        plain, plain_commands, _ = self.tree.run(gcode(two_us + "\nTEST_FLUSH", MOVES))
        zero, zero_commands, _ = self.tree.run(gcode(
            two_us + "\nTEST_PHASE_SHIFT STEPPER=stepper_x MAG=0\nTEST_PHASE_SHIFT STEPPER=stepper_y MAG=0", MOVES))
        self.assertGreater(len(plain["PC14"]), 10000)
        self.assertEqual(zero, plain)
        self.assertEqual(by_oid(zero_commands), by_oid(plain_commands))

    def test_removed_filter_matches_no_filter(self) -> None:
        plain, plain_commands, _ = self.tree.run(gcode("TEST_FLUSH\nTEST_FLUSH", MOVES))
        removed, removed_commands, _ = self.tree.run(gcode(
            "TEST_PHASE_SHIFT STEPPER=stepper_x MAG=0.004\nTEST_PHASE_SHIFT STEPPER=stepper_x OFF=1", MOVES))
        self.assertEqual(removed, plain)
        self.assertEqual(by_oid(removed_commands), by_oid(plain_commands))

    def test_h4_table_shifts_the_steps_through_kinematics_changes(self) -> None:
        body = (MOVES + "SET_INPUT_SHAPER SHAPER_FREQ_X=60 SHAPER_TYPE_X=zv\n" + MOVES
                + "SET_KINEMATIC_POSITION X=150 Y=150 Z=10\n" + MOVES
                + "FORCE_MOVE STEPPER=stepper_x DISTANCE=20 VELOCITY=60\nSET_KINEMATIC_POSITION X=150 Y=150 Z=10\n"
                + MOVES)
        zero = self.run_gcode(self.at(0.000002, mag=0.), body)
        shifted = self.run_gcode(self.at(0.000002), body)
        for pin in ("PC14", "PB4", "PC10"):
            self.assert_same_travel(shifted[pin], zero[pin])
        self.assertEqual(shifted["PB4"], zero["PB4"])   # only stepper_x has a filter
        delta = [(a - b) / CLOCK_FREQ for a, b in align(shifted["PC14"], zero["PC14"])]
        # 4 um at up to 150 mm/s of motor speed moves steps by tens of microseconds, in every part of the G-code
        for i in range(4):
            part = delta[i * len(delta) // 4:(i + 1) * len(delta) // 4]
            self.assertGreater(max(abs(d) for d in part), 0.000015)

    def test_homing_and_probing_moves_are_not_shifted(self) -> None:
        # Batch mode takes the print time after homing from the host clock, so runs are compared by step intervals.
        # One G28 homes X, then Y (QIDI's CoreXY homing ran only the last axis given).
        homing = "G28 X Y\n" + MOVES + "PROBE\n" + MOVES
        runs = []
        for mag in (0.004, 0.):
            setup = self.at(0.000002, mag=mag) + "\n" + self.at(0.000002, mag=mag, stepper="stepper_y")
            steps, _, log = self.tree.run(gcode(setup, homing))
            # the step generation times at mute and at unmute, around each homing move
            muted = [(float(a) * CLOCK_FREQ, float(b) * CLOCK_FREQ)
                     for a, b in re.findall(r"vo_test_phase_shift muted ([\d.]+) ([\d.]+)", log)]
            self.assertEqual(len(muted), 3)     # two homing moves and the probing move
            runs.append((steps, muted))
        (steps, muted), (zero, zero_muted) = runs
        for pin in ("PC14", "PB4"):
            homing_steps = [s for s in steps[pin] if any(a <= s[0] <= b for a, b in muted)]
            zero_homing = [s for s in zero[pin] if any(a <= s[0] <= b for a, b in zero_muted)]
            # both homing moves, each over 300 mm at 50 mm/s (the probing move is Z only)
            self.assertGreater(len(homing_steps), 100000)
            self.assertEqual(intervals(homing_steps), intervals(zero_homing))
            # the moves after homing are shifted again
            after = [s for s in steps[pin] if s[0] > muted[-1][1]]
            zero_after = [s for s in zero[pin] if s[0] > zero_muted[-1][1]]
            self.assertGreater(len(after), 10000)
            self.assert_same_travel(after, zero_after)
            self.assertNotEqual(intervals(after), intervals(zero_after))


def stretches(steps: list) -> list:
    """(start, end) indexes of the runs of steps in one direction."""
    out, start = [], 0
    for i in range(1, len(steps) + 1):
        if i == len(steps) or steps[i][1] != steps[start][1]:
            out.append((start, i))
            start = i
    return out


def align(a: list, b: list) -> list:
    """Pairs of step clocks of two streams with the same direction changes. A run that is a step or two longer has its
    extra steps at either end, so each run is paired at the offset where the clocks agree best."""
    sa, sb = stretches(a), stretches(b)
    assert len(sa) == len(sb), (len(sa), len(sb))
    pairs = []
    for (a0, a1), (b0, b1) in zip(sa, sb):
        n = min(a1 - a0, b1 - b0)
        assert abs((a1 - a0) - (b1 - b0)) <= 2
        best = min(((sum(abs(a[a0 + oa + i][0] - b[b0 + ob + i][0]) for i in range(n)), oa, ob)
                    for oa in range(a1 - a0 - n + 1) for ob in range(b1 - b0 - n + 1)))
        pairs += [(a[a0 + best[1] + i][0], b[b0 + best[2] + i][0]) for i in range(n)]
    return pairs


def intervals(steps: list) -> list:
    return [(b[0] - a[0], b[1]) for a, b in zip(steps, steps[1:])]


if __name__ == "__main__":
    unittest.main()
