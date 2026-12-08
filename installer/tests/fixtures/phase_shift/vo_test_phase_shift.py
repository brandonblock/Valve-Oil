# Batch-mode test module for Valve Oil's Klipper position filter, copied into
# a test copy of klipper/klippy/extras by installer/tests/klipper/
# test_phase_shift_steps.py. It installs a phase_shift with constant tables
# through MCU_stepper.set_position_filter() and mutes it for homing and
# probing moves the way a phase correction module must in this tree.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math
import chelper

class TestPhaseShift:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.filters = {}
        self.homing = []
        self.printer.register_event_handler("homing:homing_move_begin",
                                            self._homing_move_begin)
        self.printer.register_event_handler("homing:homing_move_end",
                                            self._homing_move_end)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command("TEST_PHASE_SHIFT", self.cmd_TEST_PHASE_SHIFT)
        gcode.register_command("TEST_MAX_ERROR", self.cmd_TEST_MAX_ERROR)
        gcode.register_command("TEST_FLUSH", self.cmd_TEST_FLUSH)
    def _stepper(self, gcmd):
        name = gcmd.get('STEPPER')
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        for s in kin.get_steppers():
            if s.get_name() == name:
                return s
        raise gcmd.error("Unknown stepper %s" % (name,))
    def _homing_move_begin(self, hmove):
        # homing.py sends this before its own flush. Flush first, then mute,
        # so the steps of the moves queued before homing keep their shift.
        self.printer.lookup_object('toolhead').flush_step_generation()
        ffi_main, ffi_lib = chelper.get_ffi()
        for ps in self.filters.values():
            ffi_lib.phase_shift_set_mute(ps, 1)
        mq = self.printer.lookup_object('motion_queuing')
        self.homing.append(mq.last_step_gen_time)
    def _homing_move_end(self, hmove):
        # homing.py sends this after its closing flush, so every step of
        # the homing move was generated muted
        ffi_main, ffi_lib = chelper.get_ffi()
        for ps in self.filters.values():
            ffi_lib.phase_shift_set_mute(ps, 0)
        mq = self.printer.lookup_object('motion_queuing')
        logging.info("vo_test_phase_shift muted %.9f %.9f",
                     self.homing[-1], mq.last_step_gen_time)
    def cmd_TEST_FLUSH(self, gcmd):
        # The same flush and window rescan as set_position_filter()
        self.printer.lookup_object('toolhead').flush_step_generation()
        mq = self.printer.lookup_object('motion_queuing')
        mq.check_step_generation_scan_windows()
    def cmd_TEST_MAX_ERROR(self, gcmd):
        stepper = self._stepper(gcmd)
        value = gcmd.get_float('VALUE', None)
        stepper.set_max_error(value)
        gcmd.respond_info("%s max_error %.9f"
                          % (stepper.get_name(), stepper.get_max_error()))
    def cmd_TEST_PHASE_SHIFT(self, gcmd):
        stepper = self._stepper(gcmd)
        name = stepper.get_name()
        if gcmd.get_int('OFF', 0):
            stepper.set_position_filter(None)
            self.filters.pop(name, None)
            return
        ffi_main, ffi_lib = chelper.get_ffi()
        ps = self.filters.get(name)
        if ps is None:
            ps = ffi_main.gc(ffi_lib.phase_shift_alloc(),
                             ffi_lib.phase_shift_free)
        harmonic = gcmd.get_int('H', 4)
        mag = gcmd.get_float('MAG', 0.)
        pha = gcmd.get_float('PHA', 0.)
        mscnt = gcmd.get_float('MSCNT', 0.)
        ref_mcu = gcmd.get_int('REF', stepper.get_mcu_position())
        # 4 full steps per electrical period, angle up with MCU position
        microsteps = 128. / 4.
        period = 4. * microsteps * stepper.get_step_dist()
        k = 2. * math.pi / period
        if gcmd.get_int('INVERT', 0):
            k = -k
        self.printer.lookup_object('toolhead').flush_step_generation()
        ffi_lib.phase_shift_set_params(
            ps, ref_mcu * stepper.get_step_dist(),
            2. * math.pi * mscnt / 1024., k, gcmd.get_float('VMIN', 0.5),
            gcmd.get_float('VFULL', 2.4), gcmd.get_float('VFADE0', 0.),
            gcmd.get_float('VFADE1', 0.), gcmd.get_float('VBAND', 2.4))
        hs = ffi_main.new("int[]", [harmonic])
        ffi_lib.phase_shift_set_harmonics(ps, 1, hs)
        for d in (0, 1):
            ffi_lib.phase_shift_set_table(
                ps, d, 0, 1, ffi_main.new("double[]", [10.]),
                ffi_main.new("double[]", [mag]),
                ffi_main.new("double[]", [pha]))
        self.filters[name] = ps
        stepper.set_position_filter(ps)

def load_config(config):
    return TestPhaseShift(config)
