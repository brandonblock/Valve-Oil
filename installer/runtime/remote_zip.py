"""Single files out of a zip archive on a web server, read with HTTP range requests instead of downloading it.

QIDI's firmware packages are 100 to 300 MB, and the files QIDI's update folder needs from one are a few hundred KB. The
USB drive build (scripts/usb_drive_image.py) and the installer's update-folder restore (update_folder.py) read those
files this way. Each read is checked against the archive's own size and CRC-32; callers check the bytes against their
pins. zip64 archives aren't handled: QIDI's aren't zip64.
"""
from __future__ import annotations

import struct
import urllib.request
import zlib
from typing import Callable

# The end of central directory record is 22 bytes, followed by a comment of up to 65,535 bytes.
_EOCD_SEARCH = 22 + 65535
# QIDI's archives list a handful of files; a central directory this large isn't one of theirs.
MAX_DIRECTORY_BYTES = 1 << 20

UrlOpen = Callable[..., object]


class RemoteZipError(ValueError):
    pass


def _get(url: str, start: int, end: int, *, urlopen: UrlOpen, user_agent: str) -> tuple[bytes, int]:
    request = urllib.request.Request(url, headers={"Range": f"bytes={start}-{end}", "User-Agent": user_agent})
    with urlopen(request, timeout=60) as response:
        if getattr(response, "status", None) != 206:
            raise RemoteZipError(f"{url}: no range support (HTTP {getattr(response, 'status', '?')})")
        try:
            total = int(response.headers["Content-Range"].rsplit("/", 1)[1])
        except (KeyError, AttributeError, IndexError, ValueError) as exc:
            raise RemoteZipError(f"{url}: no Content-Range in the answer") from exc
        data = response.read(end - start + 2)
    if len(data) != min(end, total - 1) - start + 1:
        raise RemoteZipError(f"{url}: asked for bytes {start}-{end}, got {len(data)}")
    return data, total


def central_directory(url: str, *, urlopen: UrlOpen = urllib.request.urlopen,
                      user_agent: str = "valve-oil") -> dict[str, dict]:
    """The archive's members by name: method, crc, compressed and uncompressed size, and local header offset."""
    _, total = _get(url, 0, 0, urlopen=urlopen, user_agent=user_agent)
    start = max(0, total - _EOCD_SEARCH)
    tail, _ = _get(url, start, total - 1, urlopen=urlopen, user_agent=user_agent)
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0 or eocd + 22 > len(tail):
        raise RemoteZipError(f"{url}: no end of central directory")
    _, _, _, _, count, cd_size, cd_offset, _ = struct.unpack_from("<IHHHHIIH", tail, eocd)
    if cd_offset == 0xFFFFFFFF or count == 0xFFFF:
        raise RemoteZipError(f"{url}: zip64 is not handled")
    if cd_size > MAX_DIRECTORY_BYTES or cd_offset + cd_size > total:
        raise RemoteZipError(f"{url}: bad central directory")
    directory, _ = _get(url, cd_offset, cd_offset + cd_size - 1, urlopen=urlopen, user_agent=user_agent)
    members, pos = {}, 0
    for _ in range(count):
        if pos + 46 > len(directory):
            raise RemoteZipError(f"{url}: bad central directory")
        (signature, _, _, _, method, _, _, crc, compressed, size, name_length, extra_length, comment_length, _, _, _,
         offset) = struct.unpack_from("<IHHHHHHIIIHHHHHII", directory, pos)
        if signature != 0x02014B50:
            raise RemoteZipError(f"{url}: bad central directory")
        name = directory[pos + 46:pos + 46 + name_length].decode("utf-8", errors="replace")
        members[name] = dict(method=method, crc=crc, compressed=compressed, size=size, offset=offset)
        pos += 46 + name_length + extra_length + comment_length
    return members


def read_member(url: str, member: dict, *, urlopen: UrlOpen = urllib.request.urlopen,
                user_agent: str = "valve-oil") -> bytes:
    """One member's bytes, checked against the archive's size and CRC-32 for it."""
    header, _ = _get(url, member["offset"], member["offset"] + 29, urlopen=urlopen, user_agent=user_agent)
    if header[:4] != b"PK\x03\x04":
        raise RemoteZipError(f"{url}: bad local header")
    name_length, extra_length = struct.unpack_from("<HH", header, 26)
    start = member["offset"] + 30 + name_length + extra_length
    if member["compressed"] == 0:
        data = b""
    else:
        data, _ = _get(url, start, start + member["compressed"] - 1, urlopen=urlopen, user_agent=user_agent)
    if member["method"] == 8:
        inflater = zlib.decompressobj(-15)
        data = inflater.decompress(data, member["size"] + 1)
    elif member["method"] != 0:
        raise RemoteZipError(f"compression method {member['method']} is not handled")
    if len(data) != member["size"] or zlib.crc32(data) & 0xFFFFFFFF != member["crc"]:
        raise RemoteZipError("size or CRC mismatch")
    return data
