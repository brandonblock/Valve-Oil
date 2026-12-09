"""vo-status watches the printer's memory: when available memory runs low it writes the processes holding and gaining the
most to printer_data/logs/vo_memory.log, and later how it recovered, and the support bundle carries that log and a
snapshot of who holds the memory as it's made. These run the service against a temporary printer whose /proc is files
the test writes, at a twentieth of the service's own waits."""
from __future__ import annotations

import io
import os
import time
import zipfile

from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.status_printer import LOGS, StatusCase

LOG = f"{LOGS}/vo_memory.log"
MB = 1024


class Memory(StatusCase):
    def meminfo(self, available_mb: int, swap_used_mb: int = 0) -> None:
        # Replaced whole, as the kernel gives it, so the service never reads half of it.
        path = self.printer.write("/proc/meminfo.tmp", (
            f"MemTotal:  497584 kB\nMemFree:  {available_mb * MB // 8} kB\nMemAvailable:  {available_mb * MB} kB\n"
            f"SwapTotal:  241660 kB\nSwapFree:  {241660 - swap_used_mb * MB} kB\n"))
        os.replace(path, self.printer.path("/proc/meminfo"))

    def process(self, pid: int, name: str, rss_mb: int, command: str, swap_mb: int = 0) -> None:
        self.printer.write(f"/proc/{pid}/status",
                           f"Name:\t{name}\nState:\tS (sleeping)\nVmRSS:\t{rss_mb * MB} kB\nVmSwap:\t{swap_mb * MB} kB\n")
        self.printer.write(f"/proc/{pid}/cmdline", command.replace(" ", "\0") + "\0")

    def log(self) -> str:
        try:
            return self.printer.read(LOG)
        except FileNotFoundError:
            return ""

    def test_a_memory_hog_is_named_with_its_growth_and_the_recovery_is_logged(self) -> None:
        self.printer.path(LOGS).mkdir(parents=True)
        self.printer.write("/proc/2/status", "Name:\tkthreadd\nState:\tS (sleeping)\n")
        self.process(812, "python", 60, "/home/qidi/klippy-env/bin/python /home/qidi/klipper/klippy/klippy.py")
        self.process(900, "moonraker", 50, "/home/qidi/moonraker-env/bin/python moonraker.py")
        self.process(950, "python3", 1, "python3 -m octoeverywhere")
        self.meminfo(200)
        self.start()
        # Baselines are taken every 10 s (0.5 s here) while memory is fine, and nothing is logged.
        time.sleep(1.2)
        self.assertEqual(self.log(), "")
        # A process grows 140 MB, Moonraker goes to swap, and available memory falls to 40 MB.
        self.process(1234, "python3", 140, "python3 /dev/shm/hog.py")
        self.process(900, "moonraker", 20, "/home/qidi/moonraker-env/bin/python moonraker.py", swap_mb=30)
        self.meminfo(40, swap_used_mb=30)
        text = self.wait_until(lambda: "hog.py" in (text := self.log()) and text, "the snapshot")
        lines = text.splitlines()
        self.assertRegex(lines[0], r"^== \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ \(local \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d\)$")
        self.assertRegex(lines[1], r"^Available memory fell 160\.0 MB in [1-5] s, to 40\.0 MB\.$")
        self.assertEqual(lines[2], "Available 40.0 MB, free 5.0 MB. Swap 30.0 MB used and 206.0 MB free of 236.0 MB.")
        # The processes by name: two python3 processes, the hog among them.
        self.assertEqual(lines[3][:len("Programs holding the most memory")], "Programs holding the most memory")
        self.assertEqual([line.split() for line in lines[5:8]], [
            ["2", "(+1)", "141.0", "0.0", "+140.0", "python3"],
            ["1", "60.0", "0.0", "+0.0", "python"],
            ["1", "20.0", "30.0", "+0.0", "moonraker"],
        ])
        # Then each process.
        self.assertTrue(lines[8].startswith("Processes holding the most memory"), text)
        rows = [line.split(None, 5) for line in lines[10:13]]
        self.assertEqual(rows, [
            ["1234", "140.0", "0.0", "new", "python3", "python3 /dev/shm/hog.py"],
            ["812", "60.0", "0.0", "+0.0", "python", "/home/qidi/klippy-env/bin/python /home/qidi/klipper/klippy/klippy.py"],
            ["900", "20.0", "30.0", "+0.0", "moonraker", "/home/qidi/moonraker-env/bin/python moonraker.py"],
        ])
        # The support bundle has the log and a snapshot of now, which says memory is still low.
        status, _, data = self.call("GET", "/api/support-bundle")
        self.assertEqual(status, 200)
        archive = zipfile.ZipFile(io.BytesIO(data))
        self.assertIn("hog.py", archive.read("logs/vo_memory.log").decode())
        now = archive.read("memory-now.txt").decode()
        self.assertIn("When this support bundle was made. Memory has been low since ", now)
        self.assertIn("python3 /dev/shm/hog.py", now)
        # Once it's back up for 10 s, one line says how low it went and for how long.
        os.remove(self.printer.path("/proc/1234/status"))
        self.meminfo(220)
        text = self.wait_until(lambda: "recovered" in (text := self.log()) and text, "the recovery")
        self.assertRegex(text.splitlines()[-2], r"^Memory recovered to 220\.0 MB available\. It was low for \d+ s, at "
                                                r"its lowest 40\.0 MB at \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ, and swap use "
                                                r"peaked at 30\.0 MB\.$")
        self.assertEqual(text.count("== "), 2)

    def test_without_meminfo_nothing_is_written(self) -> None:
        self.printer.path(LOGS).mkdir(parents=True)
        self.start()
        _, _, data = self.call("GET", "/api/support-bundle")
        archive = zipfile.ZipFile(io.BytesIO(data))
        self.assertNotIn("logs/vo_memory.log", archive.namelist())
        self.assertIn("/proc/meminfo couldn't be read.", archive.read("memory-now.txt").decode())


for_each_implementation("status", globals(), Memory)
