"""vo-qidi-agent announces the printer on the LAN as QIDI's touchscreen app did, so QIDI Studio and QIDI's phone app
find it (openspec/specs/qidi-app-duties): an SSDP NOTIFY every 5 s from UDP port 1900, alternating broadcast to port
5729 and multicast to 239.255.255.250 port 5863, and the mkswifi answer on UDP port 8989 while Wi-Fi has an address.

The printer's interfaces are fakes with 127.0.0.1, so the announcements loop back to this machine. They also go out on
its network while a test runs, with this test's serial number, which no printer has."""
from __future__ import annotations

import socket
import time

from installer.tests.interface.agent_printer import MANIFEST, SERIAL, AgentCase, manifest
from installer.tests.interface.harness import for_each_implementation

BROADCAST = ("255.255.255.255", 5729)
MULTICAST = ("239.255.255.250", 5863)
WIRELESS = """Inter-| sta-|   Quality        |   Discarded packets               | Missed | WE
 face | tus | link level noise |  nwid  crypt   frag  retry   misc | beacon | 22
 wlan0: 0000   48.  -62.  -256        0      0      0      0      0        0
"""


def notify(host: str, *, mac: str, signal: int, status: str, ip: str = "127.0.0.1", model: str = "QD_MAX4",
           name: str = "3DP-MAX4-DEF") -> bytes:
    return (f"NOTIFY * HTTP/1.1\r\nHOST: {host}\r\nServer: UPnP/1.0\r\nLocation: {ip}\r\n"
            f"NT: urn:qiditech-com:device:3dprinter:1\r\nUSN: {SERIAL}\r\nCache-Control: max-age=1800\r\n"
            f"DevModel.qidi.com: {model}\r\nDevName.qidi.com: {name}\r\nDevMAC.qidi.com: {mac}\r\n"
            f"DevSignal.qidi.com: {signal}\r\nDevConnect.qidi.com: false\r\nDevBind.qidi.com: false\r\n"
            f"DevStatus.qidi.com: {status}\r\n\r\n").encode()


def _listener(port: int, group: str | None = None) -> socket.socket:
    listener = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    listener.bind(("0.0.0.0", port))
    if group is not None:
        listener.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(group) + socket.inet_aton("127.0.0.1"))
    listener.setblocking(False)
    return listener


def _loops_back(target: tuple[str, int], listener: socket.socket) -> bool:
    """Whether a packet sent as the agent sends it reaches a listener on this machine."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton("127.0.0.1"))
        probe = b"vo-lan-probe %f" % time.monotonic()
        try:
            sender.sendto(probe, target)
        except OSError:
            return False
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            try:
                if listener.recv(2048) == probe:
                    return True
            except BlockingIOError:
                time.sleep(0.01)
    return False


class Lan(AgentCase):
    time_scale = 0.1

    @classmethod
    def setUpClass(cls) -> None:
        cls.broadcast = _listener(BROADCAST[1])
        cls.multicast = _listener(MULTICAST[1], MULTICAST[0])
        cls.reaches = {BROADCAST: _loops_back(BROADCAST, cls.broadcast),
                       MULTICAST: _loops_back(MULTICAST, cls.multicast)}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.broadcast.close()
        cls.multicast.close()

    def setUp(self) -> None:
        super().setUp()
        self.printer.write("/sys/class/net/wlan0/address", "aa:bb:cc:00:00:01\n")
        self.printer.write("/sys/class/net/eth0/address", "aa:bb:cc:00:00:02\n")
        self.printer.write("/proc/net/wireless", WIRELESS)
        self.drain()

    def drain(self) -> None:
        for listener in (self.broadcast, self.multicast):
            while True:
                try:
                    listener.recv(65536)
                except BlockingIOError:
                    break

    # ---- SSDP ----

    def listen(self, count: int, timeout: float) -> list[tuple[float, tuple[str, int], bytes]]:
        """This test's printer's announcements until `count` are heard or `timeout` passes: (time, target, packet)."""
        if not self.reaches[BROADCAST]:
            self.skipTest("broadcasts sent here don't come back to this machine")
        heard, deadline = [], time.monotonic() + timeout
        while len(heard) < count and time.monotonic() < deadline:
            for target, listener in ((BROADCAST, self.broadcast), (MULTICAST, self.multicast)):
                try:
                    packet = listener.recv(65536)
                except BlockingIOError:
                    continue
                if f"USN: {SERIAL}\r\n".encode() in packet:
                    heard.append((time.monotonic(), target, packet))
            time.sleep(0.005)
        return heard

    def announcements(self, count: int) -> list[tuple[float, tuple[str, int], bytes]]:
        heard = self.listen(count, 10.0)
        # Multicast on the loopback interface doesn't come back on some hosts; there only the broadcasts are heard.
        if self.reaches[MULTICAST]:
            self.assertEqual(len(heard), count, heard)
        return heard

    def test_it_announces_every_five_seconds_alternating_broadcast_and_multicast(self) -> None:
        self.printer.set_ipv4("wlan0", "127.0.0.1")
        self.printer.set_ipv4("eth0", "127.0.0.1")
        self.status["print_stats"] = {"state": "printing", "info": {"current_layer": 4}}
        self.start()
        # The values are taken as the agent connects to Moonraker, so the announcements after it say printing.
        heard = [item for item in self.announcements(8) if b"DevStatus.qidi.com: printing" in item[2]]
        targets = [target for _, target, _ in heard]
        if self.reaches[MULTICAST]:
            self.assertGreaterEqual(len(heard), 4)
            self.assertTrue(all(earlier != later for earlier, later in zip(targets, targets[1:])), targets)
            gaps = [later - earlier for (earlier, _, _), (later, _, _) in zip(heard, heard[1:])]
            self.assertTrue(all(gap > 5 * self.time_scale * 0.7 for gap in gaps), gaps)
        for _, target, packet in heard:
            # Wi-Fi's address and MAC address when Wi-Fi has an address; never linked to a QIDI account or its cloud.
            self.assertEqual(packet, notify(target[0], mac="AA:BB:CC:00:00:01", signal=2, status="printing"))

    def test_without_wifi_it_announces_ethernet_and_stops_without_a_network(self) -> None:
        self.printer.write(MANIFEST, manifest("S5"))
        self.printer.set_ipv4("eth0", "127.0.0.1")
        self.start()
        [(_, target, packet)] = self.announcements(1)
        self.assertEqual(packet, notify(target[0], mac="AA:BB:CC:00:00:02", signal=0, status="standby", model="S5",
                                        name="3DP-S5-DEF"))
        self.printer.set_ipv4("eth0", None)
        time.sleep(2 * 5 * self.time_scale)
        self.drain()
        self.assertEqual(self.listen(1, 3 * 5 * self.time_scale), [])

    # ---- mkswifi ----

    def ask(self, request: bytes = b"mkswifi discovery", timeout: float = 2.0) -> bytes | None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(timeout)
            client.sendto(request, ("127.0.0.1", 8989))
            try:
                return client.recv(65536)
            except socket.timeout:
                return None

    def wait_listening(self) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.ask(timeout=0.2) is not None:
                return
        self.fail("nothing answered mkswifi on port 8989")

    def test_mkswifi_is_answered_with_the_apps_line_and_the_printers_alias(self) -> None:
        self.printer.write(MANIFEST, manifest("QD_PLUS5"))
        self.printer.set_ipv4("wlan0", "127.0.0.1")
        self.config["user.alias"] = "Workshop"
        self.start()
        self.wait_listening()
        self.assertEqual(self.ask(), f"mkswifi:PLUS5,0A:BD:11:88:2F:3C,127.0.0.1,moonraker,ready,ASCSDS,wifi,"
                                     f"{SERIAL},Workshop".encode())
        self.assertIsNone(self.ask(b"M99999", timeout=0.5))

        # The app's default alias when none is saved.
        del self.config["user.alias"]
        self.assertTrue(self.ask().endswith(f",wifi,{SERIAL},3DP-ABC-DEF".encode()))

    def test_mkswifi_is_answered_only_while_wifi_has_an_address(self) -> None:
        self.printer.set_ipv4("eth0", "127.0.0.1")
        self.start()
        self.assertIsNone(self.ask(timeout=3 * 3 * self.time_scale))
        self.printer.set_ipv4("wlan0", "127.0.0.1")
        self.wait_listening()
        self.printer.set_ipv4("wlan0", None)
        time.sleep(2 * 3 * self.time_scale)
        self.assertIsNone(self.ask(timeout=0.5))


for_each_implementation("qidi-agent", globals(), Lan)
