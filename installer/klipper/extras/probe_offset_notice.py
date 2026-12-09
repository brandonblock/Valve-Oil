# Valve Oil probe Z offset reset notice.
#
# Once per printer, Valve Oil's installer puts a probe Z offset ([probe_air]
# z_offset) that differs from QIDI's stock value back to the stock value
# (installer/runtime/probe_offset_reset.py), which moves the nozzle on every
# print. It records what changed in ~/printer_data/.vo_probe_offset_reset.json.
# Until the operator acknowledges that, this module publishes it for Valve Oil
# UI, the VO screen, and Fluidd, which each show it in a dialog that only
# VO_PROBE_OFFSET_ACKNOWLEDGE closes, and vo_print_guard keeps prints from
# starting. VO_PROBE_OFFSET_ACKNOWLEDGE records the acknowledgement in the
# same file.
#
#   pending  true until the reset is acknowledged; false without a reset
#   from     the probe offset Klipper used before, in mm, or None
#   to       QIDI's stock value it was set to, in mm, or None
#   adjust   the change to the print Z offset that prints as before
#            (to - from), or None

import json
import logging
import os

NOTICE_FILE = ".vo_probe_offset_reset.json"
MAX_BYTES = 4096


class ProbeOffsetNotice:
    def __init__(self, config):
        self.printer = config.get_printer()
        config_file = self.printer.get_start_args()["config_file"]
        data = os.path.dirname(os.path.dirname(os.path.abspath(config_file)))
        self.path = os.path.join(data, NOTICE_FILE)
        self.record = self._read()
        self.printer.lookup_object("gcode").register_command(
            "VO_PROBE_OFFSET_ACKNOWLEDGE", self.cmd_ACKNOWLEDGE,
            desc="Acknowledges that Valve Oil reset the probe's Z offset to"
                 " QIDI's value, so prints can start")

    def _read(self):
        try:
            with open(self.path, "rb") as handle:
                record = json.loads(handle.read(MAX_BYTES).decode("utf-8"))
        except (OSError, ValueError):
            return {}
        return record if isinstance(record, dict) else {}

    def _number(self, name):
        value = self.record.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def pending(self):
        return bool(self.record.get("reset")) \
            and self.record.get("acknowledged") is not True

    def cmd_ACKNOWLEDGE(self, gcmd):
        if not self.pending():
            gcmd.respond_info("There is no probe Z offset reset to acknowledge.")
            return
        record = dict(self.record, acknowledged=True)
        temporary = self.path + ".tmp"
        try:
            with open(temporary, "w") as handle:
                handle.write(json.dumps(record, indent=2) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except OSError:
            logging.exception("vo_probe_offset_notice: can't write %s",
                              self.path)
            raise gcmd.error("Valve Oil couldn't record the acknowledgement."
                             " Check klippy.log.")
        self.record = record
        logging.info("vo_probe_offset_notice: reset acknowledged")
        gcmd.respond_info("Probe Z offset reset acknowledged. Set the Z offset"
                          " only with the print Z offset from now on.")

    def get_status(self, eventtime=None):
        old, stock = self._number("from"), self._number("to")
        adjust = None
        if old is not None and stock is not None:
            adjust = round(stock - old, 3)
        return {"pending": self.pending(), "from": old, "to": stock,
                "adjust": adjust}


def load_config(config):
    return ProbeOffsetNotice(config)
