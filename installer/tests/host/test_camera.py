"""The camera captures about a frame a second with nobody watching: viewers stream, so they get every frame, and a
timelapse print keeps a stream open so its frames are current (installer/tests/interface/test_camera_keeper.py). Valve
Oil changes QIDI's camera entry only while it is QIDI's, and puts back only what it changed."""
from __future__ import annotations

import io
import json
import unittest
from types import SimpleNamespace

from installer.runtime import camera
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import REPO_ROOT, temp_path

STOCK_CONF = REPO_ROOT / "installer/stock/qidi-max4-defaults/firmwares/01.01.07.02/config/crowsnest.conf"
UID = "eb58151f-a04c-4613-994a-7d7e770e137c"
# QIDI's entry as the Max 4, Plus 5, and Smart 5 databases ship it.
QIDI_ENTRY = {
    "name": "qidi", "enabled": True, "icon": "mdiWebcam", "aspect_ratio": "4:3", "target_fps": 15,
    "target_fps_idle": 5, "location": "printer", "service": "mjpegstreamer-adaptive",
    "stream_url": "/webcam/?action=stream", "snapshot_url": "/webcam/?action=snapshot", "flip_horizontal": False,
    "flip_vertical": False, "rotation": 0, "source": "database", "extra_data": {}, "uid": UID,
}



class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Moonraker:
    """Moonraker's webcam API over HTTP, holding the entries; post_item updates the fields it is given."""

    def __init__(self, webcams=None, *, down=False):
        self.webcams = [dict(entry) for entry in (webcams or [])]
        self.down = down
        self.posts = []

    def __call__(self, request, timeout=0):
        if self.down:
            raise OSError("Connection refused")
        url = getattr(request, "full_url", str(request))
        if url.endswith("/server/webcams/list"):
            return _Response(json.dumps({"result": {"webcams": self.webcams}}).encode())
        body = json.loads(request.data.decode())
        self.posts.append((url.split("7125", 1)[-1], body))
        if url.endswith("/server/webcams/item"):
            entry = next(entry for entry in self.webcams if entry["uid"] == body["uid"])
            entry.update({key: value for key, value in body.items() if key != "uid"})
        return _Response(b'{"result": "ok"}')


def _paths():
    root = temp_path("camera-") / "printer_data"
    (root / "config").mkdir(parents=True)
    return SimpleNamespace(printer_data_root=root, moonraker_url="http://127.0.0.1:7125/printer/objects/query?print_stats")


def _reporter():
    return PlainReporter(io.StringIO())


class CameraEntryTests(unittest.TestCase):
    def test_qidis_entry_streams_and_uninstall_puts_it_back(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "mjpegstreamer")
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(len(moonraker.posts), 1)
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams, [QIDI_ENTRY])
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_an_entry_the_operator_set_is_left_alone(self):
        for changed in ({"service": "webrtc-camerastreamer"}, {"name": "printer"},
                        {"stream_url": "http://10.0.0.5/stream"}):
            with self.subTest(changed=changed):
                paths, moonraker = _paths(), Moonraker([{**QIDI_ENTRY, **changed}])
                camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
                camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
                self.assertEqual(moonraker.posts, [])
                self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_uninstall_keeps_a_viewer_the_operator_chose_after_install(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        moonraker.webcams[0]["service"] = "uv4l-mjpeg"
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "uv4l-mjpeg")
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())

    def test_moonraker_not_answering_changes_nothing_and_the_record_waits(self):
        paths, moonraker = _paths(), Moonraker([QIDI_ENTRY])
        camera.switch_entry(paths, reporter=_reporter(), urlopen=Moonraker(down=True))
        self.assertFalse((paths.printer_data_root / camera.RECORD).exists())
        camera.switch_entry(paths, reporter=_reporter(), urlopen=moonraker)
        camera.restore_entry(paths, reporter=_reporter(), urlopen=Moonraker(down=True))
        self.assertTrue((paths.printer_data_root / camera.RECORD).exists())
        camera.restore_entry(paths, reporter=_reporter(), urlopen=moonraker)
        self.assertEqual(moonraker.webcams[0]["service"], "mjpegstreamer-adaptive")


class CrowsnestRestartTests(unittest.TestCase):
    """crowsnest reads crowsnest.conf as it starts, so it restarts when its running ustreamer disagrees."""

    def _proc(self, *cmdlines):
        proc = temp_path("proc-")
        for pid, arguments in enumerate(cmdlines, start=100):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cmdline").write_bytes(b"\0".join(argument.encode() for argument in arguments) + b"\0")
        return proc

    def _restarts(self, *, flag: bool, running):
        paths = _paths()
        text = STOCK_CONF.read_text(encoding="utf-8")
        if flag:
            text = camera.klipper_cfg.set_option_value(text, "cam 1", "custom_flags", "--slowdown", add_missing=True)
        (paths.printer_data_root / camera.CONF).write_text(text, encoding="utf-8")
        ustreamer = ["/home/qidi/crowsnest/bin/ustreamer/ustreamer", "--host", "127.0.0.1", "-p", "8080"]
        cmdlines = [["xargs", ustreamer[0]], ["bash", "crowsnest"]]
        if running is not None:
            cmdlines.append(ustreamer + (["--slowdown"] if running else []))
        moonraker = Moonraker()
        camera.sync_crowsnest(paths, reporter=_reporter(), urlopen=moonraker, proc=self._proc(*cmdlines))
        return moonraker.posts

    def test_crowsnest_restarts_only_when_the_running_streamer_differs(self):
        restart = [("/machine/services/restart", {"service": "crowsnest"})]
        self.assertEqual(self._restarts(flag=True, running=False), restart)
        self.assertEqual(self._restarts(flag=False, running=True), restart)
        self.assertEqual(self._restarts(flag=True, running=True), [])
        self.assertEqual(self._restarts(flag=False, running=False), [])
        # crowsnest not streaming: it reads crowsnest.conf when it starts.
        self.assertEqual(self._restarts(flag=True, running=None), [])


if __name__ == "__main__":
    unittest.main()
