"""The touchscreen while Valve Oil is installed: the VO screen runs, whatever starts QIDI's app, and when the VO screen
keeps failing the fallback screen stands in for it until it is tried again or the next boot. Covers the start checks,
the fallback screen and its drawing, Try again, the install's refusal of a panel the VO screen can't draw on, and the
move from QIDI's app an earlier release let the operator keep. The paths that stop and start the touchscreen are covered
with their own flows."""
from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import (install_flow, screen_switch, system_optimizations, touchscreen, update_screen,
                               usb_install, vo_screen_service, vo_services)
from installer.runtime.auto_update import SYSTEM_ROOT_ENV
from installer.runtime.errors import InstallerError
from installer.runtime.locking import acquire
from installer.runtime.reporter import PlainReporter
from installer.runtime.safety import FIRMWARE_UPDATE_MARKER
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.models import SystemOptimizationCliOptions
from installer.runtime.runner import run_install
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (REPO_ROOT, FakeKlipperSocket, build_env, copy_base_runtime, fake_host_run,
                                     fake_system_root, fake_vo_screen, moonraker_urlopen, snapshot_tree, temp_path,
                                     without_klipper_tree_refusal,
                                     touchscreen_may_start)
from installer.tests.host.commands import unit_enabled

VO, FALLBACK, QIDI = touchscreen.VO_SCREEN, touchscreen.FALLBACK_UNIT, touchscreen.QIDI_APP
PRINTING = {"print_stats": {"state": "printing"}, "virtual_sdcard": {"is_active": True},
            "pause_resume": {"is_paused": False}}
PAUSED = {"print_stats": {"state": "paused"}, "virtual_sdcard": {"is_active": False},
          "pause_resume": {"is_paused": True}}
STARTING = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": True},
            "pause_resume": {"is_paused": False}}


def geometry(width, height):
    return update_screen.Geometry(width, height, 4, ((16, 8), (8, 8), (0, 8)), width * 4, 0)


def installed_check():
    """The check as the installer writes it, with the fallback screen's glyphs in it."""
    module = SimpleNamespace(__name__="vo_screen_check_installed")
    namespace: dict = {"__name__": "vo_screen_check_installed"}
    exec(compile(vo_screen_service.check_source(), "vo_screen_check.py", "exec"), namespace)
    module.__dict__.update(namespace)
    return module


class PowerCut(BaseException):
    pass


class Printer:
    """A printer with the VO screen installed, its systemd faked by helpers.fake_host_run under a system root. `choice`
    is the touchscreen app a release before 26.12.17.2 recorded."""

    def __init__(self, choice: str | None = None, *, running: str | None = None):
        self.root = temp_path("vo-screen")
        self.printer_data = fake_vo_screen(self.root, choice=choice)
        (self.printer_data / "config").mkdir(exist_ok=True)
        self.paths = SimpleNamespace(
            printer_data_root=self.printer_data, config_root=self.printer_data / "config",
            lock_path=self.printer_data / ".vo_installer.lock",
            recovery_sentinel_path=self.printer_data / ".vo_recovery_required",
            restart_marker_path=self.printer_data / ".vo_restart_pending.json", moonraker_url="http://moonraker.invalid",
            bundle_root=REPO_ROOT)
        self.environ = {SYSTEM_ROOT_ENV: str(self.root)}
        self.host = fake_host_run(self.root)
        self.cut_after = None  # a command; every command after it is lost, as in a power cut
        self.commands: list[list[str]] = []
        for unit in touchscreen.UNITS:
            self.set(unit, "active" if unit == running else "inactive")

    def run(self, command, **kwargs):
        if self.cut_after == "now":
            raise PowerCut(command)
        self.commands.append([part for part in command if part not in ("sudo", "-S", "-p", "")])
        result = self.host(command, **kwargs)
        if self.cut_after is not None and self.commands[-1] == self.cut_after:
            self.cut_after = "now"
        return result

    def set(self, unit: str, active: str) -> None:
        path = self.root / "systemd" / f"{unit}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"exists": True, "service": unit, "enabled": "enabled", "active": active}))

    def running(self) -> list[str]:
        return sorted(unit for unit in touchscreen.UNITS
                      if json.loads((self.root / "systemd" / f"{unit}.json").read_text())["active"] == "active")

    def boot(self) -> list[str]:
        """Power off and on: /run is cleared, and systemd starts both enabled apps, each after its start checks."""
        self.cut_after = None
        (self.root / touchscreen.FALLBACK_FILE.lstrip("/")).unlink(missing_ok=True)
        for unit in touchscreen.UNITS:
            self.set(unit, "inactive")
        for unit in (VO, QIDI):
            self.host(["systemctl", "start", unit])
        return self.running()

    def fall_back(self, *, status: str = "1", draw=None) -> int:
        """The VO screen fails for good: systemd marks it failed and runs its fallback unit, which stays active."""
        self.set(VO, "failed")
        (self.root / "run").mkdir(exist_ok=True)

        def systemd(command, **kwargs):
            if command[0] == "journalctl":
                return subprocess.CompletedProcess(command, 0, "Traceback (most recent call last):\n"
                                                   "ValueError: the panel is 800x480\n")
            if command[:2] == ["systemctl", "show"]:
                return subprocess.CompletedProcess(
                    command, 0, f"ActiveState=failed\nResult=exit-code\nExecMainStatus={status}\n")
            raise AssertionError(f"the fallback ran {command}")

        self.drawn: list[dict] = []
        code = touchscreen.check_program().fallback(
            root=str(self.root), run=systemd, draw=draw or (lambda record, **kwargs: self.drawn.append(record)))
        if code == 0:
            self.set(FALLBACK, "active")
        return code

    def retry(self):
        return screen_switch.retry(self.paths, reporter=PlainReporter(io.StringIO()), environ=self.environ,
                                   run=self.run)


class StartCheckTests(unittest.TestCase):
    def test_the_vo_screen_starts_and_a_start_of_qidis_app_is_skipped(self):
        # Fluidd's service control, a QIDI firmware update, or anything else may start QIDI's app. A choice an
        # earlier release recorded changes nothing.
        for choice in (None, "valve_oil", "qidi", "unreadable"):
            with self.subTest(choice=choice):
                printer = Printer(None if choice == "unreadable" else choice)
                if choice == "unreadable":
                    touchscreen.choice_path(printer.printer_data).write_text("{not json")
                self.assertEqual(printer.boot(), [VO])
                printer.host(["systemctl", "start", QIDI])
                printer.host(["systemctl", "restart", QIDI])
                self.assertEqual(printer.running(), [VO])
                self.assertEqual(touchscreen.chosen_unit(printer.paths, printer.root), VO)

    def test_qidis_app_starts_wherever_the_vo_screen_isnt_installed(self):
        printer = Printer()
        # Without the services program, or its unit, the VO screen isn't installed.
        (printer.root / vo_services.PROGRAM_FILE.lstrip("/")).unlink()
        self.assertEqual(printer.boot(), [QIDI])
        self.assertEqual(touchscreen.chosen_unit(printer.paths, printer.root), QIDI)
        # Partway through an uninstall the start check is gone before the drop-in: QIDI's app still starts.
        printer = Printer()
        command = next(line.split("=", 1)[1] for line in vo_screen_service.QIDI_DROPIN_CONTENT.splitlines()
                       if line.startswith("ExecCondition="))
        missing = str(printer.root / "missing-check.py")
        argv = shlex.split(command.replace(vo_screen_service.CHECK_FILE, missing).replace("/usr/bin/python3",
                                                                                           sys.executable))
        self.assertEqual(subprocess.run(argv, timeout=30).returncode, 0)

    def test_the_installed_check_decides_as_the_bundles(self):
        # systemd runs the installed copy, with the glyphs in it, as a program.
        printer = Printer()
        path = printer.root / vo_screen_service.CHECK_FILE.lstrip("/")
        self.assertIn("FONT = '", path.read_text(encoding="utf-8"))
        check = installed_check()
        for unit, allowed in ((VO, True), (QIDI, False)):
            with self.subTest(unit=unit):
                self.assertEqual(check.allowed(unit, str(printer.root)), allowed)

    def test_a_skipped_start_of_qidis_app_is_not_restarted(self):
        # QIDI's unit has Restart=always, which on systemd 247 restarts a start the check skipped every few seconds.
        # Restart=on-failure doesn't, and forcing a restart on a clean exit and the clean signals keeps every restart
        # "always" makes for the app itself (measured with transient units on a Max 4's systemd 247).
        lines = vo_screen_service.QIDI_DROPIN_CONTENT.splitlines()
        self.assertIn("Restart=on-failure", lines)
        force = next(line.split("=", 1)[1].split() for line in lines if line.startswith("RestartForceExitStatus="))
        self.assertEqual(set(force), {"0", "SIGHUP", "SIGINT", "SIGTERM", "SIGPIPE"})


class FallbackTests(unittest.TestCase):
    def test_a_vo_screen_that_keeps_failing_shows_the_fallback_screen_until_the_next_boot(self):
        # systemd marks the VO screen failed once its restarts reach the start limit, or at once when it exits for a
        # panel it can't draw on, and starts the fallback unit, which stays active while its screen is up.
        unit = vo_screen_service.UNIT_CONTENT
        self.assertIn(f"OnFailure={vo_screen_service.FALLBACK_UNIT}\n", unit)
        check = touchscreen.check_program()
        self.assertIn(f"RestartPreventExitStatus={check.UNSUPPORTED_PANEL}\n", unit)
        self.assertIn("RemainAfterExit=yes\n", vo_screen_service.FALLBACK_UNIT_CONTENT)
        for status, reason in (("1", "failed"), (str(check.UNSUPPORTED_PANEL), "unsupported_panel")):
            with self.subTest(reason=reason):
                printer = Printer(running=VO)
                self.assertEqual(printer.fall_back(status=status), 0)
                record = touchscreen.read_fallback(printer.root)
                self.assertEqual({key: record[key] for key in ("reason", "error")},
                                 {"reason": reason, "error": "ValueError: the panel is 800x480"})
                self.assertEqual(printer.drawn, [record])
                self.assertEqual(printer.running(), [FALLBACK])
                self.assertEqual(touchscreen.chosen_unit(printer.paths, printer.root), FALLBACK)
                # QIDI's app never takes the screen, and the VO screen doesn't start again until it is tried again.
                for app in (QIDI, VO):
                    printer.host(["systemctl", "restart", app])
                self.assertEqual(printer.running(), [FALLBACK])
                self.assertEqual(printer.boot(), [VO])

    def test_the_fallback_draws_again_from_its_record_and_only_stands_in_for_a_vo_screen_that_failed(self):
        printer = Printer(running=VO)
        # Started while the VO screen runs or restarts, with no record: nothing is drawn, and the unit doesn't stay
        # active over a screen it didn't draw.
        check = touchscreen.check_program()
        drawn = []
        shown = subprocess.CompletedProcess([], 0, "ActiveState=activating\nResult=success\nExecMainStatus=0\n")
        self.assertEqual(check.fallback(root=str(printer.root), run=lambda command, **kwargs: shown,
                                        draw=lambda record, **kwargs: drawn.append(record)), 1)
        self.assertEqual((drawn, touchscreen.read_fallback(printer.root)), ([], None))
        # Started again with the record, as after firmware work stopped it, it draws the same record again.
        printer.fall_back()
        record = touchscreen.read_fallback(printer.root)
        self.assertEqual(check.fallback(root=str(printer.root), run=None,
                                        draw=lambda record, **kwargs: drawn.append(record)), 0)
        self.assertEqual(drawn, [record])

    def test_a_screen_that_cant_be_drawn_leaves_the_record_for_valve_oil_ui(self):
        printer = Printer(running=VO)

        def broken(record, **kwargs):
            raise OSError(19, "No such device", "/dev/fb0")

        with mock.patch("sys.stderr", io.StringIO()) as stderr:
            self.assertEqual(printer.fall_back(draw=broken), 1)
        self.assertIn("could not draw the fallback screen: OSError", stderr.getvalue())
        self.assertEqual(touchscreen.read_fallback(printer.root)["reason"], "failed")

    def test_firmware_work_stops_the_fallback_screen_and_puts_it_back(self):
        printer = Printer(running=VO)
        printer.fall_back()
        stopped = touchscreen.stop(printer.paths, run=printer.run, sudo=printer.run, root=printer.root)
        self.assertEqual((stopped, printer.running()), ((FALLBACK,), []))
        self.assertEqual(touchscreen.start(printer.paths, sudo=printer.run, root=printer.root, was_running=stopped),
                         FALLBACK)
        self.assertEqual(printer.running(), [FALLBACK])

    def test_the_install_watcher_starts_the_fallback_screen_only_after_a_fallback(self):
        self.assertIn(f"if [ -e {touchscreen.FALLBACK_FILE} ]; then systemctl start {FALLBACK}", touchscreen.START_SHELL)
        self.assertTrue(touchscreen.START_SHELL.endswith("; true"))

    def test_a_fallback_unit_left_by_an_uninstall_isnt_counted(self):
        printer = Printer(running=VO)
        printer.fall_back()
        (printer.root / vo_screen_service.FALLBACK_UNIT_FILE.lstrip("/")).unlink()
        self.assertEqual(touchscreen.running(printer.run, printer.root), ())


class FallbackScreenTests(unittest.TestCase):
    """What the fallback screen draws, on every framebuffer the VO screen and the boot animation player handle."""

    RECORD = {"reason": "failed", "error": "thread 'main' panicked at src/panel/fb.rs:88: " + "x" * 200}

    def setUp(self):
        self.check = installed_check()
        self.fonts = self.check.load_fonts(__import__("base64").b64decode(self.check.FONT))

    def texts(self, width, height, record, address):
        drawn = []
        real = self.check.draw_line

        def draw_line(canvas, w, font, text, x, top, color):
            drawn.append((text, color, top, font))
            real(canvas, w, font, text, x, top, color)

        with mock.patch.dict(self.check.compose.__globals__, {"draw_line": draw_line}):
            canvas = self.check.compose(width, height, record, address, self.fonts)
        return canvas, drawn

    def test_it_says_what_stopped_where_valve_oil_ui_is_and_the_last_error(self):
        canvas, drawn = self.texts(800, 480, self.RECORD, "192.168.1.166")
        text = " ".join(line for line, *_ in drawn)
        self.assertTrue(text.startswith("The VO screen stopped "))
        self.assertIn("Open Valve Oil UI at http://192.168.1.166/valve-oil/ to see why and start it again.", text)
        self.assertIn("Restarting the printer also starts it again.", text)
        self.assertIn("panicked at src/panel/fb.rs:88", text)
        self.assertEqual({color for line, color, *_ in drawn if "panicked" in line}, {self.check.PINK})
        self.assertEqual(len(canvas), 800 * 480 * 3)
        self.assertIn(bytes(self.check.INK), bytes(canvas))
        _, drawn = self.texts(800, 480, {"reason": "unsupported_panel"}, None)
        text = " ".join(line for line, *_ in drawn)
        self.assertTrue(text.startswith("The VO screen can't use this touchscreen "))
        self.assertIn("Open Valve Oil UI in a browser to see why and start it again.", text)
        # A record that can't be read still says the VO screen stopped.
        _, drawn = self.texts(800, 480, {}, None)
        self.assertEqual(drawn[0][0], "The VO screen stopped")

    def test_its_text_fits_every_screen(self):
        for width, height in ((800, 480), (480, 272), (1024, 600), (320, 240), (272, 480)):
            with self.subTest(size=f"{width}x{height}"):
                canvas, drawn = self.texts(width, height, self.RECORD, "192.168.100.200")
                self.assertEqual(len(canvas), width * height * 3)
                margin = self.check.STYLES[height >= self.check.LARGE_HEIGHT][3]
                self.assertTrue(drawn)
                for line, _, top, font in drawn:
                    self.assertLessEqual(font.measure(line), width - 2 * margin)
                    self.assertLessEqual(top + font.ascent + font.descent, height + 1)

    def test_it_is_drawn_upright_in_every_pixel_format(self):
        canvas = bytearray(self.check.BG * (40 * 20))
        canvas[(5 * 40 + 7) * 3:(5 * 40 + 8) * 3] = bytes((0xF0, 0x8A, 0x97))
        formats = {
            "32-bit BGRA": (32, ((16, 8), (8, 8), (0, 8)), lambda r, g, b: bytes((b, g, r, 0))),
            "24-bit RGB": (24, ((0, 8), (8, 8), (16, 8)), lambda r, g, b: bytes((r, g, b))),
            "16-bit RGB565": (16, ((11, 5), (5, 6), (0, 5)),
                              lambda r, g, b: ((r >> 3) << 11 | (g >> 2) << 5 | b >> 3).to_bytes(2, "little")),
        }
        for name, (bits, channels, pixel) in formats.items():
            for turned in (False, True):
                with self.subTest(name, turned=turned):
                    width, height = (20, 40) if turned else (40, 20)
                    path = temp_path("fallback-fb") / "fb0"
                    stride = width * bits // 8 + 8
                    path.write_bytes(bytes(stride * height + 16))
                    fd = os.open(path, os.O_RDWR)
                    try:
                        framebuffer = self.check.Framebuffer(fd, width, height, bits, channels, stride, 16)
                        self.assertEqual(framebuffer.upright, (40, 20))
                        framebuffer.draw(canvas)
                    finally:
                        os.close(fd)
                    data = path.read_bytes()
                    # Upright (7, 5) is framebuffer (7, 5), or (5, 39 - 7) on a turned one.
                    column, row = (5, height - 1 - 7) if turned else (7, 5)
                    at = 16 + row * stride + column * bits // 8
                    self.assertEqual(data[at:at + bits // 8], pixel(0xF0, 0x8A, 0x97))
                    self.assertEqual(data[16:16 + bits // 8], pixel(*self.check.BG))

    def test_it_lights_the_backlight_and_puts_the_screen_on_the_panel(self):
        root = temp_path("fallback-root")
        backlight = root / "sys/class/backlight/backlight"
        backlight.mkdir(parents=True)
        (backlight / "max_brightness").write_text("255\n")
        (backlight / "brightness").write_text("0\n")
        (backlight / "bl_power").write_text("4\n")
        (root / "dev").mkdir()
        (root / "dev/fb0").write_bytes(bytes(800 * 480 * 4))
        opened = []

        def open_framebuffer(path):
            fd = os.open(path, os.O_RDWR)
            opened.append(fd)
            return self.check.Framebuffer(fd, 800, 480, 32, ((16, 8), (8, 8), (0, 8)))

        hostname = subprocess.CompletedProcess([], 0, "127.0.1.1 192.168.1.166 fe80::1\n")
        with mock.patch.dict(self.check.show.__globals__, {"open_framebuffer": open_framebuffer}), \
                mock.patch.object(self.check.fcntl, "ioctl", side_effect=OSError(25, "Inappropriate ioctl")), \
                mock.patch("sys.stderr", io.StringIO()):
            self.check.show(self.RECORD, root=str(root), run=lambda command, **kwargs: hostname)
        self.assertEqual(((backlight / "brightness").read_text(), (backlight / "bl_power").read_text()), ("255\n", "0\n"))
        self.assertNotEqual((root / "dev/fb0").read_bytes(), bytes(800 * 480 * 4))
        self.assertEqual(self.check.address(lambda command, **kwargs: hostname), "192.168.1.166")
        self.assertIsNone(self.check.address(lambda command, **kwargs: subprocess.CompletedProcess([], 0, "")))

    def test_the_bundles_copy_has_no_glyphs_and_says_so(self):
        with self.assertRaises(ValueError):
            touchscreen.check_program().show({}, root=str(temp_path("fallback-root")), run=None)

    def test_a_check_without_its_glyphs_line_isnt_installed(self):
        source = vo_screen_service.CHECK_PAYLOAD.read_text(encoding="utf-8").replace("FONT = None\n", "")
        vo_screen_service.check_source.cache_clear()
        self.addCleanup(vo_screen_service.check_source.cache_clear)
        with mock.patch.object(Path, "read_text", return_value=source), self.assertRaises(InstallerError):
            vo_screen_service.check_source()


class TryAgainTests(unittest.TestCase):
    def test_try_again_puts_the_vo_screen_back(self):
        printer = Printer(running=VO)
        printer.fall_back()
        self.assertEqual(printer.retry(), VO)
        self.assertEqual(printer.running(), [VO])
        self.assertIsNone(touchscreen.read_fallback(printer.root))
        self.assertIn(["systemctl", "reset-failed", VO], printer.commands)

    def test_try_again_with_the_vo_screen_running_changes_nothing(self):
        printer = Printer(running=VO)
        self.assertEqual(printer.retry(), VO)
        self.assertEqual(printer.commands, [command for command in printer.commands if command[1] == "show"])

    def test_try_again_is_refused_while_printing_or_busy_and_the_fallback_screen_stays(self):
        for case, code in (("printing", "printing"), ("paused", "printing"), ("starting", "printing"),
                           ("firmware update", "firmware_update_pending"), ("installer run", "installer_busy"),
                           ("board recovery", "recovery_required"), ("no VO screen", "vo_screen_unavailable")):
            with self.subTest(case):
                printer = Printer(running=VO)
                printer.fall_back()
                if case in ("printing", "paused", "starting"):
                    klipper = FakeKlipperSocket(status={"printing": PRINTING, "paused": PAUSED,
                                                        "starting": STARTING}[case])
                    self.addCleanup(klipper.close)
                    (printer.paths.config_root / "moonraker.conf").write_text(
                        f"[server]\nklippy_uds_address: {klipper.path}\n")
                elif case == "firmware update":
                    (printer.printer_data / FIRMWARE_UPDATE_MARKER).write_text("{}")
                elif case == "board recovery":
                    (printer.printer_data / ".vo_box_firmware_pending.json").write_text("{}")
                elif case == "no VO screen":
                    (printer.root / vo_services.PROGRAM_FILE.lstrip("/")).unlink()
                lock = acquire(printer.paths.lock_path) if case == "installer run" else None
                try:
                    if lock is not None:
                        lock.__enter__()
                    with self.assertRaises(screen_switch.ScreenSwitchRefused) as refused:
                        printer.retry()
                finally:
                    if lock is not None:
                        lock.__exit__(None, None, None)
                self.assertIn(code, refused.exception.codes)
                self.assertTrue(refused.exception.message.startswith("The VO screen wasn't started again: "))
                self.assertEqual(printer.running(), [FALLBACK])
                self.assertIsNotNone(touchscreen.read_fallback(printer.root))

    def test_a_power_cut_during_try_again_boots_into_the_vo_screen(self):
        printer = Printer(running=VO)
        printer.fall_back()
        printer.cut_after = ["systemctl", "stop", FALLBACK]
        with self.assertRaises(PowerCut):
            printer.retry()
        self.assertEqual(printer.running(), [])
        self.assertEqual(printer.boot(), [VO])

    def test_the_cli_runs_try_again_and_says_how_it_ended(self):
        printer = Printer(running=VO)
        printer.fall_back()
        output = io.StringIO()
        self.assertEqual(screen_switch.main(paths=printer.paths, reporter=PlainReporter(output), source="ui",
                                            environ=printer.environ, run=printer.run), 0)
        self.assertEqual(output.getvalue(), "The touchscreen shows the VO screen.\n")


class RestartTests(unittest.TestCase):
    def test_an_update_puts_the_vo_screen_on_in_place_of_qidis_app_only_while_no_print_is_running(self):
        # QIDI's app on the screen, kept by an earlier release. The restart at the end of the update waits for a
        # printer with no print running, paused, or starting. The next boot then puts the VO screen on.
        for case, status, after in (("printing", PRINTING, [QIDI]), ("paused", PAUSED, [QIDI]),
                                    ("starting", STARTING, [QIDI]), ("idle", None, [VO])):
            with self.subTest(case):
                printer = Printer("qidi", running=QIDI)
                if status is not None:
                    klipper = FakeKlipperSocket(status=status)
                    self.addCleanup(klipper.close)
                    (printer.paths.config_root / "moonraker.conf").write_text(
                        f"[server]\nklippy_uds_address: {klipper.path}\n")
                touchscreen.restart(printer.paths, run=printer.run, sudo=printer.run, root=printer.root,
                                    units=(VO,))
                self.assertEqual(printer.running(), after)
                self.assertEqual(printer.boot(), [VO])

    def test_restarts_an_install_asks_for_act_on_the_app_on_the_screen(self):
        # After Moonraker restarts, the app on the screen reconnects, and the fallback screen, which doesn't use
        # Moonraker, stays. A change to QIDI's app's files restarts nothing while the VO screen runs, and QIDI's app
        # running gives way.
        cases = (
            ("Moonraker, VO screen", VO, system_optimizations.MOONRAKER_SERVICE, [VO], [VO]),
            ("Moonraker, fallback screen", FALLBACK, system_optimizations.MOONRAKER_SERVICE, [], [FALLBACK]),
            ("QIDI's app's files, VO screen running", VO, QIDI, [], [VO]),
            ("QIDI's app running", QIDI, QIDI, [], [VO]),
        )
        for case, running, requested, restarted, after in cases:
            with self.subTest(case):
                printer = Printer(running=running)
                if running == FALLBACK:
                    printer.fall_back()
                restarts = system_optimizations._ServiceRestarts(
                    paths=printer.paths, root=printer.root, sudo_password="", run=printer.run,
                    urlopen=moonraker_urlopen(), reporter=PlainReporter(io.StringIO()))
                restarts.request(requested)
                restarts.flush()
                self.assertEqual([command[-1] for command in printer.commands
                                  if command[:2] == ["systemctl", "restart"] and command[-1] in touchscreen.UNITS],
                                 restarted)
                self.assertEqual(printer.running(), after)


class InstallTests(unittest.TestCase):
    def setUp(self):
        printer_root = copy_base_runtime()
        self.env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")

    def overview(self, *, new_install, kind=install_flow.INSTALL):
        with mock.patch("installer.runtime.board_firmware.existing_installation", return_value=not new_install):
            return install_flow.plan_install(
                self.paths, self.manifest, environ=self.env, kind=kind, urlopen=moonraker_urlopen(),
                run=lambda command, **kwargs: subprocess.CompletedProcess(command, 3, "inactive\n"))

    def test_no_install_asks_about_the_touchscreen(self):
        for new_install, kind in ((True, install_flow.INSTALL), (False, install_flow.INSTALL),
                                  (False, install_flow.CHANGE_SETTINGS)):
            with self.subTest(new_install=new_install, kind=kind):
                overview = self.overview(new_install=new_install, kind=kind)
                self.assertTrue(all(question.id == install_flow.AUTO_UPDATES for question in overview.questions))
                self.assertEqual(usb_install.Session._settings_questions(None, overview),
                                 (install_flow.QUESTIONS[install_flow.AUTO_UPDATES],))
                self.assertNotIn("Touchscreen", dict(install_flow.summary_rows(overview, install_flow.Answers())))
        # Answers a firmware update saved before this release are read without the touchscreen's.
        self.assertEqual(install_flow.Answers.from_json({"auto_updates": True, "vo_screen": False}),
                         install_flow.Answers(auto_updates=True))

    def test_the_summary_says_the_vo_screen_takes_the_place_of_qidis_app_kept_before(self):
        path = touchscreen.choice_path(self.paths.printer_data_root)
        for record, replaces in (('{"use": "qidi"}', True), ('{"use": "valve_oil"}', False), ("{", False), (None, False)):
            with self.subTest(record=record):
                path.unlink(missing_ok=True)
                if record is not None:
                    path.write_text(record + "\n", encoding="utf-8")
                overview = self.overview(new_install=False)
                self.assertEqual(overview.replaces_qidi_app, replaces)
                self.assertEqual(("Touchscreen", "VO screen, in place of QIDI's app") in
                                 install_flow.summary_rows(overview, install_flow.Answers()), replaces)

    def test_a_touchscreen_the_vo_screen_cant_draw_on_is_refused(self):
        def unreadable(device):
            raise OSError(2, "No such file or directory", device)

        for size, read in (("1024x600", lambda device: geometry(1024, 600)), ("800x480", lambda device: geometry(800, 480)),
                           ("480x800", lambda device: geometry(480, 800)), ("480x272", lambda device: geometry(480, 272)),
                           ("unreadable", unreadable)):
            with self.subTest(size), mock.patch.object(update_screen, "read_geometry", side_effect=read):
                if size != "1024x600":
                    vo_screen_service.ensure_supported_panel(Path("/"))
                    continue
                with self.assertRaises(InstallerError) as refused:
                    vo_screen_service.ensure_supported_panel(Path("/"))
                self.assertEqual(refused.exception.message,
                                 "Valve Oil can't be installed on this printer, because the VO screen draws only on "
                                 "800x480 and 480x272 touchscreens, and this one is 1024x600. Valve Oil's touchscreen "
                                 "app is the only one it runs. Nothing was changed.")

    def test_the_screen_flags(self):
        from installer.runtime.cli import parse_args

        # --use-vo-screen is what every install does now. --keep-stock-screen is refused with why.
        self.assertTrue(parse_args(["install", "--use-vo-screen"]).use_vo_screen)
        for argv in (["install", "--keep-stock-screen"], ["uninstall", "--use-vo-screen"],
                     ["screen", "--use", "qidi"]):
            with self.subTest(argv=argv), mock.patch("sys.stderr", io.StringIO()) as stderr, \
                    self.assertRaises(SystemExit):
                parse_args(argv)
            if "--keep-stock-screen" in argv:
                self.assertIn("uninstalling Valve Oil gives it back to QIDI's app", stderr.getvalue())
        self.assertEqual(parse_args(["screen", "--source", "ui"]).source, "ui")


class UnitTests(unittest.TestCase):
    def test_the_vo_screen_runs_from_the_services_program_within_its_limits(self):
        # `vo-services screen`, from the root-owned program every Valve Oil service runs, which restarts it when it
        # changes, never from the bundle in the printer user's home.
        unit = vo_screen_service.UNIT_CONTENT
        self.assertIn(f"ExecStart={vo_services.PROGRAM_FILE} screen\n", unit)
        self.assertIn(f"ConditionPathExists={vo_services.PROGRAM_FILE}\n", unit)
        self.assertIn(VO, vo_services.UNITS)
        self.assertIn(vo_screen_service.UNIT_OPERATION, vo_screen_service.NEEDS_PROGRAM)
        for line in ("User=qidi", "SupplementaryGroups=video input", "Nice=10", "CPUAffinity=0 3", "CPUWeight=10",
                     "CPUQuota=100%", "NoNewPrivileges=yes", "ProtectSystem=strict",
                     "ProtectHome=read-only", "PrivateTmp=yes"):
            self.assertIn(line + "\n", unit)
        self.assertNotIn("WorkingDirectory", unit)
        # The backlight gets the video group before each start, as the udev rule gives it at boot.
        self.assertIn("ExecStartPre=+/bin/sh -c ", unit)
        self.assertIn("chgrp video", unit)


@without_klipper_tree_refusal
class LifecycleTests(unittest.TestCase):
    """Install, update, and uninstall on a printer's host, with the VO screen's package in the bundle."""

    def setUp(self):
        self.printer_root = copy_base_runtime()
        self.root = fake_system_root(include_qidiclient=True)
        self.host = fake_host_run(self.root)
        self.env = build_env(self.printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot_id = self.printer_root / "boot-id"
        boot_id.write_text("boot-one\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot_id)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")

    def install(self):
        run_install(self.paths, self.manifest, PlainReporter(io.StringIO()), input_stream=None, environ=self.env,
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    run=self.host)

    def running(self) -> list[str]:
        return sorted(touchscreen.running(self.host, self.root))

    def boot(self) -> list[str]:
        for unit in touchscreen.UNITS:
            state = self.root / "systemd" / f"{unit}.json"
            if state.exists():
                state.write_text(json.dumps({**json.loads(state.read_text()), "active": "inactive"}))
        for unit in touchscreen.UNITS:
            self.host(["systemctl", "start", unit])
        return self.running()

    def vo_screen_files(self) -> list[Path]:
        return [self.root / path.lstrip("/") for path in (
            vo_screen_service.UNIT_FILE, vo_screen_service.FALLBACK_UNIT_FILE, vo_screen_service.CHECK_FILE,
            vo_screen_service.QIDI_DROPIN_FILE, vo_screen_service.BACKLIGHT_RULE_FILE)]

    def at_boot(self) -> list[str]:
        """The apps a boot now would start, with every change so far on storage: the VO screen while enabled and its
        start check allows it, and QIDI's app as the check in its drop-in allows."""
        return sorted(unit for unit in touchscreen.UNITS
                      if (unit != VO or unit_enabled(self.root, VO)) and touchscreen_may_start(self.root, unit))

    def test_a_power_cut_anywhere_in_an_install_its_rollback_or_uninstall_leaves_one_app(self):
        # A power cut can keep any change that reached storage. The VO screen was enabled before QIDI's app had the
        # drop-in that runs the start check, so both started, and a rollback removed the drop-in before it disabled
        # the VO screen.
        seen: list[tuple[str, list[str]]] = []
        enabled, failing = [], [True]
        host = self.host

        def run(command, **kwargs):
            argv = [str(part) for part in command if part not in ("sudo", "-S", "-p", "")]
            if argv[:2] == ["systemctl", "enable"] and VO in enabled and VO not in argv and failing:
                # A later change fails, and the install rolls back what it changed on the host.
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="failed\n")
            result = host(command, **kwargs)
            if argv[:2] == ["systemctl", "enable"] and VO in argv:
                enabled.append(VO)
            seen.append((" ".join(argv), self.at_boot()))
            return result

        self.host = run
        try:
            with self.assertRaises(InstallerError):
                self.install()
            self.assertTrue(enabled)
            failing.clear()
            self.install()
            self.assertEqual(self.at_boot(), [VO])
            run_uninstall(self.paths, self.manifest, load_supported_upgrade_sources(
                REPO_ROOT / "installer/supported_upgrade_sources.yaml"), PlainReporter(io.StringIO()),
                input_stream=None, urlopen=moonraker_urlopen(), environ=self.env, run=run,
                system_options=SystemOptimizationCliOptions())
        finally:
            self.host = host
        self.assertEqual(self.at_boot(), [QIDI])
        self.assertEqual([(command, apps) for command, apps in seen if len(apps) != 1], [])

    def test_an_update_from_before_the_vo_screen_puts_it_on(self):
        # The first install stands in for a release without the VO screen: its choice is taken away, and QIDI's app
        # runs, its start check taken away as a release without the VO screen had none. The update, with no question
        # asked, gives the touchscreen to the VO screen.
        self.install()
        (self.root / vo_screen_service.QIDI_DROPIN_FILE.lstrip("/")).unlink()
        (self.root / vo_screen_service.UNIT_FILE.lstrip("/")).unlink()
        for printer_data in (self.paths.printer_data_root, self.root / "home/qidi/printer_data"):
            touchscreen.choice_path(printer_data).unlink(missing_ok=True)
        self.assertEqual(self.boot(), [QIDI])
        self.install()
        self.assertEqual(self.running(), [VO])
        self.assertEqual(self.boot(), [VO])

    def test_an_install_puts_the_vo_screen_on_and_uninstall_leaves_only_qidis_app(self):
        for keep in (False, True):
            with self.subTest(keep_system_optimizations=keep):
                self.setUp()
                # A new install, QIDI's app on the screen: the VO screen takes it once its unit is in place.
                self.install()
                self.assertTrue(all(path.is_file() for path in self.vo_screen_files()))
                vo_state = json.loads((self.root / "systemd" / f"{VO}.json").read_text())
                self.assertEqual(vo_state["enabled"], "enabled")
                self.assertEqual(self.running(), [VO])
                self.assertEqual(self.boot(), [VO])
                # The fallback screen on the touchscreen when the uninstall starts: QIDI's app takes it at the end.
                fallback = self.root / touchscreen.FALLBACK_FILE.lstrip("/")
                fallback.parent.mkdir(parents=True, exist_ok=True)
                fallback.write_text('{"reason": "failed"}\n')
                self.host(["systemctl", "stop", VO])
                self.host(["systemctl", "start", FALLBACK])
                self.assertEqual(self.running(), [FALLBACK])
                run_uninstall(self.paths, self.manifest, load_supported_upgrade_sources(
                    REPO_ROOT / "installer/supported_upgrade_sources.yaml"), PlainReporter(io.StringIO()),
                    input_stream=None, urlopen=moonraker_urlopen(), environ=self.env, run=self.host,
                    system_options=SystemOptimizationCliOptions(keep_system_optimizations=keep))
                self.assertEqual([path for path in self.vo_screen_files() if path.exists()], [])
                self.assertEqual(self.running(), [QIDI])
                fallback.unlink()
                self.assertEqual(self.boot(), [QIDI])

    def test_an_update_moves_a_printer_that_kept_qidis_app_to_the_vo_screen_and_says_so(self):
        self.install()
        for printer_data in (self.paths.printer_data_root, self.root / "home/qidi/printer_data"):
            printer_data.mkdir(parents=True, exist_ok=True)
            touchscreen.choice_path(printer_data).write_text('{"use": "qidi", "source": "ui"}\n', encoding="utf-8")
        self.host(["systemctl", "stop", VO])
        self.root.joinpath("systemd", f"{QIDI}.json").write_text(json.dumps(
            {"exists": True, "service": QIDI, "enabled": "enabled", "active": "active"}))
        output = io.StringIO()
        run_install(self.paths, self.manifest, PlainReporter(output), input_stream=None, environ=self.env,
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    run=self.host)
        self.assertIn("The touchscreen shows the VO screen now. QIDI's touchscreen app comes back only if Valve Oil "
                      "is uninstalled.\n", output.getvalue())
        self.assertFalse(touchscreen.choice_path(self.paths.printer_data_root).exists())
        # The install's hold of the touchscreen starts the VO screen when it ends (test_install_screen.py).
        self.assertEqual(touchscreen.chosen_unit(self.paths, self.root), VO)
        self.assertEqual(self.boot(), [VO])
        # The next update has nothing to say about it.
        output = io.StringIO()
        run_install(self.paths, self.manifest, PlainReporter(output), input_stream=None, environ=self.env,
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    run=self.host)
        self.assertNotIn("QIDI's touchscreen app comes back", output.getvalue())

    def test_a_touchscreen_the_vo_screen_cant_draw_on_stops_the_install_before_it_changes_anything(self):
        before = snapshot_tree(self.root), snapshot_tree(self.paths.printer_data_root)
        with mock.patch.object(update_screen, "read_geometry", return_value=geometry(1024, 600)), \
                self.assertRaises(InstallerError) as refused:
            self.install()
        self.assertIn("this one is 1024x600", refused.exception.message)
        self.assertEqual((snapshot_tree(self.root), snapshot_tree(self.paths.printer_data_root)), before)


if __name__ == "__main__":
    unittest.main()
