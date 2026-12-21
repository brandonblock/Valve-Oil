import { describe, expect, it } from 'vitest'
import { misreadGcodeNumber } from '../components/control/gcode'
import { QIDI_BOX_EXTERNAL_SLOT, type QidiBoxFileTools } from '../qidi/qidi-box'
import { printChoiceDefaults } from './print-choice'
import { sourceCommands, sourceSlots, type PrintSources } from './print-sources'
import {
  dateInputValue,
  defaultScheduleAt,
  printSchedule,
  printScheduleCommand,
  scheduleAt,
  scheduleAtOk,
  scheduleDateRange,
  scheduleNotice,
  timeInputValue,
} from './print-schedule'

const FILE: QidiBoxFileTools = { tools: [{ tool: 0, type: 'PLA', color: '#000000' }, { tool: 1, type: 'PLA', color: '#FFFFFF' }], named: true }
const ctx = (sources: PrintSources, enabled = true) => ({ hasBox: true, enabled, fileTools: FILE, sources })
// 2026-12-21 15:00 in the test's time zone.
const AT = new Date(2026, 11, 21, 15, 0).getTime()
const DEFAULTS = printChoiceDefaults({ vo_start_bed_mesh_profile: 'default', enable_polar_cooler: 1 }, true)

describe('scheduling a print', () => {
  it('sends the file, quoted as VO_PRINT_CHOICE quotes it, and the time in whole seconds since the epoch', () => {
    expect(printScheduleCommand('cube.gcode', AT + 400, [], { ...DEFAULTS }, DEFAULTS)).toBe(`VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${Math.round(AT / 1000)}`)
    const named = printScheduleCommand('my parts/cube "v2".gcode', AT, [], { ...DEFAULTS }, DEFAULTS)
    expect(named).toBe(`VO_PRINT_SCHEDULE FILE="my parts/cube \\"v2\\".gcode" AT=${AT / 1000}`)
    expect(misreadGcodeNumber(printScheduleCommand('1e5', AT, [[0, 3]], { mesh: '1e5', polarCooler: true }, DEFAULTS))).toBeNull()
  })

  it("carries each tool's Box slot as Start would save it, with 16 for the external spool", () => {
    const sources = { 0: 3, 1: null }
    expect(sourceCommands(ctx(sources))).toEqual([`SAVE_VARIABLE VARIABLE=value_t0 VALUE="'slot3'"`])
    expect(printScheduleCommand('cube.gcode', AT, sourceSlots(ctx({ 0: 3, 1: 5 })), DEFAULTS, DEFAULTS)).toBe(`VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${AT / 1000} SLOTS=0:3,1:5`)
    expect(printScheduleCommand('cube.gcode', AT, sourceSlots(ctx({ 0: QIDI_BOX_EXTERNAL_SLOT, 1: QIDI_BOX_EXTERNAL_SLOT })), DEFAULTS, DEFAULTS)).toContain(' SLOTS=0:16,1:16')
    expect(printScheduleCommand('cube.gcode', AT, sourceSlots(ctx(sources)), DEFAULTS, DEFAULTS)).toContain(' SLOTS=0:3')
    // With the Box off, the print uses the external spool already, and nothing is saved.
    expect(sourceSlots(ctx({ 0: 3, 1: 5 }, false))).toEqual([])
  })

  it('sends only the choices that differ from the printer settings', () => {
    const base = `VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${AT / 1000}`
    expect(printScheduleCommand('cube.gcode', AT, [], { mesh: '', polarCooler: true }, DEFAULTS)).toBe(`${base} MESH_PROFILE=""`)
    expect(printScheduleCommand('cube.gcode', AT, [], { mesh: 'default', polarCooler: false }, DEFAULTS)).toBe(`${base} POLAR_COOLER=0`)
    expect(printScheduleCommand('cube.gcode', AT, [[0, 1]], { mesh: 'cold "PEI"', polarCooler: false }, DEFAULTS)).toBe(`${base} SLOTS=0:1 MESH_PROFILE="cold \\"PEI\\"" POLAR_COOLER=0`)
  })

  it('starts Later on the next whole hour, from today to 7 days ahead', () => {
    expect(defaultScheduleAt(new Date(2026, 11, 20, 14, 25, 10).getTime())).toBe(new Date(2026, 11, 20, 15, 0).getTime())
    expect(defaultScheduleAt(new Date(2026, 11, 20, 23, 0).getTime())).toBe(new Date(2026, 11, 21, 0, 0).getTime())
    expect(scheduleDateRange(new Date(2026, 11, 28, 9, 0).getTime())).toEqual({ min: '2026-12-28', max: '2027-01-04' })
    expect([dateInputValue(AT), timeInputValue(AT)]).toEqual(['2026-12-21', '15:00'])
    expect(scheduleAt('2026-12-21', '15:00')).toBe(AT)
    expect(scheduleAt('', '15:00')).toBeNull()
    expect(scheduleAt('2026-12-21', '')).toBeNull()
  })

  it('takes a time later than now and no more than 7 days ahead', () => {
    const now = AT - 3600_000
    expect(scheduleAtOk(AT, now)).toBe(true)
    expect(scheduleAtOk(now, now)).toBe(false)
    expect(scheduleAtOk(now - 60_000, now)).toBe(false)
    expect(scheduleAtOk(now + 7 * 24 * 3600_000, now)).toBe(true)
    expect(scheduleAtOk(now + 7 * 24 * 3600_000 + 60_000, now)).toBe(false)
    expect(scheduleAtOk(null, now)).toBe(false)
  })

  it("reads the printer's schedule and notice", () => {
    expect(printSchedule({ file: '', at: null, notice: null })).toBeNull()
    expect(printSchedule({ file: 'cube.gcode', at: 1797822000, notice: null })).toEqual({ file: 'cube.gcode', at: 1797822000 })
    expect(printSchedule(undefined)).toBeNull()
    expect(scheduleNotice({ file: '', at: null, notice: null })).toBeNull()
    expect(scheduleNotice({ notice: { file: 'cube.gcode', at: 1797822000, reason: 'failed', message: 'No file named cube.gcode.' } })).toEqual({ file: 'cube.gcode', at: 1797822000, reason: 'failed', message: 'No file named cube.gcode.' })
    expect(scheduleNotice({ notice: { file: 'cube.gcode', at: 1797822000, reason: 'missed', message: '' } })?.reason).toBe('missed')
    expect(scheduleNotice({ notice: { file: 'cube.gcode', at: 1797822000, reason: 'other' } })).toBeNull()
  })
})
