"""Runs a Valve Oil service's Python file as the printer runs it, but with its absolute paths under
`VO_SERVICES_TEST_ROOT`: `python3 pylauncher.py <file> [args...]`.

The file is loaded as a module without its `if __name__ == "__main__":` block. Its upper-case constants that are
absolute paths (strings, `Path`s, and the strings in tuples and lists of them) move under the root, as do function
defaults that held those values, and then the block runs as it would have. String literals naming a device or kernel
path (`/dev/...`, `/sys/...`) move wherever they are in the file, f-strings included, since a service finds devices
by paths it builds.

A fake device is a regular file under the root, which answers no ioctl. Its answer to an ioctl request is the content
of the file beside it named `<device>.ioctl-<request as 8 hex digits>`, as the program's `vo_common::paths` reads it.
"""
import ast
import errno
import fcntl
import os
import sys
import types
from pathlib import Path, PurePath

ROOT = os.environ["VO_SERVICES_TEST_ROOT"]


def moved(value):
    if isinstance(value, str) and value.startswith("/") and value != sys.executable and not value.startswith(ROOT):
        return ROOT + value
    if isinstance(value, PurePath) and value.is_absolute() and not str(value).startswith(ROOT):
        return type(value)(ROOT + str(value))
    return value


class DevicePaths(ast.NodeTransformer):
    """Moves `/dev/...` and `/sys/...` string literals, and the leading literal part of f-strings, under the root."""

    def visit_Constant(self, node):
        if isinstance(node.value, str) and node.value.startswith(("/dev/", "/sys/")):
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


def main():
    path = Path(sys.argv[1]).resolve()
    tree = ast.fix_missing_locations(DevicePaths().visit(ast.parse(path.read_text(encoding="utf-8"), str(path))))
    fake_ioctls()
    main_blocks = [node for node in tree.body if isinstance(node, ast.If) and ast.unparse(node.test) in (
        "__name__ == '__main__'", '__name__ == "__main__"')]
    tree.body = [node for node in tree.body if node not in main_blocks]
    module = types.ModuleType(path.stem)
    module.__file__ = str(path)
    sys.modules[path.stem] = module
    sys.argv = [str(path), *sys.argv[2:]]
    exec(compile(tree, str(path), "exec"), module.__dict__)
    changes = {}
    for name, value in list(vars(module).items()):
        if not name.isupper():
            continue
        if isinstance(value, (tuple, list)) and any(moved(item) is not item for item in value):
            setattr(module, name, type(value)(moved(item) for item in value))
        elif moved(value) is not value:
            changes[value] = moved(value)
            setattr(module, name, moved(value))

    def remap(function):
        if function.__defaults__:
            function.__defaults__ = tuple(changes.get(item, item) if isinstance(item, (str, PurePath)) else item
                                          for item in function.__defaults__)
        if function.__kwdefaults__:
            function.__kwdefaults__ = {key: changes.get(item, item) if isinstance(item, (str, PurePath)) else item
                                       for key, item in function.__kwdefaults__.items()}

    for value in list(vars(module).values()):
        if isinstance(value, types.FunctionType) and value.__module__ == module.__name__:
            remap(value)
        elif isinstance(value, type) and value.__module__ == module.__name__:
            for member in vars(value).values():
                if isinstance(member, types.FunctionType):
                    remap(member)
    for block in main_blocks:
        exec(compile(ast.Module(body=block.body, type_ignores=[]), str(path), "exec"), module.__dict__)


if __name__ == "__main__":
    main()
