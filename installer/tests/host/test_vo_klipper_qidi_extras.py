"""Valve Oil's Klipper loads a section's module from QIDI's ~/klipper/klippy/extras when its own tree has none
(klipper/klippy/qidi_extras.py, called from klippy.py's load_object). Third-party modules such as Shake&Tune link or
copy themselves there; an operator's [shaketune] halted Valve Oil's Klipper with "Section 'shaketune' is not a valid
config section" after an update (issue #380), while QIDI's Klipper loaded it."""
from __future__ import annotations

import os
import sys
import unittest

from installer.tests.helpers import REPO_ROOT, temp_path

KLIPPY = REPO_ROOT / "klipper/klippy"
if str(KLIPPY) not in sys.path:
    sys.path.insert(0, str(KLIPPY))

import extras  # noqa: E402  (Valve Oil's Klipper's)
import qidi_extras  # noqa: E402


class QidiExtrasTests(unittest.TestCase):
    def setUp(self):
        root = temp_path("vo-qidi-extras-")
        self.extras = root / "klipper/klippy/extras"
        self.extras.mkdir(parents=True)
        self.addCleanup(lambda: [sys.modules.pop(name) for name in list(sys.modules)
                                 if name.startswith("extras.vo_test_")])

    def test_linked_package_loads_with_imports_into_the_tree(self):
        # As Shake&Tune's install.sh links it: a package elsewhere, linked by name, importing Klipper's modules
        # relative to extras and its own relative to itself.
        package = self.extras.parent.parent.parent / "vo_test_tune_repo/vo_test_tune"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(
            "from .helper import VALUE\nfrom .. import shaper_defs\n"
            "def load_config(config):\n    return (VALUE, shaper_defs.DEFAULT_DAMPING_RATIO, config)\n")
        (package / "helper.py").write_text("VALUE = 'linked'\n")
        os.symlink(package, self.extras / "vo_test_tune")

        path = qidi_extras.find("vo_test_tune", str(self.extras))
        module = qidi_extras.load("vo_test_tune", path)

        self.assertEqual(module.load_config("section"), ("linked", 0.1, "section"))
        self.assertIs(sys.modules["extras.vo_test_tune"], module)
        self.assertIs(extras.vo_test_tune, module)

    def test_copied_module_loads(self):
        (self.extras / "vo_test_shell.py").write_text("def load_config(config):\n    return 'copied'\n")

        module = qidi_extras.load("vo_test_shell", qidi_extras.find("vo_test_shell", str(self.extras)))

        self.assertEqual(module.load_config(None), "copied")

    def test_compiled_and_missing_modules_are_not_found(self):
        # QIDI's compiled modules reach the tree only as the copies the installer checked.
        (self.extras / "vo_test_box.cpython-39-aarch64-linux-gnu.so").write_bytes(b"\x7fELF")
        (self.extras / "vo_test_empty").mkdir()

        for name in ("vo_test_box", "vo_test_empty", "vo_test_absent", "../extras/vo_test_box", ""):
            with self.subTest(name=name):
                self.assertIsNone(qidi_extras.find(name, str(self.extras)))

    def test_failed_import_leaves_nothing_behind(self):
        (self.extras / "vo_test_broken.py").write_text("raise ImportError('needs a library')\n")

        with self.assertRaises(ImportError):
            qidi_extras.load("vo_test_broken", qidi_extras.find("vo_test_broken", str(self.extras)))
        self.assertNotIn("extras.vo_test_broken", sys.modules)


if __name__ == "__main__":
    unittest.main()
