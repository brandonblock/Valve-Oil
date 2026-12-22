"""Hundreds of uses of a network share whose server is frozen leave nothing of themselves on the printer
(openspec/specs/valve-oil-system, "Share connections never pile up"). A module of its own, as it takes half a minute."""
from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.share_server import wait_until
from installer.tests.interface.test_shares import LINUX, PASSWORD, SETTINGS, Shares, children


class Piling(Shares):
    """The waits here are so short that 600 uses of a frozen server take under a minute."""

    time_scale = 0.004

    def start(self) -> None:
        # Saving it through the service would have to be done within 40 ms.
        self.printer.write(SETTINGS, json.dumps({"kind": "ftp", "server": f"127.0.0.1:{self.server.port}",
                                                 "folder": "/prints", "user": "printer", "password": PASSWORD}))
        super().start()

    def test_hundreds_of_uses_leave_nothing(self) -> None:
        self.server.fault = ("listing", "freeze")
        self.post("list", path="")
        before = self.kept()
        most, stop = [0], threading.Event()

        def count() -> None:
            while not stop.wait(0.02 if LINUX else 0.2):
                most[0] = max(most[0], len(children(self.pid)))
        counting = threading.Thread(target=count)
        counting.start()
        for number in range(500):
            self.server.fault = ("sign-in" if number % 2 else "listing", "freeze")
            status, answer = self.post("list", path="a b" if number % 3 else "")
            self.assertEqual(status, 502, answer)
        self.server.fault = ("copy", "freeze")
        for _ in range(100):
            status, answer = self.post("copy", path="part.gcode")
            self.assertEqual(status, 200, answer)
            self.post("cancel", id=answer["copy"]["id"])
            self.assertEqual(self.ended(answer["copy"]["id"], 5)["state"], "failed")
        stop.set()
        counting.join()
        self.assertLessEqual(most[0], 1)
        self.assert_nothing_left()
        # The server's threads for requests end a little after them.
        wait_until(lambda: all(now <= was + 2 for now, was in zip(self.kept(), before)), 10,
                   f"as many threads and descriptors as before ({before}), not {self.kept()}")

    def kept(self) -> tuple[int, int]:
        self.state()  # keeps the service from exiting
        if not LINUX:
            return 0, 0
        return len(list(Path(f"/proc/{self.pid}/task").iterdir())), len(self.descriptors())


for_each_implementation("shares", globals(), Piling)

del Piling, Shares

if __name__ == "__main__":
    unittest.main()
