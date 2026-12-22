"""vo-qidi-agent does what QIDI's touchscreen app did besides drawing the screen (openspec/specs/qidi-app-duties): it is
the Moonraker agent QIDI's components call, under the app's name and QIDI's firmware version, it writes the print state
a power-loss resume reads as the app wrote it, it restarts Klipper after the errors the app resumed from and resumes a print
that was printing, and it saves box_count. These run the agent as systemd does against a fake Moonraker socket; the error list,
files, LAN discovery, and the camera keeper it also runs have their own modules."""
from __future__ import annotations

import json
import threading
import time

from installer.tests.interface.agent_printer import BY_ID, MANIFEST, SOC_FILES, SUBSCRIBED, AgentCase, manifest
from installer.tests.interface.harness import WAIT, for_each_implementation

IDENTITY = {"client_name": "QD_MAX4", "version": "01.01.07.02", "type": "agent", "url": "local"}


def compact(value) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


class Agent(AgentCase):
    time_scale = 0.05

    def test_it_connects_as_qidis_app_and_answers_its_methods(self) -> None:
        self.start()
        # QIDI's components find the agent by the app's own identity.
        self.assertEqual(self.moonraker.called("server.connection.identify"), [IDENTITY])
        [subscribed] = self.moonraker.called("printer.objects.subscribe")
        self.assertEqual(subscribed, {"objects": SUBSCRIBED})

        for method in ("qidiclient.files.list", "qidiclient.files.stats", "qidiclient.config.offical_filament_list"):
            with self.subTest(method=method):
                self.assertEqual(self.result(method), self.result("api." + method))
        self.assertEqual(self.result("get_all_error_list"), {"event": "GetAll", "results": []})

        # The error list has no api. alias, as in the app; an unknown method gets JSON-RPC's error, in its bytes.
        for method in ("api.get_all_error_list", "qidiclient.unknown"):
            answer, raw = self.request(method)
            self.assertEqual(raw, compact({"jsonrpc": "2.0", "id": answer["id"],
                                           "error": {"code": -32601, "message": f"Method not found: {method}"}}))

    def test_each_printer_is_named_as_qidis_app_names_it(self) -> None:
        for name in SOC_FILES:
            with self.subTest(name=name):
                self.printer.write(MANIFEST, manifest(name, version="01.01.02.02"))
                service = self.start()
                self.assertEqual(self.moonraker.called("server.connection.identify")[-1],
                                 {**IDENTITY, "client_name": name, "version": "01.01.02.02"})
                service.stop()

    def test_without_a_printer_name_in_qidis_manifest_it_exits_without_connecting(self) -> None:
        self.printer.write(MANIFEST, json.dumps({"SOC": {"file": "unnamed", "version": "1"}}))
        service = self.start(connected=False)
        self.assertEqual(service.process.wait(timeout=10), 1)
        self.assertEqual(self.moonraker.calls, [])

    def test_it_connects_again_after_moonraker_restarts(self) -> None:
        self.start()
        # Taken before the drop, which the agent can see as soon as the first socket is shut down.
        dropped = time.monotonic()
        self.moonraker.disconnect()
        self.moonraker.wait_for("server.connection.identify", 2)
        again = [at for at, method, _ in self.moonraker.calls if method == "server.connection.identify"][1]
        # It waits 2 s between tries.
        self.assertGreaterEqual(again - dropped, 2.0 * self.time_scale)
        self.moonraker.wait_for("printer.objects.subscribe", 2)
        self.assertEqual(self.result("get_all_error_list"), {"event": "GetAll", "results": []})


def printing(**fields) -> dict:
    """A status update during a print."""
    return {"print_stats": {"state": "printing", "info": {"current_layer": fields.pop("layer", 3)}}, **fields}


class PrintState(AgentCase):
    """The print_state rows of QIDI's config table, which QIDI's power-loss resume reads."""

    def records(self) -> list[list[tuple[str, str]]]:
        """The rows of each call."""
        return [[(item["key"], item["value"]) for item in params["items"] if item["section"] == "print_state"]
                for params in self.moonraker.called("server.database.config.update_batch")]

    def written(self) -> list[tuple[str, str]]:
        return [row for record in self.records() for row in record]

    def settled(self, update: dict) -> None:
        """Send a status update and wait until the agent has taken it, by a call that comes after it."""
        self.moonraker.status_update(update)
        self.result("get_all_error_list")

    def wait_written(self, count: int) -> list[tuple[str, str]]:
        self.moonraker.wait_until(lambda: len(self.written()) >= count, message=f"{count} rows written")
        return self.written()

    def test_the_print_state_is_written_as_qidis_app_writes_it(self) -> None:
        self.start()
        self.settled(printing(
            gcode_move={"extrude_factor": 1.0, "speed_2": 250.7, "speed_factor_2": 1 / 60,
                        "absolute_coordinates": True, "absolute_extrude": False,
                        "gcode_position": [10.0, 20.5, 0.6, 1234.5], "homing_position": [0.0, 0.0, -0.02, 0.0],
                        "base_position": [0.0, 0.0, 0.0, 0.0]},
            extruder={"target": 219.6}, heater_bed={"target": 60.0},
            **{"heater_generic chamber": {"target": 0.0}, "fan_generic cooling_fan": {"speed": 0.6}},
            virtual_sdcard={"file_position": 900, "plate_index": "1"},
            exclude_object={"excluded_objects": [], "objects": [{"name": "a", "center": [1.0, 2.0],
                                                                 "polygon": [[0.0, 0.0]]}]}))
        # Nothing until the file has moved more than 1024 bytes.
        self.assertEqual(self.written(), [])

        # Then each field that differs from the last record, in the app's order and string forms; fields at the app's
        # defaults (absolute positioning, a 0 chamber target, idle fans) aren't written.
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 2000}})
        first = [
            ("extrude_factor", "1.000000"), ("speed", "250.000000"), ("speed_factor", "0.016667"),
            ("current_layer", "3"), ("absolute_extrude", "0"), ("base_position", "[0.0,0.0,0.0,0.0]"),
            ("gcode_position", "[10.0,20.5,0.6,1234.5]"), ("homing_position", "[0.0,0.0,-0.02,0.0]"),
            ("extruder_target", "220"), ("heater_bed_target", "60"), ("cooling_fan_speed", "0.600000"),
            ("file_position", "2000"), ("plate_index", "1"), ("exclude_objects", "[]"),
            ("all_objects", '[{"center":[1.0,2.0],"name":"a","polygon":[[0.0,0.0]]}]'),
        ]
        self.assertEqual(self.wait_written(len(first)), first)

        # Only what changed is written again, and only once the file moved another 1024 bytes.
        self.settled({"gcode_move": {"gcode_position": [11.0, 20.5, 0.6, 1300.0]},
                      "virtual_sdcard": {"file_position": 2500}})
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        self.assertEqual(self.wait_written(len(first) + 2)[len(first):],
                         [("gcode_position", "[11.0,20.5,0.6,1300.0]"), ("file_position", "3100")])
        # One call for each record, which Moonraker saves whole or not at all.
        self.assertEqual([len(record) for record in self.records()], [len(first), 2])

    def test_a_print_records_the_fields_it_never_changes(self) -> None:
        # Moonraker sends only changes: flow, speed factor, plate, and no excluded objects come with the status read
        # before the print starts, and never again during it. QIDI's app records them, and a power-loss resume reads
        # the plate from them.
        self.status.update({
            "gcode_move": {"extrude_factor": 0.95, "speed_factor_2": 1 / 60},
            "virtual_sdcard": {"file_position": 0, "plate_index": 2},
            "exclude_object": {"excluded_objects": [], "objects": []}})
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 1500}))
        written = dict(self.wait_written(6))
        self.assertEqual((written["extrude_factor"], written["speed_factor"], written["plate_index"],
                          written["exclude_objects"], written["current_layer"], written["file_position"]),
                         ("0.950000", "0.016667", "2", "[]", "3", "1500"))

    def test_a_new_print_writes_its_record_from_the_start(self) -> None:
        self.start()
        self.moonraker.status_update(printing(gcode_move={"extrude_factor": 1.0}, virtual_sdcard={"file_position": 5000}))
        self.wait_written(3)
        self.settled({"print_stats": {"state": "complete"}})
        before = len(self.written())
        self.moonraker.status_update(printing(gcode_move={"extrude_factor": 1.0},
                                              virtual_sdcard={"file_position": 1500}))
        self.assertEqual(self.wait_written(before + 3)[before:],
                         [("extrude_factor", "1.000000"), ("current_layer", "3"), ("file_position", "1500")])


class PrintStateBacklog(AgentCase):
    """Rows asked for while Moonraker doesn't answer are written once each, with their newest values."""

    def methods(self) -> dict:
        self.asked, self.answering = threading.Event(), threading.Event()

        def update(params):
            self.asked.set()
            self.answering.wait(WAIT)
            return {"status": "success"}

        return {**super().methods(), "server.database.config.update_batch": update}

    def test_a_stalled_moonraker_gets_each_rows_newest_value_once(self) -> None:
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 2000}))
        # Moonraker holds the first record's answer while the print moves on twice.
        self.assertTrue(self.asked.wait(WAIT))
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        self.moonraker.status_update({"print_stats": {"info": {"current_layer": 5}},
                                      "virtual_sdcard": {"file_position": 4200}})
        time.sleep(0.3)
        self.answering.set()
        calls = self.moonraker.wait_for("server.database.config.update_batch", 2)
        # The file position went from 2000 to 4200 while the first record waited; only 4200 is written.
        self.assertEqual([[(item["key"], item["value"]) for item in params["items"]] for params in calls],
                         [[("current_layer", "3"), ("file_position", "2000")],
                          [("file_position", "4200"), ("current_layer", "5")]])


class PrintStateWithoutBatches(AgentCase):
    """A Moonraker without the batch call still gets every row."""

    def methods(self) -> dict:
        methods = {**super().methods(), "server.database.config.update": {"status": "success"}}
        del methods["server.database.config.update_batch"]
        return methods

    def test_the_rows_are_written_one_at_a_time(self) -> None:
        self.start()
        self.moonraker.status_update(printing(virtual_sdcard={"file_position": 2000}))
        self.moonraker.wait_for("server.database.config.update", 2)
        self.moonraker.status_update({"virtual_sdcard": {"file_position": 3100}})
        rows = self.moonraker.wait_for("server.database.config.update", 3)
        self.assertEqual([(params["section"], params["key"], params["value"]) for params in rows],
                         [("print_state", "current_layer", "3"), ("print_state", "file_position", "2000"),
                          ("print_state", "file_position", "3100")])
        # It is asked for a batch once.
        self.assertEqual(len(self.moonraker.called("server.database.config.update_batch")), 1)


class ErrorResume(AgentCase):
    """After the Klipper errors QIDI's app resumed from, Klipper is restarted and a printing print resumed, with the app's
    waits: 2 s after FIRMWARE_RESTART, then until Klipper is ready, then 40 s more. A paused print is offered instead."""

    time_scale = 0.05

    def scenario(self, *, layer: int = 12, message: str = "Lost communication with MCU 'mcu'",
                 after_restart: str = "ready", stops: bool = True, wait: float = 6.0,
                 state: str = "printing") -> list[str]:
        """Klipper stops with `message` during a print at `layer`, `state` (printing or paused); after FIRMWARE_RESTART it starts up and ends as
        `after_restart` has it: ready, stopped by a board that kept its configuration ("failed reset"), or stopped by
        another error. A second FIRMWARE_RESTART brings it up ready. Returns the agent's actions, waiting `wait` s
        (unscaled) for a resume that should not come."""
        self.status["print_stats"] = {"state": state, "info": {"current_layer": layer}}
        starting = {"count": 0}

        def server_info(params):
            restarts = self.gcode().count("FIRMWARE_RESTART")
            if not restarts:
                return {"klippy_state": self.klippy_state}
            starting["count"] += 1
            if starting["count"] == 1:
                return {"klippy_state": "startup"}
            return {"klippy_state": "ready" if restarts > 1 or after_restart == "ready" else "error"}

        def printer_info(params):
            text = {"failed reset": "Failed automated reset of MCU 'mcu_box1'", "error": "ADC out of range"}
            return {"state": "error", "state_message": text.get(after_restart, "")}

        self.server_info = server_info
        self.printer_info = printer_info
        self.start()
        if stops:
            self.klippy_state = "shutdown"
        self.moonraker.status_update({"webhooks": {"state": "shutdown", "state_message": message}})
        try:
            if state == "paused":
                # A paused print ends with the restarts: one, or two after a board that kept its configuration.
                self.moonraker.wait_for("printer.gcode.script", 2 if after_restart == "failed reset" else 1,
                                        timeout=wait)
            else:
                self.moonraker.wait_for("printer.print.power_off_print", timeout=wait)
        except AssertionError:
            pass
        return [params["script"] if method == "printer.gcode.script" else method
                for _, method, params in self.moonraker.calls
                if method in ("printer.gcode.script", "printer.print.power_off_print",
                              "server.history.update.one_job_id")]

    def at(self, method: str, index: int = 0) -> float:
        return [at for at, name, _ in self.moonraker.calls if name == method][index]

    def test_a_lost_mainboard_mid_print_restarts_klipper_and_resumes_the_print(self) -> None:
        self.assertEqual(self.scenario(), ["FIRMWARE_RESTART", "printer.print.power_off_print"])
        waited = self.at("printer.print.power_off_print") - self.at("printer.gcode.script")
        # 2 s, a poll or two until ready, 40 s, and a check that it is still ready.
        self.assertGreaterEqual(waited, (2 + 40) * self.time_scale)
        self.assertLess(waited, (2 + 40 + 5) * self.time_scale + 1.5)

    def test_a_board_that_kept_its_configuration_gets_one_more_firmware_restart(self) -> None:
        self.assertEqual(self.scenario(after_restart="failed reset"),
                         ["FIRMWARE_RESTART", "FIRMWARE_RESTART", "printer.print.power_off_print"])

    def test_klipper_stopped_by_another_error_after_the_restart_is_left_alone(self) -> None:
        self.assertEqual(self.scenario(after_restart="error", wait=2.0), ["FIRMWARE_RESTART"])

    def test_first_layer_and_other_errors_are_not_resumed(self) -> None:
        self.assertEqual(self.scenario(layer=1, wait=1.0), [])

    def test_other_errors_are_not_resumed(self) -> None:
        self.assertEqual(self.scenario(message="ADC out of range", wait=1.0), [])

    def test_a_paused_print_is_offered_not_resumed(self) -> None:
        # 2026-12-11: a Box dropped off USB as filament went into it during a runout pause, and the resume started the
        # printer moving and heating with the operator at it. Klipper is restarted; the job Klipper's stop ended is
        # marked interrupted, which the touchscreen and VO UI offer to resume.
        self.jobs = [{"job_id": "00002A", "status": "klippy_shutdown"}, {"job_id": "000029", "status": "completed"}]
        # Marked before the restart, since both screens read the history when Klipper is ready again.
        self.assertEqual(self.scenario(state="paused"), ["server.history.update.one_job_id", "FIRMWARE_RESTART"])
        self.assertEqual(self.moonraker.called("server.history.update.one_job_id"),
                         [{"job_id": "00002A", "update_fields": "status", "update_value": "interrupted"}])
        # Well past the 40 s the app waits before resuming.
        time.sleep(45 * self.time_scale)
        self.assertEqual(self.moonraker.called("printer.print.power_off_print"), [])

    def test_a_paused_print_after_one_more_restart_is_offered(self) -> None:
        self.jobs = [{"job_id": "00002A", "status": "klippy_shutdown"}]
        self.assertEqual(self.scenario(state="paused", after_restart="failed reset"),
                         ["server.history.update.one_job_id", "FIRMWARE_RESTART", "FIRMWARE_RESTART"])

    def test_a_newest_job_klipper_did_not_stop_is_left_as_it_is(self) -> None:
        self.jobs = [{"job_id": "00002B", "status": "cancelled"}]
        self.assertEqual(self.scenario(state="paused", wait=3.0), ["FIRMWARE_RESTART"])
        self.assertEqual(self.moonraker.called("server.history.update.one_job_id"), [])

    def test_klipper_that_does_not_stop_is_left_running(self) -> None:
        # The app waits up to 60 s for Klipper to stop; FIRMWARE_RESTART would end a print that still runs.
        self.assertEqual(self.scenario(stops=False, wait=60 * self.time_scale + 1.5), [])
        self.assertGreaterEqual(len(self.moonraker.called("server.info")), 60)


class BoxCount(AgentCase):
    def boxes(self, count: int) -> None:
        folder = self.printer.path(BY_ID)
        for path in folder.iterdir():
            path.unlink()
        names = ["usb-Klipper_QIDI_BOX_V2_4B8E2C1A-if00", "usb-Klipper_02.03.00.11_3F2A-if00",
                 "usb-Klipper_QIDI_BOX_V1_77AB-if00"]
        for name in names[:count]:
            (folder / name).write_text("")
        (folder / "usb-Klipper_rp2040_E6625C05E7-if00").write_text("")

    def test_box_count_is_saved_from_the_usb_boxes_when_it_differs(self) -> None:
        self.boxes(2)
        self.status["save_variables"] = {"variables": {"box_count": 1}}
        self.start()
        self.moonraker.wait_for("printer.gcode.script")
        self.assertEqual(self.gcode(), ["SAVE_VARIABLE VARIABLE=box_count VALUE=2"])

    def test_box_count_is_saved_again_each_time_klipper_is_ready(self) -> None:
        self.boxes(2)
        self.status["save_variables"] = {"variables": {"box_count": 2}}
        self.start()
        self.result("get_all_error_list")
        self.assertEqual(self.gcode(), [])
        self.boxes(1)
        self.moonraker.notify("notify_klippy_ready")
        self.moonraker.wait_for("printer.gcode.script")
        self.assertEqual(self.gcode(), ["SAVE_VARIABLE VARIABLE=box_count VALUE=1"])

    def test_nothing_is_saved_while_klipper_is_not_ready(self) -> None:
        self.boxes(1)
        self.klippy_state = "startup"
        self.start()
        self.moonraker.wait_for("server.info")
        self.result("get_all_error_list")
        self.assertEqual(self.gcode(), [])


for_each_implementation("qidi-agent", globals(), Agent)
for_each_implementation("qidi-agent", globals(), PrintState)
for_each_implementation("qidi-agent", globals(), PrintStateBacklog)
for_each_implementation("qidi-agent", globals(), ErrorResume)
for_each_implementation("qidi-agent", globals(), BoxCount)
