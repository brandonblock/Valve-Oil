#!/usr/bin/env python3
"""Check Valve Oil's board firmware against QIDI's pinned Max 4 release, without a printer.

Downloads the release the THR manifest pins, kept between runs in the cache scripts/vo_cache.py names, checks the THR
image the bundle carries and its transfer safety, checks the Box and mainboard patches against the stock images the
release holds, and checks each Box image a printer's package carries in place of the stock image (read from that
package's restore set). scripts/build_open_thr_firmware.py builds the THR image from source, which needs Docker. Needs
firmware/check-requirements.txt.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from scripts.vo_cache import cache_dir  # noqa: E402

BUILD = REPO_ROOT / "build"
THR_MANIFEST = REPO_ROOT / "firmware/thr-02.02.01.08.json"
CACHE = cache_dir("qidi")


def run(*args: str | Path) -> None:
    print("+", " ".join(str(arg) for arg in args), flush=True)
    subprocess.run([sys.executable, *(str(arg) for arg in args)], cwd=REPO_ROOT, check=True)


def stock_archive(manifest: dict) -> Path:
    pinned = manifest["stock_archive"]
    digest = pinned.get("sha256")
    stock = CACHE / f"{digest or 'unpinned'}-{pinned['filename']}"
    if stock.exists() and (not digest or hashlib.sha256(stock.read_bytes()).hexdigest() == digest):
        return stock
    CACHE.mkdir(parents=True, exist_ok=True)
    print(f"Downloading {pinned['url']} to {CACHE}", flush=True)
    partial = stock.with_name(stock.name + ".part")
    with urllib.request.urlopen(pinned["url"]) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
    if digest and hashlib.sha256(partial.read_bytes()).hexdigest() != digest:
        partial.unlink()
        raise SystemExit(f"{pinned['url']} doesn't match the sha256 {THR_MANIFEST.name} pins")
    partial.replace(stock)
    return stock


def carried_image(sha256: str) -> bytes:
    """QIDI's board image a printer's package carries, from the restore set installer/package.yaml pins it in."""
    from installer.runtime.manifest import load_manifest
    from scripts.usb_drive_image import fetch_restore_image

    return fetch_restore_image(load_manifest(REPO_ROOT / "installer/package.yaml"), sha256, CACHE)


def thr_image() -> Path:
    """The THR image the bundle carries, once it is the one every THR manifest pins."""
    from scripts.build_open_thr_firmware import pinned_image

    pinned = pinned_image()
    path = REPO_ROOT / "firmware/thr-open" / f"{pinned['version']}.bin"
    data = path.read_bytes()
    if (hashlib.sha256(data).hexdigest(), len(data)) != (pinned["sha256"], pinned["size"]):
        raise SystemExit(f"{path} isn't the image the THR manifests pin")
    return path


def main() -> int:
    # Fail before the download and build rather than after them.
    try:
        import capstone  # noqa: F401
        import unicorn  # noqa: F401
    except ImportError as error:
        raise SystemExit(f"Missing checking dependency: {error}. Install firmware/check-requirements.txt "
                         "(firmware/README.md), or run with .venv-thr/bin/python.")
    manifest = json.loads(THR_MANIFEST.read_text())
    archive = stock_archive(manifest)
    BUILD.mkdir(exist_ok=True)

    with zipfile.ZipFile(archive) as release:
        stock_thr = BUILD / "stock-thr.bin"
        stock_thr.write_bytes(release.read(manifest["thr"]["member"]))
        for kept in manifest["thr"]["original_bytes"]:
            offset, original = int(kept["offset"], 0), bytes.fromhex(kept["bytes"])
            if stock_thr.read_bytes()[offset:][:len(original)] != original:
                raise SystemExit(f"{THR_MANIFEST.name} keeps bytes at {offset:#x} that QIDI's image doesn't have")
        # QIDI's Max 4 release holds the Box and mainboard images too; each manifest names its own by hash.
        images = {hashlib.sha256(release.read(name)).hexdigest(): release.read(name)
                  for name in release.namelist() if name.endswith(".bin")}
    open_thr = thr_image()
    run("scripts/check_open_thr_firmware.py", "--image", open_thr, "--stock-archive", archive)
    run("scripts/check_thr_flashing.py", "--stock-image", stock_thr, "--patched-image", open_thr)

    for board, path in (("box", "firmware/max4-box-valve-oil-v5.json"), ("mcu", "firmware/max4-mcu-valve-oil-v1.json")):
        board_manifest = json.loads((REPO_ROOT / path).read_text())
        image = BUILD / f"stock-{board}.bin"
        image.write_bytes(images[board_manifest[board]["stock_sha256"]])
        carried = []
        for entry in board_manifest[board].get("carried", ()):
            carried += ["--carried-image", BUILD / f"carried-{board}-{entry['version']}.bin"]
            carried[-1].write_bytes(carried_image(entry["sha256"]))
        run(f"scripts/check_{board}_firmware.py", "--stock-image", image, *carried)

    print("Firmware checks passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
