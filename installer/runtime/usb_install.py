"""The USB installer on the touchscreen: what the hand-off package starts after QIDI's Offline Update ran it.

The launcher the hand-off package starts (installer/usb/) runs `bootstrap.py usb --drive <mount>` once QIDI's app has
restarted and Klipper is ready. From its first screen this holds the touchscreen (install_screen.held, with the same
watcher that gives the app back if this process dies) and drives the same install an SSH run does (cli._install):

    checking -> what it found (or update available / up to date) -> each question -> ready -> installing -> done

Nothing changes before Install on the ready screen. A printer that is busy, on firmware this release doesn't support,
or with a board it doesn't admit gets a screen that says why, and the touchscreen goes back to the app the operator
chose when the operator quits. When a run ends, its log is copied to the drive before the next screen shows. After an install the
finish screen waits for the drive to come out and restarts the printer; Restart now restarts it with the drive in.

On a firmware the release updates from, the QIDI firmware update the install starts takes the screen over and finishes
the install itself, as it does for an SSH install; it uses QIDI's package from the drive (qidi_package.fetch).

Started from the VO screen (usb_start.py, through the status service) there was no Offline Update: the hand-off status
says `result=untouched`, QIDI's update folder is as it was, and only the repair every installer run makes of a missing
firmware manifest applies to it.

The UI is touch_ui's: ui.show(screen, **fields) draws a screen and returns its buttons, ui.wait(buttons, timeout)
returns the one tapped, ui.update(**fields) redraws what changed. A first screen that isn't drawn with its buttons ends
the session as a missing touchscreen does. Where the screen is shrunk (the Q2's, ui.scaled), its screens show no QR code
(ui.qr_shown) and say where the link is instead, and a screen left untouched for 10 minutes quits the session without
picking any of its buttons, so a touchscreen whose taps don't land can't keep QIDI's app stopped.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

from . import errors, install_flow, install_screen, printer_disruption, progress, safety, update_folder
from .progress_screen import ProgressScreen, clock_text as _clock
from .board_firmware import BoardAdmissionError
from .errors import (ActivePrintError, CommandRunningError, InstallerError, OperationCancelled, PrinterStateError, RollbackFailedError,
                     UnsupportedFirmwareError)
from .firmware import detect_supported_firmware
from .naming import REPOSITORY_URL
from .sudo import popen_sudo, run_sudo

DRIVE_LOG_NAME = "valve-oil-install.log"  # at the drive's root, where the finish and failure screens say it is
# Written by the hand-off package when it found no restore set for the printer's QIDI firmware, or one that didn't
# match its SHA256SUMS: QIDI's update folder was emptied by the Offline Update and could not be put back.
NO_RESTORE_SET_MARKERS = (Path("/home/qidi/update/.valve-oil-no-restore-set"),)
HANDOFF_STATUS = ".cache/valve-oil/usb/restore"  # in the printer user's home
# The hand-off status's result when the VO screen started the run, without QIDI's Offline Update (usb_start.py).
UNTOUCHED = "untouched"
# Also in the printer user's home: the launcher stopped QIDI's app to show its starting screen (installer/usb/launch.sh),
# and the session takes the app over from it.
TOUCHSCREEN_STOPPED = ".cache/valve-oil/usb/touchscreen-stopped"
SLICER_URL = f"{REPOSITORY_URL}/blob/main/docs/install.md#slicer-start-g-code"
FIRMWARE_DOWNLOAD_URL = "https://wiki.qidi3d.com/en/firmware"
DRIVE_POLL_SECONDS = 1.0
NO_TOUCHSCREEN = "The USB installer needs the touchscreen, which could not be used. Nothing was changed."
IDLE_SECONDS = 600  # on a shrunk screen, how long a screen waits for a tap before the session quits

# How a session ended.
QUIT = "quit"
DONE = "done"
FIRMWARE_UPDATE = "firmware_update"

# About how long each part takes, for the ready screen.
INSTALL_MINUTES = 6
BOX_MINUTES = 4
FIRMWARE_UPDATE_MINUTES = 15


class _RestoreRequested(Exception):
    pass


class _Idle(Exception):
    """A screen waited IDLE_SECONDS untouched."""


class Session:
    """One USB installer session on the touchscreen; dispatch(argv, front_end=, input_stream=, errors_to=) runs the
    CLI for it in this process (cli._usb)."""

    def __init__(self, *, paths, manifest, env, reporter, ui, hold, drive: Path, dispatch, log_path,
                 run=subprocess.run, urlopen=urllib.request.urlopen, clock=time.monotonic, sleep=time.sleep,
                 no_restore_set_markers=NO_RESTORE_SET_MARKERS):
        self.paths = paths
        self.manifest = manifest
        self.env = env
        self.reporter = reporter
        self.ui = ui
        self.hold = hold
        self.drive = drive
        self.dispatch = dispatch
        self.log_path = log_path
        self.run = run
        self.urlopen = urlopen
        self.clock = clock
        self.sleep = sleep
        self.no_restore_set_markers = no_restore_set_markers
        self.error: BaseException | None = None
        self.firmware = None
        self.cancelled = False
        self.restore_requested = False
        self.started_at: float | None = None
        self.overview = None
        self._screen: ProgressScreen | None = None
        self._last_snapshot = None
        self._footer = f"Valve Oil {manifest.package.version} · USB installer"
        self._update_folder_restored = False
        # Started from the VO screen: QIDI's Offline Update didn't empty the update folder.
        self.untouched = self._handoff_status().get("result") == UNTOUCHED
        # The printer the hand-off's zip was for, as its starting screen names it, until the firmware says.
        printer = next((printer for printer in manifest.printers
                        if printer.id == self._handoff_status().get("printer")), None)
        self._where = printer.display_name if printer is not None else "QIDI printer"

    # ---- the session ------------------------------------------------------------------------------------------------

    def loop(self) -> str:
        try:
            while True:
                self._show("checking")
                ended = self._check_printer()
                if ended == "again":
                    continue
                if ended is not None:
                    return ended
                ended = self._install()
                if ended != "again":
                    return ended
        except _Idle:
            return QUIT

    def _check_printer(self) -> str | None:
        """None when the install can go ahead; otherwise how the session goes on."""
        try:
            # QIDI's Offline Update emptied the update folder, and neither the drive nor Valve Oil's copy put it back:
            # the installer reads QIDI's files from the mirror when it can.
            self._restore_missing_update_folder()
            printer, firmware = detect_supported_firmware(self.paths.firmware_manifest_path, self.manifest)
        except InstallerError as exc:
            return self._unsupported(emptied=update_folder.manifest_missing(self.paths)
                                     or any(marker.exists() for marker in self.no_restore_set_markers),
                                     error=exc if isinstance(exc, UnsupportedFirmwareError) else None)
        self._footer = (f"Valve Oil {self.manifest.package.version} · USB installer · QIDI firmware "
                        f"{firmware}")
        self._where = printer.display_name
        if any(marker.exists() for marker in self.no_restore_set_markers):
            return self._unsupported(emptied=True)
        if not self._update_folder_restored and not self.untouched:
            self._restore_update_folder()
        try:
            # The install itself refuses a halted Klipper unless Valve Oil is installed and may be what halted it.
            safety.ensure_printer_idle(self.paths.moonraker_url, urlopen=self.urlopen, wait_seconds=60.0,
                                       allow_halted=True)
        except ActivePrintError as exc:
            return self._busy(exc)
        except PrinterStateError:
            return self._busy(None)
        return None

    def _restore_missing_update_folder(self) -> None:
        if not update_folder.manifest_missing(self.paths):
            return
        self._show("checking", text="Putting QIDI's update files back…")
        sudo = None
        password = getattr(self.hold, "password", None)
        if self.paths.firmware_manifest_path == update_folder.PRINTER_MANIFEST and password is not None:
            from .sudo import run_sudo

            def sudo(command):
                return run_sudo(command, run=self.run, password=password, timeout=120)
        update_folder.restore_if_missing(self.paths, self.manifest, reporter=self.reporter, sudo=sudo, run=self.run)

    def _restore_update_folder(self) -> None:
        """QIDI's Offline Update emptied the update folder; the hand-off package put QIDI's manifest and board images
        back. On the target firmware the system package file comes back too, from QIDI's package on the drive, so the
        folder is as QIDI left it whether the operator installs, quits, or the run fails."""
        from .qidi_package import restore_soc_package_from_drive
        from .sudo import run_sudo

        password = getattr(self.hold, "password", None)
        if password is None:
            return
        copying = []

        def copy_started():
            copying.append(True)
            self._show("checking", text="Copying QIDI's system package from the drive…")

        result = restore_soc_package_from_drive(
            self.paths, self.manifest, environ=self.env, reporter=self.reporter,
            sudo=lambda command: run_sudo(command, run=self.run, password=password, timeout=300),
            copy_started=copy_started)
        self.reporter.debug(event="usb.update_folder", result=result.result)
        self._update_folder_restored = True
        if copying:
            self._show("checking")

    def _install(self) -> str:
        self.error = None
        self.firmware = None
        self.cancelled = False
        self.restore_requested = False
        self.started_at = None
        rc = self.dispatch(["install", "--plain"], front_end=self)
        if self._screen is not None:
            self._last_snapshot = self._screen.snapshot
            self._screen.stop()
            self._screen = None
        if self.restore_requested:
            return self._restore_backup()
        if self.cancelled and self.error is None:
            return QUIT
        if rc == 0 and self.error is None:
            if self.firmware is not None and self.firmware.handled:
                self.copy_log_to_drive()
                return FIRMWARE_UPDATE
            return DONE
        return self._failed(self.error)

    # ---- the front end cli._install calls ---------------------------------------------------------------------------

    def wrap(self, reporter):
        session = self

        class _Reporter:
            def __getattr__(self, name):
                return getattr(reporter, name)

            def emit_error(self, error):
                session.error = error
                reporter.emit_error(error)

        return _Reporter()

    def ask(self, overview) -> install_flow.Answers:
        """The screens before the run: what it found, the questions, and the summary. Raises OperationCancelled to
        quit, or after Restore a backup."""
        self.overview = overview
        self._where = overview.printer_name
        try:
            if overview.installed_version is None or overview.new_install:
                answers = self._new_install(overview)
            elif overview.installed_version != overview.package_version:
                answers = self._update_available(overview)
            else:
                answers = self._up_to_date(overview)
        except _RestoreRequested:
            self.restore_requested = True
            self.cancelled = True
            raise OperationCancelled("restore a backup")
        except _Idle:
            # Not an error: the install quits as after Quit, before anything changed.
            self.cancelled = True
            raise OperationCancelled("the touchscreen was left untouched") from None
        if answers is None:
            self.cancelled = True
            raise OperationCancelled("quit")
        self.reporter.debug(event="usb.answers", **answers.to_json())
        self.started_at = self.clock()
        self._screen = ProgressScreen(self.ui, reporter=self.reporter, where=self._where,
                                      updating=not overview.new_install, footer=self._footer, clock=self.clock)
        self._screen.start()
        return answers

    def firmware_update(self, result) -> None:
        self.firmware = result

    def reading_boards(self) -> None:
        """The install reads every board before it asks anything, which takes up to a minute."""
        self._show("checking", text="Reading the printer's board firmware…")

    # ---- screens before the run --------------------------------------------------------------------------------------

    def _new_install(self, overview):
        rows = [self._printer_row(overview)]
        if overview.firmware_update:
            rows.append(("QIDI firmware", f"{overview.update_from}", f"updated to {overview.target_firmware} first"))
            text = (f"This Valve Oil runs on QIDI firmware {overview.target_firmware}, so the installer updates the "
                    "printer to it first, from this drive. That adds about 15 minutes.")
        else:
            rows.append(("QIDI firmware", overview.firmware, "supported"))
            text = (f"A few questions first, then the install runs by itself: about {INSTALL_MINUTES} minutes"
                    + (f", plus {BOX_MINUTES} minutes for each QIDI Box."
                       if overview.box_count and overview.box_firmware_managed else "."))
        if overview.box_count:
            rows.append(("QIDI Box", f"{overview.box_count} connected"))
        rows.append(("Valve Oil", "Not installed"))
        while True:
            tapped = self._ask_screen("found", ("quit", "start"),
                                      title=f"Install Valve Oil {overview.package_version}", rows=rows, text=text,
                                      firmware_first=overview.firmware_update)
            if tapped == "quit":
                return None
            if not overview.community_supported or self._community_notice(overview):
                return self._questions(overview, overview.questions)

    def _community_notice(self, overview) -> bool:
        """A new install on a community-supported printer says what that means first. False goes back."""
        tapped = self._ask_screen("confirm", ("back", "ok"), title="Community-supported printer", ok_label="Continue",
                                  text=[f"The {overview.printer_name} is community-supported: releases may ship "
                                        "without being tested on it.",
                                        "A release can reach it with problems the officially supported printers "
                                        "don't have. Please report what you find at "
                                        "github.com/thelegendtubaguy/valve-oil/issues."])
        return tapped == "ok"

    def _update_available(self, overview):
        rows = [("Installed", overview.installed_version),
                ("On this drive", overview.package_version, "newer"),
                ("Settings kept", self._settings_text(overview))]
        if overview.community_supported:
            rows.insert(0, self._printer_row(overview))
        tapped = self._ask_screen("update", ("settings", "update", "quit"), title="Update available", rows=rows,
                                  text="Your settings and configuration are kept. Your configuration is backed up "
                                       "first.")
        if tapped == "quit":
            return None
        if tapped == "settings":
            return self._questions(overview, self._settings_questions(overview))
        return install_flow.Answers()

    def _up_to_date(self, overview):
        from .backup import list_installer_backups

        backups = list_installer_backups(self.paths.printer_data_root,
                                         install_label_prefix=self.manifest.backup.label_prefix)
        rows = [("Installed", overview.installed_version), ("Settings", self._settings_text(overview))]
        if backups:
            rows.append(("Last backup", backups[-1].display_created_at))
        buttons = ("restore", "settings", "again", "quit") if backups else ("settings", "again", "quit")
        tapped = self._ask_screen("up_to_date", buttons, title="Valve Oil is up to date", rows=rows,
                                  restore=bool(backups))
        if tapped == "quit":
            return None
        if tapped == "restore":
            raise _RestoreRequested()
        if tapped == "settings":
            return self._questions(overview, self._settings_questions(overview))
        return install_flow.Answers()

    @staticmethod
    def _printer_row(overview):
        if overview.community_supported:
            return ("Printer", overview.printer_name, "community-supported")
        return ("Printer", overview.printer_name)

    def _settings_questions(self, overview):
        return (install_flow.QUESTIONS[install_flow.AUTO_UPDATES],)

    def _settings_text(self, overview) -> str:
        parts = ["Automatic updates " + ("on" if overview.auto_updates_on else "off")]
        if overview.box_count:
            parts.append("Box support " + ("on" if overview.box_support_on else "off"))
        return " · ".join(parts)

    def _questions(self, overview, questions):
        """Each question on its own screen, then the summary; Back goes to the screen before. None to quit."""
        values: dict[str, bool] = {}
        index = 0
        while True:
            if index < len(questions):
                question = questions[index]
                tapped = self._ask_screen("question", ("back", "no", "yes"), title=question.title,
                                          text=question.text, no_label=question.no, yes_label=question.yes,
                                          header_step=f"Question {index + 1} of {len(questions)}")
                if tapped == "back":
                    if index == 0:
                        return None
                    index -= 1
                    continue
                values[question.id] = tapped == "yes"
                index += 1
                continue
            answers = install_flow.Answers(auto_updates=values.get(install_flow.AUTO_UPDATES), asked=tuple(values))
            minutes = self._minutes(overview)
            tapped = self._ask_screen("ready", ("back", "install"),
                                      title="Ready to install" if overview.new_install else "Ready to update",
                                      rows=install_flow.summary_rows(overview, answers),
                                      text=f"Backed up first. About {minutes} minutes. Keep the printer"
                                           + (" and Boxes on." if overview.box_count else " on."))
            if tapped == "back":
                if not questions:
                    return None
                index = len(questions) - 1
                continue
            return answers

    def _minutes(self, overview) -> int:
        boxes = sum(1 for board in overview.boards if board.startswith("Box "))
        return (INSTALL_MINUTES + BOX_MINUTES * boxes
                + (FIRMWARE_UPDATE_MINUTES if overview.firmware_update else 0))

    # ---- after the run -----------------------------------------------------------------------------------------------

    def finish(self) -> None:
        """The finish screen, once the log is on the drive: restart when the drive comes out, or on Restart now."""
        self.copy_log_to_drive()
        elapsed = _clock(self.clock() - self.started_at) if self.started_at is not None else None
        updated = self.overview is not None and not self.overview.new_install
        buttons = self._show(
            "done", buttons=("restart",),
            title="Valve Oil is updated" if updated else "Valve Oil is installed",
            lines=["Take out the USB drive. The log is already saved on it.",
                   "The printer restarts by itself. Wait for the home screen.",
                   f"Open Valve Oil UI at {_web_url()}",
                   "Set up your slicer: " + ("scan the code, or " if self.ui.qr_shown else "")
                   + "see github.com/thelegendtubaguy/valve-oil"],
            web_url=_web_url(), qr_url=SLICER_URL,
            waiting_text="Waiting for the USB drive to be taken out…",
            header_step=f"Finished in {elapsed}" if elapsed else None)
        while True:
            tapped = self.ui.wait(buttons, timeout=DRIVE_POLL_SECONDS)
            if tapped == "restart" or not self._drive_present():
                self.reporter.debug(event="usb.restart", drive_present=self._drive_present())
                self._restart()
                return

    def _drive_present(self) -> bool:
        return os.path.ismount(self.drive) or (self.drive / "QD_Update").is_dir()

    def _restart(self) -> None:
        from . import boot_path
        from .sudo import run_sudo

        while not boot_path.boot_files_allow_reboot(self.paths, reporter=self.reporter, environ=self.env):
            if self._not_restarted(boot_path.describe(boot_path.reboot_problems(self.paths, self.env))) == QUIT:
                return
        password = getattr(self.hold, "password", None) or self.env.get("VO_SUDO_PASSWORD") or ""
        try:
            command = printer_disruption.reboot(self.paths)
        except InstallerError as exc:
            # A print running, or a Klipper that doesn't answer: the printer isn't restarted under it.
            self.reporter.line(exc.message)
            return
        run_sudo(command, run=self.run, password=password, timeout=60)
        self.sleep(60)  # the reboot ends this process

    def _not_restarted(self, detail: str) -> str:
        """The printer would stop at its boot logo if it restarted: say so instead of restarting. Try again checks again,
        as after the files were repaired over SSH; Quit gives the screen back to the chosen app, still not restarted."""
        from . import boot_path

        self.copy_log_to_drive()
        while True:
            tapped = self._ask_screen(
                "failed", ("quit", "view_log", "again"), title="The printer wasn't restarted",
                text=["Valve Oil is installed, but the printer would stop at its boot logo if it restarted now:",
                      ("bad", detail.rstrip(".") + "."),
                      "Don't turn the printer off. Run **~/valve-oil/install.sh** over SSH, which repairs this, then "
                      f"tap Try again. Or follow **{boot_path.RECOVERY_DOC_URL.split('://', 1)[-1]}**."],
                log_name=None)
            if tapped == "view_log":
                self._show_log()
                continue
            return QUIT if tapped == "quit" else "again"

    def copy_log_to_drive(self) -> Path | None:
        """Copy the run log to the drive's root and flush it; the path on the drive, or None."""
        if self.log_path is None:
            return None
        target = self.drive / DRIVE_LOG_NAME
        try:
            for handler in (getattr(self.reporter, "log", None),):
                if handler is not None and hasattr(handler, "_file") and handler._file is not None:
                    handler._file.flush()
            shutil.copyfile(self.log_path, target)
            with open(target, "rb+") as handle:
                os.fsync(handle.fileno())
            os.sync()
        except OSError as exc:
            self.reporter.debug(event="usb.log.copy_failed", error=str(exc))
            return None
        return target

    def _failed(self, error) -> str:
        self.copy_log_to_drive()
        if isinstance(error, BoardAdmissionError) and getattr(error, "admission", None) is not None:
            return self._board_not_supported(error.admission)
        if isinstance(error, ActivePrintError):
            return self._busy(error)
        snapshot = self._last_snapshot
        step = (f"Step {snapshot.index}, {snapshot.step}, did not finish"
                if snapshot is not None and snapshot.step else "The install did not finish")
        message = getattr(error, "message", None) or str(error or "the installer stopped")
        # runner._execute_install says on the error what the install left; before it starts, nothing was written.
        outcome = getattr(error, "install_outcome", None)
        if isinstance(error, RollbackFailedError):
            state = "Some changes could not be put back. Don't turn the printer off; the log says what to do."
        elif outcome == errors.OUTCOME_PUT_BACK:
            state = "Everything was put back the way it was. Your configuration backup is kept."
        elif outcome == errors.OUTCOME_UNCHANGED or (
                outcome is None and (snapshot is None or snapshot.step in (None, progress.CHECK, progress.BACKUP))):
            state = "Nothing was changed."
        else:
            state = "Valve Oil is installed; this step runs again when you try again."
        elapsed = _clock(self.clock() - self.started_at) if self.started_at is not None else None
        while True:
            tapped = self._ask_screen(
                "failed", ("quit", "view_log", "again"), title="Install stopped",
                text=f"{step}: {message.rstrip('.')}. {state}", log_name=DRIVE_LOG_NAME,
                header_step=f"Stopped after {elapsed}" if elapsed else None)
            if tapped == "quit":
                return QUIT
            if tapped == "again":
                return "again"
            self._show_log()

    def _busy(self, error) -> str:
        targets = safety.heater_targets(self.paths.moonraker_url, urlopen=self.urlopen)
        heating = {name: target for name, target in targets.items() if target}
        if heating:
            text = "A heater is on. Installing restarts Klipper, and that isn't safe while something is heating."
        elif isinstance(error, CommandRunningError):
            text = "The printer is running a command, such as a calibration. Install once it has finished."
        elif error is not None:
            text = "A print is running or paused. Install once it has finished."
        else:
            text = "The printer's state can't be read yet. Klipper may still be starting."
        rows = [(_heater_name(name), f"{target:g} °C target" if target else "Off",
                 "turn off" if target else "") for name, target in targets.items()]
        tapped = self._ask_screen("busy", ("quit", "again"), title="Can't install right now", text=text,
                                  rows=rows, note="Nothing has been changed.")
        return QUIT if tapped == "quit" else "again"

    def _unsupported(self, *, emptied: bool = False, error: UnsupportedFirmwareError | None = None) -> str:
        from .firmware import detect_firmware_version_best_effort, firmware_not_listed

        handoff = self._handoff_status()
        dpkg = update_folder.installed_firmware(self.manifest, run=self.run) if emptied else None
        found = (detect_firmware_version_best_effort(self.paths.firmware_manifest_path)
                 or handoff.get("qidi_version") or (dpkg[1] if dpkg else None) or "unknown")
        # Whether this release lists the firmware, for the printer the firmware manifest's SOC file names, or else the
        # hand-off or QIDI's system package, when the firmware manifest is the file that's missing.
        printer = error.printer if error is not None and error.printer is not None else next(
            (item for item in self.manifest.printers if item.id == handoff.get("printer")), dpkg[0] if dpkg else None)
        supported_now = emptied and (self._firmware_supported() or (
            printer is not None and printer.firmware_key(found) in printer.firmware))
        supported = ([printer.soc_version(key) for key in printer.firmware] if printer is not None else
                     sorted({item.soc_version(key) for item in self.manifest.printers for key in item.firmware}))
        rows = [("This printer", f"QIDI firmware {found}"),
                (f"Valve Oil {self.manifest.package.version}",
                 f"Supports {supported[0]}" + (f" to {supported[-1]}" if len(supported) > 1 else "")
                 if supported else "")]
        text = ("Nothing has been changed. A newer Valve Oil may support it: download the latest USB installer from "
                "github.com/thelegendtubaguy/valve-oil and try again.")
        emptied_by = ("The printer's update folder has no QIDI files" if self.untouched
                      else "QIDI's Offline Update emptied the printer's update folder")
        not_listed = (firmware_not_listed(self.manifest, printer, found)
                      if printer is not None and not supported_now and found != "unknown" else None)
        if not_listed is not None and not_listed.update_to is not None:
            # Older than the firmware this release supports, and the installer updates only from that, so QIDI's own
            # update comes first. It fills an emptied update folder again too.
            self.reporter.line(not_listed.message)
            first = (f"Update the printer to QIDI firmware {not_listed.update_to} with QIDI's update on its "
                     "touchscreen first")
            text = (f"Nothing else has been changed, but {emptied_by[0].lower()}{emptied_by[1:]}. {first}, which "
                    "puts its files back, then run the drive again." if emptied
                    else f"Nothing has been changed. {first}, then run the drive again.")
            self._ask_screen("unsupported", ("back_to_qidi",), title="Update QIDI's firmware first", rows=rows,
                             text=text)
            return QUIT
        if emptied and not supported_now:
            text = (f"Nothing else has been changed, but {emptied_by[0].lower()}{emptied_by[1:]}. To "
                    f"get its files back, download QIDI firmware {found} for this printer from {FIRMWARE_DOWNLOAD_URL} "
                    "and unzip it into /home/qidi/update. A newer Valve Oil may support this firmware: download the "
                    "latest USB installer from github.com/thelegendtubaguy/valve-oil.")
        elif emptied:
            text = (f"{emptied_by}, and neither this drive, Valve Oil's "
                    f"copy on the printer, nor this project's mirror had QIDI's files for firmware {found}. Nothing "
                    "else was changed. Connect the printer to the internet and run the drive again, or download QIDI "
                    f"firmware {found} for this printer from {FIRMWARE_DOWNLOAD_URL} and unzip it into "
                    "/home/qidi/update.")
        self._ask_screen("unsupported", ("back_to_qidi",), title="QIDI's update files are missing"
                         if supported_now else "This QIDI firmware isn't supported yet", rows=rows, text=text)
        return QUIT

    def _handoff_status(self) -> dict[str, str]:
        """What the hand-off package recorded (installer/usb/postinst): the installed QIDI version even when QIDI's
        manifest could not be put back."""
        path = self.paths.printer_data_root.parent / HANDOFF_STATUS
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return {}
        return dict(line.split("=", 1) for line in lines if "=" in line)

    def _firmware_supported(self) -> bool:
        try:
            detect_supported_firmware(self.paths.firmware_manifest_path, self.manifest)
        except InstallerError:
            return False
        return True

    def _board_not_supported(self, admission) -> str:
        status = admission.unadmitted[0]
        name = {"thr": "toolhead board", "mcu": "mainboard"}.get(status.board, status.label)
        from .board_firmware import ISSUE_FORM

        self._ask_screen("board_not_supported", ("quit", "back_to_qidi"), title=f"This {name} isn't supported yet",
                         rows=[("Board", {"thr": "Toolhead (THR)", "mcu": "Mainboard"}.get(status.board, status.label)),
                               ("Found", status.detail or "A firmware this release doesn't know")],
                         text="Nothing was changed. "
                              + ("Scan the code to report it." if self.ui.qr_shown
                                 else f"To report it, open the link in {DRIVE_LOG_NAME} on the drive.")
                              + " The report is filled in with this printer's details, so a release can add support "
                                "for it.",
                         qr_url=status.issue_url or ISSUE_FORM)
        return QUIT

    def _restore_backup(self) -> str:
        from .backup import list_installer_backups
        from .restore_helper import CONFIRMATION_TOKEN

        backups = tuple(reversed(list_installer_backups(self.paths.printer_data_root,
                                                        install_label_prefix=self.manifest.backup.label_prefix)))[:4]
        if not backups:
            return "again"
        buttons = ("back",) + tuple(f"backup_{index}" for index in range(len(backups)))
        tapped = self._ask_screen("backups", buttons, title="Restore a backup",
                                  rows=[(backup.display_created_at, backup.label) for backup in backups])
        if tapped == "back":
            return "again"
        chosen = backups[int(tapped.split("_")[1])]
        tapped = self._ask_screen("confirm", ("back", "ok"), title="Restore this backup?",
                                  text=f"Your printer configuration is replaced by the backup from "
                                       f"{chosen.display_created_at}. The configuration you have now is not kept.",
                                  ok_label="Restore")
        if tapped != "ok":
            return "again"
        self.error = None
        self._show("checking", text="Restoring the backup…", note="Klipper restarts when it's done.")
        import io

        rc = self.dispatch(["restore-backup", "--plain", "--backup", str(chosen.path)], front_end=None,
                           input_stream=io.StringIO(CONFIRMATION_TOKEN + "\n"), errors_to=self)
        self.copy_log_to_drive()
        if rc != 0 or self.error is not None:
            return self._failed(self.error)
        self._ask_screen("confirm", ("ok",), title="Backup restored",
                         text=f"The configuration from {chosen.display_created_at} is back.", ok_label="Done")
        return "again"

    # ---- drawing -----------------------------------------------------------------------------------------------------

    def _back_label(self) -> str:
        """Where the touchscreen goes when the operator leaves: the VO screen while Valve Oil has it, else QIDI's app."""
        from . import touchscreen

        try:
            unit = touchscreen.chosen_unit(self.paths, touchscreen.system_root(self.env))
        except Exception:  # an unreadable check: the start checks still pick the app
            unit = touchscreen.QIDI_APP
        return "Back to QIDI's screen" if unit == touchscreen.QIDI_APP else "Back to the VO screen"

    def _show(self, screen: str, *, buttons=None, **fields):
        if screen in ("unsupported", "board_not_supported"):
            fields.setdefault("back_label", self._back_label())
        fields.setdefault("footer", self._footer)
        fields.setdefault("where", self._where)
        try:
            shown = self.ui.show(screen, **fields)
        except Exception as exc:  # a screen that can't be drawn is logged; the run goes on
            self.reporter.debug(event="usb.screen.failed", screen=screen, error=f"{type(exc).__name__}: {exc}")
            shown = ()
        self.reporter.debug(event="usb.screen", screen=screen)
        return tuple(shown) if shown else tuple(buttons or ())

    def _ask_screen(self, screen: str, buttons, **fields) -> str:
        """Show a screen and return the button tapped; Log, wherever it is, shows the log and comes back."""
        while True:
            shown = self._show(screen, buttons=buttons, **fields)
            choices = tuple(dict.fromkeys(tuple(buttons) + tuple(button for button in shown if button == "log")))
            tapped = self._wait(choices)
            self.reporter.debug(event="usb.tap", screen=screen, button=tapped)
            if tapped == "log":
                self._show_log()
                continue
            if tapped in buttons:
                return tapped

    def _show_log(self) -> None:
        lines = _tail(self.log_path, 12)
        self._show("log", buttons=("close",), lines=lines, title="Installer log")
        while self._wait(("close",)) != "close":
            pass

    def _wait(self, choices) -> str | None:
        """The button tapped among `choices`. A shrunk screen waits IDLE_SECONDS at most, then raises _Idle."""
        if not self.ui.scaled:
            return self.ui.wait(choices)
        tapped = self.ui.wait(choices, timeout=IDLE_SECONDS)
        if tapped is None:
            self.reporter.line(f"The touchscreen was left untouched for {IDLE_SECONDS // 60} minutes, so the USB "
                               "installer quit.")
            raise _Idle()
        return tapped


def run(*, paths, manifest, env, reporter, drive: Path, dispatch, ui=None, run=subprocess.run,
        urlopen=urllib.request.urlopen) -> int:
    """The USB installer session. dispatch(argv, front_end=None, input_stream=None) runs the CLI in this process."""
    from . import touch_ui

    log = getattr(reporter, "log", None)
    log_path = getattr(log, "path", None)
    ended = QUIT
    with install_screen.held(paths=paths, reporter=reporter, environ=env, require_idle=False,
                             progress_screen=False, run=run, urlopen=urlopen,
                             stopped_marker=paths.printer_data_root.parent / TOUCHSCREEN_STOPPED) as hold:
        password = hold.password
        if ui is None and password is not None:
            ui = touch_ui.open(reporter, sudo=lambda command: run_sudo(command, run=run, password=password, timeout=60),
                               root=lambda command: popen_sudo(command, password=password))
        if ui is None or not getattr(ui, "touch_available", True):
            # Without the screen, or touches, nobody can answer: the chosen app gets the screen back.
            reporter.line(NO_TOUCHSCREEN)
            if ui is not None:
                ui.close()
            _copy_plain(log_path, drive)
            return 1
        try:
            session = Session(paths=paths, manifest=manifest, env=env, reporter=reporter, ui=ui, hold=hold,
                              drive=drive, dispatch=dispatch, log_path=log_path, run=run, urlopen=urlopen)
            session._show("checking")
            if not ui.drawn:
                # Nor without a screen drawn with its buttons, such as one that failed or was drawn as text.
                reporter.line(NO_TOUCHSCREEN)
                _copy_plain(log_path, drive)
                return 1
            ended = session.loop()
            reporter.debug(event="usb.ended", how=ended)
            session.copy_log_to_drive()
            if ended == DONE:
                try:
                    session.finish()
                except _Idle:
                    pass  # the printer stays as it is, not restarted, and the chosen app gets the screen back
        finally:
            try:
                ui.close()
            except Exception:
                pass
    return 0


def _copy_plain(log_path, drive: Path) -> None:
    if log_path is None:
        return
    try:
        shutil.copyfile(log_path, drive / DRIVE_LOG_NAME)
        os.sync()
    except OSError:
        pass


def _tail(path, count: int) -> list[str]:
    if path is None:
        return []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [_short(line) for line in lines[-count:]]


def _short(line: str) -> str:
    # The log's lines start with a date; the screen shows the time only.
    parts = line.split(" ", 2)
    text = parts[1] + " " + parts[2] if len(parts) == 3 and len(parts[0]) == 10 else line
    return text if len(text) <= 90 else text[:89] + "…"


def _heater_name(name: str) -> str:
    if name == "heater_bed":
        return "Bed"
    if name.startswith("extruder"):
        return "Nozzle"
    if "chamber" in name:
        return "Chamber"
    if "box" in name.lower() or "dryer" in name.lower():
        return "Box dryer"
    return name.split(" ")[-1]


def _web_url() -> str:
    """The printer's address, for the finish screen; its host name when no address can be read."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # no packet is sent; this picks the address of the default route
            return f"http://{probe.getsockname()[0]}"
    except OSError:
        return f"http://{socket.gethostname()}.local"
