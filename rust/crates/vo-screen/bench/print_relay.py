#!/usr/bin/env python3
"""Moonraker as a printer mid-print sees it, without printing: a Unix socket that passes everything through to the
real Moonraker except Klipper's status, which it replaces with a print's (the nozzle and bed holding, the chamber
warming, the toolhead moving, progress, layers, and filament used), once a second as Klipper sends it through
Moonraker.
Nothing is sent to Klipper, so nothing moves or heats. With `--status real` it passes Klipper's status through too,
and `--screensaver NAME` answers the VO screen's saved preferences with that screensaver (and `--sleep MINUTES` with
that sleep time), so standby can be measured with each one without saving a choice on the printer.

    python3 print_relay.py --listen /tmp/vo-print.sock [--moonraker ~/printer_data/comms/moonraker.sock]
        [--file 3DBenchy.gcode.3mf] [--status print|real] [--screensaver clock|off|logo|gallery|spools|stats|rain] [--sleep 1]

Then run the VO screen with VO_MOONRAKER_SOCKET=/tmp/vo-print.sock. Stdlib only, Python 3.7 or later.
"""
import argparse
import json
import math
import os
import random
import socket
import threading
import time

ETX = b"\x03"
RATE = 1.0  # seconds between status updates, as Klipper sends them on QIDI's Klipper and on Valve Oil's


class Print:
    """A print's status, advanced a step at a time."""

    def __init__(self, filename):
        self.filename = filename
        self.started = time.time() - 3600
        self.layer = 40
        self.used = 6000.0

    def status(self, t):
        elapsed = t - self.started
        progress = min(0.99, elapsed / 9000.0)
        speed = 120 + 80 * abs(math.sin(t * 1.3)) + random.uniform(-5, 5)
        self.used += speed * RATE * 0.02
        if random.random() < 0.01:
            self.layer += 1
        return {
            "extruder": {"temperature": round(250 + random.uniform(-0.6, 0.6), 2), "target": 250.0,
                         "power": round(0.45 + random.uniform(-0.05, 0.05), 3)},
            "heater_bed": {"temperature": round(60 + random.uniform(-0.2, 0.2), 2), "target": 60.0,
                           "power": round(0.22 + random.uniform(-0.03, 0.03), 3)},
            "heater_generic chamber": {"temperature": round(38 + elapsed / 3600.0 + random.uniform(-0.05, 0.05), 2),
                                       "target": 0.0, "power": 0.0},
            "motion_report": {"live_velocity": round(speed, 3), "live_extruder_velocity": round(speed * 0.033, 4)},
            "print_stats": {"state": "printing", "filename": self.filename, "print_duration": round(elapsed, 2),
                            "total_duration": round(elapsed + 60, 2), "filament_used": round(self.used, 2),
                            "info": {"current_layer": self.layer, "total_layer": 272}},
            "virtual_sdcard": {"progress": round(progress, 4), "is_active": True},
            "display_status": {"progress": round(progress, 2)},
        }


def frames(sock, buffer):
    """Reads ETX-ended frames; returns (frames, rest) or None when the socket closed."""
    data = sock.recv(65536)
    if not data:
        return None
    buffer += data
    parts = buffer.split(ETX)
    return parts[:-1], parts[-1]


def serve(client, upstream_path, filename, fake_print, screensaver, sleep=None):
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    upstream.connect(upstream_path)
    lock = threading.Lock()
    subscribe_ids = set()
    prefs_ids = set()
    job = Print(filename)
    subscribed = threading.Event()
    done = threading.Event()

    def send(data):
        with lock:
            client.sendall(data + ETX)

    def from_client():
        buffer = b""
        while not done.is_set():
            got = frames(client, buffer)
            if got is None:
                break
            messages, buffer = got
            for m in messages:
                try:
                    request = json.loads(m)
                    if request.get("method") == "printer.objects.subscribe" and fake_print:
                        subscribe_ids.add(request.get("id"))
                    params = request.get("params") or {}
                    if (screensaver and request.get("method") == "server.database.get_item"
                            and params.get("namespace") == "valve_oil_ui" and params.get("key") == "vo_screen"):
                        prefs_ids.add(request.get("id"))
                except ValueError:
                    pass
                upstream.sendall(m + ETX)
        done.set()

    def from_moonraker():
        buffer = b""
        while not done.is_set():
            got = frames(upstream, buffer)
            if got is None:
                break
            messages, buffer = got
            for m in messages:
                try:
                    message = json.loads(m)
                except ValueError:
                    continue
                if message.get("method") == "notify_status_update" and fake_print:
                    continue  # the print's status replaces Klipper's
                if message.get("id") in prefs_ids:
                    prefs_ids.discard(message.get("id"))
                    message.pop("error", None)
                    result = message.setdefault("result", {"namespace": "valve_oil_ui", "key": "vo_screen"})
                    value = result.get("value") if isinstance(result.get("value"), dict) else {}
                    value["screensaver"] = screensaver
                    if sleep is not None:
                        value["sleep_minutes"] = sleep
                    result["value"] = value
                    send(json.dumps(message).encode())
                    continue
                if message.get("id") in subscribe_ids and "result" in message:
                    status = message["result"].setdefault("status", {})
                    for name, fields in job.status(time.time()).items():
                        if name in status:
                            status[name].update(fields)
                    send(json.dumps(message).encode())
                    subscribed.set()
                    continue
                send(m)
        done.set()

    def inject():
        subscribed.wait()
        while not done.is_set():
            time.sleep(RATE)
            update = {"jsonrpc": "2.0", "method": "notify_status_update", "params": [job.status(time.time()), time.monotonic()]}
            try:
                send(json.dumps(update, separators=(",", ":")).encode())
            except OSError:
                break
        done.set()

    workers = (from_client, from_moonraker, inject) if fake_print else (from_client, from_moonraker)
    threads = [threading.Thread(target=f, daemon=True) for f in workers]
    for t in threads:
        t.start()
    done.wait()
    for s in (client, upstream):
        try:
            s.close()
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", required=True)
    parser.add_argument("--moonraker", default=os.path.expanduser("~/printer_data/comms/moonraker.sock"))
    parser.add_argument("--file", default="3DBenchy.gcode.3mf")
    parser.add_argument("--status", choices=("print", "real"), default="print")
    parser.add_argument("--screensaver")
    parser.add_argument("--sleep", type=int)
    args = parser.parse_args()
    if os.path.exists(args.listen):
        os.unlink(args.listen)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(args.listen)
    server.listen(4)
    while True:
        client, _ = server.accept()
        threading.Thread(target=serve, args=(client, args.moonraker, args.file, args.status == "print", args.screensaver, args.sleep), daemon=True).start()


if __name__ == "__main__":
    main()
