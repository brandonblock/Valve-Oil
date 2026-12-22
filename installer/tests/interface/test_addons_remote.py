"""vo-addons reports and drives the remote-access add-ons for Valve Oil UI: OctoEverywhere through its plugin's local
status and OctoEverywhere's service over HTTPS, Obico from its files, and Tailscale and ZeroTier through their local
APIs and CLIs (openspec/specs/installer-core). These run it with the add-ons'
programs as fakes, OctoEverywhere's plugin on 127.0.0.1:7132, and OctoEverywhere's service as a local HTTPS stand-in
reached through the printer's trust store."""
from __future__ import annotations

import json

from installer.tests.interface.addons_printer import (
    ADDONS_ROOT,
    TAILSCALE,
    ZEROTIER,
    AddonsCase,
    StandIn,
    entry,
)
from installer.tests.interface.harness import for_each_implementation, port

LISTED = [entry("octoeverywhere", "installed"), entry("obico", "installed"), entry("tailscale", "installed"),
          entry("zerotier", "update_available")]
PLUGIN_ID = "PLUGINID0123456789"
# What tailscaled says for a connected printer, trimmed to what the service reads and a little more.
RUNNING = {
    "Version": "1.80.0", "BackendState": "Running", "AuthURL": "", "TailscaleIPs": ["100.64.0.7", "fd7a:115c:a1e0::7", 7],
    "Self": {"DNSName": "qidi-plus5.example.ts.net.", "KeyExpiry": "2027-05-10T12:00:00Z", "Online": True},
    "Health": ["one", "two", "three", "four", "five", "six", 7], "CurrentTailnet": {"Name": "example.com"},
}
ZT_INFO = {"address": "da63a5a253", "online": True, "version": "1.14.2"}
ZT_NETWORKS = [
    {"id": "8056c2e21c000001", "name": "home", "status": "OK", "assignedAddresses": ["10.147.17.12/24", 7]},
    {"id": "1234567890abcdef", "name": None, "status": "SOMETHING_NEW", "assignedAddresses": None},
    {"id": "--help", "name": "x", "status": "OK"},
    "not a network",
]
SOCKET = f"--socket={ADDONS_ROOT}/tailscale-data/tailscaled.sock"


class Remote(AddonsCase):
    listed = LISTED

    def setUp(self) -> None:
        super().setUp()
        self.plugin = StandIn({"GET /": {"PluginId": PLUGIN_ID, "IsConnectedToOctoEverywhere": True,
                                         "IsConnectedToPrinter": 1, "IsAccountLinked": False}}, port=port(7132))
        self.addCleanup(self.plugin.close)
        self.cloud = StandIn({
            "POST /api/printer/info": {"Result": {"HasOwners": False}},
            "POST /api/shortcode/create": {"Result": {"Code": "ABC123", "ValidForSeconds": "300"}},
        }, tls=True)
        self.addCleanup(self.cloud.close)
        self.trust_stand_ins()
        self.printer.add_fake("tailscale", TAILSCALE)
        self.printer.set_fake_state("tailscale", {"status": RUNNING})
        self.printer.add_fake("zerotier-one", ZEROTIER)
        self.printer.set_fake_state("zerotier-one", {"info": ZT_INFO, "networks": ZT_NETWORKS})

    def start(self, **kwargs):
        return super().start(resolve={"octoeverywhere.com:443": f"127.0.0.1:{self.cloud.port}"}, **kwargs)

    def statuses(self) -> dict:
        status, body = self.get()
        self.assertEqual(status, 200)
        return {item["id"]: item["status"] for item in body["addons"]}

    def cloud_requests(self, path: str) -> list:
        return [request for request in self.cloud.requests if request[1] == path]

    def tailscale(self, *args: str) -> list[str]:
        return ["tailscale", f"--socket={self.printer.root}{ADDONS_ROOT}/tailscale-data/tailscaled.sock", *args]

    # ---- OctoEverywhere ----

    def test_octoeverywhere_reads_its_plugin_and_asks_octoeverywhere_whether_it_is_linked(self) -> None:
        self.start()
        expected = {"connected": True, "printer_connected": True, "linked": False, "printer_id": PLUGIN_ID,
                    "link_url": f"https://octoeverywhere.com/getstarted?printerid={PLUGIN_ID}"}
        self.assertEqual(self.statuses()["octoeverywhere"], expected)
        self.wait_until(lambda: self.cloud_requests("/api/printer/info"), "a printer info request")
        [(_, _, headers, body)] = self.cloud_requests("/api/printer/info")
        self.assertEqual(body, json.dumps({"Id": PLUGIN_ID}).encode())
        self.assertEqual((headers["content-type"], headers["user-agent"], headers["host"]),
                         ("application/json", "Valve-Oil-addons", "octoeverywhere.com"))
        # OctoEverywhere has it on an account now; the plugin still says it isn't linked. It asks again only after
        # 20 s, here scaled down.
        self.cloud.routes["POST /api/printer/info"] = {"Result": {"HasOwners": True}}
        self.assertFalse(self.statuses()["octoeverywhere"]["linked"])
        self.assertEqual(len(self.cloud_requests("/api/printer/info")), 1)
        self.wait_until(lambda: self.statuses()["octoeverywhere"]["linked"], "linked")
        # Once the plugin knows, OctoEverywhere isn't asked.
        self.plugin.routes["GET /"] = {"PluginId": PLUGIN_ID, "IsAccountLinked": True}
        asked = len(self.cloud_requests("/api/printer/info"))
        for _ in range(3):
            self.assertEqual(self.statuses()["octoeverywhere"],
                             {**expected, "connected": False, "printer_connected": False, "linked": True})
        self.assertEqual(len(self.cloud_requests("/api/printer/info")), asked)

    def test_an_answer_octoeverywhere_doesnt_give_keeps_the_last_one(self) -> None:
        self.cloud.routes["POST /api/printer/info"] = {"Result": {"HasOwners": True}}
        self.start()
        self.statuses()
        self.wait_until(lambda: self.statuses()["octoeverywhere"]["linked"], "linked")
        self.cloud.routes["POST /api/printer/info"] = (500, {"error": "x"})
        asked = len(self.cloud_requests("/api/printer/info"))
        self.wait_until(lambda: self.statuses() and len(self.cloud_requests("/api/printer/info")) > asked + 1,
                        "two more requests")
        self.assertTrue(self.statuses()["octoeverywhere"]["linked"])
        # A new printer ID starts over, not linked.
        self.plugin.routes["GET /"] = {"PluginId": 12345}
        status = self.statuses()["octoeverywhere"]
        self.assertEqual((status["printer_id"], status["linked"]), ("12345", False))

    def test_octoeverywhere_that_isnt_answering_yet(self) -> None:
        self.start()
        for answer in ((500, {}), {"IsConnectedToOctoEverywhere": True}, b"<html>", ["x"]):
            with self.subTest(answer=answer):
                self.plugin.routes["GET /"] = answer
                self.assertEqual(self.statuses()["octoeverywhere"],
                                 {"unavailable": "OctoEverywhere isn't answering yet. It can take a minute after starting."})
                self.assertEqual(self.post("/api/addons/octoeverywhere/link-code"),
                                 (502, {"error": "OctoEverywhere isn't answering yet. It can take a minute after starting."}))
        self.assertEqual(self.cloud_requests("/api/shortcode/create"), [])

    def test_a_link_code_comes_from_octoeverywhere_over_https(self) -> None:
        self.start()
        self.assertEqual(self.post("/api/addons/octoeverywhere/link-code", {"anything": 1}),
                         (200, {"code": "ABC123", "url": "https://octoeverywhere.com/code", "expires_in": 300}))
        [(_, _, headers, body)] = self.cloud_requests("/api/shortcode/create")
        self.assertEqual(body, json.dumps({"Type": 1, "PrinterId": PLUGIN_ID}).encode())
        self.assertEqual(headers["user-agent"], "Valve-Oil-addons")
        failed = (502, {"error": "OctoEverywhere didn't return a link code. Use Link account instead."})
        for answer in ({"Result": {"Code": "", "ValidForSeconds": 300}}, {"Result": {"Code": "A", "ValidForSeconds": 0}},
                       {"Result": {"Code": "A", "ValidForSeconds": "soon"}}, {"Result": {"Code": "A"}}, {"Result": None},
                       (503, {"Result": {"Code": "A", "ValidForSeconds": 300}}), b"<html>"):
            with self.subTest(answer=answer):
                self.cloud.routes["POST /api/shortcode/create"] = answer
                self.assertEqual(self.post("/api/addons/octoeverywhere/link-code"), failed)
        self.cloud.routes["POST /api/shortcode/create"] = {"Result": {"Code": 42, "ValidForSeconds": 60.9}}
        self.assertEqual(self.post("/api/addons/octoeverywhere/link-code")[1], {
            "code": "42", "url": "https://octoeverywhere.com/code", "expires_in": 60})

    def test_octoeverywhere_is_trusted_only_through_the_printers_trust_store(self) -> None:
        self.printer.path("/etc/ssl/certs/ca-certificates.crt").unlink()
        self.start()
        self.assertEqual(self.post("/api/addons/octoeverywhere/link-code"),
                         (502, {"error": "OctoEverywhere didn't return a link code. Use Link account instead."}))
        self.assertEqual(self.cloud_requests("/api/shortcode/create"), [])

    # ---- Obico ----

    def test_obico_reads_its_configuration_and_the_launchers_link_code(self) -> None:
        self.start()
        self.assertEqual(self.statuses()["obico"],
                         {"server": "https://app.obico.io", "cloud": True, "linked": False, "discovering": False})
        self.printer.write(f"{ADDONS_ROOT}/obico-data/vo-status.json",
                           json.dumps({"discovering": True, "one_time_passcode": "a1B2c3"}))
        self.assertEqual(self.statuses()["obico"], {"server": "https://app.obico.io", "cloud": True, "linked": False,
                                                    "discovering": True, "link_code": "a1B2c3"})
        for code in ("<b>", "a" * 33, 7, None):
            self.printer.write(f"{ADDONS_ROOT}/obico-data/vo-status.json",
                               json.dumps({"discovering": True, "one_time_passcode": code}))
            self.assertNotIn("link_code", self.statuses()["obico"])
        self.printer.write(f"{ADDONS_ROOT}/obico-data/moonraker-obico.cfg",
                           "[server]\nURL = http://192.168.1.10:3334/ \nauth_token: abc\n\n[logging]\npath: x\n")
        self.assertEqual(self.statuses()["obico"],
                         {"server": "http://192.168.1.10:3334", "cloud": False, "linked": True, "discovering": False})
        self.printer.write(f"{ADDONS_ROOT}/obico-data/moonraker-obico.cfg",
                           "[DEFAULT]\nurl = https://app.obico.io/\n[server]\nauth_token =\n  # a comment\n")
        self.assertEqual(self.statuses()["obico"], {"server": "https://app.obico.io", "cloud": True, "linked": False,
                                                    "discovering": True})
        self.printer.write(f"{ADDONS_ROOT}/obico-data/moonraker-obico.cfg", "not a config\n")
        self.assertEqual(self.statuses()["obico"]["server"], "https://app.obico.io")

    def test_statuses_are_read_only_for_installed_addons(self) -> None:
        self.printer.set_fake_state("addons.sh", {"list": {"addons": [
            entry("tailscale", "not_installed"), entry("zerotier", "foreign"), entry("obico", "update_available")]}})
        self.start()
        self.assertEqual(self.statuses(), {"tailscale": None, "zerotier": None, "obico": {
            "server": "https://app.obico.io", "cloud": True, "linked": False, "discovering": False}})
        self.assertEqual(self.printer.calls("tailscale") + self.printer.calls("zerotier-one"), [])

    # ---- Tailscale ----

    def test_tailscale_reports_a_connected_printer(self) -> None:
        self.start()
        self.assertEqual(self.statuses()["tailscale"], {
            "state": "Running", "connected": True, "name": "qidi-plus5.example.ts.net",
            "addresses": ["100.64.0.7", "fd7a:115c:a1e0::7"], "tailnet": "example.com",
            "key_expiry": "2027-05-10T12:00:00Z", "problems": ["one", "two", "three", "four", "five"]})
        self.assertIn(self.tailscale("status", "--json", "--peers=false"), self.printer.calls("tailscale"))

    def test_tailscale_is_asked_on_its_socket_without_starting_its_cli(self) -> None:
        path = self.printer.path(f"{ADDONS_ROOT}/tailscale-data/tailscaled.sock")
        path.parent.mkdir(parents=True)
        status = "GET /localapi/v0/status?peers=false"
        api = StandIn({status: RUNNING}, path=path)
        self.addCleanup(api.close)
        self.start()
        self.assertEqual(self.statuses()["tailscale"]["tailnet"], "example.com")
        self.assertEqual(self.printer.calls("tailscale"), [])
        # tailscaled refuses any other host.
        self.assertEqual(api.requests[0][2]["host"], "local-tailscaled.sock")
        # When it refuses, its CLI is asked.
        api.routes[status] = (403, {"error": "status access denied"})
        self.wait_until(lambda: self.statuses() and self.printer.calls("tailscale"), "the CLI asked")
        self.assertEqual(self.statuses()["tailscale"]["tailnet"], "example.com")

    def test_tailscale_reports_a_printer_that_needs_to_log_in(self) -> None:
        self.printer.set_fake_state("tailscale", {"status": {
            "BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/abc", "Health": ["x"],
            "Self": {"DNSName": None, "KeyExpiry": 5}, "TailscaleIPs": None}})
        self.start()
        self.assertEqual(self.statuses()["tailscale"], {
            "state": "NeedsLogin", "connected": False, "name": "", "addresses": [], "tailnet": "", "key_expiry": None,
            "problems": [], "login_url": "https://login.tailscale.com/a/abc"})
        for url in ("javascript:alert(1)", "https://a b", None, "https://" + "a" * 301):
            self.printer.set_fake_state("tailscale", {"status": {"BackendState": "NeedsLogin", "AuthURL": url}})
            # Read again once the last poll's answer runs out.
            self.wait_until(lambda: self.statuses()["tailscale"]["login_url"] is None, "the address dropped")
            self.printer.set_fake_state("tailscale", {"status": {"BackendState": "NeedsLogin", "AuthURL": "https://a"}})
            self.wait_until(lambda: self.statuses()["tailscale"]["login_url"], "a good address again")

    def test_tailscale_that_isnt_answering(self) -> None:
        unavailable = {"unavailable": "Tailscale isn't answering yet. It can take a few seconds after starting."}
        self.start()
        for status in ("failed to connect to local tailscaled", {"BackendState": 3}, ["x"]):
            self.printer.set_fake_state("tailscale", {"status": status})
            self.assertEqual(self.statuses()["tailscale"], unavailable)
            self.assertEqual(self.post("/api/addons/tailscale/login"), (502, {"error": unavailable["unavailable"]}))
        self.printer.path(TAILSCALE).unlink()
        self.assertEqual(self.statuses()["tailscale"], unavailable)

    def test_a_login_waits_for_a_new_sign_in_address(self) -> None:
        self.printer.set_fake_state("tailscale", {
            "status": {"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/old"},
            "new_login_url": "https://login.tailscale.com/a/new", "login_delay": 0.05})
        self.start()
        status, body = self.post("/api/addons/tailscale/login")
        self.assertEqual((status, body["login_url"]), (200, "https://login.tailscale.com/a/new"))
        self.assertIn(self.tailscale("login", "--timeout=30s"), self.printer.calls("tailscale"))

    def test_a_login_that_gets_no_address_fails(self) -> None:
        self.printer.set_fake_state("tailscale", {"status": {"BackendState": "NeedsLogin", "AuthURL": ""}})
        self.start()
        self.assertEqual(self.post("/api/addons/tailscale/login"), (502, {
            "error": "Tailscale's server didn't answer. Check the printer's internet connection and try again."}))

    def test_a_login_to_a_stopped_printer_brings_it_up(self) -> None:
        self.printer.set_fake_state("tailscale", {"status": {**RUNNING, "BackendState": "Stopped"}})
        self.start()
        status, body = self.post("/api/addons/tailscale/login")
        self.assertEqual((status, body["state"]), (200, "Running"))
        self.assertIn(self.tailscale("up", "--timeout=10s"), self.printer.calls("tailscale"))
        self.printer.set_fake_state("tailscale", {"status": {**RUNNING, "BackendState": "Stopped"}, "fail": {"up": 1}})
        self.assertEqual(self.post("/api/addons/tailscale/login"), (502, {
            "error": "Tailscale didn't connect. Run `tailscale up` over SSH to see why."}))

    def test_a_logout(self) -> None:
        self.start()
        status, body = self.post("/api/addons/tailscale/logout")
        self.assertEqual((status, body["state"], body["login_url"]), (200, "NeedsLogin", None))
        self.assertIn(self.tailscale("logout"), self.printer.calls("tailscale"))
        self.printer.set_fake_state("tailscale", {"status": RUNNING, "fail": {"logout": 1}})
        self.assertEqual(self.post("/api/addons/tailscale/logout"), (502, {"error": "Tailscale didn't log out."}))

    # ---- ZeroTier ----

    def test_zerotier_reports_the_printer_and_its_networks(self) -> None:
        self.start()
        self.assertEqual(self.statuses()["zerotier"], {"node_id": "da63a5a253", "online": True, "networks": [
            {"id": "8056c2e21c000001", "name": "home", "status": "ok", "addresses": ["10.147.17.12/24"]},
            {"id": "1234567890abcdef", "name": "", "status": "requesting_configuration", "addresses": []}]})
        home = f"-D{self.printer.root}{ADDONS_ROOT}/zerotier-data"
        self.assertIn(["zerotier-one", "-q", home, "-j", "info"], self.printer.calls("zerotier-one"))
        self.assertIn(["zerotier-one", "-q", home, "-j", "listnetworks"], self.printer.calls("zerotier-one"))
        self.printer.set_fake_state("zerotier-one", {"info": ZT_INFO})
        self.wait_until(lambda: self.statuses()["zerotier"] == {
            "unavailable": "ZeroTier isn't answering yet. It can take a few seconds after starting."}, "unavailable")

    def test_zerotier_is_asked_on_its_port_without_starting_its_cli(self) -> None:
        api = StandIn({"GET /status": ZT_INFO, "GET /network": ZT_NETWORKS})
        self.addCleanup(api.close)
        self.start()
        through_cli = self.statuses()["zerotier"]
        asked = len(self.printer.calls("zerotier-one"))
        self.printer.write(f"{ADDONS_ROOT}/zerotier-data/zerotier-one.port", str(api.port))
        self.printer.write(f"{ADDONS_ROOT}/zerotier-data/authtoken.secret", "secret-token")
        # A join answers with the state read again.
        self.assertEqual(self.post("/api/addons/zerotier/join", {"network": "8056c2e21c000001"}), (200, through_cli))
        self.assertEqual([call[3:] for call in self.printer.calls("zerotier-one")[asked:]],
                         [["join", "8056c2e21c000001"]])
        self.assertEqual({request[2]["x-zt1-auth"] for request in api.requests}, {"secret-token"})

    def test_tailscale_and_zerotier_are_asked_once_a_poll(self) -> None:
        # Their CLIs give the state; another viewer, or the faster polls while a change runs, get the last poll's
        # answer for 10 s (0.5 s here). An action of theirs is answered fresh, and the page's next poll is too.
        self.start()

        def asked() -> tuple[int, int]:
            return (len([call for call in self.printer.calls("tailscale") if "status" in call]),
                    len([call for call in self.printer.calls("zerotier-one") if "info" in call]))

        self.statuses()
        self.statuses()
        self.assertEqual(asked(), (1, 1))
        self.wait_until(lambda: self.statuses() and asked() == (2, 2), "the state asked for again")
        self.printer.set_fake_state("zerotier-one", {"info": ZT_INFO, "networks": []})
        self.assertEqual(self.post("/api/addons/zerotier/join", {"network": "8056c2e21c000002"})[0], 200)
        self.assertEqual([network["id"] for network in self.statuses()["zerotier"]["networks"]], ["8056c2e21c000002"])

    def test_zerotier_joins_and_leaves_networks_by_id(self) -> None:
        self.start()
        status, body = self.post("/api/addons/zerotier/join", {"network": " 8056C2E21C000002 "})
        self.assertEqual(status, 200)
        self.assertEqual(body["networks"][-1], {"id": "8056c2e21c000002", "name": "", "status": "requesting_configuration",
                                                "addresses": []})
        home = f"-D{self.printer.root}{ADDONS_ROOT}/zerotier-data"
        self.assertIn(["zerotier-one", "-q", home, "join", "8056c2e21c000002"], self.printer.calls("zerotier-one"))
        self.assertEqual(self.post("/api/addons/zerotier/leave", {"network": "8056c2e21c000002"})[1]["networks"][-1]["id"],
                         "1234567890abcdef")
        invalid = (400, {"error": "A ZeroTier network ID is 16 characters, 0-9 and a-f."})
        for body in ({"network": "--help"}, {"network": "8056c2e21c00000"}, {"network": "8056c2e21c00000g"}, {},
                     {"network": 8056}):
            with self.subTest(body=body):
                self.assertEqual(self.post("/api/addons/zerotier/join", body), invalid)
                self.assertEqual(self.post("/api/addons/zerotier/leave", body), invalid)
        self.printer.set_fake_state("zerotier-one", {"info": ZT_INFO, "networks": [], "fail": ["join"]})
        self.assertEqual(self.post("/api/addons/zerotier/join", {"network": "8056c2e21c000003"}),
                         (502, {"error": "ZeroTier isn't answering yet. It can take a few seconds after starting."}))
        self.printer.path(ZEROTIER).unlink()
        self.assertEqual(self.post("/api/addons/zerotier/leave", {"network": "8056c2e21c000003"})[0], 502)


for_each_implementation("addons", globals(), Remote)
