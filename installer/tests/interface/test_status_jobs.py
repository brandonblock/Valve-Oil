"""vo-status starts the installed bundle's Update now, Uninstall, and update check, one at a time, in their own sessions
with their records in ~/.cache/valve-oil/status/, so each finishes and is reported even if the service restarts; it runs
the Diagnostics check on the printer's logs; and it makes the support bundle. These run the service against a
temporary printer with a fake bootstrap.py in the bundle, a fake systemd-run that runs it as the test's user, and the
repository's Diagnostics checker, and check the commands, the files, and the answers."""
from __future__ import annotations

import io
import json
import os
import shutil
import signal
import subprocess
import time
import zipfile

from installer.runtime import valve_oil_status as status_file
from installer.tests.helpers import FIXTURES_ROOT
from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import (
    BOOTSTRAP,
    BUNDLE,
    ENROLLMENT,
    FIRMWARE_RECORD,
    LOGS,
    MANIFEST,
    PRINTER_DATA,
    STATE_DIR,
    STATUS_FILE,
    SYSTEMD_RUN,
    StatusCase,
)

JOB = f"{STATE_DIR}/job.json"
JOB_LOG = f"{STATE_DIR}/job.log"
JOB_RC = f"{STATE_DIR}/job.rc"
CHECK = f"{STATE_DIR}/check.json"
CHECK_LOG = f"{STATE_DIR}/check.log"
# ui/src/qidi/__tests__/vo-status.test.ts's job fixture, whose keys the page reads, with the kind.
JOB_KEYS = ["id", "kind", "state", "started_at", "finished_at", "log", "message", "run_id"]
JOB_RECORD_KEYS = ["id", "kind", "state", "started_at", "finished_at", "pid", "boot_id", "run_id"]
CHECK_RECORD_KEYS = ["id", "state", "started_at", "started", "finished_at", "error", "pid", "boot_id", "previous"]
TIMED_OUT = "The check didn't finish within 5 minutes and was stopped."


class Paths:
    def __init__(self, printer_data):
        self.printer_data_root = printer_data


class Jobs(StatusCase):
    def paths(self) -> Paths:
        return Paths(self.printer.path(PRINTER_DATA))

    def hold(self, **changes) -> None:
        self.printer.set_fake_state("bootstrap", {"hold": True, **changes})

    def release(self, **changes) -> None:
        self.printer.set_fake_state("bootstrap", {"hold": False, **changes})

    def job(self) -> dict:
        return self.status()["job"]

    def finished(self) -> dict:
        return self.wait_until(lambda: (job := self.job()) and job["state"] != "running" and job, "the job finishing")

    # ---- Update now ----

    def test_update_now_runs_the_bundles_update_as_root_once(self) -> None:
        self.installed()
        self.hold(output=["Downloading the latest Valve Oil release..."])
        self.start()
        self.assertEqual(self.post("/api/update-now", {"force": True}), (400, {"error": "Update now takes no options."}))
        status, body = self.post("/api/update-now")
        self.assertEqual(status, 202)
        job = body["job"]
        self.assertEqual(list(job), JOB_KEYS)
        self.assertEqual((job["kind"], job["state"], job["finished_at"], job["run_id"]), ("update_now", "running", None, None))
        self.assertEqual(len(job["id"]), 32)
        # As root through systemd-run, from the bundle, with the job's ID for the run to record; the shell around it
        # records the exit status, and the job runs in its own session.
        [call] = self.wait_until(lambda: self.printer.calls("systemd-run"), "the job's systemd-run")
        root = str(self.printer.root)
        self.assertEqual(call[1:len(SYSTEMD_RUN)], SYSTEMD_RUN[1:])
        rest = call[len(SYSTEMD_RUN):]
        self.assertEqual(rest[:3], [f"--working-directory={root}{BUNDLE}", f"--setenv=VO_STATUS_JOB={job['id']}",
                                    "--setenv=PYTHONUNBUFFERED=1"])
        self.assertEqual(self.python_command(rest[3:]),
                         ["/usr/bin/python3", "-I", "-S", f"{BOOTSTRAP}", "update-now", "--plain"])
        [run] = self.wait_until(self.runs, "the run")
        self.assertEqual(run["args"], ["update-now", "--plain"])
        self.assertEqual(run["env"], {"VO_STATUS_JOB": job["id"], "PYTHONUNBUFFERED": "1",
                                      "VO_STATUS_RC": f"{root}{JOB_RC}"})
        self.assertEqual(os.path.realpath(run["cwd"]), os.path.realpath(self.printer.path(BUNDLE)))
        record = self.read_json(JOB)
        self.assertEqual(list(record), JOB_RECORD_KEYS)
        self.assertEqual((record["id"], record["kind"], record["state"], record["boot_id"], record["run_id"]),
                         (job["id"], "update_now", "running", "boot-2", None))
        self.assertEqual(os.getsid(record["pid"]), record["pid"])
        self.assertEqual(self.printer.read(JOB).count(", "), len(record) - 1)
        body = self.wait_until(lambda: (status := self.status())["job"]["log"] and status, "the job's output")
        self.assertEqual((body["job"]["message"], body["busy"]), ("Downloading the latest Valve Oil release...", True))
        self.assertEqual(self.codes(body["update_now"]["blocked_by"]), ["run_in_progress"])
        self.assertEqual(self.post("/api/update-now"), (409, {
            "error": "Update now can't start: another update is still running.",
            "blocked_by": [{"code": "run_in_progress", "message": "another update is still running"}]}))
        self.assertEqual(self.post("/api/uninstall")[0], 409)
        self.assertEqual(len(self.printer.calls("systemd-run")), 1)

        # The job names its run once the run begins, and the run its install hands off to, such as a firmware update.
        data = self.read_json(STATUS_FILE) if self.exists(STATUS_FILE) else {"schema": 1}
        run_record = {"id": "run-1", "kind": "update_now", "state": "running", "step": "check", "step_label": "",
                      "started_at": "2026-11-23T08:00:00Z", "finished_at": None, "message": "", "resumed": False,
                      "pid": record["pid"], "boot_id": "boot-2", "job": job["id"]}
        self.write_json(STATUS_FILE, {**data, "run": run_record})
        self.assertEqual(self.job()["run_id"], "run-1")
        self.assertEqual(self.read_json(JOB)["run_id"], "run-1")
        self.write_json(STATUS_FILE, {**data, "run": {**run_record, "id": "run-2", "job": None}})
        self.assertEqual(self.job()["run_id"], "run-1")

        self.release(after=["Valve Oil is up to date."], status=0)
        job = self.finished()
        self.assertEqual((job["state"], job["message"]), ("succeeded", "Valve Oil is up to date."))
        self.assertEqual(self.printer.read(JOB_RC).strip(), "0")
        record = self.read_json(JOB)
        self.assertEqual(list(record), JOB_RECORD_KEYS)
        self.assertEqual(record["finished_at"], job["finished_at"])

    def test_a_job_that_fails_or_stops_says_so(self) -> None:
        self.start()
        self.release(output=["Klipper isn't ready."], status=3)
        self.post("/api/update-now")
        job = self.finished()
        self.assertEqual((job["state"], job["message"], job["log"]), ("failed", "Klipper isn't ready.",
                                                                       ["Klipper isn't ready."]))
        self.assertEqual(self.printer.read(JOB_RC).strip(), "3")
        # A job ended with its session leaves no exit status.
        self.hold()
        self.post("/api/update-now")
        [_, run] = self.wait_until(lambda: len(self.runs()) == 2 and self.runs(), "the second run")
        os.killpg(self.read_json(JOB)["pid"], signal.SIGKILL)
        job = self.finished()
        self.assertEqual((job["state"], job["message"]), ("failed", "The update stopped before it finished."))
        self.assertFalse(self.exists(JOB_RC))

    def test_a_job_outlives_a_restart_of_the_service_and_is_followed_again(self) -> None:
        self.hold(output=["Installing..."])
        self.start()
        job = self.post("/api/update-now")[1]["job"]
        self.wait_until(self.runs, "the run")
        self.restart()
        body = self.status()
        self.assertEqual((body["job"]["id"], body["job"]["state"], body["busy"]), (job["id"], "running", True))
        self.release(status=0)
        job = self.finished()
        self.assertEqual(job["state"], "succeeded")

    def test_uninstall_runs_the_installed_bundles_uninstall_once_the_printer_allows_it(self) -> None:
        self.start()
        # A print, or a QIDI firmware update that hasn't finished, comes first; a halted Klipper doesn't.
        self.moonraker.objects["print_stats"]["state"] = "printing"
        self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "fw-1", "state": "failed"})
        self.assertEqual(self.post("/api/uninstall"), (409, {
            "error": "Uninstall can't start: a print is running or paused; a QIDI firmware update hasn't finished; finish "
                     "it with Update now or ./install.sh first.",
            "blocked_by": [{"code": "printing", "message": "a print is running or paused"},
                           {"code": "firmware_update_pending", "message": "a QIDI firmware update hasn't finished; "
                                                                          "finish it with Update now or ./install.sh first"}]}))
        self.printer.path(FIRMWARE_RECORD).unlink()
        self.moonraker.objects["print_stats"]["state"] = "standby"
        self.moonraker.objects["webhooks"]["state"] = "error"
        self.assertEqual(self.status()["uninstall"], {"allowed": True, "blocked_by": []})
        for body, error in (({"keep_system_optimizations": "yes"}, 'Expected {} or {"keep_system_optimizations": true}.'),
                            ({"reboot": True}, 'Expected {} or {"keep_system_optimizations": true}.')):
            self.assertEqual(self.post("/api/uninstall", body), (400, {"error": error}))
        self.assertEqual(self.post("/api/uninstall", headers={"X-Valve-Oil": "x", "Content-Type": "application/json"})[0],
                         403)
        self.assertEqual(self.printer.calls("systemd-run"), [])
        # Kept optimizations need no restart; undoing them restarts the printer only if they need it.
        for number, (body, flag) in enumerate((({"keep_system_optimizations": True}, "--keep-system-optimizations"),
                                                ({}, "--reboot-host")), start=1):
            with self.subTest(flag=flag):
                self.hold()
                status, answer = self.post("/api/uninstall", body)
                self.assertEqual((status, answer["job"]["kind"], answer["job"]["state"]), (202, "uninstall", "running"))
                call = self.wait_until(lambda: len(calls := self.printer.calls("systemd-run")) == number and calls[-1],
                                       "the call")
                self.assertEqual(self.python_command(call[len(SYSTEMD_RUN) + 3:]),
                                 ["/usr/bin/python3", "-I", "-S", BOOTSTRAP, "uninstall", "--yes", "--plain", flag])
                status = self.status()
                self.assertEqual((status["busy"], status["job"]["kind"]), (True, "uninstall"))
                self.assertEqual(self.codes(status["uninstall"]["blocked_by"]), ["run_in_progress"])
                self.assertEqual(self.post("/api/update-now")[0], 409)
                self.wait_until(lambda: len(self.runs()) == len(self.printer.calls("systemd-run")), "the run")
                os.killpg(self.read_json(JOB)["pid"], signal.SIGKILL)
                job = self.finished()
                self.assertEqual((job["state"], job["message"]), ("failed", "The uninstall stopped before it finished."))
        self.assertEqual(self.read_json(JOB)["kind"], "uninstall")

    # ---- Check now ----

    def test_check_now_runs_one_check_that_only_looks_and_reports_how_it_ended(self) -> None:
        self.printer.write(ENROLLMENT, "1\n")
        self.hold(output=["Checking for updates..."])
        self.start()
        self.assertEqual(self.post("/api/check-now", {"now": True}), (400, {"error": "Check now takes no options."}))
        status, body = self.post("/api/check-now")
        self.assertEqual(status, 202)
        self.assertEqual(list(body), ["check_now"])
        self.assertEqual((body["check_now"]["allowed"], body["check_now"]["blocked_by"]),
                         (False, [{"code": "check_running", "message": "an update check is running"}]))
        self.assertEqual(body["check_now"]["last"]["state"], "running")
        self.assertEqual(list(body["check_now"]["last"]), ["state", "started_at", "finished_at", "error"])
        [run] = self.wait_until(self.runs, "the check")
        # The bundle's check, at the lowest priority, in its own session, whether or not automatic updates are on.
        self.assertEqual(run["args"], ["auto-update", "--run", "--check-only", "--plain"])
        self.assertEqual(run["env"]["PYTHONUNBUFFERED"], "1")
        self.assertEqual(os.path.realpath(run["cwd"]), os.path.realpath(self.printer.path(BUNDLE)))
        record = self.read_json(CHECK)
        self.assertEqual(list(record), CHECK_RECORD_KEYS)
        self.assertEqual((record["state"], record["boot_id"], record["previous"]), ("running", "boot-2", None))
        self.assertIsInstance(record["started"], float)
        self.assertEqual(os.getsid(record["pid"]), record["pid"])
        self.assertEqual(self.printer.calls("systemd-run"), [])
        status = self.status()
        self.assertTrue(status["check"]["running"])
        self.assertEqual(self.codes(status["check_now"]["blocked_by"]), ["check_running"])
        for action in ("update_now", "uninstall"):
            self.assertIn("check_running", self.codes(status[action]["blocked_by"]))
        self.assertEqual(self.post("/api/check-now"), (409, {
            "error": "The update check can't start: an update check is running.",
            "blocked_by": [{"code": "check_running", "message": "an update check is running"}]}))
        self.assertEqual(len(self.runs()), 1)

        # It published what it found: done, and the status's check holds the result. Between the check's end and the
        # service recording it, the dead process reads as failed, so wait for the record.
        status_file.record_check(self.paths(), enrolled=True, printer=status_file.PrinterInfo(), installed_release=None,
                                 pending=())
        self.release()
        last = self.wait_until(lambda: (last := self.status()["check_now"]["last"])["finished_at"] and last,
                               "the check finishing")
        self.assertEqual((last["state"], last["error"]), ("done", None))
        status = self.status()
        self.assertEqual((status["check"]["running"], status["check_now"]["allowed"], status["check"]["result"]),
                         (False, True, "ok"))
        published = self.read_json(STATUS_FILE)["check"]["at"]

        # One that ended without publishing failed, with its own last line as the reason.
        self.release(output=["Update check skipped because another installer run is in progress; the next check runs "
                             "after it.", "  "])
        self.post("/api/check-now")
        last = self.wait_until(lambda: (last := self.status()["check_now"]["last"])["finished_at"] and last,
                               "the second check finishing")
        self.assertEqual(last["state"], "failed")
        self.assertIn("another installer run", last["error"])
        self.assertEqual(self.read_json(CHECK)["previous"], published)
        # One that printed nothing stopped.
        self.release(output=[], status=1)
        self.post("/api/check-now")
        last = self.wait_until(lambda: (last := self.status()["check_now"]["last"])["finished_at"] and last,
                               "the third check finishing")
        self.assertEqual((last["state"], last["error"]), ("failed", "The check stopped before it finished."))
        # Each through nice and ionice, as the printer has both.
        checks = [call for call in self.printer.calls("nice") if BOOTSTRAP in " ".join(call)]
        self.assertEqual(len(checks), 3)
        self.assertEqual(checks[0][:7], ["nice", "-n", "19", "ionice", "-c", "3", checks[0][6]])
        self.assertEqual(self.python_command(checks[0][6:]), ["/usr/bin/python3", "-I", "-S", BOOTSTRAP, "auto-update",
                                                             "--run", "--check-only", "--plain"])

    def test_a_check_that_outlives_its_time_limit_is_stopped_with_everything_it_started(self) -> None:
        # A check started before the service restarted, more than 5 minutes ago, is stopped when the service finds it.
        check = subprocess.Popen(["/bin/sh", "-c", "sleep 60 & sleep 60"], start_new_session=True)
        self.addCleanup(lambda: check.poll() is None and os.killpg(check.pid, signal.SIGKILL))
        self.write_json(CHECK, {"id": "check-1", "state": "running", "started_at": "2026-11-23T08:00:00Z",
                                "started": time.time() - 400, "finished_at": None, "error": None, "pid": check.pid,
                                "boot_id": "boot-2", "previous": None})
        self.start()
        last = self.wait_until(lambda: (last := self.status()["check_now"]["last"])["finished_at"] and last,
                               "the check stopped")
        self.assertEqual((last["state"], last["error"]), ("failed", TIMED_OUT))
        self.assertEqual(check.wait(timeout=10), -signal.SIGTERM)
        # One that ended while the service was away, or from an earlier boot, isn't running.
        for record in ({"pid": 2 ** 22 + 1}, {"pid": os.getpid(), "boot_id": "boot-1"}):
            with self.subTest(record=record):
                self.service.stop()
                self.write_json(CHECK, {"id": "check-2", "state": "running", "started_at": "2026-11-23T08:00:00Z",
                                        "started": time.time(), "finished_at": None, "error": None, "boot_id": "boot-2",
                                        "previous": None, **record})
                self.start()
                last = self.status()["check_now"]["last"]
                self.assertEqual((last["state"], last["error"]), ("failed", "The check stopped before it finished."))
                self.assertEqual(self.read_json(CHECK)["state"], "failed")
        # A check still running in this boot is followed again until it ends.
        follow = subprocess.Popen(["/bin/sh", "-c", "sleep 0.5"], start_new_session=True)
        self.service.stop()
        self.write_json(CHECK, {"id": "check-3", "state": "running", "started_at": "2026-11-23T08:00:00Z",
                                "started": time.time(), "finished_at": None, "error": None, "pid": follow.pid,
                                "boot_id": "boot-2", "previous": None})
        self.start()
        self.assertEqual(self.status()["check_now"]["last"]["state"], "running")
        follow.wait()
        last = self.wait_until(lambda: (last := self.status()["check_now"]["last"])["finished_at"] and last,
                               "the followed check")
        self.assertEqual(last["state"], "failed")

    # ---- Diagnostics ----

    def test_diagnostics_check_the_logs_one_at_a_time_and_the_support_bundle_carries_the_report(self) -> None:
        self.installed()
        logs = self.printer.path(LOGS)
        logs.mkdir(parents=True)
        shutil.copy(FIXTURES_ROOT / "diagnostics/step-clock-offset.log", logs / "klippy.log")
        go = self.install_diagnostics(hold=True)
        self.start()
        idle = {"state": "idle", "since": None, "started_at": None, "finished_at": None, "error": None, "result": None,
                "report": None}
        self.assertEqual(self.get("/api/diagnostics"), (200, idle))
        self.assertEqual(self.post("/api/diagnostics", {"since": "week"}),
                         (400, {"error": 'Expected {"since": "all"}, "day", or "start".'}))
        self.assertEqual(self.post("/api/diagnostics", {"since": "all", "x": 1}),
                         (400, {"error": 'Expected {"since": "all"}, "day", or "start".'}))
        self.assertEqual(self.post("/api/diagnostics", {"since": "all"}, headers={"Content-Type": "application/json"})[0],
                         403)
        status, check = self.post("/api/diagnostics", {"since": "day"})
        self.assertEqual((status, list(check), check["state"], check["since"], check["finished_at"]),
                         (202, list(idle), "running", "day", None))
        self.assertEqual(self.post("/api/diagnostics", {"since": "all"}), (409, {"error": "A check is already running."}))
        go.touch()
        check = self.wait_until(lambda: (check := self.get("/api/diagnostics")[1])["state"] != "running" and check,
                                "the check")
        self.assertEqual(check["state"], "done", check.get("error"))
        self.assertEqual(list(check), list(idle))
        self.assertEqual({finding["id"] for finding in check["result"]["findings"]},
                         {"autofeed_rearmed_during_feed", "box_step_clock_offset", "unload_toolhead_sensor_stuck",
                          "qidi_error"})
        self.assertNotIn("report", check["result"])
        # The installed release (26.11.11.3) predates the fix, so the offset needs attention.
        offset = next(f for f in check["result"]["findings"] if f["id"] == "box_step_clock_offset")
        self.assertEqual(offset["severity"], "fault")
        self.assertTrue(check["report"].startswith("Printer details:\nValve Oil: 26.11.11.3\n"))
        self.assertEqual(self.printer.read(f"{STATE_DIR}/diagnostics.txt"), check["report"])
        self.assertEqual(self.read_json(f"{STATE_DIR}/diagnostics.json"), check)
        self.assertEqual(self.get("/api/diagnostics")[1], check)
        [call] = [call for call in self.printer.calls("nice") if "--json" in call]
        root = str(self.printer.root)
        self.assertEqual(call[:6], ["nice", "-n", "19", "ionice", "-c", "3"])
        self.assertEqual(self.python_command(call[6:]), [
            "/usr/bin/python3", "-I", f"{BUNDLE}/installer/runtime/diagnostics.py", "--json", "--report", "--since",
            "day", "--time-limit", "90", "--installed", "26.11.11.3", LOGS])
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        # The bundle's copy says when the check ran and on which release.
        bundled = zipfile.ZipFile(io.BytesIO(data)).read("valve-oil/diagnostics.txt").decode()
        dated, report = bundled.split("\n\n", 1)
        self.assertEqual(report, check["report"])
        self.assertRegex(dated, r"^\[This report is from the Diagnostics check that finished at "
                                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ, a minute or less before this support bundle was made, "
                                r"on Valve Oil 26\.11\.11\.3, the build installed now\.\]$")
        # A report from an earlier release says so.
        self.printer.write(f"{STATE_DIR}/diagnostics.txt", check["report"].replace("26.11.11.3", "26.11.10.1", 1))
        ran = time.time() - 3 * 86400 - 60
        os.utime(self.printer.path(f"{STATE_DIR}/diagnostics.txt"), (ran, ran))
        _, _, data = self.call("GET", "/api/support-bundle")
        dated = zipfile.ZipFile(io.BytesIO(data)).read("valve-oil/diagnostics.txt").decode().split("\n", 1)[0]
        self.assertTrue(dated.endswith(", 3 days before this support bundle was made, on Valve Oil 26.11.10.1. "
                                       "Valve Oil 26.11.11.3 is installed now.]"), dated)
        # A check that was running when the service stopped was interrupted.
        record = {**idle, "state": "running", "since": "all", "started_at": "2026-11-23T08:00:00Z"}
        self.write_json(f"{STATE_DIR}/diagnostics.json", record)
        self.restart()
        check = self.get("/api/diagnostics")[1]
        self.assertEqual((check["state"], check["error"], check["since"]), ("failed", "The check was interrupted.", "all"))
        self.assertIsNotNone(check["finished_at"])

    def test_a_diagnostics_check_that_fails_says_why(self) -> None:
        self.start()
        self.assertEqual(self.post("/api/diagnostics", {}), (409, {
            "error": "Valve Oil's installer is not in /home/qidi/valve-oil."}))
        self.printer.write(f"{BUNDLE}/installer/runtime/diagnostics.py",
                           "import sys\nprint('starting', file=sys.stderr)\nprint('no logs here', file=sys.stderr)\n"
                           "sys.exit(2)\n")
        status, check = self.post("/api/diagnostics", {})
        self.assertEqual((status, check["since"]), (202, "all"))
        check = self.wait_until(lambda: (check := self.get("/api/diagnostics")[1])["state"] != "running" and check,
                                "the check")
        self.assertEqual((check["state"], check["error"]), ("failed", "The check could not be run: no logs here"))
        self.printer.write(f"{BUNDLE}/installer/runtime/diagnostics.py", "print('{\"schema\": 2}')\n")
        self.post("/api/diagnostics", {"since": "start"})
        check = self.wait_until(lambda: (check := self.get("/api/diagnostics")[1])["state"] != "running" and check,
                                "the second check")
        self.assertEqual((check["state"], check["error"]),
                         ("failed", "The check could not be run: the checker's result wasn't one this service reads"))

    # ---- The support bundle ----

    def test_the_support_bundle_holds_the_newest_part_of_each_log(self) -> None:
        self.installed()
        self.write_json(MANIFEST, {"SOC": {"version": "01.01.06.02"}})
        logs = self.printer.path(LOGS)
        logs.mkdir(parents=True)
        big = "".join(f"line {number:07d}\n" for number in range(1_300_000))  # about 17 MB
        (logs / "klippy.log").write_text(big)
        (logs / "klippy.log.2026-11-15").write_text("yesterday\n")
        (logs / "klippy.log.2026-11-14").write_text("older\n")
        os.utime(logs / "klippy.log.2026-11-14", (1, 1))
        (logs / "moonraker.log").write_text("moonraker\n")
        (logs / "vo_box_link.log").symlink_to(logs / "moonraker.log")
        # Each installer run's own log: the newest install and uninstall logs and the USB hand-off's go in (#565).
        (logs / "valve-oil-install-20261205-031422.log").write_text("newest install\n")
        (logs / "valve-oil-install-20261130-001721.log").write_text("older install\n")
        os.utime(logs / "valve-oil-install-20261130-001721.log", (1, 1))
        (logs / "valve-oil-uninstall-20261205-031807.log").write_text("uninstall\n")
        (logs / "valve-oil-usb-handoff.log").write_text("hand-off\n")
        # The boot animation's log says whether it played, and so whether the display left the boot logo (#604).
        (logs / "vo_boot_animation.log").write_text("not played: the touchscreen app runs\n")
        self.printer.write(f"{STATE_DIR}/job.log", "update output\n")
        self.printer.write("/home/qidi/.cache/valve-oil/addons/job.log", "addon output\n")
        self.printer.write(f"{PRINTER_DATA}/.vo_klipper.json", '{"use": "qidi"}')
        self.printer.write(f"{PRINTER_DATA}/.vo_time_zone.json",
                           '{"original": "Etc/UTC", "source": "lookup", "zone": "America/Chicago"}\n')
        self.printer.path("/etc").mkdir(parents=True, exist_ok=True)
        self.printer.path("/etc/localtime").symlink_to("/usr/share/zoneinfo/America/Chicago")
        self.printer.write(f"{BUNDLE}/RELEASE_METADATA.yaml", 'package_version: "26.11.11.3"\n')
        self.fluidd_time_format()
        self.printer.write("/dev/kmsg", "6,0,0,-;Booting Linux\n6,9,28162856029,-;usb 2-1.3: USB disconnect, device "
                           "number 15\n SUBSYSTEM=usb\n6,10,28163000000,-;mmc1: new HS200 MMC card\n")
        status_file.record_check(self.paths(), enrolled=False, printer=status_file.PrinterInfo(id="max4"),
                                 installed_release="26.11.11.3", pending=())
        self.start()
        self.assertEqual(self.post("/api/support-bundle")[0], 405)
        status, headers, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        self.assertEqual((headers["content-type"], headers["cache-control"], int(headers["content-length"])),
                         ("application/zip", "no-store", len(data)))
        self.assertRegex(headers["content-disposition"],
                         r'^attachment; filename="valve-oil-support-max4-\d{8}T\d{6}Z\.zip"$')
        archive = zipfile.ZipFile(io.BytesIO(data))
        self.assertIsNone(archive.testzip())
        self.assertEqual(sorted(archive.namelist()), [
            "firmware_manifest.json", "logs/kernel-usb.log", "logs/klippy.log", "logs/klippy.log.2026-11-15",
            "logs/moonraker.log", "logs/valve-oil-install-20261205-031422.log",
            "logs/valve-oil-uninstall-20261205-031807.log", "logs/valve-oil-usb-handoff.log", "logs/vo_boot_animation.log",
            "memory-now.txt",
            "printer-details.txt", "valve-oil-status.json", "valve-oil/RELEASE_METADATA.yaml",
            "valve-oil/addon-change.log", "valve-oil/clock.json", "valve-oil/klipper-choice.json",
            "valve-oil/time-zone.json",
            "valve-oil/update-now.log"])
        self.assertEqual(archive.namelist()[:2], ["printer-details.txt", "valve-oil-status.json"])
        for info in archive.infolist():
            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
        status_body = json.loads(archive.read("valve-oil-status.json"))
        self.assertEqual(archive.read("valve-oil-status.json").decode(), json.dumps(status_body, indent=2) + "\n")
        self.assertEqual(status_body["printer"]["id"], "max4")
        self.assertEqual(archive.read("printer-details.txt").decode(), "\n".join((
            "Valve Oil: 26.11.11.3", "USB Boxes in box.cfg: no box.cfg", f"Kernel: {os.uname().release}",
            "Auto-updates: off", "Time zone: America/Chicago", "Clock: 12-hour, from the time zone (US)",
            "Klipper: QIDI's running, QIDI's selected; Valve Oil's Klipper not available", "zram: on")) + "\n")
        klippy = archive.read("logs/klippy.log").decode()
        self.assertTrue(klippy.startswith(f"[The start of this {len(big) // 1048576} MB file is left out.]\nline "))
        self.assertTrue(klippy.endswith("line 1299999\n"))
        kept = klippy.split("\n", 1)[1]
        self.assertTrue(big.endswith(kept))
        self.assertLessEqual(len(kept), 16 * 1024 * 1024)
        self.assertGreater(len(kept), 16 * 1024 * 1024 - 20)
        self.assertEqual(archive.read("logs/klippy.log.2026-11-15"), b"yesterday\n")
        self.assertEqual(archive.read("valve-oil/update-now.log"), b"update output\n")
        # The kernel's USB messages only, each with its time in UTC.
        kernel = archive.read("logs/kernel-usb.log").decode().splitlines()
        self.assertEqual(len(kernel), 2)
        self.assertTrue(kernel[0].startswith("Kernel messages about USB devices"))
        self.assertRegex(kernel[1], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ \[28162\.856029\] usb 2-1\.3: USB disconnect, "
                                    r"device number 15$")
        # Nothing is left behind in the service's folder.
        self.assertEqual(sorted(os.listdir(self.printer.path(STATE_DIR))), ["job.log"])


for_each_implementation("status", globals(), Jobs)
