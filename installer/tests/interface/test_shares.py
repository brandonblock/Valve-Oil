"""vo-shares lists the network share and copies print files from it, on 127.0.0.1:7139 (openspec/specs/valve-oil-system,
"Nothing on a share can hang the printer" and "Share connections never pile up"). These run it against
`share_server.ShareServer`, a server that can freeze, trickle, reset, or close at any point, and look for the processes,
connections, and open files that would be left. scripts/check_shares.py does the same with real servers.

Waits are a tenth as long as on the printer unless a test says otherwise."""
from __future__ import annotations

import http.client
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from installer.tests.interface.harness import FakeMoonraker, Printer, Service, for_each_implementation, port
from installer.tests.interface.share_server import ShareServer, wait_until

LINUX = sys.platform == "linux"
SCALE = 0.1
SIGN_IN, LISTING, COPY = 10.0, 20.0, 15.0
GCODES = "/home/qidi/printer_data/gcodes"
SETTINGS = "/home/qidi/printer_data/valve_oil/share.json"
PASSING = "/home/qidi/.cache/valve-oil/shares"
PASSWORD = "secret horse"
BIG = b"G1 X1 Y1\n" * 60_000  # over 500 KB, so a copy has many blocks
MODIFIED = 1767323045  # 2026-01-02 03:04:05 UTC
FAULTS = ("freeze", "trickle", "reset", "close")


def children(pid: int) -> list[int]:
    """The processes `pid` started that are still there, ended ones it hasn't waited for included."""
    if LINUX:
        found = []
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:
                if int(stat.read_text().rpartition(")")[2].split()[1]) == pid:
                    found.append(int(stat.parent.name))
            except OSError:
                pass
        return found
    listed = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
    return [int(line.split()[0]) for line in listed.splitlines() if int(line.split()[1]) == pid]


def connections(server_port: int) -> list[str]:
    """This machine's connections to a port of its own, from the client's side, in any state. Linux only."""
    found = []
    for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
        fields = line.split()
        if int(fields[2].rpartition(":")[2], 16) == server_port:
            found.append(fields[3])
    return found


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # One that ended and wasn't waited for, as by a stopped service, is a zombie.
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class Shares:
    implementation = None
    time_scale: float | None = SCALE

    def setUp(self) -> None:
        self.printer = Printer(time_scale=self.time_scale)
        self.addCleanup(self.printer.remove)
        self.gcodes = self.printer.path(GCODES)
        self.gcodes.mkdir(parents=True)
        self.moonraker = FakeMoonraker(self.printer)
        self.addCleanup(self.moonraker.close)
        self.server = ShareServer({"prints/part.gcode": BIG, "prints/notes.txt": b"no", "prints/a b/Größe.gcode": b"G28\n"},
                                  password=PASSWORD)
        self.server.trickle_seconds = SCALE
        self.addCleanup(self.server.close)
        self.start()

    def start(self) -> None:
        self.service = Service(self.implementation, self.printer).start()
        self.addCleanup(self.end, self.service)
        self.assertTrue(self.service.wait_ready())
        self.pid = self.service.process.pid

    def end(self, service: Service) -> None:
        if service.process.poll() is None:
            service.process.send_signal(signal.SIGCONT)
            service.stop()
        else:
            service.process.stdout.close()

    # ---- Requests ----

    def request(self, method: str, path: str, body: dict | None = None, header: str | None = "shares") -> tuple[int, dict]:
        connection = http.client.HTTPConnection("127.0.0.1", port(7139), timeout=60)
        try:
            headers = {"Content-Type": "application/json"} | ({"X-Valve-Oil": header} if header else {})
            connection.request(method, path, None if body is None else json.dumps(body), headers)
            answer = connection.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            connection.close()

    def post(self, name: str, **body) -> tuple[int, dict]:
        return self.request("POST", f"/api/{name}", body)

    def state(self) -> dict:
        return self.request("GET", "/api/state")[1]

    def save(self, **changes) -> tuple[int, dict]:
        return self.post("save", **({"kind": "ftp", "server": f"127.0.0.1:{self.server.port}", "folder": "/prints",
                                     "user": "printer", "password": PASSWORD} | changes))

    def share(self) -> None:
        status, answer = self.save()
        self.assertEqual(status, 200, answer)

    def copied(self, path: str = "part.gcode", timeout: float = 20.0) -> dict:
        """The copy of `path` once it has ended."""
        status, answer = self.post("copy", path=path)
        self.assertEqual(status, 200, answer)
        return self.ended(answer["copy"]["id"], timeout)

    def ended(self, copy_id: int, timeout: float = 20.0) -> dict:
        state = {}

        def ended() -> bool:
            state.update(self.state()["copy"])
            self.assertEqual(state["id"], copy_id)
            return state["state"] != "copying"
        wait_until(ended, timeout, "the copy ends")
        return state

    def copying(self, path: str = "part.gcode") -> int:
        """Start a copy and wait until some of it is here."""
        status, answer = self.post("copy", path=path)
        self.assertEqual(status, 200, answer)
        wait_until(lambda: self.state()["copy"]["copied"] > 0, 5, "the copy gets going")
        return answer["copy"]["id"]

    # ---- What is left ----

    def files(self) -> list[str]:
        return sorted(str(path.relative_to(self.gcodes)) for path in self.gcodes.rglob("*") if path.is_file())

    def assert_nothing_left(self, message: str = "") -> None:
        self.assertEqual(children(self.pid), [], message)
        passing = self.printer.path(PASSING)
        self.assertEqual(list(passing.iterdir()) if passing.exists() else [], [], message)
        if LINUX:
            self.assertEqual(connections(self.server.port), [], message)
            targets = [os.readlink(link) for link in self.descriptors()]
            self.assertEqual([target for target in targets if "(deleted)" in target], [], message)

    def descriptors(self) -> list[Path]:
        found = []
        for link in Path(f"/proc/{self.pid}/fd").iterdir():
            try:
                os.readlink(link)
                found.append(link)
            except OSError:
                pass
        return found


class Using(Shares):
    def test_a_share_is_saved_only_once_it_opens(self) -> None:
        self.assertEqual(self.state(), {"share": None, "copy": None})
        self.assertEqual(self.post("list", path="")[1]["code"], "none")
        status, answer = self.save(password="wrong")
        self.assertEqual((status, answer["code"]), (502, "signin"))
        # The server repeats the password it was sent, and the answer doesn't.
        self.assertNotIn("wrong", json.dumps(answer))
        self.assertEqual(self.save(folder="/nothing")[1]["code"], "notfound")
        self.assertIsNone(self.state()["share"])
        self.share()
        shown = {"kind": "ftp", "server": f"127.0.0.1:{self.server.port}", "folder": "/prints", "user": "printer",
                 "password": True}
        self.assertEqual(self.state()["share"], shown)
        saved = self.printer.path(SETTINGS)
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        # One that doesn't open leaves the one before.
        self.assertEqual(self.save(password="wrong")[0], 502)
        self.assertEqual(self.state()["share"], shown)
        # Another server gets no password it wasn't given.
        other = ShareServer({}, password=PASSWORD)
        self.addCleanup(other.close)
        body = {"kind": "ftp", "server": f"127.0.0.1:{other.port}", "folder": "", "user": "printer"}
        self.assertEqual(self.post("save", **body)[1]["code"], "password")
        self.assertEqual(other.accepted, 0)
        # The same one keeps it.
        self.assertEqual(self.post("save", **(body | {"server": f"127.0.0.1:{self.server.port}"}))[0], 200)
        self.assertEqual(self.post("remove")[1]["share"], None)
        self.assertFalse(saved.exists())

    def test_the_share_is_there_after_a_restart_and_the_password_nowhere_else(self) -> None:
        self.share()
        self.server.fault = ("listing", "freeze")
        listing = threading.Thread(target=self.post, args=("list",), kwargs={"path": ""})
        listing.start()
        wait_until(lambda: children(self.pid), 5, "a worker")
        running = subprocess.run(["ps", "axww", "-o", "command"], capture_output=True, text=True).stdout
        self.assertIn("share-worker", running)
        self.assertNotIn(PASSWORD, running)
        listing.join()
        self.service.stop()
        self.assertNotIn(PASSWORD, self.service.output)
        self.server.fault = None
        self.start()
        self.assertEqual(self.post("list", path="")[0], 200)

    def test_listings_have_folders_and_print_files(self) -> None:
        self.server.extra_entries = [("type=file;size=1;", "../up.gcode"), ("type=file;size=1;", ".hidden.gcode"),
                                     ("type=file;size=1;", "bell\x07.gcode"), ("type=OS.unix=slink:/etc;", "link"),
                                     ("type=dir;", ".."), ("type=file;size=9;", "whole.gcode.3mf")]
        self.share()
        status, answer = self.post("list", path="")
        self.assertEqual(status, 200)
        self.assertFalse(answer["more"])
        found = {entry["name"]: entry for entry in answer["entries"]}
        self.assertEqual(sorted(found), ["a b", "part.gcode", "whole.gcode.3mf"])
        self.assertEqual(found["part.gcode"], {"name": "part.gcode", "folder": False, "size": len(BIG), "modified": MODIFIED})
        self.assertTrue(found["a b"]["folder"])
        self.server.extra_entries = []
        self.assertEqual([entry["name"] for entry in self.post("list", path="a b")[1]["entries"]], ["Größe.gcode"])
        for path in ("..", "a b/../..", "/etc", "a//b"):
            self.assertEqual(self.post("list", path=path)[1]["code"], "path", path)
        self.assert_nothing_left()

    def test_a_copy_appears_whole_and_is_made_again_only_when_it_changed(self) -> None:
        self.share()
        copy = self.copied()
        self.assertEqual((copy["state"], copy["file"], copy["size"]), ("done", "Share/part.gcode", len(BIG)))
        path = self.gcodes / "Share/part.gcode"
        self.assertEqual(path.read_bytes(), BIG)
        self.assertEqual(int(path.stat().st_mtime), MODIFIED)
        fetched = lambda: sum(command.startswith("RETR") for command in self.server.commands)
        self.assertEqual(self.copied()["state"], "done")
        self.assertEqual(fetched(), 1)
        self.server.files["prints/part.gcode"] = b"G28\n"
        self.assertEqual(self.copied()["state"], "done")
        self.assertEqual((fetched(), path.read_bytes()), (2, b"G28\n"))
        self.assertEqual(self.copied("a b/Größe.gcode")["state"], "done")
        self.assertEqual(self.files(), ["Share/a b/Größe.gcode", "Share/part.gcode"])
        for wrong in ("notes.txt", "../part.gcode", "", "/part.gcode"):
            self.assertEqual(self.post("copy", path=wrong)[1]["code"], "path", wrong)
        self.assert_nothing_left()

    def test_a_copy_is_done_once_moonraker_has_read_the_file(self) -> None:
        read = threading.Event()
        self.addCleanup(read.set)
        self.moonraker.routes["POST /server/files/metascan"] = lambda _body: (read.wait(10), {"result": {}})[1]
        self.share()
        status, answer = self.post("copy", path="part.gcode")
        self.assertEqual(status, 200, answer)
        scan = ("POST", "/server/files/metascan", '{"filename": "Share/part.gcode"}')
        wait_until(lambda: scan in self.moonraker.requests, 10, "Moonraker is asked to read the file")
        self.assertEqual(self.files(), ["Share/part.gcode"])
        self.assertEqual(self.state()["copy"]["state"], "copying")
        read.set()
        self.assertEqual(self.ended(answer["copy"]["id"])["state"], "done")

    def test_a_copy_that_cannot_be_kept_is_refused(self) -> None:
        self.share()
        self.server.claimed_size = 10 ** 15
        self.assertEqual(self.copied()["failure"]["code"], "space")
        self.server.claimed_size = None
        outside = self.printer.path("/home/qidi/outside")
        outside.mkdir()
        (self.gcodes / "Share").symlink_to(outside)
        self.assertEqual(self.copied()["failure"]["code"], "storage")
        self.assertEqual(list(outside.iterdir()), [])
        self.assert_nothing_left()

    def test_only_a_page_of_this_printer_can_use_it(self) -> None:
        self.share()
        before = self.server.accepted
        self.assertEqual(self.request("POST", "/api/list", {"path": ""}, header=None)[0], 403)
        self.assertEqual(self.request("GET", "/api/list")[0], 404)
        self.assertEqual(self.server.accepted, before)


class Ending(Shares):
    def check_ends(self, place: str, how: str, use, limit: float, ftp: bool = True) -> None:
        """Whatever the server does, `use` ends at its limit and nothing of it is left while the server still does it."""
        self.server.fault = (place, how)
        started = time.monotonic()
        code = use()
        took = time.monotonic() - started
        name = f"{place} {how}"
        self.assertIn(code, ("lost", "unreachable", "notfound", "other"), name)
        self.assertLess(took, limit * SCALE + 1.0, name)
        # The other clients don't wait for the rest of an answer that isn't their protocol's.
        if how == "freeze" or how == "trickle" and ftp:
            self.assertEqual(code, "unreachable" if place == "sign-in" else "lost", name)
            self.assertGreater(took, limit * SCALE * 0.9, name)
        self.assert_nothing_left(name)
        self.assertEqual([name for name in self.files() if name.startswith("Share")], [], name)

    def test_every_use_ends_whatever_the_server_does(self) -> None:
        self.share()
        list_folder = lambda: self.post("list", path="")[1].get("code")
        copy = lambda: self.copied()["failure"]["code"]
        for how in FAULTS:
            self.check_ends("sign-in", how, list_folder, SIGN_IN)
            self.check_ends("listing", how, list_folder, LISTING)
            self.check_ends("copy", how, copy, COPY)
            for kind in ("smb", "nfs"):
                self.check_ends("sign-in", how, lambda: self.save(kind=kind, folder="prints")[1].get("code"), SIGN_IN,
                                ftp=False)
        self.server.fault = None
        self.assertEqual(self.copied()["state"], "done")

    def test_a_cancelled_copy_leaves_nothing(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        copy_id = self.copying()
        self.post("cancel", id=copy_id + 1)
        self.assertEqual(self.state()["copy"]["state"], "copying")
        self.post("cancel", id=copy_id)
        self.assertEqual(self.ended(copy_id, 1.0)["failure"]["code"], "cancelled")
        wait_until(lambda: not children(self.pid), 0.5, "the worker is gone")
        self.assert_nothing_left()

    def test_removing_the_share_ends_its_copy(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        copy_id = self.copying()
        self.assertEqual(self.post("remove")[0], 200)
        self.assertEqual(self.ended(copy_id, 1.0)["state"], "failed")
        self.assert_nothing_left()

    def test_a_worker_ends_itself_while_the_service_hangs(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        self.copying()
        worker, = children(self.pid)
        os.kill(self.pid, signal.SIGSTOP)
        wait_until(lambda: not alive(worker), (COPY + 1) * SCALE + 1.0, "the worker's own alarm")
        if LINUX:
            self.assertEqual(connections(self.server.port), [])
        os.kill(self.pid, signal.SIGCONT)
        self.server.fault = None
        wait_until(lambda: self.state()["copy"]["state"] == "failed", 2, "the service notices")
        self.assertEqual(self.copied()["state"], "done")

    def test_a_worker_ends_with_its_service(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        self.copying()
        worker, = children(self.pid)
        self.service.process.kill()
        self.service.process.wait()
        # Only Linux tells a process that its parent is gone. Elsewhere its alarm ends it.
        wait_until(lambda: not alive(worker), 1.0 if LINUX else (COPY + 1) * SCALE + 1.0, "the worker")
        if LINUX:
            self.assertEqual(connections(self.server.port), [])
        self.server.fault = None
        self.start()
        self.assertEqual(self.copied()["state"], "done")
        self.assertEqual(self.files(), ["Share/part.gcode"])

    def test_a_stop_does_not_wait_for_the_server(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        self.copying()
        worker, = children(self.pid)
        started = time.monotonic()
        self.assertEqual(self.service.stop(), 0)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertFalse(alive(worker))

    def test_a_copy_ends_when_the_printer_gets_busy(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        idle = self.moonraker.objects
        for busy in ({"print_stats": {"state": "printing"}}, {"print_stats": {"state": "paused"}},
                     {"print_stats": {"state": "standby"}, "idle_timeout": {"state": "Printing"}}, None):
            copy_id = self.copying()
            if busy is None:
                self.moonraker.drop = True
            else:
                self.moonraker.objects = busy
            self.assertEqual(self.ended(copy_id, 3.0)["failure"]["code"], "printing", busy)
            self.assert_nothing_left()
            accepted = self.server.accepted
            self.assertEqual(self.post("list", path="")[1]["code"], "printing", busy)
            self.assertEqual(self.server.accepted, accepted, "a busy printer opened a connection")
            self.moonraker.drop, self.moonraker.objects = False, idle
        # One answer missed isn't a busy printer, and neither is a stopped Klipper.
        self.server.fault = None
        self.moonraker.routes["GET /printer/objects/query"] = (503, {"error": {"message": "Klippy Host not connected"}})
        self.assertEqual(self.copied()["state"], "done")


class Turns(Shares):
    def test_one_use_at_a_time_and_four_wait(self) -> None:
        self.share()
        self.server.fault = ("copy", "freeze")
        accepted = self.server.accepted
        self.copying()
        answers: list[tuple[int, dict]] = []
        waiting = [threading.Thread(target=lambda path=path: answers.append(self.post("list", path=path)))
                   for path in ("a b", "", "b", "c")]
        for thread in waiting:
            thread.start()
        time.sleep(0.3)  # until all four wait, which nothing shows
        self.assertEqual(self.post("list", path="d")[1]["code"], "waiting")
        self.assertEqual(len(children(self.pid)), 1)
        self.server.fault = None
        for thread in waiting:
            thread.join()
        self.assertEqual(sorted(status for status, _ in answers), [200, 200, 502, 502])
        self.assertGreater(self.server.accepted, accepted)
        self.assert_nothing_left()

    def test_a_folder_asked_for_twice_is_listed_once(self) -> None:
        self.share()
        self.server.fault = ("listing", "freeze")
        before = sum(command == "MLSD" for command in self.server.commands)
        threads = [threading.Thread(target=self.post, args=("list",), kwargs={"path": ""}) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(command == "MLSD" for command in self.server.commands) - before, 1)
        self.assert_nothing_left()


class Unused(Shares):
    time_scale = 0.02

    def test_the_service_exits_when_nothing_uses_it(self) -> None:
        self.share()
        accepted = self.server.accepted
        started = time.monotonic()
        self.assertEqual(self.service.process.wait(timeout=10), 0)
        self.assertGreater(time.monotonic() - started, 0.9 * 60 * self.time_scale)
        self.assertEqual(self.server.accepted, accepted, "the share was contacted with nobody using it")


for _base in (Using, Ending, Turns, Unused):
    for_each_implementation("shares", globals(), _base)

del Using, Ending, Turns, Unused, _base

if __name__ == "__main__":
    unittest.main()
