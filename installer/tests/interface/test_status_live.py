"""vo-status' live accelerometer, `GET /live` (the OpenSpec change tune-motion-live): a WebSocket from the same
origin, the `VOA1` datagram socket bound only while someone watches, `vo_shaketune`'s lease renewed through Klipper's
API socket, no stream during a print, the 10-minute pause, the hold its viewer owns, and the frames Valve Oil UI draws.
A fake Klipper answers the API socket, and the tests send the datagrams `vo_shaketune` would."""
from __future__ import annotations

import errno
import json
import math
import os
import queue
import random
import socket
import struct
import threading
import time

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import (
    KLIPPY_SOCKET,
    PORT,
    PRINTER_DATA,
    FakeKlipper,
    KlipperError,
    StatusCase,
)

SOCKET = f"{PRINTER_DATA}/comms/vo_accel.sock"
KEY = "dGhlIHNhbXBsZSBub25jZQ=="
OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA
SPECTRUM_HEADER = struct.Struct("<BBHfffIIII")
TRACES_HEADER = struct.Struct("<BBHfd")
RATE = 1600


def ready_status() -> dict:
    return {"print_stats": {"state": "standby"}, "webhooks": {"state": "ready"},
            "vo_shaketune": {"phase": "", "hold": None}}


class Viewer:
    """A browser's WebSocket behind nginx: masked frames and Host and Origin headers. A thread collects what the
    service sends and answers its pings, as a browser does, unless `pong` is off."""

    def __init__(self, *, path: str = "/live?token=abc", origin: str | None = "http://printer.local",
                 upgrade: bool = True, pong: bool = True) -> None:
        lines = [f"GET {path} HTTP/1.1", "Host: printer.local"]
        if upgrade:
            lines += ["Upgrade: websocket", "Connection: Upgrade", "Sec-WebSocket-Version: 13", f"Sec-WebSocket-Key: {KEY}"]
        if origin is not None:
            lines.append(f"Origin: {origin}")
        self.socket = socket.create_connection(("127.0.0.1", PORT), timeout=10)
        self.socket.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        self.buffer = b""
        while b"\r\n\r\n" not in self.buffer:
            chunk = self.socket.recv(65536)
            if not chunk:
                break
            self.buffer += chunk
        head, _, self.buffer = self.buffer.partition(b"\r\n\r\n")
        self.head = head.decode("latin-1")
        self.status = int(self.head.split()[1]) if self.head else 0
        self.pong = pong
        self.messages: queue.Queue = queue.Queue()
        # What `next` passed over, oldest first.
        self.skipped: list[tuple[int, bytes]] = []
        self.ended = threading.Event()
        if self.status == 101:
            self.socket.settimeout(None)
            threading.Thread(target=self._read, daemon=True).start()

    def _take(self, count: int) -> bytes:
        while len(self.buffer) < count:
            chunk = self.socket.recv(65536)
            if not chunk:
                raise EOFError
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def _read(self) -> None:
        try:
            while True:
                first, second = self._take(2)
                length = second & 0x7F
                if length == 126:
                    length = struct.unpack("!H", self._take(2))[0]
                elif length == 127:
                    length = struct.unpack("!Q", self._take(8))[0]
                opcode, payload = first & 0x0F, self._take(length)
                if opcode == OP_PING:
                    if self.pong:
                        self.send(OP_PONG, payload)
                    continue
                self.messages.put((opcode, payload))
                if opcode == OP_CLOSE:
                    break
        except (EOFError, OSError):
            pass
        self.ended.set()

    def send(self, opcode: int, payload: bytes) -> None:
        key = os.urandom(4)
        head = bytes((0x80 | opcode,))
        head += bytes((0x80 | len(payload),)) if len(payload) < 126 else bytes((0x80 | 126,)) + struct.pack("!H", len(payload))
        self.socket.sendall(head + key + bytes(byte ^ key[index % 4] for index, byte in enumerate(payload)))

    def send_json(self, message: dict) -> None:
        self.send(OP_TEXT, json.dumps(message).encode())

    def next(self, accept, timeout: float = 10.0):
        """The next message `accept(opcode, payload)` takes, past the others."""
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise AssertionError("no such message in time")
            try:
                opcode, payload = self.messages.get(timeout=left)
            except queue.Empty:
                raise AssertionError("no such message in time") from None
            if accept(opcode, payload):
                return opcode, payload
            self.skipped.append((opcode, payload))

    def text(self, kind: str, timeout: float = 10.0, **fields) -> dict:
        """The next text message of `type` kind with these fields."""
        def accept(opcode, payload):
            if opcode != OP_TEXT:
                return False
            message = json.loads(payload)
            return message.get("type") == kind and all(message.get(key) == value for key, value in fields.items())
        return json.loads(self.next(accept, timeout)[1])

    def binary(self, kind: int, timeout: float = 10.0) -> bytes:
        return self.next(lambda opcode, payload: opcode == OP_BINARY and payload[0] == kind, timeout)[1]

    def drain(self) -> list[tuple[int, bytes]]:
        out = []
        while True:
            try:
                out.append(self.messages.get_nowait())
            except queue.Empty:
                return out

    def close(self) -> None:
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


def datagram(sequence: int, samples: list[tuple[float, float, float, float]], *, frequency: float = math.nan,
             phase: str = "", errors: int = 0, overflows: int = 0) -> bytes:
    """A batch as vo_shaketune sends it."""
    name = phase.encode()
    out = b"VOA1" + struct.pack("<IdIIH", sequence, frequency, errors, overflows, len(name)) + name
    out += struct.pack("<I", len(samples))
    return out + b"".join(struct.pack("<dfff", *sample) for sample in samples)


def batches(start: float, seconds: float, signal, first: int = 0) -> list[bytes]:
    """0.1 s batches at 1600 Hz of `signal(t)`, t from 0, print time from `start`."""
    out = []
    total = round(seconds * RATE)
    for index, begin in enumerate(range(0, total, 160)):
        samples = [(start + n / RATE, *signal(n / RATE)) for n in range(begin, min(begin + 160, total))]
        out.append(datagram(first + index, samples))
    return out


def decode_spectrum(frame: bytes) -> dict:
    kind, flags, bins, bin_width, rate, frequency, errors, overflows, dropped, sequence = SPECTRUM_HEADER.unpack_from(frame)
    levels = struct.unpack_from(f"<{4 * bins}H", frame, 32)
    powers = [[0.0 if level == 0 else 10 ** (level / 1000 - 10) for level in levels[axis * bins:(axis + 1) * bins]]
              for axis in range(4)]
    end = 32 + 8 * bins
    phase = frame[end + 1:end + 1 + frame[end]].decode()
    return {"type": kind, "flags": flags, "bins": bins, "bin_width": bin_width, "rate": rate, "frequency": frequency,
            "errors": errors, "overflows": overflows, "dropped": dropped, "sequence": sequence, "x": powers[0],
            "y": powers[1], "z": powers[2], "sum": powers[3], "phase": phase, "length": len(frame), "end": end + 1 + frame[end]}


class Feeder:
    """vo_shaketune's side of the datagram socket."""

    def __init__(self, path) -> None:
        self.path = str(path)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        # macOS limits a Unix datagram to the sender's buffer.
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)

    def send(self, datagrams: list[bytes], pace: float = 0.01) -> None:
        for data in datagrams:
            deadline = time.monotonic() + 10
            while True:
                try:
                    self.socket.sendto(data, self.path)
                    break
                except OSError as error:
                    if error.errno not in (errno.ENOENT, errno.ECONNREFUSED, errno.ENOBUFS, errno.EAGAIN) \
                            or time.monotonic() > deadline:
                        raise
                    time.sleep(0.01)
            time.sleep(pace)

    def close(self) -> None:
        self.socket.close()


class LiveCase(StatusCase):
    """A printer with an idle Klipper whose vo_shaketune streams when asked."""

    def setUp(self) -> None:
        super().setUp()
        self.klipper = FakeKlipper(self.printer.path(KLIPPY_SOCKET), ready_status(), methods={
            "vo_shaketune/live": self.live,
            "vo_shaketune/hold": lambda params: {"running": True},
        })
        self.addCleanup(self.klipper.close)
        self.no_accelerometer = False
        self.feeder = Feeder(self.printer.path(SOCKET))
        self.addCleanup(self.feeder.close)
        self.viewers: list[Viewer] = []
        self.addCleanup(lambda: [viewer.close() for viewer in self.viewers])

    def live(self, params: dict) -> dict:
        if self.no_accelerometer:
            raise KlipperError("The printer has no accelerometer.")
        return {"streaming": params["lease"] > 0}

    def viewer(self, **options) -> Viewer:
        viewer = Viewer(**options)
        self.viewers.append(viewer)
        return viewer

    def calls(self, method: str, since: float = 0.0) -> list[dict]:
        with self.klipper.lock:
            pairs = list(zip(self.klipper.times, self.klipper.requests))
        return [request["params"] for at, request in pairs if request["method"] == method and at >= since]

    def leases(self, since: float = 0.0) -> list[int]:
        return [params["lease"] for params in self.calls("vo_shaketune/live", since)]


class LiveStream(LiveCase):
    def test_only_a_websocket_from_the_same_origin_is_served(self) -> None:
        self.start()
        self.assertEqual(self.viewer(origin="http://evil.example").status, 403)
        self.assertEqual(self.viewer(origin="null").status, 403)
        self.assertEqual(self.viewer(upgrade=False).status, 400)
        # No viewer yet: no socket and no lease.
        time.sleep(0.5)
        self.assertFalse(self.exists(SOCKET))
        self.assertEqual(self.leases(), [])
        # A page from the printer's own address, through nginx with Moonraker's one-shot token, or no page at all.
        viewers = [self.viewer(), self.viewer(origin=None), self.viewer(origin="http://Printer.local"), self.viewer()]
        self.assertEqual([viewer.status for viewer in viewers], [101] * 4)
        self.assertIn("sec-websocket-accept: s3pplmbitxaq9kygzzhzrbk+xoo=", viewers[0].head.lower())
        self.assertEqual(viewers[0].text("state")["state"], "streaming")
        # Four watch at most.
        self.assertEqual(self.viewer().status, 503)

    def test_frames_show_a_sine_at_its_frequency_and_power(self) -> None:
        self.start()
        viewer = self.viewer()
        self.assertEqual(viewer.text("state"), {"type": "state", "state": "streaming", "reason": None})
        self.assertTrue(self.wait_until(lambda: self.exists(SOCKET), "the socket"))
        self.assertEqual(self.leases()[:1], [5])
        noise = random.Random(4)
        self.feeder.send(batches(100.0, 2.5, lambda t: (
            1000 * math.sin(2 * math.pi * 62.3 * t) + noise.gauss(0, 5), noise.gauss(0, 5), 9810 + noise.gauss(0, 5))))
        last = datagram(25, [(102.5 + n / RATE, 0.0, 0.0, 9810.0) for n in range(160)],
                        frequency=62.5, phase="X", errors=2, overflows=1)
        self.feeder.send([last])
        frames = []
        while True:
            frame = decode_spectrum(viewer.binary(1))
            frames.append(frame)
            if frame["phase"] == "X":
                break
        spectrum = frames[-2]
        self.assertEqual((spectrum["bins"], spectrum["end"]), (513, spectrum["length"]))
        self.assertAlmostEqual(spectrum["bin_width"], 0.78125, places=4)
        self.assertAlmostEqual(spectrum["rate"], 1600, places=1)
        self.assertEqual((spectrum["flags"], spectrum["phase"], spectrum["dropped"]), (0, "", 0))
        self.assertTrue(math.isnan(spectrum["frequency"]))
        x = spectrum["x"]
        peak = max(range(len(x)), key=x.__getitem__)
        self.assertLessEqual(abs(peak * spectrum["bin_width"] - 62.3), spectrum["bin_width"])
        # A sine of amplitude A carries A²/2 of power.
        power = sum(x[peak - 6:peak + 7]) * spectrum["bin_width"]
        self.assertLess(abs(power / 500_000 - 1), 0.05, power)
        self.assertAlmostEqual(sum(spectrum["sum"][peak - 6:peak + 7]) * spectrum["bin_width"] / power, 1, places=1)
        tagged = frames[-1]
        self.assertEqual((tagged["flags"], tagged["frequency"], tagged["errors"], tagged["overflows"]), (1, 62.5, 2, 1))
        peaks = [json.loads(payload) for opcode, payload in viewer.skipped if opcode == OP_TEXT]
        peaks = [message for message in peaks if message["type"] == "peaks"][-1]["peaks"]
        self.assertEqual(peaks[0]["axis"], "x")
        self.assertLess(abs(peaks[0]["freq"] - 62.3), 0.5)
        self.assertEqual(sorted(peaks[0]), ["axis", "freq", "power", "zeta"])
        traces = [payload for opcode, payload in viewer.skipped if opcode == OP_BINARY and payload[0] == 2][-1]
        kind, axes, count, rate, at = TRACES_HEADER.unpack_from(traces)
        self.assertEqual((kind, axes, rate, len(traces)), (2, 3, 400.0, 16 + 6 * count))
        self.assertGreater(at, 100.0)
        z = struct.unpack_from(f"<{count}h", traces, 16 + 4 * count)
        self.assertTrue(all(abs(value - 9810 / 4) < 10 for value in z), z)

    def test_the_lease_and_the_socket_end_with_the_last_viewer(self) -> None:
        self.start()
        first, second = self.viewer(), self.viewer()
        self.wait_until(lambda: self.leases().count(5) >= 3, "lease renewals")
        self.assertTrue(self.exists(SOCKET))
        first.close()
        time.sleep(0.5)
        self.assertGreater(self.leases(time.monotonic() - 0.3).count(5), 0)
        # Taken before the close, so a lease's end the service sends at once isn't missed.
        closed = time.monotonic()
        second.close()
        self.wait_until(lambda: 0 in self.leases(closed), "the lease's end", timeout=5)
        self.wait_until(lambda: not self.exists(SOCKET), "the socket closed", timeout=5)
        time.sleep(1)
        # At most a renewal already on its way, then the end, and nothing after.
        self.assertIn(self.leases(closed), ([0], [5, 0]))
        # The next viewer starts it again.
        self.viewer()
        self.wait_until(lambda: self.exists(SOCKET) and self.leases(closed)[-1:] == [5], "a new lease")

    def test_no_stream_while_a_print_runs_or_is_paused(self) -> None:
        self.klipper.status["print_stats"]["state"] = "printing"
        self.start()
        viewer = self.viewer()
        self.assertEqual(viewer.text("state"),
                         {"type": "state", "state": "printing", "reason": "A print is running or paused."})
        time.sleep(0.5)
        self.assertEqual(self.leases(), [])
        self.klipper.status["print_stats"]["state"] = "complete"
        viewer.text("state", state="streaming")
        # A print that starts ends the stream at once, and a paused one keeps it ended.
        started = time.monotonic()
        self.klipper.status["print_stats"]["state"] = "printing"
        viewer.text("state", state="printing")
        self.wait_until(lambda: 0 in self.leases(started), "the lease's end")
        self.klipper.status["print_stats"]["state"] = "paused"
        time.sleep(0.5)
        self.assertIn(self.leases(started), ([0], [5, 0]))
        self.assertEqual(viewer.drain(), [])
        self.klipper.status["print_stats"]["state"] = "cancelled"
        viewer.text("state", state="streaming")

    def test_klipper_not_ready_or_without_an_accelerometer_is_unavailable(self) -> None:
        self.no_accelerometer = True
        self.start()
        viewer = self.viewer()
        self.assertEqual(viewer.text("state"), {"type": "state", "state": "unavailable",
                                                "reason": "The printer has no accelerometer."})
        self.no_accelerometer = False
        viewer.text("state", state="streaming")
        self.klipper.status["webhooks"]["state"] = "startup"
        self.assertEqual(viewer.text("state", state="unavailable")["reason"], "Klipper isn't ready.")
        self.klipper.close()
        self.assertEqual(viewer.text("state", state="unavailable")["reason"], "Klipper isn't running.")

    def test_one_missed_answer_from_klipper_keeps_the_stream(self) -> None:
        # vo-status waits 2 s for each answer. Klipper busy past that once mustn't flash "Klipper isn't running",
        # since the lease outlasts one missed renewal. Twice in a row is reported.
        stalls = {"left": 0}

        def query(params: dict) -> dict:
            if stalls["left"]:
                stalls["left"] -= 1
                time.sleep(2.5)
            return {"eventtime": 1.0, "status": {name: self.klipper.status.get(name, {}) for name in params["objects"]}}

        self.klipper.methods["objects/query"] = query
        self.start()
        viewer = self.viewer()
        viewer.text("state", state="streaming")
        stalls["left"] = 1
        time.sleep(4)
        self.assertEqual(stalls["left"], 0)
        self.assertEqual([message for message in viewer.drain() if message[0] == OP_TEXT], [])
        stalls["left"] = 2
        viewer.text("state", state="unavailable", reason="Klipper isn't running.")
        viewer.text("state", state="streaming")

    def test_a_hold_is_renewed_while_its_viewer_stays_and_stopped_when_it_leaves(self) -> None:
        self.start()
        owner, other = self.viewer(), self.viewer()
        owner.send_json({"hold": {"axis": "x", "freq": 40}})
        self.wait_until(lambda: {"axis": "x", "freq": 40} in self.calls("vo_shaketune/hold"), "the target")
        self.wait_until(lambda: self.calls("vo_shaketune/hold").count({"renew": True}) >= 3, "renewals")
        # Only the owner stops it; a bad target changes nothing.
        other.send_json({"hold": None})
        other.send_json({"hold": {"axis": "z", "freq": 30}})
        owner.send_json({"hold": {"axis": "Y", "freq": 45.5}})
        self.wait_until(lambda: {"axis": "y", "freq": 45.5} in self.calls("vo_shaketune/hold"), "the new target")
        self.assertNotIn({"stop": True}, self.calls("vo_shaketune/hold"))
        self.assertFalse(any(params.get("axis") == "z" for params in self.calls("vo_shaketune/hold")))
        closed = time.monotonic()
        owner.close()
        self.wait_until(lambda: {"stop": True} in self.calls("vo_shaketune/hold", closed), "the stop", timeout=2)
        time.sleep(0.5)
        self.assertNotIn({"renew": True}, self.calls("vo_shaketune/hold", closed + 0.2))
        # The stream goes on for the other viewer.
        self.assertIn(5, self.leases(closed + 0.2))

    def test_a_tap_test_reports_the_ringing(self) -> None:
        self.start()
        viewer = self.viewer()
        viewer.text("state", state="streaming")
        viewer.send_json({"tap": True})
        viewer.text("tap", state="armed")
        noise = random.Random(9)
        omega, zeta = 2 * math.pi * 60, 0.08

        def signal(t):
            ring = 0.0 if t < 0.6 else 3000 * math.exp(-zeta * omega * (t - 0.6)) * math.sin(
                omega * math.sqrt(1 - zeta * zeta) * (t - 0.6))
            return noise.gauss(0, 20), ring + noise.gauss(0, 20), 9810 + noise.gauss(0, 20)
        self.feeder.send(batches(200.0, 2.5, signal))
        viewer.text("tap", state="recording")
        peaks = viewer.text("tap", state="done")["peaks"]
        self.assertEqual(peaks[0]["axis"], "y")
        self.assertLess(abs(peaks[0]["freq"] - 60), 1)
        self.assertLess(abs(peaks[0]["zeta"] - zeta) / zeta, 0.1)

    def test_a_viewer_that_goes_quiet_is_dropped_within_10_s(self) -> None:
        self.start()
        viewer = self.viewer(pong=False)
        self.wait_until(lambda: 5 in self.leases(), "a lease")
        self.assertTrue(viewer.ended.wait(10))
        self.wait_until(lambda: 0 in self.leases(), "the lease's end", timeout=1)


class LivePause(LiveCase):
    """At 1/200 time, so the 10-minute pause comes after 3 s."""

    time_scale = 0.005

    def test_an_idle_stream_pauses_until_a_viewer_resumes_it(self) -> None:
        self.start()
        viewer = self.viewer()
        viewer.text("state", state="streaming")
        started = time.monotonic()
        self.assertEqual(viewer.text("state", timeout=6), {"type": "state", "state": "idle",
                                                          "reason": "Paused after 10 minutes without a test."})
        self.assertGreater(time.monotonic() - started, 2.5)
        paused = time.monotonic()
        self.wait_until(lambda: 0 in self.leases(paused - 0.1), "the lease's end")
        time.sleep(0.3)
        self.assertEqual(self.leases(paused + 0.1), [])
        viewer.send_json({"resume": True})
        viewer.text("state", state="streaming", timeout=2)

    def test_a_running_test_keeps_the_stream_going(self) -> None:
        self.klipper.status["vo_shaketune"]["phase"] = "X"
        self.start()
        viewer = self.viewer()
        viewer.text("state", state="streaming")
        time.sleep(4.5)
        self.assertEqual([message for message in viewer.drain() if message[0] == OP_TEXT], [])
        self.klipper.status["vo_shaketune"] = {"phase": "", "hold": {"axis": "x", "freq": 40.0, "remaining": 60}}
        time.sleep(4)
        self.assertEqual([message for message in viewer.drain() if message[0] == OP_TEXT], [])
        self.klipper.status["vo_shaketune"]["hold"] = None
        viewer.text("state", state="idle", timeout=6)


for_each_implementation("status", globals(), LiveStream)
for_each_implementation("status", globals(), LivePause)
