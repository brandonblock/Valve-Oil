"""vo-status reports the printer's network links, scans for Wi-Fi networks, and joins one, for Valve Oil UI's Network
settings, by running the bundle's wifi_scan.py and wifi_join.py as root through systemd-run, and changes the qidi
password once the current one checks out. Neither a Wi-Fi password nor the qidi password reaches a command line, an
answer, the service's log, or the support bundle. These run the service against a temporary printer with fake network
interfaces, a fake systemd-run that runs the bundle's scripts (fakes) as the test's user, and fake sudo and chpasswd."""
from __future__ import annotations

import io
import json
import zipfile

from installer.runtime import valve_oil_status as status_file
from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import (
    BUNDLE,
    PRINTER_DATA,
    SYSTEMD_RUN,
    WIFI_JOIN,
    WIFI_SCAN,
    StatusCase,
)

WIFI_KEYS = ["adapter", "wifi", "ethernet", "scan", "join", "scan_allowed", "blocked_by"]
SCAN_KEYS = ["state", "started_at", "finished_at", "error", "current", "networks"]
JOIN_KEYS = ["state", "ssid", "started_at", "finished_at", "outcome", "error", "address"]
SCANNED = {"current": {"ssid": "Home:Upstairs", "frequency": 5180, "signal": -61, "security": "wpa",
                       "bssid": "aa:bb:cc:00:00:02"},
           "networks": [{"ssid": "Home:Upstairs", "frequency": 2437, "signal": -48, "security": "wpa", "current": True,
                         "bssid": "aa:bb:cc:00:00:01"},
                        {"ssid": "x" * 65, "frequency": 2412, "signal": -70, "security": "open"},
                        {"ssid": "Cafe", "frequency": "2412", "signal": True, "security": "psk"},
                        {"ssid": "Edge", "frequency": 100000, "signal": -151, "security": "open", "current": 1},
                        "not a network",
                        {"ssid": "Shop", "frequency": 5180, "signal": -60, "security": "wpa"},
                        {"ssid": "Open", "frequency": 2412, "signal": 0, "security": "open"},
                        {"ssid": "Office", "frequency": 2412, "signal": -70, "security": "enterprise"},
                        {"ssid": "Old", "frequency": 2412, "signal": -70, "security": "wep"}]}
ROOT_REFUSED = ("systemd-run couldn't start it as root; QIDI's firmware lets the qidi user do that without a password, "
                "unless that was changed on this printer.")


class Network(StatusCase):
    def links(self, *, wifi: str | None = "up", ethernet: str | None = "down") -> None:
        for name, state in (("wlan0", wifi), ("eth0", ethernet)):
            if state is not None:
                self.printer.write(f"/sys/class/net/{name}/operstate", state + "\n")

    def wifi(self) -> dict:
        status, body = self.get("/api/wifi")
        self.assertEqual(status, 200)
        return body

    def scanned(self) -> dict:
        return self.wait_until(lambda: (body := self.wifi())["scan"]["state"] != "scanning" and body, "the scan")

    def joined(self) -> dict:
        return self.wait_until(lambda: (body := self.wifi())["join"]["state"] != "joining" and body, "the join")

    # ---- Links ----

    def test_links_are_read_without_privilege(self) -> None:
        self.links(ethernet="up")
        self.printer.set_ipv4("wlan0", "192.168.1.146")
        self.printer.set_ipv4("eth0", "10.1.2.3")
        self.start()
        status, headers, data = self.call("GET", "/api/wifi")
        self.assertEqual((status, headers["content-type"], headers["cache-control"]), (200, "application/json", "no-store"))
        body = json.loads(data)
        self.assertEqual(list(body), WIFI_KEYS)
        self.assertEqual(data.decode(), json.dumps({
            "adapter": True, "wifi": {"present": True, "up": True, "address": "192.168.1.146"},
            "ethernet": {"present": True, "up": True, "address": "10.1.2.3"},
            "scan": {"state": "idle", "started_at": None, "finished_at": None, "error": None, "current": None,
                     "networks": []},
            "join": {"state": "idle", "ssid": None, "started_at": None, "finished_at": None, "outcome": None,
                     "error": None, "address": None},
            "scan_allowed": True, "blocked_by": []}))
        # The Smart 5's Ethernet reports a link with only 169.254.x.x, the address it gives itself when no network
        # answers; it isn't on a network. A link that's down has no address, and one with none is up without one.
        self.printer.set_ipv4("eth0", "169.254.242.144")
        self.assertEqual(self.wifi()["ethernet"], {"present": True, "up": False, "address": None})
        self.links(wifi="dormant")
        self.assertEqual(self.wifi()["wifi"], {"present": True, "up": False, "address": None})
        self.links(wifi="up")
        self.printer.set_ipv4("wlan0", None)
        self.assertEqual(self.wifi()["wifi"], {"present": True, "up": True, "address": None})
        # The Smart 5's board has an Ethernet port inside the case; the last check recorded package.yaml's
        # ethernet_port, so Ethernet isn't reported even with the interface up.
        status_file.record_check(type("Paths", (), {"printer_data_root": self.printer.path(PRINTER_DATA)})(),
                                 enrolled=False, installed_release=None, pending=(),
                                 printer=status_file.PrinterInfo(id="smart5", ethernet_port=False))
        self.printer.set_ipv4("eth0", "10.1.2.3")
        self.assertEqual(self.wifi()["ethernet"], {"present": False, "up": False, "address": None})

    def test_wifi_is_never_scanned_during_a_print_or_without_an_adapter(self) -> None:
        self.links(wifi=None)
        self.start()
        body = self.wifi()
        self.assertEqual((body["adapter"], body["wifi"], body["scan_allowed"]),
                         (False, {"present": False, "up": False, "address": None}, False))
        self.assertEqual(body["blocked_by"], [{"code": "no_wifi_adapter", "message": "this printer has no Wi-Fi adapter"}])
        self.assertEqual(self.post("/api/wifi-scan"), (409, {
            "error": "Wi-Fi can't be scanned now: this printer has no Wi-Fi adapter.", "blocked_by": body["blocked_by"]}))
        self.links()
        self.moonraker.objects["print_stats"]["state"] = "paused"
        self.assertEqual(self.post("/api/wifi-scan"), (409, {
            "error": "Wi-Fi can't be scanned now: a print is running or paused.",
            "blocked_by": [{"code": "printing", "message": "a print is running or paused"}]}))
        self.moonraker.routes["GET /printer/objects/query"] = (500, {})
        self.assertEqual(self.post("/api/wifi-scan")[1]["blocked_by"], [
            {"code": "printer_state_unknown", "message": "Klipper didn't report whether a print is running"}])
        self.assertEqual(self.post("/api/wifi-join", {"ssid": "Home", "password": "secret-123"})[0], 409)
        self.assertEqual(self.wifi()["scan"]["state"], "idle")
        self.assertEqual(self.printer.calls("systemd-run"), [])

    def test_networks_are_listed_as_root_and_checked_before_they_are_passed_on(self) -> None:
        self.links()
        self.printer.set_ipv4("wlan0", "192.168.1.50")
        self.printer.set_fake_state("wifi_scan", {"answer": SCANNED})
        self.start()
        self.assertEqual(self.post("/api/wifi-scan", {"ssid": "x"}), (400, {"error": "A Wi-Fi scan takes no options."}))
        status, body = self.post("/api/wifi-scan")
        self.assertEqual((status, list(body), body["scan"]["state"], body["scan_allowed"]),
                         (202, WIFI_KEYS, "scanning", False))
        self.assertEqual(list(body["scan"]), SCAN_KEYS)
        body = self.scanned()
        [call] = self.printer.calls("systemd-run")
        root = str(self.printer.root)
        self.assertEqual(call[:len(SYSTEMD_RUN)], SYSTEMD_RUN)
        self.assertEqual(call[len(SYSTEMD_RUN)], f"--working-directory={root}{BUNDLE}")
        self.assertEqual(self.python_command(call[len(SYSTEMD_RUN) + 1:]), ["/usr/bin/python3", "-I", "-S", WIFI_SCAN])
        self.assertEqual(body["scan"]["state"], "done")
        self.assertEqual(body["scan"]["current"], {"ssid": "Home:Upstairs", "signal": -61, "frequency": 5180,
                                                   "security": "wpa"})
        self.assertEqual(list(body["scan"]["current"]), ["ssid", "signal", "frequency", "security"])
        self.assertEqual(body["scan"]["networks"], [
            {"ssid": "Home:Upstairs", "signal": -48, "frequency": 2437, "security": "wpa", "current": True},
            {"ssid": "Cafe", "signal": None, "frequency": None, "security": None, "current": False},
            {"ssid": "Edge", "signal": None, "frequency": None, "security": "open", "current": False},
            {"ssid": "Shop", "signal": -60, "frequency": 5180, "security": "wpa", "current": False},
            {"ssid": "Open", "signal": 0, "frequency": 2412, "security": "open", "current": False},
            {"ssid": "Office", "signal": -70, "frequency": 2412, "security": "enterprise", "current": False},
            {"ssid": "Old", "signal": -70, "frequency": 2412, "security": "wep", "current": False}])
        self.assertNotIn("bssid", json.dumps(body))
        self.assertIsNotNone(body["scan"]["finished_at"])

        # What can't be read, a refusal by systemd-run, the script's own error, and a scan that fails are said as
        # such, and the last list stays.
        for state, error in (({"answer": "not json"}, "The scan failed."),
                             ({"answer": {"error": "wpa_supplicant isn't running"}, "status": 1},
                              "wpa_supplicant isn't running"),
                             ({"answer": [], "status": 0}, "The scan failed."),
                             ({"answer": "", "status": 3}, "The scan failed.")):
            with self.subTest(state=state):
                self.printer.set_fake_state("wifi_scan", state)
                self.post("/api/wifi-scan")
                scan = self.scanned()["scan"]
                self.assertEqual((scan["state"], scan["error"]), ("failed", error))
                self.assertEqual(scan["networks"], body["scan"]["networks"])
        self.printer.set_fake_state("systemd-run", {"refuse": True})
        self.post("/api/wifi-scan")
        scan = self.scanned()["scan"]
        self.assertEqual((scan["state"], scan["error"]), ("failed", ROOT_REFUSED))
        self.printer.set_fake_state("systemd-run", {})
        # Without the bundle's script the scan can't run.
        self.printer.path(WIFI_SCAN).unlink()
        self.post("/api/wifi-scan")
        scan = self.scanned()["scan"]
        self.assertEqual((scan["state"], scan["error"]), ("failed", "Valve Oil's installer is not in /home/qidi/valve-oil."))

    def test_a_network_is_joined_as_root_with_the_password_only_on_the_scripts_input(self) -> None:
        self.links()
        self.printer.set_fake_state("wifi_scan", {"answer": SCANNED})
        self.printer.set_fake_state("wifi_join", {"password": "shop-secret-2", "address": "10.0.0.7"})
        # QIDI's touchscreen Wi-Fi switch, off, as QIDI Moonraker's config table has it.
        switch = {"status": "success", "result": {"general.wlan": "0"}}
        self.moonraker.routes["POST /server/database/config/select"] = lambda body: {"result": switch}
        self.moonraker.routes["POST /server/database/config/update"] = lambda body: {
            "result": {"status": "success", "result": {"general.wlan": "1"}}}
        self.start()
        self.post("/api/wifi-scan")
        self.scanned()
        for request, error in (
            ({"ssid": "Gone", "password": "any-secret-1"}, "The last scan didn't see that network. Scan again."),
            ({"ssid": "Office", "password": "any-secret-1"}, "The printer can't join an enterprise or WEP network."),
            ({"ssid": "Old", "password": "any-secret-1"}, "The printer can't join an enterprise or WEP network."),
            ({"ssid": "Shop"}, "This network needs a password."),
            ({"ssid": "Shop", "password": ""}, "This network needs a password."),
            ({"ssid": "Shop", "password": "short"},
             "A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only."),
            ({"ssid": "Shop", "password": "x" * 64},
             "A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only."),
            ({"ssid": "Shop", "password": "naïve-secret"},
             "A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only."),
            ({"ssid": "Shop", "password": "any-secret-1", "hidden": True}, 'Expected {"ssid": "...", "password": "..."}.'),
            ({"ssid": ""}, 'Expected {"ssid": "...", "password": "..."}.'),
            ({"ssid": "Shop", "password": 12345678}, 'Expected {"ssid": "...", "password": "..."}.'),
        ):
            with self.subTest(request=request):
                self.assertEqual(self.post("/api/wifi-join", request), (400, {"error": error}))
        self.assertEqual(self.wifi()["join"]["state"], "idle")

        for attempt in ("wrong-secret-9", "shop-secret-2"):
            with self.subTest(attempt=attempt):
                status, body = self.post("/api/wifi-join", {"ssid": "Shop", "password": attempt})
                self.assertEqual((status, list(body), list(body["join"])), (202, WIFI_KEYS, JOIN_KEYS))
                self.assertEqual((body["join"]["state"], body["join"]["ssid"], body["scan_allowed"]),
                                 ("joining", "Shop", False))
                self.assertEqual(body["blocked_by"], [{"code": "join_running", "message": "a Wi-Fi network is being joined"}])
                body = self.joined()
                self.assertEqual(json.loads(self.printer.path("/.fake/wifi_join.input").read_text()),
                                 {"ssid": "Shop", "password": attempt})
                self.assertTrue(self.printer.path("/.fake/wifi_join.input").read_text().endswith("}\n"))
        failed_calls = self.moonraker.requests
        self.assertEqual(body["join"]["state"], "joined")
        self.assertEqual((body["join"]["outcome"], body["join"]["error"], body["join"]["address"]),
                         ("joined", None, "10.0.0.7"))
        self.assertEqual(body["scan"]["current"], {"ssid": "Shop", "signal": -60, "frequency": 5180, "security": "wpa"})
        self.assertEqual([n["ssid"] for n in body["scan"]["networks"] if n["current"]], ["Shop"])
        # QIDI's touchscreen Wi-Fi switch is turned on once a join has worked, as the touchscreen writes it.
        posts = [(path, json.loads(data)) for method, path, data in failed_calls if path.startswith("/server/database/config")]
        self.assertEqual(posts, [("/server/database/config/select", {"section": "general", "key": "wlan"}),
                                 ("/server/database/config/update", {"section": "general", "key": "wlan", "value": "1"})])
        joins = [call for call in self.printer.calls("systemd-run") if WIFI_JOIN in " ".join(call)]
        self.assertEqual(len(joins), 2)
        self.assertEqual(self.python_command(joins[0][len(SYSTEMD_RUN) + 1:]), ["/usr/bin/python3", "-I", "-S", WIFI_JOIN])
        self.service.stop()
        shown = json.dumps(self.printer.calls()) + json.dumps(body) + self.service.output
        for secret in ("wrong-secret-9", "shop-secret-2"):
            self.assertNotIn(secret, shown)
        self.assertIn("Joined Wi-Fi network 'Shop' at 10.0.0.7", self.service.output)

    def test_a_failed_join_says_why_and_an_open_network_needs_no_password(self) -> None:
        self.links()
        self.printer.set_fake_state("wifi_scan", {"answer": SCANNED})
        self.printer.set_fake_state("wifi_join", {"password": None, "address": "10.0.0.8"})
        # QIDI's switch on already, and never set (as on a Plus 5), need no write.
        answers = [{"status": "success", "result": {"general.wlan": "1"}},
                   {"status": "error", "message": "Config item 'general.wlan' not found"}]
        self.moonraker.routes["POST /server/database/config/select"] = lambda body: {
            "result": answers.pop(0) if answers else {"status": "success", "result": {"general.wlan": "1"}}}
        self.start()
        self.post("/api/wifi-scan")
        self.scanned()
        for _ in range(2):
            self.post("/api/wifi-join", {"ssid": "Open", "password": "ignored-1"})
            body = self.joined()
            self.assertEqual((body["join"]["state"], body["join"]["address"]), ("joined", "10.0.0.8"))
            self.assertIsNone(json.loads(self.printer.path("/.fake/wifi_join.input").read_text())["password"])
        self.assertEqual([path for _, path, _ in self.moonraker.requests if path.startswith("/server/database/config")],
                         ["/server/database/config/select"] * 2)
        # The script's answers, as it gives them.
        for state, join in (
            ({"answer": {"outcome": "not_found", "error": "The network wasn't found."}},
             ("failed", "not_found", "The network wasn't found.", None)),
            ({"answer": {"outcome": "timed_out"}}, ("failed", "timed_out", "The network couldn't be joined.", None)),
            ({"answer": {"outcome": "joined", "address": "1234:5678:9abc::1"}}, ("joined", "joined", None, None)),
            ({"answer": {"error": "wpa_supplicant isn't running"}, "status": 1},
             ("failed", "failed", "wpa_supplicant isn't running", None)),
            ({"answer": "garbage", "status": 1}, ("failed", "failed", "The join failed.", None)),
        ):
            with self.subTest(state=state):
                self.printer.set_fake_state("wifi_join", state)
                self.post("/api/wifi-join", {"ssid": "Shop", "password": "shop-secret-2"})
                body = self.joined()["join"]
                self.assertEqual((body["state"], body["outcome"], body["error"], body["address"]), join)
        self.printer.set_fake_state("systemd-run", {"refuse": True})
        self.post("/api/wifi-join", {"ssid": "Shop", "password": "shop-secret-2"})
        body = self.joined()["join"]
        self.assertEqual((body["state"], body["outcome"], body["error"]), ("failed", "failed", ROOT_REFUSED))

    # ---- The qidi password ----

    def test_the_password_changes_only_after_the_current_one_and_is_never_kept(self) -> None:
        current, new = "old-Secret-1", "new-Secret-2"
        self.printer.set_fake_state("sudo", {"password": current})
        self.start()
        for weak, error in (("", "The new password needs at least 8 characters."),
                            ("short", "The new password needs at least 8 characters."),
                            ("qiditech", "The new password can't be QIDI's default."),
                            ("has:colon-in-it", "The new password can't have a colon or a control character."),
                            ("line\nbreak-in-it", "The new password can't have a colon or a control character."),
                            ("x" * 129, "The new password can have at most 128 characters.")):
            with self.subTest(weak=weak):
                self.assertEqual(self.post("/api/password", {"current": current, "new": weak}),
                                 (400, {"error": error, "code": "weak_password"}))
        self.assertEqual(self.printer.calls("sudo"), [])
        for body in ({"current": current}, {"current": current, "new": new, "user": "root"}, {"current": 1, "new": new}):
            self.assertEqual(self.post("/api/password", body),
                             (400, {"error": 'Expected {"current": "...", "new": "..."}.'}))
        self.assertEqual(self.call("GET", "/api/password")[0], 405)
        for wrong in ("not-it-at-all", "", "tab\there"):
            self.assertEqual(self.post("/api/password", {"current": wrong, "new": new}),
                             (403, {"error": "The current password is wrong.", "code": "wrong_password"}))
        self.assertEqual(self.printer.calls("sudo"), [["sudo", "-k", "-S", "-p", "", "-v"]])

        self.assertEqual(self.post("/api/password", {"current": current, "new": new}), (200, {"changed": True}))
        user = __import__("pwd").getpwuid(__import__("os").getuid()).pw_name
        self.assertEqual(self.printer.path("/.fake/chpasswd.input").read_text(), f"{user}:{new}\n")
        [call] = self.printer.calls("systemd-run")
        self.assertEqual(call, [*SYSTEMD_RUN, "chpasswd"])
        # chpasswd failing, or systemd-run refusing, changes nothing and says which.
        self.printer.set_fake_state("chpasswd", {"status": 1})
        self.assertEqual(self.post("/api/password", {"current": current, "new": new}),
                         (500, {"error": "The password couldn't be changed.", "code": "failed"}))
        self.printer.set_fake_state("systemd-run", {"refuse": True})
        self.assertEqual(self.post("/api/password", {"current": current, "new": new}),
                         (500, {"error": ROOT_REFUSED, "code": "failed"}))
        status_body = json.dumps(self.status())
        _, _, bundle = self.call("GET", "/api/support-bundle")
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            files = b"".join(archive.read(name) for name in archive.namelist())
        self.service.stop()
        for password in (current, new):
            self.assertNotIn(password, json.dumps(self.printer.calls()))
            self.assertNotIn(password, self.service.output)
            self.assertNotIn(password, status_body)
            self.assertNotIn(password.encode(), files)
        self.assertIn(f"Changed the {user} password", self.service.output)


for_each_implementation("status", globals(), Network)
