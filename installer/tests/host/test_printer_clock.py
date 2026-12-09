"""Uninstall takes back the 12-hour clock Valve Oil's status service set from the time zone, while it is still the one
it set, and leaves a clock an operator picked (installer/runtime/printer_clock.py)."""
from __future__ import annotations

import io
import json
import unittest
import urllib.error
from types import SimpleNamespace

from installer.runtime import printer_clock
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import temp_path

ITEM = "http://127.0.0.1:7125/server/database/item?namespace=fluidd&key=uiSettings.general.timeFormat"


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Moonraker:
    """Moonraker's database item for Fluidd's time format over HTTP; `value` None is no value."""

    def __init__(self, value=None, *, down=False):
        self.value = value
        self.down = down
        self.deleted = 0

    def __call__(self, request, timeout=0):
        if self.down:
            raise OSError("Connection refused")
        url = getattr(request, "full_url", str(request))
        assert url == ITEM, url
        method = getattr(request, "get_method", lambda: "GET")()
        if self.value is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        if method == "DELETE":
            self.deleted += 1
            self.value = None
        return _Response(json.dumps({"result": {"namespace": "fluidd", "key": "uiSettings.general.timeFormat",
                                                "value": self.value}}).encode())


def _paths(record=None):
    root = temp_path("clock-") / "printer_data"
    root.mkdir(parents=True)
    if record is not None:
        (root / printer_clock.RECORD_FILE).write_text(json.dumps(record) + "\n")
    return SimpleNamespace(printer_data_root=root, moonraker_url="http://127.0.0.1:7125/printer/objects/query?print_stats")


class UninstallTests(unittest.TestCase):
    def restore(self, paths, moonraker) -> str:
        out = io.StringIO()
        printer_clock.restore_at_uninstall(paths, reporter=PlainReporter(out), urlopen=moonraker)
        self.assertFalse((paths.printer_data_root / printer_clock.RECORD_FILE).exists())
        return out.getvalue()

    def test_the_clock_set_from_the_zone_is_taken_back(self):
        moonraker = Moonraker("hours12")
        self.assertIn("Took Valve Oil's 12-hour clock off", self.restore(_paths({"follows": True, "wrote": "hours12"}), moonraker))
        self.assertEqual((moonraker.value, moonraker.deleted), (None, 1))

    def test_a_picked_clock_stays(self):
        for record, value in (({"follows": False, "wrote": None}, "hours12"),
                              # Fluidd changed it after Valve Oil wrote it.
                              ({"follows": True, "wrote": "hours12"}, "hours24"),
                              # Valve Oil wrote nothing.
                              ({"follows": True, "wrote": None}, "iso")):
            with self.subTest(record=record, value=value):
                moonraker = Moonraker(value)
                self.assertEqual(self.restore(_paths(record), moonraker), "")
                self.assertEqual((moonraker.value, moonraker.deleted), (value, 0))

    def test_without_moonraker_the_uninstall_goes_on(self):
        out = self.restore(_paths({"follows": True, "wrote": "hours12"}), Moonraker(down=True))
        self.assertIn("Fluidd's time format wasn't put back", out)

    def test_without_a_record_nothing_is_asked(self):
        moonraker = Moonraker("hours12", down=True)
        self.assertEqual(self.restore(_paths(), moonraker), "")


if __name__ == "__main__":
    unittest.main()
