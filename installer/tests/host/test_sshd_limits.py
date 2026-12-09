from __future__ import annotations

import io
import unittest
from unittest import mock

from installer.runtime import sshd_limits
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
)

CHECK = list(sshd_limits.CHECK)
RELOAD = ["systemctl", "reload", sshd_limits.SERVICE]


class SshdLimitsTests(unittest.TestCase):
    """Issue #594: a burst of SSH handshakes filled a Max 4's memory mid-print. A bad sshd config locks the operator
    out of SSH, so the limits go in only where sshd reads them and accepts them, and leave open sessions running."""

    def _host_context(self, **root_options):
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root(**root_options)
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        env[SYSTEM_ROOT_ENV] = str(root)
        boot = printer_root / "boot-id"
        boot.write_text("test-boot\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(boot)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        self.dropin = root / sshd_limits.FILE.lstrip("/")
        return paths, load_manifest(REPO_ROOT / "installer/package.yaml"), env, root

    def _run(self, root):
        """fake_host_run, recording each root command with whether the drop-in was there when it ran."""
        base = fake_host_run(root)
        self.commands = []

        def run(command, **kwargs):
            actual = list(command)[4:] if list(command)[:4] == ["sudo", "-S", "-p", ""] else list(command)
            self.commands.append((actual, self.dropin.exists()))
            return base(command, **kwargs)
        return run

    def _install(self, paths, manifest, env, root):
        report = io.StringIO()
        run_install(paths, manifest, PlainReporter(report), input_stream=io.StringIO("yes\nno\nno\n"),
                    urlopen=moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg"),
                    environ=env, run=self._run(root))
        return report.getvalue()

    def _uninstall(self, paths, manifest, env, root, answers="yes\nyes\n"):
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        run_uninstall(paths, manifest, compatibility, PlainReporter(io.StringIO()), input_stream=io.StringIO(answers),
                      urlopen=moonraker_urlopen(), environ=env, run=self._run(root))

    def _limits_outcome(self, paths, manifest):
        return load_installed_state(paths.printer_data_root / manifest.state_file).system_ledger["outcomes"][sshd_limits.OPERATION]

    def test_install_checks_and_reloads_and_uninstall_removes(self):
        paths, manifest, env, root = self._host_context()
        self._install(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), sshd_limits.CONTENT)
        # sshd checked the config with the file in place, and the listener was reloaded, never restarted.
        self.assertIn((CHECK, True), self.commands)
        self.assertIn((RELOAD, True), self.commands)
        self.assertNotIn(sshd_limits.SERVICE, [command[-1] for command, _ in self.commands if command[:2] == ["systemctl", "restart"]])
        self.assertEqual(self._limits_outcome(paths, manifest)["status"], "applied")
        # Kept when the operator keeps the OS optimizations, removed when they're undone.
        self._uninstall(paths, manifest, env, root, "yes\nno\n")
        self.assertTrue(self.dropin.exists())
        self._install(paths, manifest, env, root)
        self._uninstall(paths, manifest, env, root)
        self.assertFalse(self.dropin.exists())
        self.assertIn((RELOAD, False), self.commands)

    def test_update_replaces_an_earlier_releases_limits(self):
        paths, manifest, env, root = self._host_context()
        earlier = sshd_limits.MARKER + "MaxStartups 10:30:60\n"
        with mock.patch.object(sshd_limits, "CONTENT", earlier):
            self._install(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), earlier)
        self._install(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), sshd_limits.CONTENT)
        self._uninstall(paths, manifest, env, root)
        self.assertFalse(self.dropin.exists())

    def test_an_operators_file_of_the_same_name_is_kept(self):
        paths, manifest, env, root = self._host_context()
        self.dropin.write_text("MaxStartups 20:30:60\n", encoding="utf-8")
        self._install(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), "MaxStartups 20:30:60\n")
        self.assertEqual(self._limits_outcome(paths, manifest)["status"], "unsupported")
        self.assertNotIn(RELOAD, [command for command, _ in self.commands])
        self._uninstall(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), "MaxStartups 20:30:60\n")

    def test_an_sshd_config_without_the_include_gets_nothing(self):
        paths, manifest, env, root = self._host_context(sshd_includes=False)
        report = self._install(paths, manifest, env, root)
        self.assertFalse(self.dropin.exists())
        self.assertIn("doesn't include /etc/ssh/sshd_config.d", report)
        self.assertEqual(self._limits_outcome(paths, manifest)["status"], "unsupported")
        self.assertNotIn(CHECK, [command for command, _ in self.commands])

    def test_settings_sshd_rejects_are_taken_back_out(self):
        paths, manifest, env, root = self._host_context()
        (root / "sshd.reject").write_text("/etc/ssh/sshd_config.d/vo-limits.conf line 4: Bad SSH2 option\n", encoding="utf-8")
        report = self._install(paths, manifest, env, root)
        # The install goes ahead without the file, and says why.
        self.assertFalse(self.dropin.exists())
        self.assertIn("rejected the SSH connection limits (/etc/ssh/sshd_config.d/vo-limits.conf line 4: Bad SSH2 option)", report)
        self.assertEqual(self._limits_outcome(paths, manifest)["status"], "rejected")
        state = load_installed_state(paths.printer_data_root / manifest.state_file)
        self.assertNotIn(sshd_limits.OPERATION, state.system_ledger["restore_preimages"])
        # An update whose limits sshd rejects puts the earlier release's file back, which uninstall still removes.
        (root / "sshd.reject").unlink()
        earlier = sshd_limits.MARKER + "MaxStartups 10:30:60\n"
        with mock.patch.object(sshd_limits, "CONTENT", earlier):
            self._install(paths, manifest, env, root)
        (root / "sshd.reject").write_text("Bad SSH2 option\n", encoding="utf-8")
        self._install(paths, manifest, env, root)
        self.assertEqual(self.dropin.read_text(encoding="utf-8"), earlier)
        self._uninstall(paths, manifest, env, root)
        self.assertFalse(self.dropin.exists())


class IncludeTests(unittest.TestCase):
    def _includes(self, text):
        path = fake_system_root() / "etc/ssh/sshd_config"
        path.write_text(text, encoding="utf-8")
        return sshd_limits.includes_dropins(path)

    def test_only_an_include_every_connection_reads_counts(self):
        self.assertTrue(self._includes("Include /etc/ssh/sshd_config.d/*.conf\n"))
        self.assertTrue(self._includes("  include sshd_config.d/*.conf # local\n"))
        self.assertFalse(self._includes("#Include /etc/ssh/sshd_config.d/*.conf\n"))
        self.assertFalse(self._includes("Match User git\n  Include /etc/ssh/sshd_config.d/*.conf\n"))
        self.assertFalse(self._includes("Include /etc/ssh/other.d/*.conf\n"))


if __name__ == "__main__":
    unittest.main()
