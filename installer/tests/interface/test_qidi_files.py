"""vo-qidi-agent answers QIDI's Moonraker for the print file list, its statistics, and the official filament list,
as QIDI's touchscreen app did, in the app's result shapes and bytes (openspec/specs/qidi-app-duties). QIDI's extensions
component serves /api/qidiclient/files/list, files/stats, and config/offical_filament_list by asking the agent."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile

from installer.tests.interface.agent_printer import PRINTER_DATA, AgentCase
from installer.tests.interface.harness import REPO_ROOT, for_each_implementation

STOCK_FILAMENTS = REPO_ROOT / "installer/stock/qidi-max4-defaults/firmwares/01.01.07.01/config/officiall_filas_list.cfg"


def compact(value) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()


# Entries of QIDI's app's list captured on a Smart 5 (01.01.02.01), printer_data at /home/qidi/printer_data.
CAPTURED = [
    '{"extension":".3mf","filename":"Little+Stitch.gcode.3mf","filepath":"/home/qidi/printer_data/.cache/Little+Stitch.gcode.3mf","plate_count":"1","plates":[{"bed_type":"cool_plate","filament_colour":"#898F9B","filament_type":"PLA","filament_weight":"4g","nozzle_diameter":"0.400000","plate_index":"1","print_time":"33m","print_time_seconds":1999,"used_extruders":"0"}],"print_objects":[{"identify_id":4022,"name":"D128B7DB3B17D597A3333AF582665470.OBJ_ID_0_COPY_0","skipped":false}],"show_filament_weight":"4g","show_print_time":"33m","thumbnails":[{"data_size":68773,"height":1,"width":-1}]}',  # noqa: E501
    '{"extension":".3mf","filename":"Campfire lamp.gcode.3mf","filepath":"/home/qidi/printer_data/gcodes/Campfire lamp.gcode.3mf","plate_count":"3","plates":[{"bed_type":"cool_plate","filament_colour":"#804040","filament_type":"PLA","filament_weight":"76g","nozzle_diameter":"0.400000","plate_index":"1","print_time":"2h54m","print_time_seconds":10487,"used_extruders":"0"},{"bed_type":"cool_plate","filament_colour":"#804040","filament_type":"PLA","filament_weight":"3g","nozzle_diameter":"0.400000","plate_index":"2","print_time":"21m","print_time_seconds":1286,"used_extruders":"0"},{"bed_type":"cool_plate","filament_colour":"#FF0000","filament_type":"PLA","filament_weight":"82g","nozzle_diameter":"0.400000","plate_index":"3","print_time":"5h39m","print_time_seconds":20342,"used_extruders":"1"}],"print_objects":[{"identify_id":122,"name":"TEALIGHT_CAMP_FIRE_LAYYYYYYYMP.STL_1_ID_0_COPY_0","skipped":false},{"identify_id":166,"name":"TEALIGHT_CAMP_FIRE_LAMCCAPP.STL_ID_0_COPY_0","skipped":false},{"identify_id":144,"name":"TEALIGHT_CAMP_FIRE_LAYYYYYYYMP.STL_2_ID_0_COPY_0","skipped":false}],"show_filament_weight":"76g","show_print_time":"2h 54m","thumbnails":[{"data_size":55874,"height":1,"width":-1},{"data_size":7666,"height":2,"width":-2},{"data_size":61542,"height":3,"width":-3}]}',  # noqa: E501
    '{"extension":".3mf","filename":"Foldable_carrot.gcode.3mf","filepath":"/home/qidi/printer_data/gcodes/Foldable_carrot.gcode.3mf","plate_count":"1","plates":[{"bed_type":"supertack_plate","filament_colour":"#FF8000;#00FF00","filament_type":"PLA;PLA","filament_weight":"26g","nozzle_diameter":"0.400000","plate_index":"1","print_time":"1h29m","print_time_seconds":5395,"used_extruders":"0;1"}],"print_objects":[{"identify_id":428,"name":"MARCHEWKA_V8.STEP_ID_0_COPY_0","skipped":false}],"show_filament_weight":"26g","show_print_time":"1h 29m","thumbnails":[{"data_size":39702,"height":1,"width":-1}]}',  # noqa: E501
    '{"extension":".3mf","filename":"Little+Stitch.gcode.3mf","filepath":"/home/qidi/printer_data/gcodes/Little+Stitch.gcode.3mf","plate_count":"1","plates":[{"bed_type":"cool_plate","filament_colour":"#898F9B","filament_type":"PLA","filament_weight":"4g","nozzle_diameter":"0.400000","plate_index":"1","print_time":"33m","print_time_seconds":1999,"used_extruders":"0"}],"print_objects":[{"identify_id":4022,"name":"D128B7DB3B17D597A3333AF582665470.OBJ_ID_0_COPY_0","skipped":false}],"show_filament_weight":"4g","show_print_time":"33m","thumbnails":[{"data_size":68773,"height":1,"width":-1}]}',  # noqa: E501
]

# What the slicer wrote into each of those files, as QIDI Studio writes a .gcode.3mf: plate metadata and objects in
# slice_info.config, bed type and nozzle in each plate's JSON, and a plate PNG.
SLICED = {
    "Campfire lamp.gcode.3mf": [
        {"prediction": 10487, "weight": "76.95", "bed": "cool_plate", "png": 55874,
         "filaments": [(1, "PLA", "#804040")], "objects": [(122, "Tealight_camp_fire_layyyyyyymp.stl_1_id_0_copy_0")]},
        {"prediction": 1286, "weight": "3.41", "bed": "cool_plate", "png": 7666,
         "filaments": [(1, "PLA", "#804040")], "objects": [(166, "Tealight_camp_fire_lamccapp.stl_id_0_copy_0")]},
        {"prediction": 20342, "weight": "82.07", "bed": "cool_plate", "png": 61542,
         "filaments": [(2, "PLA", "#FF0000")], "objects": [(144, "Tealight_camp_fire_layyyyyyymp.stl_2_id_0_copy_0")]},
    ],
    "Foldable_carrot.gcode.3mf": [
        {"prediction": 5395, "weight": "26.5", "bed": "supertack_plate", "png": 39702,
         "filaments": [(1, "PLA", "#FF8000"), (2, "PLA", "#00FF00")],
         "objects": [(428, "marchewka_v8.step_id_0_copy_0")]},
    ],
    "Little+Stitch.gcode.3mf": [
        {"prediction": 1999, "weight": "4.98", "bed": "cool_plate", "png": 68773,
         "filaments": [(1, "PLA", "#898F9B")], "objects": [(4022, "d128b7db3b17d597a3333af582665470.obj_id_0_copy_0")]},
    ],
}


def write_3mf(path, plates):
    config = ['<?xml version="1.0" encoding="UTF-8"?>', "<config>",
              '  <header><header_item key="X-QDT-Client-Type" value="slicer"/></header>']
    with zipfile.ZipFile(path, "w") as archive:
        for index, plate in enumerate(plates, 1):
            config += ["  <plate>", f'    <metadata key="index" value="{index}"/>',
                       '    <metadata key="nozzle_diameters" value="0.4"/>',
                       f'    <metadata key="prediction" value="{plate["prediction"]}"/>',
                       f'    <metadata key="weight" value="{plate["weight"]}"/>']
            config += [f'    <object identify_id="{ident}" name="{name}" skipped="false" />'
                       for ident, name in plate["objects"]]
            config += [f'    <filament id="{ident}" type="{kind}" color="{color}" used_g="1" />'
                       for ident, kind, color in plate["filaments"]]
            config += ['    <warning msg="bed_temperature_too_high_than_filament" level="3" error_code ="1000C001"  />',
                       "  </plate>"]
            archive.writestr(f"Metadata/plate_{index}.json", json.dumps(
                {"bed_type": plate["bed"], "filament_ids": [ident - 1 for ident, _, _ in plate["filaments"]],
                 "nozzle_diameter": 0.4000000059604645, "version": 2}))
            archive.writestr(f"Metadata/plate_{index}.png", b"\x89PNG" + b"\0" * (plate["png"] - 4))
            archive.writestr(f"Metadata/plate_no_light_{index}.png", b"\x89PNG")
            archive.writestr(f"Metadata/plate_{index}.gcode", "G28\n")
        archive.writestr("Metadata/slice_info.config", "\n".join(config + ["</config>"]))


ORCA_GCODE = """; HEADER_BLOCK_START
; generated by OrcaSlicer 2.3.0
; total layer number: 312
; total filament weight [g] : 152.30
; HEADER_BLOCK_END
G28
G1 X10 Y10
; filament used [g] = 152.30
; estimated printing time (normal mode) = 8h 44m 3s
; CONFIG_BLOCK_START
; filament_colour = #00C1AE;#F4E2C1
; filament_type = ASA;ASA
; CONFIG_BLOCK_END
"""


class Files(AgentCase):
    def setUp(self) -> None:
        super().setUp()
        self.gcodes = self.printer.path(f"{PRINTER_DATA}/gcodes")
        self.cache = self.printer.path(f"{PRINTER_DATA}/.cache")
        self.root = str(self.printer.path(PRINTER_DATA))

    def sliced(self) -> None:
        for name, plates in SLICED.items():
            write_3mf(self.gcodes / name, plates)
        shutil.copy(self.gcodes / "Little+Stitch.gcode.3mf", self.cache / "Little+Stitch.gcode.3mf")
        (self.gcodes / "Orca Head.gcode").write_text(ORCA_GCODE, encoding="utf-8")
        (self.gcodes / "project.3mf").write_bytes(b"not listed")
        (self.gcodes / "notes.txt").write_text("not listed", encoding="utf-8")

    def answered(self, method: str) -> tuple[object, bytes]:
        """The result, and its bytes as the agent sent them."""
        answer, raw = self.request(method)
        prefix = b'{"jsonrpc":"2.0","id":%d,"result":' % answer["id"]
        self.assertTrue(raw.startswith(prefix) and raw.endswith(b"}"), raw[:200])
        return answer["result"], raw[len(prefix):-1]

    def test_the_file_list_is_the_apps_with_the_print_copy_listed_twice(self) -> None:
        self.sliced()
        self.start()
        files, raw = self.answered("qidiclient.files.list")

        captured = [json.loads(entry.replace("/home/qidi/printer_data/", f"{self.root}/")) for entry in CAPTURED]
        self.assertEqual([entry for entry in files if entry["extension"] == ".3mf"], captured)
        self.assertEqual([entry["filename"] for entry in files], [
            "Little+Stitch.gcode.3mf", "Campfire lamp.gcode.3mf", "Foldable_carrot.gcode.3mf",
            "Little+Stitch.gcode.3mf", "Orca Head.gcode"])
        self.assertEqual(raw, compact(files))
        self.assertTrue(raw.startswith(compact(captured[:1])[:-1]))
        self.assertEqual(self.answered("api.qidiclient.files.list")[1], raw)

    def test_plain_gcode_lists_one_plate_with_the_slicers_comments(self) -> None:
        self.sliced()
        self.start()
        files, _ = self.answered("qidiclient.files.list")
        entry = next(entry for entry in files if entry["extension"] == ".gcode")

        self.assertEqual(compact(entry), compact({
            "extension": ".gcode", "filename": "Orca Head.gcode", "filepath": f"{self.gcodes}/Orca Head.gcode",
            "plate_count": "1",
            "plates": [{"bed_type": "", "filament_colour": "#00C1AE;#F4E2C1", "filament_type": "ASA;ASA",
                        "filament_weight": "", "nozzle_diameter": "", "plate_index": "1", "print_time": "8h44m",
                        "print_time_seconds": 8 * 3600 + 44 * 60 + 3, "used_extruders": ""}],
            "print_objects": [], "show_filament_weight": "", "show_print_time": " 8h 44m", "thumbnails": []}))

    def test_stats_count_plate_one_of_every_listed_file(self) -> None:
        self.sliced()
        self.start()
        stats, raw = self.answered("qidiclient.files.stats")

        self.assertEqual(raw, compact({
            "file_types": {".3mf": 4, ".gcode": 1},
            "root_path": str(self.gcodes),
            "total_filament_weight_grams": 4.0 + 76 + 26 + 4 + 0,
            "total_files": 5,
            "total_plates": 1 + 3 + 1 + 1 + 1,
            "total_print_time_seconds": 1999.0 + 10487 + 5395 + 1999 + 31443,
        }))
        self.assertEqual(self.answered("api.qidiclient.files.stats")[1], raw)

    def test_an_empty_printer_lists_nothing(self) -> None:
        self.start()
        self.assertEqual(self.answered("qidiclient.files.list")[1], b"[]")
        self.assertEqual(self.answered("qidiclient.files.stats")[1], compact({
            "file_types": {}, "root_path": str(self.gcodes), "total_filament_weight_grams": 0.0, "total_files": 0,
            "total_plates": 0, "total_print_time_seconds": 0.0}))

    def test_a_file_is_read_again_only_when_its_time_or_size_changes(self) -> None:
        self.sliced()
        self.start()
        before, _ = self.answered("qidiclient.files.list")
        path = self.gcodes / "Foldable_carrot.gcode.3mf"
        stat = os.stat(path)
        path.write_bytes(b"\0" * stat.st_size)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        self.assertEqual(self.answered("qidiclient.files.list")[0], before)

        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        after = next(entry for entry in self.answered("qidiclient.files.list")[0] if entry["filepath"] == str(path))
        self.assertEqual((after["plate_count"], after["plates"], after["show_print_time"]), ("0", [], ""))

        path.unlink()
        self.assertNotIn(str(path), [entry["filepath"] for entry in self.answered("qidiclient.files.list")[0]])

    def test_the_filament_list_is_the_apps(self) -> None:
        # sha256 of QIDI's app's reply captured on the Max 4 (01.01.07.01), identical on the Plus 5 and Smart 5, dumped
        # compact; the cfg is QIDI's stock officiall_filas_list.cfg.
        shutil.copy(STOCK_FILAMENTS, self.printer.path(f"{PRINTER_DATA}/config/officiall_filas_list.cfg"))
        self.start()
        reply, raw = self.answered("api.qidiclient.config.offical_filament_list")

        self.assertEqual(hashlib.sha256(raw).hexdigest(),
                         "1e1363679f763f2c84334bae9df550ed1828ae5173e4a39dc660fe1bd21acaca")
        self.assertEqual(self.answered("qidiclient.config.offical_filament_list")[1], raw)
        # The app's own color table, not the cfg's [colordict] (#898F9B there).
        self.assertEqual(reply["colordict"]["20"], "#898F8B")
        self.assertEqual((reply["filament"]["9"], reply["min_temp"]["9"]), ("", 0))

    def test_without_the_filament_cfg_the_list_is_empty_values(self) -> None:
        self.start()
        reply, _ = self.answered("qidiclient.config.offical_filament_list")
        self.assertEqual(list(reply), ["box_max_temp", "box_min_temp", "colordict", "filament", "max_temp", "min_temp",
                                       "type", "vendor_list"])
        self.assertEqual(set(reply["type"].values()), {""})
        self.assertEqual(set(reply["max_temp"].values()), {0})


for_each_implementation("qidi-agent", globals(), Files)
