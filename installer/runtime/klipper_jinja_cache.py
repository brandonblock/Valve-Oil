from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from .errors import InstallerError
from .naming import has_marker


# Klipper's compiled G-code templates, kept between starts. The module is installed in Klipper's virtualenv and a .pth
# file imports it when that Python starts, before Klipper loads its configuration, so QIDI's Klipper and Valve Oil's
# both use it from their first template. Klipper writes the cache file itself; removing the module and the path file
# restores stock Klipper, and the cache file goes with them.
MODULE_OPERATION = "klipper_jinja_cache_module"
PATH_OPERATION = "klipper_jinja_cache_path"
SITE_PACKAGES = "/home/qidi/klippy-env/lib/python3.9/site-packages"
MODULE_NAME = "vo_klipper_jinja_cache"
MODULE_FILE = f"{SITE_PACKAGES}/{MODULE_NAME}.py"
PATH_FILE = f"{SITE_PACKAGES}/vo-klipper-jinja-cache.pth"
RESTART_SERVICE = "klipper.service"
MODULE_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_klipper_jinja_cache.py"
# What Klipper writes in printer_data once it is ready (the module's CACHE_FILE).
CACHE_NAME = ".vo_klipper_jinja_cache"
CACHE_FILE = f"/home/qidi/printer_data/{CACHE_NAME}"
# Package-created files start with a marker line so later package versions replace earlier ones.
MODULE_MARKER = "# vo:klipper-jinja-cache\n"
PATH_MARKER = "# vo:klipper-jinja-cache-path\n"
PATH_CONTENT = PATH_MARKER + f"import {MODULE_NAME}\n"


@lru_cache(maxsize=1)
def module_source() -> str:
    try:
        source = MODULE_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError("Klipper's template cache module is missing from the package.") from exc
    if not source.startswith(MODULE_MARKER):
        raise InstallerError("Klipper's template cache module is missing its marker line.")
    if f'CACHE_FILE = "{CACHE_FILE}"' not in source:
        raise InstallerError("Klipper's template cache module names another cache file.")
    compile(source, f"{MODULE_NAME}.py", "exec")
    return source


def _patch_created(current: str, content: str, marker: str, path: str) -> str:
    if current == "" or has_marker(current, marker):
        return content
    raise InstallerError(f"Existing {path} is unrecognized and was preserved.")


def patch_module(current: str) -> str:
    return _patch_created(current, module_source(), MODULE_MARKER, MODULE_FILE)


def patch_path_file(current: str) -> str:
    return _patch_created(current, PATH_CONTENT, PATH_MARKER, PATH_FILE)
