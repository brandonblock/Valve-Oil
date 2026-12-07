"""Removing a Shake&Tune the operator installed by hand, which Valve Oil's own Shake&Tune replaces on both Klippers.

Upstream's install.sh clones Frix-x/klippain-shaketune to ~/klippain_shaketune, links its shaketune package into
QIDI's Klipper as klippy/extras/shaketune, and adds an [update_manager Klippain-ShakeTune] section to moonraker.conf.
The operator adds a [shaketune] section to the config. An install recognizes that install by its link and removes, in
an order that keeps Klipper able to start after any step:

1. the operator's [shaketune] section, wherever it is in the config files Klipper reads (its header and option lines;
   comments stay)
2. links in the config folder that lead into the checkout, with the [include] lines that load them
3. the link in QIDI's Klipper
4. each [update_manager] section in moonraker.conf whose path is the checkout, then Moonraker restarts
5. the checkout, when it is a folder in the printer user's home

Results in config/ShakeTune_results, or wherever the section's result_folder put them, stay. The config backup the
install took first holds every config file this changes. Nothing is kept for uninstall: the user chose to remove a
hand install outright. Something at the link's path that isn't upstream's install is left alone and said. Nothing here
fails an install: a step that can't be done is said, and the next install tries again.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import klipper_cfg, printer_disruption
from .errors import InstallerError
from .fs_atomic import atomic_write_text

EXTRAS_LINK = "klippy/extras/shaketune"
CONFIG_DIR = "config"
PRINTER_CFG = "config/printer.cfg"
MOONRAKER_CONF = "config/moonraker.conf"
SECTION = "shaketune"
UPDATE_MANAGER = "update_manager"
GIT_REMOTE = "klippain-shaketune"
TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class HandInstall:
    link: Path
    checkout: Path


def find(paths) -> tuple[HandInstall | None, str | None]:
    """Upstream's hand install, or None with what was found instead (None when nothing is there)."""
    link = paths.managed_klipper_root / EXTRAS_LINK
    if not link.is_symlink():
        if link.exists():
            return None, f"{link} isn't a link to Shake&Tune, so Valve Oil left it alone."
        return None, None
    try:
        package = link.resolve(strict=True)
    except (OSError, RuntimeError):
        return None, f"{link} is a link to nothing, so Valve Oil left it alone."
    checkout = package.parent
    if not _is_upstream(package, checkout):
        return None, f"{link} doesn't lead to a Shake&Tune checkout, so Valve Oil left it alone."
    return HandInstall(link=link, checkout=checkout), None


def _is_upstream(package: Path, checkout: Path) -> bool:
    if package.name != "shaketune" or not (package / "shaketune.py").is_file() \
            or not (package / "__init__.py").is_file():
        return False
    for marker, word in ((checkout / "install.sh", "shaketune"), (checkout / ".git" / "config", GIT_REMOTE)):
        try:
            if marker.is_file() and word in marker.read_text(encoding="utf-8", errors="replace").lower():
                return True
        except OSError:
            continue
    return False


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
    except ValueError:
        return False
    return True


def _config_files(printer_cfg: Path) -> list[Path]:
    """The config files Klipper reads: printer.cfg and what its [include] sections load, in order."""
    files: list[Path] = []
    seen: set[str] = set()

    def visit(path: Path) -> None:
        key = os.path.realpath(path)
        if key in seen or not path.is_file():
            return
        seen.add(key)
        files.append(path)
        try:
            text = klipper_cfg.read_text(path)
        except (OSError, UnicodeDecodeError):
            return
        for pattern in _includes(text):
            for name in sorted(glob.glob(os.path.join(path.parent, pattern))):
                visit(Path(name))

    visit(printer_cfg)
    return files


def _includes(text: str) -> list[str]:
    patterns = []
    for line in text.splitlines():
        match = klipper_cfg.SECTION_RE.match(line)
        if match and match.group("name").strip().startswith("include "):
            patterns.append(match.group("name").strip()[len("include "):].strip())
    return patterns


def without_section(text: str, section: str = SECTION) -> str:
    """The text without each [section]'s header and option lines; its comments and blank lines stay."""
    lines = text.splitlines(keepends=True)
    drop: set[int] = set()
    for span in klipper_cfg._section_spans(lines):
        if span.name != section:
            continue
        drop.add(span.header_index)
        for index in range(span.option_start, span.option_end):
            stripped = lines[index].strip()
            if stripped and not stripped.startswith(klipper_cfg.COMMENT_PREFIXES):
                drop.add(index)
    return "".join(line for index, line in enumerate(lines) if index not in drop)


def without_includes(text: str, folder: Path, removed: list[Path]) -> str:
    """The text without [include] lines that load a removed link or something inside it."""
    kept = []
    for line in text.splitlines(keepends=True):
        match = klipper_cfg.SECTION_RE.match(line)
        name = match.group("name").strip() if match else ""
        if name.startswith("include "):
            target = os.path.normpath(os.path.join(folder, name[len("include "):].strip()))
            if any(target == str(link) or target.startswith(str(link) + os.sep) for link in removed):
                continue
        kept.append(line)
    return "".join(kept)


def _config_links(config: Path, checkout: Path) -> list[Path]:
    """Links in the config folder that lead into the checkout; links aren't followed."""
    links = []
    for root, dirs, files in os.walk(config, followlinks=False):
        for name in dirs + files:
            path = Path(root) / name
            if not path.is_symlink():
                continue
            try:
                target = path.resolve(strict=False)
            except (OSError, RuntimeError):
                continue
            if _inside(target, checkout):
                links.append(path)
    return sorted(links)


def _moonraker_sections(text: str, checkout: Path, home: Path) -> list[str]:
    """[update_manager <name>] sections whose path is the checkout."""
    names = []
    for span in klipper_cfg._section_spans(text.splitlines(keepends=True)):
        if not span.name.startswith(UPDATE_MANAGER + " "):
            continue
        try:
            value = klipper_cfg.option_value(text, span.name, "path")
        except klipper_cfg.TargetResolutionError:
            continue
        if value == "~" or value.startswith("~/"):
            value = str(home) + value[1:]
        if os.path.realpath(value) == os.path.realpath(checkout):
            names.append(span.name)
    return names


def remove_hand_install(paths, *, reporter, urlopen=urllib.request.urlopen) -> None:
    found, note = find(paths)
    if note:
        reporter.line(f"  {note}")
    if found is None:
        return
    reporter.line(f"  Removing Shake&Tune installed by hand from {found.checkout}; Valve Oil's own Shake&Tune "
                  f"replaces it.")
    home = paths.printer_data_root.parent
    config = paths.printer_data_root / CONFIG_DIR
    try:
        _remove(paths, found, home=home, config=config, reporter=reporter, urlopen=urlopen)
    except OSError as exc:
        reporter.line(f"  Shake&Tune's hand install wasn't all removed ({exc}). The next install tries again.")


def _remove(paths, found: HandInstall, *, home: Path, config: Path, reporter, urlopen) -> None:
    checkout = found.checkout
    links = _config_links(config, checkout)
    # 1 and 2: the config Klipper reads no longer names Shake&Tune or loads its files.
    for path in _config_files(paths.printer_data_root / PRINTER_CFG):
        if _inside(Path(os.path.realpath(path)), checkout) or any(_inside(path, link) for link in links):
            continue
        text = klipper_cfg.read_text(path)
        changed = without_includes(without_section(text), path.parent, links)
        if changed == text:
            continue
        relative = path.relative_to(paths.printer_data_root) if _inside(path, paths.printer_data_root) else path
        if path.is_symlink():
            reporter.line(f"  {relative} is a link, so its [shaketune] section or includes were left; remove them "
                          f"by hand.")
            continue
        atomic_write_text(path, changed)
        if klipper_cfg.has_section(text, SECTION):
            reporter.line(f"  Removed the [shaketune] section from {relative}.")
        if without_includes(text, path.parent, links) != text:
            reporter.line(f"  Removed the [include] lines for Shake&Tune's files from {relative}.")
    for link in links:
        link.unlink()
        reporter.line(f"  Removed the link {link.relative_to(paths.printer_data_root)}.")
    # 3: Klipper no longer finds upstream's package.
    found.link.unlink()
    reporter.line(f"  Removed the link {found.link}.")
    # 4: Moonraker no longer updates it.
    moonraker = paths.printer_data_root / MOONRAKER_CONF
    if moonraker.is_file() and not moonraker.is_symlink():
        text = klipper_cfg.read_text(moonraker)
        names = _moonraker_sections(text, checkout, home)
        if names:
            changed = text
            for name in names:
                changed = klipper_cfg.delete_section(changed, name)
            atomic_write_text(moonraker, changed)
            reporter.line(f"  Removed [{'], ['.join(names)}] from moonraker.conf.")
            _restart_moonraker(paths, reporter=reporter, urlopen=urlopen)
    # 5: the checkout itself.
    if checkout.parent.resolve() != home.resolve() or checkout == home:
        reporter.line(f"  {checkout} isn't a folder in {home}, so Valve Oil left it; delete it by hand if it's no "
                      f"longer wanted.")
        return
    shutil.rmtree(checkout)
    reporter.line(f"  Removed {checkout}.")


def _restart_moonraker(paths, *, reporter, urlopen) -> None:
    try:
        printer_disruption.ensure_no_print(paths, action="restart Moonraker")
        parts = urllib.parse.urlsplit(paths.moonraker_url)
        prefix = parts.path.removesuffix("/printer/objects/query")
        url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}/machine/services/restart", "", ""))
        request = urllib.request.Request(url, data=json.dumps({"service": "moonraker"}).encode("utf-8"),
                                         method="POST", headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            response.read()
    except (InstallerError, OSError, urllib.error.URLError, ValueError) as exc:
        exc = getattr(exc, "message", exc)
        reporter.line(f"  Moonraker wasn't restarted ({exc}); it drops Shake&Tune's update entry when it restarts.")
        return
    reporter.line("  Restarted Moonraker.")
