# Valve Oil's accelerometer capture files and streaming recorder, shared by
# vo_shaketune and vo_phase_correction. Installed as vo_accel_capture.py.
#
# Klipper never holds a measurement's samples. Each batch the accelerometer
# delivers goes to the capture file as it arrives, written by a thread of its
# own, and the analysis runs in its own process (vo-services) on the finished
# file.
#
# The capture format is Shake&Tune's record format
# (rust/vo-services/src/shaketune/README.md): JSON records, each sample record
# followed by its samples as little-endian doubles (time, x, y, z).
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import array
import datetime
import itertools
import json
import logging
import math
import os
import queue
import shutil
import sys
import threading

# How long to wait after the last move for the accelerometer's batch that
# covers it; batches come every 0.5 s.
TAIL_SECONDS = 2.
# Records waiting for the disk, 2 s of an LIS2DW's batches. A disk slower
# than that holds Klipper's main loop until it catches up.
QUEUED_RECORDS = 4


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _encode(header, payload=b""):
    return json.dumps(header, separators=(",", ":")).encode() + b"\n" \
        + payload


def _sample_bytes(values):
    if sys.byteorder != "little":
        values = array.array("d", values)
        values.byteswap()
    return values


def _header(fmt, version, tool, params):
    created = datetime.datetime.now().astimezone().isoformat(
        timespec="seconds")
    return {"format": fmt, "version": version, "tool": tool,
            "created": created, "params": params}


# Every capture's records go to one thread, started with the first, so the
# disk never holds Klipper's main loop.
_records = queue.Queue(QUEUED_RECORDS)
_thread = None


def _write_records():
    while True:
        writer, record = _records.get()
        writer._write(record)


class _Writer:
    """A file written by the capture thread. A record is bytes, a sample
    record's header and samples, or None, which ends the file."""
    def __init__(self, path):
        global _thread
        self.file = open(path, "wb")
        self.error = None
        self.closed = False
        # Held until the writer reaches the file's end.
        self.flushed = threading.Lock()
        self.flushed.acquire()
        # The JSON before each sample record's samples, by measurement.
        self.sample_headers = {}
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_write_records,
                                       name="vo-accel-capture", daemon=True)
            _thread.start()
    def write(self, record):
        if self.error is None and not self.closed:
            _records.put((self, record))
    def samples(self, name, values):
        count = len(values) // 4
        if not count:
            return
        if len(values) != 4 * count:
            values = values[:4 * count]
        head = self.sample_headers.get(name)
        if head is None:
            head = self.sample_headers[name] = (
                '{"m":%s,"n":' % (json.dumps(name),)).encode()
        self.write((b"%s%d}\n" % (head, count), _sample_bytes(values)))
    def _write(self, record):
        if record is None:
            self.flushed.release()
            return
        if self.error is not None:
            return
        try:
            if isinstance(record, tuple):
                self.file.write(record[0])
                self.file.write(record[1])
            else:
                self.file.write(record)
        except Exception as e:
            self.error = e
    def close(self):
        """Waits for the file's records and closes it, and raises the first
        error writing them."""
        if self.closed:
            return
        _records.put((self, None))
        self.closed = True
        self.flushed.acquire()
        self.file.close()
        if self.error is not None:
            raise self.error
    def abandon(self):
        try:
            self.close()
        except Exception:
            pass


class Capture:
    """A capture file whose first record, with the parameters, is written
    when it is opened."""
    def __init__(self, path, tool, params, fmt, version):
        self.path = path
        self.writer = _Writer(path)
        self.finished = False
        self.writer.write(_encode(_header(fmt, version, tool, params)))
    def samples(self, name, values):
        self.writer.samples(name, values)
    def cruise(self, name, start, end):
        """A vibrations stroke's constant-speed window, in print time."""
        self.writer.write(_encode({"m": name, "cruise": [start, end]}))
    def rest(self, name, windows):
        """An axes map move's rest windows before and after it."""
        self.writer.write(_encode({"m": name,
                                   "rest": [list(w) for w in windows]}))
    def finish(self):
        self.writer.write(_encode({"end": True}))
        self.writer.close()
        self.finished = True
    def discard(self):
        self.writer.abandon()
        remove(self.path)


class SpooledCapture:
    """A capture file whose parameters are known only after its samples,
    such as the bytes a move sent. The samples are spooled to a hidden file
    beside it, and finish() writes the file with its parameters first."""
    def __init__(self, path, tool, fmt, version):
        self.path = path
        self.tool, self.fmt, self.version = tool, fmt, version
        folder, name = os.path.split(path)
        self.spool_path = os.path.join(folder, "." + name + ".spool")
        self.writer = _Writer(self.spool_path)
        self.finished = False
    def samples(self, name, values):
        self.writer.samples(name, values)
    def finish(self, params):
        try:
            self.writer.close()
            with open(self.path, "wb") as out:
                out.write(_encode(_header(self.fmt, self.version, self.tool,
                                          params)))
                with open(self.spool_path, "rb") as spool:
                    shutil.copyfileobj(spool, out)
                out.write(_encode({"end": True}))
        finally:
            remove(self.spool_path)
        self.finished = True
    def discard(self):
        self.writer.abandon()
        remove(self.spool_path)
        remove(self.path)


class Stream:
    """Records one accelerometer into a capture while it runs. Each
    measurement is a window of print time; samples outside every window are
    dropped. Each batch is written as it arrives, and no sample is kept."""
    def __init__(self, printer, chip, capture):
        self.printer = printer
        self.reactor = printer.get_reactor()
        self.toolhead = printer.lookup_object('toolhead')
        self.chip = chip
        self.capture = capture
        self.windows = []
        self.index = 0
        self.last_time = None
        self.done = False
        self.finishing = False
        self.counts = {}
        self.helper = self.timer = None
    def start(self):
        bulk = getattr(self.chip, 'batch_bulk', None)
        if bulk is not None and hasattr(bulk, 'add_client'):
            bulk.add_client(self._client)
        else:
            # An accelerometer without Klipper's bulk helper gets its own
            # client, drained to the file every 100 ms.
            self.helper = self.chip.start_internal_client()
            self.timer = self.reactor.register_timer(
                self._drain, self.reactor.monotonic() + .1)
    def begin(self, name):
        self.windows.append(
            [name, self.toolhead.get_last_move_time(), None])
        self.counts.setdefault(name, 0)
    def end(self):
        self.windows[-1][2] = self.toolhead.get_last_move_time()
    def _client(self, msg):
        if self.done:
            return False
        self._take(msg)
        return not self.done
    def _drain(self, eventtime):
        msgs, self.helper.msgs = self.helper.msgs, []
        for msg in msgs:
            if self.done:
                break
            self._take(msg)
        if self.done:
            # stop() unregisters the timer.
            self.helper.is_finished = True
            return self.reactor.NEVER
        return eventtime + .1
    def _take(self, msg):
        if not isinstance(msg, dict):
            return
        # Valve Oil's Klipper also gives an LIS2DW's batch as one array('d')
        # of time, x, y, z, and makes its 'data' only for a client that
        # reads it.
        samples = msg.get('samples')
        data = None if samples else msg.get('data')
        if not data and not samples:
            return
        windows = self.windows
        values = None
        if self.index < len(windows):
            if samples:
                values = samples
            elif len(data[0]) == 4:
                # Flattened in C.
                values = array.array(
                    "d", itertools.chain.from_iterable(data))
                if len(values) != 4 * len(data):
                    values = None
        if values is not None:
            # The whole batch inside the current window. A batch's samples
            # come in time order.
            window = windows[self.index]
            if values[0] >= window[1] \
                    and (window[2] is None or values[-4] <= window[2]):
                self.last_time = values[-4]
                self._write(window[0], values)
                self._check_done()
                return
        if not data:
            data = [samples[i:i + 4] for i in range(0, len(samples), 4)]
        values = array.array("d")
        name = None
        for sample in data:
            t = sample[0]
            self.last_time = t
            while (self.index < len(windows)
                   and windows[self.index][2] is not None
                   and t > windows[self.index][2]):
                if values:
                    self._write(name, values)
                    values = array.array("d")
                self.index += 1
            if self.index >= len(windows):
                continue
            window = windows[self.index]
            if t < window[1]:
                continue
            name = window[0]
            values.extend(sample[:4])
        if values:
            self._write(name, values)
        self._check_done()
    def _check_done(self):
        windows = self.windows
        # Done once a sample is past the last measurement's end, after the
        # last measurement has begun and ended.
        if self.finishing and self.last_time is not None \
                and self.last_time >= windows[-1][2]:
            self.done = True
    def _write(self, name, values):
        self.capture.samples(name, values)
        self.counts[name] += len(values) // 4
    def finish(self, gcmd):
        """After the last window's moves: wait for the batch that covers
        them, then stop the accelerometer."""
        if self.windows and self.windows[-1][2] is None:
            self.end()
        self.toolhead.wait_moves()
        self.finishing = bool(self.windows)
        deadline = self.reactor.monotonic() + TAIL_SECONDS
        while not self.done:
            now = self.reactor.monotonic()
            if now >= deadline:
                break
            self.reactor.pause(now + .05)
        self.stop()
        empty = [name for name, count in self.counts.items() if not count]
        if empty:
            raise gcmd.error(
                "The accelerometer '%s' measured no data for %s."
                % (getattr(self.chip, 'name', 'accelerometer'),
                   ", ".join(empty)))
    def stop(self):
        """Stop recording: the client unregisters on the next batch."""
        self.done = True
        if self.helper is not None:
            self.helper.is_finished = True
            if self.timer is not None:
                self.reactor.unregister_timer(self.timer)
                self.timer = None


class Limits:
    """The toolhead's limits and input shaping as a measurement found them,
    put back by restore() however the measurement ends. owner names the
    module in the log."""
    def __init__(self, printer, disable_shaping, owner):
        self.printer = printer
        self.owner = owner
        self.gcode = printer.lookup_object('gcode')
        toolhead = printer.lookup_object('toolhead')
        status = toolhead.get_status(printer.get_reactor().monotonic())
        self.saved = {key: status[key] for key in (
            'max_velocity', 'max_accel', 'minimum_cruise_ratio',
            'square_corner_velocity') if key in status}
        self.input_shaper = None
        if disable_shaping:
            self.input_shaper = printer.lookup_object('input_shaper', None)
            if self.input_shaper is not None:
                self.input_shaper.disable_shaping()
    def set(self, accel, scv=None):
        script = "SET_VELOCITY_LIMIT ACCEL=%.3f" % (accel,)
        if 'minimum_cruise_ratio' in self.saved:
            script += " MINIMUM_CRUISE_RATIO=0"
        if scv is not None:
            script += " SQUARE_CORNER_VELOCITY=%.3f" % (scv,)
        self.gcode.run_script_from_command(script)
    def restore(self):
        names = (("VELOCITY", 'max_velocity'), ("ACCEL", 'max_accel'),
                 ("MINIMUM_CRUISE_RATIO", 'minimum_cruise_ratio'),
                 ("SQUARE_CORNER_VELOCITY", 'square_corner_velocity'))
        # printer.cfg's limits can be infinite, which no command takes, so
        # those are set on the toolhead.
        infinite = {key: value for key, value in self.saved.items()
                    if math.isinf(value)}
        script = "SET_VELOCITY_LIMIT" + "".join(
            " %s=%.3f" % (param, self.saved[key])
            for param, key in names
            if key in self.saved and key not in infinite)
        try:
            if infinite:
                self.printer.lookup_object('toolhead').set_max_velocities(
                    infinite.get('max_velocity'), infinite.get('max_accel'),
                    infinite.get('square_corner_velocity'), None)
            self.gcode.run_script_from_command(script)
        except Exception:
            logging.exception("%s: restoring %s failed", self.owner, script)
        if self.input_shaper is not None:
            try:
                self.input_shaper.enable_shaping()
            except Exception:
                logging.exception("%s: re-enabling input shaping failed",
                                  self.owner)
