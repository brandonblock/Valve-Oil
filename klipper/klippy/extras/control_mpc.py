# Model predictive control (MPC) of the hotend heater
#
# The control law and the model come from Kalico's control_mpc.py
# (https://github.com/KalicoCrew/kalico), which follows Marlin's MPC. The
# model is a heater block that the heater warms and that the air, the part fan
# and the filament cool, and a sensor that follows the block. Each reading
# corrects the model, and the output is the power that brings the block to the
# target plus the power it's about to lose.
#
# Differences from Kalico's:
# - The model runs on the power the board really applied. A new output starts
#   one report time after its reading, and Heater.set_pwm() skips small
#   changes.
# - The metal around the block takes and gives heat too. Without it, the power
#   falls too early in a heat-up.
# - The filament cools that metal and not the block, as the block follows a
#   change of the flow some seconds late. Taking the heat from the block at
#   once made the Smart 5's nozzle dip 1 C when the flow fell.
# - The sensor trails the block by two lags, as its reading starts to follow
#   late.
# - MPC_CALIBRATE fits the model to on and off swings around the target, and
#   takes the losses from their mean power rather than from long holds. The
#   fastest two readings of the heat-up, which Kalico uses, show the slow metal
#   around the block as well, and a MAX6675's 0.25 C steps spoil them.
# - The heater gives less power the hotter it is, as a ceramic one does. The
#   Smart 5's gives about 1.4 times as much at 60 C as at 200 C.
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import math

AMBIENT_TEMP = 25.
# The hotend heater's power at POWER_TEMP, in W. The rest of the model is
# measured against it, so it only sets how much the filament's heat counts.
DEFAULT_HEATER_POWER = 50.
POWER_TEMP = 200.
# The heat 1 mm^3 of filament takes per degree, in J, close to PLA's and
# PETG's
FILAMENT_HEAT = 0.00225
# Seconds to bring the block to the target
TARGET_REACH_TIME = 2.
# The share of the model's error a reading corrects, per second
SMOOTHING = 0.83
# Least change of the modelled ambient temperature, in C/s, and how slowly the
# block has to change for it to be learned while the heater is at its limit
MIN_AMBIENT_CHANGE = 1.
STEADY_STATE_RATE = 0.5
# Without a reading for this long the model starts over from the sensor
MAX_READING_GAP = 1.
PART_FAN = 'fan_generic cooling_fan'

OPTIONS = ('heater_power_drop', 'block_heat_capacity', 'metal_heat_capacity',
           'metal_transfer', 'sensor_responsiveness', 'ambient_transfer')

class MPCModel:
    # What MPC_CALIBRATE measures, as it's saved in the heater's section
    def __init__(self, heater_power, heater_power_drop, block_heat_capacity,
                 metal_heat_capacity, metal_transfer, sensor_responsiveness,
                 ambient_transfer, fan_ambient_transfer=()):
        self.heater_power = heater_power
        self.heater_power_drop = heater_power_drop
        self.block_heat_capacity = block_heat_capacity
        # The metal around the block, which warms and cools behind it
        self.metal_heat_capacity = metal_heat_capacity
        self.metal_transfer = metal_transfer
        self.sensor_responsiveness = sensor_responsiveness
        self.ambient_transfer = ambient_transfer
        self.fan_ambient_transfer = tuple(fan_ambient_transfer)
    def get_heater_power(self, block_temp):
        # W at full output
        return self.heater_power * math.exp(-self.heater_power_drop
                                            * (block_temp - POWER_TEMP))
    def follow_metal(self, block_temp, metal_temp, interval, losses=0.):
        # `losses` is the power the metal gives to the filament, in W
        settled = block_temp - losses / self.metal_transfer
        return metal_temp + ((settled - metal_temp)
                             * (1. - math.exp(-self.metal_transfer * interval
                                              / self.metal_heat_capacity)))
    def follow_block(self, block_temp, wall_temp, sensor_temp, interval):
        # The sensor trails the block through what lies between them. Two equal
        # lags fit a sensor that starts to follow late, and one doesn't.
        # `block_temp` is its mean over the interval.
        gain = 1. - math.exp(-self.sensor_responsiveness * interval)
        change = (block_temp - wall_temp) * gain
        mean_wall_temp = wall_temp + .5 * change
        return (wall_temp + change,
                sensor_temp + (mean_wall_temp - sensor_temp) * gain)
    def get_ambient_transfer(self, fan_speed):
        # W/K to the air with the part fan at this speed, between the speeds
        # measured
        points = self.fan_ambient_transfer
        if len(points) < 2:
            return self.ambient_transfer
        pos = max(0., min(1., fan_speed)) * (len(points) - 1)
        index = min(int(pos), len(points) - 2)
        return points[index] + (points[index+1] - points[index]) * (pos - index)

def read_heater_power(config):
    return config.getfloat('heater_power', DEFAULT_HEATER_POWER, above=0.)

def read_model(config):
    # The saved model, or None before the first MPC_CALIBRATE
    heater_power = read_heater_power(config)
    values = [config.getfloat(option, None, minval=0., maxval=.02)
              if option == 'heater_power_drop'
              else config.getfloat(option, None, above=0.)
              for option in OPTIONS]
    fan_transfer = config.getfloatlist('fan_ambient_transfer', ())
    if None in values:
        return None
    if [v for v in fan_transfer if not v > 0.]:
        raise config.error("Option 'fan_ambient_transfer' in section '%s' must"
                           " hold values above 0" % (config.get_name(),))
    return MPCModel(heater_power, *values, fan_ambient_transfer=fan_transfer)


######################################################################
# Control
######################################################################

class ControlMPC:
    def __init__(self, heater, model, soft_start):
        self.heater = heater
        self.model = model
        self.soft_start = soft_start
        self.printer = heater.printer
        self.reactor = self.printer.get_reactor()
        self.filament_heat = 0. # J/mm/K
        # Modelled temperatures
        self.block_temp = self.metal_temp = None
        self.wall_temp = self.sensor_temp = None
        self.ambient_temp = AMBIENT_TEMP
        self.last_time = 0.
        # Output the board applies until the next reading, and from it on
        self.output = self.next_output = 0.
        # Set by _update_inputs()
        self.fan_speed = self.flow = 0.
        self.extruder = self.part_fan = None
    def _update_inputs(self, read_time, interval):
        # The part fan's speed, and the filament's speed until the next reading.
        # Those steps are already queued, as Klipper plans moves ahead. This
        # runs in the reactor's thread and temperature_update() in the serial
        # one.
        if self.extruder is None:
            self.extruder = self.printer.lookup_object(self.heater.get_name())
            self.filament_heat = self.extruder.filament_area * FILAMENT_HEAT
            self.part_fan = self.printer.lookup_object(PART_FAN, None)
        if self.part_fan is not None:
            eventtime = self.reactor.monotonic()
            self.fan_speed = self.part_fan.get_status(eventtime)['speed']
        start, end = [self.extruder.find_past_position(t)
                      for t in (read_time, read_time + interval)]
        # A retract's filament comes back, already warm
        self.flow = max(0., end - start) / interval
    def _heating(self):
        return self.output * self.model.get_heater_power(self.block_temp)
    def _losses(self, block_temp):
        # Power the block loses to the air and the metal
        return ((block_temp - self.ambient_temp)
                * self.model.get_ambient_transfer(self.fan_speed)
                + (block_temp - self.metal_temp)
                * self.model.metal_transfer)
    def temperature_update(self, read_time, temp, target_temp):
        interval = read_time - self.last_time
        self.last_time = read_time
        delay = self.heater.get_pwm_delay()
        if self.block_temp is None or not 0. < interval <= MAX_READING_GAP:
            self.block_temp = self.metal_temp = temp
            self.wall_temp = self.sensor_temp = temp
            interval = delay
        else:
            self._update_model(interval, temp)
        self.output = self.next_output
        # Where the block will be once a new output applies
        heat_capacity = self.model.block_heat_capacity
        block_temp = self.block_temp + (
            (self._heating() - self._losses(self.block_temp))
            * delay / heat_capacity)
        output = 0.
        if target_temp > 0.:
            power = ((target_temp - block_temp) * heat_capacity
                     / TARGET_REACH_TIME
                     + self._losses(block_temp))
            output = power / self.model.get_heater_power(block_temp)
            self.reactor.register_async_callback(
                (lambda e: self._update_inputs(read_time, interval)))
        else:
            self.flow = 0.
        # The value comes first in min(), so a NaN gives 0 and not full power
        output = max(0., min(output, self.heater.get_max_power()))
        output = self.soft_start.limit(read_time, target_temp, output)
        self.heater.set_pwm(read_time, output)
        self.next_output = self.heater.last_pwm_value
    def _update_model(self, interval, temp):
        model = self.model
        # Predict this reading
        block_change = ((self._heating()
                         - self._losses(self.block_temp))
                        * interval / model.block_heat_capacity)
        filament_heating = ((self.metal_temp - self.ambient_temp)
                            * self.flow * self.filament_heat)
        self.metal_temp = model.follow_metal(self.block_temp, self.metal_temp,
                                             interval, filament_heating)
        self.block_temp += block_change
        self.wall_temp, self.sensor_temp = model.follow_block(
            self.block_temp - .5 * block_change, self.wall_temp,
            self.sensor_temp, interval)
        # Correct the model with it
        error = temp - self.sensor_temp
        correction = error * (1. - (1. - SMOOTHING)**interval)
        self.block_temp += correction
        self.wall_temp += correction
        self.sensor_temp += correction
        # What's left over once the block is steady is the air's temperature
        if abs(block_change + correction) < STEADY_STATE_RATE * interval:
            least = MIN_AMBIENT_CHANGE * interval
            self.ambient_temp += math.copysign(
                min(max(abs(correction), least), abs(error)), correction)
    def check_busy(self, eventtime, smoothed_temp, target_temp):
        return abs(target_temp - smoothed_temp) > 1.
