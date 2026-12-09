"""The host files every Valve Oil release and dev build up to #610 created, by their SHA-256.

host_file_versions.txt is a fixed list. It covers every release tag and first-parent dev commit from 26.11.22.3 up to
and including 671f9748, the merge of #610, and is never extended. From that commit on, restore.sh keeps the installed
state's record of the host files, so an install finds a record that doesn't describe a file only after a restore by an
earlier build, and the file is then a build's from at or before 671f9748. A file that is the installing build's own is
recognized from that build (system_optimizations._written_by_valve_oil). The list is read only when an install finds
such a record.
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
        return frozenset()  # without the list, only this build's files and the kept record are recognized
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2 and not line.startswith("#") and fields[0] != "release":
            found.add((fields[0], fields[1]))
    return frozenset(found)


def created(operation_id: str, sha256: str) -> bool:
    """Whether a Valve Oil build up to #610 created the file of operation_id with this content."""
    return (operation_id, sha256) in _written()
