"""Runs a Valve Oil service's Python file as the printer runs it, but with its absolute paths under
`VO_SERVICES_TEST_ROOT`: `python3 pylauncher.py <file> [args...]`.

The file is loaded as a module without its `if __name__ == "__main__":` block. Its upper-case constants that are
absolute paths (strings, `Path`s, and those in tuples and lists of them and in dicts' keys and values) move under the
root, except D-Bus object paths (`/org/freedesktop/...`), as do function
defaults that held those values, and then the block runs as it would have. String literals naming a device or kernel
path (`/dev/...`, `/sys/...`, `/proc/...`) move wherever they are in the file, f-strings included, since a service
finds devices by paths it builds. A module the file imports from its own folder, as vo_qidi_agent.py imports its
helpers, is loaded the same way.

A fake device is a regular file under the root, which answers no ioctl. Its answer to an ioctl request is the content
of the file beside it named `<device>.ioctl-<request as 8 hex digits>`, as the program's `vo_common::device` reads it.
A network interface's `SIOCGIFADDR` is answered from `/sys/class/net/<interface>.ioctl-00008915` under the root, and
fails with ENODEV without it, never from the machine's own interfaces.

With `VO_SERVICES_TEST_TIME_SCALE` set, `asyncio.sleep` waits that many times as long, as the program's
`vo_common::clock` does, and so do `time.sleep` and `time.monotonic` as the launched file and its neighbours see them,
so a deadline the file counts down passes that much sooner; the standard library's own timeouts don't change.

The machine's trust store is `etc/ssl/certs/ca-certificates.crt` under the root, as the program reads it, and `VO_SERVICES_TEST_RESOLVE` (`name:port=address:port` or `name:port=wait`, separated by commas) answers a name
lookup with another address, or with one that never finishes, as `vo_common::net::resolve` does in the program.
"""
import ast
import asyncio
import errno
import fcntl
import importlib.abc
import importlib.util
import os
import socket
import sys
import time
import types
from pathlib import Path, PurePath

ROOT = os.environ["VO_SERVICES_TEST_ROOT"]
TIME_SCALE = os.environ.get("VO_SERVICES_TEST_TIME_SCALE")
SIOCGIFADDR = 0x8915


def moved(value):
    # A D-Bus object path, such as systemd's units', isn't a file.
    if isinstance(value, str) and value.startswith("/org/freedesktop/"):
        return value
    if isinstance(value, str) and value.startswith("/") and value != sys.executable and not value.startswith(ROOT):
        return ROOT + value
    if isinstance(value, PurePath) and value.is_absolute() and not str(value).startswith(ROOT):
        return type(value)(ROOT + str(value))
    return value


class DevicePaths(ast.NodeTransformer):
    """Moves `/dev/...` and `/sys/...` string literals, and the leading literal part of f-strings, under the root."""

    def visit_Constant(self, node):
        if isinstance(node.value, str) and node.value.startswith(("/dev/", "/sys/", "/proc/")):
            return ast.copy_location(ast.Constant(ROOT + node.value), node)
        return node


def fake_ioctls():
    """Answer ioctls on fake devices under the root from the files beside them."""
    opened = {}
    real_open, real_close, real_ioctl = os.open, os.close, fcntl.ioctl

    def open_(path, flags, mode=0o777, *, dir_fd=None):
        fd = real_open(path, flags, mode, dir_fd=dir_fd)
        if str(path).startswith(ROOT):
            opened[fd] = str(path)
        return fd

    def close(fd):
        opened.pop(fd, None)
        real_close(fd)

    def ioctl(fd, request, arg=0, mutate_flag=True):
        if request == SIOCGIFADDR and isinstance(arg, (bytes, bytearray)):
            interface = bytes(arg[:16]).split(b"\0", 1)[0].decode()
            try:
                with open(f"{ROOT}/sys/class/net/{interface}.ioctl-{request:08x}", "rb") as answer:
                    return answer.read().ljust(len(arg), b"\0")[:len(arg)]
            except FileNotFoundError:
                raise OSError(errno.ENODEV, os.strerror(errno.ENODEV)) from None
        try:
            return real_ioctl(fd, request, arg, mutate_flag)
        except OSError as exc:
            if exc.errno != errno.ENOTTY or fd not in opened:
                raise
            try:
                with open(f"{opened[fd]}.ioctl-{request:08x}", "rb") as answer:
                    return answer.read()
            except FileNotFoundError:
                raise exc from None

    os.open, os.close, fcntl.ioctl = open_, close, ioctl


def scale_time():
    if not TIME_SCALE:
        return
    scale, real_sleep = float(TIME_SCALE), asyncio.sleep

    async def sleep(delay, result=None, **kwargs):
        return await real_sleep(delay * scale, result, **kwargs)

    asyncio.sleep = sleep


class ScaledTime(types.ModuleType):
    """The `time` module as a launched file sees it under a time scale."""

    def __init__(self, scale):
        super().__init__("time")
        self._scale, self._start = scale, time.monotonic()

    def __getattr__(self, name):
        return getattr(time, name)

    def sleep(self, seconds):
        time.sleep(seconds * self._scale)

    def monotonic(self):
        # From a printer that booted long ago, as on the printer, whatever this machine's clock counts from.
        return 1e6 + (time.monotonic() - self._start) / self._scale


def fake_resolver():
    entries = dict(entry.split("=", 1) for entry in os.environ.get("VO_SERVICES_TEST_RESOLVE", "").split(",") if entry)
    real = socket.getaddrinfo

    def getaddrinfo(host, port, *args, **kwargs):
        target = entries.get(f"{host}:{port}")
        if target == "wait":
            time.sleep(30)
            raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")
        if target:
            host, port = target.rsplit(":", 1)
            port = int(port)
        return real(host, port, *args, **kwargs)

    socket.getaddrinfo = getaddrinfo


def trust_store():
    """HTTPS trusts only the root's bundle, read at each connection, so a test can trust its stand-in after the service
    started. (SSL_CERT_FILE would do, but macOS's LibreSSL ignores it.)"""
    import ssl

    bundle = Path(ROOT) / "etc/ssl/certs/ca-certificates.crt"

    def context():
        made = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        if bundle.is_file():
            made.load_verify_locations(cafile=str(bundle))
        return made

    ssl._create_default_https_context = context


def load(path, name):
    """The file at path as a module with its paths moved, and its `if __name__ == "__main__":` blocks."""
    tree = ast.fix_missing_locations(DevicePaths().visit(ast.parse(path.read_text(encoding="utf-8"), str(path))))
    main_blocks = [node for node in tree.body if isinstance(node, ast.If) and ast.unparse(node.test) in (
        "__name__ == '__main__'", '__name__ == "__main__"')]
    tree.body = [node for node in tree.body if node not in main_blocks]
    module = types.ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module
    exec(compile(tree, str(path), "exec"), module.__dict__)
    move_paths(module)
    if TIME_SCALE and module.__dict__.get("time") is time:
        module.time = ScaledTime(float(TIME_SCALE))
    return module, main_blocks


def move_paths(module):
    # (earlier value, moved value), matched by identity, as a function default holds the constant's own object.
    changes = []
    for name, value in list(vars(module).items()):
        if not name.isupper():
            continue
        if isinstance(value, (tuple, list)) and any(moved(item) is not item for item in value):
            changes.append((value, type(value)(moved(item) for item in value)))
        elif isinstance(value, dict) and any(moved(key) is not key or moved(item) is not item
                                             for key, item in value.items()):
            changes.append((value, {moved(key): moved(item) for key, item in value.items()}))
        elif moved(value) is not value:
            changes.append((value, moved(value)))
        else:
            continue
        setattr(module, name, changes[-1][1])

    def changed(item):
        return next((new for old, new in changes if old is item), item)

    def remap(function):
        if function.__defaults__:
            function.__defaults__ = tuple(changed(item) for item in function.__defaults__)
        if function.__kwdefaults__:
            function.__kwdefaults__ = {key: changed(item) for key, item in function.__kwdefaults__.items()}

    for value in list(vars(module).values()):
        if isinstance(value, types.FunctionType) and value.__module__ == module.__name__:
            remap(value)
        elif isinstance(value, type) and value.__module__ == module.__name__:
            for member in vars(value).values():
                if isinstance(member, types.FunctionType):
                    remap(member)


class Neighbours(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Loads the modules beside the launched file through `load`, so their paths move too."""

    def __init__(self, folder):
        self.folder = folder

    def find_spec(self, name, path=None, target=None):
        if "." in name or not (self.folder / f"{name}.py").is_file():
            return None
        return importlib.util.spec_from_loader(name, self)

    def create_module(self, spec):
        module, _ = load(self.folder / f"{spec.name}.py", spec.name)
        return module

    def exec_module(self, module):
        pass


def main():
    path = Path(sys.argv[1]).resolve()
    fake_ioctls()
    scale_time()
    fake_resolver()
    trust_store()
    sys.meta_path.insert(0, Neighbours(path.parent))
    module, main_blocks = load(path, path.stem)
    sys.argv = [str(path), *sys.argv[2:]]
    for block in main_blocks:
        exec(compile(ast.Module(body=block.body, type_ignores=[]), str(path), "exec"), module.__dict__)


if __name__ == "__main__":
    main()
