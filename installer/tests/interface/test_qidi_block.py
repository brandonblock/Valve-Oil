"""vo-qidi-block keeps the printer from reaching QIDI and the services QIDI's software uses, from before QIDI's app and
Moonraker start, and takes everything it blocked away when it stops (openspec/specs/qidi-app-duties, "The printer
stays off QIDI's servers"). These run the service as systemd does, as a root process that says it's ready with
READY=1 and is stopped by SIGTERM, against a printer whose `ip` and `systemctl` are fakes."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import sqlite3
import time

from installer.tests.interface.harness import Printer, Service, for_each_implementation

DATABASE = "/home/qidi/printer_data/database/moonraker-sql.db"
FRPC = "/root/Frp/frpc.json"
PROTOCOL = "86"
STOCK_HOSTS = "127.0.0.1\tlocalhost qidi-s5\n::1\t\tlocalhost ip6-localhost ip6-loopback\n127.0.1.1       qidi-s5\n"
QIDI_NAMES = ("api.qidimaker.com", "us-mqtt.qidimaker.com", "peershare.qidimaker.com", "download.na.qidi3dprinter.com",
              "u.peergine.com", "ip-api.com", "api.ipify.org", "arksine.github.io", "api.simplyprint.io")
LISTED_ADDRESSES = {"8.149.135.149", "203.107.6.88", "183.232.231.100"}
# The printer's own route, which the service must never touch.
KERNEL_ROUTE = {"address": "192.168.1.0/24", "protocol": "kernel"}


class QidiBlock:
    implementation = None

    def setUp(self) -> None:
        self.printer = Printer()
        self.addCleanup(self.printer.remove)
        self.prepare_printer()

    def prepare_printer(self) -> None:
        self.printer.write("/etc/hosts", STOCK_HOSTS)
        self.printer.write(FRPC, json.dumps({"serverAddr": "frp7.qidi3dprinter.com", "serverPort": 7080}))
        database = self.printer.path(DATABASE)
        database.parent.mkdir(parents=True)
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE config (id INTEGER PRIMARY KEY AUTOINCREMENT, section TEXT NOT NULL, "
                       "key TEXT NOT NULL, value TEXT, UNIQUE(section, key))")
        db.close()
        self.printer.set_fake_state("ip", {"routes": [KERNEL_ROUTE]})
        self.printer.set_fake_state("systemctl", {"units": {"frpc.service": "inactive"}})

    def settings(self, **values: str) -> None:
        with sqlite3.connect(self.printer.path(DATABASE)) as db:
            for name, value in values.items():
                section, key = name.split("__")
                db.execute("INSERT OR REPLACE INTO config (section, key, value) VALUES (?, ?, ?)", (section, key, value))
        db.close()

    def service(self, *args: str) -> Service:
        return Service(self.implementation, self.printer, *args)

    def start_ready(self) -> Service:
        service = self.service().start()
        self.addCleanup(lambda: service.process.poll() is None and service.process.kill())
        self.assertTrue(service.wait_ready(), f"{self.implementation} never said it was ready:\n{service.process}")
        return service

    def resolves_nowhere(self, name: str) -> bool:
        hosts = self.printer.read("/etc/hosts")
        return f"0.0.0.0 {name}\n" in hosts and f":: {name}\n" in hosts

    def test_qidi_is_blocked_by_the_time_the_service_is_ready(self) -> None:
        self.settings(general__lan_mode="0", mqtt__ip="192.168.1.20", p2p__connect="47.88.1.2:7781",
                      p2p__peer="relay7.qidi3dprinter.com:443")
        service = self.start_ready()
        for name in (*QIDI_NAMES, "relay7.qidi3dprinter.com", "frp7.qidi3dprinter.com"):
            self.assertTrue(self.resolves_nowhere(name), name)
        self.assertTrue(self.printer.read("/etc/hosts").startswith(STOCK_HOSTS))
        # The cloud's public address is blocked; its private MQTT broker and the public DNS servers never are.
        self.assertEqual(self.printer.routes(PROTOCOL), LISTED_ADDRESSES | {"47.88.1.2"})
        self.assertIn("192.168.1.0/24", self.printer.routes("kernel"))
        self.assertEqual(oct(self.printer.path("/etc/hosts").stat().st_mode & 0o777), "0o644")
        self.assertFalse(self.printer.path("/etc/.hosts.vo-qidi-block").exists())
        self.assertEqual(service.stop(), 0)

    def test_stopping_takes_everything_it_blocked_away(self) -> None:
        service = self.start_ready()
        self.assertTrue(self.printer.routes(PROTOCOL))
        self.assertEqual(service.stop(), 0)
        self.assertEqual(self.printer.read("/etc/hosts"), STOCK_HOSTS)
        self.assertEqual(self.printer.fake_state("ip")["routes"], [KERNEL_ROUTE])
        self.assertIn("vo_qidi_block: stopped: nothing blocked", service.output)

    def test_an_operators_hosts_lines_are_kept(self) -> None:
        self.printer.write("/etc/hosts", STOCK_HOSTS + "10.0.0.2 nas")
        service = self.start_ready()
        hosts = self.printer.read("/etc/hosts")
        self.assertTrue(hosts.startswith(STOCK_HOSTS + "10.0.0.2 nas\n# vo:qidi-block begin\n"), hosts)
        self.assertTrue(hosts.endswith("# vo:qidi-block end\n"))
        service.stop()
        self.assertEqual(self.printer.read("/etc/hosts"), STOCK_HOSTS + "10.0.0.2 nas\n")

    def test_a_missing_database_still_blocks_from_the_start(self) -> None:
        self.printer.path(DATABASE).unlink()
        service = self.start_ready()
        self.assertTrue(self.resolves_nowhere("api.qidimaker.com"))
        self.assertEqual(self.printer.routes(PROTOCOL), LISTED_ADDRESSES)
        service.stop()

    def test_moonrakers_database_is_only_read(self) -> None:
        self.settings(mqtt__ip="us-mqtt2.qidimaker.com:1883")
        folder = self.printer.path(DATABASE).parent
        before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir()}
        service = self.start_ready()
        self.assertTrue(self.resolves_nowhere("us-mqtt2.qidimaker.com"))
        service.stop()
        after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in folder.iterdir()}
        self.assertEqual(after, before)

    def test_qidis_frp_client_is_stopped_while_it_runs_or_waits_to_restart(self) -> None:
        for state in ("active", "activating"):
            with self.subTest(state=state):
                self.printer.set_fake_state("systemctl", {"units": {"frpc.service": state}})
                service = self.start_ready()
                self.assertIn(["systemctl", "stop", "frpc.service"], self.printer.calls("systemctl"))
                self.assertEqual(self.printer.fake_state("systemctl")["units"]["frpc.service"], "inactive")
                service.stop()
                self.assertIn(f"stopped QIDI's frpc ({state})", service.output)

    def test_frps_state_is_asked_for_when_systemd_records_a_start(self) -> None:
        # systemd links each unit's invocation in /run/systemd/units, new at every start and restart. With those
        # records, a stopped frpc isn't asked about every 30 s, and one that starts is stopped at the next check.
        self.printer = Printer(time_scale=0.02)
        self.addCleanup(self.printer.remove)
        self.prepare_printer()
        units = self.printer.path("/run/systemd/units")
        units.mkdir(parents=True)
        service = self.start_ready()
        # 60 s of the service's time: two 30 s checks without the records.
        time.sleep(1.2)
        asked = [["systemctl", "is-active", "frpc.service"]]
        self.assertEqual(self.printer.calls("systemctl"), asked)
        self.printer.set_fake_state("systemctl", {"units": {"frpc.service": "activating"}})
        os.symlink("2e246f05b1c04074a106a8f906e1f1b7", units / "invocation:frpc.service")
        deadline = time.monotonic() + 10
        while ["systemctl", "stop", "frpc.service"] not in self.printer.calls("systemctl"):
            self.assertLess(time.monotonic(), deadline, "frpc wasn't stopped")
            time.sleep(0.02)
        self.assertEqual(self.printer.calls("systemctl"), [*asked, *asked, ["systemctl", "stop", "frpc.service"]])
        service.stop()

    def test_a_stopped_frp_client_is_left_alone(self) -> None:
        service = self.start_ready()
        service.stop()
        self.assertEqual(self.printer.calls("systemctl"), [["systemctl", "is-active", "frpc.service"]])

    def test_a_route_the_kernel_refuses_is_reported_and_the_rest_go_in(self) -> None:
        self.printer.set_fake_state("ip", {"routes": [KERNEL_ROUTE], "refuse": ["203.107.6.88"]})
        service = self.start_ready()
        self.assertEqual(self.printer.routes(PROTOCOL), LISTED_ADDRESSES - {"203.107.6.88"})
        service.stop()
        self.assertIn("vo_qidi_block: couldn't block 203.107.6.88: RTNETLINK answers: Operation not permitted",
                      service.output)

    def test_routes_of_other_programs_are_never_removed(self) -> None:
        foreign = {"address": "8.8.4.4", "protocol": "static"}
        stale = {"address": "1.2.3.4", "protocol": PROTOCOL}
        self.printer.set_fake_state("ip", {"routes": [KERNEL_ROUTE, foreign, stale]})
        service = self.start_ready()
        # An earlier run's route that isn't wanted any more goes; another program's stays.
        self.assertNotIn("1.2.3.4", self.printer.routes())
        self.assertIn("8.8.4.4", self.printer.routes("static"))
        service.stop()
        self.assertEqual(self.printer.fake_state("ip")["routes"], [KERNEL_ROUTE, foreign])

    def test_clear_removes_the_block_and_routes_without_running_the_service(self) -> None:
        service = self.start_ready()
        # Killed as a crash would, leaving everything in place.
        service.process.send_signal(signal.SIGKILL)
        service.stop()
        self.assertTrue(self.resolves_nowhere("api.qidimaker.com"))
        result = self.service("clear").run()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.printer.read("/etc/hosts"), STOCK_HOSTS)
        self.assertEqual(self.printer.fake_state("ip")["routes"], [KERNEL_ROUTE])

    def test_other_arguments_are_refused(self) -> None:
        result = self.service("block", "more").run()
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stdout)


for_each_implementation("qidi-block", globals(), QidiBlock)
