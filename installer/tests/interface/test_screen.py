"""`vo-services screen`, the VO screen (openspec/changes/add-vo-screen). These run it against a printer whose
framebuffer and backlight are files: `/dev/fb0` takes the pixels it draws, and the files beside it answer its ioctls
(harness.py). Moonraker is the fake on its socket, with a printer that is ready and idle."""
from __future__ import annotations

import struct
import time

from installer.tests.interface.harness import WAIT, FakeMoonraker, Printer, RpcFailure, Service, \
    for_each_implementation

FRAMEBUFFER = "/dev/fb0"
BACKLIGHT = "/sys/class/backlight/backlight"
FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
UNSUPPORTED_PANEL = 78
# VO UI's dark page color, #0b0f15, as a BGRX pixel.
PAGE = bytes((0x15, 0x0F, 0x0B, 0))
OBJECTS = ["webhooks", "print_stats", "virtual_sdcard", "display_status", "idle_timeout", "toolhead", "extruder",
           "heater_bed", "fan", "motion_report", "gcode_move"]
STATUS = {
    "webhooks": {"state": "ready", "state_message": "Printer is ready"},
    "print_stats": {"state": "standby", "filename": "", "print_duration": 0.0, "filament_used": 0.0,
                    "info": {"current_layer": None, "total_layer": None}},
    "idle_timeout": {"state": "Idle"},
    "extruder": {"temperature": 41.2, "target": 0.0, "power": 0.0},
    "heater_bed": {"temperature": 30.5, "target": 0.0, "power": 0.0},
    "toolhead": {"homed_axes": "", "position": [0, 0, 0, 0]},
}


def framebuffer(printer: Printer, width: int, height: int) -> int:
    """A 32-bit BGRX framebuffer file of `width` by `height`; returns its row stride."""
    stride = width * 4
    path = printer.path(FRAMEBUFFER)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(stride * height))
    var = [width, height, width, height, 0, 0, 32, 0, 16, 8, 0, 8, 8, 0, 0, 8, 0]
    printer.path(f"{FRAMEBUFFER}.ioctl-{FBIOGET_VSCREENINFO:08x}").write_bytes(struct.pack("17I", *var) + bytes(92))
    fix = bytearray(80)
    fix[48:52] = struct.pack("<I", stride)
    printer.path(f"{FRAMEBUFFER}.ioctl-{FBIOGET_FSCREENINFO:08x}").write_bytes(bytes(fix))
    return stride


def stored_screen(params):
    if (params or {}).get("key") == "vo_screen":
        return {"namespace": "valve_oil_ui", "key": "vo_screen", "value": {"brightness": 60}}
    raise RpcFailure(-32601, "Key not found")


class ScreenTests:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.printer.write(f"{BACKLIGHT}/max_brightness", "255\n")
        self.printer.write(f"{BACKLIGHT}/brightness", "0\n")
        self.moonraker = FakeMoonraker(self.printer, http=False, methods={
            "server.info": {"klippy_state": "ready", "components": []},
            "server.files.roots": [],
            "server.database.get_item": stored_screen,
            "printer.objects.list": {"objects": OBJECTS},
            "printer.objects.subscribe": {"eventtime": 1.0, "status": STATUS},
        })
        self.addCleanup(self.moonraker.close)

    def start(self) -> Service:
        service = Service(self.implementation, self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        return service

    def test_draws_on_the_panel_and_sets_the_stored_brightness(self) -> None:
        stride = framebuffer(self.printer, 800, 480)
        service = self.start()
        self.assertTrue(service.wait_ready(), service.output)
        self.moonraker.wait_for("printer.objects.subscribe")
        subscribe = self.moonraker.called("printer.objects.subscribe")[0]
        self.assertIn("print_stats", subscribe["objects"])
        deadline = time.monotonic() + WAIT
        while self.printer.read(f"{BACKLIGHT}/brightness").strip() != "153" and time.monotonic() < deadline:
            time.sleep(0.05)
        # 60 % of 255, as VO UI stored it.
        self.assertEqual(self.printer.read(f"{BACKLIGHT}/brightness").strip(), "153")
        pixels = self.printer.path(FRAMEBUFFER).read_bytes()
        page = sum(1 for at in range(0, stride * 480, 4) if pixels[at:at + 4] == PAGE)
        self.assertGreater(page, 800 * 480 // 10, "the page color covers little of the screen")
        self.assertEqual(service.stop(), -15)

    def test_a_panel_it_cant_draw_on_goes_back_to_qidis_app(self) -> None:
        framebuffer(self.printer, 1024, 600)
        service = self.start()
        # It exits without READY=1, so systemd doesn't restart it and QIDI's app takes the screen.
        self.assertFalse(service.wait_ready())
        self.assertEqual(service.stop(), UNSUPPORTED_PANEL, service.output)
        self.assertEqual(self.printer.read(f"{BACKLIGHT}/brightness").strip(), "0")


for_each_implementation("screen", globals(), ScreenTests)
