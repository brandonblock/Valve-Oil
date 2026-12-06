"""vo-remote-screen serves the touchscreen to the Printer screen card over one WebSocket on 127.0.0.1:7130
(openspec/specs/installer-lifecycle, "Printer screen in Fluidd"). These run it against a printer whose framebuffer and
touchscreen are files: `/dev/fb0` holds the pixels, `/dev/input/event1` collects the input events the service writes,
and the files beside each answer its ioctls (harness.py). A client here speaks the WebSocket protocol as a browser
behind nginx does."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

from installer.tests.interface.harness import Printer, Service, for_each_implementation

try:
    from PIL import Image
except ImportError:  # The pixel checks need a JPEG decoder; the rest run without one.
    Image = None

PORT = 7130
FRAMEBUFFER = "/dev/fb0"
TOUCH = "/dev/input/event1"
FBIOGET_VSCREENINFO = 0x4600
EVIOCGABS = 0x80184540
EV_SYN, EV_KEY, EV_ABS = 0x00, 0x01, 0x03
BTN_TOUCH = 0x14A
ABS_X, ABS_Y = 0x00, 0x01
ABS_MT_SLOT, ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 0x2F, 0x35, 0x36, 0x39
INPUT_EVENT = struct.Struct("llHHi")
TOUCH_MAX = 4095
# The four quarters of a test screen, as the framebuffer holds them: top left, top right, bottom left, bottom right.
COLORS = ((220, 30, 30), (30, 200, 30), (30, 30, 220), (240, 240, 240))
KEY = "dGhlIHNhbXBsZSBub25jZQ=="
ACCEPT = "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="  # RFC 6455's example
OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x1, 0x2, 0x8, 0x9, 0xA


class Screen:
    """A fake framebuffer of BGRX pixels, a stride with padding, and room for a second page."""

    def __init__(self, printer: Printer, width: int, height: int, *, bpp: int = 32, offsets=(16, 8, 0)) -> None:
        self.printer = printer
        self.width, self.height = width, height
        self.stride = width * 4 + 64
        self.path = printer.path(FRAMEBUFFER)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(bytes(self.stride * height * 2))
        info = [width, height, width, height * 2, 0, 0, bpp, 0, offsets[0], 8, 0, offsets[1], 8, 0, offsets[2], 8, 0]
        printer.path(f"{FRAMEBUFFER}.ioctl-{FBIOGET_VSCREENINFO:08x}").write_bytes(struct.pack("17I", *info) + bytes(92))
        printer.write("/sys/class/graphics/fb0/stride", f"{self.stride}\n")
        self.fill()

    def fill(self, colors=COLORS) -> None:
        """Paint each quarter one color."""
        data = bytearray(self.path.read_bytes())
        for y in range(self.height):
            row = bytearray()
            for half in (0, 1):
                red, green, blue = colors[(2 if y >= self.height // 2 else 0) + half]
                row += bytes((blue, green, red, 0)) * (self.width // 2 if half == 0 else self.width - self.width // 2)
            data[y * self.stride:y * self.stride + len(row)] = row
        self.path.write_bytes(bytes(data))

    def paint(self, value: int) -> None:
        """Paint the whole screen one gray, in one write."""
        with open(self.path, "r+b") as framebuffer:
            framebuffer.write(bytes((value, value, value, 0)) * (self.stride // 4) * self.height)

    def paint_row(self, y: int, value: int) -> None:
        with open(self.path, "r+b") as framebuffer:
            framebuffer.seek(y * self.stride)
            framebuffer.write(bytes((value, value, value, 0)) * self.width)


def touchscreen(printer: Printer) -> Path:
    """A touchscreen at event1 beside a keyboard at event0, with axes from 0 to TOUCH_MAX."""
    printer.write("/sys/class/input/event0/device/properties", "0\n")
    printer.write("/sys/class/input/event0/device/capabilities/abs", "0\n")
    printer.write("/sys/class/input/event1/device/properties", "2\n")
    printer.write("/sys/class/input/event1/device/capabilities/abs", "60000000000003\n")
    printer.write("/dev/input/event0", "")
    node = printer.write(TOUCH, "")
    for code in (ABS_MT_POSITION_X, ABS_MT_POSITION_Y):
        printer.path(f"{TOUCH}.ioctl-{EVIOCGABS + code:08x}").write_bytes(struct.pack("6i", 0, 0, TOUCH_MAX, 0, 0, 0))
    return node


def scaled(value: int, size: int) -> int:
    return round(min(max(value, 0), size - 1) * TOUCH_MAX / max(size - 1, 1))


def jpeg_size(data: bytes) -> tuple[int, int]:
    """A baseline JPEG's width and height, from its start-of-frame segment."""
    assert data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9", data[:4]
    index = 2
    while index < len(data):
        marker, length = data[index + 1], struct.unpack("!H", data[index + 2:index + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack("!HH", data[index + 5:index + 9])
            return width, height
        index += 2 + length
    raise AssertionError("no start-of-frame segment")


class Client:
    """A WebSocket client as a browser behind nginx is: masked frames, Host and Origin headers."""

    def __init__(self, request: bytes) -> None:
        self.socket = socket.create_connection(("127.0.0.1", PORT), timeout=10)
        self.socket.sendall(request)
        self.buffer = b""
        head = self._read_until(b"\r\n\r\n")
        self.head = head.decode("latin-1")

    @staticmethod
    def request(*, path: str = "/ws?token=abc", method: str = "GET", host: str = "printer.local",
                origin: str | None = "http://printer.local", version: str = "13", key: str | None = KEY,
                upgrade: str = "websocket", connection: str = "keep-alive, Upgrade") -> bytes:
        lines = [f"{method} {path} HTTP/1.1", f"Host: {host}", f"Upgrade: {upgrade}", f"Connection: {connection}",
                 f"Sec-WebSocket-Version: {version}"]
        if key is not None:
            lines.append(f"Sec-WebSocket-Key: {key}")
        if origin is not None:
            lines.append(f"Origin: {origin}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    @classmethod
    def connect(cls, **options) -> "Client":
        return cls(cls.request(**options))

    def _recv(self) -> bytes:
        chunk = self.socket.recv(65536)
        if not chunk:
            raise EOFError("connection closed")
        return chunk

    def _read_until(self, separator: bytes) -> bytes:
        while separator not in self.buffer:
            self.buffer += self._recv()
        head, _, self.buffer = self.buffer.partition(separator)
        return head + separator

    def _read(self, count: int) -> bytes:
        while len(self.buffer) < count:
            self.buffer += self._recv()
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def message(self, timeout: float = 10.0) -> tuple[int, bytes]:
        self.socket.settimeout(timeout)
        first, second = self._read(2)
        assert first & 0x80 and not first & 0x70, "a server frame is final with no extensions"
        assert not second & 0x80, "a server frame is not masked"
        length = second & 0x7F
        if length == 126:
            length = struct.unpack("!H", self._read(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", self._read(8))[0]
        return first & 0x0F, self._read(length)

    def json(self, timeout: float = 10.0) -> dict:
        opcode, payload = self.message(timeout)
        assert opcode == OP_TEXT, (opcode, payload[:40])
        return json.loads(payload)

    def frame(self, timeout: float = 10.0) -> bytes:
        """The next screen image, past any pings."""
        while True:
            opcode, payload = self.message(timeout)
            if opcode == OP_BINARY:
                return payload
            assert opcode == OP_PING, (opcode, payload[:40])

    def send(self, opcode: int, payload: bytes, *, mask: bool = True, final: bool = True) -> None:
        head = bytes((0x80 * final | opcode,))
        flag = 0x80 if mask else 0
        if len(payload) < 126:
            head += bytes((flag | len(payload),))
        elif len(payload) < 1 << 16:
            head += bytes((flag | 126,)) + struct.pack("!H", len(payload))
        else:
            head += bytes((flag | 127,)) + struct.pack("!Q", len(payload))
        key = os.urandom(4) if mask else b""
        body = bytes(byte ^ key[index % 4] for index, byte in enumerate(payload)) if mask else payload
        self.socket.sendall(head + key + body)

    def touch(self, action: str, x=None, y=None) -> None:
        message = {"type": "touch", "action": action}
        if x is not None:
            message.update(x=x, y=y)
        self.send(OP_TEXT, json.dumps(message).encode())

    def closed(self, timeout: float = 5.0) -> bool:
        """Whether the server closes the connection, past anything it sends first."""
        self.socket.settimeout(timeout)
        try:
            while True:
                self._recv()
        except EOFError:
            return True
        except ConnectionResetError:
            return True
        except socket.timeout:
            return False

    def close(self) -> None:
        self.socket.close()


def open_files(pid: int) -> list[str] | None:
    """The files a process has open, or None where this machine can't tell."""
    proc = Path(f"/proc/{pid}/fd")
    if proc.is_dir():
        names = []
        for fd in proc.iterdir():
            try:
                names.append(os.readlink(fd))
            except OSError:
                pass
        return names
    if shutil.which("lsof"):
        result = subprocess.run(["lsof", "-n", "-P", "-p", str(pid), "-Fn"], capture_output=True, text=True)
        return [line[1:] for line in result.stdout.splitlines() if line.startswith("n")]
    return None


class RemoteScreen:
    implementation = None

    def setUp(self) -> None:
        if self.implementation.name == "python" and Image is None:
            self.skipTest("the Python service needs Pillow")
        self.printer = Printer()
        self.addCleanup(self.printer.remove)

    def start(self) -> Service:
        service = Service(self.implementation, self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if service.process.poll() is not None:
                self.fail(f"{self.implementation} exited:\n{service.process.communicate()[0]}")
            try:
                socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
                return service
            except OSError:
                time.sleep(0.05)
        self.fail(f"{self.implementation} never listened on {PORT}")

    def viewer(self, **options) -> Client:
        client = Client.connect(**options)
        self.addCleanup(client.close)
        self.assertTrue(client.head.startswith("HTTP/1.1 101 "), client.head)
        return client

    def events(self, node: Path, count: int, timeout: float = 5.0) -> list[tuple[int, int, int]]:
        """The first `count` input events written to the fake touchscreen, without the time fields."""
        deadline = time.monotonic() + timeout
        while node.stat().st_size < count * INPUT_EVENT.size and time.monotonic() < deadline:
            time.sleep(0.01)
        data = node.read_bytes()
        return [INPUT_EVENT.unpack_from(data, offset)[2:] for offset in range(0, len(data), INPUT_EVENT.size)][:count]

    def assert_colors(self, jpeg: bytes, expected) -> None:
        """Each quarter of the image is the color expected there, within JPEG's error."""
        if Image is None:
            return
        image = Image.open(io.BytesIO(jpeg)).convert("RGB")
        width, height = image.size
        for index, color in enumerate(expected):
            point = ((index % 2) * width // 2 + width // 4, (index // 2) * height // 2 + height // 4)
            pixel = image.getpixel(point)
            self.assertTrue(all(abs(a - b) <= 12 for a, b in zip(pixel, color)), (index, point, pixel, color))

    # ---- The handshake ----

    def test_the_handshake_answers_with_the_accept_key_and_hello(self) -> None:
        Screen(self.printer, 800, 480)
        touchscreen(self.printer)
        self.start()
        client = Client.connect()
        self.addCleanup(client.close)
        self.assertEqual(client.head, "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                      f"Sec-WebSocket-Accept: {ACCEPT}\r\n\r\n")
        self.assertEqual(client.message(), (OP_TEXT, b'{"type":"hello","width":800,"height":480,"touch":true,'
                                                     b'"touch_error":null}'))

    def test_requests_that_are_not_the_websocket_are_refused(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        cases = (
            ({"path": "/other"}, "404 Not Found"),
            ({"method": "POST"}, "404 Not Found"),
            ({"path": "/ws/extra"}, "404 Not Found"),
            ({"upgrade": "h2c"}, "400 Bad Request"),
            ({"connection": "keep-alive"}, "400 Bad Request"),
            ({"version": "12"}, "400 Bad Request"),
            ({"key": None}, "400 Bad Request"),
            ({"origin": "http://evil.example"}, "403 Forbidden"),
            ({"origin": "http://printer.local:8080"}, "403 Forbidden"),
            ({"origin": "null"}, "403 Forbidden"),
        )
        for options, status in cases:
            with self.subTest(options=options):
                client = Client.connect(**options)
                self.assertEqual(client.head, f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                self.assertTrue(client.closed())
                client.close()

    def test_a_request_from_the_same_origin_or_with_none_is_served(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        for options in ({"origin": "https://PRINTER.local", "host": "printer.local"}, {"origin": None},
                        {"origin": "http://192.168.1.5:81", "host": "192.168.1.5:81"}, {"path": "/ws"}):
            with self.subTest(options=options):
                client = self.viewer(**options)
                self.assertEqual(client.json()["type"], "hello")
                client.close()

    def test_a_header_that_never_ends_is_dropped(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        with socket.create_connection(("127.0.0.1", PORT), timeout=10) as client:
            try:
                client.sendall(b"GET /ws HTTP/1.1\r\nX-Long: " + b"a" * 20000)
            except OSError:
                pass
            received = b""
            try:
                while chunk := client.recv(65536):
                    received += chunk
            except ConnectionResetError:
                pass
            self.assertEqual(received, b"")

    def test_at_most_four_viewers_watch_at_once(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        viewers = [self.viewer() for _ in range(4)]
        for viewer in viewers:
            self.assertEqual(viewer.json()["type"], "hello")
        fifth = Client.connect()
        self.assertEqual(fifth.head, "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        fifth.close()
        viewers[0].close()
        deadline = time.monotonic() + 5
        while True:
            client = Client.connect()
            if client.head.startswith("HTTP/1.1 101 ") or time.monotonic() > deadline:
                break
            client.close()
            time.sleep(0.05)
        self.addCleanup(client.close)
        self.assertTrue(client.head.startswith("HTTP/1.1 101 "), client.head)

    # ---- What it reports ----

    def test_a_missing_framebuffer_is_reported_and_the_session_closed(self) -> None:
        self.start()
        client = self.viewer()
        self.assertEqual(client.json(), {"type": "error", "message": f"cannot open {self.printer.path(FRAMEBUFFER)}: "
                                                                     "No such file or directory"})
        self.assertEqual(client.message(), (OP_CLOSE, struct.pack("!H", 1011)))
        self.assertTrue(client.closed())

    def test_an_unsupported_pixel_format_is_reported(self) -> None:
        Screen(self.printer, 800, 480, bpp=16, offsets=(11, 5, 0))
        self.start()
        client = self.viewer()
        self.assertEqual(client.json(), {"type": "error",
                                         "message": "unsupported pixel format: 16 bpp, RGB offsets (11, 5, 0)"})
        self.assertEqual(client.message(), (OP_CLOSE, struct.pack("!H", 1011)))

    def test_unreadable_geometry_is_reported(self) -> None:
        Screen(self.printer, 800, 480)
        self.printer.path(f"{FRAMEBUFFER}.ioctl-{FBIOGET_VSCREENINFO:08x}").unlink()
        self.start()
        client = self.viewer()
        message = client.json()
        self.assertEqual(message["type"], "error")
        self.assertTrue(message["message"].startswith("cannot read framebuffer geometry: "), message)

    def test_a_screen_without_a_touchscreen_is_view_only(self) -> None:
        Screen(self.printer, 800, 480)
        self.printer.write("/sys/class/input/event0/device/properties", "0\n")
        self.printer.write("/sys/class/input/event0/device/capabilities/abs", "3\n")
        self.start()
        client = self.viewer()
        self.assertEqual(client.message(), (OP_TEXT, b'{"type":"hello","width":800,"height":480,"touch":false,'
                                                     b'"touch_error":"no touchscreen input device found"}'))
        self.assertEqual(jpeg_size(client.frame()), (800, 480))
        client.touch("down", 10, 10)
        client.touch("up")
        self.assertFalse(client.closed(0.5))

    # ---- Frames ----

    def test_frames_are_jpegs_of_the_screen_sent_only_when_it_changes(self) -> None:
        screen = Screen(self.printer, 800, 480)
        self.start()
        client = self.viewer()
        client.json()
        first = client.frame()
        self.assertEqual(jpeg_size(first), (800, 480))
        self.assert_colors(first, COLORS)
        with self.assertRaises(socket.timeout):
            client.message(timeout=1.0)
        # A change to one row is found within the eight polls that sample every row once.
        screen.paint_row(301, 255)
        second = client.frame(timeout=3)
        self.assertNotEqual(second, first)
        screen.fill(tuple(reversed(COLORS)))
        self.assert_colors(client.frame(timeout=3), tuple(reversed(COLORS)))

    def test_a_portrait_framebuffer_is_turned_upright(self) -> None:
        Screen(self.printer, 480, 800)
        self.start()
        client = self.viewer()
        hello = client.json()
        self.assertEqual((hello["width"], hello["height"]), (800, 480))
        frame = client.frame()
        self.assertEqual(jpeg_size(frame), (800, 480))
        # Turned clockwise: the framebuffer's top left is the image's top right, and its bottom left the top left.
        self.assert_colors(frame, (COLORS[2], COLORS[0], COLORS[3], COLORS[1]))

    def test_frames_come_at_most_every_120_ms_however_fast_the_screen_changes(self) -> None:
        screen = Screen(self.printer, 800, 480)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        stop = threading.Event()

        def churn() -> None:
            value = 0
            while not stop.is_set():
                value = (value + 37) % 256
                screen.paint(value)
                time.sleep(0.02)

        worker = threading.Thread(target=churn)
        worker.start()
        times = []
        try:
            end = time.monotonic() + 2.0
            while time.monotonic() < end:
                client.frame(timeout=2)
                times.append(time.monotonic())
        finally:
            stop.set()
            worker.join()
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertGreaterEqual(len(times), 4, times)
        self.assertLessEqual(len(times), 2.0 / 0.12 + 2, gaps)
        # A slow encode or a busy test machine stretches gaps, and the client's receive time jitters a little.
        self.assertGreater(sorted(gaps)[len(gaps) // 2], 0.11, gaps)

    def test_a_new_viewer_gets_the_latest_frame_at_once(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        first = self.viewer()
        first.json()
        frame = first.frame()
        second = self.viewer()
        second.json()
        self.assertEqual(second.frame(timeout=1), frame)

    def test_the_devices_are_open_only_while_someone_watches(self) -> None:
        Screen(self.printer, 800, 480)
        touchscreen(self.printer)
        service = self.start()
        framebuffer, node = str(self.printer.path(FRAMEBUFFER).resolve()), str(self.printer.path(TOUCH).resolve())
        files = open_files(service.process.pid)
        if files is None:
            self.skipTest("this machine can't list a process's open files")
        self.assertFalse({framebuffer, node} & {os.path.realpath(name) for name in files})
        client = self.viewer()
        client.json()
        client.frame()
        opened = {os.path.realpath(name) for name in open_files(service.process.pid)}
        self.assertTrue({framebuffer, node} <= opened, opened)
        client.close()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if not {framebuffer, node} & {os.path.realpath(name) for name in open_files(service.process.pid)}:
                break
            time.sleep(0.05)
        else:
            self.fail("the devices stayed open after the last viewer left")

    def test_a_capture_failure_ends_every_session(self) -> None:
        screen = Screen(self.printer, 800, 480)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        self.printer.path(f"{FRAMEBUFFER}.ioctl-{FBIOGET_VSCREENINFO:08x}").unlink()
        screen.fill(tuple(reversed(COLORS)))
        self.assertTrue(client.closed(5))
        # The next viewer opens the devices again.
        Screen(self.printer, 800, 480)
        again = self.viewer()
        self.assertEqual(again.json()["type"], "hello")

    # ---- Control frames and messages ----

    def test_pings_every_15_seconds_keep_an_idle_session_open(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        started = time.monotonic()
        self.assertEqual(client.message(timeout=20), (OP_PING, b""))
        self.assertGreater(time.monotonic() - started, 14)

    def test_a_ping_is_answered_and_a_close_returned(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        client.send(OP_PING, b"hi")
        self.assertEqual(client.message(), (OP_PONG, b"hi"))
        client.send(OP_TEXT, b'{"type":"other"}')
        client.send(OP_BINARY, b"ignored")
        client.send(OP_CLOSE, struct.pack("!H", 1000))
        self.assertEqual(client.message(), (OP_CLOSE, struct.pack("!H", 1000)))
        self.assertTrue(client.closed())

    def test_a_bad_message_ends_the_session(self) -> None:
        Screen(self.printer, 800, 480)
        self.start()
        for name, send in (
            ("unmasked", lambda client: client.send(OP_TEXT, b"{}", mask=False)),
            ("fragmented", lambda client: client.send(OP_TEXT, b"{}", final=False)),
            ("too large", lambda client: client.send(OP_TEXT, b" " * 4097)),
            ("not JSON", lambda client: client.send(OP_TEXT, b"{nope")),
            ("not UTF-8", lambda client: client.send(OP_TEXT, b"\xff\xfe")),
        ):
            with self.subTest(name):
                client = self.viewer()
                client.json()
                client.frame()
                send(client)
                self.assertTrue(client.closed())
                client.close()

    # ---- Touch ----

    def test_a_tap_presses_and_releases_the_touchscreen(self) -> None:
        Screen(self.printer, 800, 480)
        node = touchscreen(self.printer)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        pressed = time.monotonic()
        client.touch("down", 400, 240)
        client.touch("move", 420, 250)
        client.touch("up")
        events = self.events(node, 8 + 6 + 4)
        released = time.monotonic()
        x, y = scaled(400, 800), scaled(240, 480)
        mx, my = scaled(420, 800), scaled(250, 480)
        self.assertEqual(events, [
            (EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_TRACKING_ID, 1), (EV_ABS, ABS_MT_POSITION_X, x),
            (EV_ABS, ABS_MT_POSITION_Y, y), (EV_KEY, BTN_TOUCH, 1), (EV_ABS, ABS_X, x), (EV_ABS, ABS_Y, y),
            (EV_SYN, 0, 0),
            (EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_POSITION_X, mx), (EV_ABS, ABS_MT_POSITION_Y, my),
            (EV_ABS, ABS_X, mx), (EV_ABS, ABS_Y, my), (EV_SYN, 0, 0),
            (EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_TRACKING_ID, -1), (EV_KEY, BTN_TOUCH, 0), (EV_SYN, 0, 0),
        ])
        # A release in the same batch as its press would be lost, so a press lasts at least 80 ms.
        self.assertGreater(released - pressed, 0.075)
        # The next press is a new contact.
        client.touch("down", 0, 0)
        self.assertIn((EV_ABS, ABS_MT_TRACKING_ID, 2), self.events(node, 18 + 8))

    def test_points_are_clamped_and_bad_ones_ignored(self) -> None:
        Screen(self.printer, 800, 480)
        node = touchscreen(self.printer)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        for message in ({"type": "touch", "action": "down", "x": 1.5, "y": 2},
                        {"type": "touch", "action": "down", "x": True, "y": 2},
                        {"type": "touch", "action": "down", "x": "1", "y": 2},
                        {"type": "touch", "action": "down"},
                        {"type": "touch", "action": "tap", "x": 1, "y": 2},
                        ["touch"]):
            client.send(OP_TEXT, json.dumps(message).encode())
        client.touch("down", -50, 10**6)
        events = self.events(node, 8)
        self.assertEqual(events[2:4], [(EV_ABS, ABS_MT_POSITION_X, 0), (EV_ABS, ABS_MT_POSITION_Y, TOUCH_MAX)])
        client.touch("up")
        self.events(node, 12)
        time.sleep(0.3)
        self.assertEqual(node.stat().st_size, 12 * INPUT_EVENT.size)

    def test_a_tap_on_a_turned_screen_presses_the_point_under_it(self) -> None:
        Screen(self.printer, 480, 800)
        node = touchscreen(self.printer)
        self.start()
        client = self.viewer()
        client.json()
        client.frame()
        # The image's point (700, 100) is the framebuffer's (100, 799 - 700).
        client.touch("down", 700, 100)
        events = self.events(node, 8)
        self.assertEqual(events[2:4], [(EV_ABS, ABS_MT_POSITION_X, scaled(100, 480)),
                                       (EV_ABS, ABS_MT_POSITION_Y, scaled(99, 800))])

    def test_one_viewer_presses_at_a_time_and_its_press_ends_with_it(self) -> None:
        Screen(self.printer, 800, 480)
        node = touchscreen(self.printer)
        self.start()
        first, second = self.viewer(), self.viewer()
        for client in (first, second):
            client.json()
            client.frame()
        first.touch("down", 10, 10)
        self.events(node, 8)
        second.touch("down", 20, 20)
        second.touch("move", 30, 30)
        second.touch("up")
        time.sleep(0.3)
        self.assertEqual(node.stat().st_size, 8 * INPUT_EVENT.size)
        first.close()
        self.assertEqual(self.events(node, 12)[8:], [(EV_ABS, ABS_MT_SLOT, 0), (EV_ABS, ABS_MT_TRACKING_ID, -1),
                                                     (EV_KEY, BTN_TOUCH, 0), (EV_SYN, 0, 0)])

    def test_stopping_the_service_releases_a_press(self) -> None:
        Screen(self.printer, 800, 480)
        node = touchscreen(self.printer)
        service = self.start()
        client = self.viewer()
        client.json()
        client.frame()
        client.touch("down", 10, 10)
        self.events(node, 8)
        self.assertEqual(service.stop(), 0)
        self.assertEqual(self.events(node, 12, timeout=1)[8:], [(EV_ABS, ABS_MT_SLOT, 0),
                                                                (EV_ABS, ABS_MT_TRACKING_ID, -1),
                                                                (EV_KEY, BTN_TOUCH, 0), (EV_SYN, 0, 0)])


for_each_implementation("remote-screen", globals(), RemoteScreen)
