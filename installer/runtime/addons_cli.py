from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import addons, messages
from .errors import InstallerError
from .locking import acquire
from .manifest import load_manifest
from .models import RuntimePaths
from .reporter import create_reporter
from .safety import ensure_no_recovery_sentinel
from .sudo import SudoError, authenticate_sudo, second_account

SYSTEM_ROOT_ENV = "VO_SYSTEM_ROOT"
DEFAULT_PRINTER_DATA_ROOT = Path("/home/qidi/printer_data")


def main(
    argv: list[str],
    *,
    paths: RuntimePaths,
    stream=None,
    input_stream=None,
    environ: dict[str, str],
    run=subprocess.run,
) -> int:
    parser = argparse.ArgumentParser(prog="addons.sh", description="Install, update, or remove Valve Oil add-ons.")
    parser.add_argument("action", choices=["list", "install", "update", "remove", "relink"])
    parser.add_argument("addon", nargs="?", help="Add-on id, such as octoeverywhere.")
    parser.add_argument("--server", help="relink: the server to link to, such as https://app.obico.io.")
    parser.add_argument("--json", action="store_true", help="list: print JSON.")
    parser.add_argument("--plain", action="store_true", help="Use plain text output.")
    parser.add_argument("--yes", action="store_true", help="Don't ask for a sudo password; fail instead.")
    parser.add_argument("--debug", action="store_true", help="Print debug events and tracebacks on failure.")
    args = parser.parse_args(argv)
    if (args.action == "list") == (args.addon is not None):
        parser.error("list takes no add-on; install, update, remove, and relink need one.")
    if args.server is not None and args.action != "relink":
        parser.error("--server is only for relink.")

    out = stream or sys.stdout
    manifest = load_manifest(paths.installer_root / "package.yaml")
    root = Path(environ.get(SYSTEM_ROOT_ENV, "/"))
    if args.action == "list":
        entries = addons.list_addons(manifest.addons, root=root, run=run)
        if args.json:
            print(json.dumps({"addons": entries}), file=out)
        else:
            for entry in entries:
                installed = entry["installed_version"] or "not installed"
                print(f"{entry['id']}: {entry['name']} {entry['available_version']} ({entry['state']}; installed: {installed})", file=out)
        return 0

    reporter = create_reporter(stream, prefer_plain=args.plain, bundle_root=paths.bundle_root, environ=environ, debug=args.debug)
    try:
        if args.addon not in addons.DEFINITIONS or (args.action != "remove" and (manifest.addons is None or manifest.addons.find(args.addon) is None)):
            raise addons.AddonError(f"Unknown add-on: {args.addon}")
        with acquire(paths.lock_path):
            ensure_no_recovery_sentinel(paths.recovery_sentinel_path)
            if args.action != "remove":
                _ensure_not_printing(paths.moonraker_url)
            try:
                sudo_password = authenticate_sudo(
                    run=run,
                    environ=environ,
                    reporter=reporter,
                    input_stream=None if args.yes else (input_stream or sys.stdin),
                )
            except SudoError as exc:
                command, account = f"~/valve-oil/addons.sh {args.action} {args.addon}", second_account()
                if exc.message == messages.AUTO_UPDATE_SUDO_FAILED:
                    raise addons.AddonError(
                        "sudo didn't accept the printer's default password. Run "
                        f"{command} over SSH and enter it there."
                    ) from exc
                if account is not None and exc.message == messages.SUDO_SECOND_ACCOUNT_FAILED.format(account=account):
                    raise addons.AddonError(messages.ADDON_SUDO_SECOND_ACCOUNT_FAILED.format(
                        account=account, command=command)) from exc
                # Neither account can run sudo: no password entered over SSH would do.
                raise addons.AddonError(exc.message) from exc
            for failure in addons.move_earlier_addons(root=root, sudo_password=sudo_password, run=run, status=reporter.status):
                raise addons.AddonError(f"Could not move an add-on to {addons.ROOT}. {failure}")
            if args.action == "relink":
                addons.relink_addon(args.addon, server=args.server, root=root, sudo_password=sudo_password, run=run, status=reporter.status)
            elif args.action == "remove":
                if not addons.remove_addon(args.addon, root=root, sudo_password=sudo_password, run=run, status=reporter.status):
                    reporter.status(f"{addons.DEFINITIONS[args.addon].name} is not installed.")
            else:
                if args.action == "update" and addons.read_marker(args.addon, root=root) is None:
                    raise addons.AddonError(f"{addons.DEFINITIONS[args.addon].name} is not installed.")
                addons.install_addon(
                    args.addon,
                    spec=manifest.addons,
                    installer_root=paths.installer_root,
                    root=root,
                    sudo_password=sudo_password,
                    run=run,
                    status=reporter.status,
                )
    except (InstallerError, OSError) as exc:
        reporter.emit_error(exc)
        return 1
    return 0


def _ensure_not_printing(moonraker_url: str, *, urlopen=urllib.request.urlopen) -> None:
    """Refuse while a print is running or paused, or Klipper is running G-code, such as a calibration, which
    idle_timeout reports as "Printing": building an add-on's environment takes the CPU and memory those need. A heater
    that is on doesn't count. A stopped Moonraker or Klipper can't be printing, so an unknown state doesn't block.
    rust/vo-services/src/addons/mod.rs busy_state reads the same answer the same way."""
    base = moonraker_url.split("?", 1)[0]
    try:
        with urlopen(f"{base}?print_stats=state&idle_timeout=state", timeout=5) as response:
            status = json.load(response)["result"]["status"]
        print_stats, idle_timeout = (status.get(name) or {} for name in ("print_stats", "idle_timeout"))
        busy = print_stats.get("state") in {"printing", "paused"} or idle_timeout.get("state") == "Printing"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return
    if busy:
        raise addons.AddonError("Add-ons can be installed, updated, or relinked only while the printer isn't printing or calibrating.")


def maybe_update_installed_addons(*, paths: RuntimePaths, manifest, reporter, input_stream, environ: dict[str, str], run) -> None:
    """After install or update, bring installed add-ons to this package's pinned builds; failures only warn."""
    root = Path(environ.get(SYSTEM_ROOT_ENV, "/"))
    if not _host_allowed(paths, environ) or not (addons.installed_addon_ids(root=root) or addons.earlier_addon_ids(root=root)):
        return
    try:
        sudo_password = authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)
    except SudoError:
        reporter.line("Warning: add-ons were not updated because sudo failed; run ~/valve-oil/addons.sh update <id>.")
        return
    for failure in addons.move_earlier_addons(root=root, sudo_password=sudo_password, run=run, status=reporter.status):
        reporter.line(f"Warning: add-on not moved to {addons.ROOT}. {failure}")
    failures = addons.update_installed_addons(
        spec=manifest.addons,
        installer_root=paths.installer_root,
        root=root,
        sudo_password=sudo_password,
        run=run,
        status=reporter.status,
    )
    for failure in failures:
        reporter.line(f"Warning: add-on not updated. {failure}")


def stop_addons_for_memory(*, paths: RuntimePaths, reporter, input_stream, environ: dict[str, str], run) -> bool:
    """For an install short of memory: stop the add-ons that can wait until it ends. Whether any stopped."""
    root = Path(environ.get(SYSTEM_ROOT_ENV, "/"))
    if not _host_allowed(paths, environ) or not any(addons.read_marker(addon_id, root=root) is not None
                                                    for addon_id in addons.MEMORY_STOPPABLE):
        return False
    try:
        sudo_password = authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)
    except SudoError:
        return False
    return bool(addons.stop_for_memory(root=root, sudo_password=sudo_password, run=run, status=reporter.status))


def start_addons_stopped_for_memory(*, paths: RuntimePaths, reporter, input_stream, environ: dict[str, str],
                                    run) -> None:
    """Start the add-ons an install stopped for memory, this one or one that was stopped partway; failures only warn."""
    root = Path(environ.get(SYSTEM_ROOT_ENV, "/"))
    if not _host_allowed(paths, environ) or not addons.stopped_for_memory(root=root):
        return
    try:
        sudo_password = authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)
    except SudoError:
        reporter.line("Warning: add-ons stopped for the update were not started because sudo failed; restart the "
                      "printer to start them.")
        return
    for failure in addons.start_stopped_for_memory(root=root, sudo_password=sudo_password, run=run,
                                                   status=reporter.status):
        reporter.line(f"Warning: add-on not started. {failure}")


def maybe_remove_addons(*, paths: RuntimePaths, reporter, input_stream, environ: dict[str, str], run) -> None:
    """Uninstall removes every package-owned add-on; failures only warn."""
    root = Path(environ.get(SYSTEM_ROOT_ENV, "/"))
    if not _host_allowed(paths, environ):
        return
    if (
        not addons.installed_addon_ids(root=root)
        and not addons.earlier_addon_ids(root=root)
        and not any(addons.unit_owned(d, root=root) for d in addons.DEFINITIONS.values())
    ):
        return
    try:
        sudo_password = authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)
    except SudoError:
        reporter.line("Warning: add-ons were not removed because sudo failed; run ~/valve-oil/addons.sh remove <id> first.")
        return
    for failure in addons.remove_all_addons(root=root, sudo_password=sudo_password, run=run, status=reporter.status):
        reporter.line(f"Warning: add-on not removed. {failure}")


def _host_allowed(paths: RuntimePaths, environ: dict[str, str]) -> bool:
    # As for the host optimizations: an install against another printer_data, such as a test or dev run, leaves the
    # host's add-ons alone unless a system root is given.
    return SYSTEM_ROOT_ENV in environ or paths.printer_data_root == DEFAULT_PRINTER_DATA_ROOT
