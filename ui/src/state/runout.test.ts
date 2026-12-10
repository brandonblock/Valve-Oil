import { describe, expect, it } from 'vitest'
import { runoutStatus } from './runout'

// vo_box_runout_continue as Klipper reports it after 1C, T2's PETG slot, ran out with 2D holding the same filament.
const BOX = { runout: true, source: 'box', tool: 2, runout_slot: 2, family: 'PETG', choices: [7, 16], suggested: 7, continuing: -1, error: '' }
// After the external spool ran out with a Box connected and no filament set for it.
const EXTERNAL = { runout: true, source: 'external', tool: 0, runout_slot: 16, family: '', choices: [0, 1, 4], suggested: -1, continuing: -1, error: '' }

describe('runoutStatus', () => {
  it("carries the printer's choices, in order, with the one QIDI's reload would pick", () => {
    expect(runoutStatus(BOX, 'paused')).toEqual({ source: 'box', slot: 2, tool: 2, family: 'PETG', choices: [7, 16], suggested: 7, continuing: null, error: '' })
  })

  it('takes an external spool runout, with no family when its filament has no type', () => {
    expect(runoutStatus(EXTERNAL, 'paused')).toEqual({ source: 'external', slot: 16, tool: 0, family: '', choices: [0, 1, 4], suggested: null, continuing: null, error: '' })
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
