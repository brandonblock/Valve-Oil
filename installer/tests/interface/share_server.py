"""A file server for the share tests that can stop working partway.

`ShareServer` speaks enough FTP for `vo-services shares` to list folders and copy files. `fault` names where it stops
behaving, "sign-in", "listing", or "copy", and how: "freeze" keeps the connection open and says no more, "trickle" sends a
byte every `trickle_seconds`, "reset" drops the connection, and "close" ends it early. A client of another protocol gets
only as far as "sign-in", which is all this server needs of it.
"""
from __future__ import annotations

import posixpath
import socket
import struct
import threading
import time


class Stopped(Exception):
    """The connection is over as far as this server is concerned."""


class ShareServer:
    def __init__(self, files: dict[str, bytes], *, password: str = "secret") -> None:
        self.files = files
        self.modified = "20260102030405"
        self.password = password
        self.fault: tuple[str, str] | None = None
        self.trickle_seconds = 1.0
        # What a listing sends besides the files, as (facts, name).
        self.extra_entries: list[tuple[str, str]] = []
        # The size SIZE gives in place of the file's.
        self.claimed_size: int | None = None
        # How much of a file is sent before the fault.
        self.sent_before_fault = 200_000
        self.commands: list[str] = []
        self.accepted = 0
        self.stopping = threading.Event()
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=64)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self.stopping.set()
        self.listener.close()

    def _accept(self) -> None:
        while not self.stopping.is_set():
            try:
                connection, _ = self.listener.accept()
            except OSError:
                return
            self.accepted += 1
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _misbehave(self, connection: socket.socket, how: str) -> None:
        if how == "reset":
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        elif how == "trickle":
            while not self.stopping.wait(self.trickle_seconds):
                connection.sendall(b"2")
        elif how == "freeze":
            self.stopping.wait()
        raise Stopped

    def _at(self, place: str, connection: socket.socket) -> None:
        if self.fault is not None and self.fault[0] == place:
            self._misbehave(connection, self.fault[1])

    def _serve(self, control: socket.socket) -> None:
        listening: socket.socket | None = None
        try:
            with control:
                self._at("sign-in", control)
                say = lambda text: control.sendall(f"{text}\r\n".encode())
                say("220 ready")
                folder = "/"
                for raw in control.makefile("rb"):
                    line = raw.decode().rstrip("\r\n")
                    self.commands.append(line)
                    command, _, argument = line.partition(" ")
                    path = posixpath.normpath(posixpath.join(folder, argument)).lstrip("/")
                    if command == "USER":
                        say("331 password")
                    elif command == "PASS":
                        say("230 in" if argument == self.password else f"530 not {argument}")
                    elif command == "FEAT":
                        say("211-Features\r\n MLST type*;size*;modify*;\r\n211 End")
                    elif command == "CWD":
                        found = any(name.startswith(f"{path}/") for name in self.files) or path in ("", ".")
                        folder = "/" + path if found else folder
                        say("250 there" if found else "550 no such folder")
                    elif command == "EPSV":
                        listening = socket.create_server(("127.0.0.1", 0))
                        say(f"229 Entering (|||{listening.getsockname()[1]}|)")
                    elif command == "MLSD":
                        self._send(control, listening, self._listing(folder.lstrip("/")), "listing")
                    elif command == "SIZE" and path in self.files:
                        say(f"213 {self.claimed_size or len(self.files[path])}")
                    elif command == "MDTM" and path in self.files:
                        say(f"213 {self.modified}")
                    elif command == "RETR" and path in self.files:
                        self._send(control, listening, self.files[path], "copy")
                    elif command in ("SIZE", "RETR", "MDTM"):
                        say("550 no such file")
                    elif command == "QUIT":
                        say("221 bye")
                        return
                    else:
                        say("200 fine")
        except (Stopped, OSError):
            pass

    def _listing(self, folder: str) -> bytes:
        entries = dict.fromkeys(self.extra_entries)
        for name, content in self.files.items():
            if folder and not name.startswith(f"{folder}/"):
                continue
            first, _, rest = name[len(folder) + 1 if folder else 0:].partition("/")
            entries[("type=dir;" if rest else f"type=file;size={len(content)};modify={self.modified};", first)] = None
        return "".join(f"{facts} {name}\r\n" for facts, name in entries).encode()

    def _send(self, control: socket.socket, listening: socket.socket, content: bytes, place: str) -> None:
        data, _ = listening.accept()
        listening.close()
        with data:
            control.sendall(b"150 sending\r\n")
            if self.fault is not None and self.fault[0] == place:
                data.sendall(content[:self.sent_before_fault if place == "copy" else 10])
                self._misbehave(data, self.fault[1])
            data.sendall(content)
        control.sendall(b"226 sent\r\n")


def wait_until(condition, timeout: float, message: str) -> float:
    """How long `condition` took to hold."""
    started = time.monotonic()
    while not condition():
        if time.monotonic() - started > timeout:
            raise AssertionError(f"not within {timeout} s: {message}")
        time.sleep(0.005)
    return time.monotonic() - started
