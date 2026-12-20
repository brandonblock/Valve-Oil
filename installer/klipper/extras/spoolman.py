# Spoolman spools for QIDI Box slots for Valve Oil.
#
# Moonraker's Spoolman integration charges extrusion to one active spool.
# This module keeps a spool for each Box slot, and for the external spool,
# in the saved variable vo_spoolman_spools, and makes the loaded slot's
# spool the active one whenever the slot QIDI records as loaded changes.
# A loaded slot without a spool makes no spool active, so its filament isn't
# charged to another slot's spool. Clearing the last spool or tag makes no
# spool active too. After that, with no spools or tags saved, the active
# spool is left alone, as without this module.
#
# Spool tags: vo_box_rfid reports each of QIDI's slot reads with the hash of
# the UID of the tag it accepted (USB Boxes on the Valve Oil Box firmware),
# and vo_usb_tag_reader each tag a USB reader applies to the external spool.
# The tag last read in each slot, and the spool each tag belongs to, are
# saved in vo_spoolman_tags. A spool given to a slot becomes its tag's spool.
# A tag read into a slot gives the slot its spool; a tag with no spool yet
# clears the slot's spool, so the spool that was there isn't charged for the
# new one, and the slot is listed as needing a spool. SPOOL=0 for such a slot
# (Without tracking in both UIs) leaves it without one, saved in
# vo_spoolman_untracked, until the slot reads another tag. A read that finds no
# tag changes no spool, as untagged spools are told apart only by hand.
# A spool is in one slot at a time: giving it to a slot takes it off another.
#
# Empty slots: a Box slot QIDI records going from filled to empty, after an
# eject or with the spool taken out, loses its spool and its tag, so the
# next spool put in, tagged or not, isn't charged to it. The spool stays
# its tag's, so putting it back brings it back. A slot that runs out while
# loaded keeps its spool for the filament still feeding, and loses it when
# the slot fills again or stops being loaded, unless the slot reads a tag
# or is given a spool first. A spool given to an empty slot stays when its
# filament goes in, and a new tag read then becomes that spool's. What each
# slot was last seen holding is saved in vo_spoolman_slot_filament, so this
# holds across restarts. The external spool has no inlet sensor and keeps
# its spool.
#
# Spoolman 0.27 and later link tags to spools by UID. Each read with a tag
# also asks Moonraker's Spoolman component, which the installer patches, for
# the spool Spoolman links that UID to, and Moonraker answers with
# _VO_SPOOLMAN_TAG. A spool Spoolman names becomes the tag's spool and goes
# to the slot, unless the slot has read again or been given a spool since.
# With no answer, or no spool, the read stands as above. The read's console
# message waits for the answer, up to FIND_TAG_SECONDS, so it isn't
# contradicted a moment later; an answer after that still counts.
#
# VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id> sets a slot's spool; SPOOL=0 clears
# it. Without SLOT it sets the loaded slot's spool, which is how the
# installer's Moonraker patch passes on a spool picked in Fluidd. With no
# parameters it lists the spools.

import logging
import os

AUTO_VARIABLE = "vo_spoolman_auto_create"
SPOOLS_VARIABLE = "vo_spoolman_spools"
TAGS_VARIABLE = "vo_spoolman_tags"
UNTRACKED_VARIABLE = "vo_spoolman_untracked"
FILAMENT_VARIABLE = "vo_spoolman_slot_filament"
FILLED, EMPTY, RAN_OUT = "filled", "empty", "ran out"
# Given its spool while empty, and not read since it filled.
GIVEN, GIVEN_FILLED = "given", "given, filled"
EXTERNAL_SLOT = 16
SET_ACTIVE_METHOD = "spoolman_set_active_spool"
SLOT_READ_EVENT = "vo_box_rfid:slot_read"
FIND_TAG_METHOD = "vo_spoolman_find_tag"
FIND_TAG_SECONDS = 15.0
CHECK_INTERVAL = 0.5
HEX_DIGITS = "0123456789ABCDEF"
UNSET = object()


def slot_label(slot):
    """Name a slot the way the QIDI Box card does: slot 5 is 2B."""
    if slot == EXTERNAL_SLOT:
        return "External spool"
    return "%d%s" % (slot // 4 + 1, "ABCD"[slot % 4])


def _slot_number(value):
    if isinstance(value, str) and value.startswith("slot") \
            and value[4:].isdigit():
        number = int(value[4:])
        if 0 <= number <= EXTERNAL_SLOT:
            return number
    return None


def _spool_id(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


class Spoolman:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.webhooks = self.printer.lookup_object("webhooks")
        self.synced = UNSET
        # The saved variables the last sync found nothing left to do for.
        # Every save replaces them, so while they are the same object the
        # check twice a second has nothing to do.
        self.settled = None
        self.timer = None
        # Slots whose tag Spoolman was asked about: slot -> [tag, the read's
        # console message, when to stop holding it back], the last two None
        # once that time has passed.
        self.finding = {}
        # Only the current read can link a manual choice. Never save a UID.
        self.reads = {}
        self.requests = {}
        self.gcode.register_command(
            "VO_SPOOLMAN_SLOT", self.cmd_VO_SPOOLMAN_SLOT,
            desc="Set or list the Spoolman spool for each QIDI Box slot")
        self.gcode.register_command("_VO_SPOOLMAN_TAG", self.cmd_VO_SPOOLMAN_TAG)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(SLOT_READ_EVENT, self._slot_read)

    def _ready(self):
        self.timer = self.reactor.register_timer(self._check,
                                                 self.reactor.NOW)

    # ----------------------------------------------------------------- state
    def _variables(self):
        save_vars = self.printer.lookup_object("save_variables", None)
        return getattr(save_vars, "allVariables", None) or {}

    def spools(self):
        """Saved spools by slot number, ignoring anything malformed."""
        saved = self._variables().get(SPOOLS_VARIABLE)
        spools = {}
        if isinstance(saved, dict):
            for key, spool in saved.items():
                slot = _slot_number(key)
                if slot is not None and _spool_id(spool):
                    spools[slot] = spool
        return spools

    def tags(self):
        """(spool by tag, tag by slot number) from the saved tags. A slot's
        tag is "" after a read that found none."""
        saved = self._variables().get(TAGS_VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        links, slots = {}, {}
        if isinstance(saved.get("links"), dict):
            for tag, spool in saved["links"].items():
                if isinstance(tag, str) and tag and _spool_id(spool):
                    links[tag] = spool
        if isinstance(saved.get("slots"), dict):
            for key, tag in saved["slots"].items():
                slot = _slot_number(key)
                if slot is not None and isinstance(tag, str):
                    slots[slot] = tag
        return links, slots

    def untracked(self):
        """The new tag each slot was set to go without a spool for, by
        number. A slot reading another tag asks for a spool again."""
        saved = self._variables().get(UNTRACKED_VARIABLE)
        untracked = {}
        if isinstance(saved, dict):
            for key, tag in saved.items():
                slot = _slot_number(key)
                if slot is not None and isinstance(tag, str) and tag:
                    untracked[slot] = tag
        return untracked

    def _save_untracked(self, untracked):
        if untracked != self.untracked():
            self._save_variable(UNTRACKED_VARIABLE, dict(
                ("slot%d" % slot, tag) for slot, tag in sorted(untracked.items())))

    def filament(self):
        """What each Box slot was last seen holding, by number: FILLED,
        EMPTY, RAN_OUT for a slot that went empty while loaded, or GIVEN or
        GIVEN_FILLED for a slot given its spool while empty and not read
        since it filled."""
        saved = self._variables().get(FILAMENT_VARIABLE)
        seen = {}
        if isinstance(saved, dict):
            for key, state in saved.items():
                slot = _slot_number(key)
                if slot is not None and slot != EXTERNAL_SLOT and state in (FILLED, EMPTY, RAN_OUT, GIVEN, GIVEN_FILLED):
                    seen[slot] = state
        return seen

    def _save_filament(self, seen):
        if seen != self.filament():
            self._save_variable(FILAMENT_VARIABLE, dict(
                ("slot%d" % slot, state) for slot, state in sorted(seen.items())))

    def _slot_filled(self, slot):
        """Whether QIDI records SLOT as holding filament, or None when it
        records nothing for it."""
        state = self._variables().get("slot%d" % (slot,))
        return state != 0 if type(state) is int else None

    def _awaiting_tag(self, slot):
        """Whether SLOT was given its spool while empty, has filled since,
        and hasn't been read: a read now is of that spool."""
        return self.filament().get(slot) in (GIVEN, GIVEN_FILLED) and self._slot_filled(slot) is True

    def _chosen(self, slot, spool):
        """SLOT was given SPOOL by hand, or cleared with 0. A spool given
        while it's empty stays when it fills. Either way, a slot that ran
        out keeps what it has when it fills."""
        seen = self.filament()
        filled = self._slot_filled(slot)
        if slot == EXTERNAL_SLOT or filled is None:
            return
        if spool and not filled:
            seen[slot] = GIVEN
        elif seen.get(slot) == RAN_OUT:
            seen[slot] = FILLED if filled else EMPTY
        self._save_filament(seen)

    def _was_read(self, slot, tag):
        """SLOT was read. A tag read in a slot that ran out is the new
        spool's, so filling keeps what it brought. Any read once a slot
        given its spool while empty fills ends the wait for its tag."""
        seen = self.filament()
        filled = self._slot_filled(slot)
        if (seen.get(slot) == RAN_OUT and tag) or (seen.get(slot) in (GIVEN, GIVEN_FILLED) and filled):
            seen[slot] = FILLED if filled else EMPTY
            self._save_filament(seen)

    def _empty(self, slot, spools, links, slots, untracked):
        """Forget what SLOT held, now that it's empty; returns its spool.
        The spool stays its tag's, so putting it back brings it back."""
        spool = spools.pop(slot, None)
        tag = slots.get(slot)
        if spool and tag and tag not in links and spool not in links.values():
            links[tag] = spool
        if tag:
            slots[slot] = ""
        untracked.pop(slot, None)
        for pending in (self.reads, self.finding, self.requests):
            pending.pop(slot, None)
        return spool

    def _follow_filament(self):
        """Clear the spool and tag of each Box slot QIDI records going from
        filled to empty. A loaded slot is cleared once it fills again or
        stops being loaded, so the filament still feeding is charged to its
        spool."""
        seen = self.filament()
        spools = self.spools()
        links, slots = self.tags()
        if not spools and not links and self._auto_weight() is None:
            # Nothing follows the slots. Forget what was seen, so a spool
            # given later isn't cleared for a change made before it.
            self._save_filament({})
            return
        # The slot charged while loaded. QIDI leaves slot_sync naming a slot
        # after unloading it, so it doesn't count.
        loaded = _slot_number(self._variables().get("last_load_slot"))
        untracked = self.untracked()
        now = {}
        cleared = []
        for slot in range(EXTERNAL_SLOT):
            filled = self._slot_filled(slot)
            if filled is None:
                continue
            was = seen.get(slot)
            if was in (GIVEN, GIVEN_FILLED):
                if slot in spools and (filled or was == GIVEN):
                    # Still waiting for the given spool's filament or tag.
                    now[slot] = GIVEN_FILLED if filled else GIVEN
                    continue
                # Its spool went elsewhere, or it emptied before a read.
                was = FILLED if was == GIVEN_FILLED else EMPTY
            state = FILLED if filled else EMPTY
            if was in (FILLED, RAN_OUT) and not filled and slot == loaded:
                state = RAN_OUT
            elif (was == FILLED and not filled) or was == RAN_OUT:
                spool = self._empty(slot, spools, links, slots, untracked)
                if spool:
                    cleared.append((slot, spool, filled))
            now[slot] = state
        self._save(spools, (links, slots))
        self._save_untracked(untracked)
        self._save_filament(now)
        for slot, spool, filled in cleared:
            message = "Spoolman: %s %s, so it no longer has spool %d." % (
                slot_label(slot), "has a new spool" if filled else "is empty", spool)
            self.gcode.respond_info(message)
            logging.info("vo_spoolman: %s", message)

    def _save_variable(self, name, value):
        save_vars = self.printer.lookup_object("save_variables")
        gcmd = self.gcode.create_gcode_command(
            "SAVE_VARIABLE", "SAVE_VARIABLE",
            {"VARIABLE": name, "VALUE": repr(value)})
        save_vars.cmd_SAVE_VARIABLE(gcmd)

    def _save(self, spools, tags=None):
        old_spools = self.spools()
        if spools != old_spools:
            self._save_variable(SPOOLS_VARIABLE, dict(
                ("slot%d" % slot, spool) for slot, spool in sorted(spools.items())))
        if tags is not None and tags != self.tags():
            links, slots = tags
            self._save_variable(TAGS_VARIABLE, {
                "links": dict(sorted(links.items())),
                "slots": dict(("slot%d" % slot, tag) for slot, tag in sorted(slots.items()))})

    def loaded_slot(self):
        """The slot QIDI records as feeding the toolhead, or None."""
        variables = self._variables()
        if variables.get("enable_box") != 1:
            return EXTERNAL_SLOT
        if self.printer.lookup_object("box_extras", None) is None:
            return EXTERNAL_SLOT
        # box_extras reports the saved last_load_slot as loaded_slot; read
        # it directly instead of building box_extras' whole status twice a
        # second.
        return _slot_number(variables.get("last_load_slot", "slot16"))

    def needs_spool(self, spools=None, tags=None):
        """Slots holding a tag that belongs to no spool, with no spool given
        and Spoolman's answer no longer awaited, while any slot has a spool
        or any tag belongs to one, or registration is on. A slot set to go
        without a spool for its tag isn't listed."""
        spools = self.spools() if spools is None else spools
        links, slots = self.tags() if tags is None else tags
        if not spools and not links and self._auto_weight() is None:
            return []
        untracked = self.untracked()
        return sorted(slot for slot, tag in slots.items()
                      if tag and tag not in links and slot not in spools
                      and untracked.get(slot) != tag and not self._holding(slot))

    def _holding(self, slot):
        """Whether SLOT's read is still held back for Spoolman's answer."""
        finding = self.finding.get(slot)
        return finding is not None and finding[2] is not None

    # ------------------------------------------------------------ following
    def _check(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        for finding in self.finding.values():
            if finding[2] is not None and finding[2] <= eventtime:
                # No answer yet: the read stands as it was made.
                message, finding[1:] = finding[1], [None, None]
                if message:
                    self.gcode.respond_info(message)
        if self.settled is not None and self.settled is self._variables():
            return eventtime + CHECK_INTERVAL
        try:
            self.sync()
        except Exception:
            logging.exception("vo_spoolman: spool sync failed")
        return eventtime + CHECK_INTERVAL

    def sync(self):
        try:
            self._follow_filament()
        except Exception:
            # A failed save leaves the slots as they were; the active spool
            # still follows the loaded slot.
            logging.exception("vo_spoolman: following the slots' filament failed")
        variables = self.settled = self._variables()
        spools = self.spools()
        empty = not spools and not self.tags()[0]
        if empty:
            # No spool or tag is left. From now on the active spool is left
            # alone, as without this module, but the spool this module made
            # active is cleared first: with no binding left, it would keep
            # taking the extrusion.
            if self.synced is UNSET:
                return
            slot, spool = self.synced[0], None
        else:
            slot = self.loaded_slot()
            if slot is None:
                return
            spool = spools.get(slot)
            if self.synced == (slot, spool):
                return
        self.settled = None
        try:
            self.webhooks.call_remote_method(SET_ACTIVE_METHOD,
                                             spool_id=spool)
        except self.printer.command_error:
            # Moonraker isn't connected or has no [spoolman] section; try
            # again on the next check.
            return
        self.synced = UNSET if empty else (slot, spool)
        self.settled = variables
        logging.info("vo_spoolman: %s loaded, active spool %s",
                     slot_label(slot), spool)

    def _give(self, spools, slot, spool):
        """Give SPOOL to SLOT, taking it off any other slot; returns the
        slots it was taken off."""
        moved = sorted(other for other, held in spools.items()
                       if held == spool and other != slot)
        for other in moved:
            del spools[other]
        spools[slot] = spool
        return moved

    def _slot_read(self, slot, tag, uid=None, profile=None):
        """vo_box_rfid's report of QIDI's read of SLOT: the accepted tag's
        hash and its UID as hex, or None for both."""
        try:
            message, linked = self._apply_read(slot, tag)
        except Exception:
            logging.exception("vo_spoolman: slot %s's tag read failed", slot_label(slot))
            return
        for other, read in list(self.reads.items()):
            if other == slot or read[0] == tag:
                del self.reads[other]
                self.finding.pop(other, None)
                self.requests.pop(other, None)
        asked = False
        if (type(slot) is int and 0 <= slot <= EXTERNAL_SLOT and isinstance(tag, str) and tag
                and isinstance(uid, str) and 8 <= len(uid) <= 20 and not len(uid) % 2
                and all(c in HEX_DIGITS for c in uid)):
            self.reads[slot] = (tag, uid, profile)
            registering = self._auto_weight() is not None
            weight = self._auto_weight() if slot not in self.spools() else None
            # With registration on, a tag that became a spool's is linked in
            # Spoolman too, as when the spool is chosen after a read.
            asked = self._find_tag(slot, message, weight=weight, link=linked if registering else None,
                                   report=True)
        if not asked and message:
            self.gcode.respond_info(message)
        logging.info("vo_spoolman: %s read %s%s", slot_label(slot),
                     "tag %s" % (tag,) if tag else "no tag",
                     "; %s" % (message,) if message else "")
        self.sync()

    def _registration(self):
        """(whether new spools are created, the starting weight in grams or 0 for
        the catalog's), the weight kept while creation is off."""
        saved = self._variables().get(AUTO_VARIABLE)
        saved = saved if isinstance(saved, dict) else {}
        weight = saved.get("weight")
        return saved.get("on") is True, weight if type(weight) is int and 0 <= weight <= 100000 else 0

    def _auto_weight(self):
        # None disables registration. Zero uses only the catalog weight.
        on, weight = self._registration()
        return weight if on else None

    def _find_tag(self, slot, message=None, weight=None, link=None, report=False):
        tag, uid, profile = self.reads[slot]
        request = os.urandom(8).hex()
        try:
            self.webhooks.call_remote_method(FIND_TAG_METHOD, slot=slot, tag=tag, uid=uid,
                                             request=request, profile=profile, weight=weight, link=link,
                                             report=report)
        except self.printer.command_error:
            # Moonraker has no [spoolman] section, isn't connected, or
            # doesn't have the installer's patch.
            return False
        self.requests[slot] = request
        self.finding[slot] = [tag, message, self.reactor.monotonic() + FIND_TAG_SECONDS]
        return True

    def _apply_read(self, slot, tag):
        """Returns the console message, if any, and the spool a new tag
        became the spool of, if it did."""
        if not isinstance(slot, int) or not 0 <= slot <= EXTERNAL_SLOT:
            return None, None
        awaiting = self._awaiting_tag(slot)
        linked = None
        spools = self.spools()
        links, slots = self.tags()
        previous = slots.get(slot)
        tag = tag if isinstance(tag, str) and tag else ""
        for other in [other for other, held in slots.items() if tag and held == tag]:
            slots[other] = ""
        slots[slot] = tag
        message = None
        if not tag:
            pass
        elif tag in links:
            spool = links[tag]
            if spools.get(slot) != spool:
                moved = self._give(spools, slot, spool)
                message = "Spoolman: %s is spool %d, from its tag%s." % (
                    slot_label(slot), spool,
                    "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        elif tag == previous and slot in spools:
            # The same tag read again in a slot given its spool before tags
            # were followed: it's that spool's tag.
            links[tag] = spools[slot]
        elif awaiting and slot in spools:
            # The first read of the spool given to the slot while it was
            # empty: it's that spool's tag.
            linked = links[tag] = spools[slot]
            message = "Spoolman: %s's tag is now spool %d's." % (slot_label(slot), linked)
        elif slot in spools:
            message = ("Spoolman: %s has a spool with a new tag, so it's no longer spool %d. "
                       "Choose its spool with Change spool, or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>."
                       % (slot_label(slot), spools.pop(slot), slot))
        elif spools or links:
            message = ("Spoolman: %s has a spool with a new tag. Choose its spool with Change spool, "
                       "or VO_SPOOLMAN_SLOT SLOT=%d SPOOL=<id>." % (slot_label(slot), slot))
        self._save(spools, (links, slots))
        self._was_read(slot, tag)
        return message, linked

    def _apply_spoolman_tag(self, slot, tag, spool):
        """Spoolman links TAG, read in SLOT, to SPOOL: make SPOOL the tag's
        spool and the slot's. Returns the console message, if any."""
        spools = self.spools()
        links, slots = self.tags()
        if slots.get(slot) != tag:
            return None  # RESET=1, or the tag was read in another slot since
        links[tag] = spool
        message = None
        if spools.get(slot) != spool:
            moved = self._give(spools, slot, spool)
            message = "Spoolman: %s is spool %d, from its tag in Spoolman%s." % (
                slot_label(slot), spool,
                "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        self._save(spools, (links, slots))
        logging.info("vo_spoolman: Spoolman links %s's tag %s to spool %d", slot_label(slot), tag, spool)
        return message

    def cmd_VO_SPOOLMAN_TAG(self, gcmd):
        """Moonraker's answer to FIND_TAG_METHOD: the spool Spoolman links
        the tag read in SLOT to, or SPOOL=0 for none."""
        slot = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT)
        tag = gcmd.get("TAG").lower()
        spool = gcmd.get_int("SPOOL", 0, minval=0)
        finding = self.finding.get(slot)
        request = gcmd.get("READ", "").lower()
        if finding is None or finding[0] != tag or request != self.requests.get(slot):
            return  # superseded, even if the same tag was read again
        del self.finding[slot]
        message = self._apply_spoolman_tag(slot, tag, spool) if spool else None
        self.requests.pop(slot, None)
        if gcmd.get_int("CHECK", 0):
            message = "Spoolman: check the spool and tag for %s in Spoolman before trying again." % slot_label(slot)
        if message or finding[1]:
            gcmd.respond_info(message or finding[1])
        self.sync()

    def get_status(self, eventtime):
        slot = self.loaded_slot()
        spools = self.spools()
        on, weight = self._registration()
        return {
            "auto_create": on,
            "starting_weight": weight,
            "loaded_slot": None if slot is None else "slot%d" % slot,
            "spools": dict(("slot%d" % slot, spool)
                           for slot, spool in spools.items()),
            "tag_reads": {"slot%d" % s: value for s, value in self.requests.items()},
            "needs_spool": ["slot%d" % slot for slot in self.needs_spool(spools)],
        }

    # -------------------------------------------------------------- command
    def cmd_VO_SPOOLMAN_SLOT(self, gcmd):
        spools = self.spools()
        if gcmd.get_int("RESET", 0, minval=0, maxval=1):
            following = self.synced is not UNSET
            self.finding.clear()
            self.reads.clear()
            self.requests.clear()
            self._save({}, ({}, {}))
            self._save_untracked({})
            self.sync()
            cleared = following and self.synced is UNSET
            gcmd.respond_info("Spoolman: cleared every slot's spool and "
                              "every tag's spool. %sThe active spool no "
                              "longer follows the loaded slot."
                              % ("No spool is active. " if cleared else ""))
            return
        auto = gcmd.get_int("AUTO_CREATE", None, minval=0, maxval=1)
        weight = gcmd.get_int("WEIGHT", None, minval=0, maxval=100000)
        if auto is not None:
            saved = self._registration()[1] if weight is None else weight
            self._save_variable(AUTO_VARIABLE, {"on": auto == 1, "weight": saved})
            self.requests.clear()
            self.finding.clear()
            self.reads.clear()
            gcmd.respond_info("Spoolman: automatic registration %s." % ("on" if auto else "off",))
            return
        if weight is not None:
            raise gcmd.error("Spoolman: set the starting weight with AUTO_CREATE=1 WEIGHT=<grams>.")
        spool = gcmd.get_int("SPOOL", None, minval=0)
        if spool is None:
            gcmd.respond_info(self._listing(spools))
            return
        slot = gcmd.get_int("SLOT", None, minval=0, maxval=EXTERNAL_SLOT)
        if slot is None:
            slot = self.loaded_slot()
            if slot is None:
                raise gcmd.error("Spoolman: no slot is recorded as loaded; "
                                 "name one with SLOT=")
        links, slots = self.tags()
        untracked = self.untracked()
        waiting = slot in self.needs_spool(spools, (links, slots))
        self.finding.pop(slot, None)
        self.requests.pop(slot, None)
        untracked.pop(slot, None)
        if spool:
            moved = self._give(spools, slot, spool)
            tag = slots.get(slot)
            if tag:
                for other in [t for t, held in links.items() if held == spool]:
                    del links[other]
                links[tag] = spool
            message = "Spoolman: %s is spool %d%s." % (
                slot_label(slot), spool,
                "; taken off %s" % (", ".join(slot_label(s) for s in moved),) if moved else "")
        elif waiting:
            # Without tracking: the slot stops asking for a spool until it
            # reads another tag.
            untracked[slot] = slots[slot]
            message = ("Spoolman: %s goes without a spool. It asks for one again when it reads another tag."
                       % (slot_label(slot),))
        else:
            spools.pop(slot, None)
            message = "Spoolman: %s has no spool." % (slot_label(slot),)
        self._save(spools, (links, slots))
        self._save_untracked(untracked)
        self._chosen(slot, spool)
        self.sync()
        if spool and self._auto_weight() is not None and slot in self.reads:
            self._find_tag(slot, link=spool)
        self.reads.pop(slot, None)
        gcmd.respond_info(message)

    def _listing(self, spools):
        links, slots = self.tags()
        waiting = self.needs_spool(spools, (links, slots))
        if not spools and not waiting:
            return ("Spoolman: no slot has a spool, so the active spool "
                    "doesn't follow the loaded slot. Set one with "
                    "VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id>.")
        lines = ["Spoolman spools:"]
        for slot in sorted(set(spools) | set(waiting)):
            if slot in spools:
                tagged = links.get(slots.get(slot)) == spools[slot]
                lines.append("%s: spool %d%s" % (slot_label(slot), spools[slot],
                                                 ", from its tag" if tagged else ""))
            else:
                lines.append("%s: a new tag, no spool yet" % (slot_label(slot),))
        loaded = self.loaded_slot()
        if loaded is not None:
            spool = spools.get(loaded)
            lines.append("Loaded: %s, %s" % (
                slot_label(loaded),
                "spool %d" % spool if spool else "no spool"))
        methods = getattr(self.webhooks, "_remote_methods", None)
        if isinstance(methods, dict) and SET_ACTIVE_METHOD not in methods:
            lines.append("Moonraker's Spoolman integration isn't connected; "
                         "add [spoolman] to moonraker.conf.")
        return "\n".join(lines)


def load_config(config):
    return Spoolman(config)
