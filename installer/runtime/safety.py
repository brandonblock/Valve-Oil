from __future__ import annotations

import json
import math
import os
import shutil
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from .errors import (ActivePrintError, CommandRunningError, FreeSpaceError, HeaterOnError, InstallerError,
                     KlipperBusyError, KlipperNotReadyError, PrinterStateError, RecoveryRequiredError)

BUSY_PRINT_STATES = frozenset({"printing", "paused", "extracting"})
# What command_running reads. Klipper answers {} for one the printer's config doesn't load.
COMMAND_OBJECTS = ("idle_timeout", "manual_probe", "bed_screws")
# Klipper's API socket, read for the printer's state when Moonraker doesn't answer: a Moonraker whose event loop is
# stalled would otherwise keep an uninstall, the way out, from starting (issue #489).
KLIPPER_API_SOCKET = Path("/home/qidi/printer_data/comms/klippy.sock")

DiskUsageFn = Callable[[Path], object]
UrlOpenFn = Callable[..., object]


THR_RECOVERY_MARKER = ".vo_thr_firmware_pending.json"
BOX_RECOVERY_MARKER = ".vo_box_firmware_pending.json"
MAINBOARD_RECOVERY_MARKER = ".vo_mainboard_firmware_pending.json"
# The QIDI firmware update's pending record (firmware_update.py). While it exists no other installer operation runs,
# except the update's own steps and child install, which carry its id in FIRMWARE_UPDATE_RUN_ENV, and the Box and
# mainboard rescues a failed board write in it may need.
FIRMWARE_UPDATE_MARKER = ".vo_firmware_update_pending.json"
FIRMWARE_UPDATE_RUN_ENV = "VO_FIRMWARE_UPDATE_RUN"


def firmware_update_blocks(printer_data_root: Path) -> bool:
    """Whether a firmware update's pending record stops this process; its own run and child install pass."""
    marker = printer_data_root / FIRMWARE_UPDATE_MARKER
    if not (marker.exists() or marker.is_symlink()):
        return False
    try:
        record_id = json.loads(marker.read_text(encoding="utf-8")).get("id")
    except (OSError, ValueError, AttributeError):
        return True
    return not (isinstance(record_id, str) and record_id and os.environ.get(FIRMWARE_UPDATE_RUN_ENV) == record_id)


def firmware_update_allows_rescue(printer_data_root: Path) -> bool:
    """A board rescue may run beside a firmware update's record only once that update failed and its unit is not
    running, so the rescue and the update never reset or program the same board."""
    marker = printer_data_root / FIRMWARE_UPDATE_MARKER
    try:
        state = json.loads(marker.read_text(encoding="utf-8")).get("state")
    except (OSError, ValueError, AttributeError):
        return not (marker.exists() or marker.is_symlink())
    if state != "failed":
        return False
    import subprocess

    try:
        active = subprocess.run(["systemctl", "is-active", "vo-firmware-update.service"], capture_output=True,
                                text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        active = ""
    return active not in ("active", "activating", "deactivating", "reloading")


def ensure_no_pending_firmware(path: Path, *, allow_box: bool = False, allow_mainboard: bool = False) -> None:
    rescue = allow_box or allow_mainboard
    if rescue and firmware_update_blocks(path.parent) and not firmware_update_allows_rescue(path.parent):
        raise InstallerError("A QIDI firmware update is running or about to continue; a board rescue can run only "
                             "after it has stopped with a failure: " + str(path.parent / FIRMWARE_UPDATE_MARKER))
    if not rescue and firmware_update_blocks(path.parent):
        raise InstallerError("A QIDI firmware update is in progress or did not finish; run ./install.sh to follow or "
                             "finish it before anything else: " + str(path.parent / FIRMWARE_UPDATE_MARKER))
    marker = path.parent / THR_RECOVERY_MARKER
    if marker.exists() or marker.is_symlink():
        raise InstallerError("A THR firmware flash didn't finish. Turn the printer off and on, or run ./install.sh, and "
                             "Valve Oil finishes it first: " + str(marker))
    marker = path.parent / BOX_RECOVERY_MARKER
    if not allow_box and (marker.exists() or marker.is_symlink()):
        raise InstallerError("Unresolved Box firmware operation; run ./box-firmware.sh rescue before continuing: " + str(marker))
    marker = path.parent / MAINBOARD_RECOVERY_MARKER
    if not allow_mainboard and (marker.exists() or marker.is_symlink()):
        raise InstallerError("Unresolved mainboard firmware operation; run ./mainboard-firmware.sh rescue before continuing: " + str(marker))


def ensure_no_recovery_sentinel(path: Path) -> None:
    ensure_no_pending_firmware(path)
    if path.exists():
        raise RecoveryRequiredError()


def query_printer_state(
    url: str,
    *,
    timeout: int = 5,
    urlopen: UrlOpenFn = urllib.request.urlopen,
    klipper_fallback: bool = False,
) -> str:
    return print_state(_query_objects(url, ("print_stats", "virtual_sdcard"), timeout=timeout, urlopen=urlopen,
                                      klipper_fallback=klipper_fallback))


def print_state(status: dict) -> str:
    """print_stats' state, or "printing" once virtual_sdcard has work scheduled: a print start returns before
    print_stats changes."""
    try:
        state = status["print_stats"]["state"]
        active = status["virtual_sdcard"]["is_active"]
    except (KeyError, TypeError) as exc:
        raise PrinterStateError() from exc
    if not isinstance(state, str) or not state or not isinstance(active, bool):
        raise PrinterStateError()
    return "printing" if active else state


def print_in_progress(status: dict) -> bool:
    return print_state(status) in BUSY_PRINT_STATES


def command_running(status: dict) -> bool:
    """Whether Klipper is running a command or moving, which idle_timeout reports as "Printing", as through a whole phase
    correction calibration, or waits on the operator between a calibration's commands, as Klipper's by-hand probe and
    bed screw helpers do."""
    objects = {name: status.get(name) or {} for name in COMMAND_OBJECTS}
    return (objects["idle_timeout"].get("state") == "Printing" or objects["manual_probe"].get("is_active") is True
            or objects["bed_screws"].get("is_active") is True)


def ensure_printer_idle(
    url: str,
    *,
    timeout: int = 5,
    urlopen: UrlOpenFn = urllib.request.urlopen,
    wait_seconds: float = 0.0,
    command_wait_seconds: float = 0.0,
    allow_halted: bool = False,
    printer_data_root: Path | None = None,
) -> str:
    """Return the idle printer state; an unknown state is retried for wait_seconds, as while Moonraker restarts or
    while QIDI's touchscreen app restarts Klipper as it starts (it does after a QIDI package was installed).

    A heater with a target counts as busy: restarting Klipper or rebooting the host stops the heater updates, and the
    MCU then shuts itself down, so Klipper comes back with "Can not update MCU ... config as it is shutdown" until a
    firmware restart. Heating outside a print, such as a preheat, leaves print_stats at standby.

    So does a command running outside a print, such as a calibration (command_running). It is waited out for
    wait_seconds, as Klipper may only be finishing a move, and then counts as busy. An install passes
    command_wait_seconds, which waits out only a command: reading the boards restarts Klipper, and Klipper's own
    start-up commands run for a few seconds after it is ready (issue #891).

    A Klipper halted on an error raises KlipperNotReadyError: it isn't printing, but nothing should be installed,
    updated, or rebooted onto it. Only the operations that can repair it pass allow_halted (an install over an existing
    Valve Oil, uninstall, restore), and then get "error". With allow_halted they also get "shutdown" for a Klipper shut
    down, and, given printer_data_root, "error" for a Klipper failing to start (klipper_halted).
    """
    started = time.monotonic()
    deadline = started + wait_seconds
    command_deadline = started + max(wait_seconds, command_wait_seconds)
    while True:
        try:
            state = query_printer_state(url, timeout=timeout, urlopen=urlopen, klipper_fallback=True)
            if state in BUSY_PRINT_STATES:
                raise ActivePrintError()
            # Klipper can go away between the two reads; both are then read again.
            _ensure_no_heating_or_command(url, timeout=timeout, urlopen=urlopen, klipper_fallback=True)
            return state
        except CommandRunningError:
            if time.monotonic() >= command_deadline:
                raise
            time.sleep(2.0)
        except PrinterStateError:
            # A Klipper halted on an error has no print state and cannot be printing.
            try:
                state, state_message = klipper_state(url, urlopen=urlopen, klipper_fallback=True)
            except PrinterStateError:
                state, state_message = None, ""
            if state == "error":
                if allow_halted:
                    return "error"
                raise KlipperNotReadyError(state, state_message)
            if allow_halted and state == "shutdown":
                return state
            if allow_halted and printer_data_root is not None and _failing_to_start(
                    printer_data_root, state, timeout=timeout):
                return "error"
            if time.monotonic() >= deadline:
                raise
            time.sleep(2.0)


def _ensure_no_heating_or_command(url: str, *, timeout: int, urlopen: UrlOpenFn, klipper_fallback: bool = False) -> None:
    """Raise HeaterOnError or CommandRunningError when Klipper heats or runs a command."""
    try:
        status = _query_objects(url, ("webhooks", "heaters", *COMMAND_OBJECTS), timeout=timeout, urlopen=urlopen,
                                klipper_fallback=klipper_fallback)
        if status["webhooks"]["state"] != "ready":
            # A shut-down Klipper has already turned its heaters off and runs no command.
            return
        running = command_running(status)
        heaters = status["heaters"]["available_heaters"]
        if not isinstance(heaters, list) or not all(isinstance(name, str) and name for name in heaters):
            raise PrinterStateError()
        if heaters:
            status = _query_objects(url, tuple(heaters), timeout=timeout, urlopen=urlopen, klipper_fallback=klipper_fallback)
        heating = any(_finite(status[name]["target"]) != 0 for name in heaters)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise PrinterStateError() from exc
    if heating:
        raise HeaterOnError()
    if running:
        raise CommandRunningError()


def heater_targets(url: str, *, timeout: int = 5, urlopen: UrlOpenFn = urllib.request.urlopen) -> dict[str, float]:
    """Each heater's target, for saying which one keeps the printer busy; empty when Klipper can't say."""
    try:
        heaters = _query_objects(url, ("heaters",), timeout=timeout, urlopen=urlopen)["heaters"]["available_heaters"]
        if not isinstance(heaters, list) or not heaters:
            return {}
        status = _query_objects(url, tuple(heaters), timeout=timeout, urlopen=urlopen)
        return {name: _finite(status[name]["target"]) for name in heaters}
    except (InstallerError, KeyError, TypeError, ValueError):
        return {}


def ensure_klipper_idle(
    url: str,
    *,
    idle_seconds: float,
    timeout: int = 5,
    urlopen: UrlOpenFn = urllib.request.urlopen,
) -> None:
    """Raise unless Klipper is ready, nothing prints, every heater target is 0, and the toolhead has not moved for idle_seconds."""
    try:
        heaters = _query_objects(url, ("heaters",), timeout=timeout, urlopen=urlopen)["heaters"]["available_heaters"]
        if not isinstance(heaters, list) or not all(isinstance(name, str) and name for name in heaters):
            raise PrinterStateError()
        status = _query_objects(
            url,
            ("print_stats", "virtual_sdcard", "webhooks", "toolhead", *COMMAND_OBJECTS, *heaters),
            timeout=timeout,
            urlopen=urlopen,
        )
        if print_in_progress(status):
            raise ActivePrintError()
        if status["webhooks"]["state"] != "ready":
            raise PrinterStateError()
        heating = any(_finite(status[name]["target"]) != 0 for name in heaters)
        # Klipper advances print_time only for motion and timed commands, so this is how long the toolhead has been still.
        still_for = _finite(status["toolhead"]["estimated_print_time"]) - _finite(status["toolhead"]["print_time"])
        status["idle_timeout"]["state"]  # an answer without it says nothing about idleness
        running = command_running(status)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise PrinterStateError() from exc
    if heating or running or still_for < idle_seconds:
        raise KlipperBusyError()


def query_objects(url: str, names: tuple[str, ...], *, timeout: int = 5,
                  urlopen: UrlOpenFn = urllib.request.urlopen) -> dict:
    """Klipper's status of the named objects through Moonraker; raises PrinterStateError when it can't be read."""
    return _query_objects(url, names, timeout=timeout, urlopen=urlopen)


def _query_objects(url: str, names: tuple[str, ...], *, timeout: int, urlopen: UrlOpenFn,
                   klipper_fallback: bool = False) -> dict:
    parts = urllib.parse.urlsplit(url)
    query = "&".join(urllib.parse.quote(name, safe="") for name in names)
    try:
        with urlopen(urllib.parse.urlunsplit(parts._replace(query=query)), timeout=timeout) as response:
            status = json.load(response)["result"]["status"]
    except urllib.error.HTTPError as exc:
        # Moonraker answered; what it says about Klipper stands.
        raise PrinterStateError() from exc
    except (OSError, urllib.error.URLError) as exc:
        if not klipper_fallback:
            raise PrinterStateError() from exc
        try:
            status = _klipper_api("objects/query", {"objects": {name: None for name in names}}, timeout=timeout)["status"]
        except (OSError, ValueError, KeyError, TypeError) as fallback_exc:
            raise PrinterStateError() from fallback_exc
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise PrinterStateError() from exc
    if not isinstance(status, dict):
        raise PrinterStateError()
    return status


def _klipper_api(method: str, params: dict, *, timeout: float) -> dict:
    """One request on Klipper's API socket, as Moonraker sends them: JSON ended by 0x03. Raises OSError or ValueError
    when Klipper doesn't answer it."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        sock.connect(str(KLIPPER_API_SOCKET))
        sock.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\x03")
        deadline = time.monotonic() + timeout
        buffer = b""
        while True:
            while b"\x03" not in buffer:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Klipper didn't answer {method}")
                sock.settimeout(remaining)
                data = sock.recv(65536)
                if not data:
                    raise ConnectionError("Klipper closed its API socket")
                buffer += data
            raw, buffer = buffer.split(b"\x03", 1)
            message = json.loads(raw)
            if isinstance(message, dict) and message.get("id") == 1:
                result = message.get("result")
                if not isinstance(result, dict):
                    raise ValueError(f"Klipper refused {method}")
                return result


def _finite(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(value)
    return float(value)


def klipper_state(url: str, *, timeout: int = 5, urlopen: UrlOpenFn = urllib.request.urlopen,
                  klipper_fallback: bool = False) -> tuple[str, str]:
    """Klipper's state and state_message from Moonraker's /printer/info, or with klipper_fallback from Klipper's API
    socket when Moonraker doesn't answer; PrinterStateError when it can't be read."""
    from .process_restart import printer_info_url

    try:
        with urlopen(printer_info_url(url), timeout=timeout) as response:
            result = json.load(response)["result"]
    except urllib.error.HTTPError as exc:
        raise PrinterStateError() from exc
    except (OSError, urllib.error.URLError) as exc:
        if not klipper_fallback:
            raise PrinterStateError() from exc
        try:
            result = _klipper_api("info", {}, timeout=timeout)
        except (OSError, ValueError) as fallback_exc:
            raise PrinterStateError() from fallback_exc
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise PrinterStateError() from exc
    state = result.get("state") if isinstance(result, dict) else None
    if not isinstance(state, str) or not state:
        # QIDI's Moonraker can answer with a late reply to another request while Klipper starts.
        raise PrinterStateError()
    message = result.get("state_message")
    return state, message if isinstance(message, str) else ""


def ensure_klipper_ready(
    url: str,
    *,
    urlopen: UrlOpenFn = urllib.request.urlopen,
    wait_seconds: float = 0.0,
    sleep=time.sleep,
    clock=time.monotonic,
) -> None:
    """Raise unless Klipper reports ready. A Klipper still starting, or a state that can't be read, is read again for
    wait_seconds; error and shutdown stay until someone fixes them, so they raise KlipperNotReadyError at once."""
    deadline = clock() + wait_seconds
    while True:
        try:
            state, state_message = klipper_state(url, urlopen=urlopen)
        except PrinterStateError:
            state, state_message = None, ""
        if state == "ready":
            return
        if state in ("error", "shutdown") or clock() >= deadline:
            if state is None:
                raise PrinterStateError()
            raise KlipperNotReadyError(state, state_message)
        sleep(2.0)


def klipper_halted(url: str, *, urlopen: UrlOpenFn = urllib.request.urlopen,
                   printer_data_root: Path | None = None, shut_down: bool = True) -> bool:
    """Return True when Klipper isn't running normally and can't be printing, so an install over Valve Oil may repair it:
    Moonraker reports it stopped with an error, such as a config error, or shut down (unless not shut_down), or, given
    printer_data_root, nothing can reach it and it is failing to start (_failing_to_start)."""
    from .process_restart import ProcessRestartError, read_printer_info

    try:
        _, state = read_printer_info(url, urlopen=urlopen)
    except ProcessRestartError:
        state = None
    if state == "error" or (shut_down and state == "shutdown"):
        return True
    return printer_data_root is not None and _failing_to_start(printer_data_root, state)


def _failing_to_start(printer_data_root: Path, state: str | None, *, timeout: float = 5) -> bool:
    """Whether Klipper, in `state` by Moonraker or Klipper's API socket (None when neither answered), isn't ready and
    Valve Oil's launcher has started it several times in a row without it becoming ready (klipper_tree.failing_to_start).
    Such a Klipper never became ready since it last started, so it can't be printing; it may be Valve Oil's own Klipper
    that keeps it from starting. When nothing answered, Klipper's API socket is asked once more, as a Klipper that is
    printing answers it."""
    from . import klipper_tree

    if state == "ready" or not klipper_tree.failing_to_start(printer_data_root):
        return False
    if state is not None:
        return True
    try:
        _klipper_api("info", {}, timeout=timeout)
    except (OSError, ValueError):
        return True
    return False


def current_free_bytes(
    root: Path, disk_usage: DiskUsageFn = shutil.disk_usage
) -> int:
    usage = disk_usage(root)
    free = getattr(usage, "free", None)
    if free is None:
        free = usage[2]
    return int(free)


def ensure_sufficient_free_space(
    root: Path,
    required_bytes: int,
    *,
    disk_usage: DiskUsageFn = shutil.disk_usage,
) -> int:
    free = current_free_bytes(root, disk_usage=disk_usage)
    if free < required_bytes:
        raise FreeSpaceError()
    return free


def total_tree_size(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for item in path.rglob("*"):
        if item.is_file():
            total += item.stat().st_size
    return total


def file_size(path: Path) -> int:
    return path.stat().st_size if path.exists() and path.is_file() else 0


def required_free_bytes(
    *, backup_reserve: int, rollback_reserve: int, write_reserve: int
) -> int:
    subtotal = backup_reserve + rollback_reserve + write_reserve
    safety_margin = max(64 * 1024 * 1024, int(subtotal * 0.2))
    return subtotal + safety_margin
