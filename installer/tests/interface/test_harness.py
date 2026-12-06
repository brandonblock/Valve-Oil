"""The interface harness runs Valve Oil's HTTP services as the printer does, against a temporary printer, a fake
Moonraker, and fake root commands, so their interface tests can run against the Python file and the vo-services
program alike. These check the harness against the Python services not yet moved."""
from __future__ import annotations

import json
import socket
import time
import unittest
import urllib.error
import urllib.request

from installer.tests.interface.harness import FakeMoonraker, Printer, Service, implementations

ADDONS_LIST = {"addons": [{"id": "octoeverywhere", "name": "OctoEverywhere", "state": "available"}]}


def wait_listening(service: Service, port: int, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if service.process.poll() is not None:
            raise AssertionError(f"{service.implementation} exited:\n{service.process.communicate()[0]}")
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.05)
    raise AssertionError(f"{service.implementation} never listened on {port}")


def request(url: str, *, data: bytes | None = None, headers: dict | None = None) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {}), timeout=10) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())


class HarnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.moonraker = FakeMoonraker(self.printer)
        self.addCleanup(self.moonraker.close)

    def started(self, service_name: str, port: int) -> Service:
        found = [item for item in implementations(service_name) if item.name == "python"]
        if not found:
            self.skipTest(f"{service_name} has no Python file any more")
        service = Service(found[0], self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        wait_listening(service, port)
        return service

    def test_status_answers_under_the_harness(self) -> None:
        self.started("status", 7133)
        status, body = request("http://127.0.0.1:7133/api/status")
        self.assertEqual(status, 200)
        self.assertIn("job", body)
        status, body = request("http://127.0.0.1:7133/api/update-now", data=b"{}",
                               headers={"Content-Type": "application/json"})
        self.assertEqual((status, body), (403, {"error": "Missing X-Valve-Oil header."}))

    def test_addons_lists_what_its_fake_addons_sh_prints_and_asks_the_fake_moonraker(self) -> None:
        script = self.printer.write("/home/qidi/valve-oil/addons.sh",
                                    f"#!/bin/sh\necho '{json.dumps(ADDONS_LIST)}'\n")
        script.chmod(0o755)
        self.started("addons", 7131)
        status, body = request("http://127.0.0.1:7131/api/addons")
        self.assertEqual(status, 200)
        self.assertEqual([entry["id"] for entry in body["addons"]], ["octoeverywhere"])
        self.assertFalse(body["printer_busy"])
        self.assertTrue(any(path.startswith("/printer/objects/query") for _, path, _ in self.moonraker.requests))

    def test_fake_moonraker_answers_on_its_socket(self) -> None:
        path = self.printer.path(FakeMoonraker.SOCKET)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(path))
            client.sendall(json.dumps({"jsonrpc": "2.0", "method": "server.info", "id": 3}).encode() + b"\x03")
            reply = client.recv(65536).split(b"\x03")[0]
        self.assertEqual(json.loads(reply), {"jsonrpc": "2.0", "id": 3, "result": {"klippy_state": "ready"}})


if __name__ == "__main__":
    unittest.main()
