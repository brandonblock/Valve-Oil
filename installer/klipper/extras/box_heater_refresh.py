# QIDI Box heater refresh for Valve Oil.
#
# A heater's MCU turns it off and shuts down when it gets no new output within
# the heater's limit: 5 s in QIDI's Klipper, 3 s in Valve Oil's (upstream's
# MAX_HEAT_TIME), with an unchanged output resent every three quarters of it.
# A QIDI Box heater reads its AHT20 sensor from Klipper's main loop, so while
# that loop is busy (at print start and end it stalls for over two seconds) the
# heater gets no updates at all. A Box heater holding a steady output, such as
# full power while heating, can then run out its limit and shut the Box down.
#
# This module gives each Box heater QIDI's 5 s limit on either Klipper and makes
# it resend an unchanged output every second, so it survives stalls of about
# three seconds. Other heaters, and every other heater limit and safety check,
# are unchanged.
#
# It also stops polling a Box heater's AHT20 once Klipper has shut down. A Box
# running the shutdown-fix firmware stays connected in its shutdown state and
# refuses I2C reads; QIDI's aht20_f does not catch the resulting error, which
# would crash Klippy and replace the shutdown reason with a generic error.
#
# While a Box heater is off, with a target of 0 and an output of 0, its AHT20
# is read every IDLE_READ_TIME instead of at QIDI's rate of about 0.75 s. Each
# read costs Klipper's main loop about 7 ms on the Max 4. Once the target drops
# to 0 the reads keep QIDI's rate until one has sent the heater its 0, since
# the MCU's limit runs only while the output isn't 0. Setting a target above 0
# reads the sensor at once and goes back to QIDI's rate for the heater's
# control and its checks. Klipper reads a heater as 0 C once its last reading
# is STALE_TIME old, and the Box fans run on that temperature, so while the
# heater is off its last reading stands for IDLE_READ_TIME longer.
#
# It also keeps each Box's heating plate below the point where Klipper shuts
# the printer down. The heater runs on the AHT20's air temperature, while its
# plate carries two NTC sensors that Klipper shuts down for at 130 C. At full
# power the plate runs about 50 C above the air, so heating to 65 C takes it
# near that limit, and a Box whose fan stalls or whose air sensor lags goes
# past it, which stops any print. Once the hotter NTC passes NTC_SOFT, the
# heater's output is held to a share that falls to nothing at NTC_HARD, and
# rises again as the plate cools; heating then takes longer instead of
# stopping the printer. A Box heater held back so long that it stops gaining
# temperature ends its heat with QIDI's QDE_005_001, as QIDI's verify_heater
# does for a Box heater, which never shuts the printer down. While it holds a
# heater back, and for HELD_WARNING_TIME after, a printer warning says so.
#
# The saved variable vo_box_heater_pwm_cycle_time sets how often each Box
# heater switches on and off, as pwm_cycle_time does for the bed and chamber
# heaters. QIDI's box_config builds the Box heaters from a fixed list of
# box.cfg options that leaves pwm_cycle_time out, so they keep Klipper's
# 0.1 s; the Box MCU receives the cycle time when Klippy configures it, so it
# is set here before that. A change applies at Klippy's next start, where the
# changed Box MCU configuration makes Klippy restart the Box MCUs.

import logging
import re

REFRESH_TIME = 1.0
# QIDI's MAX_HEAT_TIME, the limit the Box heaters ship with.
BOX_HEAT_TIME = 5.0
BOX_HEATER_NAME = re.compile(r"^heater_box(\d+)$")
# The heating plate's NTC sensors for a Box, by Box number.
NTC_SENSORS = ("temperature_sensor heater_temp_a_box%d",
               "temperature_sensor heater_temp_b_box%d")
# Above NTC_SOFT the hotter NTC holds the heater's output back, to nothing at
# NTC_HARD; Klipper shuts the printer down at the NTCs' 130 C limit.
NTC_SOFT = 110.
NTC_HARD = 120.
# How long the printer warning stays after the last held-back output.
HELD_WARNING_TIME = 60.
CYCLE_TIME_VARIABLE = "vo_box_heater_pwm_cycle_time"
# Faster switching only adds work for the Box MCU, which also runs the Box's
# motors and link, so it is held to 100 cycles a second. QIDI's 0.1 s,
# Klipper's default, is the longest allowed.
MIN_CYCLE_TIME = 0.01
STOCK_CYCLE_TIME = 0.1
# How often an off Box heater reads its sensor.
IDLE_READ_TIME = 10.
# How old a heater's last reading is when Klipper reads the heater as 0 C:
# Valve Oil's Klipper, and QIDI's with vo_klipper_fixes. QIDI's own is 5 s.
STALE_TIME = 7.
# What an off Box heater's reads go by, on QIDI's Klipper and Valve Oil's.
IDLE_READ_ATTRS = ("target_temp", "last_pwm_value", "last_temp_time",
                   "smoothed_temp", "lock", "mcu_pwm", "set_temp", "get_temp")


class BoxHeaterRefresh:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.printer.register_event_handler("klippy:mcu_identify",
                                            self._set_heat_time)
        self.printer.register_event_handler("klippy:mcu_identify",
                                            self._set_cycle_time)
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._guard_sensors)
        # Per Box number: (hottest NTC, time) of the last held-back output.
        self.held = {}

    def _set_heat_time(self):
        # Runs before Klippy sends the MCUs their configuration, which carries
        # each heater's limit.
        pheaters = self.printer.lookup_object("heaters", None)
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            mcu_pwm = getattr(heater, "mcu_pwm", None)
            if not callable(getattr(mcu_pwm, "setup_max_duration", None)):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; heater limit left unchanged",
                                name)
                continue
            mcu_pwm.setup_max_duration(BOX_HEAT_TIME)
            logging.info("vo_box_heater_refresh: %s has a %g s heater limit",
                         name, BOX_HEAT_TIME)

    def _cycle_time(self):
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        if CYCLE_TIME_VARIABLE not in variables:
            return None
        value = variables[CYCLE_TIME_VARIABLE]
        try:
            cycle_time = float(value)
        except (TypeError, ValueError):
            cycle_time = 0.
        if isinstance(value, bool) or \
                not MIN_CYCLE_TIME <= cycle_time <= STOCK_CYCLE_TIME:
            logging.warning("vo_box_heater_refresh: %s=%r is not between"
                            " %g and %g s; Box heaters keep %g s",
                            CYCLE_TIME_VARIABLE, value, MIN_CYCLE_TIME,
                            STOCK_CYCLE_TIME, STOCK_CYCLE_TIME)
            return None
        return cycle_time

    def _set_cycle_time(self):
        # Runs before Klippy sends the MCUs their configuration, which carries
        # each heater's cycle time.
        cycle_time = self._cycle_time()
        if cycle_time is None:
            return
        pheaters = self.printer.lookup_object("heaters", None)
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            mcu_pwm = getattr(heater, "mcu_pwm", None)
            pwm_delay = getattr(heater, "pwm_delay", None)
            if not callable(getattr(mcu_pwm, "setup_cycle_time", None)) \
                    or not isinstance(pwm_delay, (int, float)):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; cycle time left unchanged",
                                name)
                continue
            if cycle_time > pwm_delay:
                # Klipper's own limit for pwm_cycle_time.
                logging.warning("vo_box_heater_refresh: %s cycle time %g s"
                                " is above its sensor's %g s report time; left"
                                " unchanged", name, cycle_time, pwm_delay)
                continue
            mcu_pwm.setup_cycle_time(cycle_time)
            logging.info("vo_box_heater_refresh: %s switches every %g s",
                         name, cycle_time)

    def _connect(self):
        pheaters = self.printer.lookup_object("heaters")
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            if not BOX_HEATER_NAME.match(name):
                continue
            if not all(hasattr(heater, attr) for attr in
                       ("set_pwm", "next_pwm_time", "pwm_delay")):
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; refresh left unchanged", name)
                continue
            box = int(BOX_HEATER_NAME.match(name).group(1))
            heater.set_pwm = self._wrap(heater, heater.set_pwm, box)
            logging.info("vo_box_heater_refresh: %s resends every %.1f s",
                         name, REFRESH_TIME)

    def _guard_sensors(self):
        reactor = self.printer.get_reactor()
        pheaters = self.printer.lookup_object("heaters")
        for name, heater in sorted(getattr(pheaters, "heaters", {}).items()):
            timer = getattr(getattr(heater, "sensor", None), "sample_timer", None)
            if not BOX_HEATER_NAME.match(name) or not callable(getattr(timer, "callback", None)):
                continue
            reads = None
            if all(hasattr(heater, attr) for attr in IDLE_READ_ATTRS):
                reads = IdleReads(reactor, heater, timer)
            else:
                logging.warning("vo_box_heater_refresh: %s has an unexpected"
                                " heater layout; sensor read at QIDI's rate"
                                " while off", name)
            timer.callback = self._guarded(name, timer.callback, reactor, reads)

    def _guarded(self, name, callback, reactor, reads):
        def sample(eventtime):
            try:
                waketime = callback(eventtime)
            except Exception:
                if not self.printer.is_shutdown():
                    raise
                logging.info("vo_box_heater_refresh: %s sensor read failed after"
                             " shutdown; polling stopped", name)
                if reads is not None:
                    reads.slow = False
                return reactor.NEVER
            if reads is None:
                return waketime
            return reads.next_read(eventtime, waketime)
        return sample

    def _hottest_ntc(self, box):
        """The hotter of a Box's two plate NTCs, or None without them."""
        temperatures = []
        for name in NTC_SENSORS:
            sensor = self.printer.lookup_object(name % (box,), None)
            if sensor is None:
                continue
            try:
                temperatures.append(
                    float(sensor.get_status(None)["temperature"]))
            except Exception:
                continue
        return max(temperatures) if temperatures else None

    def _plate_limit(self, box):
        """The most output the Box's heating plate allows now, from 0 to 1."""
        hottest = self._hottest_ntc(box)
        if hottest is None or hottest <= NTC_SOFT:
            return 1.
        limit = max(0., min(1., (NTC_HARD - hottest) / (NTC_HARD - NTC_SOFT)))
        if box not in self.held:
            logging.info("vo_box_heater_refresh: heater_box%d held back: its"
                         " plate reads %.1f C", box, hottest)
        self.held[box] = (hottest, self.printer.get_reactor().monotonic())
        return limit

    def printer_warnings(self):
        """A printer warning for each Box whose heater was held back for its
        plate's temperature within HELD_WARNING_TIME."""
        now = self.printer.get_reactor().monotonic()
        warnings = []
        for box, (hottest, when) in sorted(self.held.items()):
            if now - when > HELD_WARNING_TIME:
                del self.held[box]
                logging.info("vo_box_heater_refresh: heater_box%d no longer"
                             " held back", box)
                continue
            warnings.append({
                "id": "box_heater_held_box%d" % box,
                "level": "warning",
                "title": "Box %d heats at reduced power to keep its heating"
                         " plate cool." % box,
                "message": "Its heating plate reached %d °C, and the printer"
                           " stops at 130 °C, so the Box takes longer to heat."
                           " This can happen heating to 65 °C. If it happens"
                           " at a lower temperature, check that the Box fan"
                           " runs and nothing covers its vents."
                           % (round(hottest),),
            })
        return warnings

    def _wrap(self, heater, set_pwm, box):
        def refreshing_set_pwm(read_time, value):
            if value > 0.:
                value = min(value, self._plate_limit(box))
            previous = heater.next_pwm_time
            set_pwm(read_time, value)
            if heater.next_pwm_time != previous:
                # The value was just sent; resend it sooner if unchanged.
                heater.next_pwm_time = min(
                    heater.next_pwm_time,
                    read_time + heater.pwm_delay + REFRESH_TIME)
        return refreshing_set_pwm


class IdleReads:
    """Reads an off Box heater's AHT20 every IDLE_READ_TIME."""

    def __init__(self, reactor, heater, timer):
        self.reactor, self.heater, self.timer = reactor, heater, timer
        # Whether the read that just ran put the next one IDLE_READ_TIME out.
        self.slow = False
        self.set_temp, self.get_temp = heater.set_temp, heater.get_temp
        heater.set_temp = self._set_temp
        heater.get_temp = self._get_temp

    def next_read(self, eventtime, waketime):
        heater = self.heater
        self.slow = (waketime != self.reactor.NEVER
                     and heater.target_temp <= 0. and not heater.last_pwm_value)
        if self.slow:
            return max(waketime, eventtime + IDLE_READ_TIME)
        return waketime

    def _set_temp(self, degrees):
        self.set_temp(degrees)
        if degrees > 0. and self.slow:
            # The PID's first step then spans up to IDLE_READ_TIME. Its output
            # is full unless the air is within a few degrees of the target,
            # and Klipper keeps no integral from a full step.
            self.slow = False
            self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _get_temp(self, eventtime):
        temp, target = self.get_temp(eventtime)
        if self.slow and not temp and not target:
            heater = self.heater
            mcu = heater.mcu_pwm.get_mcu()
            oldest = (mcu.estimated_print_time(eventtime)
                      - IDLE_READ_TIME - STALE_TIME)
            with heater.lock:
                if heater.last_temp_time >= oldest:
                    return heater.smoothed_temp, heater.target_temp
        return temp, target


def load_config(config):
    return BoxHeaterRefresh(config)
