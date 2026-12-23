import { describe, expect, it } from 'vitest'
import { backupCommand, backupSource, moveBackup, resumeSlot, retryOffered, runoutStatus, tangledSlots, type ResumeBox } from './runout'
import { qidiBoxSlotLabel, type QidiBoxSlot } from '../qidi/qidi-box'

// vo_box_runout_continue as Klipper reports it after 1C, T2's PETG slot, ran out with 2D holding the same filament.
const BOX = { runout: true, source: 'box', tool: 2, runout_slot: 2, family: 'PETG', choices: [7, 16], suggested: 7, continuing: -1, error: '' }
// After the external spool ran out with a Box connected and no filament set for it.
const EXTERNAL = { runout: true, source: 'external', tool: 0, runout_slot: 16, family: '', choices: [0, 1, 4], suggested: -1, continuing: -1, error: '' }
// After the Box couldn't feed 1C, T2's PETG slot, as from a tangled spool: 1C is marked Tangled and isn't offered, and
// neither is the external spool.
const TANGLED = { ...BOX, cause: 'tangled', choices: [7], tangled: [2] }
// A file that prints with T4 on a printer with one Box, whose slots end at 1D (3).
const NO_SLOT = { runout: true, source: 'box', cause: 'no_slot', tool: 4, runout_slot: 4, family: 'PLA', color: '#FAFAFA', choices: [0, 3], suggested: -1, continuing: -1, error: '' }

describe('runoutStatus', () => {
  it("carries the printer's choices, in order, with the one the runout setting would pick", () => {
    expect(runoutStatus(BOX, 'paused')).toEqual({ source: 'box', cause: 'runout', slot: 2, tool: 2, family: 'PETG', color: '', choices: [7, 16], suggested: 7, continuing: null, error: '' })
  })

  it('takes an external spool runout, with no family when its filament has no type', () => {
    expect(runoutStatus(EXTERNAL, 'paused')).toEqual({ source: 'external', cause: 'runout', slot: 16, tool: 0, family: '', color: '', choices: [0, 1, 4], suggested: null, continuing: null, error: '' })
  })

  it("takes a pause QIDI's Box caused when it couldn't feed the slot as a tangle, and anything else as a runout", () => {
    expect(runoutStatus(TANGLED, 'paused')).toMatchObject({ source: 'box', cause: 'tangled', slot: 2, choices: [7] })
    expect(runoutStatus({ ...BOX, cause: 'runout' }, 'paused')?.cause).toBe('runout')
    expect(runoutStatus({ ...BOX, cause: 'something new' }, 'paused')?.cause).toBe('runout')
  })

  it('takes a tool with no Box slot as its own cause, also when it is set to the external spool', () => {
    expect(runoutStatus(NO_SLOT, 'paused')).toMatchObject({ source: 'box', cause: 'no_slot', tool: 4, family: 'PLA', color: '#FAFAFA', choices: [0, 3] })
    expect(runoutStatus({ ...NO_SLOT, tool: 1, runout_slot: 16 }, 'paused')).toMatchObject({ source: 'box', cause: 'no_slot', tool: 1 })
  })

  it('reports the slot loading, the external spool among them, and why the last continue failed', () => {
    expect(runoutStatus({ ...BOX, continuing: 16 }, 'paused')?.continuing).toBe(16)
    expect(runoutStatus({ ...BOX, error: "2D didn't load." }, 'paused')?.error).toBe("2D didn't load.")
  })

  it("offers nothing it can't read, as from an older Valve Oil without choices", () => {
    const old = runoutStatus({ runout: true, tool: 2, runout_slot: 2, continuing: -1, error: '' }, 'paused')
    expect(old).toMatchObject({ source: 'box', family: '', choices: [], suggested: null })
    expect(runoutStatus({ ...BOX, choices: [3, -1, 17, '4', 1.5, 16] }, 'paused')?.choices).toEqual([3, 16])
  })

  it('is null unless the print is paused on a runout', () => {
    expect(runoutStatus(BOX, 'printing')).toBeNull()
    expect(runoutStatus({ ...BOX, runout: false }, 'paused')).toBeNull()
    expect(runoutStatus({ ...BOX, runout_slot: -1 }, 'paused')).toBeNull()
    expect(runoutStatus(undefined, 'paused')).toBeNull()
  })
})

describe('tangledSlots', () => {
  it('reads the Box slots marked Tangled, and none from an older Valve Oil', () => {
    expect(tangledSlots(TANGLED)).toEqual([2])
    expect(tangledSlots({ tangled: [0, 5, 16, -1, '3', 1.5] })).toEqual([0, 5])
    expect(tangledSlots(BOX)).toEqual([])
    expect(tangledSlots(undefined)).toEqual([])
  })
})

describe('Resume after a runout', () => {
  const slot = (index: number, present: boolean): QidiBoxSlot => ({ index, label: qidiBoxSlotLabel(index), present, filamentId: null, name: null, type: null, vendor: null, color: null, minTemp: null, maxTemp: null, boxMaxTemp: null, reading: false })
  /** The Box with filament at the given inlets, T2 on `t2`, and `loaded` at the toolhead. */
  const box = (present: number[], t2: number, loaded: number | null = null): ResumeBox => ({
    slots: [0, 1, 2, 3, 4, 5, 6, 7].map((i) => slot(i, present.includes(i))),
    toolMap: { 0: 0, 1: 1, 2: t2 },
    loadedSlot: loaded,
    toolheadFilament: loaded != null,
  })
  const r = (status: Record<string, unknown>) => runoutStatus(status, 'paused')!

  it("carries on from the tool's slot, or the slot that ran out when QIDI hasn't recorded one", () => {
    expect(resumeSlot(r(BOX), { 2: 2 })).toBe(2)
    expect(resumeSlot(r(BOX), { 2: 5 })).toBe(5)
    expect(resumeSlot(r(BOX), {})).toBe(2)
    expect(resumeSlot(r({ ...BOX, tool: -1 }), { 2: 5 })).toBe(2)
  })

  it('shows after a Box runout only once the slot that ran out has a spool the printer doesn’t already offer', () => {
    expect(retryOffered(r(BOX), box([7], 2))).toBe(false)
    expect(retryOffered(r(BOX), box([2, 7], 2))).toBe(true)
    expect(retryOffered(r({ ...BOX, choices: [7, 2, 16] }), box([2, 7], 2))).toBe(false)
  })

  it("shows after a tangle while the tangled slot's filament is still there to free", () => {
    expect(retryOffered(r(TANGLED), box([2, 7], 2, 2))).toBe(true)
  })

  it('shows once a Box load during the pause moved the tool to a slot now at the toolhead', () => {
    // The operator loaded 2B (5) from the Box card, which saved value_t2 = slot5.
    expect(retryOffered(r(BOX), box([5, 7], 5, 5))).toBe(true)
    expect(retryOffered(r(TANGLED), box([2, 5, 7], 5, 5))).toBe(true)
    // Not before that slot reaches the toolhead.
    expect(retryOffered(r(BOX), box([5, 7], 5))).toBe(false)
  })

  // Resuming one shut Klipper down (issue #903).
  it('never shows for a tool with no Box slot', () => {
    expect(retryOffered(r(NO_SLOT), box([0, 3], 2, 3))).toBe(false)
    expect(retryOffered(r({ ...NO_SLOT, tool: 2, runout_slot: 16 }), box([0, 3], 16))).toBe(false)
  })

  it('always shows after an external spool runout', () => {
    expect(retryOffered(r(EXTERNAL), box([], 16))).toBe(true)
  })
})

it('keeps the saved order separate from the draft and removes editing while paused', () => {
  const r = { backup_editable: true, backup_candidates: { 0: [1, 3, 5] }, backup_orders: { 0: [3, 1] } }
  const { order, candidates } = backupSource(r, 0)
  expect(candidates).toEqual([1, 3, 5])
  const next = moveBackup([...order, 5], 5, 0)
  expect(backupCommand(0, next)).toBe('VO_BOX_BACKUPS SLOT=0 ORDER=5,3,1')
  expect(backupCommand(0, [])).toBe('VO_BOX_BACKUPS SLOT=0 ORDER=clear')
  expect(backupSource({ ...r, backup_editable: false }, 0)).toEqual({ order: [3, 1], candidates: null, offered: false })
  expect(backupSource(undefined, 0).candidates).toBeNull()
  expect(backupSource(r, 1).candidates).toBeNull()
})

it('offers Backups only with an order to change or a spool to add', () => {
  const r = (order: number[], candidates: number[]) => ({ backup_editable: true, backup_candidates: { 0: candidates }, backup_orders: { 0: order } })
  expect(backupSource(r([], []), 0).offered).toBe(false)
  expect(backupSource(r([2], []), 0).offered).toBe(true)
  expect(backupSource(r([], [2]), 0).offered).toBe(true)
})
