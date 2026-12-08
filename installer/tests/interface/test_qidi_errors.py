"""vo-qidi-agent keeps the error list QIDI's touchscreen app kept for Moonraker's clients, from what Moonraker shows
(openspec/specs/qidi-app-duties): get_all_error_list answers it in the app's shape, and each addition and removal is
sent to every client as the app's ui_assistant_message_update event, with entries built from QIDI's error
definitions as the app built them."""
from __future__ import annotations

import json
import time

from installer.tests.interface.agent_printer import DEFINITIONS, MANIFEST, AgentCase, manifest
from installer.tests.interface.harness import for_each_implementation

# Excerpts of QIDI's definitions (QIDI_Client/resource/qidi_client_error) in the forms the printers carry.
QIDI_DEFINITIONS = {
    "QDC_100_005_000_001": {
        "0": {"message": "klipper_common_warning", "message_translation": {}, "error_code": "QDC_100_005_000_001",
              "prossess_msg_translation": {}, "error_type": 0, "weight": 0,
              "popup_stlye": {"main_pic": "NO_PIC", "is_model": False}},
        "4": {"message": "Code:QDE_004_006",
              "message_translation": {"zh_CN": "挤出机进料失败。", "en_US": "Extruder loading failure."},
              "prossess_msg_translation": {"en_US": "The filament failed to enter the extruder."}},
    },
    "QDC_100_005_015_001": {
        "0": {"message": "klipper_common_error", "message_translation": {}, "error_code": "QDC_100_005_015_001",
              "prossess_msg_translation": {}, "error_type": 3, "weight": 15},
        "2": {"message": "Lost communication with MCU",
              "message_translation": {"en_US": "Communication with MCU lost"},
              "prossess_msg_translation": {"en_US": "Please click \"Restart Firmware\" and then retry printing."}},
    },
    "QDC_100_005_005_001": {
        "0": {"message": "固件更新", "message_translation": {"en_US": "New firmware available"},
              "error_code": "QDC_100_005_005_001", "error_type": 1, "weight": "5",
              "prossess_msg_translation": {"en_US": "Update the mainboard and toolhead firmware."}},
    },
    "QDC_300_001_010_001": {
        "0": {"message": "Box耗材耗尽。",
              "message_translation": {"zh_CN": "Box耗材耗尽。", "en_US": "Box material exhausted."},
              "error_code": "QDC_300_001_010_001", "error_type": 2, "weight": 10, "popup_stlye": None,
              "prossess_msg_translation": {"en_US": "The BOX material is exhausted."}},
    },
    "QDC_200_001_005_001": {
        "0": {"message": "耗材插入", "message_translation": {"en_US": "Please insert the filament"},
              "error_code": "QDC_200_001_005_001", "error_type": 1, "weight": 5, "popup_stlye": None,
              "prossess_msg_translation": {"en_US": "Please insert the filament into the feeding port."}},
    },
    "QDC_300_002_005_005": {
        "0": {"message": "BOX 1 heating timeout", "message_translation": {"en_US": "BOX 1 heating timeout"},
              "error_code": "QDC_300_002_005_005", "error_type": 1, "weight": 5, "popup_stlye": None,
              "prossess_msg_translation": {"en_US": "BOX 1 experienced a heating timeout during heating and has "
                                                    "automatically turned off the heating. Please check if the lid is "
                                                    "closed."}},
    },
}
EVENT = "ui_assistant_message_update"


class ErrorList(AgentCase):
    def setUp(self) -> None:
        super().setUp()
        for code, files in QIDI_DEFINITIONS.items():
            for number, definition in files.items():
                self.printer.write(f"{DEFINITIONS}/{code}/{number}.json", json.dumps(definition, ensure_ascii=False))
        self.started = None

    def start(self, **kwargs):
        self.started = time.time()
        return super().start(**kwargs)

    def events(self, count: int) -> list[tuple[str, dict]]:
        """The first `count` events sent, as (add or remove, entry)."""
        sent = self.moonraker.wait_for("printer.connection.send_event_to_all", count)
        self.assertTrue(all(params["event"] == EVENT for params in sent), sent)
        return [(params["data"]["event"], params["data"]["results"]) for params in sent[:count]]

    def listed(self) -> list[dict]:
        answer = self.result("get_all_error_list")
        self.assertEqual(answer["event"], "GetAll")
        return answer["results"]

    def assert_timestamp(self, entry: dict, since: float) -> None:
        self.assertGreaterEqual(entry["timestamp"], int(since * 1000))
        self.assertLessEqual(entry["timestamp"], int(time.time() * 1000))

    def test_a_klipper_warning_is_listed_in_the_apps_shape_and_sent_once(self) -> None:
        self.start()
        self.assertEqual(self.listed(), [])
        before = time.time()
        self.moonraker.notify("notify_gcode_response", ["// Box heating", "!! Must home axis first: 154.300 183.800"])

        [(event, added)] = self.events(1)
        self.assertEqual(event, "add")
        self.assertEqual(list(added), ["error_code", "error_message", "error_popup", "error_type", "error_weight",
                                       "prossess_message", "timestamp"])
        self.assertEqual({**added, "timestamp": 0}, {
            "error_code": "QDC_100_005_000_001",
            "error_message": "!! Must home axis first: 154.300 183.800",
            "error_popup": True,
            "error_type": 0,
            "error_weight": 0,
            "prossess_message": "!! Must home axis first: 154.300 183.800",
            "timestamp": 0,
        })
        self.assert_timestamp(added, before)
        _, raw = self.request("get_all_error_list")
        self.assertIn(b'"result":{"event":"GetAll","results":[{"error_code":"QDC_100_005_000_001",'
                      b'"error_message":"!! Must home axis first: 154.300 183.800","error_popup":true,'
                      b'"error_type":0,"error_weight":0,"prossess_message":', raw)

        # A repeat refreshes the entry's text and time without sending anything.
        time.sleep(0.01)
        again = time.time()
        self.moonraker.notify("notify_gcode_response", ["!! Code:QDE_004_006; Message:Extruder loading failure."])
        [entry] = self.listed()
        self.assertEqual((entry["error_message"], entry["prossess_message"]),
                         ("Extruder loading failure.", "The filament failed to enter the extruder."))
        self.assert_timestamp(entry, again)
        # The next event is the next change, so the repeat sent none.
        self.moonraker.status_update({"webhooks": {"state": "error", "state_message": "Option 'x' is not valid"}})
        self.assertEqual([(event, entry["error_code"]) for event, entry in self.events(2)],
                         [("add", "QDC_100_005_000_001"), ("add", "QDC_100_005_015_001")])

    def test_a_klipper_error_is_added_on_shutdown_and_removed_when_klipper_is_ready(self) -> None:
        self.start()
        self.moonraker.status_update({"webhooks": {"state": "startup", "state_message": "Printer is not ready"}})
        self.moonraker.status_update({"webhooks": {
            "state": "shutdown", "state_message": "Lost communication with MCU 'mcu'\nOnce the underlying issue..."}})
        [(event, added)] = self.events(1)
        self.assertEqual(event, "add")
        self.assertEqual(added["error_code"], "QDC_100_005_015_001")
        self.assertEqual(added["error_message"], "Communication with MCU lost")
        self.assertEqual(added["prossess_message"], "Please click \"Restart Firmware\" and then retry printing.")
        self.assertEqual((added["error_type"], added["error_weight"], added["error_popup"]), (3, 15, False))

        self.moonraker.status_update({"webhooks": {"state": "ready", "state_message": "Printer is ready"}})
        self.assertEqual(self.events(2)[1], ("remove", added))
        self.assertEqual(self.listed(), [])

    def test_klippers_state_is_read_as_the_agent_connects(self) -> None:
        # Klipper that stopped before the agent connected: Moonraker's printer.info has its state, unmatched text kept.
        self.klippy_state, self.klippy_message = "error", "Option 'x' is not valid"
        self.start()
        [(event, entry)] = self.events(1)
        self.assertEqual((event, entry["error_code"], entry["error_message"], entry["prossess_message"]),
                         ("add", "QDC_100_005_015_001", "Option 'x' is not valid", "Option 'x' is not valid"))

    def test_box_and_print_conditions_are_listed_while_they_hold(self) -> None:
        warning = ("BOX 1 experienced a heating timeout during heating and has automatically turned off the heating. "
                   "Please check if the lid is closed.")
        self.start()
        self.moonraker.status_update({
            # Not defined on this printer, so skipped.
            "print_stats_manager": {"sub_status": "ext_filament_exhausted"},
        })
        self.moonraker.status_update({
            "print_stats_manager": {"sub_status": "box_filament_exhausted"},
            "multi_color_controller": {"task": {"current_step": "EXT_BITE", "is_paused": True},
                                       "box_warning_info": [warning]},
        })
        self.assertEqual([(event, entry["error_code"]) for event, entry in self.events(3)], [
            ("add", "QDC_300_001_010_001"), ("add", "QDC_200_001_005_001"), ("add", "QDC_300_002_005_005")])
        self.assertEqual([entry["error_message"] for entry in self.listed()],
                         ["Box material exhausted.", "Please insert the filament", "BOX 1 heating timeout"])

        self.moonraker.status_update({
            "print_stats_manager": {"sub_status": ""},
            "multi_color_controller": {"task": {"current_step": "EXT_BITE", "is_paused": False},
                                       "box_warning_info": [warning + " "]},
        })
        self.assertEqual([(event, entry["error_code"]) for event, entry in self.events(6)[3:]], [
            ("remove", "QDC_300_001_010_001"), ("remove", "QDC_200_001_005_001"), ("remove", "QDC_300_002_005_005")])
        self.assertEqual(self.listed(), [])

    def test_a_box_step_pause_sent_without_its_step_is_listed(self) -> None:
        # QIDI's Klipper sends only the task fields that changed, so the pause comes without current_step.
        self.start()
        self.moonraker.status_update({"multi_color_controller": {"task": {"current_step": "EXT_BITE", "is_paused": False}}})
        self.moonraker.status_update({"multi_color_controller": {"task": {"is_paused": True}}})
        self.assertEqual([(event, entry["error_code"]) for event, entry in self.events(1)],
                         [("add", "QDC_200_001_005_001")])
        self.moonraker.status_update({"multi_color_controller": {"task": {"is_paused": False}}})
        self.assertEqual([(event, entry["error_code"]) for event, entry in self.events(2)[1:]],
                         [("remove", "QDC_200_001_005_001")])

    def test_new_board_firmware_in_qidis_manifest_is_listed(self) -> None:
        self.printer.write(MANIFEST, manifest(mcu="V1.1.5", thr="V1.0.9"))
        self.status.update({"mcu": {"mcu_version": "V1.1.5-20261020"}, "mcu THR": {"mcu_version": "V1.0.8-20260101"}})
        self.start()
        [(event, entry)] = self.events(1)
        self.assertEqual((event, entry["error_code"], entry["error_message"], entry["error_weight"]),
                         ("add", "QDC_100_005_005_001", "New firmware available", 5))
        self.moonraker.status_update({"mcu THR": {"mcu_version": "V1.0.9-20261120"}})
        self.assertEqual(self.events(2)[1][0], "remove")


for_each_implementation("qidi-agent", globals(), ErrorList)
