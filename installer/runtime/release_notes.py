"""What changed in the releases after the installed one, from the "What's Changed" section of each GitHub release, for
the Updates page in Valve Oil UI and on the VO screen.

prefetch() runs before the update check takes the installer lock, as the release checksum fetch does, and only when
that check asked GitHub for the latest release and found one newer than the installed release. It reads GitHub's release
list ten at a time, newest first, until it reaches the installed release or has read MAX_RELEASES, and keeps each
release's What's Changed lines in a cache file. Each page is asked for with its last ETag, so an unchanged page costs
nothing against the 60 requests an hour GitHub allows an address without a login. notes_for() reads the cache under the
lock. A fetch that fails keeps what the cache has, since the notes are only shown.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from .auto_update import newer_release, version_key
from .fs_atomic import atomic_write_text
from .naming import CACHE_DIRECTORY, REPOSITORY_URL

API_URL = REPOSITORY_URL.replace("https://github.com/", "https://api.github.com/repos/", 1) + "/releases"
CACHE_FILE = f"{CACHE_DIRECTORY}/release-notes.json"
PAGE_SIZE = 10
MAX_RELEASES = 30
# A page is about 200 KB, nearly all of it the releases' downloads; the cap stops a runaway answer.
MAX_PAGE_BYTES = 1024 * 1024
# What one release shows, kept well inside the status file's size limit (valve_oil_status.MAX_BYTES).
MAX_CHANGES = 50
MAX_TITLE = 200
# Across all the releases shown; past it, the compare page stands for the rest.
MAX_SHOWN = 200
TIMEOUT = 20

_HEADING = re.compile(r"^#+\s*(.*?)\s*$")
_ITEM = re.compile(r"^[*-]\s+(.+?)\s*$")
# GitHub's generated line: "<title> by @<user> in https://github.com/<owner>/<repo>/pull/<n>".
_GENERATED = re.compile(r"^(.+?)\s+by\s+@[\w.-]+(?:\[bot\])?\s+in\s+https://github\.com/[\w.-]+/[\w.-]+/pull/(\d+)$")


def cache_path(paths) -> Path:
    return paths.printer_data_root.parent / CACHE_FILE


def changes_from_body(body: str) -> list[dict]:
    """The What's Changed lines of a release's text, each as its title and its pull request's page."""
    changes: list[dict] = []
    in_section = False
    for line in body.splitlines():
        text = line.strip()
        heading = _HEADING.match(text)
        if heading:
            in_section = heading.group(1).replace("’", "'").lower() == "what's changed"
            continue
        item = _ITEM.match(text) if in_section else None
        if item is None:
            continue
        title, url = item.group(1), None
        generated = _GENERATED.match(title)
        if generated:
            title, url = generated.group(1), f"{REPOSITORY_URL}/pull/{generated.group(2)}"
        changes.append({"title": title[:MAX_TITLE], "url": url})
        if len(changes) == MAX_CHANGES:
            break
    return changes


def _releases_from_page(data) -> list[dict]:
    releases = []
    for release in data if isinstance(data, list) else ():
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag, body = release.get("tag_name"), release.get("body")
        version = tag[1:] if isinstance(tag, str) and tag.startswith("v") else tag
        if version_key(version) is None:
            continue
        releases.append({"version": version, "changes": changes_from_body(body if isinstance(body, str) else "")})
    return releases


def _load(paths) -> dict:
    try:
        path = cache_path(paths)
        data = json.loads(path.read_text(encoding="utf-8")) if not path.is_symlink() else {}
    except (OSError, ValueError):
        return {}
    pages = data.get("pages") if isinstance(data, dict) else None
    return pages if isinstance(pages, dict) else {}


def _fetch_page(page: int, etag: str | None, *, urlopen) -> tuple[str | None, list[dict]] | None:
    """The page's ETag and releases; None when GitHub answered that it hasn't changed since `etag`."""
    request = urllib.request.Request(f"{API_URL}?per_page={PAGE_SIZE}&page={page}", headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "Valve-Oil-update-check",
        **({"If-None-Match": etag} if etag else {}),
    })
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            body = response.read(MAX_PAGE_BYTES + 1)
            headers = getattr(response, "headers", None)
            new_etag = headers.get("ETag") if headers is not None else None
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 304 and etag:
            return None
        raise
    if len(body) > MAX_PAGE_BYTES:
        raise ValueError("GitHub's release list is larger than expected.")
    return (new_etag if isinstance(new_etag, str) else None), _releases_from_page(json.loads(body))


def prefetch(paths, *, installed: str | None, latest: str | None, urlopen=urllib.request.urlopen) -> None:
    """Bring the cache up to date for a release newer than the installed one. Never raises."""
    if not newer_release(latest, installed):
        return
    cached = _load(paths)
    pages: dict[str, dict] = {}
    try:
        for page in range(1, MAX_RELEASES // PAGE_SIZE + 1):
            entry = cached.get(str(page)) if isinstance(cached.get(str(page)), dict) else {}
            etag = entry.get("etag") if isinstance(entry.get("etag"), str) else None
            answer = _fetch_page(page, etag, urlopen=urlopen)
            if answer is None:
                releases = entry.get("releases") if isinstance(entry.get("releases"), list) else []
                pages[str(page)] = {"etag": etag, "releases": releases}
            else:
                etag, releases = answer
                pages[str(page)] = {"etag": etag, "releases": releases}
            reached = any(not newer_release(release.get("version"), installed) for release in releases
                          if isinstance(release, dict))
            if reached or len(releases) < PAGE_SIZE:
                break
    except Exception:  # noqa: BLE001 - the notes are only shown; the check goes on without them
        pass
    if not pages:
        return
    path = cache_path(paths)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, json.dumps({"pages": pages}, sort_keys=True) + "\n", mode=0o644)
    except OSError:
        pass


def notes_for(paths, *, installed: str | None, latest: str | None) -> tuple[tuple[dict, ...], str | None]:
    """The cached notes of each release after `installed` up to `latest`, newest first, leaving out releases without
    any, and GitHub's compare page when they stop short of the installed release."""
    if not newer_release(latest, installed):
        return (), None
    known: dict[str, list[dict]] = {}
    for _, entry in sorted(_load(paths).items(), key=lambda item: item[0]):
        releases = entry.get("releases") if isinstance(entry, dict) else None
        for release in releases if isinstance(releases, list) else ():
            version = release.get("version") if isinstance(release, dict) else None
            if version_key(version) is not None and version not in known:
                known[version] = [
                    {"title": change["title"], "url": change.get("url") if isinstance(change.get("url"), str) else None}
                    for change in release.get("changes") or () if isinstance(change, dict)
                    and isinstance(change.get("title"), str) and change["title"]
                ][:MAX_CHANGES]
    if not known:
        return (), None
    wanted = sorted((version for version in known if newer_release(version, installed)
                     and not newer_release(version, latest)), key=version_key, reverse=True)
    notes, shown = [], 0
    reached = any(not newer_release(version, installed) for version in known)
    for version in wanted:
        if shown + len(known[version]) > MAX_SHOWN:
            reached = False
            break
        if known[version]:
            notes.append({"version": version, "changes": known[version]})
            shown += len(known[version])
    more = None if reached else f"{REPOSITORY_URL}/compare/v{installed}...v{latest}"
    return tuple(notes), more
