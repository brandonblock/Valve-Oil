from __future__ import annotations

import ast
import types
import unittest

from installer.tests.klipper_fakes import CommandError, Reactor, load_extra

spoolman = load_extra("spoolman")

FIRST, SECOND, THIRD = "1a2b3c4d", "5e6f7a8b", "9c0d1e2f"  # tag hashes, as vo_box_rfid names tags
FIRST_UID, SECOND_UID = "60F20C3B", "04A2B3C4D5E6F7"  # their UIDs, which vo_box_rfid passes for Spoolman


class SaveVariables:
    """Klipper's saved variables. Every save, SAVE_VARIABLE or a QIDI Box module's, leaves a new dict."""

    def __init__(self, variables):
        self.allVariables = variables

    def save(self, name, value):
        self.allVariables = dict(self.allVariables, **{name: value})

    def cmd_SAVE_VARIABLE(self, gcmd):
        self.save(gcmd.params["VARIABLE"], ast.literal_eval(gcmd.params["VALUE"]))


class Webhooks:
    """Moonraker's spoolman_set_active_spool, once Moonraker connects with a [spoolman] section, and the installer's
    patch's vo_spoolman_find_tag, once finds_tags is set."""

    def __init__(self):
        self.connected, self.finds_tags, self.active, self.calls, self.finds = True, False, None, 0, []

    def call_remote_method(self, method, **params):
        if not self.connected or (method == spoolman.FIND_TAG_METHOD and not self.finds_tags):
            raise CommandError("Remote method '%s' not registered" % (method,))
        if method == spoolman.FIND_TAG_METHOD:
            self.finds.append(params)
            return
        self.active, self.calls = params["spool_id"], self.calls + 1


class Gcmd:
    error = CommandError

    def __init__(self, **params):
        self.params = dict((name, str(value)) for name, value in params.items())

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params[name]) if name in self.params else default

    def respond_info(self, message):
        Printer.console.append(message)


class Printer:
    console: list[str] = []

    def __init__(self, variables):
        self.reactor, self.handlers, self.commands = Reactor(), {}, {}
        self.save_variables, self.webhooks = SaveVariables(variables), Webhooks()
        self.command_error = CommandError
        Printer.console = []

    def get_reactor(self):
        return self.reactor

    def is_shutdown(self):
        return False

    def register_event_handler(self, event, handler):
        self.handlers[event] = handler

    def lookup_object(self, name, default=None):
        return {"gcode": self, "webhooks": self.webhooks, "save_variables": self.save_variables,
                "box_extras": object()}.get(name, default)

    def register_command(self, name, handler, desc=None):
        self.commands[name] = handler

    def create_gcode_command(self, command, commandline, params):
        return Gcmd(**params)

    def respond_info(self, message):
        Printer.console.append(message)


class SpoolmanTests(unittest.TestCase):
    def module(self, **variables):
        self.printer = Printer({"enable_box": 1, "box_count": 1, "last_load_slot": "slot1", **variables})
        module = spoolman.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.printer.handlers["klippy:ready"]()
        return module

    def slot(self, **params):
        self.printer.commands["VO_SPOOLMAN_SLOT"](Gcmd(**params))

    def read(self, slot, tag, uid=None):
        """vo_box_rfid's report of QIDI's read of a slot: the accepted tag and its UID, or None."""
        self.printer.handlers[spoolman.SLOT_READ_EVENT](slot, tag, uid)

    def answer(self, spool, **params):
        """Moonraker's answer to the oldest lookup not yet answered: the spool Spoolman links the tag to, or 0."""
        find = self.printer.webhooks.finds.pop(0)
        self.printer.commands["_VO_SPOOLMAN_TAG"](Gcmd(SLOT=find["slot"], TAG=find["tag"], SPOOL=spool,
                                                    READ=find["request"], **params))

    def tick(self):
        for timer in list(self.printer.reactor.timers):
            timer.waketime = timer.callback(self.printer.reactor.now)

    def status(self, module):
        return module.get_status(0)

    def restart(self):
        """Klipper restarting: a new module over the saved variables."""
        return self.module(**self.printer.save_variables.allVariables)

    def save(self, **variables):
        """QIDI's saves, such as a slot's state as its inlet sensor changes (0 when it clears) or last_load_slot."""
        for name, value in variables.items():
            self.printer.save_variables.save(name, value)
        self.tick()

    # Issue 803: a spool taken out of a slot stayed the slot's spool, so the next spool put in was charged to it.
    def test_an_ejected_slot_loses_its_spool_and_putting_the_spool_back_brings_it_back(self):
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot2": 41},
                             vo_spoolman_tags={"links": {}, "slots": {"slot2": THIRD}}, slot0=1, slot1=2, slot2=1)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=29)
        self.save(slot0=3)
        self.save(slot0=0)  # ejected
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 41})
        self.assertEqual(Printer.console[-1], "Spoolman: 1A is empty, so it no longer has spool 29.")
        self.save(slot0=3)
        self.read(0, None)  # an untagged spool in its place
        self.save(slot0=1)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 41})
        self.save(slot0=0)
        self.save(slot0=1)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30, "slot2": 41})

        # 1C's spool was given before its tag was followed, so only the slot knew the tag was 41's.
        self.save(slot2=0)
        self.save(slot2=1)
        self.read(2, THIRD)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30, "slot2": 41})

    def test_an_ejected_slot_stops_asking_for_a_spool(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=1, slot2=1)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=0)  # Without tracking
        self.read(2, SECOND)
        self.assertEqual(self.status(module)["needs_spool"], ["slot2"])
        self.save(slot0=0, slot2=0)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"], "Without tracking was for the spool taken out")

    def test_a_spool_given_to_an_empty_slot_stays_when_its_filament_goes_in(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0)
        self.slot(SLOT=0, SPOOL=29)
        module = self.restart()
        self.save(slot0=3)
        self.save(slot0=1)
        self.read(0, None)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})

    def test_a_new_tag_on_a_spool_given_to_the_empty_slot_becomes_its_tag(self):
        """A new tag read in a slot with a spool meant a swapped spool and cleared it, so a spool chosen before putting
        it in was dropped, and with registration on Spoolman gained a second spool for it."""
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0)
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.slot(SLOT=0, SPOOL=29)
        self.read(0, None)  # a read before the filament goes in doesn't count
        module = self.restart()
        self.printer.webhooks.finds_tags = True
        self.printer.save_variables.save("slot0", 3)
        self.read(0, FIRST, FIRST_UID)  # before the check sees the slot fill
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["link"], lookup["weight"]), (29, None))
        self.answer(29)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.assertEqual(Printer.console, ["Spoolman: 1A's tag is now spool 29's."])
        self.read(0, SECOND, SECOND_UID)  # only the first read: another tag later is another spool
        self.answer(0)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

        self.save(slot0=0)
        self.save(slot0=1)
        self.printer.webhooks.finds_tags = False
        self.read(0, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})

    def test_a_spool_given_to_an_empty_slot_waits_only_while_it_is_the_slots(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=0, slot2=0)
        self.slot(SLOT=0, SPOOL=29)
        self.slot(SLOT=2, SPOOL=29)  # moved before its filament went in
        self.save(slot0=1)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

        self.save(slot2=1)
        self.save(slot2=0)  # taken out again before a read
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

    def test_spoolmans_answer_for_a_spool_since_taken_out_changes_nothing(self):
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot0=1)
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.read(0, FIRST, FIRST_UID)
        self.save(slot0=0)
        self.answer(146)
        self.slot(SLOT=0, SPOOL=29)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.assertEqual(self.printer.webhooks.finds, [], "no stale read is linked to the spool given later")

    def test_slot_errors_count_as_filament_and_reset_forgets_what_slots_held(self):
        module = self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30}, slot0=1)
        self.tick()
        self.save(slot0=-1)
        self.save(slot0=-2)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29, "slot1": 30})
        self.save(slot0=0)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})
        self.slot(RESET=1)
        self.assertNotIn(spoolman.FILAMENT_VARIABLE, {
            name for name, value in self.printer.save_variables.allVariables.items() if value})

    def test_a_failed_save_still_lets_the_active_spool_follow_the_loaded_slot(self):
        self.module(vo_spoolman_spools={"slot0": 29, "slot2": 41}, slot0=1, slot2=1)
        self.tick()
        save_variables = self.printer.save_variables

        def failing(gcmd):
            raise CommandError("Unable to save variable")
        save_variables.cmd_SAVE_VARIABLE = failing
        with self.assertLogs(level="ERROR"):
            self.save(slot0=0, last_load_slot="slot2")
        self.assertEqual(self.printer.webhooks.active, 41)

    def test_a_slot_emptied_while_klipper_is_stopped_loses_its_spool_at_the_start(self):
        self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30}, slot0=1)
        self.tick()
        self.printer.save_variables.save("slot0", 0)
        module = self.restart()
        self.tick()
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})

    def test_a_loaded_slot_that_runs_out_keeps_its_spool_until_it_fills_again(self):
        """The filament still feeding after the inlet clears is the old spool's. A spool put in during the pause isn't,
        unless its tag or the operator says so."""
        module = self.module(vo_spoolman_spools={"slot1": 30}, slot1=2)
        self.tick()
        self.save(slot1=0)
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 30}, 30))
        module = self.restart()
        self.tick()
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({"slot1": 30}, 30))
        self.save(slot1=3)  # an untagged spool put in during the pause
        self.assertEqual((self.status(module)["spools"], self.printer.webhooks.active), ({}, None))
        self.assertEqual(Printer.console[-1], "Spoolman: 1B has a new spool, so it no longer has spool 30.")
        self.save(slot1=1, last_load_slot="slot16")
        self.read(1, None)
        self.assertEqual(self.status(module)["spools"], {})

    def test_a_spool_put_in_after_a_runout_keeps_the_spool_its_tag_or_the_operator_gives_it(self):
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot2": 41},
                             vo_spoolman_tags={"links": {SECOND: 31}, "slots": {}}, slot1=2, slot2=1)
        self.tick()
        self.save(slot1=0)
        self.printer.save_variables.save("slot1", 3)
        self.read(1, SECOND)  # read before the slot was seen filling
        self.save(slot1=1)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31, "slot2": 41})

        self.save(slot1=0)
        self.slot(SPOOL=32)  # chosen during the pause
        self.save(slot1=3)
        self.read(1, THIRD)  # a tag Valve Oil hasn't seen
        self.assertEqual(self.status(module)["spools"], {"slot1": 32, "slot2": 41})

        self.save(slot1=0)
        self.save(last_load_slot="slot2")  # the print carries on from another slot
        self.assertEqual(self.status(module)["spools"], {"slot2": 41})
        self.assertEqual(self.printer.webhooks.active, 41)

    def test_a_new_tagged_spool_never_charges_the_slots_old_spool(self):
        """Issue 480: a new spool in 1A kept 1A's old, empty spool, and an auto-reload to 1A charged the old spool. A
        tag that belongs to no spool clears the slot's spool and asks for one; a spool given to the slot then belongs
        to its tag."""
        module = self.module(vo_spoolman_spools={"slot0": 29, "slot1": 30})
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30})
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])
        self.assertIn("1A", Printer.console[-1])
        self.printer.save_variables.save("last_load_slot", "slot0")  # the auto-reload
        self.tick()
        self.assertIsNone(self.printer.webhooks.active)

        self.slot(SLOT=0, SPOOL=63)
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot0": 63, "slot1": 30})

    def test_without_tracking_stops_a_new_tag_asking_until_the_slot_reads_another(self):
        """Without tracking sent SPOOL=0, which left the unlinked tag waiting, so the slot stayed New spool. The choice
        lasts through reads of the same tag and a restart. Another tag asks again, and a spool given later still
        becomes the tag's spool."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])
        self.slot(SLOT=0, SPOOL=0)
        self.assertEqual(self.status(module)["needs_spool"], [])
        self.assertIn("1A goes without a spool", Printer.console[-1])
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], [])
        restarted = spoolman.load_config(types.SimpleNamespace(get_printer=lambda: self.printer))
        self.assertEqual(self.status(restarted)["needs_spool"], [])
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

        self.slot(SLOT=0, SPOOL=0)
        self.slot(SLOT=0, SPOOL=63)
        self.assertEqual(self.printer.save_variables.allVariables["vo_spoolman_untracked"], {})
        self.slot(SLOT=0, SPOOL=0)
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot0": 63, "slot1": 30}, "the tag is 63's")
        # Unassigning a spool whose tag is known is not Without tracking.
        self.assertEqual(self.printer.save_variables.allVariables["vo_spoolman_untracked"], {})

    def test_reset_forgets_slots_left_without_tracking(self):
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=0)
        self.slot(RESET=1)
        self.slot(SLOT=1, SPOOL=30)
        self.read(0, FIRST)
        self.assertEqual(self.status(module)["needs_spool"], ["slot0"])

    def test_a_tagged_spool_takes_its_spool_to_the_slot_its_tag_is_read_in(self):
        """Moving a spool between slots needs no picking: its tag brings its spool, which leaves the slot it was in,
        and the active spool follows when that slot is loaded."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=63)
        self.read(1, SECOND)
        self.slot(SPOOL=30)  # Fluidd's Change spool, which the Moonraker patch passes on for the loaded slot
        self.read(2, FIRST)
        self.assertEqual(self.status(module)["spools"], {"slot1": 30, "slot2": 63})
        self.printer.save_variables.save("last_load_slot", "slot2")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 63)
        self.read(0, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot2": 63})

        self.slot(SLOT=3, SPOOL=63)  # a spool given by hand to another slot leaves the one it was in
        self.assertEqual(self.status(module)["spools"], {"slot0": 30, "slot3": 63})

    def test_reads_without_a_tag_change_no_spool(self):
        """Untagged spools, and reads that miss a tag, can't be told apart: the slot keeps the spool it was given."""
        module = self.module(vo_spoolman_spools={"slot0": 29})
        self.read(0, None)
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=29)
        self.read(0, None)
        self.assertEqual(self.status(module)["spools"], {"slot0": 29})
        self.assertEqual(self.status(module)["needs_spool"], [])

    def test_without_slot_spools_the_active_spool_and_console_are_left_alone(self):
        """Operators who pick one active spool in Fluidd, without slot spools, see no change from tags."""
        module = self.module(slot0=1)
        self.printer.webhooks.active = 12
        self.read(0, FIRST)
        self.read(1, SECOND)
        self.save(slot0=0)
        self.assertEqual((self.printer.webhooks.active, self.printer.webhooks.calls), (12, 0))
        self.assertEqual(Printer.console, [])
        self.assertEqual(self.status(module)["spools"], {})
        self.assertNotIn(spoolman.FILAMENT_VARIABLE, self.printer.save_variables.allVariables)

    def test_reset_forgets_slot_spools_and_tags(self):
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(1, THIRD)
        self.slot(SPOOL=30)
        self.slot(RESET=1)
        self.read(1, THIRD)
        self.assertEqual(self.status(module), {"loaded_slot": "slot1", "spools": {}, "needs_spool": [], "tag_reads": {},
                                               "auto_create": False, "starting_weight": 0})

    def test_clearing_the_last_spool_clears_the_active_spool(self):
        """A spool cleared from the loaded slot, as the last spool anywhere, stayed Moonraker's active spool, so
        everything extruded afterwards kept charging it, and RESET left it active the same way. The cleared state
        behaves as a fresh one afterwards: the active spool is left alone."""
        self.module(vo_spoolman_spools={"slot1": 30})
        self.slot(SPOOL=31)  # Fluidd's Change spool, which the Moonraker patch passes on for the loaded slot
        self.assertEqual(self.printer.webhooks.active, 31)
        self.slot(SLOT=1, SPOOL=0)
        self.assertIsNone(self.printer.webhooks.active)
        self.printer.webhooks.active = 12  # picked by hand afterwards, as on a printer without slot spools
        self.tick()
        self.assertEqual((self.printer.webhooks.active, self.printer.webhooks.calls), (12, 2))
        self.slot(SPOOL=32)
        self.slot(RESET=1)
        self.assertIsNone(self.printer.webhooks.active)
        self.assertIn("No spool is active.", Printer.console[-1])
        self.slot(RESET=1)  # nothing was following the loaded slot, so nothing was cleared
        self.assertNotIn("No spool is active.", Printer.console[-1])

    def test_a_tag_linked_in_spoolman_brings_its_spool_the_first_time(self):
        """Issue 679: a tag linked to a spool in Spoolman still had to be given its spool once in Valve Oil. Spoolman's
        link now gives the slot its spool at the first read, even with no slot spools yet, and is kept for reads while
        Spoolman is away."""
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["slot"], lookup["tag"], lookup["uid"], lookup["weight"]), (0, FIRST, FIRST_UID, None))
        self.answer(146)
        self.assertEqual(self.status(module)["spools"], {"slot0": 146})
        self.assertEqual(Printer.console, ["Spoolman: 1A is spool 146, from its tag in Spoolman."])
        self.printer.save_variables.save("last_load_slot", "slot0")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 146)

        self.printer.webhooks.finds_tags = False  # Moonraker restarting, or no longer patched
        self.read(2, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot2": 146})

    def test_spoolmans_link_wins_over_the_one_valve_oil_learned(self):
        """A tag moved to another spool in Spoolman follows Spoolman; Valve Oil's link is used until it answers."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.read(0, FIRST)
        self.slot(SLOT=0, SPOOL=63)
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        self.answer(30)
        self.assertEqual(self.status(module)["spools"], {"slot0": 30})
        self.assertIn("taken off 1B", Printer.console[-1])
        self.read(0, FIRST, FIRST_UID)
        self.answer(0)  # unlinked in Spoolman since: the link Spoolman gave last stands
        self.assertEqual(self.status(module)["spools"], {"slot0": 30})

    def test_a_tag_spoolman_doesnt_know_asks_for_its_spool_once_spoolman_answers(self):
        """A new tag's request to choose a spool waits for Spoolman, so it isn't printed and then contradicted, and is
        printed when Spoolman has no spool for it or doesn't answer in time. A late answer still counts."""
        module = self.module(vo_spoolman_spools={"slot1": 30, "slot3": 31})
        self.printer.webhooks.finds_tags = True
        self.read(1, SECOND, SECOND_UID)
        self.assertEqual((Printer.console, self.status(module)["needs_spool"]), ([], []))
        self.answer(0)
        self.assertIn("1B has a spool with a new tag", Printer.console[-1])
        self.assertEqual(self.status(module)["needs_spool"], ["slot1"])

        Printer.console.clear()
        self.read(2, THIRD, "0BADCAFE")
        self.printer.reactor.now += spoolman.FIND_TAG_SECONDS
        self.tick()
        self.assertEqual(len(Printer.console), 1)
        self.assertIn("1C has a spool with a new tag", Printer.console[-1])
        self.assertEqual(self.status(module)["needs_spool"], ["slot1", "slot2"])
        self.answer(12)
        self.assertEqual(self.status(module)["spools"], {"slot2": 12, "slot3": 31})
        self.assertEqual(Printer.console[-1], "Spoolman: 1C is spool 12, from its tag in Spoolman.")

    def test_an_answer_for_a_read_since_replaced_changes_nothing(self):
        """Spoolman's answer can come after the spool moved to another slot, the slot read again, or the operator
        chose the slot's spool."""
        module = self.module(vo_spoolman_spools={"slot1": 30})
        self.printer.webhooks.finds_tags = True
        self.read(0, FIRST, FIRST_UID)
        self.read(3, FIRST, FIRST_UID)
        self.answer(63)
        self.answer(64)
        self.read(2, THIRD, "0BADCAFE")
        self.slot(SLOT=2, SPOOL=41)
        self.answer(65)
        self.read(1, SECOND, SECOND_UID)
        self.read(1, None)
        self.answer(66)
        self.assertEqual(self.status(module)["spools"], {"slot2": 41, "slot3": 64})

    def test_missing_weight_leaves_the_new_spool_for_manual_selection(self):
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1)
        self.assertTrue(self.status(module)["auto_create"])
        self.assertEqual(self.status(module)["starting_weight"], 0)
        self.read(1, FIRST, FIRST_UID)
        self.read(1, FIRST, FIRST_UID)
        self.answer(72)  # superseded by the second read
        self.assertEqual(module.spools(), {})
        self.answer(0)
        self.assertEqual(self.status(module)["tag_reads"], {})
        self.assertEqual(self.status(module)["needs_spool"], ["slot1"])
        self.assertEqual(self.printer.webhooks.finds, [])
        self.slot(SLOT=1, SPOOL=71)
        self.assertEqual(self.printer.webhooks.finds[0]["link"], 71)
        self.answer(71)
        self.assertEqual(self.printer.webhooks.active, 71)
        self.read(2, FIRST, FIRST_UID)
        self.assertIsNone(self.printer.webhooks.finds[0]["weight"])
        self.assertNotIn(FIRST_UID, str(self.status(module)) + str(self.printer.save_variables.allVariables))

    def test_manual_choice_and_reset_supersede_registration(self):
        module = self.module()
        self.printer.webhooks.finds_tags = True
        self.slot(AUTO_CREATE=1, WEIGHT=1000)
        self.assertEqual(self.status(module)["starting_weight"], 1000)
        self.read(1, FIRST, FIRST_UID)
        self.assertEqual(self.printer.webhooks.finds[0]["weight"], 1000)
        self.slot(SLOT=1, SPOOL=31)
        self.answer(72)
        self.assertEqual(module.spools(), {1: 31})
        self.assertEqual(self.printer.webhooks.finds[0]["link"], 31)
        self.slot(RESET=1)
        self.answer(31)
        self.assertEqual(module.spools(), {})
        self.slot(AUTO_CREATE=0)
        self.assertFalse(self.status(module)["auto_create"])
        self.read(1, FIRST, FIRST_UID)
        self.assertIsNone(self.printer.webhooks.finds[0]["weight"])
        # Turning creation back on keeps the starting weight. WEIGHT=0 goes back to the catalog's.
        self.assertEqual(self.status(module)["starting_weight"], 1000)
        self.slot(AUTO_CREATE=1)
        self.assertEqual((self.status(module)["auto_create"], self.status(module)["starting_weight"]), (True, 1000))
        self.slot(AUTO_CREATE=1, WEIGHT=0)
        self.assertEqual(self.status(module)["starting_weight"], 0)

    def test_moonraker_unavailable_retries_without_errors(self):
        self.module(vo_spoolman_spools={"slot1": 30})
        self.printer.webhooks.connected = False
        self.tick()
        self.printer.webhooks.connected = True
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 30)
    # The USB tag reader reports the external spool's tags as slot 16's reads (vo_usb_tag_reader).
    def test_the_external_spools_tag_brings_its_spool_and_follows_it_to_and_from_the_box(self):
        module = self.module(enable_box=0)
        self.printer.webhooks.finds_tags = True
        self.read(16, FIRST, FIRST_UID)
        lookup, = self.printer.webhooks.finds
        self.assertEqual((lookup["slot"], lookup["tag"]), (16, FIRST))
        self.answer(146)
        self.assertEqual(self.status(module)["spools"], {"slot16": 146})
        self.assertEqual(Printer.console[-1], "Spoolman: External spool is spool 146, from its tag in Spoolman.")
        self.tick()
        self.assertEqual(self.printer.webhooks.active, 146)
        # The same spool put in a Box slot takes its spool there, and back.
        self.printer.webhooks.finds_tags = False
        self.read(2, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot2": 146})
        self.read(16, FIRST, FIRST_UID)
        self.assertEqual(self.status(module)["spools"], {"slot16": 146})

    def test_a_new_tag_on_the_external_spool_clears_its_old_spool(self):
        """As for a Box slot: the external spool's old spool isn't charged for the new one."""
        module = self.module(enable_box=0, vo_spoolman_spools={"slot1": 31, "slot16": 30})
        self.read(16, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31})
        self.assertEqual(self.status(module)["needs_spool"], ["slot16"])
        self.assertIn("External spool has a spool with a new tag", Printer.console[-1])
        self.slot(SLOT=16, SPOOL=63)
        self.read(16, SECOND)
        self.assertEqual(self.status(module)["spools"], {"slot1": 31, "slot16": 63})


if __name__ == "__main__":
    unittest.main()
