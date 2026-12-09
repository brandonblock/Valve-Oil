"""The host files every release and dev build of Valve Oil created, by their SHA-256.

host_file_versions.txt is generated, and checked against each release and this build, by
scripts/check_host_file_versions.py. It is read only when an install finds a host file its record doesn't describe.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

LIST = Path(__file__).with_name("host_file_versions.txt")


@lru_cache(maxsize=1)
def _written() -> frozenset[tuple[str, str]]:
    found = set()
    try:
        text = LIST.read_text(encoding="utf-8")
    except OSError:
        return frozenset()  # without the list, only this build's files and the earlier records are recognized
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2 and not line.startswith("#") and fields[0] != "release":
            found.add((fields[0], fields[1]))
    return frozenset(found)


def created(operation_id: str, sha256: str) -> bool:
    """Whether some Valve Oil build created the file of operation_id with this content."""
    return (operation_id, sha256) in _written()
