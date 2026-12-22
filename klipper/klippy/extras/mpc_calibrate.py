# Calibration of the hotend's model for MPC (control_mpc.py)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import logging, math
from . import control_mpc

DEFAULT_TARGET = 200.
MIN_TARGET = 150.
# The sensor trails the block at full power, so the nozzle passes the target
# before it stops
MAX_TEMP_MARGIN = 40.
# A hotter hotend cools to this first, as the heat-up shows how the heater
# weakens
START_TEMP = 80.
# The heater then turns on and off around the target, which shows how far the
# sensor trails the block. The heat-up doesn't, as it also warms metal around
# the block that follows slowly. The mean output is what holds the target.
SWING_TIME, SWING_BAND = 40., 1.
# The same with the part fan at each other speed, and then off again. How long
# the hotend gets to settle at each, the swings measured after that, and the
# longest wait for them.
FAN_SETTLE_TIME, FAN_SWINGS, MAX_FAN_TIME = 8., 2, 60.
# Changes slower than this are left out of the fit to the swings
SWING_WINDOW = 12.
POLL_TIME = .25
# The most rounds the fit takes, and the readings' error it expects
MAX_FIT_ROUNDS, READING_ERROR = 30, .1
# How much more the swings count than the heat-up
SWING_WEIGHT = 3.
# Mean errors of the fitted heat-up and swings above which nothing is saved
MAX_FIT_ERROR, MAX_SWING_ERROR = 1., .4

class MPCCalibrate:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.printer.register_event_handler("klippy:connect",
                                            self._handle_connect)
    def _handle_connect(self):
        gcode = self.printer.lookup_object('gcode')
        self.heaters = self.printer.lookup_object('heaters')
        for name in self.heaters.get_all_heaters():
            short_name = name.split()[-1]
            if self.heaters.lookup_heater(short_name).is_hotend:
                gcode.register_mux_command('MPC_CALIBRATE', 'HEATER',
                                           short_name, self.cmd_MPC_CALIBRATE,
                                           desc=self.cmd_MPC_CALIBRATE_help)
    cmd_MPC_CALIBRATE_help = "Measure the hotend for MPC temperature control"
    def cmd_MPC_CALIBRATE(self, gcmd):
        self.heater = heater = self.heaters.lookup_heater(gcmd.get('HEATER'))
        self.heater_power = heater.heater_power
        target = gcmd.get_float('TARGET', DEFAULT_TARGET, minval=MIN_TARGET,
                                maxval=heater.max_temp - MAX_TEMP_MARGIN)
        steps = gcmd.get_int('FAN_BREAKPOINTS', 3, minval=2, maxval=11)
        self.printer.lookup_object('toolhead').get_last_move_time()
        self.part_fan = self.printer.lookup_object(control_mpc.PART_FAN, None)
        fan_speed = 0.
        if self.part_fan is not None:
            eventtime = self.reactor.monotonic()
            fan_speed = self.part_fan.get_status(eventtime)['speed']
        self.abort_epoch = self.heaters.abort_epoch
        heat_up = ControlHeatUp(heater)
        old_control = heater.set_control(heat_up)
        try:
            model, error, swing_error = self._measure(gcmd, heat_up, target,
                                                      steps)
        finally:
            heater.set_control(old_control)
            self._set_fan(fan_speed)
        logging.info("MPC calibration: %s, mean errors %.2f and %.2f",
                     vars(model), error, swing_error)
        if error > MAX_FIT_ERROR or swing_error > MAX_SWING_ERROR:
            raise gcmd.error("MPC_CALIBRATE couldn't match the hotend's"
                             " temperatures (%.1f C and %.1f C off), so"
                             " nothing was saved" % (error, swing_error))
        values = {
            'control': 'mpc',
            'heater_power': "%.1f" % (model.heater_power,),
            'heater_power_drop': "%.5f" % (model.heater_power_drop,),
            'block_heat_capacity': "%.4f" % (model.block_heat_capacity,),
            'metal_heat_capacity': "%.4f" % (model.metal_heat_capacity,),
            'metal_transfer': "%.4f" % (model.metal_transfer,),
            'sensor_responsiveness': "%.4f" % (model.sensor_responsiveness,),
            'ambient_transfer': "%.5f" % (model.ambient_transfer,),
            'fan_ambient_transfer': ", ".join(
                ["%.5f" % (v,) for v in model.fan_ambient_transfer])}
        configfile = self.printer.lookup_object('configfile')
        for option, value in values.items():
            configfile.set(heater.get_name(), option, value)
        gcmd.respond_info(
            "MPC parameters: %s\n"
            "The SAVE_CONFIG command will update the printer config file\n"
            "with these parameters and restart the printer."
            % (" ".join(["%s=%s" % (option, value.replace(" ", ""))
                         for option, value in values.items()]),))
    def _measure(self, gcmd, heat_up, target, steps):
        # The part fan cools the hotend faster, and is off for the heat-up
        if self.heater.last_temp > START_TEMP:
            gcmd.respond_info("MPC_CALIBRATE: cooling to %.0f" % (START_TEMP,))
            self._set_fan(1.)
            while self.heater.last_temp > START_TEMP:
                self._pause()
        self._set_fan(0.)
        gcmd.respond_info("MPC_CALIBRATE: heating to %.0f" % (target,))
        self.heater.set_temp(target)
        while heat_up.swing_start is None:
            self._pause()
        speeds = [0.]
        if self.part_fan is not None:
            speeds = [i / (steps - 1.) for i in range(steps)] + [0.]
        parts = []
        for speed in speeds:
            gcmd.respond_info("MPC_CALIBRATE: measuring with the part fan at"
                              " %.0f%%" % (speed * 100.,))
            self._set_fan(speed)
            start, elapsed, swings = len(heat_up.samples), 0., 0
            while (elapsed < SWING_TIME if not parts else
                   elapsed < MAX_FAN_TIME and swings < FAN_SWINGS):
                self._pause()
                part = heat_up.samples[start:]
                if part:
                    elapsed = part[-1][0] - part[0][0]
                    swings = len(get_swing_starts(part)) - 1
            parts.append(part)
        self.heater.set_temp(0.)
        return self._fit(heat_up.samples[:heat_up.swing_start], parts)
    def _pause(self, delay=POLL_TIME):
        if self.printer.is_shutdown():
            raise self.printer.command_error("Printer is shutdown")
        if self.heaters.abort_epoch != self.abort_epoch:
            raise self.printer.command_error("MPC_CALIBRATE stopped")
        return self.reactor.pause(self.reactor.monotonic() + delay)
    def _set_fan(self, speed):
        if self.part_fan is not None:
            self.part_fan.fan.set_speed(speed)
    def _fit(self, heating, parts):
        # The controller starts from this air temperature too, and learns the
        # rest
        ambient_temp = control_mpc.AMBIENT_TEMP
        samples = heating + parts[0]
        # Readings to each side of one that show what changes slowly
        half = int(len(parts[0]) * SWING_WINDOW / SWING_TIME / 2.)
        levels = [self._get_level(part) for part in parts]
        def make_model(params):
            drop, capacity, metal_capacity, metal_transfer, response = params
            model = control_mpc.MPCModel(
                self.heater_power, drop * .01, math.exp(capacity),
                math.exp(metal_capacity), math.exp(metal_transfer),
                math.exp(response), 0.)
            # The heat that holds the hotend is what the block loses there
            transfer = [output * model.get_heater_power(temp)
                        / (temp - ambient_temp) for _, temp, output in levels]
            model.ambient_transfer = transfer[-1]
            if len(transfer) > 1:
                # The hotend needs less and less power as all of it warms, so
                # each fan speed compares with the fan off at the same time
                first, last = levels[0][0], levels[-1][0]
                model.fan_ambient_transfer = tuple(
                    [transfer[-1] + max(0., value - transfer[0]
                                        - (transfer[-1] - transfer[0])
                                        * (level[0] - first) / (last - first))
                     for value, level in zip(transfer[:-1], levels)])
            return model
        def get_errors(params):
            model = make_model(params)
            # The measured part is with the fan off and the hotend not yet warm
            transfer = (levels[0][2] * model.get_heater_power(levels[0][1])
                        / (levels[0][1] - ambient_temp))
            block = metal = wall = sensor = samples[0][1]
            last_time, output, next_output = samples[0][0], 0., 0.
            errors = []
            for read_time, temp, value in samples:
                interval = read_time - last_time
                change = ((output * model.get_heater_power(block)
                           - (block - ambient_temp) * transfer
                           - (block - metal) * model.metal_transfer)
                          * interval / model.block_heat_capacity)
                metal = model.follow_metal(block, metal, interval)
                block += change
                wall, sensor = model.follow_block(block - .5 * change, wall,
                                                  sensor, interval)
                errors.append(temp - sensor)
                # An output applies one report time after its reading
                last_time, output, next_output = read_time, next_output, value
            swings = errors[len(heating):]
            sums = [0.]
            for e in swings:
                sums.append(sums[-1] + e)
            return (errors[:len(heating)],
                    [swings[i] - (sums[i+half+1] - sums[i-half])
                     / (2 * half + 1)
                     for i in range(half, len(swings) - half)])
        # The heat-up's heat, and how a small heater in some metal starts out
        energy = sum([before[2] * (after[0] - before[0]) for before, after
                      in zip(heating, heating[1:])]) * self.heater_power
        capacity = math.log(energy / (heating[-1][1] - heating[0][1]) / 2.)
        params = self._minimize(get_errors, [.3, capacity, capacity, 0., 0.])
        return (make_model(params),) + tuple(
            [sum([abs(e) for e in errors]) / len(errors)
             for errors in get_errors(params)])
    def _get_level(self, part):
        # Mean time, temperature and output over the last whole swings, from
        # one start of the heater to another
        starts = get_swing_starts(part)[-1-FAN_SWINGS:]
        if len(starts) > 1:
            part = part[starts[0]:starts[-1]]
        return [sum(values) / len(part) for values in zip(*part)]
    def _minimize(self, get_errors, params):
        # Levenberg-Marquardt on the mean absolute errors, which let a stray
        # reading count for little
        def get_residuals(params):
            # Klipper has other work to do meanwhile
            self._pause(.001)
            heat_up, swings = get_errors(params)
            return ([e / len(heat_up) for e in heat_up]
                    + [e * SWING_WEIGHT / len(swings) for e in swings]), (
                        [1. / len(heat_up)] * len(heat_up)
                        + [SWING_WEIGHT / len(swings)] * len(swings))
        def get_total(residuals):
            return sum([abs(e) for e in residuals])
        count = len(params)
        residuals, scales = get_residuals(params)
        damping = .01
        for _ in range(MAX_FIT_ROUNDS):
            slopes = []
            for i in range(count):
                moved = list(params)
                moved[i] += .01
                slopes.append([(b - a) / .01 for a, b in
                               zip(residuals, get_residuals(moved)[0])])
            weights = [scale / max(abs(e), READING_ERROR * scale)
                       for e, scale in zip(residuals, scales)]
            matrix = [[sum([w * a * b for w, a, b in
                            zip(weights, slopes[i], slopes[j])])
                       for j in range(count)] for i in range(count)]
            vector = [-sum([w * a * e for w, a, e in
                            zip(weights, slopes[i], residuals)])
                      for i in range(count)]
            total = get_total(residuals)
            while damping < 1000.:
                step = solve([[v * (1. + damping) + 1e-9 if i == j else v
                               for j, v in enumerate(row)]
                              for i, row in enumerate(matrix)], vector)
                moved = [p + max(-.5, min(.5, s))
                         for p, s in zip(params, step)]
                moved[0] = max(0., min(1., moved[0]))
                new_residuals = get_residuals(moved)[0]
                if get_total(new_residuals) < total:
                    break
                damping *= 5.
            else:
                break
            params, residuals = moved, new_residuals
            damping *= .2
            if total - get_total(residuals) < .001 * total:
                break
        return params

def get_swing_starts(part):
    # Where the heater turns on once the hotend has settled
    return [i for i in range(1, len(part)) if part[i][2] > part[i-1][2]
            and part[i][0] >= part[0][0] + FAN_SETTLE_TIME]

def solve(matrix, vector):
    # Gaussian elimination, for a positive definite matrix
    rows = [row + [v] for row, v in zip(matrix, vector)]
    count = len(rows)
    for i in range(count):
        for j in range(i + 1, count):
            factor = rows[j][i] / rows[i][i]
            rows[j] = [b - factor * a for a, b in zip(rows[i], rows[j])]
    result = [0.] * count
    for i in reversed(range(count)):
        known = sum([rows[i][j] * result[j] for j in range(i + 1, count)])
        result[i] = (rows[i][count] - known) / rows[i][i]
    return result

class ControlHeatUp:
    # Full power up to the target, then on and off around it, with the readings
    # kept
    def __init__(self, heater):
        self.heater = heater
        self.soft_start = heater.get_soft_start()
        self.heating = True
        self.temps = []
        self.samples = []
        # Index of the first reading at the target
        self.swing_start = None
    def temperature_update(self, read_time, temp, target_temp):
        # The middle of three readings, so a stray one doesn't switch it
        self.temps = (self.temps + [temp])[-3:]
        middle = sorted(self.temps)[len(self.temps) // 2]
        if middle >= target_temp:
            self.heating = False
            if target_temp > 0. and self.swing_start is None:
                self.swing_start = len(self.samples)
        elif middle < target_temp - SWING_BAND:
            self.heating = True
        value = 0.
        if self.heating:
            value = self.heater.get_max_power()
        value = self.soft_start.limit(read_time, target_temp, value)
        self.heater.set_pwm(read_time, value)
        if target_temp > 0.:
            self.samples.append((read_time, temp, self.heater.last_pwm_value))
    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return True

def load_config(config):
    return MPCCalibrate(config)
