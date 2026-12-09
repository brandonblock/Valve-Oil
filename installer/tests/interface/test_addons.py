"""vo-addons lists Valve Oil's add-ons and installs, updates, relinks, and removes them by running the package's
addons.sh as root, one change at a time, for Valve Oil UI's Settings page behind nginx's /vo-addons/ (openspec/specs/
optional-addons). These run the service as systemd does, listening on 127.0.0.1:7131, with a fake addons.sh, a fake
systemd-run that runs it as the test's user, and a fake Moonraker, and check its answers' status, headers, and bytes,
the commands it runs, and the job files it keeps."""
from __future__ import annotations

import json
import os
import signal
import socket

from installer.tests.interface.addons_printer import (
    ADDONS_SH,
    BUNDLE,
    LISTED,
    MANIFEST,
    POST_HEADERS,
    STATE_DIR,
    AddonsCase,
    entry,
)
from installer.tests.interface.harness import for_each_implementation, port

# The keys of ui/src/qidi/__tests__/vo-addons.test.ts's fixtures, which the page reads.
LIST_KEYS = {"busy", "printer_busy", "addons", "job"}
JOB_KEYS = {"id", "addon", "action", "state", "started", "finished", "message", "log"}
SYSTEMD_RUN = ["systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--property=KillMode=process",
               "--setenv=PYTHONUNBUFFERED=1"]


class Addons(AddonsCase):
    def lists(self) -> int:
        return len([call for call in self.printer.calls("addons.sh") if call[1:2] == ["list"]])

    def job_call(self) -> list[str]:
        [call] = self.wait_until(lambda: self.printer.calls("systemd-run"), "the job's systemd-run")
        return call

    def hold_jobs(self) -> None:
        state = self.printer.fake_state("addons.sh")
        self.printer.set_fake_state("addons.sh", {**state, "hold": True})

    def release_jobs(self, **changes) -> None:
        state = self.printer.fake_state("addons.sh")
        self.printer.set_fake_state("addons.sh", {**state, "hold": False, **changes})

    # ---- The list ----

    def test_the_list_is_addons_sh_list_with_the_state_of_the_printer_and_the_job(self) -> None:
        self.start()
        status, headers, data = self.call("GET", "/api/addons")
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "application/json")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(int(headers["content-length"]), len(data))
        body = json.loads(data)
        self.assertEqual(set(body), LIST_KEYS)
        self.assertEqual((body["busy"], body["printer_busy"], body["job"]), (False, False, None))
        # Each entry as addons.sh listed it, with its status: None unless installed and probed.
        self.assertEqual([item["id"] for item in body["addons"]], [item["id"] for item in LISTED])
        self.assertEqual(body["addons"][0], {**LISTED[0], "status": None})
        self.assertEqual(list(body["addons"][0])[-1], "status")
        # nginx strips /vo-addons/; the path's slashes and query don't matter.
        self.assertEqual(self.get("/api/addons/?x=1"), (200, body))
        self.assertEqual(self.get("//api//addons"), (200, body))
        self.assertEqual(self.printer.calls("addons.sh"), [["addons.sh", "list", "--json"]])

    def test_python_float_and_unicode_bytes_are_kept(self) -> None:
        listed = [entry("octoeverywhere", description="Fernzugriff über “OctoEverywhere”", size=1.5e-05,
                        rank=10 ** 17, ratio=2.0)]
        self.printer.set_fake_state("addons.sh", {"list": {"addons": listed}})
        self.start()
        _, _, data = self.call("GET", "/api/addons")
        self.assertIn(b'"description": "Fernzugriff \\u00fcber \\u201cOctoEverywhere\\u201d"', data)
        self.assertIn(b'"size": 1.5e-05, "rank": 100000000000000000, "ratio": 2.0', data)

    def test_a_list_that_fails_is_reported_and_an_earlier_one_kept(self) -> None:
        self.printer.set_fake_state("addons.sh", {"list_status": 3, "list_error": "runtime broke"})
        self.start()
        self.assertEqual(self.get(), (200, {"busy": False, "printer_busy": False, "addons": [], "job": None,
                                            "error": "Valve Oil's add-on list could not be read."}))
        self.printer.set_fake_state("addons.sh", {"list": "not json"})
        os.utime(self.printer.path(MANIFEST), (1, 1))
        self.wait_until(lambda: self.get() and self.lists() >= 2, "a reload")
        self.assertEqual(self.wait_until(lambda: (body := self.get()[1]) and body.get("error") and body, "the error"),
                         {"busy": False, "printer_busy": False, "addons": [], "job": None,
                          "error": "Valve Oil's add-on list could not be read."})
        self.printer.set_fake_state("addons.sh", {"list": {"addons": LISTED[:1]}})
        os.utime(self.printer.path(MANIFEST), (2, 2))
        body = self.wait_until(lambda: (body := self.get()[1]) and body["addons"] and body, "the new list")
        self.assertNotIn("error", body)
        # A later failure keeps the list it had, with the error.
        self.printer.set_fake_state("addons.sh", {"list_status": 1})
        os.utime(self.printer.path(MANIFEST), (3, 3))
        body = self.wait_until(lambda: (body := self.get()[1]) and "error" in body and body, "the error again")
        self.assertEqual([item["id"] for item in body["addons"]], ["octoeverywhere"])

    def test_the_list_is_read_again_when_what_it_reads_changes(self) -> None:
        self.start()
        self.get()
        self.get()
        self.assertEqual(self.lists(), 1)
        changes = (
            lambda: os.utime(self.printer.path(MANIFEST), (5, 5)),
            lambda: self.printer.path("/home/qidi/vo-addons/tailscale").mkdir(),
            lambda: self.printer.write("/home/qidi/vo-addons/tailscale/.vo-addon.json", "{}"),
            lambda: self.printer.write("/etc/systemd/system/vo-tailscale.service", ""),
            lambda: self.printer.write("/home/qidi/octoeverywhere-env", ""),
        )
        for number, change in enumerate(changes, start=2):
            change()
            # A load already running when the change landed read what it depends on before it, so the next request
            # starts another.
            self.wait_until(lambda: self.get() and self.lists() >= number, f"reload {number}")

    def test_the_list_is_kept_across_starts_until_what_it_reads_changes(self) -> None:
        # addons.sh list takes seconds of the printer's CPU, so a start doesn't run it when the list kept from the last
        # start was made from what is on disk now.
        first = self.start()
        body = self.get()[1]
        first.stop()
        self.start()
        self.assertEqual(self.get()[1], body)
        self.assertEqual(self.lists(), 1)
        self.service.stop()
        os.utime(self.printer.path(MANIFEST), (5, 5))
        self.start()
        self.assertEqual(self.get()[1], body)
        self.assertEqual(self.lists(), 2)
        # A list kept by another build of the program is loaded again.
        self.service.stop()
        kept = self.printer.path(f"{STATE_DIR}/list.json")
        kept.write_text(json.dumps({**json.loads(kept.read_text()), "program": None}))
        self.start()
        self.get()
        self.assertEqual(self.lists(), 3)

    def test_an_installed_addons_service_state_is_read_when_asked_for(self) -> None:
        # The list's service state is as old as the list; each answer reads it from systemd again, for all at once.
        listed = [entry("octoeverywhere"), {**entry("tailscale", "installed"), "service": {"name": "tailscaled",
                                                                                           "active": "active"}},
                  {**entry("zerotier", "installed"), "service": {"name": "zerotier-one", "active": "active"}}]
        self.printer.set_fake_state("addons.sh", {"list": {"addons": listed}})
        self.printer.set_fake_state("systemctl", {"units": {"tailscaled.service": "active"}})
        self.start()

        def states() -> list:
            return [item["service"] and item["service"]["active"] for item in self.get()[1]["addons"]]

        self.assertEqual(states(), [None, "active", "inactive"])
        self.printer.set_fake_state("systemctl", {"units": {"tailscaled.service": "failed",
                                                            "zerotier-one.service": "activating"}})
        self.assertEqual(states(), [None, "failed", "activating"])
        self.assertEqual(self.printer.calls("systemctl")[-1],
                         ["systemctl", "is-active", "tailscaled.service", "zerotier-one.service"])
        self.assertEqual(self.lists(), 1)

    def test_printer_busy_follows_prints_and_calibrations_but_not_heaters(self) -> None:
        self.start()
        for print_state, idle_state, busy in (("printing", "Printing", True), ("paused", "Idle", True),
                                              ("standby", "Printing", True), ("standby", "Ready", False),
                                              ("complete", "Idle", False)):
            self.moonraker.objects = {"print_stats": {"state": print_state}, "idle_timeout": {"state": idle_state}}
            with self.subTest(print_state=print_state, idle_state=idle_state):
                self.assertEqual(self.get()[1]["printer_busy"], busy)
        self.assertIn(("GET", "/printer/objects/query?print_stats=state&idle_timeout=state", ""),
                      self.moonraker.requests)
        # A Moonraker that doesn't answer doesn't block: a stopped Klipper can't be printing.
        self.moonraker.stop_http()
        self.assertFalse(self.get()[1]["printer_busy"])

    def test_unknown_paths_and_methods(self) -> None:
        self.start()
        for path in ("/api", "/api/addons/obico", "/addons", "/api/addons/spoolman/x", "/"):
            with self.subTest(path=path):
                status, headers, data = self.call("GET", path)
                self.assertEqual((status, data), (404, b'{"error": "Not found."}'))
                self.assertEqual(headers["cache-control"], "no-store")
        status, _, _ = self.call("PUT", "/api/addons", body=b"{}")
        self.assertEqual(status, 501)

    # ---- Changes ----

    def test_a_change_runs_addons_sh_as_root_and_reports_its_output(self) -> None:
        self.printer.set_fake_state("addons.sh", {"list": {"addons": LISTED}, "output": ["Downloading", "Installed.", ""]})
        self.hold_jobs()
        self.start()
        status, body = self.post("/api/addons/octoeverywhere/install")
        self.assertEqual(status, 202)
        job = body["job"]
        self.assertEqual(set(job), JOB_KEYS)
        self.assertEqual((job["addon"], job["action"], job["state"], job["finished"]),
                         ("octoeverywhere", "install", "running", None))
        self.assertRegex(job["id"], r"^[0-9a-f]{32}$")
        self.assertEqual(job["id"][12], "4")
        self.assertIsInstance(job["started"], float)
        root = str(self.printer.root)
        cwd = str(self.printer.path(BUNDLE).resolve())
        self.assertEqual(self.job_call(), [*SYSTEMD_RUN, f"--working-directory={root}{BUNDLE}", f"{root}{ADDONS_SH}",
                                           "install", "octoeverywhere", "--plain", "--yes"])
        # The job's record has its process; the answers don't.
        record = json.loads(self.printer.read(f"{STATE_DIR}/job.json"))
        self.assertEqual(list(record), ["id", "addon", "action", "state", "started", "finished", "pid"])
        self.assertEqual(self.wait_until(lambda: self.get()[1]["job"]["message"] == "Installed." and self.get()[1],
                                         "the output")["busy"], True)
        self.release_jobs()
        job = self.finished_job()
        self.assertEqual(job["state"], "succeeded")
        self.assertGreaterEqual(job["finished"], job["started"])
        self.assertEqual(list(job), ["id", "addon", "action", "state", "started", "finished", "log", "message"])
        self.assertEqual(job["log"], [f"addons.sh install octoeverywhere --plain --yes in {cwd} "
                                      f"PYTHONUNBUFFERED=1", "Downloading", "Installed.", ""])
        self.assertEqual(job["message"], "Installed.")
        self.assertEqual(self.printer.read(f"{STATE_DIR}/job.rc"), "0\n")
        # The list was read again before the result was reported.
        self.assertEqual(self.lists(), 2)
        self.assertFalse(self.get()[1]["busy"])

    def test_one_change_at_a_time(self) -> None:
        self.hold_jobs()
        self.start()
        self.assertEqual(self.post("/api/addons/obico/update")[0], 202)
        self.assertEqual(self.post("/api/addons/tailscale/remove"),
                         (409, {"error": "Another add-on change is still running."}))
        self.release_jobs(status=4)
        job = self.finished_job()
        self.assertEqual((job["action"], job["state"]), ("update", "failed"))
        self.assertEqual(self.post("/api/addons/tailscale/remove")[0], 202)
        self.assertEqual(self.finished_job()["addon"], "tailscale")

    def test_a_job_whose_process_is_killed_failed_before_it_finished(self) -> None:
        self.hold_jobs()
        self.start()
        self.post("/api/addons/obico/install")
        pid = json.loads(self.printer.read(f"{STATE_DIR}/job.json"))["pid"]
        os.killpg(pid, signal.SIGKILL)
        job = self.finished_job()
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["log"][-1], "The add-on change stopped before it finished.")
        self.assertEqual(job["message"], "The add-on change stopped before it finished.")

    def test_a_job_outlives_a_restart_of_the_service_and_is_reported_after_it(self) -> None:
        self.hold_jobs()
        first = self.start()
        self.post("/api/addons/obico/install")
        self.assertEqual(first.stop(), -signal.SIGTERM)
        self.start()
        self.assertTrue(self.get()[1]["busy"])
        self.release_jobs()
        self.assertEqual(self.finished_job()["state"], "succeeded")

    def test_changes_wait_for_prints_but_removing_doesnt(self) -> None:
        self.start()
        self.moonraker.objects = {"print_stats": {"state": "printing"}, "idle_timeout": {"state": "Printing"}}
        message = {"error": "Add-ons can be changed only while the printer isn't printing or calibrating."}
        for action in ("install", "update", "relink"):
            self.assertEqual(self.post(f"/api/addons/obico/{action}"), (409, message))
        self.assertEqual(self.printer.calls("systemd-run"), [])
        self.assertEqual(self.post("/api/addons/obico/remove")[0], 202)

    def test_a_relink_may_name_a_server_and_nothing_else_takes_one(self) -> None:
        self.start()
        invalid = (400, {"error": "Invalid server address."})
        for body in ({"server": ["x"]}, {"server": "a" * 201}, {"server": "  "}):
            with self.subTest(body=str(body)[:20]):
                self.assertEqual(self.post("/api/addons/obico/relink", body), invalid)
        self.assertEqual(self.post("/api/addons/obico/install", {"server": "http://x"}), invalid)
        self.assertEqual(self.post("/api/addons/obico/relink", {"server": " --help http://x "})[0], 202)
        self.assertEqual(self.job_call()[-5:], ["relink", "obico", "--server=--help http://x", "--plain", "--yes"])

    def test_unknown_addons_and_actions(self) -> None:
        self.start()
        for path, answer in (
            ("/api/addons/unknown/install", (404, {"error": "Unknown add-on: unknown"})),
            ("/api/addons/obico/reboot", (404, {"error": "Not found."})),
            ("/api/addons/Obico/install", (404, {"error": "Not found."})),
            ("/api/addons/obico", (404, {"error": "Not found."})),
            ("/api/addons/obico/install/now", (404, {"error": "Not found."})),
            ("/api/other/obico/install", (404, {"error": "Not found."})),
            ("/api/addons/" + "a" * 33 + "/install", (404, {"error": "Not found."})),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.post(path), answer)
        self.assertEqual(self.printer.calls("systemd-run"), [])

    def test_only_marked_same_origin_json_posts_are_taken(self) -> None:
        self.start()
        path = "/api/addons/octoeverywhere/install"
        for headers, body, answer in (
            ({"Content-Type": "application/json"}, b"{}", (403, "Missing X-Valve-Oil header.")),
            ({**POST_HEADERS, "X-Valve-Oil": "status"}, b"{}", (403, "Missing X-Valve-Oil header.")),
            ({**POST_HEADERS, "Content-Type": "text/plain"}, b"{}", (400, "Expected a JSON request.")),
            ({**POST_HEADERS, "Origin": "http://evil.example"}, b"{}", (403, "Cross-origin requests are not allowed.")),
            (POST_HEADERS, b"x" * 4097, (400, "Request too large.")),
            (POST_HEADERS, b"not json", (400, "Expected a JSON request.")),
            (POST_HEADERS, b"[]", (400, "Expected a JSON object.")),
        ):
            with self.subTest(headers=headers, body=body[:10]):
                status, _, data = self.call("POST", path, body=body, headers=headers)
                self.assertEqual((status, json.loads(data)), (answer[0], {"error": answer[1]}))
        # The header check comes before the path's.
        self.assertEqual(self.post("/api/nothing", headers={})[0], 403)
        self.assertEqual(self.printer.calls("systemd-run"), [])
        status, _ = self.post(path, headers={**POST_HEADERS, "Origin": f"http://127.0.0.1:{port(7131)}"})
        self.assertEqual(status, 202)

    def test_a_post_with_no_body_is_an_empty_object(self) -> None:
        self.start()
        with socket.create_connection(("127.0.0.1", port(7131))) as connection:
            connection.sendall(b"POST /api/addons/obico/install HTTP/1.0\r\nX-Valve-Oil: addons\r\n"
                               b"Content-Type: application/json\r\n\r\n")
            answer = b""
            while chunk := connection.recv(65536):
                answer += chunk
        self.assertTrue(answer.startswith(b"HTTP/1."), answer)
        self.assertEqual(answer.split(b" ", 2)[1], b"202")


for_each_implementation("addons", globals(), Addons)
