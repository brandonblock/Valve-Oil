from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import messages
from .models import PreflightReport


# What a failed install left behind, set on its exception as `install_outcome` (runner._execute_install), for front
# ends that tell the operator (usb_install).
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_PUT_BACK = "put_back"
OUTCOME_INSTALLED = "installed"


class InstallerError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class FirmwareDetectionError(InstallerError):
    def __init__(self):
        super().__init__(messages.COULD_NOT_DETECT_FIRMWARE_VERSION)


class UpdateFolderMissingError(FirmwareDetectionError):
    """QIDI's update folder has no firmware manifest and couldn't be put back (update_folder.py)."""

    def __init__(self, message: str):
        InstallerError.__init__(self, message)


class UnsupportedFirmwareError(InstallerError):
    """Firmware this release doesn't list. On a printer it knows by the SOC file name, the message says which firmware
    it supports there (`printer`, `version`), and `update_to` is the QIDI firmware to update the printer to first when
    it runs older."""

    def __init__(self, message: str | None = None, *, printer=None, version: str | None = None,
                 update_to: str | None = None):
        super().__init__(message or messages.YOUR_FIRMWARE_VERSION_IS_NOT_SUPPORTED)
        self.printer = printer
        self.version = version
        self.update_to = update_to


class PreviousPackageValidationError(InstallerError):
    def __init__(self):
        super().__init__(messages.COULD_NOT_VALIDATE_PREVIOUS_PACKAGE_VERSION)


class PreflightTargetsError(InstallerError):
    def __init__(self, report: PreflightReport):
        super().__init__(messages.CANNOT_CONTINUE_MISSING_THINGS)
        self.report = report


class PrinterStateError(InstallerError):
    def __init__(self):
        super().__init__(messages.COULD_NOT_DETERMINE_PRINTER_STATE)


class KlipperNotReadyError(PrinterStateError):
    """Moonraker answers, and Klipper reports a state other than ready, such as error after a config error."""

    def __init__(self, state: str, state_message: str = ""):
        InstallerError.__init__(self, messages.klipper_not_ready(state, state_message))
        self.state = state
        self.state_message = state_message


class NewInstallKlipperNotReadyError(InstallerError):
    """A new install on a printer whose Klipper isn't ready: nothing Valve Oil has installed can be the cause."""

    def __init__(self, detail: str):
        super().__init__(messages.NEW_INSTALL_KLIPPER_NOT_READY.format(detail=detail))


class KlipperTreeRefusedError(InstallerError):
    """Valve Oil's Klipper can't be installed here (system_optimizations.klipper_tree_refusal), so nothing is."""

    def __init__(self, reason: str):
        super().__init__(messages.KLIPPER_TREE_REFUSED.format(reason=reason.rstrip(". ") + "."))


class HaltedKlipperDidNotStartError(InstallerError):
    def __init__(self):
        super().__init__(messages.HALTED_KLIPPER_DID_NOT_START)


class ManagedTreeSourceError(InstallerError):
    pass


class PathSafetyError(InstallerError):
    pass


class ActivePrintError(InstallerError):
    def __init__(self, detail: str | None = None):
        # detail names a command refused because a print is running (printer_disruption.py).
        super().__init__(messages.CANNOT_CONTINUE_ACTIVE_PRINT if detail is None
                         else messages.REFUSED_DURING_PRINT.format(action=detail))


class HeaterOnError(ActivePrintError):
    """A heater has a target outside a print; a Klipper restart or host reboot would shut the MCU down."""

    def __init__(self):
        InstallerError.__init__(self, messages.CANNOT_CONTINUE_HEATER_ON)


class CommandRunningError(ActivePrintError):
    """Klipper runs a command outside a print, such as a calibration, which a Klipper restart would cut off."""

    def __init__(self):
        InstallerError.__init__(self, messages.CANNOT_CONTINUE_COMMAND_RUNNING)


class KlipperBusyError(InstallerError):
    def __init__(self):
        super().__init__(messages.KLIPPER_BUSY)


class FreeSpaceError(InstallerError):
    def __init__(self):
        super().__init__(messages.NOT_ENOUGH_FREE_SPACE)


class NotEnoughMemoryError(InstallerError):
    def __init__(self, *, free_mb: int, required_mb: int):
        super().__init__(messages.NOT_ENOUGH_MEMORY.format(free=free_mb, required=required_mb))


class InstalledPackageValidationError(InstallerError):
    def __init__(self):
        super().__init__(messages.COULD_NOT_VALIDATE_INSTALLED_PACKAGE_STATE)


class UnfinishedInstallError(InstallerError):
    """Uninstall found a new install that stopped before saving its state; installing again finishes it."""

    def __init__(self):
        super().__init__(messages.UNINSTALL_FOUND_UNFINISHED_INSTALL)


class RecoveryRequiredError(InstallerError):
    def __init__(self):
        super().__init__(messages.PREVIOUS_RECOVERY_DID_NOT_COMPLETE)


class LockAcquisitionError(InstallerError):
    pass


class RecoverySentinelClearError(InstallerError):
    pass


class OperationCancelled(InstallerError):
    pass


@dataclass(frozen=True)
class RollbackFailureDetails:
    backup_label: Optional[str]
    backup_zip_path: Optional[Path]
    failed_paths: tuple[str, ...]
    recovery_sentinel_path: Optional[Path]
    restore_target_path: Optional[Path]
    clear_command: str


class RollbackFailedError(InstallerError):
    def __init__(
        self,
        original_error: Exception,
        backup_label: Optional[str],
        backup_zip_path: Optional[Path],
        failed_paths: tuple[str, ...],
        *,
        recovery_sentinel_path: Optional[Path] = None,
        restore_target_path: Optional[Path] = None,
        clear_command: str = "install.sh --clear-recovery-sentinel",
    ):
        message = getattr(original_error, "message", str(original_error))
        super().__init__(message)
        self.original_error = original_error
        self.details = RollbackFailureDetails(
            backup_label=backup_label,
            backup_zip_path=backup_zip_path,
            failed_paths=failed_paths,
            recovery_sentinel_path=recovery_sentinel_path,
            restore_target_path=restore_target_path,
            clear_command=clear_command,
        )
