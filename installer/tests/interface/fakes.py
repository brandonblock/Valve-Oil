"""The fake commands a `harness.Printer` puts first on PATH and at their printer paths under its root. Each records
its call in `.fake/calls.jsonl` and keeps its state in `.fake/<command>.json` under the root, which tests read and set
through the `Printer`.

- `ip`: prohibit routes by protocol (`ip -4|-6 route show|replace|del ...`); addresses in `refuse` are refused.
- `systemctl`: units' active states (`is-active`, `start`, `stop`, `restart`); other verbs succeed.
- `systemd-run`: runs its command line as the current user, with `--setenv` and `--working-directory` applied and
  printer paths moved under the root; with `refuse` set it fails as systemd-run does when polkit refuses.
- `busctl`: answers from `answers`, keyed by its arguments joined by spaces.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ["VO_SERVICES_TEST_ROOT"])
FAKE = ROOT / ".fake"


def state(name):
    try:
        return json.loads((FAKE / f"{name}.json").read_text())
    except FileNotFoundError:
        return {}


def save(name, value):
    temporary = FAKE / f".{name}.{os.getpid()}.tmp"
    temporary.write_text(json.dumps(value))
    temporary.replace(FAKE / f"{name}.json")


def printer_path(path):
    mapped = ROOT / path.lstrip("/")
    return str(mapped) if path.startswith("/") and mapped.exists() else path


def ip(args):
    data = state("ip")
    routes = data.setdefault("routes", [])
    family = "-6" if args[:1] == ["-6"] else "-4"
    args = args[1:] if args[:1] in (["-4"], ["-6"]) else args
    if args[:2] == ["route", "show"] and args[2:3] == ["proto"]:
        for route in routes:
            if route["protocol"] == args[3] and (":" in route["address"]) == (family == "-6"):
                print(f"prohibit {route['address']} ")
        return 0
    if args[:3] in (["route", "replace", "prohibit"], ["route", "del", "prohibit"]) and args[4:5] == ["proto"]:
        route = {"address": args[3], "protocol": args[5]}
        if args[1] == "replace":
            if args[3] in data.get("refuse", []):
                print("RTNETLINK answers: Operation not permitted", file=sys.stderr)
                return 2
            if route not in routes:
                routes.append(route)
        elif route in routes:
            routes.remove(route)
        else:
            print("RTNETLINK answers: No such process", file=sys.stderr)
            return 2
        save("ip", data)
        return 0
    print(f"fake ip: unsupported {' '.join(args)}", file=sys.stderr)
    return 1


def systemctl(args):
    data = state("systemctl")
    units = data.setdefault("units", {})
    verb, rest = (args[0], args[1:]) if args else ("", [])
    if verb == "is-active":
        active = [units.get(unit, "inactive") for unit in rest]
        print("\n".join(active))
        return 0 if all(value == "active" for value in active) else 3
    if verb in ("start", "restart", "stop"):
        for unit in rest:
            units[unit] = "inactive" if verb == "stop" else "active"
        save("systemctl", data)
    return 0


def systemd_run(args):
    data = state("systemd-run")
    env, cwd = dict(os.environ), None
    while args and args[0].startswith("--"):
        option = args.pop(0)
        if option.startswith("--setenv="):
            name, _, value = option[len("--setenv="):].partition("=")
            env[name] = value
        elif option.startswith("--working-directory="):
            cwd = printer_path(option[len("--working-directory="):])
    if data.get("refuse"):
        print("Failed to start transient service unit: Access denied", file=sys.stderr)
        return 1
    if not args:
        return 1
    return subprocess.run([printer_path(args[0]), *args[1:]], env=env, cwd=cwd).returncode


def busctl(args):
    answer = state("busctl").get("answers", {}).get(" ".join(args))
    if answer is None:
        return 1
    sys.stdout.write(answer.get("stdout", ""))
    return answer.get("status", 0)


def main(name):
    args = sys.argv[1:]
    with (FAKE / "calls.jsonl").open("a") as calls:
        calls.write(json.dumps([name, *args]) + "\n")
    handler = {"ip": ip, "systemctl": systemctl, "systemd-run": systemd_run, "busctl": busctl}[name]
    sys.exit(handler(list(args)))
