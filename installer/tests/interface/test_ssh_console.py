"""vo-ssh-console runs shells for Valve Oil UI's SSH console over one WebSocket on 127.0.0.1:7134
(openspec/specs/valve-oil-ssh-console). These run it against a printer whose `/etc/passwd` names this machine's bash
as the user's shell and a home folder under the test root, with the fake `sudo` standing in for the password check. A
client here speaks the WebSocket protocol as Valve Oil UI does behind nginx."""
from __future__ import annotations

import json
import os
import pwd
import re
import shutil
import socket
import subprocess
import time
import unittest

from installer.tests.interface.harness import Printer, Service, WebSocketClient, for_each_implementation, port

PORT = port(7134)
OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING = 0x1, 0x2, 0x8, 0x9
PASSWORD = "right horse battery"
QIDI_DEFAULT_PASSWORD = "qiditech"
# The password check: the service runs it for QIDI's default as the first page connects, and for each sign-in.
SUDO_CHECK = ["sudo", "-k", "-S", "-p", "", "-v"]
HOME = "/home/tester"
MARK = re.compile(rb"\x1b\]133;([A-D])(?:;(\d+))?\x07")


def bash() -> tuple[str | None, bool]:
    """This machine's bash, and whether it is new enough (4.4) for the `C` mark, which PS0 writes."""
    path = shutil.which("bash")
    if path is None:
        return None, False
    version = subprocess.run([path, "-c", "echo ${BASH_VERSINFO[0]} ${BASH_VERSINFO[1]}"], capture_output=True,
                             text=True).stdout.split()
    return path, len(version) == 2 and (int(version[0]), int(version[1])) >= (4, 4)


BASH, MODERN_BASH = bash()


class Client(WebSocketClient):
    port = PORT

    def __init__(self, request: bytes) -> None:
        super().__init__(request)
        self.output = b""
        self.messages: list[dict] = []

    def send_json(self, message: dict) -> None:
        self.send(OP_TEXT, json.dumps(message).encode())

    def type(self, text: str) -> None:
        self.send(OP_BINARY, text.encode())

    def pump(self, timeout: float) -> None:
        """Take one message: terminal output into `output`, control messages into `messages`."""
        opcode, payload = self.message(timeout)
        if opcode == OP_BINARY:
            self.output += payload
        elif opcode == OP_TEXT:
            self.messages.append(json.loads(payload))
        elif opcode == OP_CLOSE:
            raise EOFError("closed")

    def next_json(self, timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        while not self.messages:
            self.pump(max(0.01, deadline - time.monotonic()))
        return self.messages.pop(0)

    def wait_output(self, needle: bytes | re.Pattern, timeout: float = 10.0) -> bytes:
        deadline = time.monotonic() + timeout
        found = lambda: needle.search(self.output) if isinstance(needle, re.Pattern) else needle in self.output
        while not found():
            left = deadline - time.monotonic()
            if left <= 0:
                raise AssertionError(f"never saw {needle!r} in {self.output[-400:]!r}")
            try:
                self.pump(left)
            except socket.timeout:
                pass
        return self.output


class SshConsole:
    implementation = None
    time_scale: float | None = None

    def setUp(self) -> None:
        if BASH is None:
            self.skipTest("no bash on this machine")
        self.printer = Printer(time_scale=self.time_scale)
        self.addCleanup(self.printer.remove)
        user = pwd.getpwuid(os.getuid())
        self.user = user.pw_name
        self.printer.write("/etc/passwd", f"{user.pw_name}:x:{user.pw_uid}:{user.pw_gid}::{HOME}:{BASH}\n")
        self.printer.path(HOME).mkdir(parents=True)
        # A plain prompt, so the tests read output and not this machine's shell set-up.
        self.printer.write(f"{HOME}/.profile", "PS1='tester$ '\n")
        self.printer.set_fake_state("sudo", {"password": PASSWORD})

    def start(self) -> Service:
        service = Service(self.implementation, self.printer).start()
        self.addCleanup(lambda: service.process.poll() is None and service.stop())
        self.service = service
        self.assertTrue(service.wait_ready(), service.process.poll() is not None and service.process.communicate()[0])
        return service

    def page(self, default_password: bool = False, **options) -> Client:
        client = Client.connect(**options)
        self.addCleanup(client.close)
        self.assertTrue(client.head.startswith("HTTP/1.1 101 "), client.head)
        self.assertEqual(client.next_json(), {"type": "ready", "wait": 0, "default_password": default_password})
        return client

    def sign_in(self, client: Client, password: str = PASSWORD, **extra) -> dict:
        client.send_json({"type": "sign_in", "password": password, "cols": 100, "rows": 30, **extra})
        return client.next_json()

    def shell_pid(self, client: Client) -> int:
        client.type("echo pid-$$-pid\r")
        return int(re.search(rb"pid-(\d+)-pid\r\n", client.wait_output(re.compile(rb"pid-\d+-pid\r\n"))).group(1))

    def gone(self, pid: int, timeout: float = 10.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            time.sleep(0.05)
        return False

    def signed_in(self) -> tuple[Client, str]:
        client = self.page()
        answer = self.sign_in(client)
        self.assertEqual(answer["type"], "attached", answer)
        client.wait_output(b"tester$ ")
        return client, answer["session"]


class Signing(SshConsole):
    def test_requests_that_are_not_the_websocket_or_from_another_origin_are_refused(self) -> None:
        self.start()
        for options, status in (({"path": "/other"}, "404 Not Found"), ({"method": "POST"}, "404 Not Found"),
                                ({"version": "8"}, "400 Bad Request"),
                                ({"origin": "http://evil.example"}, "403 Forbidden")):
            client = Client.connect(**options)
            self.addCleanup(client.close)
            self.assertTrue(client.head.startswith(f"HTTP/1.1 {status}"), (options, client.head))
        self.page(origin=None)

    def test_the_right_password_starts_a_shell_as_the_user_in_its_home(self) -> None:
        self.start()
        client, key = self.signed_in()
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        client.type("echo out-$((40+2)); whoami; pwd\r")
        output = client.wait_output(b"out-42")
        client.wait_output(self.user.encode())
        client.wait_output(str(self.printer.path(HOME)).encode())
        self.assertNotIn(PASSWORD.encode(), output)
        self.assertEqual(self.printer.calls("sudo"), [SUDO_CHECK, SUDO_CHECK])
        self.service.stop()
        self.assertNotIn(PASSWORD, self.service.output)

    def test_a_password_with_a_newline_is_never_checked(self) -> None:
        self.start()
        client = self.page()
        self.assertEqual(self.sign_in(client, f"{PASSWORD}\nmore"), {"type": "wrong_password", "wait": 0})
        self.assertEqual(self.printer.calls("sudo"), [SUDO_CHECK], "only the check for QIDI's default")

    def test_qidis_default_password_signs_in_without_asking(self) -> None:
        self.printer.set_fake_state("sudo", {"password": QIDI_DEFAULT_PASSWORD})
        self.start()
        client = self.page(default_password=True)
        client.send_json({"type": "sign_in", "default": True, "cols": 100, "rows": 30})
        self.assertEqual(client.next_json()["type"], "attached")
        client.wait_output(b"tester$ ")
        # A second page is told from the check already made.
        self.page(default_password=True)
        self.assertEqual(len(self.printer.calls("sudo")), 2)
        self.service.stop()
        self.assertNotIn(QIDI_DEFAULT_PASSWORD, self.service.output)

    def test_a_changed_password_is_asked_for_and_the_default_isnt_counted_wrong(self) -> None:
        self.start()
        client = self.page()
        client.send_json({"type": "sign_in", "default": True, "cols": 100, "rows": 30})
        self.assertEqual(client.next_json(), {"type": "ready", "wait": 0, "default_password": False})
        self.assertEqual(self.sign_in(client, "wrong"), {"type": "wrong_password", "wait": 0})
        self.assertEqual(self.sign_in(client, "wrong"), {"type": "wrong_password", "wait": 0})
        self.assertEqual(self.sign_in(client)["type"], "attached")

    def test_history_comes_with_the_shell(self) -> None:
        self.printer.write(f"{HOME}/.bash_history", "ls\n#1733600000\ndf -h\nls\n")
        self.start()
        client = self.page()
        self.assertEqual(self.sign_in(client)["history"], ["df -h", "ls"])

    def test_at_most_four_shells_run(self) -> None:
        self.start()
        for _ in range(4):
            self.signed_in()
        client = self.page()
        self.assertEqual(self.sign_in(client), {"type": "full"})


class Sessions(SshConsole):
    def test_a_page_reattaches_with_the_key_and_sees_the_output_again(self) -> None:
        self.start()
        first, key = self.signed_in()
        first.type("echo before-$((1+1))\r")
        first.wait_output(b"before-2")
        second = self.page()
        second.send_json({"type": "attach", "session": key, "cols": 90, "rows": 20})
        attached = second.next_json()
        self.assertEqual((attached["type"], attached["session"]), ("attached", key))
        second.wait_output(b"before-2")
        # The first page is told and let go.
        self.assertEqual(first.next_json(), {"type": "elsewhere"})
        self.assertTrue(first.closed())
        second.type("echo after-$((2+2))\r")
        second.wait_output(b"after-4")

    def test_a_key_of_no_shell_is_unknown(self) -> None:
        self.start()
        client = self.page()
        client.send_json({"type": "attach", "session": "0" * 64, "cols": 80, "rows": 24})
        self.assertEqual(client.next_json(), {"type": "unknown_session"})

    def test_typing_without_a_shell_does_nothing(self) -> None:
        self.start()
        client = self.page()
        client.type("echo nobody\r")
        client.send_json({"type": "attach", "session": "x", "cols": 80, "rows": 24})
        self.assertEqual(client.next_json(), {"type": "unknown_session"})

    def test_the_page_ending_the_shell_is_told_so(self) -> None:
        self.start()
        client, key = self.signed_in()
        client.send_json({"type": "end"})
        self.assertEqual(client.next_json(), {"type": "ended", "reason": "end"})
        client.send_json({"type": "attach", "session": key, "cols": 80, "rows": 24})
        self.assertEqual(client.next_json(), {"type": "unknown_session"})

    def test_a_shell_that_exits_reports_its_status(self) -> None:
        self.start()
        client, _ = self.signed_in()
        client.type("exit 3\r")
        self.assertEqual(client.next_json(), {"type": "ended", "reason": "exit", "status": 3})

    def test_resizing_tells_the_shell(self) -> None:
        self.start()
        client, _ = self.signed_in()
        client.send_json({"type": "resize", "cols": 123, "rows": 45})
        time.sleep(0.2)
        client.type("stty size\r")
        client.wait_output(b"45 123")

    def test_the_shells_end_with_the_service(self) -> None:
        self.start()
        client, _ = self.signed_in()
        pid = self.shell_pid(client)
        self.service.stop()
        self.assertTrue(self.gone(pid), "the shell outlived the service")

    @unittest.skipUnless(MODERN_BASH, "the C mark needs bash 4.4 for PS0")
    def test_the_prompt_carries_marks_around_the_operators_prompt(self) -> None:
        self.start()
        client, _ = self.signed_in()
        # bash turns on bracketed paste between the A mark and the prompt.
        self.assertRegex(client.output, rb"\x1b\]133;A\x07(?:\x1b\[\?2004h)?tester\$ \x1b\]133;B\x07")
        start = len(client.output)
        client.type("true\r")
        client.wait_output(re.compile(rb"133;D;0\x07"))
        client.type("false\r")
        client.wait_output(re.compile(rb"133;D;1\x07\x1b\]133;A"))
        marks = [match.group(1) for match in MARK.finditer(client.output[start:])]
        self.assertEqual(marks[:4], [b"C", b"D", b"A", b"B"])


class Waiting(SshConsole):
    # The 30 s sign-in wait in 1.5 s.
    time_scale = 0.05

    def test_three_wrong_passwords_make_sign_in_wait_30_seconds(self) -> None:
        self.start()
        client = self.page()
        self.assertEqual(self.sign_in(client, "wrong"), {"type": "wrong_password", "wait": 0})
        self.assertEqual(self.sign_in(client, "wrong"), {"type": "wrong_password", "wait": 0})
        third = self.sign_in(client, "wrong")
        self.assertEqual(third["type"], "wrong_password")
        self.assertTrue(25 <= third["wait"] <= 30, third)
        # The wait holds for the right password too, and every page is told of it.
        self.assertEqual(self.sign_in(client)["type"], "wrong_password")
        other = Client.connect()
        self.addCleanup(other.close)
        ready = other.next_json()
        self.assertEqual(ready["type"], "ready")
        self.assertGreater(ready["wait"], 0)
        self.assertEqual(len(self.printer.calls("sudo")), 4, "three wrong and the check for QIDI's default")
        time.sleep(30 * 0.05 + 0.3)
        self.assertEqual(self.sign_in(client)["type"], "attached")
        self.assertEqual(len(self.printer.calls("sudo")), 5)


class Timers(SshConsole):
    # 600 s detached in 3 s, 1800 s without typing in 9 s, the 60 s idle exit in 0.3 s.
    time_scale = 0.005

    def test_a_shell_no_page_shows_ends_after_10_minutes(self) -> None:
        service = self.start()
        client, key = self.signed_in()
        pid = self.shell_pid(client)
        client.close()
        # Within the limit it reattaches.
        time.sleep(600 * 0.005 * 0.3)
        page = self.page()
        page.send_json({"type": "attach", "session": key, "cols": 80, "rows": 24})
        self.assertEqual(page.next_json()["type"], "attached")
        page.close()
        # After it the shell ends, and with nothing left the service exits until systemd starts it again.
        self.assertTrue(self.gone(pid, timeout=600 * 0.005 + 5))
        service.process.wait(timeout=5)
        self.assertEqual(service.process.returncode, 0)

    def test_a_shell_locks_after_30_minutes_without_typing_and_the_password_unlocks_it(self) -> None:
        self.start()
        client, key = self.signed_in()
        # Finishes 3 s after the lock, which comes 9 s after the last typing.
        client.type("sleep 12; echo done-$((3+3))\r")
        self.assertEqual(client.next_json(timeout=1800 * 0.005 + 5), {"type": "locked"})
        # Locked, it takes no typing and shows nothing, while the shell keeps running.
        client.type("echo ignored-$((5+5))\r")
        time.sleep(4.5)
        self.assertNotIn(b"done-6", client.output)
        answer = self.sign_in(client, session=key)
        self.assertEqual((answer["type"], answer["session"]), ("attached", key))
        client.wait_output(b"done-6")
        self.assertNotIn(b"ignored-10", client.output)

    def test_a_page_reattaching_to_a_locked_shell_is_told_it_is_locked(self) -> None:
        self.start()
        client, key = self.signed_in()
        self.assertEqual(client.next_json(timeout=1800 * 0.005 + 5), {"type": "locked"})
        page = self.page()
        page.send_json({"type": "attach", "session": key, "cols": 80, "rows": 24})
        self.assertEqual(page.next_json(), {"type": "locked"})

    def test_with_nothing_to_do_the_service_exits(self) -> None:
        service = self.start()
        client = self.page()
        time.sleep(1.0)
        self.assertIsNone(service.process.poll(), "a connected page keeps the service running")
        client.close()
        service.process.wait(timeout=5)
        self.assertEqual(service.process.returncode, 0)


for_each_implementation("ssh-console", globals(), Signing)
for_each_implementation("ssh-console", globals(), Sessions)
for_each_implementation("ssh-console", globals(), Waiting)
for_each_implementation("ssh-console", globals(), Timers)
