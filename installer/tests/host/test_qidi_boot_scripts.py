from __future__ import annotations

import hashlib
import io
import os
import subprocess
import unittest

from installer.runtime import ethernet_mac, mainboard_id
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.state_file import load_installed_state
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_system_root,
    moonraker_urlopen,
    temp_path,
    without_klipper_tree_refusal,
)

UUID = "0f8fad5b-d9cb-469f-a165-70867728950e\n"
RESTART = ["systemctl", "restart", ethernet_mac.UNIT]
RESTART_ID = ["systemctl", "restart", mainboard_id.UNIT]


def qidi_mac(uuid: str) -> str:
    """The address QIDI's script makes: 02 and the first five bytes of the MD5 of /root/uuid, newline included."""
    digest = hashlib.md5(uuid.encode("utf-8")).hexdigest()
    return ":".join(["02", *(digest[start:start + 2] for start in range(0, 10, 2))])


@without_klipper_tree_refusal
class QidiBootScriptInstallTests(unittest.TestCase):
    """QIDI's makerbase-mac.service reads eth0's address every 2 s for good, 4 to 5% of a CPU core. The router knows
    the printer by the address it sets, so the replacement goes in only where it gives the same one."""

    def setUp(self):
        self.printer_root = copy_base_runtime(homing_patched=True)
        self.root = fake_system_root()
        self.env = build_env(self.printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot = self.printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        self.dropin = self.root / ethernet_mac.FILE.lstrip("/")
        self.id_dropin = self.root / mainboard_id.FILE.lstrip("/")

    def _run(self):
        base = fake_host_run(self.root)
        self.commands = []

        def run(command, **kwargs):
            actual = list(command)[4:] if list(command)[:4] == ["sudo", "-S", "-p", ""] else list(command)
            self.commands.append((actual, self.dropin.exists()))
            return base(command, **kwargs)
        return run

    def _install(self):
        report = io.StringIO()
        run_install(self.paths, self.manifest, PlainReporter(report), input_stream=io.StringIO("yes\nno\nno\n"),
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    environ=self.env, run=self._run())
        return report.getvalue()

    def _uninstall(self):
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        run_uninstall(self.paths, self.manifest, compatibility, PlainReporter(io.StringIO()),
                      input_stream=io.StringIO("yes\nno\n"), urlopen=moonraker_urlopen(), environ=self.env,
                      run=self._run())

    def _status(self, operation):
        state = load_installed_state(self.paths.printer_data_root / self.manifest.state_file)
        return state.system_ledger["outcomes"][operation]["status"]

    def test_install_ends_qidis_loop_and_uninstall_brings_it_back(self):
        self._install()
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), ethernet_mac.CONTENT)
        self.assertIn((list(ethernet_mac.CHECK), True), self.commands)
        self.assertIn((RESTART, True), self.commands)
        self.assertEqual(self._status(ethernet_mac.OPERATION), "applied")
        # Uninstall takes it out although the optional OS optimizations stay, and QIDI's script runs again.
        self._uninstall()
        self.assertFalse(self.dropin.exists())
        self.assertIn((RESTART, False), self.commands)

    def test_a_printer_whose_address_is_made_another_way_keeps_its_script(self):
        (self.root / "set_mac.differs").touch()
        report = self._install()
        self.assertFalse(self.dropin.exists())
        self.assertIn("this printer sets its Ethernet address another way", report)
        self.assertEqual(self._status(ethernet_mac.OPERATION), "rejected")
        self.assertNotIn(RESTART, [command for command, _ in self.commands])
        # The board ID script's drop-in doesn't depend on it.
        self.assertTrue(self.id_dropin.exists())

    def test_qidis_board_id_script_ends_and_comes_back_with_an_uninstall(self):
        # On the Smart 5 it waits for a USB mainboard for good and the boot never finishes.
        self._install()
        self.assertEqual(self.id_dropin.read_text(encoding="utf-8"), mainboard_id.CONTENT)
        self.assertIn(RESTART_ID, [command for command, _ in self.commands])
        self._uninstall()
        self.assertFalse(self.id_dropin.exists())

    def test_an_operators_file_of_the_same_name_is_kept(self):
        self.dropin.parent.mkdir(parents=True)
        self.dropin.write_text("[Service]\nNice=5\n", encoding="utf-8")
        self._install()
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), "[Service]\nNice=5\n")
        self.assertNotIn(RESTART, [command for command, _ in self.commands])
        self._uninstall()
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), "[Service]\nNice=5\n")


class EthernetMacRunTests(unittest.TestCase):
    """The drop-in's command, run as systemd runs it, against files and an `ip` that stand in for the printer's."""

    def setUp(self):
        self.host = temp_path("vo-mac-")
        (self.host / "root").mkdir()
        (self.host / "eth0").mkdir()
        (self.host / "bin").mkdir()
        self.address = self.host / "eth0/address"
        self.address.write_text("62:40:75:5f:8a:9e\n", encoding="utf-8")
        self.uuid, self.saved = self.host / "root/uuid", self.host / "root/.mac_addr"
        (self.host / "random").write_text("5b1c7f0e-6f43-4c1d-9d8a-2f3c1f0f7a11\n", encoding="utf-8")
        # Refuses an address while eth0 is up, as the driver does.
        (self.host / "bin/ip").write_text(f"""#!/bin/sh
echo "$@" >> {self.host}/ip.log
case "$5" in
    up) touch {self.host}/up ;;
    down) rm -f {self.host}/up ;;
    address) [ -e {self.host}/up ] && exit 2; echo "$6" > {self.address} ;;
esac
""", encoding="utf-8")
        (self.host / "bin/ip").chmod(0o755)

    def _start(self) -> int:
        line = [line for line in ethernet_mac.CONTENT.splitlines() if line.startswith("ExecStart=/bin/sh -c '")][0]
        script = line[len("ExecStart=/bin/sh -c '"):-1]
        self.assertNotIn("'", script)
        self.assertNotIn("%", script)
        self.assertNotIn("\\", script)
        script = (script.replace("$$", "$").replace("/sys/class/net/eth0/address", str(self.address))
                  .replace("/proc/sys/kernel/random/uuid", str(self.host / "random"))
                  .replace("/root/", f"{self.host}/root/"))
        return subprocess.run(["/bin/sh", "-c", script], timeout=20, capture_output=True,
                              env={**os.environ, "PATH": f"{self.host}/bin:{os.environ['PATH']}"}).returncode

    def _check(self) -> int:
        script = ethernet_mac.CHECK[2].replace("/root/", f"{self.host}/root/")
        return subprocess.run(["/bin/sh", "-c", script], timeout=20, capture_output=True).returncode

    def _ip(self) -> list[str]:
        log = self.host / "ip.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def test_at_boot_eth0_gets_the_address_qidis_script_gives_it(self):
        self.uuid.write_text(UUID, encoding="utf-8")
        self.saved.write_text(qidi_mac(UUID) + "\n", encoding="utf-8")
        self.assertEqual(self._start(), 0)
        self.assertEqual(self.address.read_text(encoding="utf-8").strip(), qidi_mac(UUID))
        self.assertEqual(self._ip(), [f"link set dev eth0 address {qidi_mac(UUID)}"])
        # A run with the address in place, as at an install, leaves the network alone.
        self.assertEqual(self._start(), 0)
        self.assertEqual(len(self._ip()), 1)

    def test_an_eth0_that_is_up_goes_down_for_it_and_comes_back(self):
        self.uuid.write_text(UUID, encoding="utf-8")
        (self.host / "up").touch()
        self.assertEqual(self._start(), 0)
        self.assertEqual(self.address.read_text(encoding="utf-8").strip(), qidi_mac(UUID))
        self.assertTrue((self.host / "up").exists())

    def test_a_printer_without_a_uuid_gets_one_and_keeps_it(self):
        for text in (None, ""):
            with self.subTest(uuid=text):
                self.uuid.unlink(missing_ok=True)
                if text is not None:
                    self.uuid.write_text(text, encoding="utf-8")
                self.assertEqual(self._start(), 0)
                made = self.uuid.read_text(encoding="utf-8")
                self.assertEqual(made, (self.host / "random").read_text(encoding="utf-8"))
                self.assertEqual(self.address.read_text(encoding="utf-8").strip(), qidi_mac(made))
                # QIDI's script makes a new uuid, and address, when this file disagrees.
                self.assertEqual(self.saved.read_text(encoding="utf-8"), qidi_mac(made) + "\n")

    def test_the_check_takes_any_script_that_gave_the_same_address_and_no_other(self):
        self.assertNotEqual(self._check(), 0)
        self.uuid.write_text(UUID, encoding="utf-8")
        self.assertNotEqual(self._check(), 0)
        self.saved.write_text("02:11:22:33:44:55\n", encoding="utf-8")
        self.assertNotEqual(self._check(), 0)
        self.saved.write_text(qidi_mac(UUID) + "\n", encoding="utf-8")
        self.assertEqual(self._check(), 0)

    def test_without_a_uuid_to_read_no_address_is_made_up(self):
        (self.host / "random").unlink()
        self.assertNotEqual(self._start(), 0)
        self.assertEqual(self._ip(), [])
        self.assertFalse(self.saved.exists())

    def test_a_printer_without_ethernet_has_nothing_to_set(self):
        self.uuid.write_text(UUID, encoding="utf-8")
        self.address.unlink()
        self.assertEqual(self._start(), 0)
        self.assertEqual(self._ip(), [])


if __name__ == "__main__":
    unittest.main()
