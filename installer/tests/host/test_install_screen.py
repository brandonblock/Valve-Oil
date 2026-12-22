from __future__ import annotations

import fcntl
import hashlib
import contextlib
import io
import os
import random
import runpy
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import (install_screen, progress, qr_code, safety, system_optimizations, touch_ui, touchscreen,
                               update_screen)
from installer.runtime.auto_update import SYSTEM_ROOT_ENV
from installer.runtime.progress_screen import ProgressScreen
from installer.runtime.reporter import create_reporter
from installer.tests.helpers import REPO_ROOT, fake_vo_screen, moonraker_urlopen, temp_path, touchscreen_may_start

TOUCHSCREEN = touchscreen.QIDI_APP
XRGB = ((16, 8), (8, 8), (0, 8))


def shrink_by_pixel(rgb: bytes, width: int, height: int) -> bytes:
    """update_screen.shrink, one output pixel at a time: the rounded average of the source area each one covers."""
    def overlaps(out, size):
        """(source pixel, ninths of it inside output pixel `out`) for each source pixel the output pixel covers."""
        pairs = [(source, min(16 * out + 16, 9 * source + 9) - max(16 * out, 9 * source))
                 for source in range(out * 16 // 9, min(size, out * 16 // 9 + 3))]
        return [(source, weight) for source, weight in pairs if weight > 0]

    shrunk = bytearray()
    for y in range(height * 9 // 16):
        rows = overlaps(y, height)
        for x in range(width * 9 // 16):
            columns = overlaps(x, width)
            for channel in range(3):
                total = sum(wy * wx * rgb[(sy * width + sx) * 3 + channel] for sy, wy in rows for sx, wx in columns)
                shrunk.append((total + 128) >> 8)
    return bytes(shrunk)


def q2_picture(rgb: bytes) -> bytes:
    """What the Q2's 480x272 screen shows of the 800x480 picture `rgb`, as RGB: shrunk to 450x270 at (15, 1), with
    margins of the picture's top-left colour."""
    shrunk = update_screen.shrink(rgb, 800, 480)
    screen = bytearray(rgb[:3] * (480 * 272))
    for row in range(270):
        screen[((1 + row) * 480 + 15) * 3:((1 + row) * 480 + 465) * 3] = shrunk[row * 450 * 3:(row + 1) * 450 * 3]
    return bytes(screen)


def xrgb(data: bytes) -> bytes:
    """A 32-bit XRGB framebuffer's pixels as RGB."""
    rgb = bytearray(len(data) // 4 * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = data[2::4], data[1::4], data[0::4]
    return bytes(rgb)


class Host:
    """systemctl, systemd-run, and sudo on a printer whose touchscreen app runs: QIDI's, or under a system root with the
    VO screen installed (helpers.fake_vo_screen), the app its start checks allow."""

    def __init__(self, root=None, running=TOUCHSCREEN):
        self.root = root
        self.services = {running: "active"}
        self.commands: list[list[str]] = []
        self.screens: list[object] = []

    def run(self, command, **kwargs):
        if command[:3] == ["sudo", "-S", "-p"]:
            command = command[4:]
        self.commands.append(command)
        out = ""
        if command[:2] == ["systemctl", "is-active"]:
            out = self.services.get(command[2], "inactive") + "\n"
        elif command[:2] == ["systemctl", "show"]:
            out = f"ActiveState={self.services.get(command[2], 'inactive')}\n"
        elif command[:1] == ["systemctl"] and command[1] in ("start", "stop", "restart"):
            unit = command[2]
            starts = (unit == TOUCHSCREEN) if self.root is None else touchscreen_may_start(self.root, unit)
            if command[1] == "stop" or ((self.services.get(unit) != "active" or command[1] == "restart")
                                        and not starts):
                self.services[unit] = "inactive"
            else:
                self.services[unit] = "active"
        return subprocess.CompletedProcess(command, 0, out, "")

    def draw(self, screen, **kwargs):
        self.screens.append(screen)
        return True

    def running(self):
        return sorted(unit for unit in touchscreen.UNITS if self.services.get(unit) == "active")

    def touchscreen_commands(self):
        return [command[:2] for command in self.commands if command[:1] == ["systemctl"]
                and any(unit in command for unit in touchscreen.UNITS) and command[1] not in ("is-active", "show")]


class InstallScreenTests(unittest.TestCase):
    def setUp(self):
        root = temp_path("install-screen")
        (root / "boot_id").write_text("this-boot\n")
        self.paths = SimpleNamespace(printer_data_root=root, moonraker_url="http://moonraker.invalid",
                                     recovery_sentinel_path=root / ".vo_recovery_required", restart_marker_path=root / "none",
                                     boot_id_path=root / "boot_id")
        self.host = Host()
        self.output = io.StringIO()

    def hold(self, *, state="standby", environ=None, stopped_marker=None):
        return install_screen.held(paths=self.paths, reporter=create_reporter(stream=self.output, prefer_plain=True),
                                   environ=environ or {}, run=self.host.run, urlopen=moonraker_urlopen(state),
                                   draw=self.host.draw, stopped_marker=stopped_marker)

    def test_the_install_shows_its_screen_and_starts_the_touchscreen_once_when_it_ends(self):
        with self.hold():
            self.assertTrue(install_screen.touchscreen_held())
            self.assertEqual(self.host.services[TOUCHSCREEN], "inactive")
            self.assertEqual(self.host.screens, [update_screen.INSTALLING])
            # A watcher is armed before the app stops, so a closed session or a killed installer can't strand it.
            watcher = next(command for command in self.host.commands if command[0] == "systemd-run")
            self.assertLess(self.host.commands.index(watcher),
                            self.host.commands.index(["systemctl", "stop", TOUCHSCREEN]))
            # systemd writes the description into the transient unit file unescaped, so a daemon-reload during the
            # install only reads the file cleanly when it's one line; without one, systemd-run uses the script.
            descriptions = [arg for arg in watcher if arg.startswith("--description=")]
            self.assertEqual(len(descriptions), 1)
            self.assertNotIn("\n", descriptions[0])
            # The boot animation honors the marker only in the boot it was written in (#604).
            self.assertEqual((self.paths.printer_data_root / install_screen.MARKER).read_text(),
                             f"{os.getpid()}\nthis-boot\n")
            # A restart an install step asks for waits for the install's end.
            restarts = system_optimizations._ServiceRestarts(paths=self.paths, root=Path("/"), sudo_password="x",
                                                             run=self.host.run, urlopen=moonraker_urlopen())
            restarts.request(TOUCHSCREEN, required=True)
            restarts.flush()
        self.assertFalse(install_screen.touchscreen_held())
        self.assertEqual(self.host.touchscreen_commands(), [["systemctl", "stop"], ["systemctl", "start"]])
        self.assertFalse((self.paths.printer_data_root / install_screen.MARKER).exists())

    def test_a_marker_an_install_left_in_an_earlier_boot_goes_even_when_the_app_isnt_taken(self):
        # An install a restart stopped left its marker; the app didn't start in this boot, so the hold leaves it be.
        (self.paths.printer_data_root / install_screen.MARKER).write_text("4242\nearlier-boot\n")
        self.host.services[TOUCHSCREEN] = "inactive"
        with self.hold():
            pass
        self.assertFalse((self.paths.printer_data_root / install_screen.MARKER).exists())

    def test_an_install_that_fails_still_gives_the_touchscreen_back(self):
        with self.assertRaises(RuntimeError), self.hold():
            raise RuntimeError("the install failed")
        self.assertEqual(self.host.services[TOUCHSCREEN], "active")

    def test_a_board_left_needing_recovery_keeps_the_touchscreen_stopped(self):
        with self.hold():
            (self.paths.printer_data_root / safety.MAINBOARD_RECOVERY_MARKER).write_text("{}")
        self.assertEqual(self.host.services[TOUCHSCREEN], "inactive")
        self.assertEqual(self.host.screens[-1], update_screen.INSTALL_STOPPED)
        self.assertFalse((self.paths.printer_data_root / install_screen.MARKER).exists())

    def test_a_firmware_update_the_install_starts_takes_the_touchscreen_over(self):
        marker = self.paths.printer_data_root / install_screen.MARKER
        # The update stops the app and shows its screen; it starts the app when it ends, and the install doesn't.
        with self.hold():
            install_screen.hand_over(self.paths)
            self.assertFalse(install_screen.touchscreen_held())
        self.assertEqual(self.host.touchscreen_commands(), [["systemctl", "stop"]])
        self.assertFalse(marker.exists())
        # An update that ends without changing anything starts the app again; the install, carrying on for the
        # current firmware, takes it and shows its screen again.
        self.host = Host()
        with self.hold() as hold:
            install_screen.hand_over(self.paths)
            self.host.services[TOUCHSCREEN] = "active"
            hold.retake()
            self.assertTrue(install_screen.touchscreen_held())
            self.assertEqual(self.host.screens, [update_screen.INSTALLING, update_screen.INSTALLING])
        self.assertEqual(self.host.touchscreen_commands(),
                         [["systemctl", "stop"], ["systemctl", "stop"], ["systemctl", "start"]])

    def test_an_app_the_usb_launcher_stopped_is_taken_over_and_started_when_the_install_ends(self):
        stopped = self.paths.printer_data_root / "touchscreen-stopped"
        for launcher_stopped_it in (True, False):
            with self.subTest(launcher_stopped_it=launcher_stopped_it):
                self.host = Host()
                self.host.services[TOUCHSCREEN] = "inactive"
                if launcher_stopped_it:
                    stopped.write_text("launch.sh\n")
                with self.hold(stopped_marker=stopped):
                    # The launcher's cleanup must not start the app under the install once the hold has it.
                    self.assertEqual(install_screen.touchscreen_held(), launcher_stopped_it)
                    self.assertFalse(stopped.exists())
                # An app stopped by anyone else is left as it is.
                self.assertEqual(self.host.touchscreen_commands(),
                                 [["systemctl", "start"]] if launcher_stopped_it else [])

    def test_nothing_is_stopped_while_printing_or_inside_a_firmware_update(self):
        for state, environ in (("printing", {}), ("standby", {safety.FIRMWARE_UPDATE_RUN_ENV: "update-id"})):
            with self.subTest(state=state, environ=environ):
                self.host = Host()
                with self.hold(state=state, environ=environ):
                    pass
                self.assertEqual(self.host.touchscreen_commands(), [])
                self.assertEqual(self.host.screens, [])

    def test_the_bundled_images_are_ones_the_printer_can_show(self):
        for image in (update_screen.INSTALLING_IMAGE, update_screen.UPDATING_IMAGE):
            with self.subTest(image=image.name):
                rows = update_screen.decode_png(image.read_bytes())
                self.assertEqual((len(rows[0]) // 3, len(rows)), update_screen.IMAGE_SIZE)

    def test_the_messages_are_drawn_on_every_panel_and_nothing_on_a_screen_of_another_size(self):
        for width, height in ((800, 480), (480, 800), (480, 272), (272, 480), (1024, 600)):
            with self.subTest(size=(width, height)):
                framebuffer = temp_path("update-screen") / "fb0"
                framebuffer.write_bytes(bytes(width * height * 4))
                geometry = update_screen.Geometry(width, height, 4, XRGB, width * 4, 0)
                reporter = create_reporter(stream=io.StringIO(), prefer_plain=True)
                with mock.patch.object(update_screen, "geometry", return_value=geometry):
                    drawn = [update_screen.draw(screen, device=str(framebuffer), reporter=reporter)
                             for screen in (update_screen.INSTALLING, update_screen.INSTALL_STOPPED)]
                if (width, height) in ((800, 480), (480, 800), (480, 272)):
                    self.assertEqual(drawn, [True, True])
                    self.assertNotEqual(framebuffer.read_bytes(), bytes(width * height * 4))
                    continue
                self.assertEqual(drawn, [False, False])
                self.assertEqual(framebuffer.read_bytes(), bytes(width * height * 4))

    def test_on_the_q2_panel_a_message_is_shrunk_into_place_and_its_margins_filled(self):
        framebuffer = temp_path("update-screen") / "fb0"
        framebuffer.write_bytes(b"\x5a" * (480 * 272 * 4))
        reporter = create_reporter(stream=io.StringIO(), prefer_plain=True)
        with mock.patch.object(update_screen, "geometry", return_value=touch_ui.Q2):
            self.assertTrue(update_screen.draw(update_screen.INSTALLING, device=str(framebuffer), reporter=reporter))
            image = b"".join(update_screen.decode_png(update_screen.INSTALLING_IMAGE.read_bytes()))
            self.assertEqual(len(framebuffer.read_bytes()), 480 * 272 * 4)
            self.assertEqual(xrgb(framebuffer.read_bytes()), q2_picture(image))
            # The text drawn over it, as when an image can't be shown, fills the margins with its own background.
            self.assertTrue(update_screen.draw(update_screen.INSTALL_STOPPED, device=str(framebuffer),
                                               reporter=reporter))
        shown = xrgb(framebuffer.read_bytes())
        background = bytes(update_screen.BACKGROUND)
        for x, y in ((0, 0), (14, 100), (465, 100), (479, 271), (200, 0), (200, 271)):
            self.assertEqual(shown[(y * 480 + x) * 3:(y * 480 + x) * 3 + 3], background, (x, y))
        self.assertNotEqual(shown, background * (480 * 272))

    def test_shrinking_averages_each_pixels_area_and_a_block_aligned_part_shrinks_as_in_the_whole(self):
        rng = random.Random(7)
        for width, height in ((16, 16), (48, 32), (160, 96)):
            picture = bytes(rng.randrange(256) for _ in range(width * height * 3))
            with self.subTest(size=(width, height)):
                self.assertEqual(update_screen.shrink(picture, width, height), shrink_by_pixel(picture, width, height))
        for value in (0x00, 0xFF):
            self.assertEqual(update_screen.shrink(bytes([value]) * (800 * 480 * 3), 800, 480),
                             bytes([value]) * (450 * 270 * 3))
        whole = bytes(rng.randrange(256) for _ in range(800 * 480 * 3))
        shrunk = update_screen.shrink(whole, 800, 480)
        for left, top, right, bottom in ((0, 0, 800, 16), (32, 48, 160, 128), (784, 464, 800, 480)):
            part = b"".join(whole[(y * 800 + left) * 3:(y * 800 + right) * 3] for y in range(top, bottom))
            width = (right - left) * 9 // 16
            expected = b"".join(shrunk[(y * 450 + left * 9 // 16) * 3:(y * 450 + left * 9 // 16 + width) * 3]
                                for y in range(top * 9 // 16, bottom * 9 // 16))
            self.assertEqual(update_screen.shrink(part, right - left, bottom - top), expected, (left, top))
        with self.assertRaises(ValueError):
            update_screen.shrink(bytes(20 * 16 * 3), 20, 16)

    def test_the_screens_are_drawn_on_480x272_only_in_a_pixel_format_they_can_draw(self):
        def geometry(width=480, height=272, pixel_bytes=4, channels=XRGB, stride=None):
            return update_screen.Geometry(width, height, pixel_bytes, channels, stride or width * pixel_bytes, 0)

        rgb565 = ((11, 5), (5, 6), (0, 5))
        cases = {"800x480": (geometry(800, 480), True), "480x800": (geometry(480, 800), True),
                 "480x272": (geometry(), True), "480x272 RGB565": (geometry(pixel_bytes=2, channels=rgb565), True),
                 "480x272 24-bit, padded rows": (geometry(pixel_bytes=3, stride=1536), True),
                 "272x480": (geometry(272, 480), False), "1024x600": (geometry(1024, 600), False),
                 "480x272 8-bit": (geometry(pixel_bytes=1, channels=((5, 3), (2, 3), (0, 2))), False),
                 "480x272 channel outside the pixel": (geometry(pixel_bytes=2, channels=((16, 8), (8, 8), (0, 8))),
                                                       False),
                 "480x272 rows too short": (geometry(stride=480 * 3), False)}
        for case, (screen, supported) in cases.items():
            with self.subTest(case):
                self.assertEqual(update_screen.supported(screen), supported)
                self.assertEqual(update_screen.native(screen), screen.upright == (800, 480))

        # The launcher's reader exits 3 for a screen they can't be drawn on, a 480x272 one of another format included.
        framebuffer = temp_path("update-screen") / "fb0"
        framebuffer.write_bytes(b"")
        for (width, height), bits, code in (((480, 272), 32, 0), ((480, 272), 16, 0), ((480, 272), 8, 3),
                                            ((272, 480), 32, 3), ((800, 480), 32, 0)):
            with self.subTest(size=(width, height), bits=bits):
                def ioctl(fd, request, argument):
                    if request != 0x4600:
                        raise OSError(25, "Inappropriate ioctl for device")
                    info = [0] * 40
                    info[0:4] = width, height, width, height
                    channels = ((11, 5), (5, 6), (0, 5)) if bits == 16 else ((5, 3), (2, 3), (0, 2)) if bits == 8 \
                        else XRGB
                    info[6], info[8:10], info[11:13], info[14:16] = bits, *channels
                    return struct.pack("40I", *info)

                output = io.StringIO()
                with mock.patch.object(fcntl, "ioctl", ioctl), mock.patch.object(sys, "argv", ["", str(framebuffer)]), \
                        contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exited:
                    runpy.run_path(update_screen.__file__, run_name="__main__")
                self.assertEqual((exited.exception.code, output.getvalue()), (code, f"{width}x{height}\n"))

    def test_a_screen_of_another_size_is_reported_whatever_its_pixel_format(self):
        framebuffer = temp_path("update-screen") / "fb0"
        framebuffer.write_bytes(b"")
        # The boot logo is shrunk to fit a 480x272 screen.
        for (width, height), bits, reason in (((1024, 600), 8, "the touchscreen is 1024x600"),
                                              ((1024, 600), 32, "the touchscreen is 1024x600"),
                                              ((480, 272), 8, None), ((480, 272), 32, None),
                                              ((480, 800), 8, None), ((480, 800), 32, None)):
            with self.subTest(size=(width, height), bits=bits):
                def ioctl(fd, request, argument):
                    if request != 0x4600:
                        raise OSError(25, "Inappropriate ioctl for device")
                    info = [0] * 40
                    info[0:4] = width, height, width, height
                    info[6], info[8:10], info[11:13], info[14:16] = bits, (16, 8), (8, 8), (0, 8)
                    return struct.pack("40I", *info)

                with mock.patch.object(fcntl, "ioctl", ioctl):
                    self.assertEqual(update_screen.unsupported_reason(str(framebuffer)), reason)
        self.assertIsNone(update_screen.unsupported_reason(str(framebuffer.with_name("missing"))))

    def test_an_install_over_ssh_shows_its_still_and_progress_on_the_q2_panel(self):
        framebuffer = temp_path("update-screen") / "fb0"
        framebuffer.write_bytes(bytes(480 * 272 * 4))
        reporter = create_reporter(stream=self.output, prefer_plain=True)
        drawn = []
        open_ui = touch_ui.open

        def draw(screen, **kwargs):
            drawn.append(update_screen.draw(screen, device=str(framebuffer), **kwargs))
            return drawn[-1]

        self.addCleanup(progress.end)
        with mock.patch.object(update_screen, "geometry", return_value=touch_ui.Q2), \
                mock.patch.object(touch_ui, "open", lambda *args, **kwargs: open_ui(*args, device=str(framebuffer),
                                                                                     **kwargs)):
            with install_screen.held(paths=self.paths, reporter=reporter, environ={}, run=self.host.run,
                                     urlopen=moonraker_urlopen("standby"), draw=draw):
                image = b"".join(update_screen.decode_png(update_screen.INSTALLING_IMAGE.read_bytes()))
                self.assertEqual(xrgb(framebuffer.read_bytes()), q2_picture(image))
                progress.begin([progress.CHECK, progress.BACKUP, progress.FINISH], origin=progress.ORIGIN_SSH)
                progress.step(progress.BACKUP)
                self.assertNotEqual(xrgb(framebuffer.read_bytes()), q2_picture(image))
                progress.end()
        self.assertEqual(drawn, [True])
        self.assertEqual(self.host.services[TOUCHSCREEN], "active")

    def test_the_watcher_starts_the_touchscreen_app_after_an_installer_that_did_not(self):
        # systemctl as the printer has it: a start runs the unit's start checks, and only a unit that starts is logged.
        root = temp_path("install-screen-root")
        bin_dir = temp_path("install-screen-bin")
        log = bin_dir / "systemctl.log"
        (bin_dir / "systemctl").write_text(
            f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(REPO_ROOT)!r})\n"
            "from pathlib import Path\nfrom installer.tests.helpers import touchscreen_may_start\n"
            f"unit = sys.argv[-1]\nif sys.argv[1] == 'start' and touchscreen_may_start(Path({str(root)!r}), unit):\n"
            f"    open({str(log)!r}, 'a').write('started ' + unit + '\\n')\n")
        (bin_dir / "systemctl").chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
        marker = self.paths.printer_data_root / install_screen.MARKER
        recovery = self.paths.printer_data_root / safety.BOX_RECOVERY_MARKER
        ended = subprocess.Popen(["true"])
        ended.wait()
        fallback = root / touchscreen.FALLBACK_FILE.lstrip("/")
        cases = (("QIDI's app, no VO screen", False, False, False, "started qidi-client.service\n"),
                 ("the VO screen", True, False, False, "started vo-screen.service\n"),
                 ("the VO screen fallen back", True, True, False, "started vo-screen-fallback.service\n"),
                 ("a board left needing recovery", True, False, True, None))
        for case, vo_screen, fallen_back, recovering, expected in cases:
            with self.subTest(case):
                if vo_screen:
                    fake_vo_screen(root)
                fallback.unlink(missing_ok=True)
                if fallen_back:
                    fallback.parent.mkdir(parents=True, exist_ok=True)
                    fallback.write_text('{"reason": "failed"}\n')
                log.unlink(missing_ok=True)
                marker.write_text("held\n")
                if recovering:
                    recovery.write_text("{}")
                # The fallback record under the system root, where the stand-in's start checks read it.
                script = install_screen.WATCHER_SCRIPT.replace(touchscreen.FALLBACK_FILE, str(fallback))
                subprocess.run(["/bin/sh", "-c", script, "sh", str(ended.pid), str(marker),
                                str(recovery)], env=env, check=True, timeout=30)
                self.assertFalse(marker.exists())
                self.assertEqual(log.read_text() if log.exists() else None, expected)

    def test_the_install_gives_the_touchscreen_to_the_vo_screen(self):
        # Whichever app runs is stopped for the install, and the VO screen starts when it ends: QIDI's app kept by an
        # earlier release gives way to it, and a new install that installed the VO screen starts it.
        for running in (touchscreen.QIDI_APP, touchscreen.VO_SCREEN):
            with self.subTest(running=running):
                root = temp_path("install-screen-root")
                printer_data = fake_vo_screen(root, choice="qidi" if running == touchscreen.QIDI_APP else None)
                self.paths.printer_data_root = printer_data
                self.paths.recovery_sentinel_path = printer_data / ".vo_recovery_required"
                self.host = Host(root, running=running)
                with install_screen.held(paths=self.paths, reporter=create_reporter(stream=self.output, prefer_plain=True),
                                         environ={SYSTEM_ROOT_ENV: str(root)}, run=self.host.run,
                                         urlopen=moonraker_urlopen("standby"), draw=self.host.draw):
                    self.assertEqual(self.host.running(), [])
                    # Fluidd starting QIDI's app meanwhile changes nothing.
                    self.host.run(["systemctl", "start", touchscreen.QIDI_APP])
                    self.assertEqual(self.host.running(), [])
                self.assertEqual(self.host.running(), [touchscreen.VO_SCREEN])


class ProgressScreenTests(unittest.TestCase):
    def test_the_progress_screen_follows_the_run_and_stops_while_another_run_has_the_screen(self):
        ui = touch_ui.FakeUi()
        has_screen = [True]
        screen = ProgressScreen(ui, where="QIDI Max 4", firmware="01.01.07.01", active=lambda: has_screen[0])
        screen.start()
        self.addCleanup(progress.end)
        self.addCleanup(screen.stop)
        progress.begin([progress.CHECK, progress.BACKUP, progress.FINISH], origin=progress.ORIGIN_AUTOMATIC,
                       from_version="26.1.1.1", to_version="26.11.16.1")
        progress.step(progress.BACKUP)
        name, fields = ui.shown[-1]
        self.assertEqual((name, fields["step"], fields["index"]), ("installing", progress.BACKUP, 2))
        self.assertTrue(fields["header_step"].startswith("Step 2 of 3"))
        self.assertIn("automatic update", fields["footer"])
        touch_ui.compose(name, **fields)  # every field is one the screen takes
        # A firmware update the install started has the screen: nothing is drawn over it.
        has_screen[0] = False
        progress.step(progress.FINISH)
        self.assertEqual(len(ui.shown), 1)


class TouchScreenTests(unittest.TestCase):
    """The touchscreen front end on a framebuffer and a touchscreen made of a file and a pipe."""

    def test_the_front_end_does_not_open_on_a_screen_of_another_size(self):
        output = io.StringIO()
        for width, height, pixel_bytes, opens in ((800, 480, 4, True), (480, 800, 4, True), (480, 272, 4, True),
                                                  (272, 480, 4, False), (480, 272, 1, False)):
            with self.subTest(size=(width, height), pixel_bytes=pixel_bytes):
                framebuffer = temp_path("touch-ui-open") / "fb0"
                framebuffer.write_bytes(bytes(width * height * 4))
                geometry = update_screen.Geometry(width, height, pixel_bytes, XRGB, width * 4, 0)
                with mock.patch.object(update_screen, "geometry", return_value=geometry):
                    ui = touch_ui.open(create_reporter(stream=output, prefer_plain=True), device=str(framebuffer),
                                       touch=False)
                self.assertEqual(ui is not None, opens)
                if ui is not None:
                    self.assertEqual((ui.scaled, ui.qr_shown), ((width, height) == (480, 272),
                                                                (width, height) != (480, 272)))
                    ui.close()
        self.assertEqual(output.getvalue().count("272x480"), 1)
        self.assertEqual(output.getvalue().count("480x272"), 1)

    def panel(self, geometry):
        path = temp_path("touch-ui") / "fb0"
        path.write_bytes(bytes(geometry.stride * geometry.height))
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        return touch_ui.Panel(fd, geometry), path

    def touchscreen(self, geometry):
        read, write = os.pipe()
        fcntl.fcntl(read, fcntl.F_SETFL, fcntl.fcntl(read, fcntl.F_GETFL) | os.O_NONBLOCK)
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        touch = touch_ui.Touch.__new__(touch_ui.Touch)
        touch.fd = read
        touch.taps = touch_ui.Taps(touch_ui.TouchAxes(0, geometry.width - 1, 0, geometry.height - 1, geometry.width,
                                                      geometry.height))
        return touch, write

    @staticmethod
    def finger(pipe, down, x=0, y=0):
        """What the Goodix driver reports as a finger touches at framebuffer (x, y), or lifts."""
        event = touch_ui.INPUT_EVENT
        if down:
            events = [(touch_ui.EV_ABS, touch_ui.ABS_MT_TRACKING_ID, 7), (touch_ui.EV_ABS, touch_ui.ABS_MT_POSITION_X, x),
                      (touch_ui.EV_ABS, touch_ui.ABS_MT_POSITION_Y, y), (touch_ui.EV_KEY, touch_ui.BTN_TOUCH, 1),
                      (touch_ui.EV_ABS, touch_ui.ABS_X, x), (touch_ui.EV_ABS, touch_ui.ABS_Y, y)]
        else:
            events = [(touch_ui.EV_ABS, touch_ui.ABS_MT_TRACKING_ID, -1), (touch_ui.EV_KEY, touch_ui.BTN_TOUCH, 0)]
        os.write(pipe, b"".join(event.pack(0, 0, *item) for item in events + [(touch_ui.EV_SYN, 0, 0)]))

    def test_the_q2_panel_shows_the_screen_shrunk_and_writes_only_what_changed(self):
        rgb565 = update_screen.Geometry(480, 272, 2, ((11, 5), (5, 6), (0, 5)), 1024, 2048)
        for geometry in (touch_ui.Q2, rgb565):
            with self.subTest(pixel_bytes=geometry.pixel_bytes):
                panel, framebuffer = self.panel(geometry)
                framebuffer.write_bytes(b"\x5a" * (geometry.start + geometry.stride * geometry.height))
                ui = touch_ui.TouchUi(panel, None)
                screen, fields = touch_ui.EXAMPLES["08-installing"]
                ui.show(screen, **fields)
                if geometry is touch_ui.Q2:
                    self.assertEqual(xrgb(framebuffer.read_bytes()), q2_picture(bytes(ui.current.canvas.pixels)))
                writes = []
                original = panel.write
                panel.write = lambda canvas, *rect: writes.append(rect) or original(canvas, *rect)
                ui.update(header_step="Step 4 of 10 · 1:53")
                self.assertTrue(writes and all(w * h < 4000 for _, _, w, h in writes), writes)
                ui.update(step="Fluidd and Valve Oil UI", index=5)
                expected, expected_path = self.panel(geometry)
                expected_path.write_bytes(b"\x5a" * (geometry.start + geometry.stride * geometry.height))
                expected.write(touch_ui.compose(screen, **{**fields, "header_step": "Step 4 of 10 · 1:53",
                                                          "step": "Fluidd and Valve Oil UI", "index": 5}).canvas,
                               0, 0, 800, 480)
                self.assertEqual(framebuffer.read_bytes(), expected_path.read_bytes())
                # Rows end in padding the panel never writes, and nothing is written before its start.
                data = framebuffer.read_bytes()
                self.assertEqual(data[:geometry.start], b"\x5a" * geometry.start)
                self.assertTrue(all(data[geometry.start + row * geometry.stride + 480 * geometry.pixel_bytes:
                                         geometry.start + (row + 1) * geometry.stride]
                                    == b"\x5a" * (geometry.stride - 480 * geometry.pixel_bytes) for row in range(272)))

    def test_after_a_failed_write_the_q2_panel_is_drawn_whole_with_its_margins(self):
        panel, framebuffer = self.panel(touch_ui.Q2)
        output = io.StringIO()
        ui = touch_ui.TouchUi(panel, None, reporter=create_reporter(stream=output, prefer_plain=True))
        screen, fields = touch_ui.EXAMPLES["02-welcome"]
        ui.show(screen, **fields)
        framebuffer.write_bytes(b"\x5a" * len(framebuffer.read_bytes()))
        # Any failure is one the front end catches.
        with mock.patch.object(update_screen, "shrink", side_effect=MemoryError("no room")):
            self.assertEqual(ui.update(text="Another text"), ())
        self.assertFalse(ui.drawn)
        self.assertIn("ValueError", output.getvalue())
        self.assertTrue(ui.update(text="Another text"))
        self.assertTrue(ui.drawn)
        self.assertEqual(xrgb(framebuffer.read_bytes()), q2_picture(bytes(ui.current.canvas.pixels)))

    def test_taps_on_the_q2_panel_land_on_the_800x480_screen(self):
        # The Q2's touchscreen advertises 0..799 and 0..479, and reports its own 480x272 panel's pixels.
        axes = touch_ui.TouchAxes.advertised((0, 799, 0, 479), touch_ui.Q2)
        self.assertEqual(axes, touch_ui.TouchAxes(0, 479, 0, 271, 480, 272))
        self.assertEqual(axes.to_upright(0, 0), (0, 0))  # the margins clamp to the screen's edges
        self.assertEqual(axes.to_upright(479, 271), (799, 479))
        self.assertEqual(axes.to_upright(15 + 225, 1 + 135), (400, 240))
        self.assertTrue(all(isinstance(value, int) for value in axes.to_upright(100, 100)))
        # Every button is hit where it is drawn.
        for name, (screen, fields) in touch_ui.EXAMPLES.items():
            for button, rectangles in touch_ui.compose(screen, qr=False, **fields).buttons.items():
                x, y, w, h = rectangles[0]
                with self.subTest(example=name, button=button):
                    at = (15 + (x + w // 2) * 9 // 16, 1 + (y + h // 2) * 9 // 16)
                    self.assertEqual(touch_ui.hit({button: rectangles}, *axes.to_upright(*at)), button)
        # Ranges that match the panel, and finer ones, are the controller's own.
        for ranges, geometry in (((0, 799, 0, 479), update_screen.Geometry(800, 480, 4, XRGB, 3200, 0)),
                                 ((0, 479, 0, 799), touch_ui.PORTRAIT), ((0, 4095, 0, 4095), touch_ui.Q2)):
            with self.subTest(ranges=ranges, size=(geometry.width, geometry.height)):
                self.assertEqual(touch_ui.TouchAxes.advertised(ranges, geometry),
                                 touch_ui.TouchAxes(*ranges, geometry.width, geometry.height))

        # The root relay's header is read the same way.
        read, write = os.pipe()
        os.write(write, struct.pack("4i", 0, 799, 0, 479))
        process = SimpleNamespace(stdout=os.fdopen(read, "rb"), kill=lambda: None, wait=lambda timeout=None: 0)
        self.addCleanup(os.close, write)
        touch = touch_ui.Touch.__new__(touch_ui.Touch)
        touch._open_relay(Path("/nonexistent/event0"), touch_ui.Q2, lambda command: process)
        self.addCleanup(touch.close)
        self.assertEqual(touch.taps.axes, touch_ui.TouchAxes(0, 479, 0, 271, 480, 272))

        # A tap through the front end.
        panel, _ = self.panel(touch_ui.Q2)
        touch, pipe = self.touchscreen(touch_ui.Q2)
        ui = touch_ui.TouchUi(panel, touch)
        screen, fields = touch_ui.EXAMPLES["02-welcome"]
        ui.show(screen, **fields)
        x, y, w, h = ui.current.buttons["start"][0]
        self.finger(pipe, True, 15 + (x + w // 2) * 9 // 16, 1 + (y + h // 2) * 9 // 16)
        self.finger(pipe, False)
        self.assertEqual(ui.wait(timeout=1), "start")

    def test_without_qr_codes_the_screens_give_their_text_the_room(self):
        for name, indent in (("10-done", 26), ("15b-board-not-supported", 0)):
            screen, fields = touch_ui.EXAMPLES[name]
            with self.subTest(example=name):
                widths = {}
                for qr in (True, False):
                    with mock.patch.object(touch_ui, "_qr", wraps=touch_ui._qr) as drawn, \
                            mock.patch.object(touch_ui, "_Flow", wraps=touch_ui._Flow) as flows:
                        composed = touch_ui.compose(screen, qr=qr, **fields)
                    self.assertEqual(drawn.called, qr)
                    widths[qr] = min(call.kwargs.get("width", touch_ui.BODY_WIDTH) for call in flows.call_args_list)
                    self.assertEqual(tuple(composed.buttons), touch_ui.buttons_for(screen, fields))
                # The text runs on where the code was.
                self.assertEqual(widths[False], touch_ui.BODY_WIDTH - indent)
                self.assertLess(widths[True], touch_ui.BODY_WIDTH - indent - 100)
        done = touch_ui.compose("done", qr=False, web_url="http://192.168.1.50")
        self.assertEqual(bytes(done.canvas.pixels), bytes(touch_ui.compose(
            "done", qr=False, web_url="http://192.168.1.50",
            lines=["Take out the USB drive. The log is already saved on it.",
                   "The printer restarts by itself. Wait for the home screen.",
                   "Open Valve Oil UI at **http://192.168.1.50**",
                   "Set up your slicer: see **github.com/thelegendtubaguy/valve-oil**"]).canvas.pixels))
        # The Max 4's and the turned panels show the code, and hold exactly the screen composed with it.
        for geometry in (update_screen.Geometry(800, 480, 4, XRGB, 3200, 0), touch_ui.PORTRAIT):
            with self.subTest(size=(geometry.width, geometry.height)):
                panel, framebuffer = self.panel(geometry)
                ui = touch_ui.TouchUi(panel, None)
                screen, fields = touch_ui.EXAMPLES["10-done"]
                ui.show(screen, **fields)
                self.assertTrue(ui.qr_shown)
                canvas = touch_ui.compose(screen, **fields).canvas
                self.assertEqual(ui.current.canvas.pixels, canvas.pixels)
                expected = bytes(canvas.pixels) if not geometry.turned else touch_ui.framebuffer_rgb(canvas)
                self.assertEqual(xrgb(framebuffer.read_bytes()), expected)
        panel, _ = self.panel(touch_ui.Q2)
        ui = touch_ui.TouchUi(panel, None)
        ui.show(screen, **fields)
        self.assertEqual(ui.current.canvas.pixels, touch_ui.compose(screen, qr=False, **fields).canvas.pixels)

    def test_every_screen_composes_with_the_buttons_it_reports(self):
        for name, (screen, fields) in touch_ui.EXAMPLES.items():
            with self.subTest(example=name):
                composed = touch_ui.compose(screen, **fields)
                self.assertEqual(len(composed.canvas.pixels), touch_ui.WIDTH * touch_ui.HEIGHT * 3)
                self.assertEqual(tuple(composed.buttons), touch_ui.buttons_for(screen, fields))
                self.assertEqual(touch_ui.FakeUi().show(screen, **fields), tuple(composed.buttons))
                for x, y, w, h in (rect for rects in composed.buttons.values() for rect in rects):
                    self.assertTrue(0 <= x and 0 <= y and x + w <= touch_ui.WIDTH and y + h <= touch_ui.HEIGHT)
        with self.assertRaises(TypeError):
            touch_ui.compose("found", titel="Install")

    def test_touches_map_to_the_upright_screen_on_both_panels(self):
        landscape = touch_ui.TouchAxes(0, 799, 0, 479, 800, 480)
        self.assertEqual(landscape.to_upright(120, 400), (120, 400))
        # Smart 5, observed: Settings at upright (85, 295) is framebuffer (295, 714) and is reported there.
        portrait = touch_ui.TouchAxes(0, 479, 0, 799, 480, 800)
        self.assertEqual(portrait.to_upright(295, 714), (85, 295))
        self.assertEqual(portrait.to_upright(44, 758), (41, 44))

    def test_the_log_screen_has_no_log_button(self):
        # Every other screen's Log opens the log; on the log itself it would answer nothing.
        screen, fields = touch_ui.EXAMPLES["17-log"]
        self.assertEqual(tuple(touch_ui.compose(screen, **fields).buttons), ("close",))

    def test_a_tap_on_a_turned_panel_is_reported_on_release_inside_its_button(self):
        geometry = touch_ui.PORTRAIT
        panel, framebuffer = self.panel(geometry)
        touch, pipe = self.touchscreen(geometry)
        ui = touch_ui.TouchUi(panel, touch)
        screen, fields = touch_ui.EXAMPLES["02-welcome"]
        self.finger(pipe, True, 10, 10)  # still down from before the screen
        buttons = ui.show(screen, **fields)
        self.assertEqual(buttons, ("quit", "start", "log"))
        # Upright (x, y) shows at framebuffer (y, 799 - x), as QIDI's app draws the turned panel.
        canvas, data = ui.current.canvas, framebuffer.read_bytes()
        for x, y in ((0, 0), (799, 479), (130, 407), (480, 400), (45, 30)):
            at = (y + (geometry.height - 1 - x) * geometry.width) * 4
            self.assertEqual(data[at:at + 3][::-1], canvas.pixels[(y * 800 + x) * 3:(y * 800 + x) * 3 + 3])
        x, y, w, h = ui.current.buttons["start"][0]
        upright = (x + w // 2, y + h // 2)
        at = (upright[1], geometry.height - 1 - upright[0])  # where the turned panel reports it
        self.finger(pipe, False)
        self.assertIsNone(ui.wait(timeout=0.01), "a finger put down before the screen taps nothing")
        self.finger(pipe, True, *at)
        self.assertIsNone(ui.wait(timeout=0.01), "nothing is tapped until the finger lifts")
        self.finger(pipe, False)
        self.assertEqual(ui.wait(timeout=1), "start")
        self.finger(pipe, True, *at)
        self.finger(pipe, False)
        self.assertIsNone(ui.wait(["quit"], timeout=0.01), "a button the caller doesn't wait for")

    def test_an_update_writes_only_what_changed_and_leaves_the_whole_screen_right(self):
        geometry = update_screen.Geometry(800, 480, 4, ((16, 8), (8, 8), (0, 8)), 3200, 0)
        panel, framebuffer = self.panel(geometry)
        ui = touch_ui.TouchUi(panel, None)
        screen, fields = touch_ui.EXAMPLES["08-installing"]
        ui.show(screen, **fields)
        writes = []
        original = panel.write
        panel.write = lambda canvas, *rect: writes.append(rect) or original(canvas, *rect)
        ui.update(header_step="Step 4 of 10 · 1:53")
        self.assertTrue(writes and all(w * h < 2000 for _, _, w, h in writes), writes)
        ui.update(step="Fluidd and Valve Oil UI", index=5)
        expected, expected_path = self.panel(geometry)
        expected.write(touch_ui.compose(screen, **{**fields, "header_step": "Step 4 of 10 · 1:53",
                                                   "step": "Fluidd and Valve Oil UI", "index": 5}).canvas,
                       0, 0, 800, 480)
        self.assertEqual(framebuffer.read_bytes(), expected_path.read_bytes())
        with self.assertRaises(touch_ui.TouchUnavailable):
            ui.wait()

    def test_a_screen_that_cannot_be_composed_is_drawn_as_text(self):
        ui = touch_ui.TouchUi(None, None, device="/nonexistent/fb0")
        drawn = []
        with mock.patch.object(touch_ui, "load_assets", side_effect=FileNotFoundError("touch-ui.bin")), \
                mock.patch.object(update_screen, "draw", lambda lines, **kwargs: drawn.append(lines) or True):
            self.assertEqual(ui.show("installing", **touch_ui.EXAMPLES["08-installing"][1]), ())
        self.assertIn((4, update_screen.TEXT, "Installing"), drawn[0])

    def test_qr_codes_match_known_encodings(self):
        # Matrices qrencode 4.1 draws for the same text, level, and version.
        issue = ("https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml&printer=QIDI+Max+4"
                 "&firmware=01.01.07.01&board_report=%22")
        for text, level, size, digest in (
                ("https://github.com/thelegendtubaguy/valve-oil", "M", 33,
                 "2d609b142090f652d57b62e96f7b7e5869e646e3a5903dd818ef2de4982a58c3"),
                (issue + "ab12" * 57, "L", 69, "076e7d8897a5b2b82e305295178b8a19ecd6633d37872fc96f052109284f106d"),
                (issue + "ab12" * 97, "L", 81, "9934284389a5ba3c6e2f19c46d6746b3e3ce8464a79c246480f06b751a87a431")):
            with self.subTest(length=len(text)):
                modules = qr_code.encode(text, level)
                self.assertEqual(len(modules), size)
                bits = "".join("1" if dark else "0" for row in modules for dark in row)
                self.assertEqual(hashlib.sha256(bits.encode()).hexdigest(), digest)
        with self.assertRaises(qr_code.DataTooLong):
            qr_code.encode("x" * 3000, "M")

    @unittest.skipUnless(shutil.which("zbarimg"), "zbarimg is not installed")
    def test_the_report_code_on_screen_scans(self):
        screen, fields = touch_ui.EXAMPLES["15b-board-not-supported"]
        image = temp_path("touch-ui-qr") / "screen.png"
        image.write_bytes(touch_ui.encode_png(800, 480, bytes(touch_ui.compose(screen, **fields).canvas.pixels)))
        out = subprocess.run(["zbarimg", "-q", "--raw", str(image)], capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), fields["qr_url"])


if __name__ == "__main__":
    unittest.main()
