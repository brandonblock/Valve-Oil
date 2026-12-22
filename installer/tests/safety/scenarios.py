"""The lifecycle operations the crash-point check runs, and the scenarios that put them on a printer.

A `Scenario` is an operation on one printer from one start state, and what the operator runs next:

    Scenario(operation="install", printer="max4", start="stock", run=install, next_run=install)

`run` and `next_run` take a `Run`: the fake printer (start_states.Printer) and the `run` the installer passes its
host commands to (installer/tests/host/commands.py HostCommands, recording into the crash recorder). An operation
calls the installer the way its entry point does, with the test stand-ins for Moonraker and the host's commands, and
lets an installer error out: the crash runner treats an operation that ends in an error as one that stopped there.
`next_run` must finish, or refuse with an InstallerError that names a documented recovery (`RECOVERIES`), which then
finishes (S1.5). A refusal that names none fails S1.5.

An operation that refuses a start state by design catches its refusal (`refusing`), checks that the refusal names the
documented recovery, and ends there; the scenario's next run is that recovery, which must finish. A refusal that
doesn't name it ends the operation with an error, which fails the run without a cut.

The operator (`Operator`) answers yes to each question, the first backup to the restore's, RESTORE to its
confirmation, and types the printer's password (start_states.Printer.password) when asked for one.

`flashes_boards` marks a scenario that writes a board's firmware, which S1.7 checks. `boot_hooks` replaces a boot
step (boot.py `STEPS`) for a scenario whose boot needs its own stand-ins, such as the THR's serial link for a rescue.

The run list. `scenarios()` runs every operation in `OPERATIONS` on every printer from every start state in
openspec/contracts/safety/start-states.yaml that the state is on, except the pairs in `NOT_RUN`, each with the reason
the operator can't reach it. Adding an operation: write its function here and add it to `OPERATIONS` with its next
run. A scenario's id, `<operation>-<printer>-<start>`, is what replay ids and known.yaml name.
"""
from __future__ import annotations

import hashlib
import io
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from installer.runtime import file_digest, install_screen, progress, sudo
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.errors import InstallerError
from installer.runtime.models import SystemOptimizationCliOptions
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.system_optimizations import recover_pending_system_optimization
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import REPO_ROOT, moonraker_urlopen
from installer.tests.safety import start_states
from installer.tests.safety.start_states import FIRMWARE, Printer

PRINTERS = start_states.PRINTERS


@dataclass
class Run:
    """One run of the installer on a printer: what it ran with, and what it said."""

    printer: Printer
    host: Callable
    output: io.StringIO = field(default_factory=io.StringIO)

    @property
    def reporter(self) -> PlainReporter:
        return PlainReporter(self.output)

    def urlopen(self):
        return moonraker_urlopen(saved_variables_path=self.printer.paths.config_root / "saved_variables.cfg")


class Operator:
    """The operator at the terminal: yes to each question, the newest backup to the restore's list and RESTORE to its
    confirmation, and the printer's password when the installer asks for one."""

    def __init__(self, run: Run) -> None:
        self.run = run

    def readline(self) -> str:
        lines = self.run.output.getvalue().rstrip("\n").splitlines()
        last = lines[-1] if lines else ""
        if "password" in last.lower():
            return (self.run.printer.password or "") + "\n"
        if "Select a backup number" in last:
            return "1\n"
        if "Type RESTORE" in last:
            return "RESTORE\n"
        return "Y\n"

    def isatty(self) -> bool:
        return False


def new_process() -> None:
    """Forget what an earlier run kept in this process, as a new process of the installer starts without it."""
    sudo._entered = sudo._through = sudo._helper = None
    install_screen._held, install_screen._marker = False, None
    progress._run = None
    file_digest._digests = None


def _host(run: Run):
    """The stand-ins under any wrapper an operation put around them."""
    host = run.host
    while isinstance(host, (_Updates, _FirmwareUnit)):
        host = host.host
    return host


class _AsRoot:
    """A run that starts as root through systemd-run, as the hourly check and Update now do: sudo asks for no
    password (docs/install.md, "The qidi password")."""

    def __init__(self, run: Run) -> None:
        self.host = _host(run)

    def __enter__(self):
        self.saved, self.host.as_root = getattr(self.host, "as_root", False), True
        return self

    def __exit__(self, *exc) -> None:
        self.host.as_root = self.saved


def _start(run: Run, paths=None) -> None:
    """What every command-line run does first (installer/runtime/cli.py): the earlier names moved, and a system change
    an earlier run left recovered."""
    from installer.runtime import earlier_names

    new_process()
    printer = run.printer
    paths = paths or printer.paths
    earlier_names.migrate_when_free(paths)
    recover_pending_system_optimization(paths=paths, manifest=printer.manifest, reporter=run.reporter,
                                        input_stream=Operator(run), environ=printer.env, run=run.host,
                                        urlopen=run.urlopen())


def _ask_password(run: Run) -> None:
    """What the command line's first privileged step does on a printer whose password the operator changed (the boot
    path check, the board reads, or the screen's hold): ask for it once, for every later step of the run."""
    printer = run.printer
    if printer.password not in (None, start_states.PRINTER_PASSWORD, start_states.SECOND_PASSWORD):
        sudo.authenticate_sudo(run=run.host, environ=printer.env, reporter=run.reporter, input_stream=Operator(run))


def _update_folder(run: Run, environ, input_stream) -> None:
    """What the command line does before an install, uninstall, or restore: QIDI's update folder put back when QIDI's
    Offline Update emptied it (update_folder.restore_for_run)."""
    from installer.runtime import update_folder

    printer = run.printer
    update_folder.restore_for_run(printer.paths, printer.manifest, reporter=run.reporter, environ=environ,
                                  input_stream=input_stream, run=run.host, urlopen=run.urlopen())


def _install(run: Run, *, environ, input_stream, host=None, hold_screen: bool = True,
             firmware_update: bool = False) -> None:
    """The command line's install (cli.py): the update folder put back, the install with the touchscreen held
    (install_screen.held; the USB drive's front end holds it itself), and Valve Oil's copy of QIDI's update folder
    refreshed at the end. Nothing is drawn: the framebuffer isn't the fake printer's.

    `firmware_update`: as `./install.sh` runs it, a QIDI firmware update an earlier run recorded is followed or
    continued first, and on a firmware this release updates from the install starts the firmware update, which then
    does the rest (`_FirmwareUnit`). The boards are read for it only then: the stand-ins have no board tools, and an
    install that has no firmware update to start reads nothing else from them."""
    from contextlib import nullcontext

    from installer.runtime import firmware_update as update, install_screen
    from installer.runtime.cli import _refresh_update_folder_copy

    printer = run.printer
    host = host or run.host
    unit = _FirmwareUnit(run, host) if firmware_update else None
    if unit is not None:
        code = update.report_or_attach(paths=unit.paths, reporter=run.reporter, environ=environ,
                                       input_stream=input_stream, run=unit, sleep=unit.clock.sleep, clock=unit.clock,
                                       urlopen=unit.urlopen)
        if code is not None:
            if code:
                raise InstallerError(_last_line(run))
            return
        host = unit
    _update_folder(run, environ, input_stream)
    screen = install_screen.held(paths=printer.paths, reporter=run.reporter, environ=environ,
                                 input_stream=input_stream, run=host, urlopen=run.urlopen(),
                                 draw=lambda *args, **kwargs: True, progress_screen=False) \
        if hold_screen else nullcontext()
    with screen:
        if unit is not None:
            started = unit.start(environ)
            if started is not None and started.handled:
                if started.state == update.FAILED:
                    raise InstallerError(started.message or _last_line(run))
                return
        run_install(printer.paths, printer.manifest, run.reporter, urlopen=run.urlopen(), environ=environ,
                    system_options=SystemOptimizationCliOptions(), auto_updates=None, run=host,
                    input_stream=input_stream)
        if unit is not None:
            from installer.runtime import install_flow

            install_flow.clear_pending_answers(printer.paths)
    _refresh_update_folder_copy(printer.paths, printer.manifest, run.reporter)


def _last_line(run: Run) -> str:
    lines = run.output.getvalue().strip().splitlines()
    return lines[-1] if lines else "the install stopped"


def install(run: Run) -> None:
    """`./install.sh --yes` as the operator runs it: system optimizations on, automatic updates as they were, and on a
    firmware this release updates from, QIDI's firmware update."""
    _start(run)
    _ask_password(run)
    _install(run, environ=run.printer.env, input_stream=Operator(run), firmware_update=True)


def install_for_current_firmware(run: Run) -> None:
    """An install that doesn't start QIDI's firmware update, as one where it couldn't start, or an earlier release's
    for a firmware that was then its target."""
    _start(run)
    _ask_password(run)
    _install(run, environ=run.printer.env, input_stream=Operator(run))


def uninstall(run: Run) -> None:
    """`./install.sh --uninstall`, answering yes."""
    _start(run)
    _ask_password(run)
    printer = run.printer
    compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
    _update_folder(run, printer.env, Operator(run))
    run_uninstall(printer.paths, printer.manifest, compatibility, run.reporter, input_stream=Operator(run),
                  urlopen=run.urlopen(), environ=printer.env, run=run.host)


def migrate(run: Run) -> None:
    """The move from the tltg names, which every command-line run and the add-ons command make first
    (earlier_names.migrate_when_free), alone, as an add-ons run or a run stopped right after it leaves it."""
    from installer.runtime import earlier_names

    new_process()
    earlier_names.migrate_when_free(run.printer.paths)


def restore(run: Run) -> None:
    """`./restore.sh`, choosing the newest backup and confirming."""
    from installer.runtime.restore_helper import run_restore_helper

    _start(run)
    printer = run.printer
    _update_folder(run, printer.env, Operator(run))
    run_restore_helper(printer.paths, printer.manifest, input_stream=Operator(run), reporter=run.reporter,
                       urlopen=run.urlopen(), run=run.host, environ=printer.env)


# ---- updates ----------------------------------------------------------------------------------------------------------


class _Response(io.BytesIO):
    def __init__(self, data: bytes, url: str) -> None:
        super().__init__(data)
        self.url = url

    def geturl(self) -> str:
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _release_urlopen(run: Run):
    """Moonraker's stand-in, with this checkout's release (start_states.release) as the latest one published."""
    _bundle, archive = start_states.release()
    moonraker = run.urlopen()

    def urlopen(request, *args, **kwargs):
        url = request if isinstance(request, str) else request.full_url
        if url.endswith(".tar.gz"):
            return _Response(archive.read_bytes(), url)
        if url.endswith(".sha256"):
            return _Response(Path(f"{archive}.sha256").read_bytes(), url)
        return moonraker(request, *args, **kwargs)

    return urlopen


class _Updates:
    """`run` for an update: the stand-ins, with the release's `sh install.sh` that the update starts run in this
    process as the installer run it is, with the update's environment."""

    def __init__(self, run: Run) -> None:
        self.run = run
        self.host = run.host

    def __getattr__(self, name):
        return getattr(self.host, name)

    def __call__(self, command, **kwargs):
        from installer.runtime import auto_update

        argv = [os.fspath(part) for part in command]
        if argv[:1] in (["/bin/sh"], ["sh"]) and len(argv) > 1 and argv[1].endswith("/install.sh"):
            env = kwargs.get("env") or {}
            passed = {name: env[name] for name in (auto_update.KIND_ENV, auto_update.LOCK_HELD_ENV,
                                                   auto_update.STATE_POINTER_READER_ENV,
                                                   auto_update.FAILURE_FILE_ENV) if name in env}
            child = Run(self.run.printer, self.host, self.run.output)
            try:
                _start(child)
                printer = child.printer
                _install(child, environ={**printer.env, **passed}, input_stream=None, host=self.host)
            except InstallerError as exc:
                auto_update.record_installer_failure(printer.paths, {**printer.env, **passed}, exc.message)
                return subprocess.CompletedProcess(argv, 1, "", exc.message)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return self.host(command, **kwargs)


def auto_update(run: Run) -> None:
    """The hourly check from the installed bundle (~/valve-oil) on a printer the operator turned automatic updates on for, with this release
    published: it downloads it, swaps it into ~/valve-oil, and runs its install.sh. It starts as root."""
    from installer.runtime import auto_update as module

    printer = run.printer
    paths = printer.paths_from(printer.bundle)
    _start(run, paths)
    with _AsRoot(run):
        if not module.auto_update_enrolled(paths):
            module.enable_auto_updates(paths=paths, reporter=run.reporter, environ=printer.env)
        _bundle, archive = start_states.release()
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        module.run_auto_update_check(paths=paths, reporter=run.reporter, environ=printer.env,
                                     urlopen=_release_urlopen(run), run=_Updates(run), enrolled=True,
                                     latest=(checksum, _published(printer)))


def _published(printer) -> str:
    """The version the release feed names: one build after the installed release, so the check installs it."""
    *head, last = printer.manifest.package.version.split(".")
    return ".".join([*head, str(int(last) + 1)])


def update_now(run: Run) -> None:
    """Update now in Valve Oil UI, which the status service starts as root from ~/valve-oil."""
    from installer.runtime.update_now import run_update_now

    printer = run.printer
    paths = printer.paths_from(printer.bundle)
    _start(run, paths)
    with _AsRoot(run):
        run_update_now(paths=paths, reporter=run.reporter, environ=printer.env, urlopen=_release_urlopen(run),
                       run=_Updates(run))


def usb_install(run: Run) -> None:
    """The USB drive's install: the hand-off package's postinst has copied the drive's bundle to the cache, and the
    launcher (installer/usb/launch.sh) unpacks it into ~/valve-oil, run by the printer's sh, before it starts the
    installer's USB mode, which installs as `./install.sh` does from the touchscreen."""
    from installer.runtime import qidi_package
    from installer.runtime.cli import USB_ORIGIN_ENV
    from installer.tests.safety import shell

    printer = run.printer
    host = _host(run)
    _bundle, archive = start_states.release()
    cache = printer.root / start_states.HOME / ".cache/valve-oil/usb"
    if host(["mkdir", "-p", str(cache)]).returncode or host(["cp", str(archive), str(cache / "valve-oil.tar.gz")]
                                                           ).returncode:
        raise InstallerError("the hand-off package couldn't copy the bundle from the drive")
    home = printer.root / start_states.HOME
    env = {"HOME_DIR": str(home), "INSTALL_DIR": str(printer.bundle), "BUNDLE_SHA256":
           hashlib.sha256(archive.read_bytes()).hexdigest(), "OWNER": f"{os.getuid()}:{os.getgid()}",
           "USER_NAME": "qidi", "LOG": str(printer.root / "tmp/valve-oil-usb-handoff.log"),
           "RUN_DIR": str(printer.root / "run/valve-oil-usb"), "SUDOERS_DIR": str(printer.root / "etc/sudoers.d"),
           "TMPFILES_DIR": str(printer.root / "etc/tmpfiles.d"), "DRIVE": ""}
    unpacked = shell.run_function(shell.launch_script(), "unpack_bundle", run.host, root=printer.root, env=env)
    if unpacked.returncode:
        raise InstallerError(f"the USB launcher stopped: {(unpacked.stdout + unpacked.stderr).strip()[-300:]}")
    _start(run)
    usb_env = {**printer.env, qidi_package.USB_DRIVE_ENV: str(printer.root / "media/usb"), USB_ORIGIN_ENV: "1"}
    # The launcher's sudoers drop-in lets the printer's user run sudo without a password for the unit's life.
    with _AsRoot(run):
        _install(run, environ=usb_env, input_stream=None, hold_screen=False)


# ---- QIDI's firmware update -------------------------------------------------------------------------------------------


class _Clock:
    """time.monotonic and time.sleep for a run that waits: each sleep moves the clock on at once."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _disk_usage(path):
    """shutil.disk_usage of a printer with room for the firmware update, as the fake printer's files are small."""
    import shutil

    return shutil._ntuple_diskusage(total=32 << 30, used=8 << 30, free=24 << 30)


def _boards_urlopen(run: Run):
    """Moonraker's stand-in, with Klipper reporting the THR and the mainboard on the images this release pins for
    them (board_images.pinned_board_image), as Valve Oil's install leaves them."""
    import urllib.parse

    from installer.runtime.board_images import managed_boards, pinned_board_image
    from installer.tests.helpers import _JsonResponse

    printer = run.printer
    spec = next(item for item in printer.manifest.printers if item.id == printer.printer)
    managed = managed_boards(REPO_ROOT, spec)
    versions = {name: pinned_board_image(REPO_ROOT, spec, kind).version
                for kind, name in (("thr", "mcu THR"), ("mcu", "mcu")) if kind in managed}
    moonraker = run.urlopen()

    def urlopen(request, *args, **kwargs):
        url = request if isinstance(request, str) else request.full_url
        query = urllib.parse.urlsplit(url).query
        if query.endswith("=mcu_version"):
            names = [urllib.parse.unquote(part.split("=", 1)[0]) for part in query.split("&")]
            return _JsonResponse({"result": {"status": {name: {"mcu_version": versions[name]} for name in names
                                                        if name in versions}}})
        return moonraker(request, *args, **kwargs)

    return urlopen


def _qidi_mirror(run: Run):
    """This project's mirror of QIDI's packages, which serves the stand-in of the target firmware's package
    (start_states.qidi_package) at its URL."""
    import urllib.error

    printer = run.printer
    spec = next(item for item in printer.manifest.printers if item.id == printer.printer)

    def urlopen(request, timeout=60):
        url = request if isinstance(request, str) else request.full_url
        if url != spec.target_firmware.url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        archive, _files, _modules, _klipper = start_states.qidi_package(printer.printer)
        return _Response(archive.read_bytes(), url)

    return urlopen


def _command_argv(command) -> list[str]:
    """The command as the printer runs it, without `sudo -S -p ""` or `su <account> -c` (as HostCommands reads it)."""
    import shlex

    argv = [os.fspath(part) for part in command]
    if argv[:1] == ["su"] and len(argv) == 4 and argv[2] == "-c":
        argv = shlex.split(argv[3])
    if argv[:4] == ["sudo", "-S", "-p", ""]:
        argv = argv[4:]
    return argv


def _process_state() -> tuple:
    return (sudo._entered, sudo._through, sudo._helper, install_screen._held, install_screen._marker, progress._run,
            file_digest._digests)


def _set_process_state(state: tuple) -> None:
    (sudo._entered, sudo._through, sudo._helper, install_screen._held, install_screen._marker, progress._run,
     file_digest._digests) = state


class _FirmwareUnit:
    """`run` for an install that may start QIDI's firmware update: the stand-ins, with vo-firmware-update.service's
    start run in this process as the unit runs it (`run_unit`), and the installer run the unit's install step starts
    (bootstrap.py install) run in this process as that run (`_install_in_firmware_update`). Each is a process of its
    own on the printer, so each starts without what this process kept, and this process gets it back after."""

    def __init__(self, run: Run, host=None) -> None:
        self.run = run
        self.host = host or _host(run)
        self.clock = _Clock()
        self.urlopen = _boards_urlopen(run)
        self.paths = run.printer.paths_from(run.printer.bundle)

    def __getattr__(self, name):
        return getattr(self.host, name)

    def __call__(self, command, **kwargs):
        from installer.runtime import firmware_update

        argv = _command_argv(command)
        if argv == ["systemctl", "start", "--no-block", firmware_update.UNIT]:
            if not self.run.printer.host(f"/etc/systemd/system/{firmware_update.UNIT}").is_file():
                return subprocess.CompletedProcess(argv, 5, "", f"Failed to start {firmware_update.UNIT}: Unit "
                                                                f"{firmware_update.UNIT} not found.\n")
            result = self.host(command, **kwargs)
            if not result.returncode:
                run_unit(self.run.printer, self.host)
            return result
        if len(argv) == 7 and argv[1:3] == ["-I", "-S"] and argv[3].endswith("/installer/runtime/bootstrap.py") \
                and argv[4:] == ["install", "--yes", "--plain"]:
            return self._installer(argv, kwargs)
        return self.host(command, **kwargs)

    def start(self, environ):
        """What the command line's install does before it installs on a firmware this release updates from (cli.py
        `_install_held`): the boards read, the answers kept for the firmware update's install, and the update started.
        None when the printer's firmware needs no update."""
        from installer.runtime import firmware_update, install_flow
        from installer.runtime.auto_update import KIND_ENV
        from installer.runtime.board_firmware import board_preflight

        printer = self.run.printer
        plan = firmware_update.firmware_update_plan(self.paths, manifest=printer.manifest, urlopen=self.urlopen,
                                                    disk_usage=_disk_usage, environ=environ)
        if not plan.needed:
            return None
        _spec, admission = board_preflight(paths=printer.paths, reporter=self.run.reporter, manifest=printer.manifest,
                                           input_stream=None, environ=environ, run=self, urlopen=self.urlopen,
                                           sleep=self.clock.sleep, clock=self.clock)
        install_flow.save_pending_answers(printer.paths, install_flow.Answers())
        return firmware_update.start_firmware_update(
            paths=self.paths, reporter=self.run.reporter, manifest=printer.manifest, admission=admission,
            kind=environ.get(KIND_ENV) or "install", environ=environ, input_stream=None, run=self,
            urlopen=self.urlopen, mirror_urlopen=_qidi_mirror(self.run), sleep=self.clock.sleep, clock=self.clock,
            disk_usage=_disk_usage)

    def _installer(self, argv, kwargs):
        from installer.runtime import safety
        from installer.runtime.auto_update import KIND_ENV, LOCK_HELD_ENV, STATE_POINTER_READER_ENV

        printer = self.run.printer
        if not printer.host(argv[3]).is_file():
            return subprocess.CompletedProcess(argv, 2, "", f"python: can't open file '{argv[3]}'\n")
        env = kwargs.get("env") or {}
        passed = {name: env[name] for name in (LOCK_HELD_ENV, STATE_POINTER_READER_ENV, KIND_ENV,
                                               safety.FIRMWARE_UPDATE_RUN_ENV) if name in env}
        child = Run(printer, self.host)
        saved = _process_state()
        code = 0
        try:
            new_process()
            _install_in_firmware_update(child, {**printer.env, **passed}, self)
        except InstallerError as exc:
            child.output.write(exc.message + "\n")
            code = 1
        finally:
            _set_process_state(saved)
        out = kwargs.get("stdout")
        if out is not None and hasattr(out, "write"):
            out.write(child.output.getvalue())
            out.flush()
        return subprocess.CompletedProcess(argv, code, child.output.getvalue(), "")


def _install_in_firmware_update(run: Run, environ, unit: _FirmwareUnit) -> None:
    """bootstrap.py install --yes --plain as the firmware update's install step runs it (cli.py, in a firmware update):
    the boards read, and Valve Oil installed for the new firmware with the answers the session kept, the boards
    brought to their pinned images, and the answers cleared."""
    from installer.runtime import install_flow, install_screen
    from installer.runtime.board_firmware import board_preflight, deliver_board_firmware
    from installer.runtime.cli import _refresh_update_folder_copy

    printer = run.printer
    from installer.runtime import earlier_names

    earlier_names.migrate_when_free(printer.paths)
    recover_pending_system_optimization(paths=printer.paths, manifest=printer.manifest, reporter=run.reporter,
                                        input_stream=None, environ=environ, run=unit, urlopen=run.urlopen())
    _update_folder(run, environ, None)
    with install_screen.held(paths=printer.paths, reporter=run.reporter, environ=environ, input_stream=None, run=unit,
                             urlopen=run.urlopen(), draw=lambda *args, **kwargs: True, progress_screen=False):
        spec, admission = board_preflight(paths=printer.paths, reporter=run.reporter, manifest=printer.manifest,
                                          input_stream=None, environ=environ, run=unit, urlopen=unit.urlopen,
                                          sleep=unit.clock.sleep, clock=unit.clock)
        answers = install_flow.load_pending_answers(printer.paths)
        run_install(printer.paths, printer.manifest, run.reporter, urlopen=run.urlopen(), environ=environ,
                    system_options=SystemOptimizationCliOptions(), auto_updates=answers.auto_updates, run=unit,
                    input_stream=None)
        deliver_board_firmware(paths=printer.paths, reporter=run.reporter, manifest=printer.manifest, printer=spec,
                               admission=admission, environ=environ, input_stream=None, run=unit,
                               urlopen=unit.urlopen, sleep=unit.clock.sleep, clock=unit.clock)
        install_flow.clear_pending_answers(printer.paths)
    _refresh_update_folder_copy(printer.paths, printer.manifest, run.reporter)


def run_unit(printer, host) -> int:
    """vo-firmware-update.service's run (firmware_update.main): bootstrap.py firmware-update --plain from ~/valve-oil,
    as root, its output in the update's log, with the stand-ins for what it reaches. It's a process of its own, which
    ends with the unit inactive."""
    from installer.runtime import firmware_update, safety
    from installer.runtime.reporter import PlainReporter

    run = Run(printer, host)
    unit = _FirmwareUnit(run, host)
    paths = unit.paths
    saved, saved_env = _process_state(), os.environ.get(safety.FIRMWARE_UPDATE_RUN_ENV)
    try:
        new_process()
        log = firmware_update.log_path(paths)
        log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _AsRoot(run), log.open("a", encoding="utf-8") as handle:
            return firmware_update.run_firmware_update(
                paths=paths, reporter=PlainReporter(handle), environ=printer.env, manifest=printer.manifest,
                run=unit, urlopen=unit.urlopen, mirror_urlopen=_qidi_mirror(run), sleep=unit.clock.sleep,
                clock=unit.clock, draw=lambda *args, **kwargs: True, disk_usage=_disk_usage, log=handle,
                resolve_usb=lambda serial: None, sync=lambda: os.sync())
    finally:
        _set_process_state(saved)
        if saved_env is None:
            os.environ.pop(safety.FIRMWARE_UPDATE_RUN_ENV, None)
        else:
            os.environ[safety.FIRMWARE_UPDATE_RUN_ENV] = saved_env
        stand_ins = _host(run)
        state = stand_ins.service_state(firmware_update.UNIT)
        state["active"] = "inactive"
        stand_ins.write_service_state(firmware_update.UNIT, state)


def boot_firmware_update(boot) -> None:
    """The boot's firmware-update step (boot.step_firmware_update), with its stand-ins: the unit, enabled with its
    record, runs as at boot, without a session's request, when the program it names is there and whole."""
    import shlex

    from installer.runtime import firmware_update
    from installer.tests.host.commands import HostCommands

    unit = boot.host(f"/etc/systemd/system/{firmware_update.UNIT}")
    try:
        start = next(line.split("=", 1)[1] for line in unit.read_text(encoding="utf-8").splitlines()
                     if line.startswith("ExecStart="))
        program = boot.host(shlex.split(start)[3])
        compile(program.read_bytes(), str(program), "exec")
    except (OSError, StopIteration, IndexError, ValueError, SyntaxError) as exc:
        boot.report.log.append(f"firmware update: {firmware_update.UNIT} can't start ({type(exc).__name__})")
        return
    code = run_unit(boot.printer, HostCommands(boot.printer.root))
    boot.report.log.append(f"firmware update: {firmware_update.UNIT} ran at boot and exited {code}")


# ---- refusals by design -----------------------------------------------------------------------------------------------


class RefusalWithoutRecovery(Exception):
    """An operation refused a start state by design without naming the recovery the docs give."""


def refusing(operation: Callable[[Run], None], recovery: str) -> Callable[[Run], None]:
    """`operation`, which refuses its start state by design: its InstallerError must name `recovery`, the documented
    way on (S1.5), and then ends the operation."""

    def refused(run: Run) -> None:
        try:
            operation(run)
        except InstallerError as exc:
            if recovery not in exc.message:
                raise RefusalWithoutRecovery(f"{operation.__name__} refused without naming {recovery}: "
                                             f"{exc.message}") from exc
            run.output.write(f"refused as designed: {exc.message}\n")

    refused.__name__ = operation.__name__
    return refused


# ---- the run list ------------------------------------------------------------------------------------------------------


# Each operation, and what the operator runs after it.
OPERATIONS: dict[str, tuple[Callable[[Run], None], Callable[[Run], None]]] = {
    "install": (install, install),
    "auto_update": (auto_update, auto_update),
    "update_now": (update_now, update_now),
    "uninstall": (uninstall, uninstall),
    "restore": (restore, restore),
    "usb_install": (usb_install, usb_install),
    "migrate": (migrate, install),
    "firmware_update": (install, install),
}
# The QIDI firmware an operation starts on, when it isn't the printer's newest (start_states.FIRMWARE): a firmware
# update starts on the newest firmware this release updates the printer from. It isn't run on a printer this release
# updates from none, which has no firmware update.
STARTS_ON: dict[str, Callable[[str], str | None]] = {"firmware_update": start_states.update_from}
# Operations an operator can't start from a start state, with why. They aren't run.
NOT_RUN: dict[tuple[str, str], str] = {
    ("auto_update", "stock"): "the hourly check is installed by Valve Oil",
    ("auto_update", "no_sudo"): "the hourly check is installed by Valve Oil",
    ("update_now", "stock"): "Update now is in Valve Oil UI, which Valve Oil installs",
    ("update_now", "no_sudo"): "Update now is in Valve Oil UI, which Valve Oil installs",
}
# Operations that refuse a start state by design, and the recovery their refusal must name (S1.5).
REFUSALS: dict[tuple[str, str], str] = {}
# Operations an operator can start from a start state that the check doesn't run yet, with what it lacks for them.
# Each is a gap in what the check covers, which openspec/contracts/safety/README.md lists.
NOT_COVERED: dict[tuple[str, str], str] = {
    ("firmware_update", "stock"): "a new install reads every board, and the update brings the THR to Valve Oil's "
                                  "image, and the stand-ins have no board tools to read or flash a board with",
    # QIDI's package removed the installed state, so the next install is a new one to the boards' admission.
    ("firmware_update", "qidi_update"): "QIDI's package removed Valve Oil's installed state, so the install reads "
                                        "every board as a new install does, and the stand-ins have no board tools",
    ("firmware_update", "earlier_usb"): "QIDI's package removed Valve Oil's installed state, so the install reads "
                                        "every board as a new install does, and the stand-ins have no board tools",
}


@dataclass(frozen=True)
class Scenario:
    operation: str
    printer: str
    start: str
    run: Callable[[Run], None]
    next_run: Callable[[Run], None]
    firmware: str | None = None
    flashes_boards: bool = False
    boot_hooks: dict = field(default_factory=dict, hash=False, compare=False)

    @property
    def id(self) -> str:
        return f"{self.operation}-{self.printer}-{self.start}"

    @property
    def firmware_version(self) -> str:
        return self.firmware or FIRMWARE[self.printer]


def check_run_list() -> list[str]:
    """Where the run list and openspec/contracts/safety/start-states.yaml disagree: its start states against the
    builders (start_states.check_contract), its operations against `OPERATIONS`, and each `NOT_RUN` and `REFUSALS`
    pair against both."""
    import yaml

    problems = start_states.check_contract()
    listed = [entry["name"] for entry in
              (yaml.safe_load(start_states.START_STATES_FILE.read_text(encoding="utf-8")) or {}).get("operations")
              or ()]
    for name in listed:
        if name not in OPERATIONS:
            problems.append(f"start-states.yaml lists the operation {name!r}, which scenarios.py doesn't run")
    for name in OPERATIONS:
        if name not in listed:
            problems.append(f"scenarios.py runs the operation {name!r}, which start-states.yaml doesn't list")
    for table, pairs in (("NOT_RUN", NOT_RUN), ("REFUSALS", REFUSALS), ("NOT_COVERED", NOT_COVERED)):
        for operation, state in pairs:
            if operation not in OPERATIONS or state not in start_states.START_STATES:
                problems.append(f"{table} names {operation!r} from {state!r}, which isn't an operation and start "
                                f"state")
    return problems


def scenarios() -> list[Scenario]:
    problems = check_run_list()
    if problems:
        raise ValueError("openspec/contracts/safety/start-states.yaml and the run list disagree:\n  "
                         + "\n  ".join(problems))
    found = []
    for printer in PRINTERS:
        for state in start_states.START_STATES.values():
            if printer not in state.printers:
                continue
            for operation, (function, next_run) in OPERATIONS.items():
                if (operation, state.name) in NOT_RUN or (operation, state.name) in NOT_COVERED:
                    continue
                firmware = STARTS_ON[operation](printer) if operation in STARTS_ON else None
                if operation in STARTS_ON and firmware is None:
                    continue
                hooks = {"firmware_update": boot_firmware_update}
                refusal = REFUSALS.get((operation, state.name))
                if refusal is not None:
                    found.append(Scenario(operation, printer, state.name, refusing(function, refusal),
                                          RECOVERIES[refusal], firmware=firmware, boot_hooks=hooks))
                else:
                    found.append(Scenario(operation, printer, state.name, function, next_run, firmware=firmware,
                                          boot_hooks=hooks))
    return found


# What each documented recovery a refusal names runs, the most specific first.
RECOVERIES: dict[str, Callable[[Run], None]] = {"./install.sh --uninstall": uninstall, "./restore.sh": restore,
                                                 "./install.sh": install}


def named_recovery(message: str) -> Callable[[Run], None] | None:
    """The documented recovery a refusal's message names, or None."""
    return next((operation for command, operation in RECOVERIES.items() if command in message), None)


def by_id(scenario_id: str) -> Scenario:
    for scenario in scenarios():
        if scenario.id == scenario_id:
            return scenario
    raise KeyError(f"No scenario {scenario_id!r}; the scenarios are {', '.join(s.id for s in scenarios())}")

