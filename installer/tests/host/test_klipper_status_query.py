"""Valve Oil's Klipper answers a plain `objects/query` at once (klipper/klippy/webhooks.py QueryStatusHelper). Klipper
sent each query's answer from its subscription pass, which QIDI runs once a second, so every client that asks Klipper's
state through Moonraker (vo-status, Valve Oil UI, the VO screen's one-shot reads) waited up to a second per query.
Subscriptions stay on the pass, and a query leaves what they were last sent alone. A subscription to a whole object
also gets the fields the object gains later, which Klipper left out until upstream's c8d9a79e5. These run the tree's own
reactor and QueryStatusHelper."""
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
    subscription pass runs `on_wait`, and fails without one, as nothing runs the pass until the test does."""

    NOW = 0.0
    NEVER = 9999999999999999.0

    def __init__(self) -> None:
        self.clock = 100.0
        self.timers = []
        self.on_wait = None

    def monotonic(self) -> float:
        return self.clock

    def register_timer(self, callback, waketime):
        self.timers.append(callback)
        return callback

    def unregister_timer(self, timer) -> None:
        self.timers.remove(timer)

    def completion(self):
        reactor = self

        class Completion:
            def complete(self, result) -> None:
                self.result = result

            def wait(self):
                if reactor.on_wait is None:
                    raise AssertionError("the request waited for the subscription pass")
                reactor.on_wait()
                return self.result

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

    def test_a_status_that_reads_another_reads_it_with_the_pass(self) -> None:
        box = CountedThing({"boxes": [{"aht20_temp": 30.0}]})
        seen = []

        class Reader:
            """A module whose own status reads box_extras', as Valve Oil's Box runout continue does."""

            def get_status(self, eventtime: float) -> dict:
                current = webhooks.status_pass
                self.assertion = current is not None and current[0] == eventtime
                seen.append(current[1]("box_extras"))
                return {"read": True}

        reader = Reader()
        self.printer.objects.update(box_extras=box, vo_reader=reader)
        ui = Connection()
        # The reader before box_extras, so it reads box_extras first.
        self.subscribe({"vo_reader": None, "box_extras": None}, ui)
        self.status_pass()
        box.status = {"boxes": [{"aht20_temp": 30.04}]}
        self.status_pass()

        self.assertTrue(reader.assertion)
        self.assertEqual(box.calls, 2)
        self.assertIsNone(webhooks.status_pass)
        # The reader saw the status the subscriber was sent, held temperature included.
        self.assertEqual(seen[-1], {"boxes": [{"aht20_temp": 30.0}]})
        self.assertIs(seen[-1], self.helper.last_query["box_extras"])
        self.assertEqual(ui.sent[0]["params"]["status"]["box_extras"], {"boxes": [{"aht20_temp": 30.0}]})
        self.assertEqual(len(ui.sent), 1)

    def test_the_pass_is_ended_when_a_status_fails(self) -> None:
        class Broken:
            def get_status(self, eventtime: float) -> dict:
                raise RuntimeError("broken")

        self.printer.objects["broken"] = Broken()
        self.subscribe({"broken": None}, Connection())
        with self.assertRaisesRegex(RuntimeError, "broken"):
            self.status_pass()
        self.assertIsNone(webhooks.status_pass)

    def joins(self, objects: dict) -> tuple[dict, Connection]:
        """A client that subscribes between passes, as Klipper's API socket takes it: its answer and connection."""
        connection = Connection()
        request = Request(objects, connection)
        self.reactor.on_wait = self.status_pass
        try:
            self.helper._handle_subscribe(request)
        finally:
            self.reactor.on_wait = None
        return request.answer["status"], connection

    def updates(self, *connections: Connection) -> list:
        """Run a pass and give what it sent each connection, None for nothing."""
        before = [len(connection.sent) for connection in connections]
        self.status_pass()
        return [connection.sent[-1]["params"]["status"] if len(connection.sent) > count else None
                for connection, count in zip(connections, before)]

    def test_a_whole_object_subscription_follows_fields_that_come_and_go(self) -> None:
        """Clients of every kind at once: whole objects, some fields, and a field that isn't there yet."""
        thing = self.printer.objects["thing"] = Thing({"a": 1, "b": 2})
        answer, whole = self.joins({"thing": None})
        self.assertEqual(answer, {"thing": {"a": 1, "b": 2}})
        answer, some = self.joins({"thing": ["a", "late"]})
        self.assertEqual(answer, {"thing": {"a": 1, "late": None}})
        clients = (whole, some, self.moonraker)
        self.assertEqual(self.updates(*clients), [None, None, None])

        thing.status = {"a": 1, "b": 2, "late": 3, "empty": None}
        self.assertEqual(self.updates(*clients), [{"thing": {"late": 3, "empty": None}}, {"thing": {"late": 3}}, None])
        thing.status = {"a": 1, "b": 2, "late": 4, "empty": None}
        self.assertEqual(self.updates(*clients), [{"thing": {"late": 4}}, {"thing": {"late": 4}}, None])
        # A field goes as another comes, so the object has as many as before.
        thing.status = {"a": 1, "b": 2, "empty": None, "other": 5}
        self.assertEqual(self.updates(*clients), [{"thing": {"late": None, "other": 5}}, {"thing": {"late": None}}, None])
        self.assertEqual(self.updates(*clients), [None, None, None])

    def test_a_client_that_subscribes_between_passes_misses_nothing(self) -> None:
        thing = self.printer.objects["thing"] = Thing({"a": 1})
        _, first = self.joins({"thing": None})
        thing.status = {"a": 1, "b": 2}
        answer, second = self.joins({"thing": None})
        # The pass that answers the new client tells the first one what changed.
        self.assertEqual(answer, {"thing": {"a": 1, "b": 2}})
        self.assertEqual(first.sent[-1]["params"]["status"], {"thing": {"b": 2}})
        self.assertEqual(second.sent, [])
        thing.status = {"b": 2, "c": 3}
        self.assertEqual(self.updates(first, second), [{"thing": {"a": None, "c": 3}}] * 2)

    def test_an_object_with_no_status_at_first_is_followed(self) -> None:
        thing = self.printer.objects["thing"] = Thing({})
        answer, whole = self.joins({"thing": None})
        self.assertEqual(answer, {"thing": {}})
        thing.status = {"a": 1}
        self.assertEqual(self.updates(whole), [{"thing": {"a": 1}}])
        thing.status = {}
        self.assertEqual(self.updates(whole), [{"thing": {"a": None}}])

    def test_the_box_controller_sends_nested_changes_and_late_fields(self) -> None:
        """QIDI's Klipper sends only what changed inside multi_color_controller's fields, as its clients merge it."""
        box = self.printer.objects["multi_color_controller"] = Thing(
            {"box": {"slots": {"a": 1, "b": 2}, "count": 1}, "task": {"step": "idle"}})
        _, whole = self.joins({"multi_color_controller": None})
        _, some = self.joins({"multi_color_controller": ["box"]})
        box.status = {"box": {"slots": {"a": 1, "b": 3}, "count": 1}, "task": {"step": "idle"}, "extra": {"id": "Q"}}
        changed = {"box": {"slots": {"b": 3}}}
        self.assertEqual(self.updates(whole, some), [{"multi_color_controller": {**changed, "extra": {"id": "Q"}}},
                                                     {"multi_color_controller": changed}])
        box.status = {"box": {"slots": {"a": 1, "b": 3}, "count": 1}, "extra": {"id": "Q"}}
        self.assertEqual(self.updates(whole, some), [{"multi_color_controller": {"task": None}}, None])

    def test_each_object_is_read_once_a_pass_whoever_asks(self) -> None:
        thing = self.printer.objects["thing"] = CountedThing({"a": 1})
        clients = [self.joins({"thing": fields})[1] for fields in (None, ["a"], None)]
        thing.calls = 0
        thing.status = {"a": 2, "late": 1}
        self.updates(*clients)
        self.assertEqual(thing.calls, 1)


class CountedThing(Thing):
    def __init__(self, status: dict) -> None:
        Thing.__init__(self, status)
        self.calls = 0

    def get_status(self, eventtime: float) -> dict:
        self.calls += 1
        return Thing.get_status(self, eventtime)


if __name__ == "__main__":
    unittest.main()
