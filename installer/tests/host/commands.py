"""The test host's commands: what the installer runs as root, carried out inside a test's fake system root.

The installer runs one path on a printer and under test. Where it runs `sudo install`, `mv`, `ln`, `dd`, or
`systemctl`, a test passes a `HostCommands` as its `run`, and the stand-in does what the command would do on the
printer, inside the fake root, as the test's own user. A command or flag with no stand-in fails the test with
`UnmodelledCommand`, which is a BaseException so the installer's `except Exception` can't hide it.

Paths. An absolute path a command names is mapped into the fake root (`/etc/x` is `<root>/etc/x`), except a path
already inside the root and a path under the test's temporary folder or the repository, such as a file the installer
staged with `tempfile` or the bundle it runs from. Those are used as they are. A symlink's target is stored as given,
as `ln -s` does. A relative path fails as unmodelled.

Owners. The test's user can't give a file to root. `chown`, and `install -o/-g`, record the owner in
`Recorder.owners` and in a `chown` change with `applied` False; they apply it only when it is the test user's own.

What the stand-ins keep besides files, under the fake root: `systemd/<unit>.json` holds a unit's enabled and active
state, `mounts/root.options` the root file system's mount options, `sshd.reject` what `sshd -t` says when a test
makes it refuse its config, `set_mac.differs` an Ethernet address other than the one the drop-in gives, and `sudo.json` the accounts sudo and su check, when a test gives them (`SudoAccounts`).
These aren't printer files. Without `sudo.json`, sudo takes any password.

Enabling. `systemctl enable` and `disable` make and remove the unit's links in `/etc/systemd/system/<target>.wants/`,
as on the printer, recorded as `symlink` and `remove` changes, so a power cut undoes one whose folder wasn't flushed.
`disable` removes a `.wants` folder it leaves empty, as systemd does.
This holds for a unit whose file is in /etc/systemd/system, as Valve Oil's are: once enabled or disabled here, its json
says `"links": true` and the links decide whether it is enabled (`unit_enabled`). QIDI's units are in /lib/systemd,
which the fixtures don't hold, and neither do they hold the links QIDI's enabled units have, so their state stays in
the json alone and a power cut doesn't undo a change to it.

The recorder
------------
`HostCommands.recorder` is a `Recorder`. It keeps, in the order they happened:

- `commands`: every command run, as `Ran(argv, sudo, site, stack, returncode)`. `argv` is the command as the printer
  runs it, without `sudo -S -p ""` or `su <account> -c`; `sudo` says whether it ran as root.
- `events`: every change a command made, and every flush, as `Change`:

  - `seq`: the change's place in the recorder, from 0, shared by all kinds.
  - `kind`: one of `KINDS` below.
  - `paths`: the real paths it touched, as `Path`s in the test's file system (inside the fake root, or outside it for
    a staged source). `Recorder.printer_path(path)` gives the path the printer would see.
  - `command`: the `argv` of the command that made it (empty for a change recorded by something other than a command).
  - `site`: the installer line that ran the command, as `"installer/runtime/x.py:123 in func"`: the innermost frame in
    `installer/` outside `installer/runtime/sudo.py` and the tests. A test that runs a command itself gets its own line.
  - `stack`: every frame in `installer/` outside the tests, innermost first, in the same form.
  - `detail`: a dict whose keys depend on the kind (below).

  KINDS and their `paths` and `detail`:

  - `write`: (file,). A file's data was written. `created`: the name didn't exist before. `replaced`: an existing
    file was unlinked and a new one made in its place (`install`, `cp` over a file). `source`: the file it was copied
    from, if any. `offset` and `length` for a write into part of a file (`dd`), else the whole file was written.
  - `mkdir`: (folder,). `mode` when one was set.
  - `symlink`: (link,). `target`: the link's text. `replaced`: a file or link at that name was replaced.
  - `link`: (existing, new). A hard link.
  - `rename`: (source, destination). `replaced`: something was at the destination.
  - `remove`: (path,). `type`: "file", "link", or "dir". `rm -r` records each entry it removes, deepest first.
  - `chmod`: (path,). `mode`: the new mode as an int.
  - `chown`: (path,). `owner`, `group` (strings, group may be ""), `applied`: whether the stand-in could apply it.
  - `flush`: (path,) for a file's data or a folder's entries made durable (`sync PATH`, `dd conv=fsync`), or () for
    `sync` with no path, which flushes everything.
  - `service`: (). `verb`: systemctl's verb (enable, disable, start, stop, restart, try-restart, reload,
    daemon-reload, reset-failed, reboot), `units`: the units, `options`: its options. Also `/etc/init.d/<x> stop`.
  - `mount`: (). `target` and `options`.
  - `package`: (deb,). `package`: the package `dpkg -i` installed. Its files are recorded as their own changes.
  - `system`: (). A change to the running system outside its files: `rmmod`, `udevadm control --reload`.
    `action` names it.
"""
from __future__ import annotations

import contextlib
import grp
import json
import os
import pwd
import shlex
import shutil
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parents[3]
INSTALLER = REPO_ROOT / "installer"
TESTS = INSTALLER / "tests"
SUDO_MODULE = INSTALLER / "runtime/sudo.py"
THIS_FILE = Path(__file__).resolve()

KINDS = ("write", "mkdir", "symlink", "link", "rename", "remove", "chmod", "chown", "flush", "service", "mount",
         "package", "system")


class UnmodelledCommand(BaseException):
    """A command, or a flag of one, the test host has no stand-in for. Add one to installer/tests/host/commands.py
    that does what the printer does."""


@dataclass(frozen=True, eq=False)
class Change:
    seq: int
    kind: str
    paths: tuple[Path, ...]
    command: tuple[str, ...]
    site: str
    stack: tuple[str, ...]
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, eq=False)
class Ran:
    argv: tuple[str, ...]
    sudo: bool
    site: str
    stack: tuple[str, ...]
    returncode: int | None = None


class Recorder:
    """The ordered changes and commands of a test's host. See the module docstring for their shape."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.events: list[Change] = []
        self.commands: list[Ran] = []
        # The owner a chown or install -o/-g gave each path, as (owner, group).
        self.owners: dict[Path, tuple[str, str]] = {}
        self._command: tuple[str, ...] = ()
        self._site: tuple[str, tuple[str, ...]] | None = None

    def record(self, kind: str, *paths: Path, **detail: Any) -> Change:
        if kind not in KINDS:
            raise ValueError(f"Unknown change kind: {kind}")
        site, stack = self._site if self._site is not None else call_site()
        change = Change(len(self.events), kind, tuple(Path(path) for path in paths), self._command, site, stack, detail)
        self.events.append(change)
        return change

    def changes(self, *kinds: str) -> list[Change]:
        """The changes of these kinds, or every one but flushes."""
        return [event for event in self.events if (event.kind in kinds if kinds else event.kind != "flush")]

    def flushes(self) -> list[Change]:
        return [event for event in self.events if event.kind == "flush"]

    def printer_path(self, path: Path) -> str:
        """The path as the printer sees it, for a path inside the fake root; the path itself otherwise."""
        for root in _forms(self.root):
            try:
                return "/" + Path(path).relative_to(root).as_posix().lstrip(".")
            except ValueError:
                continue
        return str(path)

    def ran(self, name: str) -> list[Ran]:
        return [entry for entry in self.commands if entry.argv and entry.argv[0] == name]

    def clear(self) -> None:
        self.events.clear()
        self.commands.clear()


# Files whose frames are never a call site: this one, and recorders built on it (installer/tests/safety/recorder.py).
SKIP_FILES: set[Path] = {THIS_FILE}
_classified: dict[str, tuple[str, str]] = {}


def _classify(filename: str) -> tuple[str, str]:
    """A code file's name as a site gives it, and what it is: "skip", "installer", "sudo", "test", or "other"."""
    found = _classified.get(filename)
    if found is None:
        path = Path(filename)
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        if resolved in SKIP_FILES:
            kind = "skip"
        elif _under(resolved, INSTALLER) and not _under(resolved, TESTS):
            kind = "sudo" if resolved == SUDO_MODULE else "installer"
        elif _under(resolved, TESTS):
            kind = "test"
        else:
            kind = "other"
        found = _classified[filename] = (_relative(resolved), kind)
    return found


def call_site() -> tuple[str, tuple[str, ...]]:
    """The installer line that ran the current command, and the installer frames innermost first."""
    frame = sys._getframe(1)
    stack: list[str] = []
    site = None
    test_site = None
    while frame is not None:
        name, kind = _classify(frame.f_code.co_filename)
        if kind in ("installer", "sudo"):
            where = f"{name}:{frame.f_lineno} in {frame.f_code.co_name}"
            stack.append(where)
            if site is None and kind == "installer":
                site = where
        elif kind == "test" and test_site is None:
            test_site = f"{name}:{frame.f_lineno} in {frame.f_code.co_name}"
        frame = frame.f_back
    return site or test_site or "", tuple(stack)


def _relative(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def _under(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


# The temporary folder of the process a safety check's forked children came from, which they keep using as it is.
PARENT_TEMP_ENV = "VO_SAFETY_PARENT_TMPDIR"


def _forms(path: Path) -> tuple[Path, ...]:
    """A path as given and resolved: macOS's temporary folder is reached through /var and /private/var."""
    path = Path(path)
    resolved = path.resolve()
    return (path,) if resolved == path else (path, resolved)


def _result(argv, *, returncode: int = 0, stdout: str | bytes = "", stderr: str = "", binary: bool = False):
    if binary:
        stdout = stdout.encode("utf-8") if isinstance(stdout, str) else stdout
        stderr = stderr.encode("utf-8")
    elif isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    return CompletedProcess(list(argv), returncode, stdout=stdout, stderr=stderr)


class _Failed(Exception):
    """A command that fails as it would on the printer: its exit status and what it says."""

    def __init__(self, message: str, returncode: int = 1) -> None:
        super().__init__(message)
        self.message, self.returncode = message, returncode


def _options(argv: list[str], *, flags: str, valued: str = "", long: dict[str, str] | None = None,
             name: str) -> tuple[dict[str, Any], list[str]]:
    """GNU-style options: single-letter `flags`, single-letter options in `valued` that take a value, and long options
    mapped to a letter (or to "=x" for a valued one). Returns ({letter: True or value}, operands). Anything else is
    unmodelled."""
    long = long or {}
    options: dict[str, Any] = {}
    operands: list[str] = []
    items = list(argv)
    while items:
        item = items.pop(0)
        if item == "--":
            operands.extend(items)
            break
        if item.startswith("--"):
            key, has_value, value = item.partition("=")
            letter = long.get(key)
            if letter is None:
                raise UnmodelledCommand(f"{name} {item} has no stand-in")
            if letter.startswith("="):
                if not has_value:
                    if not items:
                        raise UnmodelledCommand(f"{name} {item} needs a value")
                    value = items.pop(0)
                options[letter[1:]] = value
            else:
                if has_value:
                    raise UnmodelledCommand(f"{name} {item} takes no value")
                options[letter] = True
            continue
        if item.startswith("-") and len(item) > 1:
            letters = item[1:]
            while letters:
                letter, letters = letters[0], letters[1:]
                if letter in valued:
                    if not letters:
                        if not items:
                            raise UnmodelledCommand(f"{name} -{letter} needs a value")
                        letters = items.pop(0)
                    options[letter] = letters
                    letters = ""
                elif letter in flags:
                    options[letter] = True
                else:
                    raise UnmodelledCommand(f"{name} -{letter} has no stand-in ({shlex.join([name, *argv])})")
            continue
        operands.append(item)
    return options, operands


def _mode(text: str) -> int:
    try:
        return int(text, 8)
    except ValueError:
        raise UnmodelledCommand(f"Symbolic mode {text!r} has no stand-in") from None


def _size(text: str) -> int:
    units = {"c": 1, "w": 2, "b": 512, "K": 1024, "k": 1024, "M": 1024 ** 2, "G": 1024 ** 3}
    if text and text[-1] in units:
        return int(text[:-1]) * units[text[-1]]
    return int(text)


class HostCommands:
    """A test's `run`: the printer's commands carried out inside `root`, each change recorded in `recorder`.

    `passthrough` adds folders whose paths are used as they are, besides the fake root, the temporary folder, and the
    repository."""

    def __init__(self, root: Path, *, recorder: Recorder | None = None, passthrough: tuple[Path, ...] = ()) -> None:
        self.root = Path(root)
        self.recorder = recorder or Recorder(self.root)
        self._roots = _forms(self.root)
        parent_temp = (Path(os.environ[PARENT_TEMP_ENV]),) if os.environ.get(PARENT_TEMP_ENV) else ()
        self._passthrough = tuple(form for folder in (Path(tempfile.gettempdir()), *parent_temp, REPO_ROOT,
                                                      *passthrough)
                                  for form in _forms(folder))
        self._uid, self._gids = os.getuid(), set(os.getgroups()) | {os.getgid()}

    # ---- paths ---------------------------------------------------------------------------------------------------

    def path(self, value: str) -> Path:
        """Where a path a command names is in the test's file system."""
        value = os.fspath(value)
        if not value.startswith("/"):
            raise UnmodelledCommand(f"Relative path {value!r} has no stand-in")
        path = Path(value)
        for folder in (*self._roots, *self._passthrough):
            if _under(path, folder):
                return path
        return self.root / value.lstrip("/")

    # ---- running -------------------------------------------------------------------------------------------------

    def __call__(self, command, **kwargs):
        argv = [os.fspath(part) for part in command]
        sudo = False
        account = None
        if argv[:1] == ["su"] and len(argv) == 4 and argv[2] == "-c":
            account, argv = argv[1], shlex.split(argv[3])
        if argv[:4] == ["sudo", "-S", "-p", ""]:
            argv, sudo = argv[4:], True
        site = call_site()
        binary = "text" in kwargs and not kwargs["text"] and not kwargs.get("universal_newlines") \
            and not kwargs.get("encoding")
        refused = self._sudo_refusal(account, sudo, kwargs.get("input"))
        if refused is not None:
            self.recorder.commands.append(Ran(tuple(argv), sudo, site[0], site[1], refused.returncode))
            result = _result(argv, returncode=refused.returncode, stderr=refused.message, binary=binary)
            if kwargs.get("check"):
                from subprocess import CalledProcessError
                raise CalledProcessError(result.returncode, argv, result.stdout, result.stderr)
            return result
        previous_command, previous_site = self.recorder._command, self.recorder._site
        self.recorder._command, self.recorder._site = tuple(argv), site
        try:
            try:
                result = self.run(argv, sudo=sudo, input=kwargs.get("input"), binary=binary)
            except _Failed as failed:
                result = _result(argv, returncode=failed.returncode, stderr=failed.message + "\n", binary=binary)
            except OSError as exc:
                result = _result(argv, returncode=1, stderr=f"{argv[0]}: {exc}\n", binary=binary)
        finally:
            self.recorder._command, self.recorder._site = previous_command, previous_site
        self.recorder.commands.append(Ran(tuple(argv), sudo, site[0], site[1], result.returncode))
        if kwargs.get("check") and result.returncode:
            from subprocess import CalledProcessError
            raise CalledProcessError(result.returncode, argv, result.stdout, result.stderr)
        return result

    # Set while the run being tested started as root, as through systemd-run, so sudo asks for no password.
    as_root = False

    def _sudo_refusal(self, account: str | None, sudo: bool, input) -> "_Failed | None":
        """What sudo, or su then sudo, says when `sudo.json` doesn't let the command through, else None.

        `sudo.json` is {"<account>": {"password": "...", "sudo": true}}: the account's password, and whether sudoers
        lets it run sudo. The printer's own user is "qidi"; `su <account>` reads that account's password first."""
        if not sudo and account is None:
            return None
        path = self.root / "sudo.json"
        if self.as_root or not path.exists():
            return None
        accounts = json.loads(path.read_text(encoding="utf-8"))
        lines = (input.decode("utf-8") if isinstance(input, bytes) else input or "").split("\n")
        user = account or "qidi"
        entry = accounts.get(user)
        if account is not None:
            if entry is None or lines[0] != entry.get("password"):
                return _Failed("su: Authentication failure\n", 1)
            lines = lines[1:]
        if not sudo:
            return None
        if entry is None or not entry.get("sudo", True):
            return _Failed(f"Sorry, user {user} may not run sudo on qidi.\n", 1)
        if lines[0] != entry.get("password"):
            return _Failed("Sorry, try again.\nsudo: 1 incorrect password attempt\n", 1)
        return None

    def run(self, argv: list[str], *, sudo: bool, input=None, binary: bool = False) -> CompletedProcess:
        """One command, without sudo. Returns its result, or raises _Failed or OSError for a failure."""
        if argv in (["-v"], ["-k", "-v"]):
            return _result(argv, binary=binary)
        name = argv[0] if argv else ""
        handler: Callable | None = self.HANDLERS.get(name)
        if handler is None and name.startswith("/etc/init.d/"):
            handler = HostCommands._init_script
        if handler is None:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        out = handler(self, argv, input=input)
        if isinstance(out, CompletedProcess):
            if binary and isinstance(out.stdout, str):
                out.stdout = out.stdout.encode("utf-8")
            return out
        return _result(argv, stdout=out or "", binary=binary)

    # ---- file commands -------------------------------------------------------------------------------------------

    def _install(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="DdpCT", valued="mog", name="install",
                                     long={"--mode": "=m", "--owner": "=o", "--group": "=g"})
        mode = _mode(options["m"]) if "m" in options else 0o755
        owner, group = options.get("o"), options.get("g")
        if options.get("d"):
            for operand in operands:
                folder = self.path(operand)
                self._makedirs(folder)
                self._chmod(folder, mode)
                if owner or group:
                    self._chown(folder, owner or "", group or "")
            return ""
        if len(operands) < 2:
            raise _Failed("install: missing file operand")
        *sources, destination = operands
        target = self.path(destination)
        if options.get("D"):
            self._makedirs(target.parent)
        if options.get("C"):
            raise UnmodelledCommand("install -C has no stand-in")
        into = target.is_dir() and not options.get("T")
        if len(sources) > 1 and not into:
            raise _Failed(f"install: target '{destination}' is not a directory")
        for source in sources:
            source_path = self.path(source)
            if not source_path.is_file():
                raise _Failed(f"install: cannot stat '{source}': No such file or directory")
            final = target / source_path.name if into else target
            self._copy_file(source_path, final, unlink_first=True, preserve=bool(options.get("p")))
            self._chmod(final, mode)
            if owner or group:
                self._chown(final, owner or "", group or "")
        return ""

    def _mv(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="fT", name="mv",
                                     long={"--force": "f", "--no-target-directory": "T"})
        if len(operands) != 2:
            raise UnmodelledCommand(f"mv with {len(operands)} operands has no stand-in")
        source, destination = (self.path(operand) for operand in operands)
        if not os.path.lexists(source):
            raise _Failed(f"mv: cannot stat '{operands[0]}': No such file or directory")
        if not options.get("T") and destination.is_dir():
            destination = destination / source.name
        self._rename(source, destination)
        return ""

    def _ln(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="sfnT", name="ln",
                                     long={"--symbolic": "s", "--force": "f", "--no-dereference": "n",
                                           "--no-target-directory": "T"})
        if len(operands) != 2:
            raise UnmodelledCommand(f"ln with {len(operands)} operands has no stand-in")
        target_text, link_name = operands
        link = self.path(link_name)
        if not options.get("T") and link.is_dir() and not (options.get("n") and link.is_symlink()):
            link = link / Path(target_text).name
        existed = os.path.lexists(link)
        if existed:
            if not options.get("f"):
                raise _Failed(f"ln: failed to create link '{link_name}': File exists")
            if link.is_dir() and not link.is_symlink():
                raise _Failed(f"ln: '{link_name}': cannot overwrite directory")
        if options.get("s"):
            # GNU ln -f makes the new link beside the old one and renames it over.
            if existed:
                link.unlink()
            os.symlink(target_text, link)
            self.recorder.record("symlink", link, target=target_text, replaced=existed)
        else:
            existing = self.path(target_text)
            if existed:
                link.unlink()
            os.link(existing, link, follow_symlinks=False)
            self.recorder.record("link", existing, link)
        return ""

    def _rm(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="frRd", name="rm",
                                     long={"--force": "f", "--recursive": "r"})
        recursive = options.get("r") or options.get("R")
        for operand in operands:
            path = self.path(operand) if operand else None  # `rm -rf "$stage"` with no stage made names nothing
            if path is None or not os.path.lexists(path):
                if options.get("f"):
                    continue
                raise _Failed(f"rm: cannot remove '{operand}': No such file or directory")
            if path.is_dir() and not path.is_symlink():
                if not recursive:
                    raise _Failed(f"rm: cannot remove '{operand}': Is a directory")
                self._remove_tree(path)
            else:
                self._remove(path)
        return ""

    def _rmdir(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="p", name="rmdir",
                                     long={"--ignore-fail-on-non-empty": "i"})
        if options.get("p"):
            raise UnmodelledCommand("rmdir -p has no stand-in")
        failed = None
        for operand in operands:
            path = self.path(operand)
            try:
                path.rmdir()
            except OSError as exc:
                if options.get("i") and path.is_dir() and any(path.iterdir()):
                    continue
                failed = _Failed(f"rmdir: failed to remove '{operand}': {exc.strerror}")
                continue
            self.recorder.record("remove", path, type="dir")
        if failed:
            raise failed
        return ""

    def _cp(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="anpRrfTP", name="cp",
                                     long={"--archive": "a", "--no-clobber": "n", "--recursive": "r",
                                           "--force": "f", "--no-target-directory": "T"})
        recursive = options.get("a") or options.get("R") or options.get("r")
        preserve = options.get("a") or options.get("p")
        # -a and -R copy links as links; without them cp follows them.
        links = options.get("a") or options.get("P") or recursive
        if len(operands) < 2:
            raise _Failed("cp: missing file operand")
        *sources, destination = operands
        target = self.path(destination)
        into = target.is_dir() and not options.get("T")
        if len(sources) > 1 and not into:
            raise _Failed(f"cp: target '{destination}' is not a directory")
        for source in sources:
            source_path = self.path(source)
            final = target / source_path.name if into else target
            if not os.path.lexists(source_path):
                raise _Failed(f"cp: cannot stat '{source}': No such file or directory")
            if options.get("n") and os.path.lexists(final):
                continue
            if source_path.is_dir() and not (links and source_path.is_symlink()):
                if not recursive:
                    raise _Failed(f"cp: -r not specified; omitting directory '{source}'")
                self._copy_tree(source_path, final, preserve=bool(preserve), no_clobber=bool(options.get("n")))
            elif links and source_path.is_symlink():
                self._copy_link(source_path, final)
            else:
                self._copy_file(source_path, final, unlink_first=False, preserve=bool(preserve))
        return ""

    def _mkdir(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="p", valued="m", name="mkdir",
                                     long={"--parents": "p", "--mode": "=m"})
        for operand in operands:
            path = self.path(operand)
            if options.get("p"):
                self._makedirs(path)
            else:
                if os.path.lexists(path):
                    raise _Failed(f"mkdir: cannot create directory '{operand}': File exists")
                path.mkdir()
                self.recorder.record("mkdir", path)
            if "m" in options:
                self._chmod(path, _mode(options["m"]))
        return ""

    def _chmod(self, path: Path, mode: int) -> None:
        os.chmod(path, mode, follow_symlinks=True)
        self.recorder.record("chmod", path, mode=mode)

    def _chmod_command(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="R", name="chmod")
        if len(operands) < 2:
            raise _Failed("chmod: missing operand")
        mode = _mode(operands[0])
        for operand in operands[1:]:
            path = self.path(operand)
            for item in self._walk(path) if options.get("R") else (path,):
                self._chmod(item, mode)
        return ""

    def _chown(self, path: Path, owner: str, group: str) -> None:
        applied = False
        try:
            uid = int(owner) if owner.isdigit() else pwd.getpwnam(owner).pw_uid if owner else -1
            gid = int(group) if group.isdigit() else grp.getgrnam(group).gr_gid if group else -1
        except KeyError:
            uid = gid = None
        if uid is not None and uid in (-1, self._uid) and gid in (-1, *self._gids):
            os.chown(path, uid, gid, follow_symlinks=False)
            applied = True
        self.recorder.owners[path] = (owner, group)
        self.recorder.record("chown", path, owner=owner, group=group, applied=applied)

    def _chown_command(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="Rh", name="chown")
        if len(operands) < 2:
            raise _Failed("chown: missing operand")
        owner, _, group = operands[0].partition(":")
        for operand in operands[1:]:
            path = self.path(operand)
            if not os.path.lexists(path):
                raise _Failed(f"chown: cannot access '{operand}': No such file or directory")
            for item in self._walk(path) if options.get("R") else (path,):
                self._chown(item, owner, group)
        return ""

    def _sync(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="", name="sync")
        if not operands:
            self.recorder.record("flush")
        for operand in operands:
            path = self.path(operand)
            descriptor = os.open(path, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            self.recorder.record("flush", path)
        return ""

    def _dd(self, argv, *, input=None):
        operands: dict[str, str] = {}
        for item in argv[1:]:
            key, has_value, value = item.partition("=")
            if not has_value or key not in {"if", "of", "bs", "count", "seek", "skip", "conv", "status", "oflag",
                                            "iflag"}:
                raise UnmodelledCommand(f"dd {item} has no stand-in")
            operands[key] = value
        conv = set(filter(None, operands.get("conv", "").split(",")))
        if conv - {"notrunc", "fsync", "fdatasync"} or operands.get("oflag") or operands.get("iflag"):
            raise UnmodelledCommand(f"dd {' '.join(argv[1:])} has no stand-in")
        if operands.get("status") not in (None, "none"):
            raise UnmodelledCommand(f"dd status={operands['status']} has no stand-in")
        if "if" not in operands or "of" not in operands:
            raise UnmodelledCommand("dd without if= and of= has no stand-in")
        block = _size(operands.get("bs", "512"))
        source, target = self.path(operands["if"]), self.path(operands["of"])
        with source.open("rb") as handle:
            handle.seek(block * int(operands.get("skip", "0")))
            data = handle.read(block * int(operands["count"])) if "count" in operands else handle.read()
        offset = block * int(operands.get("seek", "0"))
        created = not target.exists()
        with target.open("r+b" if not created else "wb") as handle:
            handle.seek(offset)
            handle.write(data)
            if "notrunc" not in conv:
                handle.truncate()
            handle.flush()
            if conv & {"fsync", "fdatasync"}:
                os.fsync(handle.fileno())
        self.recorder.record("write", target, created=created, replaced=False, source=source, offset=offset,
                             length=len(data))
        if conv & {"fsync", "fdatasync"}:
            self.recorder.record("flush", target)
        return ""

    def _cat(self, argv, *, input=None):
        options, operands = _options(argv[1:], flags="", name="cat")
        if not operands:
            raise UnmodelledCommand("cat from stdin has no stand-in")
        try:
            data = b"".join(self.path(operand).read_bytes() for operand in operands)
        except FileNotFoundError as exc:
            raise _Failed(f"cat: {exc.filename}: No such file or directory") from None
        return CompletedProcess(argv, 0, stdout=data, stderr="")

    # ---- packages ------------------------------------------------------------------------------------------------

    def _dpkg(self, argv, *, input=None):
        if len(argv) == 3 and argv[1] == "-i":
            deb = self.path(argv[2])
            fields = _deb_fields(deb)
            if fields.get("Package") != "dosfstools":
                raise UnmodelledCommand(f"dpkg -i of {fields.get('Package')!r} has no stand-in")
            self._install_dosfstools()
            self.recorder.record("package", deb, package="dosfstools")
            return ""
        if len(argv) == 4 and argv[1:3] == ["-i", "--force-overwrite"]:
            deb = self.path(argv[3])
            fields = _deb_fields(deb)
            if fields.get("Package") not in _qidi_system_packages():
                raise UnmodelledCommand(f"dpkg -i --force-overwrite of {fields.get('Package')!r} has no stand-in")
            self._install_qidi_system(deb, fields)
            self.recorder.record("package", deb, package=fields["Package"])
            return ""
        if argv[1:] == ["--configure", "-a"]:
            # dpkg configures each package it unpacked and didn't configure: it runs the package's postinst.
            for package, entry in _dpkg_entries(self._dpkg_status_text()).items():
                if entry.get("Status") in ("install ok unpacked", "install ok half-configured"):
                    if package not in _qidi_system_packages():
                        raise UnmodelledCommand(f"dpkg --configure of {package!r} has no stand-in")
                    self._dpkg_set_status(package, "install ok half-configured", entry.get("Version", ""))
                    self._qidi_postinst(package)
                    self._dpkg_set_status(package, "install ok installed", entry.get("Version", ""))
            return ""
        raise UnmodelledCommand(f"Unexpected host command: {argv}")

    def _dpkg_query(self, argv, *, input=None):
        # `dpkg-query -W -f ${Version} <package>`, and `-f=${Status}\t${Version}`, read from dpkg's status file under
        # the root. -W names a package dpkg knows whatever its state; the first form is asked only of installed ones.
        if len(argv) == 5 and argv[1:4] == ["-W", "-f", "${Version}"]:
            entry = _dpkg_entries(self._dpkg_status_text()).get(argv[4])
            if entry is not None and entry.get("Status", "").endswith(" installed"):
                return entry.get("Version", "")
            raise _Failed(f"dpkg-query: no packages found matching {argv[4]}\n", 1)
        if len(argv) == 4 and argv[1:3] == ["-W", "-f=${Status}\t${Version}"]:
            entry = _dpkg_entries(self._dpkg_status_text()).get(argv[3])
            if entry is None:
                raise _Failed(f"dpkg-query: no packages found matching {argv[3]}\n", 1)
            return f"{entry.get('Status', '')}\t{entry.get('Version', '')}"
        raise UnmodelledCommand(f"Unexpected host command: {argv}")

    def _dpkg_deb(self, argv, *, input=None):
        if len(argv) >= 3 and argv[1] == "-f":
            fields = _deb_fields(self.path(argv[2]))
            wanted = argv[3:]
            return "".join(f"{key}: {value}\n" for key, value in fields.items() if not wanted or key in wanted)
        raise UnmodelledCommand(f"Unexpected host command: {argv}")

    # QIDI's system package, as `dpkg -i --force-overwrite` installs it (openspec/observations/qidi-platform.md). The
    # stand-in package is a tar of its control fields (`control`) and its files under `data/`, as installed from /.

    QIDI_CONFIG = "home/qidi/printer_data/config"
    # What QIDI's preinst keeps in printer_data/config.
    QIDI_KEEPS = frozenset({"timelapse.cfg", "saved_variables.cfg", "MCU_ID.cfg", "fluidd.cfg",
                            "saved_variables.cfg.bak", "motion_accuracy_calibration.json"})

    def _install_qidi_system(self, deb: Path, fields: dict[str, str]) -> None:
        """dpkg's unpack and configure of QIDI's system package: the package marked half-installed, its preinst, each
        file written beside its place, flushed, and renamed over it as dpkg does, the package marked unpacked, its
        postinst, and the package marked installed. Files the package doesn't hold stay."""
        import tarfile

        package, version = fields["Package"], fields["Version"]
        previous = _dpkg_entries(self._dpkg_status_text()).get(package, {}).get("Version", "")
        self._dpkg_set_status(package, "install reinstreq half-installed", previous)
        self._qidi_preinst(package)
        with tarfile.open(deb) as archive:
            for member in archive.getmembers():
                if not member.name.startswith("data/") or member.name == "data/":
                    continue
                target = self.root / member.name[len("data/"):]
                if member.isdir():
                    self._makedirs(target)
                elif member.issym():
                    self._makedirs(target.parent)
                    existed = os.path.lexists(target)
                    if existed and target.is_dir() and not target.is_symlink():
                        self._remove_tree(target)
                    elif existed:
                        target.unlink()
                    os.symlink(member.linkname, target)
                    self.recorder.record("symlink", target, target=member.linkname, replaced=existed)
                elif member.isfile():
                    self._makedirs(target.parent)
                    staged = target.with_name(target.name + ".dpkg-new")
                    self._write_bytes(staged, archive.extractfile(member).read())
                    self._chmod(staged, member.mode & 0o7777)
                    self._fsync(staged)
                    if target.is_dir() and not target.is_symlink():
                        self._remove_tree(target)
                    self._rename(staged, target)
                else:
                    raise UnmodelledCommand(f"QIDI's package entry {member.name} has no stand-in")
        self._dpkg_set_status(package, "install ok unpacked", version)
        self._dpkg_set_status(package, "install ok half-configured", version)
        self._qidi_postinst(package)
        self._dpkg_set_status(package, "install ok installed", version)

    def _qidi_preinst(self, package: str) -> None:
        """QIDI's preinst: the restore flag when the config folder has no saved_variables.cfg.bak, every regular file
        in the config folder but the ones it keeps removed (links stay, as config_carry.py has it), the folders that
        leaves empty removed, and /tmp emptied."""
        config = self.root / self.QIDI_CONFIG
        if not (config / "saved_variables.cfg.bak").exists():
            flag = self.root / qidi_restore_flag(package)
            self._makedirs(flag.parent)
            self._write_bytes(flag, b"")
        if config.is_dir():
            for path in sorted(config.rglob("*"), key=lambda item: len(item.parts), reverse=True):
                if path.is_symlink():
                    continue
                if path.is_file():
                    if path.name not in self.QIDI_KEEPS:
                        self._remove(path)
                elif path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
                    self.recorder.record("remove", path, type="dir")
        tmp = self.root / "tmp"
        if tmp.is_dir():
            for entry in sorted(tmp.iterdir()):
                if entry.is_dir() and not entry.is_symlink():
                    self._remove_tree(entry)
                else:
                    self._remove(entry)

    def _qidi_postinst(self, package: str) -> None:
        """QIDI's postinst: with the restore flag, saved_variables.cfg replaced with the package's .bak; otherwise the
        variables saved_variables.cfg lacks appended from the .bak, without their quotes. Then nginx restarted."""
        import configparser

        config = self.root / self.QIDI_CONFIG
        saved, packaged = config / "saved_variables.cfg", config / "saved_variables.cfg.bak"
        flag = self.root / qidi_restore_flag(package)
        if packaged.is_file():
            if flag.exists():
                if saved.exists():
                    self._remove(saved)
                self._copy_file(packaged, saved, unlink_first=False, preserve=False)
            else:
                before = saved.read_text(encoding="utf-8") if saved.exists() else ""
                kept = configparser.ConfigParser(strict=False, interpolation=None)
                kept.read_string(before)
                source = configparser.ConfigParser(strict=False, interpolation=None)
                source.read_string(packaged.read_text(encoding="utf-8"))
                missing = [(key, value.strip().strip("'\"")) for key, value in
                           (source.items("Variables") if source.has_section("Variables") else [])
                           if not kept.has_option("Variables", key)]
                if missing:
                    text = before if before.endswith("\n") or not before else before + "\n"
                    if not kept.has_section("Variables"):
                        text += "[Variables]\n"
                    created = not saved.exists()
                    with saved.open("w", encoding="utf-8") as handle:
                        handle.write(text + "".join(f"{key} = {value}\n" for key, value in missing))
                    self.recorder.record("write", saved, created=created, replaced=False)
        if flag.exists():
            self._remove(flag)
        self.recorder.record("service", verb="restart", units=("nginx.service",), options=())

    def _dpkg_status_text(self) -> str:
        status = self.root / "var/lib/dpkg/status"
        return status.read_text(encoding="utf-8") if status.exists() else ""

    def _dpkg_set_status(self, package: str, state: str, version: str) -> None:
        """dpkg's record of `package`, written as dpkg writes its status file: a new file, flushed, renamed over."""
        entries = _dpkg_entries(self._dpkg_status_text())
        entry = dict(entries.get(package) or {"Package": package})
        entry["Status"] = state
        if version:
            entry["Version"] = version
        entries[package] = entry
        status = self.root / "var/lib/dpkg/status"
        self._makedirs(status.parent)
        staged = status.with_name("status-new")
        self._write_bytes(staged, "\n".join("".join(f"{key}: {value}\n" for key, value in fields.items())
                                            for fields in entries.values()).encode("utf-8"))
        self._fsync(staged)
        self._rename(staged, status)
        self._fsync(status.parent)

    def _fsync(self, path: Path) -> None:
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        self.recorder.record("flush", path)

    def _install_dosfstools(self) -> None:
        """What dpkg -i of QIDI's dosfstools leaves: its tools in /usr/sbin, replacing unowned copies, and a status
        entry."""
        tool = self.root / "usr/sbin/mkfs.fat"
        self._write_bytes(tool, b"mkfs.fat")
        self._chmod(tool, 0o755)
        alias = self.root / "usr/sbin/mkfs.vfat"
        existed = os.path.lexists(alias)
        if existed:
            alias.unlink()
        os.symlink("mkfs.fat", alias)
        self.recorder.record("symlink", alias, target="mkfs.fat", replaced=existed)
        status = self.root / "var/lib/dpkg/status"
        self._makedirs(status.parent)
        created = not status.exists()
        with status.open("a", encoding="utf-8") as file:
            file.write("Package: dosfstools\nStatus: install ok installed\nArchitecture: arm64\n\n")
        self.recorder.record("write", status, created=created, replaced=False)

    # ---- services and the running system -------------------------------------------------------------------------

    def service_state(self, service: str) -> dict:
        from installer.runtime import touchscreen as screen

        path = self.root / "systemd" / f"{service}.json"
        if not path.exists():
            if service in (screen.VO_SCREEN, screen.FALLBACK_UNIT):
                return {"exists": True, "service": service, "enabled": "disabled", "active": "inactive"}
            return {"exists": True, "service": service, "enabled": "enabled", "active": "active"}
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("links"):
            state["enabled"] = "enabled" if unit_links(self.root, service) else "disabled"
        return state

    def write_service_state(self, service: str, state: dict) -> None:
        path = self.root / "systemd" / f"{service}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")

    def _systemctl(self, argv, *, input=None):
        from installer.tests.helpers import touchscreen_may_start
        from installer.runtime import touchscreen as screen

        args = argv[1:]
        options = [arg for arg in args if arg.startswith("-")]
        words = [arg for arg in args if not arg.startswith("-")]
        verb, units = (words[0], words[1:]) if words else ("", [])
        if verb == "is-enabled":
            return f"{self.service_state(units[0])['enabled']}\n"
        if verb == "is-active":
            return f"{self.service_state(units[0])['active']}\n"
        if verb == "show":
            state = self.service_state(units[0])
            props = [name for item in options if item.startswith("--property=")
                     for name in item.split("=", 1)[1].split(",")]
            if props == ["ExecStart"]:
                dropin = self.root / "etc/systemd/system/rockchip.service.d/override.conf"
                source = dropin if dropin.is_file() else self.root / "lib/systemd/system/rockchip.service"
                values = [line.split("=", 1)[1].strip() for line in source.read_text(encoding="utf-8").splitlines()
                          if line.strip().startswith("ExecStart=")]
                return (values[-1] if values else "") + "\n"
            values = {"ActiveState": state.get("active", "unknown"), "SubState": state.get("sub", "dead"),
                      "Result": state.get("result", "success"), "ExecMainStatus": str(state.get("exec_main_status", 0)),
                      "LoadState": "loaded", "NRestarts": "0", "MainPID": "0"}
            # systemctl prints NAME=VALUE for each property, and the value alone with --value.
            if "--value" in options:
                return "".join(values[prop] + "\n" for prop in props)
            return "".join(f"{prop}={values[prop]}\n" for prop in props)
        modelled = {"disable", "enable", "start", "stop", "reload", "restart", "try-restart", "daemon-reload",
                    "reset-failed", "reboot"}
        if verb not in modelled or set(options) - {"--now", "--no-reload", "--quiet", "--no-block"}:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        out = self._service_change(argv, verb, units)
        # Recorded once done, as the file stand-ins record theirs: a crash check cuts right after a record.
        self.recorder.record("service", verb=verb, units=tuple(units), options=tuple(options))
        return out

    def _service_change(self, argv, verb, units):
        from installer.tests.helpers import touchscreen_may_start
        from installer.runtime import touchscreen as screen

        if verb == "disable":
            for service in units:
                state = self.service_state(service)
                links = unit_links(self.root, service)
                for link in links:
                    self._remove(link)
                    # systemd removes the folder the link was in once it's empty (rmdir_parents in install.c).
                    with contextlib.suppress(OSError):
                        link.parent.rmdir()
                        self.recorder.record("remove", link.parent, type="dir")
                state.update({"enabled": "disabled", "active": "inactive"})
                if state.get("links") or links or self._linked(service):
                    state["links"] = True
                self.write_service_state(service, state)
        elif verb == "enable":
            for service in units:
                state = self.service_state(service)
                state["enabled"] = "enabled"
                if state.get("links") or self._linked(service):
                    state["links"] = True
                    unit = self.root / "etc/systemd/system" / service
                    for target in _wanted_by(unit):
                        link = self.root / "etc/systemd/system" / f"{target}.wants" / service
                        if os.path.lexists(link):
                            continue
                        self._makedirs(link.parent)
                        os.symlink(f"/etc/systemd/system/{service}", link)
                        self.recorder.record("symlink", link, target=f"/etc/systemd/system/{service}", replaced=False)
                self.write_service_state(service, state)
        elif verb in ("start", "stop"):
            service = units[-1]
            if service in screen.UNIT_FILES and not (self.root / "etc/systemd/system" / service).exists():
                return CompletedProcess(argv, 5, stdout="", stderr="")
            state = self.service_state(service)
            # Starting a unit that runs does nothing; one that doesn't runs its start checks first.
            if verb == "stop" or (state["active"] != "active" and service in screen.UNITS
                                  and not touchscreen_may_start(self.root, service)):
                state["active"] = "inactive"
            else:
                state["active"] = "active"
            self.write_service_state(service, state)
        elif verb in ("restart", "try-restart"):
            # systemd can't restart a unit whose file is gone ("Unit ... not found."); the fixture holds only the
            # package's own unit files.
            service = units[-1]
            if service.startswith("vo-") and not (self.root / "etc/systemd/system" / service).exists():
                return CompletedProcess(argv, 5, stdout="", stderr="")
            if service in screen.UNITS:
                state = self.service_state(service)
                if verb == "restart" or state["active"] == "active":
                    state["active"] = "active" if touchscreen_may_start(self.root, service) else "inactive"
                    self.write_service_state(service, state)
        return ""

    def _linked(self, service: str) -> bool:
        """Whether the unit's enabling is modelled by its links: a unit whose file is in /etc/systemd/system, as Valve
        Oil's are. QIDI's units are in /lib, which the fixtures don't hold, and keep the json's state."""
        return (self.root / "etc/systemd/system" / service).is_file()

    def _init_script(self, argv, *, input=None):
        self.recorder.record("service", verb=argv[1] if len(argv) > 1 else "", units=(argv[0],), options=())
        return ""

    def _systemd_run(self, argv, *, input=None):
        args = list(argv[1:])
        options = []
        while args and args[0].startswith("-"):
            option = args.pop(0)
            if option not in {"--quiet", "--wait", "--pipe", "--collect", "--scope", "--no-ask-password"} \
                    and not option.startswith(("--property=", "--unit=", "--description=", "--on-active=")):
                raise UnmodelledCommand(f"systemd-run {option} has no stand-in")
            options.append(option)
        if not args:
            raise UnmodelledCommand("systemd-run without a command has no stand-in")
        if any(option.startswith("--on-active=") for option in options):
            # A transient timer, whose command runs once it fires, after this run: armed, and not run here. A power
            # loss before it fires drops it, as systemd keeps transient units in /run.
            unit = next((option.split("=", 1)[1] for option in options if option.startswith("--unit=")), "")
            self.recorder.record("service", verb="start", units=(unit,), options=("transient", "timer"))
            return ""
        if args[:2] == ["/bin/sh", "-c"] and not {"--wait", "--scope", "--pipe"} & set(options):
            # A watcher script in a transient unit, which runs beside the caller and goes with the power
            # (install_screen.py's): started, and not run here.
            unit = next((option.split("=", 1)[1] for option in options if option.startswith("--unit=")), "")
            self.recorder.record("service", verb="start", units=(unit,), options=("transient",))
            return ""
        return self.run(args, sudo=True, input=input)

    def _timedatectl(self, argv, *, input=None):
        from installer.runtime import printer_time_zone

        if len(argv) == 3 and argv[1] == "set-timezone":
            name = argv[2]
            link = self.path(printer_time_zone.LOCALTIME)
            self._makedirs(link.parent)
            existed = os.path.lexists(link)
            if existed:
                link.unlink()
            target = f"{printer_time_zone.ZONEINFO}/{name}"
            os.symlink(target, link)
            self.recorder.record("symlink", link, target=target, replaced=existed)
            self._write_bytes(self.path(printer_time_zone.TIMEZONE), (name + "\n").encode("utf-8"))
            return ""
        raise UnmodelledCommand(f"Unexpected host command: {argv}")

    def _mount(self, argv, *, input=None):
        if "-o" not in argv:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        options = argv[argv.index("-o") + 1].split(",")
        target = argv[-1]
        if "remount" not in options or target != "/":
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        (self.root / "mounts").mkdir(exist_ok=True)
        (self.root / "mounts/root.options").write_text(
            ",".join(item for item in options if item not in {"remount", "sync", "async"})
            + (",async" if "async" in options else ",sync" if "sync" in options else "")
            + "\n",
            encoding="utf-8",
        )
        self.recorder.record("mount", target=target, options=tuple(options))
        return ""

    def _findmnt(self, argv, *, input=None):
        return (self.root / "mounts/root.options").read_text(encoding="utf-8")

    def _sshd(self, argv, *, input=None):
        if argv != ["/usr/sbin/sshd", "-t"]:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        # A test makes sshd refuse its config by writing what sshd says to sshd.reject.
        reject = self.root / "sshd.reject"
        if reject.exists():
            return CompletedProcess(argv, 255, stdout=reject.read_text(encoding="utf-8"), stderr="")
        return ""

    def _sh(self, argv, *, input=None):
        from installer.runtime import ethernet_mac

        if argv != list(ethernet_mac.CHECK):
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        # QIDI's script and the drop-in give the same address unless a test makes set_mac.differs.
        if (self.root / "set_mac.differs").exists():
            return CompletedProcess(argv, 1, stdout="this printer sets its Ethernet address another way\n", stderr="")
        return ""

    def _resolvconf(self, argv, *, input=None):
        if argv != ["resolvconf", "-u"]:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        # resolvconf writes its head, the interfaces' nameservers (none here), and its tail to the file
        # /etc/resolv.conf leads to.
        parts = [self.path(f"/etc/resolvconf/resolv.conf.d/{name}") for name in ("head", "tail")]
        text = "".join(part.read_text(encoding="utf-8") for part in parts if part.is_file())
        target = self.path("/run/resolvconf/resolv.conf")
        self._makedirs(target.parent)
        self._write_bytes(target, text.encode("utf-8"))
        return ""

    def _rmmod(self, argv, *, input=None):
        if len(argv) != 2 or argv[1].startswith("-"):
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        self.recorder.record("system", action="rmmod", module=argv[1])
        return ""

    def _udevadm(self, argv, *, input=None):
        if argv != ["udevadm", "control", "--reload"]:
            raise UnmodelledCommand(f"Unexpected host command: {argv}")
        self.recorder.record("system", action="udev-reload")
        return ""

    HANDLERS: dict[str, Callable] = {
        "install": _install, "mv": _mv, "ln": _ln, "rm": _rm, "rmdir": _rmdir, "cp": _cp, "mkdir": _mkdir,
        "chmod": _chmod_command, "chown": _chown_command, "sync": _sync, "dd": _dd, "cat": _cat,
        "dpkg": _dpkg, "dpkg-deb": _dpkg_deb, "dpkg-query": _dpkg_query, "systemctl": _systemctl, "systemd-run": _systemd_run,
        "timedatectl": _timedatectl, "mount": _mount, "findmnt": _findmnt, "/usr/sbin/sshd": _sshd,
        "/bin/sh": _sh,
        "resolvconf": _resolvconf, "rmmod": _rmmod, "udevadm": _udevadm,
    }

    # ---- file helpers, each recording its changes -----------------------------------------------------------------

    def _makedirs(self, path: Path) -> None:
        missing = []
        current = path
        while not os.path.lexists(current):
            missing.append(current)
            current = current.parent
        if not current.is_dir():
            raise _Failed(f"mkdir: cannot create directory '{path}': Not a directory")
        for folder in reversed(missing):
            folder.mkdir()
            self.recorder.record("mkdir", folder)

    def _write_bytes(self, path: Path, data: bytes) -> None:
        created = not os.path.lexists(path)
        path.write_bytes(data)
        self.recorder.record("write", path, created=created, replaced=False)

    def _copy_file(self, source: Path, target: Path, *, unlink_first: bool, preserve: bool) -> None:
        existed = os.path.lexists(target)
        if existed and target.is_dir() and not target.is_symlink():
            raise _Failed(f"cannot overwrite directory '{target}' with non-directory")
        if existed and (unlink_first or target.is_symlink()):
            target.unlink()
        if not target.parent.is_dir():
            raise _Failed(f"cannot create regular file '{target}': No such file or directory")
        shutil.copyfile(source, target)
        replaced = existed and unlink_first
        if not existed or replaced:
            # A new file takes the source's permissions less the umask, as cp and install make it.
            os.chmod(target, stat.S_IMODE(source.stat().st_mode) & ~_umask())
        self.recorder.record("write", target, created=not existed or replaced, replaced=replaced, source=source)
        if preserve:
            shutil.copystat(source, target)
            self.recorder.record("chmod", target, mode=stat.S_IMODE(source.stat().st_mode))

    def _copy_link(self, source: Path, target: Path) -> None:
        existed = os.path.lexists(target)
        if existed:
            target.unlink()
        text = os.readlink(source)
        os.symlink(text, target)
        self.recorder.record("symlink", target, target=text, replaced=existed)

    def _copy_tree(self, source: Path, target: Path, *, preserve: bool, no_clobber: bool) -> None:
        if not os.path.lexists(target):
            target.mkdir(mode=stat.S_IMODE(source.stat().st_mode) & ~_umask())
            self.recorder.record("mkdir", target)
        for entry in sorted(source.iterdir()):
            final = target / entry.name
            if no_clobber and os.path.lexists(final):
                continue
            if entry.is_symlink():
                self._copy_link(entry, final)
            elif entry.is_dir():
                self._copy_tree(entry, final, preserve=preserve, no_clobber=no_clobber)
            else:
                self._copy_file(entry, final, unlink_first=False, preserve=preserve)
        if preserve:
            shutil.copystat(source, target)
            self.recorder.record("chmod", target, mode=stat.S_IMODE(source.stat().st_mode))

    def _rename(self, source: Path, destination: Path) -> None:
        replaced = os.path.lexists(destination)
        if replaced and destination.is_dir() and not destination.is_symlink() \
                and not (source.is_dir() and not source.is_symlink()):
            raise _Failed(f"mv: cannot overwrite directory '{destination}' with non-directory")
        os.rename(source, destination)
        self.recorder.record("rename", source, destination, replaced=replaced)

    def _remove(self, path: Path) -> None:
        kind = "link" if path.is_symlink() else "file"
        path.unlink()
        self.recorder.record("remove", path, type=kind)

    def _remove_tree(self, path: Path) -> None:
        for entry in sorted(path.iterdir()):
            if entry.is_dir() and not entry.is_symlink():
                self._remove_tree(entry)
            else:
                self._remove(entry)
        path.rmdir()
        self.recorder.record("remove", path, type="dir")

    def _walk(self, path: Path):
        yield path
        if path.is_dir() and not path.is_symlink():
            for entry in sorted(path.rglob("*")):
                yield entry


def unit_links(root: Path, service: str) -> list[Path]:
    """The links `systemctl enable` made for a unit under a fake root: its name in each `.wants` or `.requires` folder of
    /etc/systemd/system."""
    base = Path(root) / "etc/systemd/system"
    try:
        folders = sorted(base.iterdir())
    except OSError:
        return []
    return [folder / service for folder in folders
            if folder.name.endswith((".wants", ".requires")) and os.path.lexists(folder / service)]


def unit_enabled(root: Path, service: str) -> bool:
    """Whether a unit is enabled under a fake root, as the stand-ins model it (the module docstring)."""
    path = Path(root) / "systemd" / f"{service}.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if state.get("links"):
        return bool(unit_links(root, service))
    return state.get("enabled") == "enabled"


def _wanted_by(unit: Path | None) -> list[str]:
    """The targets a unit file's [Install] section names in WantedBy=; multi-user.target when it can't be read."""
    try:
        lines = unit.read_text(encoding="utf-8", errors="replace").splitlines() if unit is not None else []
    except OSError:
        lines = []
    section, targets = "", []
    for line in lines:
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section == "Install" and line.startswith("WantedBy="):
            targets += line.split("=", 1)[1].split()
    return targets or ([] if lines and "[Install]" in (item.strip() for item in lines) else ["multi-user.target"])


def _umask() -> int:
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def _deb_fields(deb: Path) -> dict[str, str]:
    """A test's stand-in .deb: its control fields as text, or a tar whose `control` member holds them."""
    import tarfile

    if tarfile.is_tarfile(deb):
        with tarfile.open(deb) as archive:
            text = archive.extractfile("control").read().decode("utf-8")
    else:
        text = deb.read_text(encoding="utf-8")
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def _dpkg_entries(text: str) -> dict[str, dict[str, str]]:
    """dpkg's status file, each package's fields by its name, in the file's order."""
    entries: dict[str, dict[str, str]] = {}
    for block in text.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if fields.get("Package"):
            entries[fields["Package"]] = fields
    return entries


def qidi_restore_flag(package: str) -> str:
    """Where QIDI's preinst leaves its restore flag, under the root: /var/lib/qidi-max4-system/restore-flag for
    qd-max4-system (openspec/observations/qidi-platform.md). Its postinst removes the flag and keeps the folder."""
    return f"var/lib/{package.replace('qd-', 'qidi-', 1)}/restore-flag"


_SYSTEM_PACKAGES: frozenset[str] | None = None


def _qidi_system_packages() -> frozenset[str]:
    """The Debian names of QIDI's system packages, one per printer in installer/package.yaml."""
    global _SYSTEM_PACKAGES
    if _SYSTEM_PACKAGES is None:
        from installer.runtime.manifest import load_manifest

        _SYSTEM_PACKAGES = frozenset(printer.soc_package for printer in
                                     load_manifest(INSTALLER / "package.yaml").printers)
    return _SYSTEM_PACKAGES
