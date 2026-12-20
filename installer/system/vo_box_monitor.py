# vo:box-monitor
"""Valve Oil's Box monitor: writes box.cfg for the USB QIDI Boxes connected, and restarts Klipper for them when idle.
It also keeps MCU_ID.cfg naming the mainboard and removes SAVE_CONFIG's printer-*.cfg backups, as QIDI's app did at
its start and when the mainboard connected, as Valve Oil's patch has taken those duties from the app.

Installed by Valve Oil as /usr/local/lib/vo_box_monitor.py and run by vo-box-monitor.service, which a udev rule
starts when a USB Box connects or disconnects, and which also runs once at boot. Valve Oil's patch of QIDI's touchscreen
app stops the app from writing box.cfg (installer/runtime/qidiclient_firmware_popup.py).

Once the Boxes found have stayed the same for SETTLE_SECONDS, which outlasts a Box board reset, the monitor writes
box.cfg in the layout QIDI's app writes, only when the file would change, and restarts Klipper only while no print runs
or is paused and no heater has a target. Each Box keeps its number from a record in printer_data, seeded from box.cfg,
so moving a Box to another USB port doesn't renumber the Boxes. It waits while an installer run holds its lock, a QIDI
firmware update runs, or a board operation awaits its rescue, and while the printer is busy it says so in a status file
Klipper's printer warnings read.

A Box whose firmware lacks a command box.cfg has Klipper configure on it stops Klipper at its start, and with it every
other Box and the printer. box.cfg lists only Boxes whose USB product names firmware Klipper can use in the printer's
layout (CAN_USE). The monitor leaves any other Box out, numbered after the Boxes box.cfg lists, and names it in the
same status file, so Klipper starts with the other Boxes and its printer warnings say which Box was left out and why.
box-firmware.sh reads and flashes a Box left out as it does any other (installer/runtime/box_firmware.py).

The installer's firmware update loads this file to write box.cfg after QIDI's package resets it (box_config.py).
"""
import fcntl
import json
import os
import sys
import time
import urllib.error
import urllib.request

PRINTER_DATA = "/home/qidi/printer_data"
SERIAL_BY_ID = "/dev/serial/by-id"
MOONRAKER = "http://127.0.0.1:7125"
BOX_CFG = "config/box.cfg"
# Box serial (its /dev/serial/by-id path) to number, from 1. box.cfg lists the first MAX_BOXES connected. A Box is
# told by the USB serial number in that path (usb_serial).
RECORD = ".vo_box_numbers.json"
# A Box change waiting for the printer to be idle, for Klipper's printer warnings.
STATE = ".vo_box_monitor.json"
# box.cfg as it was before the monitor last wrote it.
PREVIOUS = ".vo_box_cfg.previous"
INSTALLER_LOCK = ".vo_installer.lock"
# A firmware update, or a board operation that has to be rescued, owns the boards until it ends.
WAIT_FOR = (".vo_firmware_update_pending.json", ".vo_recovery_required",
            ".vo_thr_firmware_pending.json", ".vo_box_firmware_pending.json",
            ".vo_mainboard_firmware_pending.json")
SCHEMA = 1
MAX_BOXES = 5
# The USB products of the Box firmware Klipper can use, for each layout. Firmware without a command box.cfg configures
# stops Klipper at its start. In the other printers' layout QIDI's box_autofeed configures its auto-feed commands
# (mcb_config, mcb_*, set_limit_a) on every Box and buttons_irq irq_button_query on the last, which QIDI's 02.03.01.21
# added (openspec/observations/qidi-box/mcu-firmware.md). QIDI_BOX_V2_1.2.1 is QIDI's 02.03.01.21 and every Valve Oil
# build, and QIDI_BOX_V2_1.1.3 QIDI's 02.03.01.13, which has only the commands the Q2's layout configures.
CAN_USE = ("QIDI_BOX_V2_1.2.1",)
CAN_USE_Q2 = CAN_USE + ("QIDI_BOX_V2_1.1.3",)
SETTLE_SECONDS = 5.0
POLL_SECONDS = 0.5
WAIT_SECONDS = 10.0
# USB devices are still appearing this soon after boot.
BOOT_SECONDS = 30.0
NO_BOXES = "# No Box Config\n"
# QIDI's touchscreen app writes box.cfg from these, with {B} the Box's index from 0, {M} its number from 1, and
# {SLOTS} its four slots.
BOX_TEMPLATE = """\
[box_config box{B}]
runout_pin_0: mcu_box{M}:PA0
step_pin_0: mcu_box{M}:PC14
dir_pin_0: mcu_box{M}:PC13
enable_pin_0: !mcu_box{M}:PC15
white_pin_0: mcu_box{M}:PA1
red_pin_0: mcu_box{M}:PA2
runout_pin_1: mcu_box{M}:PB3
step_pin_1: mcu_box{M}:PB9
dir_pin_1: mcu_box{M}:PB8
enable_pin_1: !mcu_box{M}:PC0
white_pin_1: mcu_box{M}:PB4
red_pin_1: mcu_box{M}:PB5
runout_pin_2: mcu_box{M}:PA13
step_pin_2: mcu_box{M}:PC12
dir_pin_2: mcu_box{M}:PC11
enable_pin_2: !mcu_box{M}:PD2
white_pin_2: mcu_box{M}:PA14
red_pin_2: mcu_box{M}:PA15
runout_pin_3: mcu_box{M}:PA7
step_pin_3: mcu_box{M}:PC8
dir_pin_3: mcu_box{M}:PB2
enable_pin_3: !mcu_box{M}:PC10
white_pin_3: mcu_box{M}:PC4
red_pin_3: mcu_box{M}:PC5
microsteps: 16
rotation_distance: 13.6
step_pulse_duration:0.000000100
heater_pin_heater_generic: mcu_box{M}:PA3
sensor_type_heater_generic: AHT20_F
i2c_bus_heater_generic: i2c3
i2c_mcu_heater_generic: mcu_box{M}
i2c_address_heater_generic: 56
control_heater_generic: pid
pid_Kp_heater_generic: 63.418
pid_Ki_heater_generic: 1.342
pid_Kd_heater_generic: 749.125
min_temp_heater_generic: -100
max_temp_heater_generic: 100
target_max_temp_heater_generic: 90
max_error_verify_heater: 400
check_gain_time_verify_heater: 600
is_box_heater_verify_heater: True
sensor_type_temperature_sensor_0: NTC 100K MGB18-104F39050L32
sensor_pin_temperature_sensor_0: mcu_box{M}:PC1
min_temp_temperature_sensor_0: -100
max_temp_temperature_sensor_0: 130
sensor_type_temperature_sensor_1: NTC 100K MGB18-104F39050L32
sensor_pin_temperature_sensor_1: mcu_box{M}:PC2
min_temp_temperature_sensor_1: -100
max_temp_temperature_sensor_1: 130
pin_box_heater_fan_0: mcu_box{M}:PA4
heater_box_heater_fan_0: heater_box{M}
heater_temp_box_heater_fan_0: 35
stepper_box_heater_fan_0:
idle_timeout_box_heater_fan_0: 60
pin_box_heater_fan_1: mcu_box{M}:PA5
heater_box_heater_fan_1: heater_box{M}
heater_temp_box_heater_fan_1: 35
stepper_box_heater_fan_1:
idle_timeout_box_heater_fan_1: 60
pin_controller_fan: mcu_box{M}:PA6
heater_controller_fan: heater_box{M}
stepper_controller_fan: {SLOTS}
cs_pin_box_rfid_0: mcu_box{M}:PC6
cs_pin_box_rfid_1: mcu_box{M}:PC7

"""
EXTRAS_TEMPLATE = """\
[box_extras]
b_button_pin : ^mcu_box{N}:PB1
b_endstop_pin : mcu_box{N}:PA9
e_endstop_pin : mcu_box{N}:PA10

[box_autofeed]
limit_pin:^!mcu_box{N}:PB0
v_feed: 100
lmax: 120
dir: 0

"""
# The Q2's app writes the buffer's pin into [box_extras] and has no [box_autofeed].
Q2_EXTRAS_TEMPLATE = """\
[box_extras]
b_button_pin : ^mcu_box{N}:PB1
b_endstop_pin : mcu_box{N}:PA9
e_endstop_pin : mcu_box{N}:PA10

buffer_pin : ^mcu_box{N}:PB0
"""
MCU_TEMPLATE = "[mcu mcu_box{M}]\nserial: {SERIAL}\nrestart_method : command\n\n"
# QIDI's firmware manifest names the printer by its SOC file's prefix, and Valve Oil's install state by its firmware
# key's (soc_file_prefix and firmware_key_prefix in installer/package.yaml). QIDI's Offline Update empties the folder
# the manifest is in, and QIDI's firmware package deletes the config folder the state is in.
FIRMWARE_MANIFEST = "/home/qidi/update/firmware_manifest.json"
# The Q2C, a Q2 without the chamber heater, runs the Q2's app and Box layout.
Q2_SOC_FILE_PREFIXES = ("QD_Q2_SOC_", "QD_Q2C_SOC_")
OTHER_SOC_FILE_PREFIXES = ("QD_MAX4_SOC_", "QD_PLUS5_SOC_", "S5_SOC_")
Q2_FIRMWARE_KEY_PREFIXES = ("q2-", "q2c-")
# The install state's copy decides whether there is one, and holds the state or names its record
# (installer/runtime/state_file.py).
STATE_COPY = "config/vo_state.yaml"
STATE_RECORD = "config/vo_state.json"


def log(message):
    sys.stderr.write(message + "\n")
    sys.stderr.flush()


def _load(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def installed_firmware(printer_data):
    """The firmware key Valve Oil's install state records, or None when there is no state it can read."""
    state = _load(os.path.join(printer_data, STATE_COPY))
    if isinstance(state, dict) and "runtime" not in state:
        state = _load(os.path.join(printer_data, STATE_RECORD))
    runtime = state.get("runtime") if isinstance(state, dict) else None
    firmware = runtime.get("firmware") if isinstance(runtime, dict) else None
    return firmware if isinstance(firmware, str) and firmware else None


FRAMEBUFFER = "/dev/fb0"
FBIOGET_VSCREENINFO = 0x4600
Q2_SCREEN_SIZE = (480, 272)


def screen_size(device=None):
    """The touchscreen's visible (width, height), or None when its framebuffer can't be read."""
    try:
        with open(device or FRAMEBUFFER, "rb") as handle:
            info = fcntl.ioctl(handle.fileno(), FBIOGET_VSCREENINFO, bytes(160))
    except OSError:
        return None
    return (int.from_bytes(info[0:4], sys.byteorder), int.from_bytes(info[4:8], sys.byteorder))


def extras_template(printer_data, manifest=FIRMWARE_MANIFEST):
    """The [box_extras] block this printer's touchscreen app writes, the Q2's or the other printers', as QIDI's firmware
    manifest names the printer, else as Valve Oil's install state does, else the Q2's only on the Q2's touchscreen
    size."""
    manifest = _load(manifest)
    try:
        soc_file = manifest["SOC"]["file"]
    except (KeyError, TypeError):
        soc_file = None
    if isinstance(soc_file, str) and soc_file.startswith(Q2_SOC_FILE_PREFIXES):
        return Q2_EXTRAS_TEMPLATE
    if isinstance(soc_file, str) and soc_file.startswith(OTHER_SOC_FILE_PREFIXES):
        return EXTRAS_TEMPLATE
    firmware = installed_firmware(printer_data)
    if firmware is None:
        return Q2_EXTRAS_TEMPLATE if screen_size() == Q2_SCREEN_SIZE else EXTRAS_TEMPLATE
    return Q2_EXTRAS_TEMPLATE if firmware.startswith(Q2_FIRMWARE_KEY_PREFIXES) else EXTRAS_TEMPLATE


def generate(serials, extras=EXTRAS_TEMPLATE):
    """box.cfg for the Boxes in order, each a /dev/serial/by-id path, as QIDI's touchscreen app writes it."""
    serials = list(serials)[:MAX_BOXES]
    if not serials:
        return NO_BOXES
    text = "".join(BOX_TEMPLATE.replace("{B}", str(index)).replace("{M}", str(index + 1)).replace(
        "{SLOTS}", ", ".join("slot%d" % (4 * index + slot) for slot in range(4))) for index in range(len(serials)))
    text += extras.replace("{N}", str(len(serials)))
    return text + "".join(MCU_TEMPLATE.replace("{M}", str(number)).replace("{SERIAL}", serial)
                          for number, serial in enumerate(serials, 1))


def parse(text, extras=EXTRAS_TEMPLATE):
    """The Boxes, in order, of a box.cfg in QIDI's layout, or None for a file in another layout, which is left alone.
    A file of comments only, such as the one QIDI's firmware package installs, lists no Box."""
    if all(not line.strip() or line.lstrip().startswith("#") for line in text.splitlines()):
        return []
    serials, number = [], None
    for line in text.splitlines():
        if line.startswith("[mcu mcu_box") and line.endswith("]"):
            number = line[len("[mcu mcu_box"):-1]
        elif number is not None and line.startswith("serial: "):
            if number != str(len(serials) + 1):
                return None
            serials.append(line[len("serial: "):])
            number = None
    return serials if serials and generate(serials, extras) == text else None


def listed(text):
    """Each Box's number in a box.cfg of any layout QIDI's touchscreen apps have written: [mcu mcu_box<N>] sections
    with their serial."""
    numbers, number = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            name = line[1:-1].strip() if line.endswith("]") else ""
            digits = name[len("mcu mcu_box"):] if name.startswith("mcu mcu_box") else ""
            number = int(digits) if digits.isdigit() and int(digits) >= 1 else None
        elif number is not None and line.replace(" ", "").startswith("serial:"):
            serial = line.split(":", 1)[1].strip()
            if serial and serial not in numbers and number not in numbers.values():
                numbers[serial] = number
            number = None
    return numbers


def is_box(name):
    """Whether a /dev/serial/by-id name is a USB QIDI Box, as the touchscreen app tells: a Klipper device whose USB
    model starts with the Box board's number or names a QIDI Box."""
    prefix = "usb-Klipper_"
    return name.startswith(prefix) and (name[len(prefix):].startswith("02.03") or "QIDI_BOX_V" in name)


def usb_product(path):
    """The USB product in a /dev/serial/by-id name, usb-Klipper_<product>_<serial>-if<N>, or None."""
    name = os.path.basename(path)
    stem, separator, interface = name.rpartition("-if")
    prefix = "usb-Klipper_"
    if not separator or not interface.isdigit() or not stem.startswith(prefix):
        return None
    product = stem[len(prefix):].rpartition("_")[0]
    return product or None


def klipper_can_use(path, extras=EXTRAS_TEMPLATE):
    """Whether Klipper can start with this Box in box.cfg in the layout `extras` belongs to, as its USB product says."""
    return usb_product(path) in (CAN_USE_Q2 if extras is Q2_EXTRAS_TEMPLATE else CAN_USE)


def connected(by_id=SERIAL_BY_ID):
    try:
        names = os.listdir(by_id)
    except OSError:
        return []
    return sorted(os.path.join(by_id, name) for name in names if is_box(name))


def usb_serial(path):
    """The USB serial number in a /dev/serial/by-id name, usb-Klipper_<product>_<serial>-if<N>, or None. A Box's
    product name changes with its firmware (QIDI_BOX_V2_1.1.3 for QIDI's 02.03.01.13, QIDI_BOX_V2_1.2.1 for 02.03.01.21
    and the Valve Oil build); its serial number doesn't."""
    name = os.path.basename(path)
    stem, separator, interface = name.rpartition("-if")
    if not separator or not interface.isdigit() or "_" not in stem:
        return None
    serial = stem.rpartition("_")[2]
    return serial or None


def number_boxes(record, boxes):
    """The record with every connected Box numbered, and the connected Boxes in number order. A Box keeps its number,
    also under a new by-id name with the serial number of a recorded Box that isn't connected, as after a flash; a new
    one takes the lowest number no connected Box has, which a disconnected Box gives up."""
    numbers = dict(record)
    for box in sorted(box for box in boxes if box not in numbers):
        serial = usb_serial(box)
        earlier = next((other for other in sorted(numbers) if other not in boxes and serial is not None
                        and usb_serial(other) == serial), None)
        if earlier is not None:
            numbers[box] = numbers.pop(earlier)
    used = {numbers[box] for box in boxes if box in numbers}
    for box in sorted(box for box in boxes if box not in numbers):
        number = next(number for number in range(1, len(boxes) + 2) if number not in used)
        numbers = {other: taken for other, taken in numbers.items() if taken != number}
        numbers[box] = number
        used.add(number)
    return numbers, sorted(boxes, key=numbers.get)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and value.get("schema") == SCHEMA else None


def _write(path, text, mode=0o644):
    temporary = "%s.%d.tmp" % (path, os.getpid())
    with open(temporary, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, mode)
    os.replace(temporary, path)
    directory = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def _remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def read_text(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except FileNotFoundError:
        return ""


def load_record(printer_data):
    """The recorded Box numbers, or None when there is no valid record."""
    value = _read_json(os.path.join(printer_data, RECORD))
    boxes = value.get("boxes") if value else None
    if not isinstance(boxes, dict) or not all(
            isinstance(box, str) and isinstance(number, int) and number >= 1
            for box, number in boxes.items()) or len(set(boxes.values())) != len(boxes):
        return None
    return boxes


def save_record(printer_data, numbers):
    # Box serial numbers stay on the printer, readable by its own user only.
    _write(os.path.join(printer_data, RECORD), json.dumps({"schema": SCHEMA, "boxes": numbers}, sort_keys=True) + "\n",
           mode=0o600)


def seed(printer_data):
    """The Box record, taken from box.cfg when there is none yet, so the Boxes keep the numbers they have."""
    record = load_record(printer_data)
    if record is None:
        record = listed(read_text(os.path.join(printer_data, BOX_CFG)))
        save_record(printer_data, record)
    return record


def owned(text, extras=EXTRAS_TEMPLATE):
    """Whether box.cfg is in a layout Valve Oil writes, so the monitor keeps it. On a Q2, a file in the other printers'
    layout, as written while nothing told the printer, is written again in the Q2's."""
    return any(parse(text, layout) is not None for layout in (extras, EXTRAS_TEMPLATE))


def split(record, boxes, extras=EXTRAS_TEMPLATE):
    """(the record with every Box box.cfg lists numbered, those Boxes in number order, and (number, Box) for each Box
    left out because Klipper can't use its firmware, numbered after them). A Box left out takes no number in the
    record: it keeps a recorded one as a disconnected Box does, and a new one gets the lowest free number once Klipper
    can use it, the number it was told by while it was left out."""
    numbers, listed = number_boxes(record, [box for box in boxes if klipper_can_use(box, extras)])
    first = min(len(listed), MAX_BOXES) + 1
    left = sorted(box for box in boxes if not klipper_can_use(box, extras))
    return numbers, listed, [(first + index, box) for index, box in enumerate(left)]


def plan(printer_data, boxes, extras=EXTRAS_TEMPLATE):
    """(the record, box.cfg as it is, box.cfg for these Boxes, or None to leave a file in another layout, and the Boxes
    left out as split gives them; none for a file in another layout)."""
    record, listed, left = split(seed(printer_data), boxes, extras)
    current = read_text(os.path.join(printer_data, BOX_CFG))
    if not owned(current, extras):
        return record, current, None, []
    return record, current, generate(listed, extras), left


def write_config(printer_data, boxes, extras=EXTRAS_TEMPLATE):
    """Write box.cfg for these Boxes when it would change, and name the Boxes left out in the status file. Returns
    whether box.cfg was written."""
    record, current, wanted, left = plan(printer_data, boxes, extras)
    save_record(printer_data, record)
    publish(printer_data, left_out=left)
    if wanted is None or wanted == current:
        return False
    path = os.path.join(printer_data, BOX_CFG)
    if current:
        _write(os.path.join(printer_data, PREVIOUS), current, mode=0o600)
    _write(path, wanted)
    return True


MAINBOARD_NAMES = ("usb-Klipper_QIDI_MAIN_", "usb-Klipper_02.01", "usb-Klipper_stm32f407xx_")
MCU_ID_CFG = "config/MCU_ID.cfg"


def mainboard(by_id=SERIAL_BY_ID):
    """The mainboard's /dev/serial/by-id path as QIDI's app finds it: the first name, in directory order, containing
    one of MAINBOARD_NAMES; None when there is none."""
    try:
        names = os.listdir(by_id)
    except OSError:
        return None
    for name in names:
        if any(part in name for part in MAINBOARD_NAMES):
            return os.path.join(by_id, name)
    return None


def keep_mcu_id(printer_data, by_id=SERIAL_BY_ID):
    """Write MCU_ID.cfg in QIDI's app's form when it would change, and remove printer-*.cfg in the config folder, as
    the app did; both only when the mainboard is found. Klipper reads the new name at its next start. Returns whether
    MCU_ID.cfg was written, or None without a mainboard."""
    path = mainboard(by_id)
    if path is None:
        return None
    wanted = "[mcu]\nserial: " + path + "\nrestart_method: command\n"
    target = os.path.join(printer_data, MCU_ID_CFG)
    written = read_text(target) != wanted
    if written:
        _write(target, wanted)
    config = os.path.dirname(target)
    try:
        names = os.listdir(config)
    except OSError:
        names = []
    for name in names:
        if name.startswith("printer-") and ".cfg" in name and os.path.isfile(os.path.join(config, name)):
            _remove(os.path.join(config, name))
    return written


def board_work(printer_data):
    """What owns the boards now, or None: an installer run, a firmware update, or a board operation to rescue."""
    for name in WAIT_FOR:
        if os.path.lexists(os.path.join(printer_data, name)):
            return name
    try:
        handle = open(os.path.join(printer_data, INSTALLER_LOCK), "rb")
    except OSError:
        return None
    with handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return INSTALLER_LOCK
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    return None


def _get(url, timeout=5.0):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))["result"]


def printer_busy(moonraker=MOONRAKER):
    """Why Klipper can't be restarted now, or None. A Klipper that isn't running or has stopped can't print."""
    state = _get(moonraker + "/server/info").get("klippy_state")
    if state == "startup":
        return "Klipper is starting"
    if state != "ready":
        return None
    status = _get(moonraker + "/printer/objects/query?print_stats=state&virtual_sdcard=is_active&heaters=available_heaters")["status"]
    state = status.get("print_stats", {}).get("state")
    active = status.get("virtual_sdcard", {}).get("is_active")
    if not isinstance(active, bool):
        return "the print state is unknown"
    if state in ("printing", "paused", "extracting") or active:
        return "a print is running"
    heaters = status.get("heaters", {}).get("available_heaters") or []
    if heaters:
        query = "&".join(urllib.request.quote(name, safe="") + "=target" for name in heaters)
        targets = _get(moonraker + "/printer/objects/query?" + query)["status"]
        if any((targets.get(name) or {}).get("target") for name in heaters):
            return "a heater is on"
    return None


class PrintRunning(Exception):
    """A print is running or paused, or its state can't be read, so Klipper isn't restarted under it."""


def ensure_no_print(moonraker=MOONRAKER):
    """Raise PrintRunning unless no print can be running: Klipper isn't ready, or it reports none running, paused, or
    starting. installer/runtime/printer_disruption.py checks the same before the installer ends a print's services."""
    try:
        if _get(moonraker + "/server/info").get("klippy_state") != "ready":
            return
        status = _get(moonraker + "/printer/objects/query?print_stats=state&virtual_sdcard=is_active"
                      "&pause_resume=is_paused")["status"]
    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError) as exc:
        raise PrintRunning("the print state can't be read") from exc
    state = status.get("print_stats", {}).get("state")
    active = status.get("virtual_sdcard", {}).get("is_active")
    if not isinstance(state, str) or not isinstance(active, bool):
        raise PrintRunning("the print state can't be read")
    if active or state in ("printing", "paused", "extracting") or status.get("pause_resume", {}).get("is_paused") is True:
        raise PrintRunning("a print is running or paused")


def restart_klipper(moonraker=MOONRAKER):
    """Restart Klipper so it loads box.cfg, once no print is running: one may have started since the check in run."""
    ensure_no_print(moonraker)
    request = urllib.request.Request(moonraker + "/machine/services/restart?service=klipper", data=b"", method="POST")
    with urllib.request.urlopen(request, timeout=30):
        pass


def publish(printer_data, waiting=None, left_out=()):
    """Say in the status file what Klipper's printer warnings show, which is a Box change waiting for the printer to be
    idle (waiting: (reason, Boxes)) and each Box left out (left_out: (number, Box)) by its number and USB product, not
    its serial number. With neither, the file goes."""
    value = {"schema": SCHEMA}
    if waiting is not None:
        value["waiting"] = {"reason": waiting[0], "boxes": len(waiting[1])}
    if left_out:
        value["left_out"] = [{"number": number, "product": usb_product(box) or os.path.basename(box)}
                             for number, box in left_out]
    path = os.path.join(printer_data, STATE)
    if len(value) == 1:
        _remove(path)
    elif read_text(path) != json.dumps(value) + "\n":
        _write(path, json.dumps(value) + "\n")


def settle(boxes_now, *, clock, sleep):
    """The Boxes, once the list has stayed the same for SETTLE_SECONDS."""
    boxes, since = boxes_now(), clock()
    while clock() - since < SETTLE_SECONDS:
        sleep(POLL_SECONDS)
        found = boxes_now()
        if found != boxes:
            boxes, since = found, clock()
    return boxes


def run(printer_data=PRINTER_DATA, *, boxes_now=connected, busy=printer_busy, restart=restart_klipper,
        clock=time.monotonic, sleep=time.sleep, uptime=None, say=log, by_id=SERIAL_BY_ID, manifest=FIRMWARE_MANIFEST):
    """Bring box.cfg to the Boxes connected; return what was done."""
    if uptime is not None:
        sleep(max(0.0, BOOT_SECONDS - uptime()))
    if keep_mcu_id(printer_data, by_id):
        say("MCU_ID.cfg now names the mainboard connected.")
    waiting, said = None, set()
    while True:
        work = board_work(printer_data)
        if work:
            if work != waiting:
                say("Waiting for %s to end." % work)
                waiting = work
            sleep(WAIT_SECONDS)
            continue
        boxes = settle(boxes_now, clock=clock, sleep=sleep)
        extras = extras_template(printer_data, manifest)
        record, current, wanted, left = plan(printer_data, boxes, extras)
        for number, box in left:
            if (number, box) not in said:
                say("Box %d is left out of box.cfg, since its firmware (%s) isn't one Klipper can use here." % (
                    number, usb_product(box) or os.path.basename(box)))
                said.add((number, box))
        if wanted is None:
            save_record(printer_data, record)
            publish(printer_data)
            return "box.cfg isn't in QIDI's layout, so it was left alone"
        if wanted == current:
            save_record(printer_data, record)
            publish(printer_data, left_out=left)
            return "box.cfg already lists the Boxes" + _left_out_note(left)
        try:
            reason = busy()
        except (OSError, ValueError, KeyError, urllib.error.URLError) as exc:
            reason = "Moonraker can't be reached (%s)" % exc
        if reason:
            if reason != waiting:
                say("A Box change waits: %s." % reason)
                waiting = reason
                publish(printer_data, (reason, boxes), left)
            sleep(WAIT_SECONDS)
            continue
        # An installer run or board operation may have started while the printer was checked.
        if board_work(printer_data) or boxes_now() != boxes:
            continue
        write_config(printer_data, boxes, extras)
        while True:
            try:
                restart()
                break
            except PrintRunning as exc:
                # box.cfg is written; Klipper loads it once restarted after the print.
                say("Klipper's restart for the Box change waits: %s." % exc)
                sleep(WAIT_SECONDS)
        listed = min(len(boxes) - len(left), MAX_BOXES)
        return "box.cfg now lists %d Box%s; Klipper restarted%s" % (listed, "" if listed == 1 else "es",
                                                                     _left_out_note(left))


def _left_out_note(left):
    return "".join("; Box %d is left out" % number for number, _ in left)


def _uptime():
    with open("/proc/uptime", encoding="ascii") as handle:
        return float(handle.read().split()[0])


def main():
    print(run(uptime=_uptime))
    return 0


if __name__ == "__main__":
    sys.exit(main())
