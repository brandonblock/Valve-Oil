"""QIDI's own file manager answers the same with vo_moonraker_fixes' file reads as without them.

Moonraker listed a folder, built server.files.list, and scanned the gcodes folder as it started with five to seven
system calls and a check against every reserved path for each file, on its event loop. A large library stalled the
touchscreen, Fluidd, and Valve Oil UI for seconds. The fix may only change how fast the answers come, never what they
are, so each case runs QIDI's file_manager.py as shipped beside the same file with the fix, on the same folders.
"""
from __future__ import annotations

import asyncio
import collections
import copy
import enum
import errno
import hashlib
import importlib.util
import json
import logging
import os
import stat
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import moonraker_file_manager, moonraker_fixes
from installer.tests.helpers import FIXTURES_ROOT

FILE_MANAGER_MODULE = "moonraker.components.file_manager.file_manager"
# QIDI's file_manager.py byte for byte: LF on Max 4 01.01.06.03 and 01.01.06.04, CRLF on every later firmware.
QIDI_FILES = (FIXTURES_ROOT / "source-patches/01.01.06.04/file_manager.py",
              FIXTURES_ROOT / "source-patches/01.01.07.02/file_manager.py")


def load_payload():
    spec = importlib.util.spec_from_file_location("vo_moonraker_fixes_under_test", moonraker_fixes.MODULE_PAYLOAD)
    module = importlib.util.module_from_spec(spec)
    before = list(sys.meta_path)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.meta_path[:] = before  # the payload registers its import hooks when imported
    return module


class ServerError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.status_code = status_code


class RequestType(enum.Flag):
    GET = enum.auto()
    POST = enum.auto()
    DELETE = enum.auto()


class FakeINotify:
    """The kernel's inotify as QIDI's scan meets it: a watch follows links, needs a readable folder, and a folder
    already watched answers with its existing watch."""

    def __init__(self, nonblocking=False):
        self.watches = {}

    def fileno(self):
        return -1

    def add_watch(self, path, mask):
        st = os.stat(path)
        if not stat.S_ISDIR(st.st_mode):
            raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), path)
        if not os.access(path, os.R_OK):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
        return self.watches.setdefault((st.st_dev, st.st_ino), len(self.watches) + 1)

    def rm_watch(self, wd):
        pass


def moonraker_stubs():
    """What QIDI's file_manager.py imports from Moonraker and inotify_simple."""
    modules = {}

    def module(name, **attrs):
        modules[name] = types.ModuleType(name)
        modules[name].__dict__.update(attrs)
        return modules[name]
    for name in ("moonraker", "moonraker.components", "moonraker.components.file_manager"):
        module(name, __path__=[])
    module("moonraker.utils", __path__=[], source_info=module("moonraker.utils.source_info"),
           json_wrapper=module("moonraker.utils.json_wrapper"))
    module("moonraker.common", RequestType=RequestType, TransportType=RequestType)
    flags = types.SimpleNamespace(**{name: 1 << bit for bit, name in enumerate(
        ("CREATE", "DELETE", "MODIFY", "MOVED_TO", "MOVED_FROM", "ONLYDIR", "CLOSE_WRITE"))})
    module("inotify_simple", INotify=FakeINotify, flags=flags)
    return modules


def load_file_manager(path, fixes=None):
    """QIDI's file_manager.py from path, with fixes' file reads applied when given."""
    stubs = moonraker_stubs()
    saved = {name: sys.modules.get(name) for name in stubs}
    sys.modules.update(stubs)
    try:
        spec = importlib.util.spec_from_file_location(FILE_MANAGER_MODULE, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous
    if fixes is not None:
        fixes.apply_file_manager(module)
    return module


class Server:
    error = ServerError

    def __init__(self):
        self.warnings = []

    def add_warning(self, msg, log=True, exc_info=None):
        self.warnings.append(msg)

    def is_running(self):
        return True

    def is_verbose_enabled(self):
        return False


class Loop:
    def run_in_thread(self, callback, *args):
        return asyncio.get_running_loop().run_in_executor(None, callback, *args)


class Metadata:
    """QIDI's metadata store: a cache it answers from, and the parse requests the scan makes."""

    def __init__(self, stored):
        self.metadata = stored
        self.parsed = []

    def get(self, key, default=None):
        return copy.deepcopy(self.metadata.get(key, default))

    def _parse(self, kind, fname, path_info):
        self.parsed.append((kind, fname, dict(path_info)))
        event = asyncio.Event()
        event.set()
        return event

    def parse_metadata(self, fname, path_info):
        return self._parse("gcode", fname, path_info)

    def parse_3mf_thumbnail(self, fname, path_info):
        return self._parse("3mf", fname, path_info)


DiskUsage = collections.namedtuple("DiskUsage", "total used free")


def disk_usage(path):
    """A fixed answer per folder, as the disk's free space moves between two listings."""
    os.stat(path)
    return DiskUsage(1000, len(str(path)), 1000 - len(str(path)))


class Request:
    def __init__(self, request_type=RequestType.GET, **args):
        self.request_type = request_type
        self.args = args

    def get_request_type(self):
        return self.request_type

    def get_str(self, key, default=None):
        return self.args.get(key, default)

    def get_boolean(self, key, default=None):
        return self.args.get(key, default)


class Tree:
    """A printer_data folder with what a G-code library meets: a large nested library, links of every kind
    (to files, to folders, broken, and looping), reserved paths inside and above the roots, .git folders, folders that
    can't be read or entered, a FIFO, and a USB-style folder linked in."""

    def __init__(self, base, files_per_folder=20, folders=10):
        self.data = Path(base) / "printer_data"
        self.gcodes = self.data / "gcodes"
        data, gcodes = self.data, self.gcodes

        def write(path, text="G28\n"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        for name in ("a.gcode", "B.gcode", "c.txt", "part.3mf", "x.ufp", "z.nc", ".hidden.gcode", "Mixed.GCODE",
                     "plate.gcode.3mf", "note.g", "old.gco"):
            write(gcodes / name)
        write(gcodes / "empty.gcode", "")
        for folder in range(folders):
            for index in range(files_per_folder):
                write(gcodes / f"library/set{folder % 3}/f{folder}/part{index}.gcode", f"; {folder} {index}\n")
        deep = gcodes / "deep"
        for level in range(12):
            deep = deep / f"level{level}"
        write(deep / "bottom.gcode")
        write(gcodes / ".git/config", "[core]\n")
        write(gcodes / ".git/inside.gcode")
        write(gcodes / "project/.git/HEAD.gcode")
        write(gcodes / "project/model.gcode")
        write(gcodes / "res_child/r.gcode")
        write(gcodes / "res_hidden/h.gcode")
        write(gcodes / "res_file.gcode")
        write(gcodes / "dup/d.gcode")
        write(gcodes / "noread/n.gcode")
        write(gcodes / "noenter/e.gcode")
        write(gcodes / "noenter/sub/s.gcode")
        write(data / "usb/u1.gcode")
        write(data / "usb/EFI/boot.efi")
        write(data / "usb/Folder/u2.gcode")
        write(data / "outside/o.gcode")
        write(data / "secret/s.gcode")
        write(data / "readable_res/r.gcode")
        write(data / "database/moonraker-sql.db", "")
        write(data / "config/printer.cfg", "[printer]\n")
        write(data / "config/sub/macros.cfg", "[gcode_macro X]\n")
        write(data / "logs/moonraker.log", "log\n")
        links = gcodes / "links"
        links.mkdir()
        for name, target in (("file_link.gcode", "../a.gcode"), ("dir_link", "../deep"), ("broken.gcode", "nowhere"),
                             ("broken_dir", "nowhere_dir"), ("loop_up", ".."), ("self", "."),
                             ("ping.gcode", "pong.gcode"), ("pong.gcode", "ping.gcode"),
                             ("outside", "../../outside"), ("into_secret", "../../secret"),
                             ("into_readable_res", "../../readable_res"),
                             ("secret_file.gcode", "../../secret/s.gcode"), ("git_file.gcode", "../.git/inside.gcode"),
                             ("into_res_hidden", "../res_hidden"), ("to_data", "../.."),
                             ("noread_link", "../noread"), ("absolute.gcode", str(gcodes / "B.gcode"))):
            (links / name).symlink_to(target)
        (gcodes / "USB").symlink_to("../usb")
        if hasattr(os, "mkfifo"):
            os.mkfifo(gcodes / "fifo.gcode")
        case_sensitive = not (gcodes / "A.GCODE").exists()
        if case_sensitive:
            # Names equal but for case sort by the order the walk found them.
            write(gcodes / "Case/x.gcode")
            write(gcodes / "case/x.gcode")
            write(gcodes / "case/X.gcode")
        os.chmod(gcodes / "noread", 0)
        os.chmod(gcodes / "noenter", 0o644)

    def reserved(self, config):
        data, gcodes = self.data, self.gcodes
        reserved = [("database", data / "database", False), ("secret", data / "secret", False),
                    ("readable_res", data / "readable_res", True), ("res_child", gcodes / "res_child", True),
                    ("res_hidden", gcodes / "res_hidden", False), ("res_file", gcodes / "res_file.gcode", False),
                    ("dup_b", gcodes / "dup", False), ("dup_a", gcodes / "dup", True),
                    ("missing", gcodes / "not_there", False)]
        if config == "data_reserved":
            # A reserved path above the roots leaves everything read-only.
            reserved.append(("data", data, True))
        return reserved

    def full_access(self, config):
        return {"config"} if config == "gcodes_read_only" else {"gcodes", "config"}

    def cleanup(self):
        for path in (self.gcodes / "noread", self.gcodes / "noenter"):
            if path.exists():
                os.chmod(path, 0o755)

    def folders(self):
        """Every folder to list: each real one, each reached through a link, and some that can't be listed."""
        found = [str(self.data)]
        for parent, dirs, _ in os.walk(self.data):
            found += [os.path.join(parent, name) for name in dirs]
        links = self.gcodes / "links"
        found += [str(links / name) for name in ("dir_link", "loop_up", "self", "outside", "into_secret",
                                                  "into_readable_res", "into_res_hidden", "to_data", "noread_link",
                                                  "broken_dir", "file_link.gcode")]
        found += [str(self.gcodes / "USB"), str(self.gcodes / "USB/Folder"), str(self.gcodes / "missing")]
        return found


def manager(module, tree, config, metadata=None):
    fm = object.__new__(module.FileManager)
    fm.server = Server()
    fm.file_paths = {"gcodes": str(tree.gcodes), "config": str(tree.data / "config"),
                     "logs": str(tree.data / "logs")}
    fm.reserved_paths = {}
    for name, path, can_read in tree.reserved(config):
        fm.add_reserved_path(name, str(path), can_read)
    fm.full_access_roots = tree.full_access(config)
    fm.event_loop = Loop()
    fm.gcode_metadata = Metadata(metadata or {})
    return fm


def observer(module, fm):
    obs = object.__new__(module.InotifyObserver)
    obs.server = fm.server
    obs.file_manager = fm
    obs.gcode_metadata = fm.gcode_metadata
    obs.event_loop = fm.event_loop
    obs.enable_warn = True
    obs.inotify = FakeINotify()
    obs.watched_nodes = {}
    obs.watched_roots = {}
    return obs


def outcome(call, *args):
    """What a call answers, JSON with its key order kept, or the error it raises."""
    try:
        result = call(*args)
        if asyncio.iscoroutine(result):
            result = asyncio.run(result)
    except Exception as error:
        return ("error", type(error).__name__, str(error), getattr(error, "status_code", None))
    return ("answer", json.dumps(result))


def scan(module, fm, root):
    """The scan Moonraker runs as it starts, twice, on its event loop."""
    obs = observer(module, fm)
    node = module.InotifyRootNode(obs, root, fm.file_paths[root])

    async def events():
        return [event.is_set() for event in node.scan_node()]
    first = outcome(events)
    again = outcome(events)
    watched = [(wd, node.get_path()) for wd, node in obs.watched_nodes.items()]
    return first, again, watched, list(fm.server.warnings), fm.gcode_metadata.parsed


def answers(module, tree, config, metadata):
    """Everything the file manager answers about the tree."""
    result = {}
    for root in ("gcodes", "config", "logs", "nowhere"):
        for list_format in (False, True):
            fm = manager(module, tree, config)
            result[f"get_file_list {root} {list_format}"] = outcome(fm.get_file_list, root, list_format)
        fm = manager(module, tree, config)
        result[f"server.files.list {root}"] = outcome(fm._handle_filelist_request, Request(root=root))
    for folder in tree.folders():
        for root in ("gcodes", "config"):
            for extended in (False, True):
                fm = manager(module, tree, config, metadata)
                result[f"_list_directory {folder} {root} {extended}"] = outcome(fm._list_directory, folder, root,
                                                                                 extended)
    requests = ["gcodes", "gcodes/library/set1", "gcodes/links", "gcodes/links/dir_link", "gcodes/USB", "/gcodes/",
                "gcodes/res_child", "gcodes/res_hidden", "gcodes/.git", "gcodes/noread", "gcodes/noenter",
                "gcodes/missing", "gcodes/a.gcode", "gcodes/../config", "gcodes/../../..", "config", "config/sub",
                "logs", "nowhere", ""]
    for path in requests:
        for extended in (False, True):
            fm = manager(module, tree, config, metadata)
            result[f"get_directory {path} {extended}"] = outcome(fm._handle_directory_request,
                                                                 Request(path=path, extended=extended))
    for root in ("gcodes", "config"):
        result[f"scan {root}"] = scan(module, manager(module, tree, config, metadata), root)
    return result


class FileReadTests(unittest.TestCase):
    def setUp(self):
        self.fixes = load_payload()
        patcher = mock.patch("shutil.disk_usage", disk_usage)
        patcher.start()
        self.addCleanup(patcher.stop)
        # QIDI's scan logs each watch the kernel refuses, as for the unreadable folders here.
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = directory.name

    def tree(self, **kwargs):
        tree = Tree(self.base, **kwargs)
        self.addCleanup(tree.cleanup)
        return tree

    def stock_and_fixed(self, path):
        stock = load_file_manager(path)
        fixed = load_file_manager(path, self.fixes)
        self.assertIsNot(fixed.FileManager.get_file_list, stock.FileManager.get_file_list)
        self.assertIn("_vo_file_reads", vars(fixed.FileManager._handle_directory_request))
        return stock, fixed

    def test_every_answer_is_qidis(self):
        tree = self.tree()
        # Metadata the store holds for some files, which an extended listing adds.
        metadata = {"a.gcode": {"size": 4, "modified": 1.5, "slicer": "OrcaSlicer", "thumbnails": [{"width": 32}]},
                    "library/set1/f1/part3.gcode": {"estimated_time": 61.0},
                    "USB/u1.gcode": {"layer_height": 0.2}, "links/file_link.gcode": {"filament_total": 9.5}}
        for path in QIDI_FILES:
            stock, fixed = self.stock_and_fixed(path)
            for config in ("default", "gcodes_read_only", "data_reserved"):
                with self.subTest(file=path.parent.name, config=config):
                    expected = answers(stock, tree, config, metadata)
                    actual = answers(fixed, tree, config, metadata)
                    self.assertEqual(expected.keys(), actual.keys())
                    for key in expected:
                        self.assertEqual(expected[key], actual[key], key)
                    # The cases reach what they are for.
                    files = json.loads(expected["get_file_list gcodes True"][1])
                    paths = [entry["path"] for entry in files]
                    self.assertGreater(len(paths), 200)
                    self.assertIn("USB/Folder/u2.gcode", paths)
                    self.assertIn("links/outside/o.gcode", paths)
                    permissions = {entry["permissions"] for entry in files}
                    self.assertEqual(permissions, {"", "r"} if config != "default" else {"", "r", "rw"})
                    self.assertEqual(expected["get_directory gcodes/noread False"][0], "error")
                    self.assertEqual(expected["scan gcodes"][0][0], "answer")
                    self.assertTrue(expected["scan gcodes"][4], "the scan asks for G-code metadata")
                    if config != "data_reserved":  # a reserved path above the library leaves its folders unscanned
                        self.assertTrue(expected["scan gcodes"][3], "a link back into the library warns")

    def test_the_scan_stops_at_a_link_loop_as_before(self):
        # QIDI's scan compares a stat result with (device, inode) pairs, so its own loop check never matched. The
        # kernel answers a second watch on a watched folder with the first, which QIDI's code turns into a "roots
        # overlap" warning and no node, so the scan stopped there. The fixed check stops the same scan at the same
        # place.
        tree = self.tree(files_per_folder=1, folders=1)
        for path in QIDI_FILES:
            stock, fixed = self.stock_and_fixed(path)
            expected = scan(stock, manager(stock, tree, "default"), "gcodes")
            actual = scan(fixed, manager(fixed, tree, "default"), "gcodes")
            self.assertEqual(expected, actual)
            watched = [watched_path for _, watched_path in actual[2]]
            self.assertFalse(any("loop_up/" in watched_path or "self/" in watched_path for watched_path in watched))
            self.assertTrue(any("roots overlap" in warning for warning in actual[3]))

    def test_a_folder_listing_leaves_the_event_loop_running(self):
        tree = self.tree(files_per_folder=1, folders=1)
        stock, fixed = self.stock_and_fixed(QIDI_FILES[1])
        fm = manager(fixed, tree, "default", {"a.gcode": {"slicer": "OrcaSlicer"}})
        ticked = threading.Event()
        reading = []
        folder = self.fixes._Reserved.folder

        def held_folder(reserved, path):
            reading.append(threading.current_thread() is threading.main_thread())
            # Ends only once the event loop has ticked meanwhile; a read on the event loop would never see it.
            self.assertTrue(ticked.wait(10), "the event loop stopped while the folder was read")
            return folder(reserved, path)
        self.fixes._Reserved.folder = held_folder
        self.addCleanup(setattr, self.fixes._Reserved, "folder", folder)

        async def run():
            listing = asyncio.ensure_future(fm._handle_directory_request(Request(path="gcodes", extended=True)))
            for _ in range(5):
                await asyncio.sleep(0)
            ticked.set()
            return await listing
        result = asyncio.run(run())
        self.assertEqual(reading, [False])
        self.assertEqual([f["slicer"] for f in result["files"] if f["filename"] == "a.gcode"], ["OrcaSlicer"])
        self.assertEqual(result, manager(stock, tree, "default", {"a.gcode": {"slicer": "OrcaSlicer"}})
                         ._list_directory(str(tree.gcodes), "gcodes", True))

    def test_server_files_list_walks_off_the_event_loop(self):
        tree = self.tree(files_per_folder=1, folders=1)
        _, fixed = self.stock_and_fixed(QIDI_FILES[1])
        fm = manager(fixed, tree, "default")
        threads = []
        walk = self.fixes._walk_entries

        def recorded_walk(top):
            threads.append(threading.current_thread() is threading.main_thread())
            return walk(top)
        self.fixes._walk_entries = recorded_walk
        self.addCleanup(setattr, self.fixes, "_walk_entries", walk)
        asyncio.run(fm._handle_filelist_request(Request(root="gcodes")))
        self.assertTrue(threads)
        self.assertFalse(any(threads))

    def test_other_directory_requests_reach_qidis_handler(self):
        _, fixed = self.stock_and_fixed(QIDI_FILES[1])
        handler = fixed.FileManager._handle_directory_request._vo_file_reads
        calls = []

        async def recorded(self, web_request):
            calls.append(web_request.request_type)
            return "QIDI's"
        fixed.FileManager._handle_directory_request = \
            self.fixes._file_reads(fixed)["directory_off_loop"](recorded, RequestType.GET)
        fm = object.__new__(fixed.FileManager)
        for request_type in (RequestType.POST, RequestType.DELETE):
            self.assertEqual(asyncio.run(fm._handle_directory_request(Request(request_type, path="gcodes/x"))),
                             "QIDI's")
        self.assertEqual(calls, [RequestType.POST, RequestType.DELETE])
        self.assertTrue(asyncio.iscoroutinefunction(handler))

    def test_it_applies_to_qidis_files_as_valve_oils_3mf_patch_leaves_them(self):
        for path in QIDI_FILES:
            original = path.read_bytes()
            self.assertIn(hashlib.sha256(original).hexdigest(), self.fixes.FILE_MANAGER_SHA256)
            patched = moonraker_file_manager.patch_file_manager(original.decode("utf-8")).encode("utf-8")
            self.assertIn(hashlib.sha256(patched).hexdigest(), self.fixes.FILE_MANAGER_SHA256)
            copy_path = Path(self.base) / f"patched-{path.parent.name}" / "file_manager.py"
            copy_path.parent.mkdir()
            copy_path.write_bytes(patched)
            self.stock_and_fixed(copy_path)

    def test_another_file_manager_is_left_as_it_is_and_patching_twice_wraps_once(self):
        changed = Path(self.base) / "changed" / "file_manager.py"
        changed.parent.mkdir()
        changed.write_bytes(QIDI_FILES[1].read_bytes() + b"\r\n")
        stock = load_file_manager(changed)
        logging.disable(logging.NOTSET)
        with self.assertLogs(level="INFO") as logs:
            module = load_file_manager(changed, self.fixes)
        self.assertEqual(vars(module.FileManager)["get_file_list"].__code__.co_filename, str(changed))
        self.assertEqual(vars(module.InotifyNode)["scan_node"].__code__.co_filename, str(changed))
        self.assertEqual(module.FileManager._handle_directory_request.__code__.co_filename, str(changed))
        self.assertTrue(any("file reads left as they are" in line for line in logs.output))
        self.assertIsNot(stock, module)
        fixed = load_file_manager(QIDI_FILES[1], self.fixes)
        handler = fixed.FileManager._handle_directory_request
        self.assertTrue(self.fixes.apply_file_manager(fixed))
        self.assertIs(fixed.FileManager._handle_directory_request, handler)


if __name__ == "__main__":
    unittest.main()
