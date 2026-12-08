# Batch-mode stand-ins for vo_phase_correction, copied into a test copy of
# klipper/klippy/extras by installer/tests/klipper/
# test_phase_correction_steps.py and test_phase_correction_session.py:
# - TMC2240 objects for stepper_x and stepper_y whose microstep counter
#   follows the MCU position from a rest half a microstep off the grid, as
#   the Plus 5's do
# - a resonance tester naming an accelerometer, which batch mode can't have
# - the position sync after a homing move, which batch mode skips because
#   it can't query the MCU. It is sent where it comes on a printer, from the
#   endstop's trsync stop in home_wait for each of the move's steppers,
#   before homing.py flushes step generation. Only the event is sent; the
#   step queue reset that comes with it on a printer is left out, so the
#   streams stay comparable.
# - with plant: True, an accelerometer that samples a simulated toolhead.
#   Each motor's rotor runs off its steps by an error at H1, H2 and H4 of
#   its electrical angle (taken from the counter above). The steps are the
#   toolhead's commanded moves (as the toolhead queues them) plus the shift
#   the motor's installed step filter adds (chelper's phase_shift_eval). The
#   accelerometer reads the second derivative of that ripple along the
#   motor's direction, gravity and seeded noise, 1600 times a second.
# It also flushes and logs the step generation time at each homing move's
# begin and end,
# the toolhead's limits and input shaping at a G-code error, and registers
# TEST_FLUSH, TEST_FILTERS, TEST_TX_BYTES and TEST_STATE.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import bisect, json, logging, math, os, random
import chelper, mcu

REST = 100      # MSCNT at MCU position 0; 100 is 4 mod 8
FS = 1600.
NOISE = 30.     # mm/s^2
DELTA = .0001   # s, the second difference's step
# Each motor's rotor error: (harmonic, mm, phase)
ERRORS = {"stepper_x": ((1, .002, .4), (2, .004, 2.9), (4, .003, 1.5)),
          "stepper_y": ((1, .0015, -1.), (2, .0035, .9), (4, .0025, -2.))}
# CoreXY: the toolhead's displacement per mm of each motor
VECTORS = {"stepper_x": (.5, .5), "stepper_y": (.5, -.5)}


class Fields:
    def lookup_register(self, name, default=None):
        return {"mscnt": "MSCNT", "mres": "CHOPCONF"}.get(name, default)
    def get_field(self, name, reg_value=None, reg_name=None):
        if name == "mscnt":
            return reg_value
        return 3        # mres: 32 microsteps, 128 phases


class FakeTmc:
    def __init__(self, printer, name):
        self.printer, self.name = printer, name
        self.fields = Fields()
        self.mcu_tmc = self
    def _stepper(self):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        return [s for s in kin.get_steppers() if s.get_name() == self.name][0]
    def get_register(self, register):
        s = self._stepper()
        sign = 1 if s.get_dir_inverted()[0] else -1
        counter = (REST + sign * 8 * s.get_mcu_position()) % 1024
        logging.info("vo_test_phase_correction_fakes read %s %d at %d",
                     self.name, counter, s.get_mcu_position())
        return counter
    def get_status(self, eventtime=None):
        return {"run_current": 1.07}


class FakeChip:
    name = "fake_accel"
    def start_internal_client(self):
        raise RuntimeError("no accelerometer in batch mode")


class PlantChip:
    name = "plant_accel"
    def __init__(self, plant):
        self.plant = plant
        self.batch_bulk = self
        self.clients = []
        self.next_time = None
        self.timer = None
    def start_internal_client(self):
        raise RuntimeError("the bulk client is used")
    def add_client(self, callback):
        reactor = self.plant.printer.get_reactor()
        if self.timer is None:
            self.timer = reactor.register_timer(self._tick)
        self.clients.append(callback)
        if self.next_time is None:
            self.next_time = self.plant.toolhead.print_time
        reactor.update_timer(self.timer, reactor.monotonic() + .05)
    def _tick(self, eventtime):
        # A sample just past the toolhead's queued moves ends each window.
        until = self.plant.toolhead.print_time + .01
        while self.clients and self.next_time <= until:
            data = []
            while self.next_time <= until and len(data) < 800:
                data.append(self.plant.sample(self.next_time))
                self.next_time += 1. / FS
            for callback in list(self.clients):
                if not callback({"data": data}):
                    self.clients.remove(callback)
        if not self.clients:
            self.next_time = None
            return self.plant.printer.get_reactor().NEVER
        return eventtime + .05


class Plant:
    def __init__(self, printer):
        self.printer = printer
        self.toolhead = None
        self.moves, self.starts = [], []
        self.random = random.Random(7)
        self.lib = chelper.get_ffi()[1]
        printer.register_event_handler("klippy:connect", self._connect)
    def _connect(self):
        self.toolhead = toolhead = self.printer.lookup_object('toolhead')
        kin = toolhead.get_kinematics()
        self.steppers = [s for s in kin.get_steppers()
                         if s.get_name() in ERRORS]
        original = toolhead.trapq_append

        def append(tq, print_time, *args):
            if tq == toolhead.trapq:
                self.starts.append(print_time)
                self.moves.append((print_time,) + tuple(args))
            return original(tq, print_time, *args)
        toolhead.trapq_append = append
        self.rest = list(toolhead.get_position()[:3])
    def position(self, t):
        i = bisect.bisect_right(self.starts, t) - 1
        if i < 0:
            return self.rest
        (start, accel_t, cruise_t, decel_t, sx, sy, sz, rx, ry, rz,
         start_v, cruise_v, accel) = self.moves[i]
        tau = t - start
        if tau < accel_t:
            d = start_v * tau + .5 * accel * tau * tau
        else:
            d = start_v * accel_t + .5 * accel * accel_t * accel_t
            tau -= accel_t
            if tau < cruise_t:
                d += cruise_v * tau
            else:
                d += cruise_v * cruise_t
                tau = min(tau - cruise_t, decel_t)
                d += cruise_v * tau - .5 * accel * tau * tau
        return [sx + rx * d, sy + ry * d, sz + rz * d]
    def ripple(self, s, pos, v):
        ps = s.get_position_filter()
        shift = self.lib.phase_shift_eval(ps, pos, v) if ps is not None else 0.
        sign = 1 if s.get_dir_inverted()[0] else -1
        theta = 2. * math.pi * (REST + sign * 8. * (pos + shift)
                                / s.get_step_dist()) / 1024.
        return shift + sum(mm * math.sin(h * theta + phase)
                           for h, mm, phase in ERRORS[s.get_name()])
    def sample(self, t):
        ax = ay = 0.
        for s in self.steppers:
            offset = -s.mcu_to_commanded_position(0)
            p = [s.calc_position_from_coord(self.position(t + k * DELTA))
                 + offset for k in (-1, 0, 1)]
            v = (p[2] - p[0]) / (2. * DELTA)
            r = [self.ripple(s, q, v) for q in p]
            a = (r[0] - 2. * r[1] + r[2]) / (DELTA * DELTA)
            ux, uy = VECTORS[s.get_name()]
            ax += ux * a
            ay += uy * a
        g = self.random.gauss
        return (t, ax + NOISE * g(0., 1.), ay + NOISE * g(0., 1.),
                9810. + NOISE * g(0., 1.))


class Fakes:
    def __init__(self, config):
        self.printer = printer = config.get_printer()
        for name in ("stepper_x", "stepper_y"):
            printer.add_object("tmc2240 " + name, FakeTmc(printer, name))
        self.plant = None
        chip_name = "fake_accel"
        if config.getboolean('plant', False):
            self.plant = Plant(printer)
            chip_name = "plant_accel"
            printer.add_object(chip_name, PlantChip(self.plant))
        else:
            printer.add_object(chip_name, FakeChip())

        class Tester:
            accel_chip_names = [("xy", chip_name)]
            probe_points = [(162., 162., 10.)]
        printer.add_object("resonance_tester", Tester())
        printer.register_event_handler("gcode:command_error", self._error)
        original = mcu.MCU_trsync.stop

        def stop(trsync):
            steppers = list(trsync._steppers)
            reason = original(trsync)
            if trsync._mcu.is_fileoutput():
                for s in steppers:
                    printer.send_event("stepper:sync_mcu_position", s)
            return reason
        mcu.MCU_trsync.stop = stop
        self.homing = []
        printer.register_event_handler("homing:homing_move_begin",
                                       self._begin)
        printer.register_event_handler("homing:homing_move_end", self._end)
        gcode = printer.lookup_object('gcode')
        gcode.register_command("TEST_FLUSH", self.cmd_TEST_FLUSH)
        gcode.register_command("TEST_TX_BYTES", self.cmd_TEST_TX_BYTES)
        gcode.register_command("TEST_FILTERS", self.cmd_TEST_FILTERS)
        gcode.register_command("TEST_STATE", self.cmd_TEST_STATE)
    def _begin(self, hmove):
        # Registered after vo_phase_correction's handler, which flushed if a
        # filter is on. The flush here makes runs with and without the
        # correction start each logged window at the same point.
        self.printer.lookup_object('toolhead').flush_step_generation()
        mq = self.printer.lookup_object('motion_queuing')
        self.homing.append(mq.last_step_gen_time)
    def _end(self, hmove):
        mq = self.printer.lookup_object('motion_queuing')
        logging.info("vo_test_phase_correction_fakes muted %.9f %.9f",
                     self.homing[-1], mq.last_step_gen_time)
    def cmd_TEST_FLUSH(self, gcmd):
        # The same flush and window rescan as set_position_filter()
        self.printer.lookup_object('toolhead').flush_step_generation()
        mq = self.printer.lookup_object('motion_queuing')
        mq.check_step_generation_scan_windows()
    def _state(self, when):
        toolhead = self.printer.lookup_object('toolhead')
        status = toolhead.get_status(self.printer.get_reactor().monotonic())
        shaper = self.printer.lookup_object('input_shaper')
        state = {"when": when, "max_accel": status['max_accel'],
                 "minimum_cruise_ratio": status['minimum_cruise_ratio'],
                 "square_corner_velocity": status['square_corner_velocity'],
                 "shaping": all(s.saved is None for s in shaper.shapers)}
        if self.plant is not None:
            # Each move's start and end X, Y
            state["moves"] = [
                [m[4], m[5]] + self.plant.position(sum(m[:4]))[:2]
                for m in self.plant.moves]
        logging.info("vo_test_phase_correction_fakes state %s",
                     json.dumps(state))
    def _error(self, *args):
        self._state("error")
    def cmd_TEST_STATE(self, gcmd):
        self._state(gcmd.get('WHEN', 'end'))
    def cmd_TEST_FILTERS(self, gcmd):
        kin = self.printer.lookup_object('toolhead').get_kinematics()
        s = [s for s in kin.get_steppers() if s.get_name() == "stepper_x"][0]
        logging.info("vo_test_phase_correction_fakes filters %s %s",
                     s.get_max_error(), s.get_position_filter() is not None)
    def cmd_TEST_TX_BYTES(self, gcmd):
        module = self.printer.lookup_object('vo_phase_correction')
        logging.info("vo_test_phase_correction_fakes tx_bytes %s",
                     module._tx_bytes(module.motors[0]))


def load_config(config):
    return Fakes(config)
