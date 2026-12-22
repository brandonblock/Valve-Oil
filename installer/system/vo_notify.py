#!/usr/bin/env python3
"""Sends Valve Oil's notifications through Apprise, for `vo-services notify` (rust/vo-services/src/notify/).

    vo_notify.py <wheels folder> <cache folder> services | check | send

The service runs it for one job at a time and it exits, so the printer holds Apprise's memory only while a message goes
out. Apprise and what it needs come in the bundle as wheels (installer/package.yaml `system_optimizations.apprise`). The
first job unpacks them into the cache folder, so a printer without a destination never does.

- `services` prints each service Apprise knows, with the fields its address is made of, and keeps the list beside the
  unpacked packages for the next time.
- `check` reads {"url"} and prints {"ok": true, "service", "photo", "address"}, the address without its secrets, or
  {"ok": false, "error"}.
- `send` reads {"messages": [{"id", "url", "title", "body", "kind", "photo"}]} and prints {"results": [{"id", "ok",
  "error"}]}.

Any of them prints {"error"} when the packages can't be unpacked.

Runs under the printer's Python 3.9 with `-I`. Addresses hold tokens and passwords, so they come on standard input, not
the command line, and are taken out of every error.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import zipfile
from pathlib import Path

PREFIX = "apprise-"
UNPACKING = ".unpacking-"
MAX_ERROR = 300
# Services that show or log a message on the computer Apprise runs on, which here is the printer.
LOCAL_SERVICES = {"dbus", "glib", "gnome", "kde", "macosx", "qt", "syslog", "windows"}
KINDS = ("info", "success", "warning", "failure")
PLACEHOLDER = re.compile(r"{(\w+)}")


# ---- Apprise's packages ----

def unpacked(wheels_folder: Path, cache: Path) -> Path:
    """The folder Apprise is imported from, unpacked from the bundle's wheels when it isn't there whole."""
    wheels = sorted(wheels_folder.glob("*.whl"))
    if not wheels:
        # An update is swapping the bundle: the packages unpacked before still work.
        kept = sorted(cache.glob(f"{PREFIX}*"))
        if kept:
            return kept[-1]
        raise RuntimeError("its files are missing. Install Valve Oil again.")
    named = "\n".join(f"{wheel.name} {wheel.stat().st_size}" for wheel in wheels)
    target = cache / f"{PREFIX}{hashlib.sha256(named.encode()).hexdigest()[:16]}"
    # A power cut can leave unpacked files empty, so their sizes are looked at each time.
    if not whole(wheels, target):
        unpack(wheels, target)
    return target


def whole(wheels: list[Path], target: Path) -> bool:
    try:
        for wheel in wheels:
            with zipfile.ZipFile(wheel) as archive:
                for member in archive.infolist():
                    if not member.is_dir() and (target / member.filename).stat().st_size != member.file_size:
                        return False
    except OSError:
        return False
    return True


def unpack(wheels: list[Path], target: Path) -> None:
    cache = target.parent
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = cache / f"{UNPACKING}{os.getpid()}"
    for leftover in (*cache.glob(f"{UNPACKING}*"), target):
        shutil.rmtree(leftover, ignore_errors=True)
    staging.mkdir(mode=0o700)
    for wheel in wheels:
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(staging)
    staging.rename(target)
    for earlier in cache.glob(f"{PREFIX}*"):
        if earlier != target:
            shutil.rmtree(earlier, ignore_errors=True)


# ---- The services ----

def services(apprise) -> list[dict]:
    """Apprise's services as Valve Oil UI's form shows them."""
    found = [entry for entry in map(service, apprise.Apprise().details()["schemas"]) if entry]
    plugins = apprise.NotificationManager()
    for entry in found:
        # The service hands out a web link, such as Discord's webhook, that Apprise takes as it is.
        entry["link"] = plugins[entry["id"]].parse_native_url is not apprise.NotifyBase.parse_native_url
    return sorted(found, key=lambda entry: entry["name"].lower())


def service(raw: dict) -> dict | None:
    secure, plain = ([kind] if isinstance(kind, str) else list(kind or ())
                     for kind in (raw["secure_protocols"], raw["protocols"]))
    if not (secure or plain) or LOCAL_SERVICES & {*secure, *plain}:
        return None
    tokens = raw["details"]["tokens"]
    # One recipient (a topic, a chat ID) is also given by the list of recipients it belongs to, which takes its name
    # when it is the only kind.
    listed = {}
    labels = {}
    for name, token in tokens.items():
        if token["type"].startswith("list"):
            members = sorted(token.get("group") or ())
            listed.update({member: name for member in members})
            labels[name] = str(tokens[members[0]]["name"] if len(members) == 1 else token["name"])
    formats: dict[frozenset, str] = {}
    for template in raw["details"]["templates"]:
        template = PLACEHOLDER.sub(lambda match: "{%s}" % listed.get(match[1], match[1]), str(template))
        formats.setdefault(frozenset(PLACEHOLDER.findall(template)) - {"schema"}, template)
    # The host's field takes a port with it, and a path is left to a whole address, where the rest has a format alone.
    formats = {names: template for names, template in formats.items()
               if not names & {"port", "path"} or names - {"port", "path"} not in formats}
    order = [name for template in sorted(formats.values(), key=len, reverse=True) for name in PLACEHOLDER.findall(template)]
    used = [name for name in dict.fromkeys(order) if name != "schema"]
    if any(name not in tokens for name in used):
        return None
    return {
        "id": (secure or plain)[0],
        # The schema for an unencrypted connection, where the service has both.
        "plain": plain[0] if secure and plain else None,
        "name": str(raw["service_name"]),
        "guide": str(raw["setup_url"] or raw["service_url"] or ""),
        "photo": bool(raw.get("attachment_support")),
        "fields": [{
            "id": name,
            "name": labels.get(name) or str(tokens[name]["name"]),
            "required": all(name in names for names in formats),
            "list": tokens[name]["type"].startswith("list"),
        } for name in used],
        "formats": list(formats.values()),
    }


# ---- Addresses and messages ----

def check(apprise, url: str) -> dict:
    with apprise.LogCapture(level=apprise.logging.WARNING) as log:
        target = apprise.Apprise.instantiate(url, suppress_exceptions=True)
        said = log.getvalue()
    if target is None:
        return {"ok": False, "error": reason(said, url) or "Apprise doesn't recognize this address."}
    return {"ok": True, "service": str(target.service_name), "photo": bool(target.attachment_support),
            "address": masked(target.url(privacy=True))}


def masked(address: str) -> str:
    """The address as Apprise masks it, with its options left off and the long parts of its path masked too: Apprise
    shows whole a webhook's path and an ntfy topic, and knowing either is enough to use it."""
    scheme, _, rest = address.split("?", 1)[0].partition("://")
    host, *path = rest.split("/")
    if not any(path) and not re.search(r"[.:@]", host):  # ntfys://topic
        path, host = [host, *path], ""

    def mask(part: str) -> str:
        return f"{part[0]}...{part[-1]}" if len(part) >= 8 else part

    return f"{scheme}://" + "/".join([host, *map(mask, path)] if host else map(mask, path))


def send(apprise, message: dict) -> dict:
    url = message["url"]
    kind = message.get("kind") if message.get("kind") in KINDS else KINDS[0]
    photo = message.get("photo")
    with apprise.LogCapture(level=apprise.logging.WARNING) as log:
        try:
            target = apprise.Apprise()
            sent = target.add(url) and target.notify(body=message["body"], title=message["title"], notify_type=kind,
                                                     attach=[photo] if photo else None)
        except Exception as error:  # a service's own bug is that message's failure, not the others'
            sent = False
            print(f"{type(error).__name__}: {error}", file=log)
        said = log.getvalue()
    if sent:
        return {"id": message["id"], "ok": True, "error": None}
    return {"id": message["id"], "ok": False, "error": reason(said, url) or "The service didn't take the message."}


def reason(said: str, url: str) -> str:
    """The last thing Apprise logged, without the address's tokens and passwords."""
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    if not lines:
        return ""
    # Apprise's lines start with the time and the level.
    text = re.sub(r"^\S+ \S+ - \w+ - ", "", lines[-1])
    for part in sorted(set(re.split(r"[/@:?&=,]+", url)), key=len, reverse=True):
        if len(part) >= 6:
            text = text.replace(part, "…")
    return text[:MAX_ERROR]


def main(argv: list[str]) -> int:
    wheels, cache, job = Path(argv[1]), Path(argv[2]), argv[3]
    try:
        # Out of memory during a print, the kernel ends this before Klipper.
        Path("/proc/self/oom_score_adj").write_text("1000")
    except OSError:
        pass
    given = json.load(sys.stdin) if job != "services" else {}
    try:
        folder = unpacked(wheels, cache)
    except (OSError, RuntimeError, zipfile.BadZipFile) as error:
        json.dump({"error": f"Apprise couldn't be unpacked: {error}"}, sys.stdout)
        return 1
    listed = folder / "services.json"
    if job == "services":
        try:
            sys.stdout.write(json.dumps(json.loads(listed.read_text(encoding="utf-8"))))
            return 0
        except (OSError, ValueError):
            pass  # the first time, or a power cut left it short
    sys.path.insert(0, str(folder))
    import apprise

    if job == "services":
        answer = {"services": services(apprise)}
        listed.write_text(json.dumps(answer), encoding="utf-8")
    elif job == "check":
        answer = check(apprise, given["url"])
    elif job == "send":
        answer = {"results": [send(apprise, message) for message in given["messages"]]}
    else:
        raise SystemExit(f"unknown job: {job}")
    json.dump(answer, sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
