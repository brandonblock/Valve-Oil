"""vo-qidi-agent keeps the camera capturing every frame while a print with Moonraker's timelapse on is printing, so each
timelapse frame is current (openspec/specs/installer-lifecycle, "The camera captures fully only while it is
watched"). crowsnest's ustreamer runs with --slowdown, capturing about a frame a second with no stream client, so the
agent holds one stream client that asks for frame headers only, and closes it otherwise. A fake ustreamer listens on
127.0.0.1:8080 here."""
from __future__ import annotations

import socket
import threading
import time

from installer.tests.interface.agent_printer import AgentCase
from installer.tests.interface.harness import for_each_implementation, port

REQUEST = (b"GET /stream?zero_data=1 HTTP/1.1\r\nHost: 127.0.0.1:8080\r\n"
           b"User-Agent: vo-camera-keeper\r\nConnection: close\r\n\r\n")
FRAME = b"--boundarydonotcross\r\nContent-Type: image/jpeg\r\nContent-Length: 0\r\nX-Timestamp: 1.0\r\n\r\n"


class Client:
    def __init__(self, connection: socket.socket) -> None:
        self.connection = connection
        self.opened = time.monotonic()
        self.request = b""
        self.closed: float | None = None


class FakeStreamer:
    """ustreamer's stream: answers each client with frame headers every 50 ms until either side closes."""

    def __init__(self) -> None:
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", port(8080)))
        self.listener.listen()
        self.clients: list[Client] = []
        self.changed = threading.Condition()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            client = Client(connection)
            with self.changed:
                self.clients.append(client)
                self.changed.notify_all()
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: Client) -> None:
        connection = client.connection
        try:
            while b"\r\n\r\n" not in client.request:
                chunk = connection.recv(4096)
                if not chunk:
                    raise OSError("closed")
                client.request += chunk
            with self.changed:
                self.changed.notify_all()
            connection.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: multipart/x-mixed-replace;"
                               b"boundary=boundarydonotcross\r\n\r\n")
            connection.settimeout(0.05)
            while True:
                connection.sendall(FRAME)
                try:
                    if connection.recv(4096) == b"":
                        break
                except socket.timeout:
                    pass
        except OSError:
            pass
        with self.changed:
            client.closed = time.monotonic()
            self.changed.notify_all()
        connection.close()

    def open(self) -> list[Client]:
        with self.changed:
            return [client for client in self.clients if client.closed is None]

    def wait(self, condition, timeout: float = 5.0) -> None:
        with self.changed:
            if not self.changed.wait_for(condition, timeout):
                raise AssertionError(f"ustreamer's clients: {[(c.request, c.closed) for c in self.clients]}")

    def drop(self) -> None:
        """Close every stream, as crowsnest restarting ustreamer does."""
        for client in self.open():
            try:
                client.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        # On Linux a listener closed while a thread waits in accept() keeps listening until that accept returns, so
        # the next test couldn't bind the port. shutdown() wakes the accept.
        try:
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()
        self.drop()


class CameraKeeper(AgentCase):
    time_scale = 0.05

    def setUp(self) -> None:
        super().setUp()
        self.streamer = FakeStreamer()
        self.addCleanup(self.streamer.close)
        self.timelapse = {"enabled": True, "mode": "layermacro"}

    def state(self, state: str) -> None:
        self.moonraker.status_update({"print_stats": {"state": state}})
        # Answered once the agent has taken the update.
        self.result("get_all_error_list")

    def held(self, count: int) -> list[Client]:
        """Wait until the agent has opened `count` streams in all and one is open; returns them all."""
        self.streamer.wait(lambda: len(self.streamer.clients) >= count and self.streamer.open())
        self.streamer.wait(lambda: all(b"\r\n\r\n" in client.request for client in self.streamer.clients))
        return list(self.streamer.clients)

    def released(self) -> None:
        self.streamer.wait(lambda: not self.streamer.open())

    def nothing_held(self, seconds: float = 0.5) -> None:
        time.sleep(seconds)
        self.assertEqual(self.streamer.clients, [])

    def test_a_timelapse_print_holds_a_headers_only_stream_while_it_prints(self) -> None:
        self.start()
        # Not printing: nothing is held, so the camera captures about a frame a second.
        self.state("standby")
        self.nothing_held()

        self.state("printing")
        [first] = self.held(1)
        self.assertEqual(first.request, REQUEST)
        self.state("paused")
        self.released()
        self.state("printing")
        self.assertEqual(self.held(2)[1].request, REQUEST)
        self.state("complete")
        self.released()
        self.assertEqual(len(self.streamer.clients), 2)

    def test_the_stream_opens_again_after_crowsnest_restarts(self) -> None:
        self.status["print_stats"] = {"state": "printing", "info": {"current_layer": 3}}
        self.start()
        self.held(1)
        # Taken before the drop, which the keeper can see before drop() returns.
        dropped = time.monotonic()
        self.streamer.drop()
        second = self.held(2)[1]
        # 5 s after the stream closed.
        self.assertGreaterEqual(second.opened - dropped, 5 * self.time_scale)

    def test_without_a_timelapse_nothing_is_held(self) -> None:
        for timelapse in ({"enabled": False, "mode": "layermacro"}, None):
            with self.subTest(timelapse=timelapse):
                self.timelapse = timelapse
                service = self.start()
                self.state("printing")
                self.nothing_held()
                self.state("standby")
                service.stop()

    def test_the_timelapse_turned_on_during_a_print_is_held(self) -> None:
        self.timelapse = {"enabled": False, "mode": "layermacro"}
        self.status["print_stats"] = {"state": "printing", "info": {"current_layer": 3}}
        self.start()
        self.nothing_held(0.2)
        self.timelapse = {"enabled": True, "mode": "layermacro"}
        # Moonraker's timelapse sends an event when its settings change.
        self.moonraker.notify("notify_timelapse_event", [{"action": "newframe", "frame": "1"}])
        self.held(1)
        self.timelapse = {"enabled": False, "mode": "layermacro"}
        self.moonraker.notify("notify_timelapse_event", [{"action": "newframe", "frame": "2"}])
        self.released()


for_each_implementation("qidi-agent", globals(), CameraKeeper)
