"""`vo-services phase-correction start|next` plans and analyses Valve Oil's phase correction runs for its Klipper module
(openspec/specs/phase-correction, "Measurement and analysis don't burden Klipper" and the reports). These drive
whole sessions as the module does, answering every run with a capture from scripts/phase_correction_simulate.py's
simulated printer, and read the actions, the profile, the reports and progress.json
(rust/vo-services/src/phase_correction/README.md)."""
from __future__ import annotations

import json

from installer.tests.interface.harness import Printer, Service, for_each_implementation
from scripts import phase_correction_simulate as sim

RESULTS = sim.RESULTS
SESSION = f"{sim.SESSIONS}/20261208-120000"
VERIFY = f"{sim.SESSIONS}/20261208-121500"
SPEEDS = [39.0, 97.5]


class PhaseCorrection:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.simulated = sim.SimulatedPrinter(seed=3)

    def call(self, *args: str):
        return Service(self.implementation, self.printer, *args).run(timeout=60)

    def action(self, *args: str) -> dict:
        result = self.call(*args)
        self.assertEqual(result.returncode, 0, result.stdout)
        lines = result.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, result.stdout)
        return json.loads(lines[0])

    def write_setup(self, session: str, value: dict) -> None:
        self.printer.write(f"{session}/setup.json", json.dumps(value))

    def drive(self, session: str, on_action=None) -> list[dict]:
        return sim.drive(lambda args: self.action(*args), self.printer.root, session, self.simulated, on_action)

    def calibrate(self) -> list[dict]:
        self.write_setup(SESSION, sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS))
        return self.drive(SESSION)

    def test_a_calibration_runs_inside_the_area_and_saves_a_profile_and_report(self) -> None:
        seen = []
        self.write_setup(SESSION, sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS))
        actions = self.drive(SESSION, seen.append)
        done = actions[-1]
        self.assertEqual(done["action"], "done", done)
        runs = [a for a in actions if a["action"] == "run"]
        self.assertEqual([a["run"] for a in runs], list(range(1, len(runs) + 1)))
        self.assertGreaterEqual(len(runs), 2 * 2 * 5)
        for a in runs:
            # every stroke inside the axis limits minus the margin and the calibration area
            for x, y in (a["start"], a["end"]):
                self.assertTrue(10.0 <= x <= 316.0 and 10.0 <= y <= 310.0, a)
            self.assertIn(a["speed"], SPEEDS)
            self.assertIn(a["kind"], ("probe", "check", "refine"))
            self.assertEqual(list(a["tables"]), ["stepper_x"])
            self.assertLess(a["cruise"][0], a["cruise"][1])
            self.assertEqual(a["progress"]["total"], 4)
        self.assertTrue(runs[0]["messages"][0].startswith("phase correction calibration: stepper_x 39,97.5 mm/s"))
        # a probe is a constant correction in both directions
        probe = next(a for a in runs if any(a["tables"]["stepper_x"]["pos"][h] for h in ("1", "2", "4")))
        tables = probe["tables"]["stepper_x"]
        self.assertEqual(tables["pos"], tables["neg"])
        self.assertTrue(all(len(t) <= 1 and (not t or t[0][0] == 0.0) for t in tables["pos"].values()))
        self.assertEqual(done["profile"], f"{RESULTS}/profile.json")
        self.assertEqual(done["report"], f"{RESULTS}/calibration-20261208-120000.json")
        self.assertEqual((done["accepted"], done["kept"]), (["stepper_x"], []))
        profile = json.loads(self.printer.read(f"{RESULTS}/profile.json"))
        self.assertEqual((profile["version"], profile["harmonics"]), (2, [1, 2, 4]))
        entry = profile["steppers"]["stepper_x"]
        self.assertEqual((entry["model"], entry["source"]), ("table", "20261208-120000"))
        self.assertTrue(any(entry["tables"]["pos"][h] for h in ("1", "2", "4")))
        report = json.loads(self.printer.read(f"{RESULTS}/calibration-20261208-120000.json"))
        self.assertEqual((report["format"], report["version"], report["source"]),
                         ("vo-phase-correction-calibration", 1, "valve-oil"))
        motor = report["motors"]["stepper_x"]
        self.assertEqual(motor["speeds"], SPEEDS)
        self.assertEqual(motor["tables"], entry["tables"])
        self.assertEqual(len(motor["points"]), 2 * 2 * 3)
        self.assertLess(motor["summary"]["change"], -0.5)
        self.assertEqual(len(report["runs"]), len(runs))
        progress = json.loads(self.printer.read(f"{RESULTS}/progress.json"))
        self.assertEqual((progress["done"], progress["total"], progress["current"]), (4, 4, None))
        self.assertEqual(len(progress["points"]), 12)
        # the captures are gone, only the session's own files stay
        self.assertEqual(sorted(p.name for p in self.printer.path(SESSION).iterdir()), ["setup.json", "state.json"])
        # the session is over
        again = self.action("next", SESSION, f"{SESSION}/run-1.vost")
        self.assertEqual(again, {"action": "fail", "message": "The session has ended.", "messages": []})

    def test_a_verification_compares_off_and_on_and_leaves_the_profile(self) -> None:
        self.assertEqual(self.calibrate()[-1]["action"], "done")
        before = self.printer.read(f"{RESULTS}/profile.json")
        profile = json.loads(before)
        self.write_setup(VERIFY, sim.setup("verify", "20261208-121500", motors=("stepper_x",), speeds=SPEEDS,
                                           profile=profile, seed=5, repeats=2))
        actions = self.drive(VERIFY)
        done = actions[-1]
        self.assertEqual(done["action"], "done", done)
        self.assertIsNone(done["profile"])
        runs = actions[:-1]
        self.assertEqual(len(runs), 2 * 2 * 2 * 2)
        for a in runs:
            if a["arm"] == "off":
                self.assertIsNone(a["tables"])
            else:
                self.assertEqual(a["tables"]["stepper_x"], profile["steppers"]["stepper_x"]["tables"])
        self.assertEqual(self.printer.read(f"{RESULTS}/profile.json"), before)
        report = json.loads(self.printer.read(f"{RESULTS}/verify-20261208-121500.json"))
        self.assertEqual((report["format"], report["arms"], report["repeats"]), ("vo-phase-correction-verify",
                                                                                 ["off", "on"], 2))
        motor = report["motors"]["stepper_x"]
        self.assertLess(motor["harmonic"]["total"]["change"], -0.5)
        self.assertEqual([c["speed"] for c in motor["harmonic"]["cells"]], SPEEDS)
        self.assertEqual(len(motor["spectra"]["edges"]), 101)
        self.assertEqual(len(motor["spectra"]["arms"]["on"][0]), 100)
        self.assertEqual(len(report["rows"]), 16)
        self.assertEqual(report["link"]["mcu"]["kind"], "USB")
        progress = json.loads(self.printer.read(f"{RESULTS}/progress.json"))
        self.assertEqual((progress["mode"], progress["done"], len(progress["runs"])), ("verify", 16, 16))

    def test_an_incomplete_capture_ends_the_session(self) -> None:
        self.write_setup(SESSION, sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS))
        first = self.action("start", SESSION)
        self.assertEqual(first["action"], "run")
        capture = f"{SESSION}/run-1.vost"
        self.printer.path(capture).write_bytes(self.simulated.capture(first, end=False))
        failed = self.action("next", SESSION, capture)
        self.assertEqual(failed["action"], "fail")
        self.assertIn("incomplete", failed["message"])
        self.assertFalse(self.printer.path(capture).exists())
        self.assertFalse(self.printer.path(f"{RESULTS}/profile.json").exists())
        self.assertFalse(any(p.name.startswith("calibration-") for p in self.printer.path(RESULTS).iterdir()))
        self.assertEqual(self.action("next", SESSION, capture)["message"], "The session has ended.")

    def test_a_capture_of_another_run_ends_the_session(self) -> None:
        self.write_setup(SESSION, sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS))
        first = self.action("start", SESSION)
        capture = f"{SESSION}/run-1.vost"
        self.printer.path(capture).write_bytes(self.simulated.capture(first, params={"run": 7}))
        failed = self.action("next", SESSION, capture)
        self.assertEqual(failed["action"], "fail")
        self.assertIn("isn't run 1", failed["message"])

    def test_a_bad_setup_is_refused_before_any_run(self) -> None:
        cases = (
            ({"harmonics": [4, 2]}, "harmonics"),
            ({"accel_rate": None}, "accel_rate"),
            ({"mode": "trim"}, "mode"),
            ({"center": [5.0, 162.0]}, "calibration centre X"),
            ({"speeds": [-5.0]}, "speeds"),
            ({"max_speed": 1.0}, "no usable calibration speed"),
        )
        for change, words in cases:
            with self.subTest(change=change):
                value = sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS)
                value.update(change)
                self.write_setup(SESSION, value)
                self.printer.path(f"{SESSION}/state.json").unlink(missing_ok=True)
                failed = self.action("start", SESSION)
                self.assertEqual(failed["action"], "fail")
                self.assertIn(words, failed["message"])
                self.assertEqual(self.action("next", SESSION, f"{SESSION}/run-1.vost")["message"],
                                 "The session has ended.")
        self.printer.write(f"{SESSION}/setup.json", "not json")
        self.assertIn("isn't JSON", self.action("start", SESSION)["message"])
        value = sim.setup("verify", "20261208-121500", motors=("stepper_x",), speeds=SPEEDS)
        self.write_setup(VERIFY, value)
        self.assertIn("no calibration to verify", self.action("start", VERIFY)["message"])

    def test_a_second_calibration_keeps_the_first_as_the_previous_profile(self) -> None:
        self.calibrate()
        first = json.loads(self.printer.read(f"{RESULTS}/profile.json"))
        self.simulated = sim.SimulatedPrinter(seed=9)
        self.printer.path(f"{SESSION}/state.json").unlink()
        self.write_setup(SESSION, sim.setup("calibrate", "20261208-120000", motors=("stepper_x",), speeds=SPEEDS,
                                            profile=first))
        self.assertEqual(self.drive(SESSION)[-1]["action"], "done")
        self.assertEqual(json.loads(self.printer.read(f"{RESULTS}/profile.prev.json")), first)
        self.assertNotEqual(json.loads(self.printer.read(f"{RESULTS}/profile.json"))["steppers"]["stepper_x"]["tables"],
                            first["steppers"]["stepper_x"]["tables"])

    def test_the_command_line(self) -> None:
        result = self.call("start")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)
        result = self.call("start", "/home/qidi/nowhere")
        self.assertEqual(result.returncode, 1)
        self.assertIn("doesn't exist", result.stdout)
        self.printer.write(f"{SESSION}/state.json", "{}")
        result = self.call("next", SESSION, f"{SESSION}/run-1.vost")
        self.assertEqual(result.returncode, 1)
        self.assertIn("state isn't readable", result.stdout)


for_each_implementation("phase-correction", globals(), PhaseCorrection)
