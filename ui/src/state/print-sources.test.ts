import { describe, expect, it } from 'vitest'
import { QIDI_BOX_EXTERNAL_SLOT, type QidiBoxFileTools, type QidiBoxSlot, type QidiBoxTool } from '../qidi/qidi-box'
import { chooseSource, sourceCommands, sourcesOk, type PrintSources } from './print-sources'

const EXT = QIDI_BOX_EXTERNAL_SLOT

const slot = (index: number, present: boolean, type: string | null, color: string | null): QidiBoxSlot => ({
  index,
  label: `${Math.floor(index / 4) + 1}${'ABCD'[index % 4]}`,
  present,
  filamentId: null,
  name: type ? `QIDI ${type}` : null,
  type,
  vendor: 'QIDI',
  color,
  minTemp: null,
  maxTemp: null,
  boxMaxTemp: null,
  reading: false,
})

// Two Boxes: black and white PLA in 1A and 1B, black PETG in 2A, the rest empty, and the external spool.
const SLOTS = [slot(0, true, 'PLA', '#1D1D1F'), slot(1, true, 'PLA', '#FFFFFF'), slot(2, false, null, null), slot(4, true, 'PETG', '#1D1D1F'), slot(EXT, true, 'PLA', '#FF0000')]

// A two-color PLA file: T0 black, T1 white.
const T0: QidiBoxTool = { tool: 0, type: 'PLA', color: '#000000' }
const T1: QidiBoxTool = { tool: 1, type: 'PLA', color: '#FFFFFF' }
const TOOLS = [T0, T1]
const FILE: QidiBoxFileTools = { tools: TOOLS, named: true }
const MATCHED: PrintSources = { 0: 0, 1: 1 }

const ctx = (sources: PrintSources, { enabled = true, hasBox = true, fileTools = FILE }: { enabled?: boolean; hasBox?: boolean; fileTools?: QidiBoxFileTools | null } = {}) => ({ hasBox, enabled, fileTools, sources })

describe('print dialog filament sources', () => {
  it('chooses the external spool for every filament at once', () => {
    expect(chooseSource(TOOLS, SLOTS, MATCHED, 1, EXT)).toEqual({ 0: EXT, 1: EXT })
  })

  it('takes every filament off the external spool when a Box slot is chosen, matching the others again', () => {
    // T0 takes 1B; T1, white, would match 1B but it's taken, so it gets 1A.
    expect(chooseSource(TOOLS, SLOTS, { 0: EXT, 1: EXT }, 0, 1)).toEqual({ 0: 1, 1: 0 })
    expect(chooseSource(TOOLS, SLOTS, { 0: EXT, 1: EXT }, 1, 1)).toEqual({ 0: 0, 1: 1 })
  })

  it('goes back to the matched slots when the external spool is chosen again', () => {
    expect(chooseSource(TOOLS, SLOTS, { 0: EXT, 1: EXT }, 0, EXT)).toEqual(MATCHED)
  })

  it('chooses and clears a Box slot for one filament', () => {
    expect(chooseSource(TOOLS, SLOTS, MATCHED, 1, 0)).toEqual({ 0: 0, 1: 0 })
    expect(chooseSource(TOOLS, SLOTS, MATCHED, 1, 1)).toEqual({ 0: 0, 1: null })
  })

  it('counts the external spool as a source for every filament', () => {
    expect(sourcesOk(ctx({ 0: EXT, 1: EXT }))).toBe(true)
    expect(sourcesOk(ctx(MATCHED))).toBe(true)
    expect(sourcesOk(ctx({ 0: 0, 1: null }))).toBe(false)
    // A file that doesn't name its filaments needs one.
    expect(sourcesOk(ctx({ 0: 0, 1: null }, { fileTools: { tools: TOOLS, named: false } }))).toBe(true)
    expect(sourcesOk(ctx({ 0: null, 1: null }, { fileTools: { tools: TOOLS, named: false } }))).toBe(false)
    // With the Box off every filament prints from the external spool.
    expect(sourcesOk(ctx({ 0: null, 1: null }, { enabled: false }))).toBe(true)
  })
})

describe('what Start saves before the print', () => {
  it("saves each filament's Box slot, and leaves a filament without one as it was", () => {
    expect(sourceCommands(ctx(MATCHED))).toEqual([`SAVE_VARIABLE VARIABLE=value_t0 VALUE="'slot0'"`, `SAVE_VARIABLE VARIABLE=value_t1 VALUE="'slot1'"`])
    expect(sourceCommands(ctx({ 0: 4, 1: null }, { fileTools: { tools: TOOLS, named: false } }))).toEqual([`SAVE_VARIABLE VARIABLE=value_t0 VALUE="'slot4'"`])
  })

  it('maps every tool in the file to the external spool, and never saves enable_box', () => {
    const lines = sourceCommands(ctx({ 0: EXT, 1: EXT }))
    expect(lines).toEqual([`SAVE_VARIABLE VARIABLE=value_t0 VALUE="'slot16'"`, `SAVE_VARIABLE VARIABLE=value_t1 VALUE="'slot16'"`])
    // Tools the file uses, as Moonraker names them, not T0 upward.
    const sparse: QidiBoxFileTools = { tools: [{ tool: 2, type: 'PLA', color: '' }, { tool: 5, type: 'PLA', color: '' }], named: true }
    expect(sourceCommands(ctx({ 2: EXT, 5: EXT }, { fileTools: sparse }))).toEqual([`SAVE_VARIABLE VARIABLE=value_t2 VALUE="'slot16'"`, `SAVE_VARIABLE VARIABLE=value_t5 VALUE="'slot16'"`])
    expect(lines.some((l) => l.includes('enable_box'))).toBe(false)
  })

  it('saves nothing with the Box off, with no Box, or before the file is read', () => {
    expect(sourceCommands(ctx(MATCHED, { enabled: false }))).toEqual([])
    expect(sourceCommands(ctx({ 0: EXT, 1: EXT }, { enabled: false }))).toEqual([])
    expect(sourceCommands(ctx(MATCHED, { hasBox: false }))).toEqual([])
    expect(sourceCommands(ctx(MATCHED, { fileTools: null }))).toEqual([])
  })
})
