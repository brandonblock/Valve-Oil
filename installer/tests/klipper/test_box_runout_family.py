"""vo_box_runout_continue's material families: every filament type in QIDI's filament lists and Valve Oil's
filament catalog has the family a runout continues within, so a new type fails here until it's given one."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from installer.tests.klipper_fakes import load_extra

runout = load_extra("box_runout_continue")
catalog = load_extra("filament_catalog")

REPO_ROOT = Path(__file__).resolve().parents[3]
FAMILIES = {
    "PLA": ("PLA", "PLA-CF", "PLA-S", "PLA-AERO", "PLA+"),
    "PETG": ("PETG", "PETG-CF", "PETG-GF", "PET-CF", "PET-GF", "PET"),
    "PA": ("PA", "PA-CF", "PA-S", "PA6-CF", "PA6-GF", "PA12-CF", "PAHT", "PAHT-CF", "PAHT-GF", "PAHT-S", "UltraPA",
           "UltraPA-CF25"),
    "ABS": ("ABS", "ABS-GF", "ABS-S"),
    "ASA": ("ASA", "ASA-AERO", "ASA-CF"),
    "TPU": ("TPU", "TPU-GF", "TPU-AERO", "TPU-AERO 64D"),
    "PC": ("PC", "PC-CF", "PC-GF"),
    "PC-FR": ("PC-FR",),
    "PC-ABS-FR": ("PC-ABS-FR",),
    "PPS": ("PPS-CF", "PPS-GF"),
    "PPA": ("PPA-CF",),
    "TPEE": ("TPEE",),
    "PEBA": ("PEBA",),
    "PVA": ("PVA",),
}


def listed_types():
    types = set()
    for path in REPO_ROOT.glob("installer/stock/*/firmwares/*/config/officiall_filas_list.cfg"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            match = re.match(r"^type\s*=\s*(.*)$", line.strip())
            if match and match.group(1).strip():
                types.add(match.group(1).strip())
    for entry in catalog.CATALOG["filaments"]:
        kind = entry.get("type") if isinstance(entry, dict) else None
        if kind:
            types.add(kind)
    return types


class FamilyTest(unittest.TestCase):
    def test_every_type_qidi_and_valve_oil_list_has_its_family(self):
        expected = {kind.upper(): name for name, kinds in FAMILIES.items() for kind in kinds}
        types = listed_types()
        self.assertGreater(len(types), 20)
        for kind in sorted(types):
            with self.subTest(kind):
                self.assertIn(kind.upper(), expected, "a type with no family here: give it one in FAMILIES")
                self.assertEqual(runout.family(kind), expected[kind.upper()])
        for kind, name in expected.items():
            with self.subTest(kind):
                self.assertEqual(runout.family(kind), name)

    def test_a_missing_type_has_no_family(self):
        for kind in ("", None, "  "):
            self.assertEqual(runout.family(kind), "")

    def test_names_and_spacing_dont_matter(self):
        self.assertEqual(runout.family(" pla-cf "), "PLA")
        self.assertEqual(runout.family("PA12-CF"), "PA")
        self.assertEqual(runout.family("ultrapa-cf25"), "PA")


if __name__ == "__main__":
    unittest.main()
