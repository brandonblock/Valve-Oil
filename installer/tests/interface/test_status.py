"""vo-status reports Valve Oil's release, the printer's firmware and boards, the work waiting for the printer and why
it hasn't run, and switches automatic updates, for Valve Oil UI and Fluidd behind nginx's /vo-status/ (openspec/specs/
installer-lifecycle). These run the service as systemd does, listening on 127.0.0.1:7133, against a temporary printer
and a fake Moonraker, and check its answers' status, headers, and bytes, and the files it writes."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from installer.runtime import update_window, valve_oil_status as status_file
from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import (
    AUTO_UPDATE_STATE,
    BOOTSTRAP,
    BROWSER,
    CLOCK_RECORD,
    ENROLLMENT,
    EXPERIMENTAL,
    FIRMWARE_RECORD,
    GLOBALS,
    INSTALLER_LOCK,
    MANIFEST,
    POST_HEADERS,
    PRINTER_DATA,
    SETTINGS,
    STATUS_FILE,
    SYSTEMD_RUN,
    StatusCase,
    TIMER,
    TIME_ZONE_RECORD,
)

DATABASE = f"{PRINTER_DATA}/database/moonraker-sql.db"
# The status's keys in order, and those of its blocks (the module's docstring, and ui/src/qidi/vo-status.ts).
STATUS_KEYS = ["schema", "updated_at", "release", "printer", "auto_update", "check", "check_now", "pending", "boards",
               "run", "progress", "job", "busy", "printer_busy", "update_now", "uninstall", "klipper", "screen", "usb_drive",
               "clock", "support"]
AUTO_UPDATE_KEYS = ["enabled", "experimental", "installed_build", "available_build", "source_checked", "scheduled",
                    "window", "timezone", "timezone_source", "check_hours", "in_window"]
KLIPPER_KEYS = ["version", "problem"]
# ui/src/qidi/__tests__/vo-status.test.ts's status fixture, whose keys the page reads.
UI_FIXTURE_KEYS = {"schema", "updated_at", "release", "printer", "auto_update", "check", "pending", "boards", "run", "job",
                   "busy", "printer_busy", "update_now"}
ISSUE_PREFIX = "https://github.com/thelegendtubaguy/valve-oil/issues/new?"
EXPECTED_KEYS = ('Expected any of "enabled", "experimental", "window", "timezone", and "check_hours", such as '
                 '{"enabled": true}.')


class Paths:
    def __init__(self, printer_data):
        self.printer_data_root = printer_data


def kernel() -> str:
    return os.uname().release


class Status(StatusCase):
    def paths(self) -> Paths:
        return Paths(self.printer.path(PRINTER_DATA))

    def details(self, *lines: str) -> str:
        return "\n".join(lines)

    def empty_status(self) -> dict:
        details = self.details("Valve Oil: not installed", "Firmware manifest: unreadable", "Boards running: unknown",
                               "USB Boxes in box.cfg: no box.cfg", f"Kernel: {kernel()}", "Auto-updates: off",
                               "Time zone: Etc/UTC", "Clock: 24-hour, from the time zone (no country)",
                               "Klipper: QIDI's", "zram: on")
        query = urllib.parse.urlencode({"template": "bug-report.yml", "printer_details": details},
                                       quote_via=urllib.parse.quote)
        return {
            "schema": 1, "updated_at": None, "release": {"installed": None, "channel": None, "commit": None},
            "printer": {"id": None, "name": None, "firmware": None, "target_firmware": None},
            "auto_update": {"enabled": False, "experimental": False, "installed_build": None, "available_build": None,
                            "source_checked": None, "scheduled": False, "window": None, "timezone": "Etc/UTC",
                            "timezone_source": None, "check_hours": 6, "in_window": True},
            "check": {"at": None, "result": None, "message": "", "next_at": None, "running": False},
            "check_now": {"allowed": True, "blocked_by": [], "last": None},
            "pending": [], "boards": [], "run": None, "progress": None, "job": None, "busy": False,
            "printer_busy": False, "update_now": {"allowed": True, "blocked_by": []},
            "uninstall": {"allowed": True, "blocked_by": []},
            "klipper": {"version": None, "problem": None},
            # Without the VO screen's unit, nothing asks systemd whether it runs, and it can't be tried again.
            "screen": {"installed": False, "running": None, "fallback": None,
                       "retry": {"allowed": False, "blocked_by": [
                           {"code": "vo_screen_unavailable",
                            "message": "the VO screen isn't installed on this printer yet"}]}},
            # No USB drive with Valve Oil for this printer (test_status_usb.py).
            "usb_drive": None,
            "clock": {"hours": 24, "follows_zone": True, "country": None, "zone_hours": 24},
            "support": {"issue_url": ISSUE_PREFIX + query},
        }

    # ---- The answer ----

    def test_the_status_of_a_printer_with_nothing_recorded(self) -> None:
        self.start()
        status, headers, data = self.call("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual((headers["content-type"], headers["cache-control"]), ("application/json", "no-store"))
        self.assertEqual(int(headers["content-length"]), len(data))
        # Python's json.dumps, key for key and byte for byte.
        self.assertEqual(data.decode(), json.dumps(self.empty_status()))
        body = json.loads(data)
        self.assertEqual(list(body), STATUS_KEYS)
        self.assertEqual(list(body["auto_update"]), AUTO_UPDATE_KEYS)
        self.assertEqual(list(body["klipper"]), KLIPPER_KEYS)
        self.assertLessEqual(UI_FIXTURE_KEYS, set(body))
        # The query is the same; nginx strips /vo-status/.
        self.assertEqual(self.call("GET", "/api/status?x=1")[2], data)

    def test_routes_and_methods(self) -> None:
        self.start()
        for path in ("/api/status/x", "/api//status", "/status", "/api/../api/status", "/api/reboot", "/api/status/",
                     "/api/"):
            with self.subTest(path=path):
                self.assertEqual(self.call("GET", path)[::2], (404, b'{"error": "Not found."}'))
                self.assertEqual(self.post(path, headers=POST_HEADERS), (404, {"error": "Not found."}))
        for route in ("auto-update", "update-now", "uninstall", "check-now", "wifi-scan", "wifi-join",
                      "password"):
            with self.subTest(route=route):
                status, headers, data = self.call("GET", f"/api/{route}")
                self.assertEqual((status, headers["allow"], data), (405, "POST", b'{"error": "Use POST."}'))
        for route in ("status", "support-bundle", "wifi"):
            with self.subTest(route=route):
                status, headers, data = self.call("POST", f"/api/{route}", body=b"{}", headers=POST_HEADERS)
                self.assertEqual((status, headers["allow"], data), (405, "GET", b'{"error": "Use GET."}'))
                # The POST's check comes first.
                self.assertEqual(self.call("POST", f"/api/{route}", body=b"{}")[0], 403)
        status, headers, data = self.call("PUT", "/api/status", body=b"{}")
        self.assertEqual((status, headers["content-type"]), (501, "text/html;charset=utf-8"))
        self.assertIn(b"Unsupported method ('PUT')", data)

    def test_only_marked_same_origin_json_posts_change_anything(self) -> None:
        self.start()
        before = sorted(os.listdir(self.printer.path(PRINTER_DATA)))
        refused = (
            ({key: value for key, value in BROWSER.items() if key != "X-Valve-Oil"}, b'{"enabled": true}',
             (403, {"error": "Missing X-Valve-Oil header."})),
            ({**BROWSER, "X-Valve-Oil": "addons"}, b'{"enabled": true}', (403, {"error": "Missing X-Valve-Oil header."})),
            ({**BROWSER, "Content-Type": "text/plain"}, b'{"enabled": true}', (400, {"error": "Expected a JSON request."})),
            ({**BROWSER, "Origin": "http://evil.example"}, b'{"enabled": true}',
             (403, {"error": "Cross-origin requests are not allowed."})),
            ({**BROWSER, "Origin": "null"}, b'{"enabled": true}', (403, {"error": "Cross-origin requests are not allowed."})),
            (BROWSER, b'{"enabled": "yes"}', (400, {"error": 'Expected {"enabled": true} or {"enabled": false}.'})),
            (BROWSER, b'{"enabled": 1}', (400, {"error": 'Expected {"enabled": true} or {"enabled": false}.'})),
            (BROWSER, b'{"enabled": true, "x": 1}', (400, {"error": EXPECTED_KEYS})),
            (BROWSER, b"{}", (400, {"error": EXPECTED_KEYS})),
            (BROWSER, b"[]", (400, {"error": "Expected a JSON object."})),
            (BROWSER, b"not json", (400, {"error": "Expected a JSON request."})),
            (BROWSER, b"{" + b" " * 2000 + b"}", (400, {"error": "Request too large."})),
        )
        for headers, body, answer in refused:
            with self.subTest(headers=headers, body=body[:20]):
                self.assertEqual(self.post("/api/auto-update", headers=headers, raw=body), answer)
        self.assertEqual(sorted(os.listdir(self.printer.path(PRINTER_DATA))), before)

        # Without a browser's Origin, as Klipper's VO_KLIPPER posts, it's allowed; the switch writes or removes only
        # the marker the update check reads.
        status, body = self.post("/api/auto-update", {"enabled": True})
        self.assertEqual((status, body["auto_update"]["enabled"]), (200, True))
        self.assertEqual(self.printer.read(ENROLLMENT), "1\n")
        self.assertEqual(oct(self.printer.path(ENROLLMENT).stat().st_mode & 0o777), "0o600")
        self.assertEqual(sorted(os.listdir(self.printer.path(PRINTER_DATA))), sorted([*before, ".vo_auto_update_enrolled"]))
        self.assertEqual(json.dumps(body), json.dumps(self.status()))
        status, body = self.post("/api/auto-update", {"enabled": False}, headers=BROWSER)
        self.assertEqual((status, body["auto_update"]["enabled"]), (200, False))
        self.assertEqual(sorted(os.listdir(self.printer.path(PRINTER_DATA))), before)

    def test_the_update_window_is_saved_for_the_check_and_judged_live(self) -> None:
        status_file.record_check(
            self.paths(), enrolled=True, printer=status_file.PrinterInfo(), installed_release=None,
            pending=(status_file.PendingItem(kind=status_file.RELEASE, version="99.1.1.1", blocked_by=(
                status_file.Blocker.of("outside_window", "it's outside the update window, 01:00–02:00 UTC"),)),))
        self.start()
        hour = datetime.now(ZoneInfo("Asia/Tokyo")).hour
        for body, error in (
            (b'{"window": {"start": 2, "end": 2}}', "The window must start and end at different hours."),
            (b'{"window": {"start": 2, "end": 24}}', "The window's hours must be whole hours from 0 to 23."),
            (b'{"window": {"start": true, "end": 3}}', "The window's hours must be whole hours from 0 to 23."),
            (b'{"window": {"start": 2.0, "end": 3}}', "The window's hours must be whole hours from 0 to 23."),
            (b'{"window": [2, 5]}', 'Expected "window" to be {"start": <hour>, "end": <hour>} or null.'),
            (b'{"window": {"start": 2}}', 'Expected "window" to be {"start": <hour>, "end": <hour>} or null.'),
            (b'{"timezone": "Mars/Olympus_Mons"}', "The timezone isn't one this printer knows."),
            (b'{"timezone": "../../etc/passwd"}', "The timezone isn't one this printer knows."),
            (b'{"timezone": "America"}', "The timezone isn't one this printer knows."),
            (b'{"timezone": 5}', "The timezone isn't one this printer knows."),
            (b'{"experimental": "true"}', 'Expected {"experimental": true} or {"experimental": false}.'),
            (b'{"check_hours": 2}', 'Expected "check_hours" to be 1, 6, 12, 24, 168, or 720.'),
            (b'{"check_hours": 6.0}', 'Expected "check_hours" to be 1, 6, 12, 24, 168, or 720.'),
            (b'{"check_hours": null}', 'Expected "check_hours" to be 1, 6, 12, 24, 168, or 720.'),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/auto-update", raw=body), (400, {"error": error}))
        self.assertFalse(self.exists(SETTINGS))

        # A window that wraps past midnight, with the browser's zone and automatic updates on at once: the printer is
        # still on UTC and Valve Oil never set its zone, so the browser's becomes the printer's.
        outside = {"start": (hour + 1) % 24, "end": hour}
        status, body = self.post("/api/auto-update", {"enabled": True, "window": outside, "timezone": "Asia/Tokyo"})
        self.assertEqual(status, 200)
        self.assertEqual(body["auto_update"], {"enabled": True, "experimental": False, "installed_build": None,
                                               "available_build": None, "source_checked": None, "scheduled": False,
                                               "window": outside, "timezone": "Asia/Tokyo",
                                               "timezone_source": "browser", "check_hours": 6, "in_window": False})
        self.assertIn(["systemd-run", *SYSTEMD_RUN[1:], "timedatectl", "set-timezone", "Asia/Tokyo"],
                      self.printer.calls("systemd-run"))
        self.assertEqual(os.readlink(self.printer.path("/etc/localtime")), "/usr/share/zoneinfo/Asia/Tokyo")
        self.assertEqual(json.loads(self.printer.read(TIME_ZONE_RECORD)),
                         {"original": "Etc/UTC", "zone": "Asia/Tokyo", "source": "browser"})
        # The file installer/runtime/update_window.py reads: the window and how often to ask GitHub, sorted, indented,
        # a newline at the end.
        self.assertEqual(self.printer.read(SETTINGS),
                         json.dumps({"check_hours": 6, "window": outside}, sort_keys=True, indent=2) + "\n")
        self.assertEqual(oct(self.printer.path(SETTINGS).stat().st_mode & 0o777), "0o644")
        self.assertEqual([name for name in os.listdir(self.printer.path(PRINTER_DATA)) if name.endswith(".tmp")], [])
        reasons = body["pending"][0]["blocked_by"]
        self.assertEqual(reasons, [{"code": "outside_window", "message": "it's outside the update window, "
                                    f"{outside['start']:02d}:00–{outside['end']:02d}:00 Asia/Tokyo"}])

        # A browser's zone never changes one already set.
        body = self.post("/api/auto-update", {"window": outside, "timezone": "Europe/Berlin"})[1]
        self.assertEqual(body["auto_update"]["timezone"], "Asia/Tokyo")
        # The window as it is now, not as the check found it; the zone stays when only the window changes.
        body = self.post("/api/auto-update", {"window": {"start": hour, "end": (hour + 1) % 24}})[1]
        self.assertEqual((body["auto_update"]["in_window"], body["auto_update"]["timezone"]), (True, "Asia/Tokyo"))
        self.assertEqual(body["pending"][0]["blocked_by"], [])
        body = self.post("/api/auto-update", {"window": None})[1]
        self.assertEqual((body["auto_update"]["window"], body["auto_update"]["in_window"]), (None, True))
        # A zone with daylight saving time, set over SSH: read as the printer has it, from no source Valve Oil knows.
        self.write_json(SETTINGS, {"window": {"start": 0, "end": 23}, "timezone": "Europe/Berlin",
                                   "timezone_source": "operator"})
        self.printer.path("/etc/localtime").unlink()
        self.printer.path("/etc/localtime").symlink_to("/usr/share/zoneinfo/America/Chicago")
        chicago = datetime.now(ZoneInfo("America/Chicago")).hour
        auto = self.status()["auto_update"]
        self.assertEqual((auto["timezone"], auto["timezone_source"], auto["in_window"]),
                         ("America/Chicago", None, chicago < 23))
        # What can't be read is left out: no window.
        for saved, expected in (({"window": {"start": 1, "end": 1}}, None), ([1], None),
                                ({"window": {"start": 1, "end": 2}}, {"start": 1, "end": 2})):
            self.write_json(SETTINGS, saved)
            with self.subTest(saved=saved):
                self.assertEqual(self.status()["auto_update"]["window"], expected)
        # A file a power cut left empty: no window, as a fresh install has.
        self.printer.write(SETTINGS, "")
        self.assertEqual(self.status()["auto_update"]["window"], None)

    def test_how_often_the_check_asks_github_is_saved_for_the_check(self) -> None:
        self.start()
        self.assertEqual(self.status()["auto_update"]["check_hours"], 6)
        update_window.set_window(self.paths(), update_window.Window(2, 5))
        status, body = self.post("/api/auto-update", {"check_hours": 168}, headers=BROWSER)
        self.assertEqual((status, body["auto_update"]["check_hours"]), (200, 168))
        # The update check reads it, and the window saved beside it stays.
        settings = update_window.load_settings(self.paths())
        self.assertEqual((settings.check_hours, settings.window), (168, update_window.Window(2, 5)))
        self.post("/api/auto-update", {"window": None})
        self.assertEqual(update_window.load_settings(self.paths()).check_hours, 168)
        # A saved value that isn't a choice reads as the default, here and in the check.
        self.write_json(SETTINGS, {"check_hours": 5})
        self.assertEqual(self.status()["auto_update"]["check_hours"], 6)
        self.assertEqual(update_window.load_settings(self.paths()).check_hours, 6)

    def test_a_waiting_release_shows_what_changed(self) -> None:
        # The notes the check read from GitHub reach the Updates page, with links only to GitHub.
        notes = (
            {"version": "26.12.22.1", "changes": [
                {"title": "Show what changed", "url": "https://github.com/thelegendtubaguy/valve-oil/pull/853"},
                {"title": "Hand-written", "url": None},
                {"title": "Elsewhere", "url": "javascript:alert(1)"},
                {"title": "", "url": None}]},
            {"version": "26.12.21.1", "changes": []},
            {"changes": [{"title": "No version"}]},
        )
        status_file.record_check(
            self.paths(), enrolled=False, printer=status_file.PrinterInfo(), installed_release="26.12.20.1",
            pending=(status_file.PendingItem(kind=status_file.RELEASE, version="26.12.22.1", current="26.12.20.1",
                                             notes=notes, notes_url="https://github.com/x/y/compare/v1...v2"),
                     status_file.PendingItem(kind=status_file.FIRMWARE, version="01.01.07.01")))
        self.start()
        release, firmware = self.status()["pending"]
        self.assertEqual(release["notes"], [{"version": "26.12.22.1", "changes": [
            {"title": "Show what changed", "url": "https://github.com/thelegendtubaguy/valve-oil/pull/853"},
            {"title": "Hand-written", "url": None},
            {"title": "Elsewhere", "url": None}]}])
        self.assertEqual(release["notes_url"], "https://github.com/x/y/compare/v1...v2")
        self.assertNotIn("notes", firmware)

    def test_the_printers_time_zone_is_shown_and_set(self) -> None:
        self.start()
        status, body = self.get("/api/time-zone")
        self.assertEqual(status, 200)
        self.assertEqual((body["zone"], body["source"]), ("Etc/UTC", None))
        self.assertIn("America/Chicago", body["zones"])
        self.assertIn("Etc/UTC", body["zones"])
        self.assertEqual(body["zones"], sorted(body["zones"]))
        self.assertFalse(any(name.startswith(("posix/", "right/", "US/")) for name in body["zones"]))

        for raw, expected in (
            (b'{"zone": "Mars/Olympus_Mons"}', (400, {"error": "Mars/Olympus_Mons isn't a time zone this printer knows."})),
            (b'{"zone": "../../etc/passwd"}', (400, {"error": "../../etc/passwd isn't a time zone this printer knows."})),
            (b'{"zone": 5}', (400, {"error": 'Expected {"zone": "<IANA name>"}, such as {"zone": "America/Chicago"}.'})),
            (b'{"zone": "UTC", "x": 1}', (400, {"error": 'Expected {"zone": "<IANA name>"}, such as {"zone": "America/Chicago"}.'})),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(self.post("/api/time-zone", raw=raw), expected)
        self.assertEqual(self.printer.calls("systemd-run"), [])
        self.assertFalse(self.exists(TIME_ZONE_RECORD))

        status, body = self.post("/api/time-zone", {"zone": "America/Chicago"}, headers=BROWSER)
        self.assertEqual((status, body["zone"], body["source"]), (200, "America/Chicago", "operator"))
        self.assertEqual(self.printer.calls("systemd-run"),
                         [[*SYSTEMD_RUN, "timedatectl", "set-timezone", "America/Chicago"]])
        self.assertEqual(json.loads(self.printer.read(TIME_ZONE_RECORD)),
                         {"original": "Etc/UTC", "zone": "America/Chicago", "source": "operator"})
        self.assertEqual(oct(self.printer.path(TIME_ZONE_RECORD).stat().st_mode & 0o777), "0o644")
        self.assertEqual(self.status()["auto_update"]["timezone"], "America/Chicago")
        # A second set keeps the zone the printer had before the first.
        self.post("/api/time-zone", {"zone": "Europe/Berlin"})
        self.assertEqual(json.loads(self.printer.read(TIME_ZONE_RECORD)),
                         {"original": "Etc/UTC", "zone": "Europe/Berlin", "source": "operator"})
        # A browser's zone posted with a window no longer sets it.
        self.post("/api/auto-update", {"window": {"start": 2, "end": 5}, "timezone": "Asia/Tokyo"})
        self.assertEqual(self.get("/api/time-zone")[1]["zone"], "Europe/Berlin")

        # Without root, nothing changes and the reason is given.
        self.printer.set_fake_state("systemd-run", {"refuse": True})
        status, body = self.post("/api/time-zone", {"zone": "Asia/Tokyo"})
        self.assertEqual(status, 500)
        self.assertTrue(body["error"].startswith("systemd-run couldn't start it as root"))
        self.printer.set_fake_state("systemd-run", {})
        self.printer.set_fake_state("timedatectl", {"fail": "Failed to set time zone: Connection timed out"})
        self.assertEqual(self.post("/api/time-zone", {"zone": "Asia/Tokyo"}),
                         (500, {"error": "The time zone couldn't be set."}))
        self.assertEqual(self.get("/api/time-zone")[1]["zone"], "Europe/Berlin")

    def test_the_clock_follows_the_time_zone_until_one_is_picked(self) -> None:
        fluidd = self.fluidd_time_format()
        self.start()
        clock = lambda: self.status()["clock"]
        # On UTC, no country and nothing written.
        self.assertEqual(clock(), {"hours": 24, "follows_zone": True, "country": None, "zone_hours": 24})
        self.assertEqual(self.get("/api/clock"), (200, {"clock": clock()}))
        self.assertFalse(self.exists(CLOCK_RECORD))
        # A US zone gives Fluidd's 12-hour format.
        self.post("/api/time-zone", {"zone": "America/Chicago"})
        self.assertEqual(clock(), {"hours": 12, "follows_zone": True, "country": "US", "zone_hours": 12})
        self.assertEqual(fluidd["value"], "hours12")
        self.assertEqual(json.loads(self.printer.read(CLOCK_RECORD)), {"follows": True, "wrote": "hours12"})

        for raw in (b'{"clock": "13"}', b'{"clock": 12}', b'{}', b'{"clock": "12", "x": 1}'):
            with self.subTest(raw=raw):
                self.assertEqual(self.post("/api/clock", raw=raw),
                                 (400, {"error": 'Expected {"clock": "zone"}, "12", or "24".'}))
        # A pick holds when the zone moves.
        self.assertEqual(self.post("/api/clock", {"clock": "24"}),
                         (200, {"clock": {"hours": 24, "follows_zone": False, "country": "US", "zone_hours": 12}}))
        self.assertEqual(fluidd["value"], "hours24")
        self.post("/api/time-zone", {"zone": "Europe/Berlin"})
        self.assertEqual(clock(), {"hours": 24, "follows_zone": False, "country": "DE", "zone_hours": 24})
        self.assertEqual(fluidd["value"], "hours24")
        # From time zone takes it back, and a 24-hour country leaves Fluidd with no value.
        self.assertEqual(self.post("/api/clock", {"clock": "zone"}),
                         (200, {"clock": {"hours": 24, "follows_zone": True, "country": "DE", "zone_hours": 24}}))
        self.assertIsNone(fluidd["value"])
        self.assertEqual(json.loads(self.printer.read(CLOCK_RECORD)), {"follows": True, "wrote": None})
        # A pick in Fluidd's own settings ends following.
        fluidd["value"] = "hours12"
        self.post("/api/time-zone", {"zone": "Asia/Tokyo"})
        self.assertEqual(clock(), {"hours": 12, "follows_zone": False, "country": "JP", "zone_hours": 24})
        self.assertEqual(fluidd["value"], "hours12")
        # Without Moonraker, nothing changes.
        self.moonraker.drop = True
        self.assertEqual(self.post("/api/clock", {"clock": "zone"}),
                         (503, {"error": "Moonraker didn't answer, so the clock wasn't changed."}))
        self.moonraker.drop = False
        self.assertEqual(json.loads(self.printer.read(CLOCK_RECORD)), {"follows": False, "wrote": None})

    def test_experimental_updates_and_the_builds(self) -> None:
        status_file.record_check(self.paths(), enrolled=False, printer=status_file.PrinterInfo(name="QIDI Max 4"),
                                 installed_release="26.11.11.3", pending=())
        self.installed()
        recorded = {"installed_version": "26.11.11.3", "latest_checksum": "a" * 64, "latest_channel": "dev",
                    "installed_checksum": "b" * 64, "installed_channel": "dev",
                    "available_checksum": "a" * 64, "available_channel": "dev"}
        self.write_json(AUTO_UPDATE_STATE, recorded)
        self.start()
        self.assertFalse(self.status()["auto_update"]["experimental"])
        status, body = self.post("/api/auto-update", {"experimental": True})
        self.assertEqual((status, body["auto_update"]["experimental"]), (200, True))
        self.assertEqual(self.read_json(AUTO_UPDATE_STATE), recorded)
        self.assertEqual((body["auto_update"]["installed_build"], body["auto_update"]["available_build"],
                          body["auto_update"]["source_checked"]), ("b" * 64, "a" * 64, True))
        self.assertEqual(self.printer.read(EXPERIMENTAL), "")
        body = self.post("/api/auto-update", {"experimental": False})[1]
        self.assertFalse(self.exists(EXPERIMENTAL))
        self.assertEqual((body["auto_update"]["experimental"], body["auto_update"]["available_build"],
                          body["auto_update"]["installed_build"], body["auto_update"]["source_checked"]),
                         (False, None, "b" * 64, False))
        # A manual install's build ID stands in for the checksum; an installed version that isn't the release's
        # counts for nothing, and a checksum of the wrong length isn't one.
        self.write_json(AUTO_UPDATE_STATE, {**recorded, "installed_checksum": None, "installed_build_id": "manual-a",
                                            "available_checksum": "c" * 63, "available_channel": "release"})
        auto = self.status()["auto_update"]
        self.assertEqual((auto["installed_build"], auto["available_build"], auto["source_checked"]),
                         ("manual-a", None, True))
        self.write_json(AUTO_UPDATE_STATE, {**recorded, "installed_version": "26.11.9.1"})
        self.assertIsNone(self.status()["auto_update"]["installed_build"])

    def test_a_release_from_the_other_feed_isnt_offered(self) -> None:
        # A dev build with experimental updates off waits for the stable release of its own version; that release is
        # listed although its version is the installed one, and goes once a stable build is installed. Switching feeds
        # drops what the last check found on the other feed until a check reads the selected one.
        self.installed()
        recorded = {"available_channel": "release", "available_checksum": "a" * 64,
                    "installed_version": "26.11.11.3", "installed_channel": "dev"}
        self.write_json(AUTO_UPDATE_STATE, recorded)
        status_file.record_check(self.paths(), enrolled=False, printer=status_file.PrinterInfo(),
                                 installed_release="26.11.11.3", pending=(status_file.PendingItem(
                                     kind=status_file.RELEASE, version="26.11.11.3", current="26.11.11.3",
                                     source_change=True),))
        self.start()
        body = self.status()
        self.assertEqual([(item["version"], item["source_change"]) for item in body["pending"]], [("26.11.11.3", True)])
        self.assertTrue(body["auto_update"]["source_checked"])
        status, body = self.post("/api/auto-update", {"experimental": True})
        self.assertEqual((status, body["pending"], body["auto_update"]["source_checked"]), (200, [], False))
        self.post("/api/auto-update", {"experimental": False})
        self.write_json(AUTO_UPDATE_STATE, {**recorded, "installed_channel": "release"})
        self.assertEqual(self.status()["pending"], [])

    def test_pending_work_boards_and_runs_from_the_files(self) -> None:
        self.installed()
        self.write_json(MANIFEST, {"SOC": {"version": "01.01.06.02", "file": "QD_Max_SOC"},
                                   "THR": {"version": "1.0.4", "file": "QD_THR.bin"}, "odd": {"version": "a b"}})
        status_file.record_check(
            self.paths(), enrolled=False,
            printer=status_file.PrinterInfo(id="max4", name="QIDI Max 4", firmware="01.01.06.01",
                                            target_firmware="01.01.07.01"),
            installed_release="26.11.11.2",
            pending=(
                # A release the operator has since installed by hand, or gone past, is no longer waiting.
                status_file.PendingItem(kind=status_file.RELEASE, version="26.11.11.3", current="26.11.11.2"),
                status_file.PendingItem(kind=status_file.RELEASE, version="26.11.9.1", current="26.11.8.1"),
                status_file.PendingItem(kind=status_file.RELEASE, version="26.11.12.1", current="26.11.11.3"),
                # The installed release, found with its installed state missing or drifted, is installed again.
                status_file.PendingItem(kind=status_file.RELEASE, version="26.11.11.3", current="26.11.11.3",
                                        reinstall=True),
                status_file.PendingItem(kind=status_file.FIRMWARE, version="01.01.07.01", current="01.01.06.02",
                                        blocked_by=(status_file.Blocker.of("heaters_on"),)),
                status_file.PendingItem(kind=status_file.BOARD, board="box2", version="valve-oil-v1"),
            ),
            boards=(status_file.BoardStatus(id="box2", state=status_file.NEEDS_IMAGE, firmware="1.0.3", build="stock"),
                    status_file.BoardStatus(id="thr", state=status_file.CURRENT),
                    status_file.BoardStatus(id="mcu", state=status_file.NEEDS_IMAGE, waiting_for_firmware_update=True,
                                            detail="will be updated after the QIDI firmware update to 01.01.07.01")),
        )
        data = self.read_json(STATUS_FILE)
        # A run recorded as running whose process is gone was interrupted; it is a QIDI firmware update, which isn't
        # continued by request until its record is kept as failed. Unknown kinds and states of pending work are left out.
        data["run"] = {"id": "run-1", "kind": "automatic", "state": "running", "step": "soc",
                       "step_label": "Installing QIDI's firmware package", "started_at": "2026-11-23T08:00:00Z",
                       "finished_at": None, "message": "", "resumed": False, "pid": 2 ** 22 + 1, "boot_id": "boot-2",
                       "firmware_update": "fw-1", "job": None}
        data["pending"].append({"kind": "nonsense", "version": "1"})
        data["pending"].append({"kind": "board", "board": "box3", "blocked_by": [{"code": ""}, {"code": "x"}, "y"]})
        self.write_json(STATUS_FILE, data)
        self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "fw-1", "state": "running"})
        self.start()
        body = self.status()
        self.assertEqual(body["release"], {"installed": "26.11.11.3", "channel": None, "commit": None})
        self.assertEqual(body["printer"], {"id": "max4", "name": "QIDI Max 4", "firmware": "01.01.06.02",
                                           "target_firmware": "01.01.07.01"})
        self.assertEqual([(item["kind"], item["version"], item["reinstall"]) for item in body["pending"]],
                         [("release", "26.11.12.1", False), ("release", "26.11.11.3", True),
                          ("firmware", "01.01.07.01", False), ("board", "valve-oil-v1", False), ("board", None, False)])
        self.assertEqual(body["pending"][0], {"kind": "release", "version": "26.11.12.1", "current": "26.11.11.3",
                                              "board": None, "reinstall": False, "source_change": False,
                                              "blocked_by": [], "notes": [], "notes_url": None})
        self.assertEqual(body["pending"][4]["blocked_by"], [])
        self.assertEqual(body["boards"], [
            {"id": "thr", "state": "current", "name": "THR", "firmware": None, "build": None, "pinned": None,
             "bootloader": None, "report": None, "detail": None, "checked_at": body["boards"][0]["checked_at"],
             "issue_url": None, "waiting_for_firmware_update": False},
            {"id": "mcu", "state": "needs_image", "name": "Mainboard", "firmware": None, "build": None, "pinned": None,
             "bootloader": None, "report": None,
             "detail": "will be updated after the QIDI firmware update to 01.01.07.01",
             "checked_at": body["boards"][1]["checked_at"], "issue_url": None, "waiting_for_firmware_update": True},
            {"id": "box2", "state": "needs_image", "name": "Box 2", "firmware": "1.0.3", "build": "stock",
             "pinned": None, "bootloader": None, "report": None, "detail": None,
             "checked_at": body["boards"][2]["checked_at"], "issue_url": None, "waiting_for_firmware_update": False},
        ])
        self.assertEqual(body["run"], {"id": "run-1", "kind": "automatic", "state": "interrupted", "step": "soc",
                                       "step_label": "Installing QIDI's firmware package",
                                       "started_at": "2026-11-23T08:00:00Z", "finished_at": None, "message": "",
                                       "resumed": False, "firmware_update": True, "can_continue": False})
        self.assertFalse(body["busy"])
        self.assertIn("SOC: 01.01.06.02 (QD_Max_SOC)\nTHR: 1.0.4 (QD_THR.bin)\nBoards running: unknown\nUSB Boxes",
                      urllib.parse.parse_qs(urllib.parse.urlsplit(body["support"]["issue_url"]).query)[
                          "printer_details"][0])
        # Kept as failed, it can be continued, unless a release found it couldn't carry it on.
        for kept, can_continue in (({"state": "failed"}, True), ({"state": "failed", "continuable": False}, False),
                                   ({"state": "failed", "schema": 2}, False)):
            self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "fw-1", **kept})
            self.assertEqual(self.status()["run"]["can_continue"], can_continue)
        self.printer.path(FIRMWARE_RECORD).unlink()
        # A run whose process runs in this boot is running, and the printer busy.
        data["run"].update(pid=os.getpid(), firmware_update=None)
        self.write_json(STATUS_FILE, data)
        body = self.status()
        self.assertEqual((body["run"]["state"], body["busy"], body["run"]["firmware_update"]), ("running", True, False))
        self.assertEqual(self.codes(body["update_now"]["blocked_by"]), ["run_in_progress"])
        data["run"]["boot_id"] = "boot-1"
        self.write_json(STATUS_FILE, data)
        self.assertEqual(self.status()["run"]["state"], "interrupted")

        # An install's board admission newer than the last check shows its boards; only this project's issue form is
        # passed on as a link, and one too long to pass on leads to the bare form.
        issue = ISSUE_PREFIX + "template=printer-support.yml&x=1"
        self.write_json(f"{PRINTER_DATA}/.vo_board_admission.json", {"schema_version": 1, "printer": "max4", "boards": [
            {"board": "thr", "state": "unrecognized_bootloader", "issue_url": issue, "version": "1.0.4",
             "application": "patched", "bootloader_sha256": "abc"},
            {"board": "box1", "state": "unread", "issue_url": "javascript:alert(1)", "detail": "dry run"},
            {"board": "mcu", "state": "current", "issue_url": ISSUE_PREFIX + "x=" + "a" * 9000},
        ]})
        future = time.time() + 3600
        os.utime(self.printer.path(f"{PRINTER_DATA}/.vo_board_admission.json"), (future, future))
        status_file.record_boards(self.paths(), (status_file.BoardStatus(id="closed_loop", state="held"),))
        boards = self.status()["boards"]
        self.assertEqual([(b["id"], b["state"], b["issue_url"], b["firmware"], b["build"], b["bootloader"])
                          for b in boards],
                         [("thr", "unrecognized_bootloader", issue, "1.0.4", "patched", "abc"),
                          ("mcu", "current", ISSUE_PREFIX + "template=printer-support.yml", None, None, None),
                          ("closed_loop", "held", None, None, None, None), ("box1", "unknown", None, None, None, None)])
        self.assertEqual(boards[0]["checked_at"], time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(future))))
        self.assertEqual(boards[2]["name"], "Closed-loop drivers")

    def test_an_install_publishes_its_steps_for_the_browser(self) -> None:
        self.start()
        log = "valve-oil-install-20261118-091402.log"
        progress = {"schema": 1, "state": "running", "origin": "usb", "pid": os.getpid(), "boot_id": "boot-2",
                    "steps": ["Checking", "Configuration", "", 5, "x" * 600, "Finish"], "index": 2,
                    "detail": "restarting Moonraker", "from_version": "26.11.15.1", "to_version": "26.11.18.2",
                    "started_at": "2026-11-18T09:14:02Z", "finished_at": None, "log": log}
        self.write_json(f"{PRINTER_DATA}/.vo_progress.json", progress)
        self.assertEqual(self.status()["progress"], {
            "state": "running", "origin": "usb", "steps": ["Checking", "Configuration", "x" * 500, "Finish"],
            "index": 2, "detail": "restarting Moonraker", "from_version": "26.11.15.1", "to_version": "26.11.18.2",
            "started_at": "2026-11-18T09:14:02Z", "finished_at": None, "log": log})
        # An install whose process is gone was interrupted, and only a run log's name is passed on as its log.
        self.write_json(f"{PRINTER_DATA}/.vo_progress.json", {**progress, "pid": 2 ** 22 + 1, "index": 9,
                                                              "origin": "web", "log": "../../config/printer.cfg"})
        stale = self.status()["progress"]
        self.assertEqual((stale["state"], stale["log"], stale["index"], stale["origin"]), ("interrupted", None, 0, None))
        # #837: an install Update now started says so, not that automatic updates started it.
        self.write_json(f"{PRINTER_DATA}/.vo_progress.json", {**progress, "origin": "update_now"})
        self.assertEqual(self.status()["progress"]["origin"], "update_now")
        for state in ("succeeded", "handed_off"):
            self.write_json(f"{PRINTER_DATA}/.vo_progress.json", {**progress, "state": state})
            self.assertEqual(self.status()["progress"]["state"], state)
        for bad in ({**progress, "schema": 2}, {**progress, "state": "paused"}, [1]):
            self.write_json(f"{PRINTER_DATA}/.vo_progress.json", bad)
            self.assertIsNone(self.status()["progress"])

    def test_dev_builds_and_the_support_issue(self) -> None:
        """A dev build says so, for the UIs to leave out its failing update check; the support issue links only to
        this project's form, with the printer's details, and leaves Logs and files for the bundle."""
        self.installed()
        metadata = self.printer.write("/home/qidi/valve-oil/RELEASE_METADATA.yaml",
                                      'package_version: "26.11.11.3"\nchannel: "dev"\ngit_short_sha: "a8dda52"\n')
        self.write_json(AUTO_UPDATE_STATE, {"installed_version": "26.11.11.3", "installed_channel": "dev",
                                            "installed_commit": "a8dda52", "installed_build_id": "manual-a",
                                            "installed_checksum": None})
        status_file.record_check(self.paths(), enrolled=False, printer=status_file.PrinterInfo(name="QIDI Max 4"),
                                 installed_release="26.11.11.3", pending=(), failed="Could not fetch latest release checksum.")
        self.printer.write(f"{PRINTER_DATA}/config/box.cfg", "[mcu mcu_box1]\nserial: x\n [mcu mcu_box2]\n[mcu mcu_box3]\n")
        # The firmware manifest names QIDI's firmware; the boards say what they run.
        self.moonraker.objects["mcu"] = {"mcu_version": "02.01.01.12-valve-oil.1"}
        self.moonraker.objects["mcu THR"] = {"mcu_version": "02.02.01.08-valve-oil.1"}
        self.moonraker.objects["mcu mcu_box1"] = {"mcu_version": "02.03.01.21-valve-oil.5"}
        self.start()
        body = self.status()
        self.assertEqual(body["release"], {"installed": "26.11.11.3", "channel": "dev", "commit": "a8dda52"})
        self.assertEqual(body["check"], {"at": body["check"]["at"], "result": "failed",
                                         "message": "Could not fetch latest release checksum.", "next_at": None,
                                         "running": False})
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(body["support"]["issue_url"]).query)
        self.assertTrue(body["support"]["issue_url"].startswith(ISSUE_PREFIX + "template=bug-report.yml&printer=QIDI%20Max%204"))
        self.assertEqual((query["template"], query["printer"], query["install_source"]),
                         (["bug-report.yml"], ["QIDI Max 4"], ["Dev prerelease"]))
        self.assertEqual(query["printer_details"][0], self.details(
            "Valve Oil: 26.11.11.3 (dev build a8dda52)", "Firmware manifest: unreadable",
            "Boards running: MCU 02.01.01.12-valve-oil.1, THR 02.02.01.08-valve-oil.1, BOX1 02.03.01.21-valve-oil.5",
            "USB Boxes in box.cfg: 2",
            f"Kernel: {kernel()}", "Auto-updates: off", "Time zone: Etc/UTC",
            "Clock: 24-hour, from the time zone (no country)", "Klipper: QIDI's", "zram: on"))
        self.assertNotIn("logs", query)
        # Neither a same-version candidate nor another version can claim to be installed.
        metadata.write_text('package_version: "26.11.11.3"\nchannel: "dev"\ngit_short_sha: "deadbee"\n')
        self.assertEqual(self.status()["release"]["commit"], "a8dda52")
        # With no record for the installed version, as after an earlier updater wrote over it, the bundle for that
        # same version says; a bundle for another version doesn't.
        self.printer.path(AUTO_UPDATE_STATE).unlink()
        self.assertEqual(self.status()["release"], {"installed": "26.11.11.3", "channel": "dev", "commit": "deadbee"})
        metadata.write_text("package_version: 26.11.11.3\nchannel: 'release'\ngit_short_sha: NOTHEX1\n")
        self.assertEqual(self.status()["release"], {"installed": "26.11.11.3", "channel": "release", "commit": None})
        metadata.write_text('package_version: "26.11.15.1"\nchannel: "dev"\n')
        self.assertEqual(self.status()["release"], {"installed": "26.11.11.3", "channel": None, "commit": None})
        # No swap on zram, a printer name the form doesn't list, and a kernel's name are said as they are.
        self.printer.write("/proc/swaps", "Filename\tType\tSize\tUsed\tPriority\n")
        status_file.record_check(self.paths(), enrolled=False, printer=status_file.PrinterInfo(name="QIDI Plus 4"),
                                 installed_release="26.11.11.3", pending=())
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.status()["support"]["issue_url"]).query)
        self.assertNotIn("printer", query)
        self.assertTrue(query["printer_details"][0].endswith("\nzram: off"))

    # ---- Read live ----

    def test_the_printers_state_is_read_live(self) -> None:
        self.installed()
        status_file.record_check(
            self.paths(), enrolled=True, printer=status_file.PrinterInfo(), installed_release=None,
            pending=(status_file.PendingItem(kind=status_file.FIRMWARE, version="01.01.07.01", blocked_by=(
                status_file.Blocker.of("heaters_on"), status_file.Blocker.of("free_space"))),))
        self.printer.write(ENROLLMENT, "1\n")
        self.start()
        objects = self.moonraker.objects

        def body():
            return self.status()

        objects["print_stats"]["state"] = "printing"
        state = body()
        self.assertEqual(self.codes(state["pending"][0]["blocked_by"]), ["printing", "free_space"])
        self.assertEqual((state["printer_busy"], self.codes(state["update_now"]["blocked_by"]),
                          self.codes(state["uninstall"]["blocked_by"])), (True, ["printing"], ["printing"]))
        self.assertEqual(self.post("/api/update-now"), (409, {
            "error": "Update now can't start: a print is running or paused.",
            "blocked_by": [{"code": "printing", "message": "a print is running or paused"}]}))
        # A scheduled start (virtual_sdcard active) and extracting count as printing; an unreadable one isn't known.
        for print_state, active, expected in (("standby", True, ["printing"]), ("extracting", False, ["printing"]),
                                              ("standby", None, ["printer_state_unknown"]),
                                              ("", False, ["printer_state_unknown"])):
            objects["print_stats"]["state"], objects["virtual_sdcard"]["is_active"] = print_state, active
            with self.subTest(state=print_state, active=active):
                self.assertEqual(self.codes(body()["update_now"]["blocked_by"]), expected)
        objects["print_stats"]["state"], objects["virtual_sdcard"]["is_active"] = "standby", False
        # A heater set to a temperature, and heaters that can't be read.
        objects["heater_bed"]["target"] = 60.0
        state = body()
        self.assertEqual(self.codes(state["pending"][0]["blocked_by"]), ["heaters_on", "free_space"])
        self.assertEqual(self.codes(state["update_now"]["blocked_by"]), ["heaters_on"])
        self.assertFalse(state["printer_busy"])
        for target in (True, "60", None, float("nan")):
            objects["heater_bed"]["target"] = target
            with self.subTest(target=target):
                self.assertEqual(self.codes(body()["update_now"]["blocked_by"]), ["printer_state_unknown"])
        objects["heater_bed"]["target"] = 0
        for heaters in ([], ["extruder", ""], "extruder"):
            objects["heaters"]["available_heaters"] = heaters
            with self.subTest(heaters=heaters):
                self.assertEqual(self.codes(body()["update_now"]["blocked_by"]),
                                 [] if heaters == [] else ["printer_state_unknown"])
        objects["heaters"]["available_heaters"] = ["extruder", "heater_generic chamber"]
        objects["heater_generic chamber"] = {"target": 45}
        self.assertEqual(self.codes(body()["update_now"]["blocked_by"]), ["heaters_on"])
        objects["heater_generic chamber"]["target"] = 0
        # A calibration runs with no print and no heater on.
        for name, busy, idle in (("idle_timeout", {"state": "Printing"}, {"state": "Ready"}),
                                 ("manual_probe", {"is_active": True}, {"is_active": False}),
                                 ("bed_screws", {"is_active": True}, {})):
            objects[name] = busy
            with self.subTest(object=name):
                state = body()
                self.assertEqual((self.codes(state["update_now"]["blocked_by"]), self.codes(state["uninstall"]["blocked_by"])),
                                 (["klipper_busy"], ["klipper_busy"]))
            objects[name] = idle
        # Klipper not ready: Update now waits, Uninstall doesn't, as uninstalling may be what lets Klipper start.
        objects["webhooks"]["state"] = "startup"
        state = body()
        self.assertEqual((self.codes(state["update_now"]["blocked_by"]), state["uninstall"]["allowed"]),
                         (["klipper_not_ready"], True))
        objects["webhooks"]["state"] = "ready"
        # A Klipper halted on an error has no print state.
        objects["print_stats"] = {}
        self.klippy["state"] = "error"
        self.assertEqual(self.codes(body()["update_now"]["blocked_by"]), ["klipper_not_ready"])
        self.klippy["state"] = "ready"
        self.assertEqual(self.codes(body()["update_now"]["blocked_by"]), ["printer_state_unknown"])
        objects["print_stats"] = {"state": "standby"}
        # Moonraker answers with an error: the check's reasons stand, and Update now would stop at once.
        self.moonraker.routes["GET /printer/objects/query"] = (503, {"error": {"code": 503, "message": "Klippy Disconnected"}})
        state = body()
        self.assertEqual(self.codes(state["pending"][0]["blocked_by"]), ["heaters_on", "free_space"])
        self.assertEqual(self.codes(state["update_now"]["blocked_by"]), ["printer_state_unknown"])
        self.assertEqual(state["update_now"]["blocked_by"][0]["message"],
                         "Klipper didn't report whether the printer is idle")
        del self.moonraker.routes["GET /printer/objects/query"]
        # Idle, but a board's rescue has to run first, which Update now names.
        rescue = self.printer.write(f"{PRINTER_DATA}/.vo_mainboard_firmware_pending.json", "")
        state = body()
        self.assertEqual(self.codes(state["pending"][0]["blocked_by"]), ["free_space"])
        self.assertEqual(state["update_now"]["blocked_by"], [{"code": "recovery_required", "message":
                         "a mainboard firmware write wasn't verified; run ./mainboard-firmware.sh rescue first"}])
        rescue.unlink()
        self.assertEqual(body()["update_now"], {"allowed": True, "blocked_by": []})
        # An installer recovery comes first too, except while Update now would continue a recorded firmware update;
        # only a board's rescue stops that. Uninstall waits for both.
        sentinel = self.printer.write(f"{PRINTER_DATA}/.vo_recovery_required", "")
        self.printer.write(f"{PRINTER_DATA}/.vo_thr_firmware_pending.json", "")
        state = body()
        self.assertEqual(state["update_now"]["blocked_by"], [{"code": "recovery_required", "message":
                         "a THR firmware flash didn't finish; turn the printer off and on, or run ./install.sh, and "
                         "Valve Oil finishes it; an earlier install's recovery didn't complete; restore a backup with "
                         "./restore.sh first"}])
        self.write_json(FIRMWARE_RECORD, {"schema": 1, "id": "kept", "state": "failed"})
        state = body()
        self.assertEqual(self.codes(state["update_now"]["blocked_by"]), ["recovery_required"])
        self.assertNotIn("restore.sh", state["update_now"]["blocked_by"][0]["message"])
        self.assertEqual(self.codes(state["uninstall"]["blocked_by"]), ["firmware_update_pending", "recovery_required"])
        self.printer.path(f"{PRINTER_DATA}/.vo_thr_firmware_pending.json").unlink()
        self.assertEqual(body()["update_now"], {"allowed": True, "blocked_by": []})
        sentinel.unlink()
        self.printer.path(FIRMWARE_RECORD).unlink()
        # With automatic updates off, nothing is said about why an update hasn't run.
        self.printer.path(ENROLLMENT).unlink()
        self.assertEqual(body()["pending"][0]["blocked_by"], [])
        # Without the bundle, nothing can start.
        self.printer.path(BOOTSTRAP).rename(self.printer.path(BOOTSTRAP + ".away"))
        state = body()
        installer_missing = {"code": "installer_missing", "message": "Valve Oil's installer is not in /home/qidi/valve-oil"}
        for action in ("update_now", "uninstall", "check_now"):
            self.assertEqual(state[action]["blocked_by"], [installer_missing])

    def test_a_post_checks_fresh_state_after_a_shared_get(self) -> None:
        self.start()
        self.assertTrue(self.status()["update_now"]["allowed"])
        self.moonraker.objects["print_stats"]["state"] = "printing"
        status, body = self.post("/api/update-now")
        self.assertEqual(status, 409)
        self.assertEqual(self.codes(body["blocked_by"]), ["printing"])

    def test_one_klipper_query_answers_a_poll(self) -> None:
        # Klipper answers a query at its next status pass, about once a second, so a second query in a row waits for
        # another pass. From the second poll on, the heaters Klipper listed are asked for with the print state.
        objects = self.moonraker.objects
        self.start()

        def queries() -> list[str]:
            return [path for _, path, _ in self.moonraker.requests if path.startswith("/printer/objects/query")]

        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), [])
        self.assertEqual(queries(), ["/printer/objects/query?print_stats&virtual_sdcard&webhooks&heaters"
                                     "&idle_timeout=state&manual_probe=is_active&bed_screws=is_active&mcu=mcu_version&mcu%20THR=mcu_version",
                                     "/printer/objects/query?extruder&heater_bed"])
        objects["heater_bed"]["target"] = 60.0
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), ["heaters_on"])
        objects["heater_bed"]["target"] = 0.0
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), [])
        both = ("/printer/objects/query?print_stats&virtual_sdcard&webhooks&heaters&idle_timeout=state"
                "&manual_probe=is_active&bed_screws=is_active&mcu=mcu_version&mcu%20THR=mcu_version&extruder&heater_bed")
        self.assertEqual(queries()[2:], [both, both])
        # A heater Klipper lists anew, or one answered without a target, is asked for on its own, as at the first poll.
        objects["heaters"]["available_heaters"] = ["extruder", "heater_bed", "heater_generic chamber"]
        objects["heater_generic chamber"] = {"target": 45}
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), ["heaters_on"])
        self.assertEqual(queries()[4:], [both, "/printer/objects/query?extruder&heater_bed&heater_generic%20chamber"])
        objects["heater_generic chamber"] = {}
        self.assertEqual(self.codes(self.status()["update_now"]["blocked_by"]), ["printer_state_unknown"])
        self.assertEqual(len(queries()), 8)

    def test_only_an_exclusive_installer_lock_holds_the_printer(self) -> None:
        # Linux's /proc/locks, as a print start in Klipper (READ) and an installer run (WRITE) leave it.
        lock = self.printer.write(INSTALLER_LOCK, "")
        info = lock.stat()
        device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
        self.start()
        self.printer.write("/proc/locks", f"1: FLOCK  ADVISORY  READ  4242 {device} 0 EOF\n"
                                          f"2: POSIX  ADVISORY  WRITE 4243 {device} 0 EOF\n"
                                          f"3: FLOCK  ADVISORY  WRITE 4244 00:00:{info.st_ino} 0 EOF\n")
        body = self.status()
        self.assertFalse(body["busy"])
        for action in ("update_now", "uninstall", "check_now"):
            self.assertTrue(body[action]["allowed"])
        self.printer.write("/proc/locks", f"1: FLOCK  ADVISORY  WRITE 4242 {device} 0 EOF\n")
        body = self.status()
        self.assertTrue(body["busy"])
        for action in ("update_now", "uninstall", "check_now"):
            self.assertEqual(body[action]["blocked_by"][0], {"code": "installer_busy",
                                                              "message": "another installer run is in progress"})
        self.assertEqual(self.post("/api/update-now")[0], 409)

    def test_a_job_from_before_a_reboot_is_not_running(self) -> None:
        # The job file outlives a power cut; after it, the job's process ID can belong to something else that is running.
        job = {"id": "job-1", "kind": "update_now", "state": "running", "finished_at": None, "pid": os.getpid(),
               "run_id": None}
        for record in ({"boot_id": "boot-1", "started_at": "2026-11-23T08:00:00Z"},
                       # Recorded by an earlier release of the service, without the boot it started in.
                       {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))}):
            with self.subTest(record=record):
                self.write_json("/home/qidi/.cache/valve-oil/status/job.json", {**job, **record})
                self.start()
                body = self.status()
                self.assertEqual((body["busy"], body["job"]["state"], body["job"]["message"]),
                                 (False, "failed", "The update stopped before it finished."))
                self.service.stop()
        # A job started in this boot runs while its process does, also one recorded without its boot after it.
        for record in ({"boot_id": "boot-2", "started_at": "2026-11-23T08:00:00Z"},
                       {"started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 60))}):
            with self.subTest(record=record):
                self.write_json("/home/qidi/.cache/valve-oil/status/job.json", {**job, **record})
                self.start()
                body = self.status()
                self.assertEqual((body["busy"], body["job"]["state"]), (True, "running"))
                self.assertEqual(self.codes(body["update_now"]["blocked_by"]), ["run_in_progress"])
                self.service.stop()


for_each_implementation("status", globals(), Status)


class StatusTimers(StatusCase):
    # The timer's caches at a fifth of their time: at the usual 0.05, the 9 s one is 450 ms, which a busy machine
    # can outlast between two requests.
    time_scale = 0.2

    def test_the_timers_next_check_and_its_check_running_are_read_with_their_cache(self) -> None:
        def timer_calls() -> list[list[str]]:
            return self.printer.calls("busctl") + [
                call for call in self.printer.calls("systemctl") if "vo-auto-update.service" in call]

        def check_state(state: str) -> None:
            self.printer.set_fake_state("systemctl", {"units": {"vo-auto-update.service": state}})

        self.start()
        self.assertIsNone(self.status()["check"]["next_at"])
        self.assertEqual(timer_calls(), [])
        # Once the timer is installed, systemd's properties say when the check runs next and whether it runs now.
        self.printer.write(TIMER, "")
        # Both of the timer's times from one busctl, the realtime one first.
        timer = "get-property org.freedesktop.systemd1 /org/freedesktop/systemd1/unit/vo_2dauto_2dupdate_2etimer " \
                "org.freedesktop.systemd1.Timer NextElapseUSecRealtime NextElapseUSecMonotonic"
        self.printer.set_fake_state("busctl", {"answers": {timer: {"stdout": "t 1800000000000000\nt 0\n"}}})
        check_state("activating")
        self.restart()
        body = self.status()
        self.assertEqual((body["check"]["next_at"], body["check"]["running"], body["auto_update"]["scheduled"]),
                         ("2027-01-15T08:00:00Z", True, True))
        self.assertEqual(self.codes(body["check_now"]["blocked_by"]), ["check_running"])
        self.assertEqual(self.codes(body["update_now"]["blocked_by"]), ["check_running"])
        self.assertEqual(self.codes(body["uninstall"]["blocked_by"]), ["check_running"])
        self.assertEqual(self.post("/api/check-now"), (409, {
            "error": "The update check can't start: an update check is running.",
            "blocked_by": [{"code": "check_running", "message": "an update check is running"}]}))
        # Each is asked again only once its cache runs out: 9 s for whether the check runs, 30 s for the next one,
        # 1.8 s and 6 s here. The refused POST changed nothing, so it kept both.
        calls = len(timer_calls())
        self.status()
        self.assertEqual(len(timer_calls()), calls)
        # A timer with monotonic triggers only, as this one is, has no realtime time.
        self.printer.set_fake_state("busctl", {"answers": {timer: {"stdout": "t 0\nt 5000000\n"}}})
        check_state("inactive")
        self.wait_until(lambda: not self.status()["check"]["running"], "the check's state read again", timeout=5)
        self.assertEqual(self.status()["check"]["next_at"], "2027-01-15T08:00:00Z")
        expected = time.time() + 5 - time.clock_gettime(time.CLOCK_MONOTONIC)
        next_at = self.wait_until(lambda: (at := self.status()["check"]["next_at"]) != "2027-01-15T08:00:00Z" and at,
                                  "the next check read again", timeout=12)
        when = datetime.strptime(next_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
        self.assertLess(abs(when - expected), 3)
        # Unreadable properties are no time.
        self.printer.set_fake_state("busctl", {"answers": {timer: {"stdout": "s nope\ns nope\n"}}})
        self.wait_until(lambda: self.status()["check"]["next_at"] is None, "no next check", timeout=12)


class StatusClockReads(StatusCase):
    # Moonraker's value is due to be read again 0.6 s after the last read, instead of 30 s.
    time_scale = 0.02

    def test_an_unchanged_moonraker_database_isnt_read_again(self) -> None:
        fluidd = self.fluidd_time_format()
        self.printer.write(DATABASE, "")

        def changed(ago: float) -> None:
            at = time.time() - ago
            os.utime(self.printer.path(DATABASE), (at, at))

        def hours() -> int:
            """The clock once a read is due."""
            time.sleep(0.7)
            return self.get("/api/clock")[1]["clock"]["hours"]

        def reads() -> int:
            return len([path for method, path, _ in self.moonraker.requests
                        if method == "GET" and path.startswith("/server/database/item")])

        changed(100)
        self.start()
        self.assertEqual(hours(), 24)
        made = reads()
        self.assertGreater(made, 0)
        self.assertEqual((hours(), hours(), reads()), (24, 24, made))
        # A pick in Fluidd's settings writes to the database, and shows at the next read.
        fluidd["value"] = "hours12"
        changed(50)
        self.assertEqual((hours(), reads()), (12, made + 1))
        # A write moments ago could be followed by another with the same time, so each due read is made.
        changed(0)
        self.assertEqual((hours(), hours(), reads()), (12, 12, made + 3))


class StatusShared(StatusCase):
    # At full time, so the polls a test machine starts together fall inside the second the answer is shared.
    time_scale = 1.0

    def test_polls_close_together_share_one_answer(self) -> None:
        # Pages polling within a second of each other, or at once, get one answer made once; an action makes the next
        # one fresh.
        self.start()

        def asked() -> int:
            # Each answer made asks Klipper for the print state.
            return len([path for _, path, _ in self.moonraker.requests if path.startswith("/printer/objects/query")])

        def get() -> dict:
            status, _, data = self.call("GET", "/api/status")
            self.assertEqual(status, 200)
            self.status_asked = time.monotonic()
            return json.loads(data)

        first = get()
        made = asked()
        self.assertGreater(made, 0)
        results: list[dict] = []
        polls = [threading.Thread(target=lambda: results.append(get())) for _ in range(4)]
        for poll in polls:
            poll.start()
        for poll in polls:
            poll.join()
        self.assertEqual(asked(), made)
        self.assertEqual(results, [first] * 4)
        self.post("/api/check-now", raw=b"x")
        get()
        self.assertGreater(asked(), made)
        made = asked()
        # Once the answer is a second old, the next poll makes its own.
        self.past_shared_status()
        get()
        self.assertGreater(asked(), made)


for_each_implementation("status", globals(), StatusTimers)
for_each_implementation("status", globals(), StatusClockReads)
for_each_implementation("status", globals(), StatusShared)
