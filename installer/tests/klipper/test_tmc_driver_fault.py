"""A TMC driver that faults switches itself off and says only drv_err in GSTAT, so Klipper's shutdown named the motor and
not the fault. Valve Oil's Klipper adds DRV_STATUS, which names it (klipper/klippy/extras/tmc.py). The motor is off and
the print is lost by then, so what matters is that Klipper still stops promptly with the original error when that
second read fails or its board has gone. These run the tree's SPI (TMC2240) and UART (TMC2209) register access."""
from __future__ import annotations

import logging
import types
import unittest

from installer.tests.gcode_flow import hardware
from installer.tests.gcode_flow import printer as _printer  # noqa: F401  (puts klipper/klippy on the path)

from extras import tmc, tmc2130, tmc2209, tmc2240, tmc_uart  # noqa: E402  (Valve Oil's Klipper's)


class CommandError(Exception):
    pass


class Printer:
    command_error = CommandError

    def __init__(self):
        self.reactor = hardware.Reactor()
        self.shutdowns = []

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {}

    def load_object(self, config, name):
        return types.SimpleNamespace(register_monitor=lambda config: None)

    def invoke_shutdown(self, message):
        self.shutdowns.append((self.reactor.monotonic(), message))


class Driver:
    """The chip behind either bus: its registers, by address, and what a read of one does instead of answering."""

    READ_TIME = 0.002

    def __init__(self, reactor):
        self.reactor = reactor
        self.registers, self.instead = {}, {}

    def read(self, register):
        if register in self.instead:
            return self.instead[register]()
        self.reactor.pause(self.reactor.monotonic() + self.READ_TIME)
        return {"data": self.registers.get(register, 0)}


def spi(printer, driver):
    bus = tmc2130.MCU_TMC_SPI.__new__(tmc2130.MCU_TMC_SPI)
    bus.name_to_reg, bus.chain_pos = tmc2240.Registers, 1
    bus.fields = tmc.FieldHelper(tmc2240.Fields, tmc2240.SignedFields, tmc2240.FieldFormatters)
    bus.tmc_spi = types.SimpleNamespace(reg_read=lambda register, position: driver.read(register))
    return "tmc2240 stepper_x", bus


def uart(printer, driver):
    bus = tmc_uart.MCU_TMC_uart.__new__(tmc_uart.MCU_TMC_uart)
    bus.name_to_reg, bus.instance_id, bus.addr = tmc2209.Registers, None, 0
    bus.fields = tmc.FieldHelper(tmc2209.Fields, tmc2209.tmc2208.SignedFields, tmc2209.FieldFormatters)
    bus.mcu_uart = types.SimpleNamespace(reg_read=lambda instance, address, register: driver.read(register))
    return "tmc2209 stepper_z", bus


class DriverFaultTests(unittest.TestCase):
    def setUp(self):
        hardware.ERRORS.clear()
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def buses(self):
        """Each bus with a running driver whose periodic check has passed once, and then drv_err set."""
        for build in (spi, uart):
            with self.subTest(bus=build.__name__):
                printer = Printer()
                self.addCleanup(printer.reactor.close)
                driver = Driver(printer.reactor)
                section, bus = build(printer, driver)
                bus.printer, bus.name = printer, section.split()[1]
                bus.mutex = printer.reactor.mutex()
                bus.fields.set_field("ihold", 8)
                bus.fields.set_field("irun", 20)
                config = types.SimpleNamespace(get_printer=lambda: printer, get_name=lambda: section)
                check = tmc.TMCErrorCheck(config, bus, lambda adc: 25.)
                check.start_checks()
                printer.reactor.advance(printer.reactor.monotonic() + 10.)
                self.assertEqual(printer.shutdowns, [])
                driver.registers[bus.name_to_reg["GSTAT"]] = bus.fields.all_fields["GSTAT"]["drv_err"]
                yield printer, driver, bus

    def stop(self, printer):
        """Run to the shutdown; its message, and how long after the next periodic check came due it was."""
        due = min(timer.waketime for timer in printer.reactor.timers)
        printer.reactor.advance(printer.reactor.monotonic() + 30.)
        self.assertEqual(hardware.ERRORS, [])
        self.assertEqual(len(printer.shutdowns), 1)
        when, message = printer.shutdowns[0]
        return message, when - due

    def original(self, bus):
        return "TMC '%s' reports error: GSTAT:      00000002 drv_err=1(ErrorShutdown!)" % (bus.name,)

    def test_the_shutdown_names_the_fault(self):
        for printer, driver, bus in self.buses():
            address = bus.name_to_reg["DRV_STATUS"]
            reads = []

            def short_after_the_check():
                # The short comes after the check's own read of DRV_STATUS, so only GSTAT carries it.
                reads.append(address)
                short = bus.fields.all_fields["DRV_STATUS"]["s2ga"] if len(reads) > 1 else 0
                return {"data": short}
            driver.instead[address] = short_after_the_check
            message, _ = self.stop(printer)
            first, second = message.split("\n")
            self.assertEqual(first, self.original(bus))
            self.assertTrue(second.startswith("TMC '%s' reports DRV_STATUS:" % (bus.name,)), second)
            self.assertIn("s2ga=1(ShortToGND_A!)", second)

    def test_a_failed_read_leaves_the_original_error(self):
        for printer, driver, bus in self.buses():
            self.fail_the_second_status_read(bus, driver, self.lost(printer, 0.))
            message, _ = self.stop(printer)
            self.assertEqual(message, self.original(bus))

    def test_a_board_that_went_away_does_not_hold_the_shutdown(self):
        for printer, driver, bus in self.buses():
            # Klipper gives up on a UART reply after 5 s, 15 s on the Smart 5, and waits longer for an SPI board's.
            self.fail_the_second_status_read(bus, driver, self.lost(printer, 15.))
            message, delay = self.stop(printer)
            self.assertEqual(message, self.original(bus))
            self.assertLess(delay, 0.5)

    def fail_the_second_status_read(self, bus, driver, failure):
        address = bus.name_to_reg["DRV_STATUS"]
        reads = []

        def read():
            reads.append(address)
            return failure() if len(reads) > 1 else {"data": 0}
        driver.instead[address] = read

    def lost(self, printer, wait):
        def read():
            printer.reactor.pause(printer.reactor.monotonic() + wait)
            raise CommandError("Timeout on wait for response")
        return read

    def test_a_fault_as_the_motor_is_enabled_is_named_too(self):
        for printer, driver, bus in self.buses():
            config = types.SimpleNamespace(get_printer=lambda: printer, get_name=lambda: "tmc " + bus.name)
            driver.registers[bus.name_to_reg["DRV_STATUS"]] = 0
            bus.set_register = lambda register, value: None  # clearing GSTAT doesn't take while the fault lasts
            with self.assertRaises(CommandError) as raised:
                tmc.TMCErrorCheck(config, bus, lambda adc: 25.).start_checks()
            self.assertIn(self.original(bus) + "\nTMC '%s' reports DRV_STATUS:" % (bus.name,), str(raised.exception))


if __name__ == "__main__":
    unittest.main()
