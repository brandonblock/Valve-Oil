# QIDI Box RFID tags for Valve Oil: Anycubic, Elegoo, Bambu Lab, Creality,
# TigerTag, OpenTag3D, OpenSpool, and Snapmaker spools.
#
# Tags are decoded against Valve Oil's filament library (vo_filament_library),
# or QIDI's filament-0.4.json while the library can't be read. Nothing here
# writes either. A vendor tag never decodes to an entry whose nozzle maximum
# is above the [extruder] max_temp (315 C on the Smart 5), since QIDI's Box
# loads, and from Max 4 01.01.07.02 and Plus 5 01.01.02.02 its print-start
# flush, heat to int(nozzle_temperature[1]) with no limit of their own.
#
# QIDI's box_rfid polls each reader with fm17550_read_card_cb and parses a
# 16-byte QIDI block. On a USB Box running the Valve Oil Box firmware
# (fm17550_select and fm17550_transceive), each poll is answered here instead:
#
# - MIFARE Classic tags: QIDI's block 4 login and read, so QIDI tags read as
#   they do in stock. When that login fails, or block 4 holds text instead
#   of a QIDI block, the tag is read as a Bambu Lab tag: with the keys
#   derived from its UID, or the default key on copies written to blank
#   tags. Bambu data is turned into a QIDI v1 block. A tag that opens to
#   neither returns empty data, never the reader's previous buffer.
#   Creality tags open with a key AES-encrypted from the UID and hold an
#   AES-encrypted ASCII record in blocks 4-6 (CREALITY_KEYGEN, CREALITY_DATA_KEY).
#   Snapmaker U1 tags open with keys HKDF-SHA256 derives from the UID
#   (SNAPMAKER_SALT) and name their filament in blocks 1, 4, and 5.
# - NFC Type 2 tags: pages 4-35 are read, and on to the end of the NDEF
#   message when its first record is JSON, as OpenSpool's is, and runs past
#   them. Anycubic, Elegoo, TigerTag, OpenTag3D, OpenSpool, or QIDI-layout
#   data is turned into a QIDI v1 block for the matching library entry: the
#   brand's filament by name, then the brand's plain filament of that type,
#   then Generic's.
#
# VO_BOX_RFID_WRITE writes a filament (the slot's own unless given) to the
# spool tag in a slot: QIDI's v1 block, then the library entry's name
# (NAME_MAGIC, in MIFARE blocks 5-6 or NTAG pages 8-15). When another
# printer's library has that name under another ID, its read gives the slot
# its own ID, so tags for entries an operator added read the same anywhere.
# With FORMAT=OPENSPOOL it writes an OpenSpool record instead, to an NTAG
# with room for it: the entry's brand, type, the rest of its name as the
# subtype, colors, and nozzle range. Only blank tags and tags already holding
# a QIDI block or OpenSpool data are written, and each write is read back.
# A spool on an empty slot's rollers is turned backward (the slot motor
# drives the roller, as for vo_box_spool_roll) through vo_box_slot_jog until
# its tag comes past, polling the reader after each TURN_PIECE; with
# filament in the slot the operator turns it by hand.
#
# A slot read that ends with no tag QIDI accepts, while a blank tag came past
# the reader, asks which filament the spool is: get_status's blank_tags lists
# the slot, and the Valve Oil UI and VO screen ask. A reader serves two slots,
# and the other slot's spool doesn't turn during this one's read, so a blank
# tag counts only when it was away from the reader for the read's first or
# last BLANK_MOVED_POLLS polls and for at least half of them, and only when it
# is the one such tag.
# VO_BOX_RFID_BLANK_TAG SLOT= FILAMENT= COLORS= answers: the slot is set to
# that filament at once, and the tag is written when it next comes past the
# reader in a read of that slot, after it was away for BLANK_MOVED_POLLS polls
# in a row, and the answer starts that read when the Box may read now. QIDI's
# read then takes the written block, and a tag left partly written is written
# again. A tag that refuses the write isn't asked about again. While a print
# runs, only a slot the print doesn't use is answered. IGNORE=1 never asks for
# that tag again. Questions and answers are kept in BLANK_TAGS and dropped
# when a read of the slot finds a tag QIDI accepts, or its filament leaves.
# VO_BOX_RFID_SCAN finds and reads the tag of a spool on an empty slot's
# rollers: the spool turns backward up to SCAN_TURN, a little over one full
# turn, until a tag comes past, and QIDI's own slot read then reads it where
# it stopped, so the slot is set as when filament is inserted. QIDI's read on
# insert turns the spool only as far as the filament feeds, and reads no tag
# that stays out of that arc. A tag already at the reader when the turn starts
# may be the other slot's, since a reader serves two, so it counts only once
# it has left the reader for SCAN_PARKED_POLLS polls in a row. A spool's own
# tag is gone for most of each turn, and the other slot's spool doesn't turn,
# so a long gap keeps a tag at the edge of the reader's field from counting.
# The turn stops if QIDI starts a read on the reader, such as for filament
# put in the other slot, and the scan then leaves that read alone.
#
# VO_BOX_RFID_TEST is the hardware test tool behind it: it scans a reader for
# every tag it selects, or writes with every option exposed. Both publish
# their progress and result in this object's status under "job".
#
# A slot whose read QIDI accepted a tag from is listed in get_status's
# slot_tags with the tag's format (qidi, openspool, bambu, and so on), which
# the Valve Oil UI and VO screen show as a chip on the slot. It is kept in
# TAGGED_SLOTS until a read of the slot accepts no tag or its filament leaves.
#
# QIDI's parser, two-read confirmation, slot saving, touchscreen, and Fluidd
# behavior stay QIDI's. Boxes on any other firmware keep QIDI's read. The tag
# layouts are in openspec/observations/qidi-box/material-metadata.md.
#
# Each of QIDI's slot reads (a spool inserted, or READ_RFID) ends with the
# SLOT_READ_EVENT Klipper event: the slot, a short hash of the UID of the tag
# QIDI accepted for it, its UID as hex and the profile, or None when QIDI
# accepted no tag or its two confirming reads came from different tags.
# vo_spoolman uses it to give the slot the Spoolman spool that tag belongs to,
# and passes the UID only to Spoolman, which links tags by it; logs and saved
# variables name tags by the hash.
#
# QIDI's INIT_GLOBALS runs INIT_RFID_READ 5 s into Klipper's ready callbacks.
# QIDI's controller takes its saved variables and Box adapter in its own
# ready callback, one of the last, and INIT_RFID_READ uses both unchecked.
# When an earlier callback waits past those 5 s the command raised an
# internal error that shut Klipper down. Here it runs once the controller
# has both, and is left out, with a log line, if that takes over a minute.
#
# The read keeps Klipper busy until it ends, about 30 s for each slot with
# filament whose tag QIDI can't read. While it runs, the console says so and
# get_status's init_read is true, so the installer can say what it waits for.
# While a Valve Oil install runs it holds the boot ID in SKIP_INIT_READ, and
# the read is left out, with a console line, until the next Klipper start.
#
# QIDI's start-up read (box_extras' rfid_init_read_box1, harness 2026-12-19)
# runs each slot's cmd_SLOT_RFID_READ whose inlet sensor shows filament, and
# stops at the first that returns a false value. Each read feeds its slot to
# the hub while its reader polls, about 30 s for a slot whose tag it can't
# read, at every Klipper start. A slot whose last two reads found no tag and
# whose filament hasn't left its inlet since would read nothing again, so the
# start-up read leaves it out. TAGLESS_READS counts each slot's tagless reads
# in a row with filament at the inlet. A read that QIDI takes a tag from clears
# the slot's count, and so does any change of its inlet sensor Valve Oil sees.
# Two reads, so a tagged spool whose read missed once is read again at the next
# start. Only slots on a reader with the Valve Oil Box firmware, whose reads
# Valve Oil follows, are left out. Tagged slots read at every start as QIDI's
# do, so a tagged spool swapped with the printer off is still found.

import hashlib
import hmac
import collections
import contextlib
import json
import logging
import os
import time

try:
    from .vo_filament_catalog import CATALOG
    from .vo_box_spool_roll import box_busy
except ImportError:  # imported outside Klipper's extras package
    from filament_catalog import CATALOG
    from box_spool_roll import box_busy

DATABASE_DIR = "/home/qidi/QIDI_Client/resource/filament_config"  # QIDI's list, while the library is unreadable
SKIP_INIT_READ = ".vo_skip_box_rfid_read"  # in printer_data; installer/runtime/startup_rfid_skip.py
BOOT_ID = "/proc/sys/kernel/random/boot_id"
SELECT = ("fm17550_select oid=%c", "fm17550_select_return oid=%c status=%c data=%*s")
TRANSCEIVE = ("fm17550_transceive oid=%c data=%*s",
              "fm17550_transceive_return oid=%c status=%c data=%*s")
TRANSCEIVE_CMD, MFAUTHENT_CMD = 0x0C, 0x0E
DEFAULT_KEY = b"\xff" * 6
TYPE2_PAGE_COUNT = 32  # pages 4..35 hold Anycubic, Elegoo, TigerTag, and OpenTag3D data
TYPE2_USER_END = 888  # bytes from page 4 to the end of the largest NTAG's (NTAG216's) user memory
NTAG_PAGES = {0x0F: 45, 0x11: 135, 0x13: 231}  # GET_VERSION storage size byte: NTAG213/215/216
NDEF_KEY = bytes.fromhex("d3f7d3f7d3f7")
PUBLIC_KEYS = (("default", DEFAULT_KEY), ("mad", bytes.fromhex("a0a1a2a3a4a5")), ("ndef", NDEF_KEY))
QIDI_KEYS = (DEFAULT_KEY, NDEF_KEY)  # sector 1 of blank tags, and of QIDI's spool tags
MAX_AUTOMATIC_REPORTS = 20
NAME_MAGIC, NAME_LENGTH = b"VO\x01", 28  # name field: magic, length, UTF-8 name, zero padding to 32 bytes
WRITE_AREA = 48  # QIDI block and name field: MIFARE blocks 4-6, NTAG pages 4-15
NTAG_CFG0 = {45: 0x29, 135: 0x83, 231: 0xE3}  # NTAG213/215/216 CFG0 page (AUTH0 is its byte 3)
TEST_INTERVAL = 0.2
TURN_PIECE, TURN_SPEED, MAX_TURN = 10., 20., 2000.
SCAN_TURN = 700.  # mm: one spool turn took 450 to 650 mm of backward slot motion (2026-11-16)
SCAN_PARKED_POLLS = 20  # polls (200 mm) a tag at the reader when a scan starts must be gone for before it counts;
# a tag passes in 10 to 30 mm of each 450 to 650 mm turn (2026-11-16)
QIDI_READ_WAIT, QIDI_READ_POLL = 32., 0.3  # s: QIDI's slot read polls every 0.3 s for up to 30 s
WRITE_TURN = 800.  # a little over one turn of a full spool (450-650 mm on a Plus 5)
WRITE_SECONDS = 60.  # turning by hand
WRITE_TIMEOUT = 10  # reader timer units for write frames; tags take up to 10 ms to program
INIT_READ = "INIT_RFID_READ"
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
BLANK_TAGS, IGNORED_BLANK_TAGS = "vo_box_blank_tags", "vo_box_ignored_blank_tags"
MAX_IGNORED_BLANK_TAGS = 64
BLANK_MOVED_POLLS = 3
BLANK_WATCH = 1.
MAX_REREADS = 1
REREAD_DELAY = 1.
# saved variable: {slot: {"format": the format of the tag its spool was read from, "loaded": its filament has been in}}
TAGGED_SLOTS = "vo_box_tagged_slots"
INIT_READ_POLL, INIT_READ_WAIT = 0.25, 60.
TAGLESS_READS = "vo_box_tagless_reads"  # saved variable: {slot: tagless reads in a row with its filament in}
LEFT_OUT_AFTER = 2  # tagless reads in a row that leave a slot out of the start-up read
INLET_WATCH = 1.  # s between checks of the inlets of the slots in TAGLESS_READS
SLOT_READ = "cmd_SLOT_RFID_READ"  # box_stepper's slot read, which QIDI's start-up read looks up on each slot
ANYCUBIC_HEADER = b"\x7b\x00\x65\x00"
ELEGOO_HEADER = b"\x36\xee\xee\xee"
# Bambu Lab tags: MIFARE Classic 1K whose sector keys come from the UID.
BAMBU_SALT = bytes.fromhex("9a759cf2c4f7caff222cb9769b41bc96")
BAMBU_BLOCKS = (1, 2, 4, 5, 16)  # material IDs, type, detailed type, color, extra colors
BAMBU_PRIVATE_BLOCKS = (9,)  # the spool's serial number, left out of reports
# Creality tags (K1, K2, CFS): sector 1's key is AES-128(CREALITY_KEYGEN, UID
# repeated to 16 bytes)[:6], and blocks 4-6 hold a 48-character ASCII record
# under AES-128-ECB with CREALITY_DATA_KEY: date, vendor, batch, a type digit
# and the 5-digit material code (characters 12-16), "0" and the RGB color
# (18-23), length, serial. Layout from Bambu-Research-Group/RFID-Tag-Guide.
CREALITY_KEYGEN = b"q3bu^t1nqfZ(pf$1"
CREALITY_DATA_KEY = b"H@CFkRnz@KAtBJp2"
# Snapmaker U1 tags: MIFARE Classic 1K whose sectors open with a key HKDF-SHA256
# (RFC 5869) derives from the first four UID bytes, with the salt below and the
# info "key_a_<sector>". Block 1 names the vendor, block 4 holds the protocol
# version, the filament's type and subtype, and its color count, and block 5 its
# colors, three bytes each. The printer checks an RSA signature over sectors
# 0-9, which isn't checked here. Layout from DnG-Crafts/U1-RFID, "U1 Tag Protocol".
SNAPMAKER_SALT = b"Snapmaker_qwertyuiop[,.;]"
SNAPMAKER_BLOCKS = (1, 4, 5)  # vendor, type and subtype, colors
SNAPMAKER_TYPES = {1: "PLA", 2: "PETG", 3: "ABS", 4: "TPU", 5: "PVA"}
SNAPMAKER_SUBTYPES = {1: "Basic", 2: "Matte", 3: "SnapSpeed", 4: "Silk", 5: "Support", 6: "HF", 7: "95A", 8: "95A HF"}
# TigerTag (tigertag-project.github.io/TigerTag-RFID-Guide): NTAG pages 4-23,
# big-endian. Format IDs for TigerTag and TigerTag+; type 0x8E is filament.
TIGERTAG_IDS = (0x5BF59264, 0xBC0FCB97)
TIGERTAG_FILAMENT = 0x8E
# OpenTag3D (opentag3d.info/spec): an NDEF record of this MIME type.
OPENTAG3D_MIME = b"application/opentag3d"
# OpenSpool (openspool.io): an NDEF record of this MIME type holding a JSON
# object whose protocol is "openspool". subtype and additional_color_hexes
# come from the Snapmaker U1 extension (paxx12/SnapmakerU1-Extended-Firmware).
OPENSPOOL_MIME = b"application/json"
NDEF_EMPTY = b"\x03\x00\xfe\x00"  # page 4 of an NTAG holding an empty NDEF message

# What a vendor tag says: the brand, its name for the filament, colors, the
# base material type when the tag gives one, the tag format, and another name
# for the filament to look for under the brand.
Decoded = collections.namedtuple("Decoded", "brand material colors kind layout alias", defaults=(None,))
# What VO_BOX_RFID_WRITE writes: the format, the bytes from MIFARE block 4 or
# NTAG page 4, and the library entry's name.
TagData = collections.namedtuple("TagData", "layout data name")


def aes_tables():
    sbox, rsbox, value, inverse = [0] * 256, [0] * 256, 1, 1
    while True:
        value ^= ((value << 1) ^ (0x1B if value & 0x80 else 0)) & 0xFF
        inverse ^= inverse << 1
        inverse ^= inverse << 2
        inverse ^= inverse << 4
        inverse &= 0xFF
        if inverse & 0x80:
            inverse ^= 0x09
        rot = lambda x, n: ((x << n) | (x >> (8 - n))) & 0xFF
        sbox[value] = inverse ^ rot(inverse, 1) ^ rot(inverse, 2) ^ rot(inverse, 3) ^ rot(inverse, 4) ^ 0x63
        if value == 1:
            break
    sbox[0] = 0x63
    for i, x in enumerate(sbox):
        rsbox[x] = i
    return sbox, rsbox


AES_SBOX, AES_RSBOX = aes_tables()


def gmul(a, b):
    out = 0
    while b:
        if b & 1:
            out ^= a
        a = ((a << 1) ^ (0x1B if a & 0x80 else 0)) & 0xFF
        b >>= 1
    return out


def _gmul_table(factor):
    return bytes(gmul(x, factor) for x in range(256))


AES_MUL2, AES_MUL3, AES_MUL9, AES_MUL11, AES_MUL13, AES_MUL14 = (
    _gmul_table(factor) for factor in (2, 3, 9, 11, 13, 14))
AES_SHIFT_ROWS = tuple(i % 4 + 4 * ((i // 4 + i % 4) % 4) for i in range(16))
AES_INV_SHIFT_ROWS = tuple(i % 4 + 4 * ((i // 4 - i % 4) % 4) for i in range(16))
# Round keys by key. aes128_ecb is only used with Creality's two keys.
_AES_ROUND_KEYS = {}


def _aes_round_keys(key):
    key = bytes(key)
    round_keys = _AES_ROUND_KEYS.get(key)
    if round_keys is not None:
        return round_keys
    words = [list(key[i:i + 4]) for i in range(0, 16, 4)]
    rcon = 1
    for i in range(4, 44):
        word = list(words[i - 1])
        if i % 4 == 0:
            word = [AES_SBOX[b] for b in word[1:] + word[:1]]
            word[0] ^= rcon
            rcon = gmul(rcon, 2)
        words.append([a ^ b for a, b in zip(words[i - 4], word)])
    round_keys = [sum(words[4 * r:4 * r + 4], []) for r in range(11)]
    if len(_AES_ROUND_KEYS) >= 8:
        _AES_ROUND_KEYS.clear()
    _AES_ROUND_KEYS[key] = round_keys
    return round_keys


def aes128_ecb(key, data, decrypt=False):
    """AES-128 in ECB mode (FIPS-197), for Creality tags; the printer's Python
    has no AES library. Its column mixing reads multiplication tables. It
    runs in Klipper's main loop for each poll of a Creality, blank, or copied
    tag, and multiplying bit by bit took about 33 ms a tag on the printer."""
    round_keys = _aes_round_keys(key)
    sbox, rsbox = AES_SBOX, AES_RSBOX
    m2, m3, m9, m11, m13, m14 = (AES_MUL2, AES_MUL3, AES_MUL9, AES_MUL11,
                                 AES_MUL13, AES_MUL14)
    out = bytearray()
    for start in range(0, len(data), 16):
        state = [a ^ b for a, b in zip(data[start:start + 16], round_keys[0 if not decrypt else 10])]
        if not decrypt:
            for r in range(1, 11):
                # SubBytes and ShiftRows; then MixColumns before the last round.
                state = [sbox[state[i]] for i in AES_SHIFT_ROWS]
                if r < 10:
                    mixed = []
                    for j in (0, 4, 8, 12):
                        a, b, c, d = state[j:j + 4]
                        mixed += [m2[a] ^ m3[b] ^ c ^ d, a ^ m2[b] ^ m3[c] ^ d,
                                  a ^ b ^ m2[c] ^ m3[d], m3[a] ^ b ^ c ^ m2[d]]
                    state = mixed
                state = [a ^ b for a, b in zip(state, round_keys[r])]
        else:
            for r in range(9, -1, -1):
                # InvShiftRows, InvSubBytes, AddRoundKey; then InvMixColumns.
                key_r = round_keys[r]
                state = [rsbox[state[j]] ^ key_r[i] for i, j in enumerate(AES_INV_SHIFT_ROWS)]
                if r:
                    mixed = []
                    for j in (0, 4, 8, 12):
                        a, b, c, d = state[j:j + 4]
                        mixed += [m14[a] ^ m11[b] ^ m13[c] ^ m9[d], m9[a] ^ m14[b] ^ m11[c] ^ m13[d],
                                  m13[a] ^ m9[b] ^ m14[c] ^ m11[d], m11[a] ^ m13[b] ^ m9[c] ^ m14[d]]
                    state = mixed
        out += bytes(state)
    return bytes(out)


# The latest Creality keys and records worked out, by UID and by stored
# blocks. QIDI polls a tag every 0.3 s and reads it until two answers agree.
_CREALITY_CACHE = collections.OrderedDict()
CREALITY_CACHE_SIZE = 8


def _creality_cached(kind, data, compute):
    key = (kind, data)
    if key in _CREALITY_CACHE:
        _CREALITY_CACHE.move_to_end(key)
        return _CREALITY_CACHE[key]
    value = compute()
    _CREALITY_CACHE[key] = value
    while len(_CREALITY_CACHE) > CREALITY_CACHE_SIZE:
        _CREALITY_CACHE.popitem(last=False)
    return value


def creality_key(uid):
    """Creality's sector 1 key for a tag's UID."""
    uid = bytes(uid)
    return _creality_cached("key", uid, lambda: aes128_ecb(CREALITY_KEYGEN, (uid * 4)[:16])[:6])


def _creality_text(area):
    """The decrypted record of blocks 4-6, or None when it isn't ASCII."""
    try:
        return aes128_ecb(CREALITY_DATA_KEY, area, decrypt=True).decode("ascii")
    except UnicodeDecodeError:
        return None


def decode_creality(area, catalog):
    """area: MIFARE blocks 4-6 as stored. Returns Decoded or None."""
    area = bytes(area[:48])
    text = _creality_cached("record", area, lambda: _creality_text(area))
    if text is None:
        return None
    code, color = text[12:17], text[18:24]
    if not code.isdigit() or not all(c in "0123456789abcdefABCDEF" for c in color):
        return None
    known = catalog["creality_materials"].get(code)
    brand, material, kind = ("Creality", code, None) if known is None else known
    return Decoded(brand, material, [color.upper()], kind, "creality")


def decode_tigertag(memory, catalog):
    """memory: pages 4.. as bytes. Returns Decoded or None."""
    if len(memory) < 44 or int.from_bytes(memory[0:4], "big") not in TIGERTAG_IDS:
        return None
    if memory[12] != TIGERTAG_FILAMENT:
        return None
    material = catalog["tigertag_materials"].get(str(int.from_bytes(memory[8:10], "big")))
    brand = catalog["tigertag_brands"].get(str(int.from_bytes(memory[14:16], "big")))
    if material is None or brand is None:
        return None
    label, kind = material
    aspect = catalog["tigertag_aspects"].get(str(memory[10]))
    colors = ["%02X%02X%02X" % tuple(memory[16:19])]
    colors += ["%02X%02X%02X" % tuple(memory[o:o + 3]) for o in (36, 40) if memory[o:o + 3].strip(b"\0")]
    return Decoded(brand, "%s %s" % (label, aspect) if aspect else label, colors, kind, "tigertag")


def ndef_message(memory):
    """(start, end) of the first NDEF message in MEMORY (pages 4..), with END
    where its TLV says, which may be past MEMORY's end; None without one."""
    i = 0
    while i + 1 < len(memory):
        kind = memory[i]
        if kind == 0x00:
            i += 1
            continue
        if kind == 0xFE:
            return None
        length, i = memory[i + 1], i + 2
        if length == 0xFF:
            length, i = int.from_bytes(memory[i:i + 2], "big"), i + 2
        if kind == 0x03:
            return i, i + length
        i += length
    return None


def ndef_records(memory):
    """(TNF, type, payload) of each record in the first NDEF message of
    MEMORY (pages 4..)."""
    found = ndef_message(memory)
    if found is None:
        return []
    message, records, j = memory[found[0]:found[1]], [], 0
    while j + 3 <= len(message):
        header, type_length = message[j], message[j + 1]
        if header & 0x10:
            payload_length, j = message[j + 2], j + 3
        else:
            payload_length, j = int.from_bytes(message[j + 2:j + 6], "big"), j + 6
        id_length = 0
        if header & 0x08:
            id_length, j = message[j], j + 1
        record_type = message[j:j + type_length]
        j += type_length + id_length
        records.append((header & 0x07, bytes(record_type), bytes(message[j:j + payload_length])))
        j += payload_length
        if header & 0x40:
            break
    return records


def ndef_json_end(memory):
    """Where the first NDEF message in MEMORY (pages 4..) ends when its first
    record is JSON, as OpenSpool's is, else None. Other tags are never read on."""
    found = ndef_message(memory)
    if found is None:
        return None
    record = memory[found[0]:found[1]]
    if len(record) < 3 or record[0] & 0x07 != 2:
        return None
    start = 2 + (1 if record[0] & 0x10 else 4) + (1 if record[0] & 0x08 else 0)
    return found[1] if record[start:start + record[1]] == OPENSPOOL_MIME and record[1] else None


def decode_opentag3d(memory):
    """memory: pages 4.. as bytes. Returns Decoded or None."""
    payload = next((p for tnf, t, p in ndef_records(memory) if tnf == 2 and t == OPENTAG3D_MIME), None)
    if payload is None or len(payload) < 0x40:
        return None
    payload = payload.ljust(0x4C, b"\0")
    text = lambda start, length: payload[start:start + length].split(b"\0", 1)[0].decode("utf-8", "replace").strip()
    material, modifier, brand = text(0x02, 5), text(0x07, 5), text(0x0C, 16)
    if not material or not brand:
        return None
    colors = ["%02X%02X%02X" % tuple(payload[0x3C:0x3F])]
    colors += ["%02X%02X%02X" % tuple(payload[o:o + 3]) for o in (0x40, 0x44, 0x48) if payload[o + 3]]
    return Decoded(brand, "%s %s" % (material, modifier) if modifier else material, colors, material, "opentag3d")


def openspool_text(value):
    """An OpenSpool field as text; writers give strings or numbers."""
    return str(value).strip() if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""


def openspool_color(value):
    """RRGGBB from an OpenSpool color, with or without a leading #, or None."""
    text = openspool_text(value).lstrip("#").upper()
    text = text[:6] if len(text) == 8 else text  # RRGGBBAA
    return text if len(text) == 6 and all(c in "0123456789ABCDEF" for c in text) else None


def decode_openspool(memory):
    """memory: pages 4.. as bytes. Returns Decoded or None."""
    payload = next((p for tnf, t, p in ndef_records(memory) if tnf == 2 and t == OPENSPOOL_MIME), None)
    try:
        data = json.loads(payload.decode("utf-8")) if payload is not None else None
    except ValueError:  # UnicodeDecodeError is one
        return None
    if not isinstance(data, dict) or openspool_text(data.get("protocol")).lower() != "openspool":
        return None
    kind, subtype = openspool_text(data.get("type")), openspool_text(data.get("subtype"))
    color = openspool_color(data.get("color_hex"))
    if not kind or color is None:
        return None
    extra = data.get("additional_color_hexes")
    extra = [c for c in map(openspool_color, extra if isinstance(extra, list) else []) if c]
    # "Rapid PLA+" or "PLA+" already names the type; "Basic" or "Silk" doesn't.
    named = subtype.lower().startswith(kind.lower()) or kind.lower() in subtype.lower().split()
    material = subtype if named else "%s %s" % (kind, subtype) if subtype else kind
    brand = openspool_text(data.get("brand")) or "Generic"
    return Decoded(brand, material, ([color] + extra)[:4], kind, "openspool", subtype or None)


def openspool_area(name, entry, colors):
    """The NDEF message, from NTAG page 4 and padded to whole pages, of an
    OpenSpool record for library entry NAME: its brand, type, the rest of its
    name as the subtype, the colors, and its nozzle range. decode_openspool
    reads it back to NAME when the name is the brand, the type, then the rest."""
    vendor = str(entry.get("filament_vendor") or "").strip() or "Generic"
    kind = str(entry.get("type") or "").strip()
    rest = name[len(vendor) + 1:].strip() if name.lower().startswith(vendor.lower() + " ") else name
    if rest.lower() == kind.lower():
        subtype = ""
    elif rest.lower().startswith(kind.lower() + " "):
        subtype = rest[len(kind) + 1:].strip()
    else:
        subtype = rest
    data = {"protocol": "openspool", "version": "1.0", "type": kind, "color_hex": colors[0], "brand": vendor}
    try:
        low, high = (int(entry["nozzle_temperature"][i]) for i in (0, 1))
        data.update(min_temp=str(low), max_temp=str(high))
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        pass
    if subtype:
        data["subtype"] = subtype
    if len(colors) > 1:
        data["additional_color_hexes"] = list(colors[1:4])
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(payload) < 256:
        record = bytes([0xD2, len(OPENSPOOL_MIME), len(payload)])
    else:
        record = bytes([0xC2, len(OPENSPOOL_MIME)]) + len(payload).to_bytes(4, "big")
    record += OPENSPOOL_MIME + payload
    length = bytes([len(record)]) if len(record) < 0xFF else b"\xff" + len(record).to_bytes(2, "big")
    message = b"\x03" + length + record + b"\xfe"
    return message.ljust(-(-len(message) // 4) * 4, b"\0")


def decode_type2(memory, catalog):
    """Vendor data on an NFC Type 2 tag (pages 4..), or None."""
    return (decode_anycubic(memory) or decode_elegoo(memory, catalog) or decode_tigertag(memory, catalog)
            or decode_opentag3d(memory) or decode_openspool(memory))


def ascii_field(data):
    return data.split(b"\0", 1)[0].decode("ascii", "replace").strip()


def text_block(block):
    """True when BLOCK is NUL-padded printable ASCII, as Bambu's text fields
    are. QIDI v1 blocks are binary (byte 2 is 0x11..0x14)."""
    text = block.split(b"\0", 1)[0]
    return len(text) >= 2 and all(0x20 <= c < 0x7F for c in text) and not block[len(text):].strip(b"\0")


def qidi_block_valid(block):
    """True when QIDI's box_rfid parser accepts BLOCK (legacy or v1 layout)."""
    if len(block) < 16:
        return False
    if block[2] >> 4 == 0:
        return 1 <= block[0] <= 50
    return (0x41 <= block[0] <= 0x5A and block[1] <= 99 and block[2] & 0x0F <= 4
            and block[15] <= 127)


def qidi_legacy_block(block):
    """True for QIDI's original layout as QIDI's spools carry it: a material
    code, a color code, the maker code (0 generic, 1 QIDI), then padding of
    zeros, or 0xFF as third-party tag apps write it."""
    return (len(block) >= 16 and 1 <= block[0] <= 50 and 1 <= block[1] <= 24 and block[2] in (0, 1)
            and set(block[3:16]) <= {0x00, 0xFF})


def is_filament_id(value):
    """True for IDs shaped like QFA00, the only shape a QIDI v1 block can carry."""
    return (isinstance(value, str) and len(value) == 5 and value.startswith("QF")
            and "A" <= value[2] <= "Z" and value[3:].isdigit())


def block_id(block):
    return "QF%c%02d" % (block[0], block[1])


def block_colors(block):
    return ["%02X%02X%02X" % tuple(block[3 + 3 * i:6 + 3 * i]) for i in range(min(block[2] & 0x0F, 4))]


# QIDI's own spool tags carry the original layout (byte 2's high nibble 0): an old material ID and an old color ID,
# which QIDI's box_rfid maps through these (LEGACY_RFID_FILAMENT_ID_MAP and LEGACY_RFID_COLOR_MAP, read from box_rfid.so
# on Max 4 01.01.07.01, Plus 5 and Smart 5 01.01.02.01, and the Q2 in the real-module harness, 2026-12-17; the same on
# all four). IDs it doesn't map read as QFA00 and FAFAFA.
LEGACY_FILAMENT_IDS = {
    1: "QFA02", 2: "QFA01", 3: "QFA04", 4: "QFA05", 5: "QFA50", 6: "QFA16", 7: "QFA00", 8: "QFA03", 11: "QFB54",
    12: "QFB50", 13: "QFB55", 14: "QFB53", 15: "QFU02", 18: "QFB01", 19: "QFB02", 20: "QFB51", 24: "QFN20",
    25: "QFN05", 26: "QFN21", 27: "QFN12", 30: "QFN04", 31: "QFN14", 32: "QFS03", 33: "QFS01", 34: "QFC02",
    36: "QFU03", 37: "QFT01", 38: "QFT02", 39: "QFG00", 40: "QFG03", 41: "QFG02", 42: "QFG50", 43: "QFG51",
    44: "QFP01", 45: "QFG04", 46: "QFP02", 49: "QFU00", 50: "QFU01"}
LEGACY_COLORS = {
    1: "FAFAFA", 2: "060606", 3: "D9E3ED", 4: "5CF30F", 5: "63E492", 6: "2850FF", 7: "FE98FE", 8: "DFD628",
    9: "228332", 10: "99DEFF", 11: "1714B0", 12: "CEC0FE", 13: "CADE4B", 14: "1353AB", 15: "5EA9FD", 16: "A878FF",
    17: "FE717A", 18: "FF362D", 19: "E2DFCD", 20: "898F9B", 21: "6E3812", 22: "CAC59F", 23: "F28636", 24: "B87F2B"}


def qidi_block_filament(block):
    """(filament ID, colors) QIDI's parser saves for a valid QIDI BLOCK, in either layout."""
    if block[2] >> 4 == 0:
        return LEGACY_FILAMENT_IDS.get(block[0], "QFA00"), [LEGACY_COLORS.get(block[1], "FAFAFA")]
    return block_id(block), block_colors(block)


def name_field(name):
    """32-byte name field for NAME; ValueError when it is empty or too long."""
    raw = name.encode("utf-8")
    if not 0 < len(raw) <= NAME_LENGTH:
        raise ValueError(name)
    return (NAME_MAGIC + bytes([len(raw)]) + raw).ljust(32, b"\0")


def decode_name_field(data):
    if len(data) < 32 or data[:3] != NAME_MAGIC or not 0 < data[3] <= NAME_LENGTH:
        return None
    if data[4 + data[3]:32].strip(b"\0"):
        return None
    try:
        return data[4:4 + data[3]].decode("utf-8")
    except UnicodeDecodeError:
        return None


def type2_blank(memory):
    """True when MEMORY (pages 4..) is zeros or holds only empty NDEF TLVs
    (lock and memory control, an empty message, the terminator), as new tags
    do. What follows the terminator after an empty message is left over: an
    OpenSpool write empties page 4's message first and writes it last."""
    i, emptied = 0, False
    while i < len(memory):
        kind = memory[i]
        if kind == 0x00:
            i += 1
            continue
        if kind == 0xFE:
            return emptied or not memory[i + 1:].strip(b"\0")
        if kind not in (0x01, 0x02, 0x03) or i + 1 >= len(memory) or memory[i + 1] == 0xFF:
            return False
        if kind == 0x03 and memory[i + 1]:
            return False  # an NDEF message with content
        emptied = emptied or kind == 0x03
        i += 2 + memory[i + 1]
    return True


def qidi_block(filament_id, colors):
    """QIDI v1 block for filament ID QF<letter><two digits> and RGB hex colors."""
    colors = colors[:4]
    block = bytearray(16)
    block[0] = ord(filament_id[2])
    block[1] = int(filament_id[3:5])
    block[2] = 0x10 | len(colors)
    for i, color in enumerate(colors):
        block[3 + 3 * i:6 + 3 * i] = bytes.fromhex(color)
    return bytes(block)


def decode_anycubic(memory):
    """memory: pages 4.. as bytes. Returns (brand, material, [RRGGBB]) or None."""
    if memory[0:4] != ANYCUBIC_HEADER:
        return None
    material = ascii_field(memory[44:64])
    alpha, blue, green, red = memory[64:68]
    return Decoded("Anycubic", material, ["%02X%02X%02X" % (red, green, blue)], None, "anycubic")


def decode_elegoo(memory, catalog):
    offset = (16 - 4) * 4
    if memory[offset:offset + 4] != ELEGOO_HEADER:
        return None
    material = catalog["elegoo_materials"].get(memory[offset + 8:offset + 12].hex())
    subtype = catalog["elegoo_subtypes"].get(memory[offset + 12:offset + 14].hex())
    if material is None:
        return None
    red, green, blue = memory[offset + 16:offset + 19]
    return Decoded("Elegoo", subtype or material, ["%02X%02X%02X" % (red, green, blue)], None, "elegoo")


def bambu_keys(uid):
    """Bambu Lab's key A for each of the 16 sectors: HKDF-SHA256 (RFC 5869)
    of the tag's UID with Bambu's salt and the info string "RFID-A\\0"."""
    prk = hmac.new(BAMBU_SALT, uid, hashlib.sha256).digest()
    output, block = b"", b""
    for counter in (1, 2, 3):
        block = hmac.new(prk, block + b"RFID-A\0" + bytes([counter]), hashlib.sha256).digest()
        output += block
    return [output[6 * sector:6 * sector + 6] for sector in range(16)]


def decode_bambu(blocks, catalog):
    """blocks: {block: 16 bytes} for BAMBU_BLOCKS. Returns Decoded or None,
    with the filament type as its kind. The material is the catalog name for
    Bambu's filament ID (block 1), else the tag's detailed type."""
    if not text_block(blocks[2]):
        return None  # every Bambu tag names its filament type here
    material_id = ascii_field(blocks[1][8:16])
    filament_type = ascii_field(blocks[2])
    name = catalog["bambu_ids"].get(material_id)
    material = name[len("Bambu "):] if name else ascii_field(blocks[4]) or filament_type
    if not material:
        return None
    red, green, blue = blocks[5][0:3]
    colors = ["%02X%02X%02X" % (red, green, blue)]
    extra = blocks[16]
    if extra[0:2] == b"\x02\x00" and int.from_bytes(extra[2:4], "little") >= 2:
        alpha, blue, green, red = extra[4:8]
        colors.append("%02X%02X%02X" % (red, green, blue))
    return Decoded("Bambu", material, colors, filament_type, "bambu")


def snapmaker_keys(uid):
    """Snapmaker U1's key A for each of the 16 sectors: HKDF-SHA256 (RFC 5869) of the tag's first four UID bytes with
    Snapmaker's salt, expanded under "key_a_<sector>". UID is the tag's whole UID, which may be longer than four
    bytes; the login still names the last cascade level's four, as for every MIFARE Classic tag."""
    prk = hmac.new(SNAPMAKER_SALT, uid[:4], hashlib.sha256).digest()
    return [hmac.new(prk, b"key_a_%d\x01" % sector, hashlib.sha256).digest()[:6] for sector in range(16)]


def decode_snapmaker(blocks):
    """blocks: {block: 16 bytes} for SNAPMAKER_BLOCKS. Returns Decoded or None, with the filament's type as its kind.
    The material is the type and its subtype, such as "PLA SnapSpeed", and the brand the tag's vendor."""
    block = blocks[4]
    kind = SNAPMAKER_TYPES.get(int.from_bytes(block[2:4], "little"))
    if kind is None:
        return None  # every Snapmaker tag names its filament type here
    subtype = SNAPMAKER_SUBTYPES.get(int.from_bytes(block[4:6], "little"))
    colors = ["%02X%02X%02X" % tuple(blocks[5][3 * i:3 + 3 * i]) for i in range(min(block[8], 5) or 1)]
    return Decoded(ascii_field(blocks[1]) or "Snapmaker", "%s %s" % (kind, subtype) if subtype else kind, colors,
                   kind, "snapmaker")


def nozzle_max(entry):
    """The nozzle maximum QIDI's flows heat to, int(nozzle_temperature[1]), or
    None when int() can't read it."""
    try:
        return int(entry["nozzle_temperature"][1])
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return None


class FilamentDatabase:
    """The filament library through vo_filament_library, or QIDI's
    filament-0.4.json while the library can't be read: name lookups and the
    entry a vendor tag decodes to."""

    def __init__(self, printer, directory, catalog, limit=None):
        self.printer = printer
        self.path = os.path.join(directory, "filament-0.4.json")
        self.catalog = catalog
        self.limit = limit  # the [extruder] max_temp, or None for no limit
        self.cache = (None, {})
        self.index = (None, {}, {}, [])

    def _library(self):
        library = self.printer.lookup_object("vo_filament_library", None)
        return library.entries() if library is not None else None

    def list_name(self):
        return "the filament library" if self._library() is not None else "QIDI's filament list"

    def fits(self, entry):
        """Whether the nozzle can heat to ENTRY's maximum. An entry whose
        maximum can't be read is taken as one it can."""
        value = nozzle_max(entry)
        return self.limit is None or value is None or value <= self.limit

    def entries(self):
        library = self._library()
        if library is not None:
            return library
        try:
            mtime = os.stat(self.path).st_mtime
            if self.cache[0] != mtime:
                with open(self.path) as handle:
                    self.cache = (mtime, json.load(handle))
        except (OSError, ValueError):
            logging.exception("vo_box_rfid: cannot read %s", self.path)
        return self.cache[1]

    def _find_index(self):
        """The entries with a filament ID that the nozzle reaches, by name and
        by lowercased name, built again only when entries() gives another
        list. find runs in Klipper's main loop for each poll of a vendor tag."""
        entries = self.entries()
        if self.index[0] is not entries:
            usable = {name: entry for name, entry in entries.items() if hasattr(entry, "get")
                      and is_filament_id(entry.get("filament_id")) and self.fits(entry)}
            by_name = {name.lower(): (name, entry) for name, entry in usable.items()}
            self.index = (entries, usable, by_name, sorted(usable))
        return self.index[1:]

    def find(self, brand, material, kind=None, alias=None):
        """ID of the database entry for BRAND's MATERIAL: exact name, then
        BRAND's ALIAS, then the brand's entry for the base material (KIND, else
        MATERIAL's first word), then Generic's by name, then a Generic or QIDI
        entry of that type."""
        entries, by_name, names = self._find_index()
        brand = self.catalog.get("brand_aliases", {}).get(brand.lower(), brand)
        base = kind or (material.split()[0] if material else "")
        aliases = ("%s %s" % (brand, alias),) if alias else ()
        for name in ("%s %s" % (brand, material),) + aliases + ("%s %s" % (brand, base), "Generic %s" % (base,)):
            if name.lower() in by_name:
                return name, by_name[name.lower()][1]["filament_id"]
        for vendor in ("Generic", "QIDI"):
            for name in names:
                entry = entries[name]
                if entry.get("filament_vendor") == vendor and str(entry.get("type", "")).upper() == base.upper():
                    return name, entry["filament_id"]
        return None, None

    def match(self, decoded):
        """(name, ID) of the entry a decoded vendor tag sets, as find gives
        them, or (None, None)."""
        name, filament_id = self.find(decoded.brand, decoded.material, decoded.kind, decoded.alias)
        if filament_id is None and decoded.kind:
            name, filament_id = self.find(decoded.brand, decoded.kind)  # e.g. Bambu's filament type
        return name, filament_id

    def name_for(self, filament_id):
        return next((name for name, entry in self.entries().items()
                     if hasattr(entry, "get") and entry.get("filament_id") == filament_id), None)

    def id_for(self, name):
        entry = self.entries().get(name)
        filament_id = entry.get("filament_id") if hasattr(entry, "get") else None
        return filament_id if is_filament_id(filament_id) else None


# What read_tag found: the select status and ident; the tag type ("mifare_classic", "type2", or "sak_xx") and layout
# (a decoded format, "qidi", "read_failed", "locked", "unknown", or "unsupported"); the decoded vendor tag, or a QIDI
# block with its name field; the data a report keeps; and the page whose read failed.
TagRead = collections.namedtuple("TagRead", "status ident tag layout decoded block name data page blank",
                                 defaults=(None,) * 7 + (False,))


class TagCard:
    """A reader's view of one tag: _select, _login, and _read16 drive the reader, and read_tag walks the tag
    the same way on every reader, the Box's and vo_usb_tag_reader's."""

    def _select(self):
        """(1, ident) with the tag selected, or (another status, anything)."""
        raise NotImplementedError

    def _login(self, ident, block, key, key_type=0x60):
        """MIFARE Classic login to BLOCK with KEY as key A (0x60) or B (0x61); True when it opens."""
        raise NotImplementedError

    def _read16(self, block):
        """16 bytes from BLOCK (MIFARE Classic) or from page BLOCK on (NFC Type 2), or None."""
        raise NotImplementedError

    def _reselect(self):
        """Select the tag again after exchanging with it. A tag left active
        (logged in, or after GET_VERSION) drops the first wake-up to idle and
        answers the second; a tag left idle answers the first."""
        status, ident = self._select()
        if status != 1:
            status, ident = self._select()
        return status, ident

    def _creality_area(self, ident):
        """Blocks 4-6 of a tag opened with Creality's key from its UID, as key A
        or key B, and the tag's ident; (None, ident) when neither opens it."""
        key = creality_key(uid_bytes(ident))
        for key_type in (0x60, 0x61):
            status, ident = self._reselect()
            if status != 1:
                return None, ident
            if self._login(ident, 4, key, key_type):
                return self._classic_blocks((4, 5, 6)), ident
        return None, ident

    def _sector_login(self, ident, block, keys):
        """Log in to BLOCK's sector with the first of KEYS that opens it. The
        first try goes to the tag as it is; a refused login leaves the tag
        idle, so each later try selects it again. Returns the ident or None."""
        for attempt, key in enumerate(keys):
            if attempt:
                status, ident = self._select()
                if status != 1:
                    return None
            if self._login(ident, block, key):
                return ident
        return None

    def _keyed_blocks(self, ident, keys, wanted, spare=()):
        """Blocks WANTED from the selected tag, a Bambu Lab or a Snapmaker one, whose sectors open with KEYS derived
        from its UID. Each sector opens with its key, tried again from a fresh select in case the reader can't switch
        sectors with Crypto1 on, and then with a key of SPARE, as the default key of copies on blank tags. Returns
        (blocks, None), (None, "locked") when no key opens the first sector, or (None, "lost") when the tag left the
        field mid-read."""
        blocks, sector = {}, None
        for block in wanted:
            if block // 4 != sector:
                sector = block // 4
                ident = self._sector_login(ident, block, (keys[sector], keys[sector]) + tuple(spare))
                if ident is None:
                    return None, "lost" if blocks else "locked"
            data = self._read16(block)
            if data is None:
                return None, "lost"
            blocks[block] = data
        return blocks, None

    def _classic_blocks(self, blocks):
        """BLOCKS read in the logged-in sector, joined, or None."""
        out = b""
        for block in blocks:
            data = self._read16(block)
            if data is None:
                return None
            out += data
        return out

    def _type2_pages(self, first, count):
        memory = bytearray()
        for page in range(first, first + count, 4):
            chunk = self._read16(page)
            if chunk is None:
                return bytes(memory), page
            memory += chunk
        return bytes(memory[:count * 4]), None

    def _type2_rest(self, memory):
        """MEMORY (pages 4..) read on to the end of its NDEF message when that
        is JSON running past it, up to an NTAG216's last user page. Returns
        (memory, None) or (memory read so far, the page whose read failed)."""
        end = min(ndef_json_end(memory) or 0, TYPE2_USER_END)
        if end <= len(memory):
            return memory, None
        more, failed = self._type2_pages(4 + len(memory) // 4, (end - len(memory) + 3) // 4)
        return memory + more, failed

    def read_tag(self, catalog):
        """Select the tag and read it by its type: a TagRead."""
        status, ident = self._select()
        if status != 1:
            return TagRead(status, ident)
        sak = tag_sak(ident)
        if sak & 0x08:
            block = blank = None
            if self._sector_login(ident, 4, QIDI_KEYS):
                area = self._classic_blocks((4, 5, 6))
                if area is not None:
                    block, blank = area[:16], not area.strip(b"\0")
                    if qidi_block_valid(block) and not text_block(block):
                        return TagRead(1, ident, "mifare_classic", "qidi", block=block,
                                       name=decode_name_field(area[16:48]))
                    decoded = decode_creality(area, catalog)  # a copy left with the default key
                    if decoded:
                        return TagRead(1, ident, "mifare_classic", decoded.layout, decoded,
                                       data={"blocks_4_6": area.hex()})
                # The tag is still selected: try it as a Bambu tag below.
            else:
                # The refused login left the tag idle. Creality tags open with a key from the UID.
                area, ident = self._creality_area(ident)
                decoded = area and decode_creality(area, catalog)
                if decoded:
                    return TagRead(1, ident, "mifare_classic", decoded.layout, decoded,
                                   data={"blocks_4_6": area.hex()})
                status, ident = self._reselect()
                if status != 1:
                    return TagRead(1, ident, "mifare_classic", "read_failed")
            blocks, failure = self._keyed_blocks(ident, bambu_keys(uid_tail(ident)), BAMBU_BLOCKS, (DEFAULT_KEY,))
            if failure == "lost":
                return TagRead(1, ident, "mifare_classic", "read_failed")
            decoded = blocks and decode_bambu(blocks, catalog)
            if decoded:
                return TagRead(1, ident, "mifare_classic", decoded.layout, decoded,
                               data={"blocks": {str(b): blocks[b].hex() for b in BAMBU_BLOCKS}})
            if block is None and blocks is None:
                # No key of QIDI's, Creality's, or Bambu Lab's opens it. Snapmaker U1 tags open with keys of their own.
                status, ident = self._reselect()
                if status != 1:
                    return TagRead(1, ident, "mifare_classic", "read_failed")
                blocks, failure = self._keyed_blocks(ident, snapmaker_keys(uid_bytes(ident)), SNAPMAKER_BLOCKS)
                if failure == "lost":
                    return TagRead(1, ident, "mifare_classic", "read_failed")
                decoded = blocks and decode_snapmaker(blocks)
                if decoded:
                    return TagRead(1, ident, "mifare_classic", decoded.layout, decoded,
                                   data={"blocks": {str(b): blocks[b].hex() for b in SNAPMAKER_BLOCKS}})
                if blocks is None:
                    return TagRead(1, ident, "mifare_classic", "locked", data={})
            return TagRead(1, ident, "mifare_classic", "unknown", data={"block_4": (block or blocks[4]).hex()},
                           blank=bool(blank))
        if sak & 0x7F:
            return TagRead(1, ident, "sak_%02x" % (sak,), "unsupported", data={})
        memory, failed = self._type2_pages(4, TYPE2_PAGE_COUNT)
        if failed is None:
            memory, failed = self._type2_rest(memory)
        if failed is not None:
            return TagRead(1, ident, "type2", "read_failed", page=failed)
        decoded = decode_type2(memory, catalog)
        data = {"first_page": 4, "pages": memory.hex()}
        if decoded is not None:
            return TagRead(1, ident, "type2", decoded.layout, decoded, data=data)
        if qidi_block_valid(memory[:16]):
            return TagRead(1, ident, "type2", "qidi", block=memory[:16], name=decode_name_field(memory[16:48]))
        return TagRead(1, ident, "type2", "unknown", data=data, blank=type2_blank(memory))


class TagReader(TagCard):
    """One Box reader: answers QIDI's fm17550_read_card_cb queries and reads
    tags for reports. A reactor mutex keeps the two from interleaving."""

    def __init__(self, owner, name, rfid, select, transceive, original):
        self.owner, self.name, self.rfid = owner, name, rfid
        self.select, self.transceive, self.original = select, transceive, original
        self.mutex = owner.reactor.mutex()
        self.last, self.last_tag = {}, {}  # latest poll, and latest poll that found a tag
        # QIDI's polls so far, and the latest one's tag (None without one) as the hash of its UID and the UID as
        # hex, for BoxRfid's read sessions; kept out of the status.
        self.polls, self.uid, self.uid_hex = 0, None, None
        self.answered = False  # the latest poll answered QIDI with a block, which its confirmation counts
        self.blank = False  # the latest poll's tag is blank
        self.read_polls = []  # the current slot read's earlier polls, (tag, blank) each, from BoxRfid's session
        # The format of the block the latest poll gave QIDI, None without one or from QIDI's own read.
        self.layout = None
        self.followed = False  # BoxRfid follows this reader's slot reads

    def _select(self):
        params = self.select.send([self.rfid.oid])
        return params["status"], bytes(params["data"])

    def _xfer(self, command, timeout, frame):
        params = self.transceive.send([self.rfid.oid, bytes([command, timeout]) + frame])
        data = bytes(params["data"])
        if len(data) < 4:
            return False, 0, b""
        bits = data[2] | data[3] << 8
        return params["status"] == 1, data[1], data[4:4 + (bits + 7) // 8]

    def _login(self, ident, block, key, key_type=0x60):
        """MIFARE Classic login to BLOCK with KEY as key A (0x60) or B (0x61);
        True when Crypto1 is on."""
        ok, status2, _ = self._xfer(MFAUTHENT_CMD, 2, bytes([key_type, block]) + key + uid_tail(ident))
        return ok and bool(status2 & 0x08)

    def _read16(self, block):
        ok, _, data = self._xfer(TRANSCEIVE_CMD, 3, bytes([0x30, block]))
        return data[:16] if ok and len(data) >= 16 else None

    def _ack(self, frame):
        """Send a write frame; the tag answers a 4-bit ACK (0x0A). Returns
        (acked, the reader's raw answer for the test report)."""
        params = self.transceive.send([self.rfid.oid, bytes([TRANSCEIVE_CMD, WRITE_TIMEOUT]) + frame])
        data = bytes(params["data"])
        if len(data) < 4:
            return False, "no answer"
        error, bits = data[0], data[2] | data[3] << 8
        acked = bits == 4 and len(data) > 4 and data[4] & 0x0F == 0x0A
        return acked, "error=%02x bits=%d data=%s" % (error, bits, data[4:].hex() or "-")

    def report_info(self):
        mcu = self.rfid.mcu
        return {"reader": self.name, "box_mcu": mcu.get_name(), "box_firmware": mcu.get_status().get("mcu_version")}

    def _empty(self, status, oid):
        # QIDI's firmware sends no data with status 0 and 16 bytes otherwise.
        return {"oid": oid, "status": status, "data": b"" if status == 0 else bytes(16)}

    def _record(self, **info):
        self.last = dict(info, time=self.owner.reactor.monotonic())
        if info.get("tag"):
            self.last_tag = self.last

    def send(self, data, *args, **kwargs):
        oid = data[0]
        with self.mutex:
            self.polls += 1
            self.uid = self.uid_hex = self.profile_block = self.layout = None
            self.blank = self.answered = False
            try:
                answer = self._read(oid)
                self.answered = answer["status"] == 1
                if answer["status"] == 1 and any(answer["data"]):
                    self.profile_block, self.layout = answer["data"], self.last.get("layout")
                return answer
            except Exception:
                self.uid = self.uid_hex = self.layout = None
                logging.exception("vo_box_rfid: %s read failed; using QIDI's read", self.name)
                answer = self.original.send(data, *args, **kwargs)
                self.answered = answer["status"] == 1
                return answer

    def spool_profile(self):
        """Use the block accepted for this read, never the slot's previous settings."""
        block = self.profile_block
        if not block or not block[2] >> 4:
            return None  # original numeric QIDI codes have no profile ID
        database = self.owner.database
        name = database.name_for(block_id(block))
        if not name:
            return None
        entry = database.entries().get(name, {})
        brand = self.last.get("brand") or entry.get("filament_vendor")
        return {"vendor": brand, "material": entry.get("type"), "colors": block_colors(block),
                "name": self.last.get("material") or name, "format": self.last.get("layout")}

    def _read(self, oid):
        read = self.read_tag(self.owner.catalog)
        if read.status != 1:
            self._record(tag=None, status=read.status)
            return self._empty(read.status, oid)
        ident = read.ident
        self.uid, self.uid_hex = tag_id(ident), uid_bytes(ident).hex().upper()
        if read.layout == "read_failed":
            # The tag left the field mid-read: answer "no tag" so QIDI keeps polling
            # instead of ending the read as an unrecognized label.
            page = {} if read.page is None else {"page": read.page}
            self._record(tag=read.tag, layout="read_failed", **page)
            return self._empty(0, oid)
        if read.decoded is not None:
            return self._answer(oid, ident, read.tag, read.decoded, read.data)
        if read.block is not None:
            area = self.owner.waiting_write(_stepper_slot(getattr(self.rfid, "stepper", None)), self.uid)
            if area is not None and read.block != area.data[:16]:
                # A write of the answer stopped partway, and QIDI would take the part as the tag's block: write it
                # again, or answer no tag so QIDI keeps polling until it comes past.
                return self._write_waiting(oid, self.uid) or self._empty(0, oid)
            self._record(tag=read.tag, layout="qidi", name=read.name)
            return {"oid": oid, "status": 1, "data": self.owner.named(read.block, read.name)}
        if read.blank:
            self.blank = True
            answer = self._write_waiting(oid, self.uid)
            if answer is not None:
                return answer
        self._record(tag=read.tag, layout=read.layout, **({"blank": True} if read.blank else {}))
        self.owner.capture(self, ident, read.data, read.layout)
        return self._empty(1, oid)

    def _write_waiting(self, oid, tag):
        """Write the filament answered for blank TAG when this read is of its slot and the tag came past the
        reader in it, and answer QIDI with the written block. A tag that leaves mid-write answers no tag, so QIDI
        keeps polling and the write waits for its next pass. None when nothing waits, or the write didn't take."""
        slot = _stepper_slot(getattr(self.rfid, "stepper", None))
        area = self.owner.waiting_write(slot, tag)
        if area is None or not came_past(self.read_polls, tag):
            return None
        status, ident = self._reselect()
        if status != 1 or tag_id(ident) != tag:
            return self._empty(0, oid)
        result = self.write(ident, area)
        self.owner.tag_written(slot, result)
        if result.get("lost"):
            return self._empty(0, oid)
        if not (result["written"] and result["verified"]):
            return None
        self._record(tag="mifare_classic" if tag_sak(ident) & 0x08 else "type2", layout="qidi", name=area.name)
        return {"oid": oid, "status": 1, "data": area.data[:16]}

    def _answer(self, oid, ident, tag, decoded, data):
        """QIDI v1 block for a decoded vendor tag's database entry."""
        name, filament_id = self.owner.database.match(decoded)
        colors = decoded.colors
        self._record(tag=tag, layout=decoded.layout, brand=decoded.brand, material=decoded.material,
                     colors=colors, filament=name, filament_id=filament_id)
        if filament_id is None:
            self.owner.capture(self, ident, data, "no_database_entry")
            return self._empty(1, oid)
        return {"oid": oid, "status": 1, "data": qidi_block(filament_id, colors)}

    def inspect(self, ident, size=WRITE_AREA, openspool=False):
        """What the selected tag holds and whether SIZE bytes from MIFARE block 4
        or NTAG page 4, an OPENSPOOL record when true, may be written to it.
        Leaves the tag in any state; select it again before using it."""
        sak = tag_sak(ident)
        if sak & 0x08:
            info = {"type": "mifare_classic"}
            if openspool:
                return dict(info, layout="unsupported", writable=False, refusal="openspool_tag",
                            reason="is a MIFARE Classic tag; OpenSpool needs an NTAG215 or NTAG216")
            if not self._sector_login(ident, 4, QIDI_KEYS):
                area, ident = self._creality_area(ident)
                decoded = area is not None and decode_creality(area, self.owner.catalog)
                if decoded:
                    return self._vendor(info, decoded)
                # Valve Oil UI and the VO screen show a reason after "The tag" unless they have a message of their
                # own for the layout, as they do for Bambu Lab's, so Snapmaker's takes the form the vendor tags' do.
                for layout, keys, uid_of, reason in (("bambu", bambu_keys, uid_tail, "a Bambu Lab tag"),
                                                     ("snapmaker", snapmaker_keys, uid_bytes, "holds Snapmaker data")):
                    status, ident = self._reselect()
                    if status == 1 and self._login(ident, 4, keys(uid_of(ident))[1]):
                        return dict(info, layout=layout, writable=False, reason=reason)
                return dict(info, layout="locked", writable=False, reason="locked: the default key doesn't open it")
            area = self._classic_blocks((4, 5, 6))
            if area is None:
                return dict(info, layout="read_failed", writable=False, reason="the tag left the field")
            if text_block(area[:16]):
                return dict(info, layout="bambu", writable=False, reason="a copy of a Bambu Lab tag")
            decoded = decode_creality(area, self.owner.catalog)
            if decoded:
                return self._vendor(info, decoded)
            return self._classify(info, area, area[:16].strip(b"\0") == b"" and not area[16:].strip(b"\0"))
        if sak & 0x7F:
            return {"type": "sak_%02x" % (sak,), "layout": "unsupported", "writable": False,
                    "reason": "not a MIFARE Classic or NFC Type 2 tag"}
        ok, _, version = self._xfer(TRANSCEIVE_CMD, 3, b"\x60")
        pages = NTAG_PAGES.get(version[6]) if ok and len(version) >= 8 else None
        info = {"type": {45: "ntag213", 135: "ntag215", 231: "ntag216"}.get(pages, "type2")}
        status, ident = self._reselect()
        if status != 1:
            return dict(info, layout="read_failed", writable=False,
                        reason="the tag left the field (select after GET_VERSION)")
        memory, failed = self._type2_pages(0, 4 + TYPE2_PAGE_COUNT)
        if failed is None:
            user, failed = self._type2_rest(memory[16:])
            memory = memory[:16] + user
        config = None
        if failed is None and pages in NTAG_CFG0:
            # The dynamic lock bytes, CFG0 (AUTH0 is its byte 3), CFG1, and PWD, which reads as zeros.
            config, failed = self._type2_pages(NTAG_CFG0[pages] - 1, 4)
            failed = None if failed is None else NTAG_CFG0[pages] - 1
        if failed is not None:
            return dict(info, layout="read_failed", writable=False,
                        reason="the tag left the field (read of page %d)" % (failed,))
        user = memory[16:]
        decoded = decode_type2(user, self.owner.catalog)
        if decoded and decoded.layout != "openspool":
            return self._vendor(info, decoded)
        if memory[10] & 0xF0 or memory[11]:
            return dict(info, layout="locked", writable=False, reason="lock bits are set on pages 4-15")
        if config is not None and size > WRITE_AREA and config[0:3].strip(b"\0"):
            return dict(info, layout="locked", writable=False, reason="lock bits are set past page 15")
        if config is not None and config[7] < 4 + -(-size // 4):
            return dict(info, layout="locked", writable=False,
                        reason="password protected from page %d" % (config[7],))
        info = self._vendor(info, decoded) if decoded else self._classify(info, user[:WRITE_AREA], type2_blank(user))
        if openspool and info["writable"]:
            # The capability container (page 3) gives the NDEF area's size in 8-byte units.
            if pages is None or memory[12] != 0xE1 or memory[14] * 8 < size:
                return dict(info, writable=False, refusal="openspool_tag",
                            reason="has no room for an OpenSpool record; use an NTAG215 or NTAG216")
        return info

    def _vendor(self, info, decoded):
        """A tag holding vendor data: never written, except OpenSpool data,
        which operators write themselves."""
        name, filament_id = self.owner.database.match(decoded)
        if decoded.layout == "openspool":
            return dict(info, layout="openspool", writable=True, brand=decoded.brand, material=decoded.material,
                        colors=decoded.colors, sets_id=filament_id, sets_name=name)
        brand = {"opentag3d": "OpenTag3D", "tigertag": "TigerTag", "snapmaker": "Snapmaker"}.get(
            decoded.layout, decoded.brand)
        return dict(info, layout=decoded.layout, writable=False, colors=decoded.colors,
                    reason="holds %s data" % (brand,), sets_id=filament_id, sets_name=name)

    def _classify(self, info, area, blank):
        block, name = area[:16], decode_name_field(area[16:48])
        if blank:
            return dict(info, layout="blank", writable=True)
        if name is None and area[16:48].strip(b"\0"):
            return dict(info, layout="unknown", writable=False, reason="holds data this tool doesn't write over",
                        data=area.hex())
        if qidi_legacy_block(block):
            return dict(info, layout="qidi_legacy", writable=True, material_code=block[0], color_code=block[1])
        if qidi_block_valid(block) and not text_block(block) and block[2] >> 4:
            sets = bytes(self.owner.named(block, name))
            return dict(info, layout="qidi+name" if name else "qidi", writable=True,
                        filament_id=block_id(block), name=name, colors=block_colors(block),
                        sets_id=block_id(sets), sets_name=self.owner.database.name_for(block_id(sets)))
        return dict(info, layout="unknown", writable=False, reason="holds data this tool doesn't write over",
                    data=area.hex())

    def _write_area(self, tag, mifare, size):
        """Read back SIZE bytes from the write area of the tag TAG; None when it
        isn't in the field."""
        status, ident = self._reselect()
        if status != 1 or tag_id(ident) != tag:
            return None
        if mifare:
            if not self._sector_login(ident, 4, QIDI_KEYS):
                return None
            return self._classic_blocks((4, 5, 6))
        memory, failed = self._type2_pages(4, size // 4)
        return memory if failed is None else None

    def write(self, ident, area):
        """Write AREA (TagData) to the selected tag when inspect allows it,
        then read it back from a fresh select."""
        tag, mifare = tag_id(ident), bool(tag_sak(ident) & 0x08)
        openspool = area.layout == "openspool"
        info = dict(self.inspect(ident, len(area.data), openspool), tag=tag)
        lost = dict(info, written=False, verified=False, lost=True, reason="the tag left the field")
        if info["layout"] == "read_failed":
            return lost
        if not info["writable"]:
            return dict(info, written=False, verified=False)
        status, ident = self._reselect()
        if status != 1 or tag_id(ident) != tag:
            return lost
        data, acks = area.data, []
        if mifare:
            ident = self._sector_login(ident, 4, QIDI_KEYS)
            if ident is None:
                return lost
            for i, block in enumerate((4, 5, 6)):
                acks.append(self._ack(bytes([0xA0, block])))
                acks.append(self._ack(data[16 * i:16 * i + 16]))
        else:
            pages = list(range(4, 4 + len(data) // 4))
            if openspool:
                # Page 4 holds the message's length: empty it first and write it last, so a tag
                # that leaves mid-write reads as blank, which a write may take, until the last page.
                acks.append(self._ack(b"\xa2\x04" + NDEF_EMPTY))
                pages = pages[1:] + pages[:1]
            for page in pages:
                acks.append(self._ack(bytes([0xA2, page]) + data[4 * page - 16:4 * page - 12]))
        readback = self._write_area(tag, mifare, len(data))
        verified = readback == data
        result = dict(info, written=True, verified=verified, acked=sum(ok for ok, _ in acks),
                      frames=len(acks), acks=[text for _, text in acks])
        if readback is None:
            result["reason"] = "the tag left the field before the read-back"
        elif not verified:
            result.update(reason="the read-back differs", readback=readback.hex())
        elif openspool:
            decoded = decode_openspool(readback)
            filament_id = decoded and self.owner.database.match(decoded)[1]
            result["reads_as"] = filament_id and self.owner.database.name_for(filament_id)
        return result

    def full_read(self, ident):
        """Everything a report needs from the selected tag."""
        sak = tag_sak(ident)
        if sak & 0x08:
            sectors = {}
            keys = bambu_keys(uid_tail(ident))
            snapmaker = snapmaker_keys(uid_bytes(ident))
            creality = creality_key(uid_bytes(ident))
            for sector in range(16):
                candidates = [(name, key, 0x60) for name, key in
                              PUBLIC_KEYS + (("bambu", keys[sector]), ("snapmaker", snapmaker[sector]))]
                candidates += [("creality", creality, 0x60), ("creality_b", creality, 0x61)]
                for name, key, key_type in candidates:
                    status, ident = self._reselect()  # the last sector's read left the tag logged in
                    if status != 1 or not self._login(ident, sector * 4, key, key_type):
                        continue
                    blocks = []
                    for block in range(sector * 4, sector * 4 + 4):
                        ok, _, data = self._xfer(TRANSCEIVE_CMD, 3, bytes([0x30, block]))
                        blocks.append(data[:16].hex() if ok else None)
                    if sector == 0 and blocks[0]:
                        blocks[0] = "00" * 5 + blocks[0][10:]  # UID and BCC
                    sectors[sector] = {"key_a": name, "blocks": blocks}
                    break
            report = {"tag": "mifare_classic", "readable_sectors": sectors}

            def blocks_of(wanted):
                """WANTED blocks, each read whole, or None when one is missing."""
                found = {block: bytes.fromhex(sectors[block // 4]["blocks"][block % 4] or "")
                         for block in wanted if block // 4 in sectors}
                return found if len(found) == len(wanted) and all(len(b) == 16 for b in found.values()) else None

            found = blocks_of(BAMBU_BLOCKS)
            decoded = found and decode_bambu(found, self.owner.catalog)
            if not decoded:
                found = blocks_of(SNAPMAKER_BLOCKS)
                decoded = found and decode_snapmaker(found)
            sector_1 = sectors.get(1, {}).get("blocks", [None] * 4)[:3]
            if not decoded and all(sector_1):
                decoded = decode_creality(bytes.fromhex("".join(sector_1)), self.owner.catalog)
            if decoded:
                report["decoded"] = {"format": decoded.layout, "brand": decoded.brand,
                                     "material": decoded.material, "colors": decoded.colors}
            if decoded or any(sector["key_a"] == "bambu" for sector in sectors.values()):
                for block in BAMBU_PRIVATE_BLOCKS:
                    if sectors.get(block // 4, {}).get("blocks", [None] * 4)[block % 4]:
                        sectors[block // 4]["blocks"][block % 4] = "00" * 16
            return report
        if sak & 0x7F:
            return {"tag": "sak_%02x" % (sak,)}
        ok, _, version = self._xfer(TRANSCEIVE_CMD, 3, b"\x60")
        count = NTAG_PAGES.get(version[6], 16) if ok and len(version) >= 8 else 16
        status, ident = self._reselect()
        memory, failed = self._type2_pages(0, count)
        memory = bytes(9) + memory[9:] if len(memory) >= 9 else memory  # UID and BCC bytes
        report = {"tag": "type2", "get_version": version.hex() if ok else None,
                  "first_page": 0, "pages": memory.hex()}
        if failed is not None:
            report["unreadable_from_page"] = failed
        decoded = len(memory) >= 16 + TYPE2_PAGE_COUNT * 4 and decode_type2(memory[16:], self.owner.catalog)
        if decoded:
            report["decoded"] = {"format": decoded.layout, "brand": decoded.brand,
                                 "material": decoded.material, "colors": decoded.colors}
        return report


def tag_sak(ident):
    """SAK of the tag: the last cascade level's, without the cascade bit (0x04)."""
    return next((ident[17 + i] for i in range(3) if not ident[17 + i] & 0x04), ident[19])


def uid_bytes(ident):
    """The tag's whole UID: each cascade level's four bytes, without the
    cascade tag (0x88) of levels that continue."""
    levels = next((i + 1 for i in range(3) if not ident[17 + i] & 0x04), 3)
    out = b""
    for i in range(levels):
        part = bytes(ident[2 + 5 * i:6 + 5 * i])
        out += part[1:] if i < levels - 1 else part
    return out


def uid_tail(ident):
    """The four UID bytes a MIFARE Classic login uses: the last cascade level's."""
    level = next((i for i in range(3) if not ident[17 + i] & 0x04), 0)
    return ident[2 + 5 * level:6 + 5 * level]


def tag_id(ident):
    """Short hash of the tag's UID, to tell tags apart without showing the UID."""
    levels = next((i + 1 for i in range(3) if not ident[17 + i] & 0x04), 3)
    return hashlib.sha256(bytes(ident[2:2 + 5 * levels])).hexdigest()[:8]


def ident_for(uid, sak):
    """The 20-byte select answer a Box reader gives for a tag with UID and SAK: ATQA, each cascade level's
    four bytes and BCC (the cascade tag 0x88 starting each level that continues), and each level's SAK. Another
    reader builds it so tag_id, uid_tail, tag_sak, and redacted_ident read its tags as the Box's. None for a UID
    that isn't 4, 7, or 10 bytes."""
    uid = bytes(uid)
    split = {4: (uid,), 7: (b"\x88" + uid[:3], uid[3:]), 10: (b"\x88" + uid[:3], b"\x88" + uid[3:6], uid[6:])}
    levels = split.get(len(uid))
    if levels is None:
        return None
    body = b"".join(part + bytes([part[0] ^ part[1] ^ part[2] ^ part[3]]) for part in levels)
    saks = bytes([0x04] * (len(levels) - 1) + [sak & 0xFB])
    atqa = {1: b"\x04\x00", 2: b"\x44\x00", 3: b"\x84\x00"}[len(levels)]
    return atqa + body.ljust(15, b"\0") + saks.ljust(3, b"\0")


def slot_label(slot):
    return "%d%s" % (slot // 4 + 1, "ABCD"[slot % 4])


def moved_blank_tag(polls, quiet=BLANK_MOVED_POLLS):
    """The blank tag that came past the reader in a slot read's POLLS, (tag, blank) for each poll: one away from the
    reader for the first or the last QUIET polls, and for at least half the polls. The other slot's spool doesn't
    turn, so its tag is at the reader for most polls, missing only some it fails to answer, or not at all. None
    without one such tag, or with two."""
    if len(polls) < 2 * quiet:
        return None
    moved = {tag for tag, blank in polls if tag and blank and (
        all(seen != tag for seen, _ in polls[:quiet]) or all(seen != tag for seen, _ in polls[-quiet:]))
        and 2 * sum(seen != tag for seen, _ in polls) >= len(polls)}
    return moved.pop() if len(moved) == 1 else None


def came_past(polls, tag, quiet=BLANK_MOVED_POLLS):
    """TAG was away from the reader for QUIET polls in a row among a slot read's POLLS, (tag, blank) each, so it
    turns with the spool being read."""
    away = 0
    for seen, _ in polls:
        away = 0 if seen == tag else away + 1
        if away >= quiet:
            return True
    return False


def _stepper_slot(stepper):
    """The slot number of QIDI's box_stepper object (stepper_name 'slotN'), or None."""
    name = getattr(stepper, "stepper_name", None)
    if isinstance(name, str) and name.startswith("slot") and name[4:].isdigit() and int(name[4:]) < 16:
        return int(name[4:])
    return None


def redacted_ident(ident):
    """ATQA, UID length, and SAKs; never UID bytes."""
    levels = next((i + 1 for i in range(3) if not ident[17 + i] & 0x04), 3)
    return {"atqa": ident[0:2].hex(), "uid_bytes": {1: 4, 2: 7, 3: 10}[levels],
            "sak": ident[17:17 + levels].hex()}


class BoxRfid:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.catalog = CATALOG
        start_args = self.printer.get_start_args()
        config_file = start_args.get("config_file")
        printer_data = os.path.dirname(os.path.dirname(config_file)) if config_file else None
        self.skip_marker = config.get("skip_marker", os.path.join(printer_data, SKIP_INIT_READ) if printer_data else None)
        self.boot_id_path = config.get("boot_id_path", BOOT_ID)
        self.init_read = False
        limit = config.getsection("extruder").getfloat("max_temp", None) if config.has_section("extruder") else None
        self.database = FilamentDatabase(self.printer, config.get("database_dir", DATABASE_DIR), self.catalog, limit)
        log_file = start_args.get("log_file")
        self.report_dir = config.get("report_dir", os.path.dirname(log_file) if log_file else "/tmp")
        self.readers = {}
        self.captured = set()
        self.last_report = None
        self.job = {"run": 0, "running": False}
        # Blank tags by slot: {"tag": hash} until answered, then also "filament", "colors", and "name".
        self.blank_tags, self.ignored_blank_tags, self.blank_watch = {}, [], None
        self.unconfirmed_writes = set()  # slots whose tag was written, or began to be, but not read back
        self.rereads = {}  # slot: the reads started after a write that wasn't read back
        self.slot_tags = {}  # slot: {"format", "loaded"}, as TAGGED_SLOTS keeps it
        self.tag_inlets = {}  # slot in slot_tags: its inlet sensor at the last look
        self.inlets_seen = {}
        self.printer.register_event_handler("klippy:connect", self._guard_init_read)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_REPORT", self.cmd_VO_BOX_RFID_REPORT,
            desc="Read the spool tag in a QIDI Box slot into a shareable report")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_WRITE", self.cmd_VO_BOX_RFID_WRITE,
            desc="Write a filament to the spool tag in a QIDI Box slot")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_BLANK_TAG", self.cmd_VO_BOX_RFID_BLANK_TAG,
            desc="Set a QIDI Box slot whose spool has a blank tag, and write the tag as it next comes past")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_SCAN", self.cmd_VO_BOX_RFID_SCAN,
            desc="Turn the spool on an empty QIDI Box slot until its tag comes past, and read it")
        self.printer.lookup_object("gcode").register_command(
            "VO_BOX_RFID_TEST", self.cmd_VO_BOX_RFID_TEST,
            desc="Test tool: scan a QIDI Box reader's tags, or write a filament to a tag")

    def _guard_init_read(self):
        gcode = self.printer.lookup_object("gcode")
        controller = self.printer.lookup_object("multi_color_controller", None)
        if not all(hasattr(controller, attr) for attr in ("save_vars", "box_adapter")):
            return
        original = gcode.register_command(INIT_READ, None)
        if original is None:
            return

        def started():
            return controller.save_vars is not None and controller.box_adapter is not None

        def run(gcmd):
            boxes = getattr(controller.box_adapter, "box_count", 0)
            if boxes:
                gcmd.respond_info("QIDI's start-up Box RFID read is running. Klipper stays busy until it finishes, "
                                  "about 30 s for each slot with filament whose tag it can't read.")
            start = self.reactor.monotonic()
            left_out = self._leave_out_untagged(gcmd)
            self.init_read = True
            try:
                return original(gcmd)
            finally:
                self.init_read = False
                self._restore_slot_reads(left_out)
                if boxes:
                    gcmd.respond_info("QIDI's start-up Box RFID read finished after %.0f s."
                                      % (self.reactor.monotonic() - start,))

        def cmd_INIT_RFID_READ(gcmd):
            if self._install_running():
                logging.info("vo_box_rfid: a Valve Oil install is running; %s left out", INIT_READ)
                gcmd.respond_info("Valve Oil is installing, so QIDI's start-up Box RFID read is skipped. "
                                  "It runs at the next Klipper start.")
                return None
            if started():
                return run(gcmd)
            logging.info("vo_box_rfid: %s ran before QIDI's Box controller was ready; waiting for it", INIT_READ)
            deadline = self.reactor.monotonic() + INIT_READ_WAIT

            def retry(eventtime):
                if self.printer.is_shutdown():
                    return self.reactor.NEVER
                if started():
                    gcode.run_script(INIT_READ)
                    logging.info("vo_box_rfid: %s ran once QIDI's Box controller was ready", INIT_READ)
                elif eventtime < deadline:
                    return eventtime + INIT_READ_POLL
                else:
                    logging.info("vo_box_rfid: QIDI's Box controller still wasn't ready; %s left out", INIT_READ)
                return self.reactor.NEVER
            # vo-actor: INIT_RFID_READ at Klipper start; runs it once QIDI's Box controller is ready, for up to 60 s,
            # and not after a shutdown.
            self.reactor.register_timer(retry, self.reactor.monotonic() + INIT_READ_POLL)
        gcode.register_command(INIT_READ, cmd_INIT_RFID_READ, desc=getattr(gcode, "gcode_help", {}).get(INIT_READ))

    # ------------------------------------------------- start-up read of untagged slots
    def _variables(self):
        return getattr(self.printer.lookup_object("save_variables", None), "allVariables", None) or {}

    def _tagless_reads(self):
        reads = self._variables().get(TAGLESS_READS)
        if not isinstance(reads, dict):
            return {}
        return {slot: count for slot, count in reads.items()
                if isinstance(slot, int) and 0 <= slot < 16 and isinstance(count, int) and count > 0}

    def _save_variable(self, name, value):
        save_vars = self.printer.lookup_object("save_variables", None)
        if save_vars is None or self._variables().get(name) == value:
            return
        gcode = self.printer.lookup_object("gcode")
        save_vars.cmd_SAVE_VARIABLE(gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE", {"VARIABLE": name, "VALUE": repr(value)}))

    def _save_tagless_reads(self, reads):
        if reads != self._tagless_reads():
            self._save_variable(TAGLESS_READS, dict(sorted(reads.items())))

    def _inlet(self, slot):
        """The slot's inlet sensor (QIDI's r_endstop_state: 0 with filament), or None without one."""
        state = getattr(self.printer.lookup_object("box_stepper slot%d" % (slot,), None), "r_endstop_state", None)
        return state if state in (0, 1) else None

    def _followed(self, slot):
        """True when the slot's reader runs the Valve Oil Box firmware and Valve Oil follows its slot reads."""
        reader = self.readers.get("card_reader_%d" % (slot // 2 + 1))
        return reader is not None and reader.followed

    def _note_read(self, slot, tagged):
        """A slot read, TAGGED when QIDI took a tag from it: a tagless read with filament at the inlet counts toward
        leaving the slot out of the start-up read, and any other read clears the count."""
        reads = self._tagless_reads()
        inlet = self._inlet(slot)
        if not tagged and inlet == 0:
            reads[slot] = min(reads.get(slot, 0) + 1, LEFT_OUT_AFTER)
            self.inlets_seen[slot] = inlet
        else:
            reads.pop(slot, None)
        self._save_tagless_reads(reads)

    def _leave_out_untagged(self, gcmd):
        """Before QIDI's start-up read: hide the slot read of each followed slot whose last reads found no tag and
        that still has its filament, and say which. Returns what _restore_slot_reads puts back."""
        if not self._variables().get("auto_init_detect"):
            return []
        left_out = []
        for slot, count in sorted(self._tagless_reads().items()):
            if count < LEFT_OUT_AFTER or not self._followed(slot):
                continue
            stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,), None)
            if stepper is None or self._inlet(slot) != 0 or not hasattr(stepper, SLOT_READ):
                continue
            own = vars(stepper).get(SLOT_READ) if hasattr(stepper, "__dict__") else None

            def left_out_read(*args, slot=slot):
                # True: QIDI's start-up read stops at the first slot read that returns a false value.
                logging.info("vo_box_rfid: start-up read leaves out slot %s, which read no tag", slot_label(slot))
                return True
            try:
                setattr(stepper, SLOT_READ, left_out_read)
            except (AttributeError, TypeError):
                continue
            left_out.append((stepper, slot, own))
        if left_out:
            gcmd.respond_info("QIDI's start-up Box RFID read leaves out %s. The last reads found no spool tag, and the "
                              "filament hasn't left the slot since. If you changed a spool there with the printer off, "
                              "read its tag from the slot." % (", ".join(slot_label(slot) for _, slot, _ in left_out),))
        return left_out

    def _restore_slot_reads(self, left_out):
        for stepper, slot, own in left_out:
            try:
                if own is None:
                    delattr(stepper, SLOT_READ)
                else:
                    setattr(stepper, SLOT_READ, own)
            except (AttributeError, TypeError):
                logging.exception("vo_box_rfid: slot %s's read couldn't be put back", slot_label(slot))

    def _watch_inlets(self, eventtime):
        try:
            reads = self._tagless_reads()
            for slot in list(self.inlets_seen):
                if slot not in reads:
                    del self.inlets_seen[slot]
            changed = set()
            for slot in reads:
                inlet = self._inlet(slot)
                seen = self.inlets_seen.setdefault(slot, inlet)
                if inlet != seen:
                    changed.add(slot)
            if changed:
                logging.info("vo_box_rfid: %s changed filament; the start-up read reads it again",
                             ", ".join(slot_label(slot) for slot in sorted(changed)))
                self._save_tagless_reads({slot: count for slot, count in reads.items() if slot not in changed})
                for slot in changed:
                    del self.inlets_seen[slot]
        except Exception:
            logging.exception("vo_box_rfid: watching untagged slots' inlets failed")
        try:
            self._watch_slot_tags()
        except Exception:
            logging.exception("vo_box_rfid: watching tagged slots' inlets failed")
        return eventtime + INLET_WATCH

    # ------------------------------------------------- slots read from a tag
    def _load_slot_tags(self):
        """The marks kept from before the restart. Only a followed slot's mark is kept, since no other slot's reads
        are seen to update it."""
        saved = self._variables().get(TAGGED_SLOTS)
        marks = {}
        for slot, mark in (saved.items() if isinstance(saved, dict) else ()):
            if isinstance(slot, int) and 0 <= slot < 16 and self._followed(slot) and isinstance(mark, dict) \
                    and isinstance(mark.get("format"), str) and mark["format"]:
                marks[slot] = {"format": mark["format"], "loaded": mark.get("loaded") is True}
        self.slot_tags, self.tag_inlets = marks, {}
        self._save_slot_tags()

    def _note_slot_tag(self, slot, accepted, layout):
        """A read of SLOT that QIDI accepted a tag from, in LAYOUT, marks the slot's spool tagged; one with none
        unmarks it. LAYOUT is None when QIDI's own read, which takes only QIDI's tags, gave the block."""
        if accepted:
            inlet = self._inlet(slot)
            self.slot_tags[slot] = {"format": layout or "qidi", "loaded": inlet == 0}
            self.tag_inlets[slot] = inlet
        elif self.slot_tags.pop(slot, None) is None:
            return
        self._save_slot_tags()

    def _save_slot_tags(self):
        self._save_variable(TAGGED_SLOTS, {slot: dict(mark) for slot, mark in sorted(self.slot_tags.items())})

    def _watch_slot_tags(self):
        """A marked slot whose filament has been in loses its mark once its inlet clears, as when the filament ran out
        or was taken out, with Klipper off too. A spool read on an empty slot's rollers (VO_BOX_RFID_SCAN) counts as
        in once its inlet goes from clear to filament, and not from a look that only shows filament: QIDI's
        box_stepper starts with r_endstop_state 0 until the Box reports a clear inlet (harness, 2026-12-20, all four
        printers), so an empty slot reads as filament for a moment after each start."""
        changed = False
        for slot in sorted(self.slot_tags):
            mark, inlet = self.slot_tags[slot], self._inlet(slot)
            before, self.tag_inlets[slot] = self.tag_inlets.get(slot), inlet
            if mark["loaded"] and inlet == 1:
                del self.slot_tags[slot]
                changed = True
            elif not mark["loaded"] and before == 1 and inlet == 0:
                mark["loaded"] = changed = True
        for slot in set(self.tag_inlets) - set(self.slot_tags):
            del self.tag_inlets[slot]
        if changed:
            self._save_slot_tags()

    def _install_running(self):
        """True while SKIP_INIT_READ holds this boot's ID; a marker from an earlier boot skips nothing."""
        if not self.skip_marker:
            return False
        try:
            with open(self.skip_marker) as marker, open(self.boot_id_path) as boot:
                held = marker.read().strip()
                return bool(held) and held == boot.read().strip()
        except OSError:
            return False

    def _ready(self):
        for name, rfid in self.printer.lookup_objects("box_rfid"):
            query = getattr(rfid, "fm17550_read_card", None)
            if query is None or isinstance(query, TagReader):
                continue
            try:
                cq = rfid.spi.get_command_queue()
                select = rfid.mcu.lookup_query_command(SELECT[0], SELECT[1], oid=rfid.oid, cq=cq)
                transceive = rfid.mcu.lookup_query_command(TRANSCEIVE[0], TRANSCEIVE[1], oid=rfid.oid, cq=cq)
            except Exception:
                continue  # QIDI's or earlier Valve Oil Box firmware: QIDI's read stays.
            reader = TagReader(self, name.split()[-1], rfid, select, transceive, query)
            rfid.fm17550_read_card = reader
            self.readers[reader.name] = reader
            self._follow_reads(reader)
        logging.info("vo_box_rfid: tag reading on %s", sorted(self.readers) or "no reader (stock Box firmware)")
        self._load_blank_tags()
        try:
            self._load_slot_tags()
        except Exception:
            logging.exception("vo_box_rfid: the slots read from a tag couldn't be loaded")
        if any(reader.followed for reader in self.readers.values()):
            # vo-actor: from klippy:ready, watches every second the inlets of slots whose reads found no tag and of
            # slots read from a tag; it only saves vo_box_tagless_reads and vo_box_tagged_slots.
            self.reactor.register_timer(self._watch_inlets, self.reactor.monotonic())

    def _follow_reads(self, reader):
        """Wrap QIDI's poll timer for READER's slot reads (box_rfid.so, harness 2026-12-03): start_rfid_read(stepper)
        saves the slot's box_stepper as rfid.stepper and the start time as rfid_read_start_time, then registers
        _schedule_rfid_read, looked up on the instance, which polls the reader. Two identical blocks set
        had_get_value, save the slot's filament, and clear read_rfid_timer; a read that runs out clears it with
        had_get_value still False. QIDI keeps the first block through polls that find no tag (harness 2026-12-22, all
        four printers), as when the tag turns past the reader, so only polls that answered with a block confirm.
        Without those names QIDI's read is left as it is and no slot read is reported."""
        rfid = reader.rfid
        schedule = getattr(rfid, "_schedule_rfid_read", None)
        if schedule is None or not all(hasattr(rfid, name) for name in ("read_rfid_timer", "had_get_value")):
            logging.info("vo_box_rfid: %s's slot reads aren't followed; Spoolman spools won't follow its tags",
                         reader.name)
            return
        session = {"start": None, "uids": [], "polls": [], "layout": None}
        reader.followed = True

        def follow(eventtime):
            start = getattr(rfid, "rfid_read_start_time", None)
            if start != session["start"]:
                session.update(start=start, uids=[], polls=[], layout=None)
            slot = _stepper_slot(getattr(rfid, "stepper", None))
            polls = reader.polls
            reader.read_polls = session["polls"]
            result = schedule(eventtime)
            if reader.polls != polls:
                if reader.answered:
                    session["uids"].append((reader.uid, reader.uid_hex))
                session["polls"].append((reader.uid, reader.blank))
                session["layout"] = reader.layout
            if getattr(rfid, "read_rfid_timer", None) is None and slot is not None:
                uids, accepted = session["uids"], getattr(rfid, "had_get_value", False) is True
                polls, layout = session["polls"], session["layout"]
                session.update(start=None, uids=[], polls=[], layout=None)
                try:
                    self._note_slot_tag(slot, accepted, layout)
                except Exception:
                    logging.exception("vo_box_rfid: slot %s's tag check failed", slot_label(slot))
                try:
                    self._note_blank_tag(slot, accepted, polls)
                    self._reread_after_write(slot, accepted)
                except Exception:
                    logging.exception("vo_box_rfid: slot %s's blank tag check failed", slot_label(slot))
                uid, uid_hex = uids[-1] if accepted and len(uids) >= 2 and uids[-1][0] is not None \
                    and uids[-1] == uids[-2] else (None, None)
                if accepted and uid is None:
                    logging.info("vo_box_rfid: slot %s's read wasn't confirmed by one tag", slot_label(slot))
                try:
                    self._note_read(slot, accepted)
                except Exception:
                    logging.exception("vo_box_rfid: slot %s's read wasn't saved for the start-up read",
                                      slot_label(slot))
                try:
                    profile = reader.spool_profile() if uid else None
                    self.printer.send_event(SLOT_READ_EVENT, slot, uid, uid_hex, profile)
                except Exception:
                    logging.exception("vo_box_rfid: slot %s's read handlers failed", slot_label(slot))
            return result
        rfid._schedule_rfid_read = follow

    def _write_report(self, prefix, label, report):
        report = dict(report, created=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        stem = os.path.join(self.report_dir, "vo_rfid_%s_%s_%s" % (
            prefix, label, time.strftime("%Y%m%d-%H%M%S", time.gmtime())))
        for attempt in range(100):
            path = stem + ("-%d" % (attempt,) if attempt else "") + ".json"
            try:
                with open(path, "x") as handle:
                    json.dump(report, handle, indent=2, sort_keys=True)
                    handle.write("\n")
                break
            except FileExistsError:
                continue
            except OSError:
                logging.exception("vo_box_rfid: cannot write %s", path)
                return None
        else:
            return None
        self.last_report = path
        logging.info("vo_box_rfid: wrote spool tag report %s", path)
        return path

    def _base_report(self, reader, ident):
        return dict(reader.report_info(), ident=redacted_ident(ident))

    def capture(self, reader, ident, data, reason):
        """Save a report for a tag QIDI's read could not use, once per tag contents."""
        key = (reason, json.dumps(redacted_ident(ident), sort_keys=True), json.dumps(data, sort_keys=True))
        if key in self.captured or len(self.captured) >= MAX_AUTOMATIC_REPORTS:
            return
        self.captured.add(key)
        report = self._base_report(reader, ident)
        report.update(reason=reason, data=data)
        self._write_report(reason, reader.name, report)

    def named(self, block, name):
        """BLOCK with its ID replaced by the ID this database has for NAME."""
        filament_id = self.database.id_for(name) if name and block[2] >> 4 else None
        if filament_id is None or filament_id == block_id(block):
            return block
        return bytes([ord(filament_id[2]), int(filament_id[3:5])]) + bytes(block[2:])

    def _slot_reader(self, gcmd, slot, label):
        reader = self.readers.get("card_reader_%d" % (slot // 2 + 1))
        if reader is None:
            raise gcmd.error("Slot %s's Box does not run the Valve Oil Box firmware, which reading tags needs. "
                             "See docs/firmware.md." % (label,))
        if getattr(reader.rfid, "read_rfid_timer", None) is not None:
            raise gcmd.error("QIDI is reading slot %s's tag; try again when it finishes." % (label,))
        return reader

    def cmd_VO_BOX_RFID_REPORT(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        seconds = gcmd.get_float("SECONDS", 60., minval=1., maxval=300.)
        label = slot_label(slot)
        reader = self._slot_reader(gcmd, slot, label)
        gcmd.respond_info("Reading slot %s's spool tag for up to %d s. Turn the spool slowly by hand, "
                          "with no filament fed." % (label, seconds))
        deadline = self.reactor.monotonic() + seconds
        while True:
            with reader.mutex:
                status, ident = reader._select()
                if status == 2:
                    raise gcmd.error("Slot %s's RFID reader is not responding." % (label,))
                if status == 1:
                    report = self._base_report(reader, ident)
                    report.update(slot=label, read=reader.full_read(ident))
                    break
            if self.reactor.monotonic() >= deadline:
                raise gcmd.error("No tag came past slot %s's reader in %d s." % (label, seconds))
            self.reactor.pause(self.reactor.monotonic() + 0.2)
        path = self._write_report("report", label, report)
        if path is None:
            raise gcmd.error("Could not write the report; see klippy.log.")
        decoded = report["read"].get("decoded")
        gcmd.respond_info("Saved %s in Klipper's log folder (Fluidd: Logs). %s" % (
            os.path.basename(path),
            "The tag reads as %s %s." % (decoded["brand"], decoded["material"]) if decoded
            else "Attach it to a GitHub issue to get this spool supported."))

    def _job_update(self, **fields):
        self.job = dict(self.job, **fields)

    def _tag_area(self, gcmd, filament_id, colors, with_name, layout="qidi"):
        """What to write for FILAMENT_ID (TagData): its QIDI block and, with
        WITH_NAME, its database name, or with LAYOUT openspool its OpenSpool
        record."""
        filament_id = str(filament_id).strip().upper()
        name = self.database.name_for(filament_id)
        if not is_filament_id(filament_id) or name is None:
            raise gcmd.error("%s isn't in %s." % (filament_id, self.database.list_name()))
        colors = [str(c).strip().lstrip("#").upper() for c in colors if str(c).strip()]
        if not 1 <= len(colors) <= 4 or not all(
                len(c) == 6 and all(x in "0123456789ABCDEF" for x in c) for c in colors):
            raise gcmd.error("A tag takes one to four RGB colors, such as FF0000,00FF00.")
        if layout == "openspool":
            entry = self.database.entries().get(name)
            if not hasattr(entry, "get") or not str(entry.get("type") or "").strip():
                raise gcmd.error("%s has no filament type for an OpenSpool tag." % (name,))
            return TagData("openspool", openspool_area(name, entry, colors), name)
        try:
            names = name_field(name) if with_name else bytes(32)
        except ValueError:
            raise gcmd.error("%s is longer than the %d bytes a tag holds for the name." % (name, NAME_LENGTH))
        return TagData("qidi", qidi_block(filament_id, colors) + names, name)

    @staticmethod
    def _format(gcmd):
        layout = gcmd.get("FORMAT", "QIDI").strip().lower()
        if layout not in ("qidi", "openspool"):
            raise gcmd.error("FORMAT must be QIDI or OPENSPOOL.")
        return layout

    def _turner(self, gcmd, slot, label):
        """vo_box_slot_jog when SLOT's spool may be turned now, else raise."""
        jog = self.printer.lookup_object("vo_box_slot_jog", None)
        if jog is None:
            raise gcmd.error("Turning a spool needs vo_box_slot_jog.")
        blocker = jog.blocker()
        if blocker is not None:
            raise gcmd.error("Slot %s not turned: %s." % (label, blocker))
        if not self._slot_empty(slot):
            raise gcmd.error("Slot %s not turned: it has filament in it. Only a spool sitting on the "
                             "rollers with no filament fed is turned." % (label,))
        return jog

    def cmd_VO_BOX_RFID_WRITE(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        label = slot_label(slot)
        reader = self._slot_reader(gcmd, slot, label)
        variables = getattr(self.printer.lookup_object("save_variables", None), "allVariables", None) or {}
        filament_id = gcmd.get("FILAMENT", "") or variables.get("filament_slot%d" % (slot,), "")
        colors = gcmd.get("COLORS", "")
        colors = colors.split(",") if colors else variables.get("color_slot%d" % (slot,))
        area = self._tag_area(gcmd, filament_id, colors if isinstance(colors, list) else [],
                              gcmd.get_int("NAME", 1, minval=0, maxval=1), self._format(gcmd))
        seconds = gcmd.get_float("SECONDS", WRITE_SECONDS, minval=5., maxval=300.)
        jog = self._turner(gcmd, slot, label) if self._slot_empty(slot) else None
        self._job(gcmd, "write", slot, label, reader, seconds=seconds, area=area,
                  turn=-WRITE_TURN if jog else 0., jog=jog)

    def _load_blank_tags(self):
        variables = self._variables()
        saved = variables.get(BLANK_TAGS)
        if isinstance(saved, dict):
            for key, entry in saved.items():
                if str(key).isdigit() and 0 <= int(key) < 16 and isinstance(entry, dict) \
                        and isinstance(entry.get("tag"), str):
                    self.blank_tags[int(key)] = dict(entry)
        ignored = variables.get(IGNORED_BLANK_TAGS)
        if isinstance(ignored, list):
            self.ignored_blank_tags = [tag for tag in ignored if isinstance(tag, str)][-MAX_IGNORED_BLANK_TAGS:]
        self._watch_blank_tags()

    def _save_blank_tags(self):
        self._save_variable(BLANK_TAGS, {str(slot): entry for slot, entry in sorted(self.blank_tags.items())})
        self._save_variable(IGNORED_BLANK_TAGS, list(self.ignored_blank_tags))
        self._watch_blank_tags()

    def _drop_blank_tag(self, slot, why):
        if self.blank_tags.pop(slot, None) is not None:
            logging.info("vo_box_rfid: slot %s's blank tag question dropped: %s", slot_label(slot), why)
            self._save_blank_tags()

    def _note_blank_tag(self, slot, accepted, polls):
        """At the end of a read of SLOT: a tag QIDI accepted ends its blank tag question, and a blank tag that came
        past while filament was at its inlet starts one."""
        if accepted:
            self._drop_blank_tag(slot, "a read found a tag")
            return
        tag = moved_blank_tag(polls)
        if tag is None or tag in self.ignored_blank_tags or self._inlet(slot) != 0:
            return
        entry = self.blank_tags.get(slot, {})
        if entry.get("tag") == tag or entry.get("filament"):
            return  # asked already, or answered: the answer stays with its tag
        self.blank_tags[slot] = {"tag": tag}
        logging.info("vo_box_rfid: slot %s's spool has a blank tag", slot_label(slot))
        self._save_blank_tags()

    def _watch_blank_tags(self):
        if not self.blank_tags or self.blank_watch is not None:
            return

        def watch(eventtime):
            try:
                for slot in list(self.blank_tags):
                    if self._inlet(slot) == 1:
                        self._drop_blank_tag(slot, "its filament left the slot")
            except Exception:
                logging.exception("vo_box_rfid: blank tag watch failed")
            if self.blank_tags:
                return eventtime + BLANK_WATCH
            self.blank_watch = None
            return self.reactor.NEVER
        # vo-actor: while a slot has a blank tag question or answer; drops it once the slot's inlet sensor shows its
        # filament gone, checked every second.
        self.blank_watch = self.reactor.register_timer(watch, self.reactor.monotonic() + BLANK_WATCH)

    def waiting_write(self, slot, tag):
        """What to write to blank TAG in a read of SLOT: the answered filament as TagData, or None."""
        entry = self.blank_tags.get(slot) if slot is not None else None
        if not entry or entry.get("tag") != tag or not entry.get("filament"):
            return None
        filament_id, colors = entry["filament"], entry.get("colors") or ["FFFFFF"]
        name = self.database.name_for(filament_id) or entry.get("name")
        try:
            names = name_field(name) if name else bytes(32)
        except ValueError:
            names = bytes(32)
        return TagData("qidi", qidi_block(filament_id, colors) + names, name)

    def tag_written(self, slot, result):
        """After a write of SLOT's blank tag: one the tag refused ends its question, and the tag isn't asked about
        again, since it can't take the answer."""
        label = slot_label(slot)
        if result.get("lost") or result.get("written") and not result.get("verified"):
            self.unconfirmed_writes.add(slot)
        if result.get("lost"):
            logging.info("vo_box_rfid: slot %s's blank tag left the reader mid-write; written as it next comes past",
                         label)
        elif result.get("written") and result.get("verified"):
            logging.info("vo_box_rfid: slot %s's blank tag written and read back", label)
        elif result.get("written"):
            logging.info("vo_box_rfid: slot %s's blank tag written but not read back: %s", label, result.get("reason"))
        else:
            entry = self.blank_tags.get(slot) or {}
            if entry.get("tag"):
                self.ignored_blank_tags = (self.ignored_blank_tags + [entry["tag"]])[-MAX_IGNORED_BLANK_TAGS:]
            self._drop_blank_tag(slot, "the tag can't be written: %s" % (result.get("reason"),))
            self.printer.lookup_object("gcode").respond_info(
                "Slot %s's spool tag can't be written (%s). The slot stays set to %s." % (
                    label, result.get("reason"), entry.get("name") or entry.get("filament")))

    def _reread_after_write(self, slot, accepted):
        """After a read of SLOT that wrote its blank tag, or began to, without reading it back, start one more read
        of the slot, when it may be read now. QIDI's read ends with its feed, which may be before the written tag
        comes past again (Plus 5, 2026-12-20)."""
        written = slot in self.unconfirmed_writes
        self.unconfirmed_writes.discard(slot)
        if accepted or slot not in self.blank_tags:
            self.rereads.pop(slot, None)
            return
        if not written or self.rereads.get(slot, 0) >= MAX_REREADS:
            return
        self.rereads[slot] = self.rereads.get(slot, 0) + 1
        started = []

        def reread(eventtime):
            if started:
                return self.reactor.NEVER
            started.append(eventtime)
            gcode = self.printer.lookup_object("gcode")
            mutex = gcode.get_mutex() if callable(getattr(gcode, "get_mutex", None)) else contextlib.nullcontext()
            try:
                with mutex:
                    blocker = self._read_now_blocker(slot)
                    if blocker is not None or not self.blank_tags.get(slot, {}).get("filament"):
                        logging.info("vo_box_rfid: slot %s's written tag isn't read again now: %s", slot_label(slot),
                                     blocker or "its answer is gone")
                        return self.reactor.NEVER
                    logging.info("vo_box_rfid: reading slot %s again for the tag just written", slot_label(slot))
                    getattr(self.printer.lookup_object("box_stepper slot%d" % (slot,)), SLOT_READ)("")
            except Exception:
                logging.exception("vo_box_rfid: slot %s's read for its written tag failed", slot_label(slot))
            return self.reactor.NEVER
        # vo-actor: once after a read that wrote a slot's blank tag without reading it back; refuses as
        # _read_now_blocker says, and takes the G-code lock.
        self.reactor.register_timer(reread, self.reactor.monotonic() + REREAD_DELAY)

    def _print_state(self):
        stats = self.printer.lookup_object("print_stats", None)
        return stats.get_status(self.reactor.monotonic()).get("state") if stats is not None else None

    def _read_now_blocker(self, slot):
        """Why SLOT's read can't start now, or None. QIDI's read refuses with QDE_004_011 while filament is at the
        Box hub, which any loaded Box slot's is."""
        if self._print_state() in ("printing", "paused"):
            return "a print is running"
        variables = self._variables()
        loaded = [name for name in (variables.get("slot_sync"), variables.get("last_load_slot"))
                  if isinstance(name, str) and name.startswith("slot") and name[4:].isdigit() and int(name[4:]) < 16]
        if "slot%d" % (slot,) in loaded:
            return "its filament is loaded to the toolhead"
        hub = getattr(self.printer.lookup_object("box_extras", None), "b_endstop_state", None)
        if loaded or hub == 0:
            return "filament is loaded from the Box or at its hub"
        if box_busy(self.printer, self.reactor.monotonic()):
            return "the Box is busy"
        if self._inlet(slot) != 0:
            return "its inlet sensor sees no filament"
        stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,), None)
        if not callable(getattr(stepper, SLOT_READ, None)):
            return "QIDI's slot read isn't there"
        return None

    def cmd_VO_BOX_RFID_BLANK_TAG(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        label = slot_label(slot)
        entry = self.blank_tags.get(slot)
        if entry is None:
            raise gcmd.error("Slot %s has no blank spool tag waiting for its filament." % (label,))
        if gcmd.get_int("IGNORE", 0, minval=0, maxval=1):
            self.ignored_blank_tags = (self.ignored_blank_tags + [entry["tag"]])[-MAX_IGNORED_BLANK_TAGS:]
            self.blank_tags.pop(slot)
            self._save_blank_tags()
            gcmd.respond_info("Slot %s's blank spool tag won't be asked about again. VO_BOX_RFID_WRITE SLOT=%d "
                              "FILAMENT=<ID> writes it." % (label, slot))
            return
        if self._print_state() == "printing":
            spare = self.printer.lookup_object("vo_box_spare_slots", None)
            used = spare.compute_print_slots(self.reactor.monotonic()) if spare is not None else None
            if used is None or slot in used:
                raise gcmd.error("Slot %s isn't set while a print that may use it runs. Answer once it ends." % (
                    label,))
        area = self._tag_area(gcmd, gcmd.get("FILAMENT"), gcmd.get("COLORS").split(","), True)
        block = area.data[:16]
        filament_id, colors = block_id(block), block_colors(block)
        self._save_variable("filament_slot%d" % (slot,), filament_id)
        self._save_variable("color_slot%d" % (slot,), colors)
        self.blank_tags[slot] = dict(entry, filament=filament_id, colors=colors, name=area.name)
        self._save_blank_tags()
        self.rereads.pop(slot, None)
        blocker = self._read_now_blocker(slot)
        gcmd.respond_info("Slot %s is set to %s. Its spool tag is written the next time it comes past the reader%s." % (
            label, area.name, ", in a read of the slot QIDI starts now" if blocker is None else
            ", in the slot's next read (not now: %s)" % (blocker,)))
        if blocker is None:
            getattr(self.printer.lookup_object("box_stepper slot%d" % (slot,)), SLOT_READ)("")
    def cmd_VO_BOX_RFID_SCAN(self, gcmd):
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        label = slot_label(slot)
        reader = self._slot_reader(gcmd, slot, label)
        stepper = self.printer.lookup_object("box_stepper slot%d" % (slot,), None)
        if stepper is None or not callable(getattr(reader.rfid, "start_rfid_read", None)):
            raise gcmd.error("QIDI's slot read isn't there, so slot %s's tag can't be read." % (label,))
        jog = self._turner(gcmd, slot, label)
        gcmd.respond_info("Turning slot %s's spool backward, up to a little over one full turn, until its tag "
                          "comes past the reader." % (label,))
        found = self._turn_to_tag(jog, slot, reader)
        if getattr(reader.rfid, "read_rfid_timer", None) is not None:
            reading = _stepper_slot(getattr(reader.rfid, "stepper", None))
            raise gcmd.error("QIDI started reading slot %s's tag, so slot %s's spool stopped turning. Scan it again "
                             "when that read finishes." % (label if reading is None else slot_label(reading), label))
        if not found:
            raise gcmd.error("No tag came past slot %s's reader in a full turn of the spool. The reader sees only "
                             "the side of the spool facing it. Turn the spool over, or put a tag on that side."
                             % (label,))
        if not self._qidi_read(reader.rfid, stepper):
            raise gcmd.error("Slot %s's spool tag came past the reader, but the Box can't read a filament from it. "
                             "If it's a blank tag, VO_BOX_RFID_WRITE SLOT=%d FILAMENT=<ID> writes one to it." % (
                                 label, slot))
        variables = getattr(self.printer.lookup_object("save_variables", None), "allVariables", None) or {}
        filament = variables.get("filament_slot%d" % (slot,))
        gcmd.respond_info("Slot %s's spool tag reads as %s." % (
            label, self.database.name_for(filament) or filament if filament else "a filament"))

    def _select_tag(self, reader):
        """The tag at READER now, or None."""
        with reader.mutex:
            status, ident = reader._select()
        if status == 2:
            raise self.printer.command_error("Reader %s is not responding." % (reader.name,))
        return tag_id(ident) if status == 1 else None

    def _turn_to_tag(self, jog, slot, reader):
        """Turn SLOT's spool backward up to SCAN_TURN, polling READER after each TURN_PIECE, and stop once a tag
        comes past or QIDI starts a read on READER. A tag at the reader before the turn counts only after
        SCAN_PARKED_POLLS polls without it. True when the turn stopped at a tag."""
        parked = {}
        first = self._select_tag(reader)
        if first is not None:
            parked[first] = 0
        found = []

        def tag_came_past():
            if getattr(reader.rfid, "read_rfid_timer", None) is not None:
                return True  # QIDI's read for a slot on this reader: stop turning and leave it alone
            tag = self._select_tag(reader)
            for other in list(parked):
                parked[other] = 0 if other == tag else parked[other] + 1
                if parked[other] >= SCAN_PARKED_POLLS:
                    del parked[other]
            if tag is not None and tag not in parked:
                found.append(tag)
            return bool(found)
        jog.move(slot, -SCAN_TURN, TURN_SPEED, until=tag_came_past, piece=TURN_PIECE)
        return bool(found)

    def _qidi_read(self, rfid, stepper):
        """QIDI's own read of the tag at the reader for STEPPER's slot (start_rfid_read, as on insert), to its end.
        True when it accepted a filament, which it saved for the slot."""
        rfid.start_rfid_read(stepper)
        deadline = self.reactor.monotonic() + QIDI_READ_WAIT
        while getattr(rfid, "read_rfid_timer", None) is not None and self.reactor.monotonic() < deadline:
            self.reactor.pause(self.reactor.monotonic() + QIDI_READ_POLL)
        return getattr(rfid, "had_get_value", False) is True

    def cmd_VO_BOX_RFID_TEST(self, gcmd):
        action = gcmd.get("ACTION", "SCAN").upper()
        if action not in ("SCAN", "WRITE"):
            raise gcmd.error("ACTION must be SCAN or WRITE.")
        slot = gcmd.get_int("SLOT", minval=0, maxval=15)
        seconds = gcmd.get_float("SECONDS", 15. if action == "SCAN" else 30., minval=1., maxval=120.)
        label = slot_label(slot)
        reader = self._slot_reader(gcmd, slot, label)
        only = gcmd.get("TAG", "").strip().lower() or None
        turn = gcmd.get_float("TURN", 0., minval=-MAX_TURN, maxval=MAX_TURN)
        step = gcmd.get_float("STEP", TURN_PIECE, minval=2., maxval=50.)
        jog = self._turner(gcmd, slot, label) if turn else None
        area = None
        if action == "WRITE":
            area = self._tag_area(gcmd, gcmd.get("FILAMENT"), gcmd.get("COLORS").split(","),
                                  gcmd.get_int("NAME", 0, minval=0, maxval=1), self._format(gcmd))
        self._job(gcmd, action.lower(), slot, label, reader, seconds=seconds, area=area, turn=turn,
                  jog=jog, step=step, only=only, test=True)

    def _job(self, gcmd, action, slot, label, reader, seconds, area=None, turn=0., jog=None,
             step=TURN_PIECE, only=None, test=False):
        """Scan READER, or write AREA to the first tag (or tag ONLY) it
        selects, while SLOT's spool turns TURN mm or for SECONDS."""
        first = (slot // 2) * 2
        slots = [slot_label(first), slot_label(first + 1)]
        name = area.name if area else None
        self._job_update(run=self.job["run"] + 1, action=action, test=test, slot=label, reader=reader.name,
                         reader_slots=slots, running=True, seconds=seconds, elapsed=0., polls=0, empty=0,
                         tags=[], only=only, result=None, error=None, lost=0, turn=turn, turned=0.,
                         filament=name, format=area.layout if area else None)
        if action == "write" and not test:
            gcmd.respond_info("Writing %s to slot %s's spool tag%s. %s" % (
                name, label, " as OpenSpool" if area.layout == "openspool" else "",
                "The Box turns the spool until its tag comes past the reader." if turn else
                "Turn the spool slowly by hand for up to %d s." % (seconds,)))
        elif action == "write":
            gcmd.respond_info("Writing %s to the first %s past reader %s (slots %s)%s." % (
                name, "tag " + only if only else "tag", reader.name, " and ".join(slots),
                " while the spool turns %.0f mm" % (turn,) if turn else
                " for up to %d s. Turn the spool slowly by hand" % (seconds,)))
        elif turn:
            gcmd.respond_info("Scanning reader %s (slots %s) while slot %s's spool turns %.0f mm." % (
                reader.name, " and ".join(slots), label, turn))
        else:
            gcmd.respond_info("Scanning reader %s (slots %s) for %d s. Turn spools by hand to see which "
                              "tags it reads." % (reader.name, " and ".join(slots), seconds))
        try:
            if turn:
                self._job_turn(jog, slot, turn, step, reader, only, area)
            else:
                self._job_run(reader, seconds, only, area)
        except Exception as e:
            self._job_update(running=False, error=str(e))
            raise
        job = self.job
        if action == "scan":
            seen = ", ".join("%s (%s, %s, %d of %d polls%s)" % (
                t["tag"], t["type"], t["layout"], t["hits"], job["polls"],
                ", at %.0f to %.0f mm" % (t["first_mm"], t["last_mm"]) if "first_mm" in t else "")
                for t in job["tags"]) or "none"
            gcmd.respond_info("Reader %s saw: %s." % (reader.name, seen))
            return
        result = job["result"]
        if result is None:
            raise gcmd.error("No %s came past slot %s's reader %s%s. The tag is read on the side of the "
                             "spool facing the reader; if it's on the other side, turn the spool over." % (
                                 "tag " + only if only else "tag", label,
                                 "while the spool turned %.0f mm" % (abs(turn),) if turn else "in %d s" % (seconds,),
                                 " long enough to write" if job["lost"] else ""))
        if not result["written"]:
            raise gcmd.error("Slot %s's spool tag was not written: %s." % (label, result["reason"]))
        if not result["verified"]:
            raise gcmd.error("Slot %s's spool tag was written, but %s. Write it again." % (label, result["reason"]))
        if area.layout != "openspool":
            gcmd.respond_info("Slot %s's spool tag now holds %s, checked by reading it back." % (label, name))
            return
        reads_as = result.get("reads_as")
        gcmd.respond_info("Slot %s's spool tag now holds %s as OpenSpool, checked by reading it back.%s" % (
            label, name, "" if reads_as == name else " The Box reads it as %s." % (reads_as,) if reads_as else
            " No filament in %s matches it, so the Box doesn't set the slot from it." % (self.database.list_name(),)))

    def _slot_empty(self, slot):
        """QIDI counts the slot empty and its inlet sensor sees no filament,
        as vo_box_spool_roll requires before turning a spool."""
        variables = getattr(self.printer.lookup_object("save_variables", None), "allVariables", None) or {}
        name = "slot%d" % (slot,)
        if variables.get(name) != 0 or name in (variables.get("slot_sync"), variables.get("last_load_slot")):
            return False
        stepper = self.printer.lookup_object("box_stepper " + name, None)
        return getattr(stepper, "r_endstop_state", None) == 1

    def _job_turn(self, jog, slot, turn, step, reader, only, area):
        start = self.reactor.monotonic()
        seen = {}
        position = [0.]

        def poll():
            position[0] += step
            return self._job_poll(reader, only, area, seen, start, min(position[0], abs(turn)))
        self._job_poll(reader, only, area, seen, start, 0.)
        if self.job["result"] is None:
            jog.move(slot, turn, TURN_SPEED, until=poll, piece=step)
        self._job_update(running=False)

    def _job_run(self, reader, seconds, only, area):
        start = self.reactor.monotonic()
        seen = {}
        while True:
            if self._job_poll(reader, only, area, seen, start) or self.reactor.monotonic() - start >= seconds:
                break
            self.reactor.pause(self.reactor.monotonic() + TEST_INTERVAL)
        self._job_update(running=False)

    def _job_poll(self, reader, only, area, seen, start, turned=None):
        """One select of READER: inspect a new tag, or write the tag to write.
        Returns True once a write has a result."""
        now = self.reactor.monotonic()
        with reader.mutex:
            status, ident = reader._select()
            if status == 2:
                raise self.printer.command_error("Reader %s is not responding." % (reader.name,))
            tag = tag_id(ident) if status == 1 else None
            if tag is not None and (only is None or tag == only) and area is not None:
                result = reader.write(ident, area)
                if result.get("lost"):
                    self._job_update(lost=self.job["lost"] + 1)  # try again as it comes past
                else:
                    self._job_update(result=result)
            elif tag is not None and tag not in seen:
                seen[tag] = dict(reader.inspect(ident), tag=tag, hits=0, first=round(now - start, 1))
                if turned is not None:
                    seen[tag]["first_mm"] = turned
            elif tag is not None and seen[tag]["layout"] == "read_failed":
                # The tag left the field mid-read: read it again as it comes past.
                kept = ("tag", "hits", "first", "first_mm")
                seen[tag] = dict(reader.inspect(ident), **{k: seen[tag][k] for k in kept if k in seen[tag]})
        if tag in seen:
            seen[tag] = dict(seen[tag], hits=seen[tag]["hits"] + 1, last=round(now - start, 1))
            if turned is not None:
                seen[tag]["last_mm"] = turned
        self._job_update(elapsed=round(now - start, 1), polls=self.job["polls"] + 1,
                         empty=self.job["empty"] + (tag is None), tags=list(seen.values()),
                         **({"turned": turned} if turned is not None else {}))
        return self.job["result"] is not None

    def get_status(self, eventtime):
        return {"readers": {name: reader.last for name, reader in self.readers.items()},
                "last_tag": {name: reader.last_tag for name, reader in self.readers.items()},
                "last_report": self.last_report, "init_read": self.init_read,
                "blank_tags": [dict(entry, slot=slot, label=slot_label(slot))
                               for slot, entry in sorted(self.blank_tags.items())],
                "slot_tags": {"slot%d" % (slot,): mark["format"] for slot, mark in sorted(self.slot_tags.items())},
                # _job_update replaces the job, and nothing changes a dict in
                # it once it is in the job, so it is reported as it is.
                "job": self.job}


def load_config(config):
    return BoxRfid(config)
