"""Valve Oil's boot logo in place of QIDI's, in the printer's boot partition.

The bootloader (Rockchip U-Boot) shows logo.bmp from the resource image in the boot partition's Android boot image from
power-on, and the kernel keeps logo_kernel.bmp up until Linux draws. QIDI's are the same full-screen 24-bit BMP: 480x800
turned on the Plus 5's portrait panel, and 480x272 on the Q2's, which gets the 800x480 logo shrunk and placed as the
install screens are there (update_screen). QIDI's firmware packages don't write the boot partition.

Only those two BMPs, the SHA-1 of each in its resource entry where the entries carry one (the Q2's do, the Max 4's
and Plus 5's don't), and the boot image's SHA-1 id over its parts change; the kernel, the device tree, and its entry
are left byte for byte. A boot image whose layout isn't the one described here, or whose id or a logo's hash doesn't
match, is left alone. On the Q2 the bootloader compares only the device tree's hash, reads no logo hash, never checks
the id, and boots on when a logo can't be shown; on the other printers the device tree's hash is the only one known to
be checked. The logos are written first, then their entries, and the id last, in whole 512-byte blocks, and the
partition is read back. A write cut short by a power loss leaves the BMP headers as they were, so the screen shows a
partly replaced picture, and leaves the kernel and device tree untouched.

Where the logos carry hashes, only a stock boot image in REVIEWED_HASHED_IMAGES, or the one Valve Oil wrote, is written.
Before the first write, the whole partition is saved under printer_data, which QIDI's package leaves alone, and synced
to disk. A record of what is about to be written is marked pending until the partition reads back as written. A write
or read-back that fails puts back what the partition held, for the same blocks, and reads it back, and a first install
put back so forgets its saved copy; one that can't be put back, or a write that timed out and may still be running,
leaves the record pending. The next install or uninstall that finds it pending over a partition that is neither QIDI's
image nor the one being written writes every block of the saved copy that differs back first. Uninstall writes QIDI's
bytes back while the partition still holds what Valve Oil wrote, and keeps the record and saved copy until the
partition holds QIDI's bytes, also when the partition device is missing.
"""
from __future__ import annotations

import hashlib
import json
import struct
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import boot_screen, update_screen
from .errors import InstallerError
from .fs_atomic import atomic_delete, atomic_write_bytes, atomic_write_text
from .sudo import authenticate_sudo, run_sudo

DEVICE = "/dev/block/by-name/boot"
SYSTEM_ROOT_ENV = "VO_SYSTEM_ROOT"  # system_optimizations.SYSTEM_ROOT_ENV: a test's stand-in for /
DEFAULT_PRINTER_DATA_ROOT = Path("/home/qidi/printer_data")
RECORD = ".vo_boot_logo.json"
BACKUP_DIR = "vo_system_backups"
LOGOS = (b"logo.bmp", b"logo_kernel.bmp")
BLOCK = 512
BMP_HEADER = 54
# A resource entry's SHA-1 of its data, in a 32-byte field, and the hash's size, 20, or 0 with no hash.
HASH_AT, HASH_SIZE_AT = 224, 256
SCREEN = (800, 480)
# The sha256 of each boot image with hashed logo entries that Valve Oil has checked, the boot image of Q2s that shipped
# with QIDI firmware 01.01.03.02. A Q2 whose factory image differs is left alone.
REVIEWED_HASHED_IMAGES = frozenset({"d1102d3eb5d55501efd153c561c9a9fa872ef5e1566dadd88487ea374410cf4c"})
WRITE_ERRORS = (InstallerError, OSError, subprocess.SubprocessError)
# Stored logo sizes: the Max 4's landscape, the Plus 5's portrait, and the Q2's, which holds SCREEN shrunk.
SCREENS = (SCREEN, SCREEN[::-1], update_screen.SCALED_SIZE)


class BootLogoError(InstallerError):
    pass


@dataclass(frozen=True)
class Layout:
    page: int
    id_offset: int
    logos: tuple[tuple[int, int], ...]  # (offset, size) of each logo BMP in the image
    # Offset in the image of each logo's resource entry when it carries the logo's SHA-1, else None.
    hashed: tuple[int | None, ...] = (None, None)


def layout(image: bytes) -> Layout:
    """Where the logos and the id are in a boot image of the reviewed layout; BootLogoError for any other."""
    try:
        magic, kernel_size, _, ramdisk_size, _, second_size, _, _, page = struct.unpack_from("<8s8I", image, 0)
        (version,) = struct.unpack_from("<I", image, 40)
    except struct.error as exc:
        raise BootLogoError("The boot partition is too short to hold a boot image.") from exc
    if magic != b"ANDROID!" or version != 0 or page not in (2048, 4096):
        raise BootLogoError("The boot partition doesn't hold a boot image of the reviewed layout.")
    parts, offset = [], page
    for size in (kernel_size, ramdisk_size, second_size):
        parts.append((offset, size))
        offset += -(-size // page) * page
    if offset > len(image):
        raise BootLogoError("The boot image is longer than the boot partition.")
    id_offset = 576
    if image[id_offset:id_offset + 20] != _image_id(image, parts) or any(image[id_offset + 20:id_offset + 32]):
        raise BootLogoError("The boot image's id doesn't match its contents.")
    second_offset, second_size = parts[2]
    resource = image[second_offset:second_offset + second_size]
    try:
        magic, _, _, header_blocks, entry_blocks, count = struct.unpack_from("<4sHHBBI", resource, 0)
    except struct.error as exc:
        raise BootLogoError("The boot image has no resource image.") from exc
    if magic != b"RSCE" or entry_blocks != 1:
        raise BootLogoError("The boot image has no resource image of the reviewed layout.")
    found, hashed = {}, {}
    for index in range(min(count, 64)):
        entry = resource[(header_blocks + index) * BLOCK:(header_blocks + index + 1) * BLOCK]
        if entry[:4] != b"ENTR":
            break
        name = entry[4:260].split(b"\0")[0]
        start, size = struct.unpack_from("<II", entry, 260)
        if name in LOGOS:
            found[name] = (second_offset + start * BLOCK, size)
            (hash_size,) = struct.unpack_from("<I", entry, HASH_SIZE_AT)
            if hash_size == 0:
                hashed[name] = None
            elif hash_size == 20 and entry[HASH_AT:HASH_AT + 20] == hashlib.sha1(
                    resource[start * BLOCK:start * BLOCK + size]).digest():
                hashed[name] = second_offset + (header_blocks + index) * BLOCK
            else:
                raise BootLogoError("A boot logo's hash in the resource image isn't of the reviewed layout.")
    if set(found) != set(LOGOS):
        raise BootLogoError("The boot image has no logo.bmp and logo_kernel.bmp.")
    for start, size in found.values():
        _bmp_geometry(image[start:start + size])
        if start + size > second_offset + second_size:
            raise BootLogoError("A boot logo runs past the resource image.")
    return Layout(page, id_offset, tuple(found[name] for name in LOGOS), tuple(hashed[name] for name in LOGOS))


def _image_id(image: bytes, parts) -> bytes:
    digest = hashlib.sha1()
    for offset, size in parts:
        digest.update(image[offset:offset + size])
        digest.update(struct.pack("<I", size))
    return digest.digest()


def _bmp_geometry(bmp: bytes) -> tuple[int, int]:
    """The (width, height) of a full-screen 24-bit uncompressed BMP, negative height for top-down rows."""
    try:
        magic, size, _, offset, info_size, width, height, planes, bits, compression = struct.unpack_from(
            "<2sIIIIiiHHI", bmp, 0)
    except struct.error as exc:
        raise BootLogoError("A boot logo isn't a BMP.") from exc
    if (magic != b"BM" or offset != BMP_HEADER or info_size != 40 or planes != 1 or bits != 24 or compression != 0
            or (width, abs(height)) not in SCREENS or size != len(bmp)
            or len(bmp) != BMP_HEADER + width * abs(height) * 3):
        raise BootLogoError("A boot logo isn't the full-screen 24-bit BMP of the reviewed layout.")
    return width, height


def logo_bmp(original: bytes, upright_rows: list[bytes]) -> bytes:
    """Our 800x480 logo as a BMP of the original's header and geometry. A portrait BMP holds the upright screen turned
    90 degrees counterclockwise, as the framebuffer does, and a 480x272 one the logo shrunk as the install screens
    show there (update_screen)."""
    width, height = _bmp_geometry(original)
    upright_width, upright_height = len(upright_rows[0]) // 3, len(upright_rows)
    if (upright_width, upright_height) != SCREEN:
        raise BootLogoError("The boot logo image isn't 800x480.")
    if (width, abs(height)) == update_screen.SCALED_SIZE:
        # Shrunk and placed as the install screens are on this screen (update_screen).
        keys = update_screen._scaled_rows([[int.from_bytes(row[i:i + 3], "big") for i in range(0, len(row), 3)]
                                           for row in upright_rows])
        upright_rows = [b"".join(key.to_bytes(3, "big") for key in row) for row in keys]
        upright_width = width
    turned = abs(height) > width
    upright = b"".join(upright_rows)
    stride = upright_width * 3
    rows = []
    for y in range(abs(height)):
        row = bytearray(width * 3)
        if turned:
            # Stored (x, y) shows upright (upright_width - 1 - y, x): the stored row is an upright column.
            ux = upright_width - 1 - y
            for channel in range(3):
                row[2 - channel::3] = upright[ux * 3 + channel::stride]
        else:
            line = upright[y * stride:(y + 1) * stride]
            for channel in range(3):
                row[2 - channel::3] = line[channel::3]
        rows.append(bytes(row))  # BGR
    if height > 0:
        rows.reverse()  # bottom-up
    return original[:BMP_HEADER] + b"".join(rows)


def patched(image: bytes, logo_rows: list[bytes]) -> bytes:
    """The boot image with our logo in both BMPs and its id updated."""
    found = layout(image)
    result = bytearray(image)
    for start, size in found.logos:
        result[start:start + size] = logo_bmp(image[start:start + size], logo_rows)
    for (start, size), entry in zip(found.logos, found.hashed):
        if entry is not None:
            result[entry + HASH_AT:entry + HASH_AT + 20] = hashlib.sha1(result[start:start + size]).digest()
    _, kernel_size, _, ramdisk_size, _, second_size = struct.unpack_from("<8sIIIII", image, 0)
    parts, offset = [], found.page
    for size in (kernel_size, ramdisk_size, second_size):
        parts.append((offset, size))
        offset += -(-size // found.page) * found.page
    result[found.id_offset:found.id_offset + 20] = _image_id(bytes(result), parts)
    return bytes(result)


def changed_blocks(old: bytes, new: bytes, late=()) -> list[tuple[int, int]]:
    """The (first block, count) runs of 512-byte blocks that differ: the blocks in `late` after the rest, and the
    header's block last."""
    differing = [block for block in range(-(-len(new) // BLOCK))
                 if old[block * BLOCK:(block + 1) * BLOCK] != new[block * BLOCK:(block + 1) * BLOCK]]
    runs = _runs([block for block in differing if block not in late])
    header = [run for run in runs if run[0] < 4]
    return [run for run in runs if run[0] >= 4] + _runs([block for block in differing if block in late]) + header


def _runs(blocks: list[int]) -> list[tuple[int, int]]:
    runs = []
    for block in blocks:
        if runs and runs[-1][0] + runs[-1][1] == block:
            runs[-1] = (runs[-1][0], runs[-1][1] + 1)
        else:
            runs.append((block, 1))
    return runs


def _entry_blocks(image: bytes) -> tuple[int, ...]:
    """The blocks of the logos' hashed resource entries, written after the logos and before the id."""
    try:
        return tuple(entry // BLOCK for entry in layout(image).hashed if entry is not None)
    except BootLogoError:
        return ()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Partition:
    """The boot partition, read and written as root through sudo."""

    def __init__(self, path: Path, *, password: str | None, run=subprocess.run):
        self.path, self.password, self.run = path, password, run

    def exists(self) -> bool:
        return self.path.exists()

    def read(self) -> bytes:
        result = run_sudo(["cat", str(self.path)], run=self.run, password=self.password or "", text=False,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        if result.returncode:
            raise BootLogoError("The boot partition could not be read.")
        return result.stdout

    def write(self, data: bytes, runs: list[tuple[int, int]]) -> None:
        for first, count in runs:
            chunk = data[first * BLOCK:(first + count) * BLOCK]
            with tempfile.NamedTemporaryFile(prefix="vo-boot-logo-") as handle:
                handle.write(chunk)
                handle.flush()
                result = run_sudo(["dd", f"if={handle.name}", f"of={self.path}", f"bs={BLOCK}", f"seek={first}",
                                   f"count={count}", "conv=notrunc,fsync", "status=none"],
                                  run=self.run, password=self.password or "", timeout=120)
            if result.returncode:
                raise BootLogoError("The boot partition could not be written.")


def record_path(paths) -> Path:
    return paths.printer_data_root / RECORD


def _load_record(paths) -> dict | None:
    try:
        record = json.loads(record_path(paths).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    keys = ("original", "written", "backup")
    return record if isinstance(record, dict) and all(isinstance(record.get(key), str) for key in keys) else None


def _backup_path(paths, sha256: str) -> Path:
    return paths.printer_data_root / BACKUP_DIR / f"boot-partition-{sha256[:16]}.img"


def _record_backup(paths, record: dict) -> Path:
    """Where the record's backup is: the path it names, or, once that's gone, where this release keeps a backup of the
    original. Releases before 26.11.23.2 moved the backup folder to its vo_ name without changing the record."""
    recorded = Path(record["backup"])
    return recorded if recorded.is_file() else _backup_path(paths, record["original"])


def _logo_rows() -> list[bytes]:
    return update_screen.decode_png(boot_screen.BOOT_LOGO_IMAGE.read_bytes())


def plan(partition: Partition, paths=None) -> str:
    """What an install would do: "write", "current", "missing", "recover" (an earlier write didn't finish), or why the
    logo is left alone."""
    if not partition.exists():
        return "missing"
    try:
        current = partition.read()
        record = _load_record(paths) if paths is not None else None
        if record is not None and record.get("pending") and _sha256(current) not in (record["original"],
                                                                                     record["written"]):
            return "recover"
        desired = patched(current, _logo_rows())
        _check_reviewed(current, desired, record)
        return "current" if desired == current else "write"
    except BootLogoError as exc:
        return exc.message


def _check_reviewed(current: bytes, desired: bytes, record: dict | None) -> None:
    """Logos that carry hashes are only written over a stock image Valve Oil has checked, or over its own."""
    if desired != current and any(layout(current).hashed) and _sha256(current) not in REVIEWED_HASHED_IMAGES \
            and (record is None or record["written"] != _sha256(current)):
        raise BootLogoError("The boot image's logos carry hashes, and it isn't one Valve Oil has checked.")


def _save_record(paths, record: dict | None) -> None:
    if record is None:
        atomic_delete(record_path(paths))
    else:
        atomic_write_text(record_path(paths), json.dumps(record, indent=2) + "\n", mode=0o644)


def _write(paths, partition: Partition, current: bytes, desired: bytes, runs, record: dict, previous) -> None:
    """Write the runs of `desired` over `current`, recorded as pending until they read back; on any failure, write
    `current`'s back for the same runs, read them back, and put the record back to `previous`."""
    _save_record(paths, {**record, "written": _sha256(desired), "pending": True})
    try:
        partition.write(desired, runs)
        if _sha256(partition.read()) != _sha256(desired):
            raise BootLogoError("it didn't read back as written")
    except WRITE_ERRORS as exc:
        why = getattr(exc, "message", None) or str(exc) or type(exc).__name__
        if isinstance(exc, subprocess.TimeoutExpired):
            raise _timed_out(exc) from exc
        try:
            partition.write(current, runs)
            put_back = _sha256(partition.read()) == _sha256(current)
        except WRITE_ERRORS:
            put_back = False
        if not put_back:
            raise BootLogoError(f"The boot partition could not be written ({why}), and what it held before could "
                                "not be put back and verified.") from exc
        _save_record(paths, previous)
        if previous is None:
            Path(record["backup"]).unlink(missing_ok=True)
        raise BootLogoError(f"The boot partition could not be written ({why}); what it held before was put back "
                            "and verified.") from exc
    _save_record(paths, {**record, "written": _sha256(desired)})


def _timed_out(exc) -> BootLogoError:
    # The timed-out dd may still be writing as root: a write back now could race it.
    return BootLogoError(f"The boot partition's write didn't finish in time ({exc}) and may still be running; wait a "
                         "minute before running it again.")


def _recover(paths, partition: Partition, record: dict, current: bytes, *, reporter) -> tuple[bytes, dict | None]:
    """After a write that didn't finish: the partition and its record once the partition holds an image whole, QIDI's
    from the backup unless it already holds QIDI's or the one being written."""
    if _sha256(current) == record["written"]:
        record = {key: value for key, value in record.items() if key != "pending"}
        _save_record(paths, record)
        return current, record
    if _sha256(current) != record["original"]:
        backup = _record_backup(paths, record)
        try:
            original = backup.read_bytes()
        except OSError:
            original = b""
        if _sha256(original) != record["original"] or len(original) != len(current):
            raise BootLogoError(f"An earlier run left the boot partition partly written, and its saved copy, "
                                f"{backup}, is missing or doesn't match its record; the partition was left as it is.")
        reporter.line("  Putting back QIDI's boot partition, which an earlier run left partly written...")
        try:
            partition.write(original, changed_blocks(current, original, _entry_blocks(original)))
        except subprocess.TimeoutExpired as exc:
            raise _timed_out(exc) from exc
        if _sha256(partition.read()) != record["original"]:
            raise BootLogoError(f"QIDI's boot partition didn't read back as written from {backup}.")
        current = original
    _save_record(paths, None)
    return current, None


def apply(paths, partition: Partition, *, reporter) -> bool:
    """Put Valve Oil's logo in the boot partition; whether it was written. Leaves an unreviewed partition alone."""
    if not partition.exists():
        return False
    current = partition.read()
    record = _load_record(paths)
    if record is not None and record.get("pending"):
        current, record = _recover(paths, partition, record, current, reporter=reporter)
    try:
        desired = patched(current, _logo_rows())
        _check_reviewed(current, desired, record)
    except BootLogoError as exc:
        reporter.line(f"  Kept QIDI's boot logo: {exc.message}")
        return False
    if desired == current:
        return False
    previous = record
    if record is None or record.get("written") != _sha256(current):
        # QIDI's partition (or one QIDI changed since): save it, on disk, before anything is written.
        backup = _backup_path(paths, _sha256(current))
        atomic_write_bytes(backup, current, mode=0o644)
        if _sha256(backup.read_bytes()) != _sha256(current):
            raise BootLogoError("The boot partition's backup could not be verified.")
        record = {"original": _sha256(current), "backup": str(backup)}
    else:
        record = {**record, "backup": str(_record_backup(paths, record))}
    reporter.line("  Writing Valve Oil's boot logo...")
    _write(paths, partition, current, desired, changed_blocks(current, desired, _entry_blocks(current)), record,
           previous)
    return True


def restore(paths, partition: Partition, *, reporter) -> None:
    """Put QIDI's logo back while the partition holds what Valve Oil wrote; then forget the record and backup, once
    the partition holds QIDI's bytes."""
    record = _load_record(paths)
    if record is None or not partition.exists():
        return
    backup, original_sha256 = _record_backup(paths, record), record["original"]
    current = partition.read()
    if record.get("pending"):
        current, record = _recover(paths, partition, record, current, reporter=reporter)
    if record is not None and _sha256(current) == record["written"]:
        try:
            original = backup.read_bytes()
        except OSError as exc:
            raise BootLogoError(f"The boot partition's backup is missing: {backup}") from exc
        if _sha256(original) != original_sha256 or len(original) != len(current):
            raise BootLogoError(f"The boot partition's backup doesn't match its record: {backup}")
        reporter.line("  Putting QIDI's boot logo back...")
        _write(paths, partition, current, original, changed_blocks(current, original, _entry_blocks(original)),
               record, record)
        current = original
    if _sha256(current) != original_sha256:
        reporter.line(f"  The boot partition changed since Valve Oil wrote its logo; it was left as it is, and QIDI's "
                      f"is still saved in {backup}.")
        return
    atomic_delete(record_path(paths))
    backup.unlink(missing_ok=True)


def _report_unfinished(paths, reporter, rerun: str) -> bool:
    """Say what a write left pending means and what to do; whether one was."""
    record = _load_record(paths)
    if record is None or not record.get("pending"):
        return False
    backup = _record_backup(paths, record)
    try:
        usable = _sha256(backup.read_bytes()) == record["original"]
    except OSError:
        usable = False
    if usable:
        reporter.line(f"  WARNING: The boot partition may be partly written. Run the {rerun} again: it puts QIDI's "
                      f"partition back from {backup} first.")
    else:
        reporter.line(f"  WARNING: The boot partition may be partly written, and its saved copy, {backup}, is missing "
                      "or doesn't match its record, so the partition was left as it is. To have QIDI's put back, put "
                      f"the saved copy, or a copy of QIDI's boot partition, at {backup} and run the {rerun} again; "
                      f"to keep the partition as it is, delete {record_path(paths)}.")
    return True


def _partition(paths, environ, *, reporter, input_stream, run) -> Partition | None:
    """The printer's boot partition, or under a test system root its stand-in; None for any other test run."""
    root = environ.get(SYSTEM_ROOT_ENV)
    if not root and paths.printer_data_root != DEFAULT_PRINTER_DATA_ROOT:
        return None
    password = authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)
    return Partition(Path(root or "/") / DEVICE.lstrip("/"), password=password, run=run)


def _unsupported_screen(environ) -> str | None:
    """Why the logo doesn't fit the touchscreen; None when it does, or when the framebuffer can't be read."""
    root = Path(environ.get(SYSTEM_ROOT_ENV) or "/")
    return update_screen.unsupported_reason(str(root / update_screen.FRAMEBUFFER.lstrip("/")))


def install(paths, *, reporter, environ, input_stream=None, run=subprocess.run) -> None:
    """An install's step: Valve Oil's boot logo, or QIDI's kept with the reason. Never fails the install."""
    try:
        if unsupported := _unsupported_screen(environ):
            # The logo is drawn for one screen size: on another the partition isn't even read.
            reporter.line(f"  Kept QIDI's boot logo: {unsupported}.")
            return
        partition = _partition(paths, environ, reporter=reporter, input_stream=input_stream, run=run)
        if partition is not None:
            apply(paths, partition, reporter=reporter)
    except WRITE_ERRORS as exc:
        reporter.line(f"  Kept QIDI's boot logo: {getattr(exc, 'message', None) or exc}")
        _report_unfinished(paths, reporter, "installer")


def uninstall(paths, *, reporter, environ, input_stream=None, run=subprocess.run) -> None:
    """Uninstall's step: QIDI's boot logo back. A failure is reported with what to do; the uninstall goes on."""
    if _load_record(paths) is None:
        return
    try:
        partition = _partition(paths, environ, reporter=reporter, input_stream=input_stream, run=run)
        if partition is not None:
            restore(paths, partition, reporter=reporter)
    except WRITE_ERRORS as exc:
        if _load_record(paths) is not None and _load_record(paths).get("pending"):
            reporter.line(f"  QIDI's boot logo could not be put back: {getattr(exc, 'message', None) or exc}")
            _report_unfinished(paths, reporter, "uninstall")
            return
        reporter.line(f"  QIDI's boot logo could not be put back ({getattr(exc, 'message', None) or exc}); the "
                      f"partition QIDI shipped is saved in {_record_backup(paths, _load_record(paths))}.")


def dry_run_line(environ) -> str:
    if unsupported := _unsupported_screen(environ):
        return (f"Boot logo dry-run: QIDI's boot logo would stay, since {unsupported}. Nothing was read or "
                "written.")
    return ("Boot logo dry-run: would replace QIDI's boot logo with Valve Oil's when the boot partition holds a boot "
            "image of the reviewed layout, and, where its logos carry hashes, as on the Q2, a boot image Valve Oil has "
            "checked. Nothing was read or written.")
