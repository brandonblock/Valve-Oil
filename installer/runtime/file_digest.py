"""SHA-256 of files, each read once in a stretch of a run that writes nothing.

A run's host changes check the same files several times before it changes anything, such as QIDI's touchscreen app
(about 92 MB), the vo-services program (8 MB) once per unit that needs it, the static builds, and the Moonraker
speedups.
Between `begin()` and `end()` a file's digest is kept with the device, inode, size, and modification and change times
it was read with, and served again only while the file still has all five. `forget()` drops every digest; the
installer calls it before each change it makes, so a digest never outlives a write of the run. Outside them every call
reads the file.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

CHUNK = 1 << 20

_digests: dict[str, tuple[tuple[int, ...], str]] | None = None


def _key(status: os.stat_result) -> tuple[int, ...]:
    return status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns, status.st_ctime_ns


def sha256_file(path: Path | str) -> str:
    """The file's SHA-256, following a symlink as open() does. Hashed in pieces, since some are a fifth of the
    printer's memory."""
    name = os.fspath(path)
    if _digests is not None:
        kept = _digests.get(name)
        if kept is not None and kept[0] == _key(os.stat(name)):
            return kept[1]
    digest = hashlib.sha256()
    with open(name, "rb") as handle:
        before = _key(os.fstat(handle.fileno()))
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
        unchanged = _key(os.fstat(handle.fileno())) == before
    if _digests is not None and unchanged:
        _digests[name] = (before, digest.hexdigest())
    return digest.hexdigest()


def begin() -> None:
    """Keep digests from now until forget() or end()."""
    global _digests
    _digests = {}


def forget() -> None:
    if _digests is not None:
        _digests.clear()


def end() -> None:
    global _digests
    _digests = None
