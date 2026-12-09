"""Valve Oil's Klipper answers a plain `objects/query` at once (klipper/klippy/webhooks.py QueryStatusHelper). Klipper
sent each query's answer from its subscription pass, which QIDI runs once a second, so every client that asks Klipper's
state through Moonraker (vo-status, Valve Oil UI, the VO screen's one-shot reads) waited up to a second per query.
Subscriptions stay on the pass, and a query leaves what they were last sent alone. These run the tree's own reactor
and QueryStatusHelper."""
from __future__ import annotations

import sys
import unittest

from installer.tests.helpers import REPO_ROOT

KLIPPY = REPO_ROOT / "klipper/klippy"
if str(KLIPPY) not in sys.path:
    sys.path.insert(0, str(KLIPPY))

import webhooks  # noqa: E402  (Valve Oil's Klipper's)


class Reactor:
    """Klipper's reactor as QueryStatusHelper uses it, with a clock the test sets. A request that waits for the
    subscription pass fails, as nothing runs the pass until the test does."""

    NOW = 0.0
    NEVER = 9999999999999999.0

    def __init__(self) -> None:
        self.clock = 100.0
        self.timers = []

    def monotonic(self) -> float:
        return self.clock

    def register_timer(self, callback, waketime):
        self.timers.append(callback)
        return callback

    def unregister_timer(self, timer) -> None:
        self.timers.remove(timer)

    def completion(self):
        class Completion:
            def complete(self, result) -> None:
                pass

            def wait(self):
                raise AssertionError("the request waited for the subscription pass")

        return Completion()


class Thing:
    def __init__(self, status: dict) -> None:
        self.status = status

    def get_status(self, eventtime: float) -> dict:
        return dict(self.status)


class Endpoints:
    def __init__(self) -> None:
        self.endpoints = {}

    def register_endpoint(self, path, callback) -> None:
        self.endpoints[path] = callback


class Printer:
    def __init__(self, klipper_reactor) -> None:
        self.reactor = klipper_reactor
        self.objects = {"webhooks": Endpoints(), "print_stats": Thing({"state": "standby", "filename": ""}),
                        "extruder": Thing({"target": 0.0, "temperature": 25.0})}

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def lookup_objects(self):
        return list(self.objects.items())


class Connection:
    def __init__(self) -> None:
        self.sent = []

    def is_closed(self) -> bool:
        return False

    def send(self, message) -> None:
        self.sent.append(message)


class Request:
    def __init__(self, objects: dict, connection: Connection | None = None) -> None:
        self.objects, self.connection, self.answer = objects, connection, None

    def get_dict(self, key, default=None):
        return self.objects if key == "objects" else (default if default is not None else {})

    def get_client_connection(self):
        return self.connection

    def send(self, message) -> None:
        self.answer = message

    def error(self, message):
        return Exception(message)


class StatusQueryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reactor = Reactor()
        self.printer = Printer(self.reactor)
        self.helper = webhooks.QueryStatusHelper(self.printer)
        # Moonraker's subscription, which a printer always has, and its pass once a second.
        self.moonraker = Connection()
        self.subscribe({"print_stats": None, "extruder": ["temperature"]}, self.moonraker)
        self.status_pass()

    def subscribe(self, objects: dict, connection: Connection) -> None:
        self.helper.clients[connection] = (connection, objects, connection.send, {})
        if self.helper.query_timer is None:
            self.helper.query_timer = self.reactor.register_timer(self.helper._do_query, self.reactor.NOW)

    def status_pass(self) -> None:
        self.reactor.clock += webhooks.SUBSCRIPTION_REFRESH_TIME
        self.helper._do_query(self.reactor.clock)

    def query(self, objects: dict) -> dict:
        request = Request(objects)
        self.helper._handle_query(request)
        return request.answer

    def test_a_query_is_answered_at_once_and_subscriptions_keep_their_pass(self) -> None:
        answer = self.query({"print_stats": ["state", "missing"], "extruder": None, "gone": None})
        self.assertEqual(answer, {"eventtime": self.reactor.clock, "status": {
            "print_stats": {"state": "standby", "missing": None},
            "extruder": {"target": 0.0, "temperature": 25.0}, "gone": {}}})
        # A change a query has shown is still sent to the subscriber at its pass, and only the change.
        self.printer.objects["print_stats"].status["state"] = "printing"
        self.assertEqual(self.query({"print_stats": ["state"]})["status"], {"print_stats": {"state": "printing"}})
        sent = len(self.moonraker.sent)
        self.status_pass()
        self.assertEqual(len(self.moonraker.sent), sent + 1)
        self.assertEqual(self.moonraker.sent[-1]["params"]["status"], {"print_stats": {"state": "printing"}})

    def test_a_subscription_is_answered_from_the_pass(self) -> None:
        with self.assertRaisesRegex(AssertionError, "waited for the subscription pass"):
            self.helper._handle_subscribe(Request({"print_stats": None}, Connection()))

    def test_a_query_holds_box_temperatures_as_the_subscription_saw_them(self) -> None:
        self.printer.objects["box_extras"] = Thing({"boxes": [{"aht20_temp": 30.0}]})
        self.subscribe({"box_extras": None}, Connection())
        self.status_pass()
        for temperature, shown in ((30.04, 30.0), (30.2, 30.2)):
            with self.subTest(temperature=temperature):
                self.printer.objects["box_extras"].status = {"boxes": [{"aht20_temp": temperature}]}
                self.assertEqual(self.query({"box_extras": ["boxes"]})["status"]["box_extras"]["boxes"],
                                 [{"aht20_temp": shown}])


if __name__ == "__main__":
    unittest.main()
