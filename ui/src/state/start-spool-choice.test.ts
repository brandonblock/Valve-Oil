import { describe, expect, it } from 'vitest'
import { START_SPOOL_CHOICE_OBJECT, startSpoolChoicePending } from './start-spool-choice'

// Klipper's status as the fake Moonraker's external-start scenario reports it: a two-color print start paused before any
// Box motion, the external spool's filament at the toolhead and the hub clear.
const PAUSED = {
  print_stats: { state: 'paused', filename: 'planter_ribbed.gcode.3mf' },
  pause_resume: { is_paused: true },
  'filament_switch_sensor filament_switch_sensor': { filament_detected: true },
  [START_SPOOL_CHOICE_OBJECT]: { pending: 1, prep: { EXTRUDER: 220 } },
}

describe('print start asking to print from the external spool', () => {
  it('asks while the print start is paused with the choice pending', () => {
    expect(startSpoolChoicePending(PAUSED)).toBe(true)
  })

  it('stops asking once RESUME or cancel clears it', () => {
    expect(startSpoolChoicePending({ ...PAUSED, [START_SPOOL_CHOICE_OBJECT]: { pending: 0, prep: {} } })).toBe(false)
    expect(startSpoolChoicePending({ ...PAUSED, print_stats: { state: 'printing' } })).toBe(false)
    expect(startSpoolChoicePending({ ...PAUSED, print_stats: { state: 'cancelled' } })).toBe(false)
  })

  it("asks nothing for any other pause, or without Valve Oil's macro", () => {
    expect(startSpoolChoicePending({ print_stats: { state: 'paused' } })).toBe(false)
    expect(startSpoolChoicePending({ print_stats: { state: 'paused' }, [START_SPOOL_CHOICE_OBJECT]: { pending: 0 } })).toBe(false)
  })
})
