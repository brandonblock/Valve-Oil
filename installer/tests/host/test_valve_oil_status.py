from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from installer.runtime import progress, valve_oil_status as status_file
from installer.tests.helpers import temp_path


class ProgressPublisherTests(unittest.TestCase):
    """An install publishes its steps in the progress file, which the status service passes on to the browser
    (installer/tests/interface/test_status.py)."""

    def setUp(self) -> None:
        root = temp_path("vo-progress-")
        self.paths = type("Paths", (), {"printer_data_root": root / "printer_data"})()
        self.paths.printer_data_root.mkdir()

    def test_an_install_publishes_its_steps_for_the_browser(self) -> None:
        def reported() -> dict | None:
            path = status_file.progress_path(self.paths)
            return json.loads(path.read_text()) if path.exists() else None

        steps = (progress.CHECK, progress.CONFIGURATION, progress.SYSTEM_CHANGES, progress.FINISH)
        log = "valve-oil-install-20261118-091402.log"
        try:
            with status_file.progress_published(self.paths, log=log):
                progress.begin(steps, origin=progress.ORIGIN_USB, from_version="26.11.15.1", to_version="26.11.18.2")
                progress.step(progress.CONFIGURATION)
                progress.detail("restarting Moonraker")
                running = reported()
                # A step the run didn't expect counts where it starts.
                progress.step(progress.box_firmware([1]))
                self.assertEqual(reported()["steps"][2], "QIDI Box 1 firmware")
                raise RuntimeError("Box 1 didn't answer")
        except RuntimeError:
            pass
        finally:
            progress.end()
        self.assertEqual(
            {key: running[key] for key in ("schema", "state", "origin", "index", "detail", "from_version", "to_version",
                                           "log", "pid")},
            {"schema": 1, "state": "running", "origin": "usb", "index": 2, "detail": "restarting Moonraker",
             "from_version": "26.11.15.1", "to_version": "26.11.18.2", "log": log, "pid": os.getpid()})
        self.assertEqual(running["steps"], list(steps))
        failed = reported()
        self.assertEqual((failed["state"], failed["index"]), ("failed", 3))
        self.assertIsNotNone(failed["finished_at"])

        # Uninstall removes it with the status file.
        status_file.remove_status(self.paths)
        self.assertIsNone(reported())

    def test_an_install_that_hands_off_never_writes_over_the_firmware_updates_own_install(self) -> None:
        # Over SSH, the install hands off to vo-firmware-update.service, whose install can start and finish before
        # the SSH install's own publisher ends; the browser then shows that install's result, not "handed off".
        steps = (progress.CHECK, progress.QIDI_FIRMWARE.format(target="01.01.07.02"), progress.FINISH)
        path = status_file.progress_path(self.paths)
        try:
            with status_file.progress_published(self.paths) as publisher:
                progress.begin(steps, origin=progress.ORIGIN_SSH, from_version="26.11.23.2", to_version="26.11.23.3")
                progress.step(steps[1])
                self.assertEqual(json.loads(path.read_text())["state"], "running")
                child = {**json.loads(path.read_text()), "state": "succeeded", "pid": os.getpid() + 1,
                         "finished_at": status_file.now()}
                path.write_text(json.dumps(child))
                progress.detail("waiting for the firmware update")
                publisher.outcome = status_file.HANDED_OFF
        finally:
            progress.end()
        self.assertEqual(json.loads(path.read_text()), child)

        # Ended first, it says it handed off, until the firmware update's install writes its own progress.
        path.unlink()
        try:
            with status_file.progress_published(self.paths) as publisher:
                progress.begin(steps, origin=progress.ORIGIN_SSH, from_version="26.11.23.2", to_version="26.11.23.3")
                publisher.outcome = status_file.HANDED_OFF
        finally:
            progress.end()
        self.assertEqual(json.loads(path.read_text())["state"], "handed_off")


class UpdateNowRunTests(unittest.TestCase):
    def test_failed_child_installer_restores_the_previous_bundle(self) -> None:
        from installer.runtime import auto_update
        from installer.runtime.cli import resolve_runtime_paths

        root = temp_path("vo-restore-bundle-")
        paths = resolve_runtime_paths(bundle_root=root / "valve-oil", environ={"VO_PRINTER_DATA_ROOT": str(root)})
        paths.bundle_root.mkdir()
        (paths.bundle_root / "identity").write_text("previous", encoding="utf-8")
        stage = root / "stage"
        staged = stage / "extract" / paths.bundle_root.name
        staged.mkdir(parents=True)
        (staged / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        (stage / "bundle.tar.gz").write_bytes(b"downloaded archive")
        with mock.patch.object(auto_update, "_new_stage", return_value=stage), \
                mock.patch.object(auto_update, "_download_archive"), \
                mock.patch.object(auto_update, "_verify_archive_checksum"), \
                mock.patch.object(auto_update, "_extract_validated_archive"), \
                mock.patch("installer.runtime.qidi_package.exchange_paths", return_value=False):
            with self.assertRaises(auto_update.AutoUpdateError):
                auto_update.run_latest_installer(
                    paths=paths, archive_url="https://example.invalid/bundle.tar.gz", expected_checksum="a" * 64,
                    urlopen=mock.Mock(), run=lambda *_args, **_kwargs: subprocess.CompletedProcess([], 1), environ={},
                )
        self.assertEqual((paths.bundle_root / "identity").read_text(encoding="utf-8"), "previous")

    def test_an_installer_the_kernel_stopped_for_memory_says_so(self) -> None:
        """#837: the kernel's out-of-memory killer stopped the installer an update ran, which left nothing to say why,
        and the update reported only "Latest installer failed." Its install's progress also said automatic updates
        started it."""
        from installer.runtime import auto_update, host_memory, messages
        from installer.runtime.cli import _progress_origin, resolve_runtime_paths

        root = temp_path("vo-oom-update-")
        kmsg = root / "kmsg"
        kmsg.write_text("6,1,0,-;Booting Linux on physical CPU 0x0000000000\n", encoding="utf-8")

        installs = []

        def killed(*_args, **kwargs):
            installs.append(kwargs["env"])
            with kmsg.open("a", encoding="utf-8") as log:
                log.write(f"3,2,{int(time.monotonic() * 1e6)},-;Out of memory: Killed process 2023882 (python3) "
                          "total-vm:237724kB, anon-rss:0kB\n")
            return subprocess.CompletedProcess([], 137)

        def failed(*_args, **_kwargs):
            return subprocess.CompletedProcess([], 1)

        # The failure without a kill first, while the kernel's log holds only the boot.
        for run, message in ((failed, messages.AUTO_UPDATE_INSTALLER_FAILED), (killed, messages.AUTO_UPDATE_OUT_OF_MEMORY)):
            with self.subTest(message=message):
                paths = resolve_runtime_paths(bundle_root=root / run.__name__ / "valve-oil",
                                              environ={"VO_PRINTER_DATA_ROOT": str(root / run.__name__)})
                paths.bundle_root.mkdir(parents=True)
                stage = root / run.__name__ / "stage"
                staged = stage / "extract" / paths.bundle_root.name
                staged.mkdir(parents=True)
                (staged / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
                (stage / "bundle.tar.gz").write_bytes(b"downloaded archive")
                with mock.patch.object(auto_update, "_new_stage", return_value=stage), \
                        mock.patch.object(auto_update, "_download_archive"), \
                        mock.patch.object(auto_update, "_verify_archive_checksum"), \
                        mock.patch.object(auto_update, "_extract_validated_archive"), \
                        mock.patch.object(host_memory, "KMSG", kmsg), \
                        mock.patch("installer.runtime.qidi_package.exchange_paths", return_value=False):
                    with self.assertRaises(auto_update.AutoUpdateError) as stopped:
                        auto_update.run_latest_installer(
                            paths=paths, archive_url="https://example.invalid/bundle.tar.gz", expected_checksum="a" * 64,
                            urlopen=mock.Mock(), run=run, environ={auto_update.KIND_ENV: "update_now"},
                        )
                self.assertEqual(stopped.exception.message, message)
        # The install Update now ran says Update now started it, not automatic updates.
        self.assertEqual(_progress_origin(installs[0]), progress.ORIGIN_UPDATE_NOW)

    def test_update_now_uses_the_persisted_experimental_feed(self) -> None:
        from installer.runtime import auto_update, update_now
        from installer.runtime.cli import resolve_runtime_paths
        from installer.runtime.reporter import create_reporter

        root = temp_path("vo-update-feed-")
        paths = resolve_runtime_paths(bundle_root=root / "bundle", environ={"VO_PRINTER_DATA_ROOT": str(root)})
        auto_update.set_experimental_updates(paths, True)
        installs = []

        def install(**kwargs):
            installs.append(kwargs["archive_url"])

        seams = [
            mock.patch.object(update_now.firmware_update, "load_record", return_value=None),
            mock.patch.object(update_now.safety, "ensure_no_recovery_sentinel"),
            mock.patch.object(update_now.safety, "ensure_printer_idle"),
            mock.patch.object(update_now.safety, "ensure_klipper_ready"),
            mock.patch.object(update_now, "fetch_latest_checksum", return_value="a" * 64),
            mock.patch.object(update_now, "run_latest_installer", side_effect=install),
        ]
        with contextlib.ExitStack() as stack:
            for seam in seams:
                stack.enter_context(seam)
            self.assertTrue(update_now.run_update_now(paths=paths, reporter=create_reporter(io.StringIO(), prefer_plain=True), environ={}))
        self.assertEqual(installs, [auto_update.DEFAULT_DEV_ARCHIVE_URL])
        self.assertEqual(json.loads(auto_update.state_path(paths).read_text())["latest_channel"], "dev")

        auto_update.set_experimental_updates(paths, False)
        with contextlib.ExitStack() as stack:
            for seam in seams:
                stack.enter_context(seam)
            self.assertTrue(update_now.run_update_now(paths=paths, reporter=create_reporter(io.StringIO(), prefer_plain=True), environ={}))
        self.assertEqual(installs, [auto_update.DEFAULT_DEV_ARCHIVE_URL, auto_update.DEFAULT_ARCHIVE_URL])

    def test_pending_firmware_cannot_replace_a_run_started_after_attach(self):
        from installer.runtime import update_now
        from installer.runtime.cli import resolve_runtime_paths
        from installer.runtime.locking import acquire
        from installer.runtime.reporter import create_reporter

        root = temp_path("vo-update-resume-")
        paths = resolve_runtime_paths(bundle_root=root / "bundle", environ={"VO_PRINTER_DATA_ROOT": str(root)})
        output = io.StringIO()
        acquired = []

        def lost_attach(*args):
            self.enterContext(acquire(paths.lock_path))
            acquired.append(status_file.begin_run(paths, kind="automatic", step="install"))
            return False

        with mock.patch.object(update_now.firmware_update, "load_record", return_value={"id": "pending"}), \
                mock.patch.object(status_file, "attach_job", side_effect=lost_attach), \
                mock.patch.object(update_now.firmware_update, "resume_firmware_update",
                                  return_value=update_now.firmware_update.FirmwareUpdateResult("failed")) as resume:
            finished = update_now.run_update_now(paths=paths, reporter=create_reporter(output, prefer_plain=True),
                                                 environ={update_now.JOB_ENV: "new-job"})
        self.assertFalse(finished)
        resume.assert_not_called()
        self.assertEqual(status_file.load_status(paths).run, acquired[0])


    def test_pending_firmware_follow_releases_lock_and_preserves_the_job(self):
        from installer.runtime import update_now
        from installer.runtime.cli import resolve_runtime_paths
        from installer.runtime.locking import acquire
        from installer.runtime.reporter import create_reporter

        root = temp_path("vo-update-follow-")
        paths = resolve_runtime_paths(bundle_root=root / "bundle", environ={"VO_PRINTER_DATA_ROOT": str(root)})
        def resume(**kwargs):
            with acquire(paths.lock_path):
                run = status_file.begin_run(paths, kind="update_now", step="firmware", firmware_update="pending")
                self.assertEqual(run.job, "follow-job")
                status_file.finish_run(paths, run.id, state=status_file.SUCCEEDED)
            return update_now.firmware_update.FirmwareUpdateResult(update_now.firmware_update.SUCCEEDED)

        with mock.patch.object(update_now.firmware_update, "load_record", return_value={"id": "pending"}), \
                mock.patch.object(update_now.firmware_update, "resume_firmware_update", side_effect=resume):
            finished = update_now.run_update_now(paths=paths, reporter=create_reporter(io.StringIO(), prefer_plain=True),
                                                 environ={update_now.JOB_ENV: "follow-job"})
        self.assertTrue(finished)
        completed = status_file.load_status(paths).run
        assert completed is not None
        self.assertEqual(completed.step, "firmware")
        self.assertEqual(completed.state, status_file.SUCCEEDED)

    def test_update_now_waits_for_other_installer_runs_and_reports_why(self) -> None:
        import io

        from installer.runtime import update_now
        from installer.runtime.cli import resolve_runtime_paths
        from installer.runtime.locking import acquire
        from installer.runtime.reporter import create_reporter

        root = temp_path("vo-update-now-")
        paths = resolve_runtime_paths(bundle_root=root / "bundle", environ={"VO_PRINTER_DATA_ROOT": str(root)})
        output = io.StringIO()
        with acquire(paths.lock_path):
            active = status_file.begin_run(paths, kind="automatic", step="install")
            before = status_file.status_path(paths).read_bytes()
            finished = update_now.run_update_now(paths=paths, reporter=create_reporter(output, prefer_plain=True), environ={})
            self.assertEqual(status_file.status_path(paths).read_bytes(), before)
            self.assertTrue(status_file.run_active(status_file.load_status(paths).run))
        self.assertFalse(finished)
        self.assertIn("already in progress", output.getvalue())
        status_file.finish_run(paths, active.id, state=status_file.SUCCEEDED)
        completed = status_file.load_status(paths).run
        assert completed is not None
        self.assertEqual(completed.state, status_file.SUCCEEDED)


if __name__ == "__main__":
    unittest.main()
