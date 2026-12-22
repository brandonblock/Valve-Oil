"""A printer for vo-qidi-agent's interface tests: QIDI's firmware manifest, the CPU serial number, printer_data, and a
fake Moonraker socket that answers the calls the agent makes as QIDI's Moonraker does, from state a test changes."""
from __future__ import annotations

import json

from installer.tests.interface.harness import WAIT, FakeMoonraker, Printer, RpcFailure, Service

SERIAL = "ABC0123456789DEF"
MANIFEST = "/home/qidi/update/firmware_manifest.json"
PRINTER_DATA = "/home/qidi/printer_data"
DEFINITIONS = "/home/qidi/QIDI_Client/resource/qidi_client_error"
BY_ID = "/dev/serial/by-id"
# QIDI's SOC files for each printer, whose names give the app's agent name up to "_SOC_".
SOC_FILES = {
    "QD_MAX4": "QD_MAX4_SOC_01.01.07.02_20261123_Release_NA",
    "QD_PLUS5": "QD_PLUS5_SOC_01.01.02.02_20261123_Release_NA",
    "S5": "S5_SOC_01.01.02.01_20261016_Release_NA",
}
CPUINFO = f"""processor\t: 0
BogoMIPS\t: 48.00
Features\t: fp asimd evtstrm aes pmull sha1 sha2 crc32 cpuid
CPU implementer\t: 0x41

Hardware\t: Rockchip
Serial\t\t: {SERIAL.lower()}
"""
# Every object the agent follows, with the fields it asks for.
SUBSCRIBED = {
    "print_stats": ["info", "state"],
    "virtual_sdcard": ["file_position", "plate_index"],
    "gcode_move": ["absolute_coordinates", "absolute_extrude", "base_position", "extrude_factor", "gcode_position",
                   "homing_position", "speed_2", "speed_factor_2"],
    "extruder": ["target"],
    "heater_bed": ["target"],
    "heater_generic chamber": ["target"],
    "fan_generic cooling_fan": ["speed"],
    "fan_generic chamber_circulation_fan": ["speed"],
    "fan_generic auxiliary_cooling_fan": ["speed"],
    "exclude_object": ["excluded_objects", "objects"],
    "toolhead": ["position"],
    "webhooks": ["state", "state_message"],
    "save_variables": ["variables"],
    "print_stats_manager": ["sub_status"],
    "multi_color_controller": ["box_warning_info", "task"],
    "mcu": ["mcu_version"],
    "mcu THR": ["mcu_version"],
}


def manifest(name: str = "QD_MAX4", *, version: str = "01.01.07.02", mcu: str = "V1.1.5", thr: str = "V1.0.9") -> str:
    return json.dumps({"SOC": {"file": SOC_FILES.get(name, name), "version": version},
                       "MCU": {"version": mcu}, "THR": {"version": thr}})


class AgentCase:
    """A test mixin: a printer, the agent run on it, and Moonraker's side, which the test drives."""

    implementation = None
    time_scale: float | None = None

    def setUp(self) -> None:
        self.printer = Printer(time_scale=self.time_scale)
        self.addCleanup(self.printer.remove)
        self.printer.write(MANIFEST, manifest())
        self.printer.write("/proc/cpuinfo", CPUINFO)
        self.printer.write("/proc/mounts", "/dev/root / ext4 rw,relatime 0 0\n")
        for folder in ("gcodes", ".cache", "config"):
            self.printer.path(f"{PRINTER_DATA}/{folder}").mkdir(parents=True)
        self.printer.path(BY_ID).mkdir(parents=True)
        # What Moonraker answers, which a test changes as the printer would.
        self.klippy_state = "ready"
        self.klippy_message = "Printer is ready"
        self.status: dict = {"print_stats": {"state": "standby", "info": {"current_layer": 0}},
                             "webhooks": {"state": "ready", "state_message": "Printer is ready"},
                             "save_variables": {"variables": {"box_count": 0}}}
        self.config: dict = {}
        # Moonraker's job history, newest first.
        self.jobs: list[dict] = []
        self.timelapse: dict | None = None
        self.moonraker: FakeMoonraker | None = None

    # ---- Moonraker's answers ----

    def server_info(self, params) -> dict:
        return {"klippy_state": self.klippy_state, "klippy_connected": True, "moonraker_version": "v0.9.3"}

    def printer_info(self, params) -> dict:
        return {"state": self.klippy_state, "state_message": self.klippy_message, "hostname": "qidi"}

    def subscribe(self, params) -> dict:
        return {"eventtime": 1.0, "status": json.loads(json.dumps(self.status))}

    def config_select(self, params) -> dict:
        key = f"{params['section']}.{params['key']}"
        return {"status": "success", "result": {key: self.config.get(key, params.get("default"))}}

    def history_list(self, params) -> dict:
        return {"count": len(self.jobs), "jobs": self.jobs[:params.get("limit", 50)]}

    def timelapse_settings(self, params) -> dict:
        if self.timelapse is None:
            raise RpcFailure(-32601, "Method not found: machine.timelapse.get_settings")
        return self.timelapse

    def methods(self) -> dict:
        return {
            "server.connection.identify": {"connection_id": 1},
            "server.info": self.server_info,
            "printer.info": self.printer_info,
            "printer.objects.subscribe": self.subscribe,
            "server.database.config.select": self.config_select,
            "server.database.config.update_batch": {"status": "success"},
            "printer.gcode.script": "ok",
            "printer.connection.send_event_to_all": "ok",
            "printer.print.power_off_print": "ok",
            "server.history.list": self.history_list,
            "server.history.update.one_job_id": {"status": "success"},
            "machine.timelapse.get_settings": self.timelapse_settings,
        }

    # ---- The agent ----

    def start(self, *, connected: bool = True) -> Service:
        """Start the agent, and wait until it has connected and subscribed when `connected`."""
        if self.moonraker is None:
            self.moonraker = FakeMoonraker(self.printer, methods=self.methods(), http=False)
            self.addCleanup(self.moonraker.close)
        # Counted before the agent starts, which can connect before the count is taken.
        asked = len(self.moonraker.called("machine.timelapse.get_settings"))
        service = Service(self.implementation, self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        if connected:
            # The agent asks for the timelapse settings last of all as it connects, once Klipper's status is in.
            self.moonraker.wait_for("machine.timelapse.get_settings", asked + 1)
        return service

    def gcode(self) -> list[str]:
        return [params["script"] for params in self.moonraker.called("printer.gcode.script")]

    def request(self, method: str, params=None) -> tuple[dict, bytes]:
        return self.moonraker.request(method, params, timeout=WAIT)

    def result(self, method: str, params=None):
        answer, _ = self.request(method, params)
        self.assertNotIn("error", answer, f"{method}: {answer}")
        return answer["result"]
