#!/usr/bin/env python3
"""Check vo-services' network share against real servers: Samba, NFS-Ganesha over NFS v3 and v4, vsftpd, and pyftpdlib.

It runs the servers and the printers' own build of `vo-services shares` in arm64 Linux containers, asks the service
for listings and copies over its HTTP API as Files does, and compares names, sizes, dates, and checksums. Then a proxy
between the two freezes, trickles, resets, or closes the connection at several points of a listing and of a copy, and
after each the check looks for a process, connection, or open file of that use while the proxy still holds its end.
The service's limits are a tenth as long as on the printer there. FTP sends files over a second connection the proxy
isn't in, and installer/tests/interface/test_shares.py covers the same faults for it.

`--program` checks another build than the committed one. Needs Docker, and takes half a minute once its image is built.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PROGRAM = REPO_ROOT / "installer/system/vo_services/vo-services"
DOCKERFILE = """FROM debian:bookworm-slim
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \\
    dbus nfs-ganesha nfs-ganesha-vfs python3-pyftpdlib rpcbind samba vsftpd >/dev/null && rm -rf /var/lib/apt/lists/*
"""
SCALE = 0.1
SIGN_IN, LISTING, COPY = 10.0, 20.0, 15.0
SHARE = Path("/srv/prints")
HOME = Path("/home/qidi")
QIDI = 1001
USER, PASSWORD = "printer", "secret horse"
MODIFIED = 1767323045
FAULTS = ("freeze", "trickle", "reset", "close")
FTP_LISTS_ONLY, FTP_MACHINE = 21, 2121

SMB_CONF = f"""[global]
server role = standalone server
smb ports = 445
disable netbios = yes
load printers = no
map to guest = never
[prints]
path = {SHARE}
read only = yes
valid users = {USER}
"""
GANESHA_CONF = f"""NFS_CORE_PARAM {{ Enable_NLM = false; Enable_RQUOTA = false; Protocols = 3,4; }}
NFSv4 {{ Graceless = true; }}
EXPORT {{ Export_Id = 1; Path = {SHARE}; Pseudo = {SHARE}; Access_Type = RO; Squash = No_Root_Squash; SecType = sys;
  Protocols = 3,4; Transports = TCP; PrivilegedPort = true; FSAL {{ Name = VFS; }} }}
"""
VSFTPD_CONF = f"""listen=YES
local_enable=YES
local_root={SHARE}
seccomp_sandbox=NO
secure_chroot_dir=/run/vsftpd
delay_failed_login=0
"""
PYFTPDLIB = f"""
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer
users = DummyAuthorizer()
users.add_user({USER!r}, {PASSWORD!r}, {str(SHARE)!r})
FTPHandler.authorizer = users
FTPHandler.auth_failed_timeout = 0
FTPServer(("127.0.0.1", {FTP_MACHINE}), FTPHandler).serve_forever()
"""


def outside(program: Path) -> int:
    tag = f"valve-oil/shares-check:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:16]}"
    present = subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if present.returncode:
        subprocess.run(["docker", "build", "--quiet", "--platform", "linux/arm64", "--tag", tag, "-"],
                       input=DOCKERFILE.encode(), check=True)
    command = [
        "docker", "run", "--rm", "--init", "--platform", "linux/arm64", "--network", "none",
        # NFS-Ganesha opens files by handle, which tmpfs has and the container's own file system doesn't.
        "--cap-add", "DAC_READ_SEARCH", "--cap-add", "SYS_RESOURCE", "--tmpfs", "/srv", "--tmpfs", f"{HOME}:exec",
        "-v", f"{Path(__file__).resolve()}:/check/scripts/check_shares.py:ro", "-v", f"{program.resolve()}:/vo-services:ro",
        tag, "python3", "/check/scripts/check_shares.py", "--inside"]
    # A container for each kind of share, all at once, as they mostly wait.
    checks = [subprocess.Popen([*command, name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
              for name in SHARES]
    failed = False
    for check in checks:
        output = check.communicate()[0]
        if check.returncode:
            failed = True
            print(output, end="")
        else:
            print(output.splitlines()[-1])
    return int(failed)


# ---- In the container ----

class Moonraker(BaseHTTPRequestHandler):
    """A printer with nothing to do."""

    def do_GET(self) -> None:
        body = json.dumps({"result": {"status": {"print_stats": {"state": "standby"},
                                                 "idle_timeout": {"state": "Idle"}}}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


class Proxy:
    """Passes a connection on to a server on this machine until `cut` bytes of answers, and then does as `fault` says."""

    def __init__(self, to: int) -> None:
        self.to = to
        self.cut: int | None = None
        self.fault = ""
        self.passed = 0
        self.held: list[socket.socket] = []
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=16)
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def set(self, fault: str = "", cut: int | None = None) -> None:
        for connection in self.held:
            connection.close()
        self.held, self.passed, self.fault, self.cut = [], 0, fault, cut

    def _accept(self) -> None:
        while True:
            client, _ = self.listener.accept()
            # A server may take NFS only from ports under 1024, which the proxy then has to use as well.
            server = socket.socket()
            for port in range(1023, 600, -1):
                try:
                    server.bind(("127.0.0.1", port))
                    server.connect(("127.0.0.1", self.to))
                    break
                except OSError:
                    server.close()
                    server = socket.socket()
            # Dropped at once when closed, so it isn't taken for one a worker left.
            server.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            threading.Thread(target=self._pass, args=(client, server), daemon=True).start()
            threading.Thread(target=self._answers, args=(server, client), daemon=True).start()

    def _pass(self, client: socket.socket, server: socket.socket) -> None:
        try:
            while data := client.recv(65536):
                server.sendall(data)
        except OSError:
            pass
        # Closing alone would leave it open for as long as _answers waits for more.
        try:
            server.shutdown(socket.SHUT_RD)
        except OSError:
            pass
        server.close()

    def _answers(self, server: socket.socket, client: socket.socket) -> None:
        try:
            while data := server.recv(65536):
                if self.cut is not None and self.passed + len(data) > self.cut:
                    client.sendall(data[:self.cut - self.passed])
                    self.held.append(client)
                    if self.fault == "reset":
                        client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    if self.fault in ("reset", "close"):
                        client.shutdown(socket.SHUT_RDWR) if self.fault == "close" else client.close()
                    # One that trickles goes on with the answer, a byte at a time.
                    for byte in data[self.cut - self.passed:] if self.fault == "trickle" else b"":
                        client.sendall(bytes([byte]))
                        time.sleep(SCALE)
                    return
                self.passed += len(data)
                client.sendall(data)
            client.close()
        except OSError:
            pass


class Failed(Exception):
    pass


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise Failed(message)


def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", 7139, timeout=60)
    try:
        connection.request(method, path, None if body is None else json.dumps(body),
                           {"Content-Type": "application/json", "X-Valve-Oil": "shares"})
        answer = connection.getresponse()
        return answer.status, json.loads(answer.read())
    finally:
        connection.close()


def post(name: str, **body) -> dict:
    return request("POST", f"/api/{name}", body)[1]


def copy(path: str) -> dict:
    started = post("copy", path=path)
    expect("copy" in started, f"the copy of {path} didn't start: {started}")
    while (state := request("GET", "/api/state")[1]["copy"])["state"] == "copying":
        time.sleep(0.01)
    return state


class Service:
    def __init__(self) -> None:
        self.start()

    def start(self) -> None:
        # The root the tests move paths under is the container's own, which leaves only the shorter waits.
        env = {"VO_SERVICES_TEST_ROOT": "/", "VO_SERVICES_TEST_TIME_SCALE": str(SCALE), "PATH": os.environ["PATH"]}
        self.process = subprocess.Popen(
            ["setpriv", f"--reuid={QIDI}", f"--regid={QIDI}", "--clear-groups", "--no-new-privs",
             "--inh-caps=-all,+net_bind_service", "--ambient-caps=-all,+net_bind_service",
             "--bounding-set=-all,+net_bind_service", "/vo-services", "shares"], env=env)
        for _ in range(100):
            try:
                request("GET", "/api/state")
                return
            except OSError:
                time.sleep(0.05)
        raise Failed("the service didn't start")

    def stop(self) -> None:
        self.process.terminate()
        self.process.wait(5)

    def left(self, port: int) -> str:
        """What there still is of a use of the share, whose server is on `port`."""
        pid = self.process.pid
        for stat in Path("/proc").glob("[0-9]*/stat"):
            try:
                if int(stat.read_text().rpartition(")")[2].split()[1]) == pid:
                    return f"process {stat.parent.name}"
            except OSError:
                pass
        for line in Path("/proc/net/tcp").read_text().splitlines()[1:]:
            _, _, remote, state = line.split()[:4]
            if int(remote.rpartition(":")[2], 16) == port:
                return f"a connection in state {state}"
        for link in Path(f"/proc/{pid}/fd").iterdir():
            try:
                if "(deleted)" in os.readlink(link):
                    return "an open unnamed file"
            except OSError:
                pass
        passing = HOME / ".cache/valve-oil/shares"
        return f"files in {passing}" if passing.exists() and any(passing.iterdir()) else ""


def serve() -> None:
    subprocess.run(["useradd", "-m", "-u", "1500", "-s", "/bin/bash", USER], check=True)
    subprocess.run(["chpasswd"], input=f"{USER}:{PASSWORD}", text=True, check=True)
    folder = SHARE / "Größe & test"
    (SHARE / "many").mkdir(parents=True)
    folder.mkdir()
    (SHARE / "part.gcode").write_bytes(os.urandom(20_000_001))
    (folder / "übung 日本.gcode").write_text("; accents\n")
    (SHARE / "notes.txt").write_text("not a print file\n")
    (SHARE / "link.gcode").symlink_to("/etc/passwd")
    for number in range(1500):
        (SHARE / f"many/part {number}.gcode").write_text(f"; {number}\n")
    for path in [SHARE, *SHARE.rglob("*")]:
        if not path.is_symlink():
            os.utime(path, (MODIFIED, MODIFIED))
    Path("/etc/samba/smb.conf").write_text(SMB_CONF)
    subprocess.run(["smbpasswd", "-s", "-a", USER], input=f"{PASSWORD}\n{PASSWORD}\n", text=True, check=True,
                   stdout=subprocess.DEVNULL)
    for path in ("/run/dbus", "/run/ganesha", "/var/run/ganesha", "/run/vsftpd", "/run/rpcbind"):
        Path(path).mkdir(parents=True, exist_ok=True)
    Path("/etc/ganesha/ganesha.conf").write_text(GANESHA_CONF)
    Path("/etc/vsftpd.conf").write_text(VSFTPD_CONF)
    # The usual module waits after a wrong password for longer than the shortened limit.
    Path("/etc/pam.d/vsftpd").write_text("auth required pam_unix.so nodelay\naccount required pam_unix.so\n")
    subprocess.run(["rpcbind"], check=True)
    subprocess.run(["dbus-daemon", "--system"], check=True)
    subprocess.run(["smbd", "-D"], check=True)
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    subprocess.Popen(["ganesha.nfsd", "-F", "-L", "/tmp/ganesha.log", "-f", "/etc/ganesha/ganesha.conf"], **quiet)
    subprocess.Popen(["vsftpd", "/etc/vsftpd.conf"], **quiet)
    subprocess.Popen([sys.executable, "-c", PYFTPDLIB], **quiet)
    for port in (111, 445, 2049, FTP_LISTS_ONLY, FTP_MACHINE):
        for attempt in range(200):
            try:
                # Dropped at once, so it isn't taken for one a worker left.
                with socket.create_connection(("127.0.0.1", port), 1) as probe:
                    probe.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                break
            except OSError:
                time.sleep(0.05)
        else:
            raise Failed(f"the server on port {port} didn't start")
    # NFS-Ganesha tells the port mapper a little after it listens.
    for attempt in range(200):
        if b"mountd" in subprocess.run(["rpcinfo", "-p"], capture_output=True).stdout:
            return
        time.sleep(0.05)
    raise Failed("NFS-Ganesha didn't register its mount service")


SHARES = {
    "SMB": ({"kind": "smb", "folder": "prints", "user": USER, "password": PASSWORD}, 445),
    "NFS v3": ({"kind": "nfs", "folder": str(SHARE)}, 2049),
    "NFS v4": ({"kind": "nfs", "folder": str(SHARE)}, 2049),
    "FTP (vsftpd)": ({"kind": "ftp", "folder": str(SHARE), "user": USER, "password": PASSWORD}, FTP_LISTS_ONLY),
    "FTP (pyftpdlib)": ({"kind": "ftp", "folder": "", "user": USER, "password": PASSWORD}, FTP_MACHINE),
}
SETTINGS = HOME / "printer_data/valve_oil/share.json"


def set_up(name: str, port: int, service: Service) -> None:
    """Save the share, and for NFS v4 have the service use that version of a server that has both."""
    settings, standard = SHARES[name]
    server = "127.0.0.1" if port == standard and port != FTP_MACHINE else f"127.0.0.1:{port}"
    answer = post("save", server=server, **settings)
    expect("share" in answer, f"it couldn't be saved: {answer}")
    if settings["kind"] != "nfs":
        return
    saved = json.loads(SETTINGS.read_text())
    expect(saved["version"] == 3, f"NFS v3 wasn't tried first: {saved}")
    if name != "NFS v4":
        return
    service.stop()
    SETTINGS.write_text(json.dumps(saved | {"version": 4}))
    service.start()


def works(name: str, service: Service) -> None:
    settings, port = SHARES[name]
    wrong = dict(settings, server=f"127.0.0.1:{port}")
    if "password" in settings:
        refused = post("save", **(wrong | {"password": "wrong"}))
        expect(refused.get("code") == "signin", f"a wrong password gave {refused}")
    refused = post("save", **(wrong | {"folder": f"{settings['folder']}/nothing"}))
    # NFS servers answer a folder they don't export as one the client may not have.
    expect(refused.get("code") in (("notfound", "signin") if "nfs" == settings["kind"] else ("notfound",)),
           f"a missing folder gave {refused}")
    set_up(name, port, service)
    listed = post("list", path="")
    entries = {entry["name"]: entry for entry in listed.get("entries", [])}
    if name == "FTP (pyftpdlib)":
        # It gives a link as the file it leads to, which a client can't tell from a file.
        entries.pop("link.gcode")
    expect(sorted(entries) == ["Größe & test", "many", "part.gcode"], f"listed {listed}")
    part = entries["part.gcode"]
    expect((part["folder"], part["size"]) == (False, 20_000_001) and entries["many"]["folder"], f"listed {listed}")
    # A server without MLSD lists only the day of a file older than half a year.
    close = 86400 if name == "FTP (vsftpd)" else 1
    expect(abs(part["modified"] - MODIFIED) < close, f"part.gcode's date is {part['modified']}")
    expect(len(post("list", path="many")["entries"]) == 1500, "not every file of many/ was listed")
    named = post("list", path="Größe & test")["entries"]
    expect([entry["name"] for entry in named] == ["übung 日本.gcode"], f"listed {named}")
    for path in ("part.gcode", "Größe & test/übung 日本.gcode"):
        state = copy(path)
        expect(state["state"] == "done", f"copying {path} gave {state}")
        mine, theirs = HOME / "printer_data/gcodes/Share" / path, SHARE / path
        expect(hashlib.sha256(mine.read_bytes()).digest() == hashlib.sha256(theirs.read_bytes()).digest(),
               f"{path} isn't what is on the share")
        expect(int(mine.stat().st_mtime) == MODIFIED, f"{path} has the date {mine.stat().st_mtime}")
        inode = mine.stat().st_ino
        expect(copy(path)["state"] == "done" and mine.stat().st_ino == inode, f"{path} was copied again")
        mine.unlink()
    expect(post("list", path="nothing").get("code") == "notfound", "a missing folder was listed")
    expect(copy("nothing.gcode")["failure"]["code"] == "notfound", "a missing file was copied")
    expect(not service.left(port), f"left: {service.left(port)}")


def ends(name: str, service: Service) -> int:
    """Every fault at every point ends the use in time and leaves nothing."""
    proxy = Proxy(SHARES[name][1])
    set_up(name, proxy.port, service)
    uses = {"listing": (lambda: post("list", path="many").get("code"), LISTING, (0.0, 0.3, 0.9)),
            "copy": (lambda: copy("part.gcode").get("failure", {}).get("code"), COPY, (0.5,))}
    tried = 0
    for use, (run, limit, cuts) in uses.items():
        proxy.set()
        expect(run() is None, f"the {use} doesn't work through the proxy")
        whole = proxy.passed
        (HOME / "printer_data/gcodes/Share/part.gcode").unlink(missing_ok=True)
        for fault in FAULTS:
            for cut in cuts:
                where = f"{fault} at {cut:.0%} of a {use}"
                proxy.set(fault, int(whole * cut))
                started = time.monotonic()
                code = run()
                took = time.monotonic() - started
                expect(code in ("unreachable", "lost", "other"), f"{where} gave {code}")
                expect(took < limit * SCALE + 1.0, f"{where} took {took:.1f} s")
                if fault in ("freeze", "trickle"):
                    expect(code != "other", f"{where} gave {code}")
                expect(not service.left(proxy.port), f"{where} left {service.left(proxy.port)}")
                tried += 1
    expect(not any(path.is_file() for path in (HOME / "printer_data/gcodes/Share").rglob("*")), "part of a file is among the printer's files")
    proxy.set()
    expect(post("list", path="many").get("code") is None, "the share doesn't work after the faults")
    proxy.set()
    return tried


def inside(name: str) -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 7125), Moonraker)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (HOME / "printer_data/gcodes").mkdir(parents=True)
    for path in [HOME, *HOME.rglob("*")]:
        os.chown(path, QIDI, QIDI)
    started = time.monotonic()
    try:
        serve()
        service = Service()
        works(name, service)
        result = "listings and copies match"
        if SHARES[name][0]["kind"] != "ftp":
            result += f", and nothing was left after {ends(name, service)} faults"
        service.stop()
    except Failed as error:
        print(f"{name} failed: {error}", flush=True)
        return 1
    print(f"{name}: {result} ({time.monotonic() - started:.0f} s)", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--program", type=Path, default=PROGRAM, help="the arm64 build to check (default: the committed one)")
    parser.add_argument("--inside", choices=SHARES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    return inside(args.inside) if args.inside else outside(args.program)


if __name__ == "__main__":
    raise SystemExit(main())
