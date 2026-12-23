import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import type { PrinterState } from '../../state/printer'
import type { BoxState } from '../../state/box-model'

const data = vi.hoisted(() => ({ box: null as unknown as BoxState }))
vi.mock('../toast', () => ({ attempt: vi.fn() }))
vi.mock('../../state/printer', () => ({ runGcode: vi.fn(), useKlippyReady: () => true }))
vi.mock('../../state/box', async () => {
  const model = await vi.importActual<typeof import('../../state/box-model')>('../../state/box-model')
  return { slotByIndex: model.slotByIndex, useBox: () => data.box }
})

import { deriveBox } from '../../state/box-model'
import { runoutStatus } from '../../state/runout'
import { RunoutContinue } from './RunoutContinue'

// T2 prints from 1C (2) unless a test moves it; 2B (5) and 2D (7) hold filament at their inlets.
function box(variables: Record<string, unknown>, status: PrinterState['status'] = {}): BoxState {
  const printer = {
    conn: 'open', klippy: 'ready', objects: [], console: [], commands: [],
    status: {
      multi_color_controller: {},
      save_variables: { variables: { box_count: 2, enable_box: 1, value_t2: 'slot2', ...variables } },
      print_stats: { state: 'paused' },
      'box_stepper slot2': { runout_button: 0 },
      'box_stepper slot5': { runout_button: 0 },
      'box_stepper slot7': { runout_button: 0 },
      ...status,
    },
  } as unknown as PrinterState
  return deriveBox(printer, { database: null, databaseError: false })
}

const RUNOUT = { runout: true, source: 'box', cause: 'runout', tool: 2, runout_slot: 2, family: 'PETG', choices: [7, 16], suggested: 7, continuing: -1, error: '' }
const TANGLED = { ...RUNOUT, cause: 'tangled', choices: [7], tangled: [2] }

const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/&#x27;/g, "'").replace(/\s+/g, ' ').trim()
function render(status: Record<string, unknown>, b: BoxState) {
  data.box = b
  return text(renderToStaticMarkup(createElement(RunoutContinue, { runout: runoutStatus(status, 'paused')!, resuming: false })))
}

describe('the runout card after the Box couldn’t feed a slot', () => {
  it('says so, offers slots of the same family without the external spool, and that continuing unloads the slot first', () => {
    const shown = render(TANGLED, box({}))
    expect(shown).toContain("The Box couldn't feed 1C")
    expect(shown).toContain('Its spool may be tangled or stuck. Continue from a PETG slot in any color.')
    expect(shown).toContain("Free 1C's filament, then Resume carries on from it.")
    expect(shown).toContain('Continuing unloads 1C first.')
    expect(shown).toContain('2D')
    expect(shown).not.toContain('External spool')
  })

  it('offers every loaded slot when the filament has no material, as after a runout', () => {
    expect(render({ ...TANGLED, family: '', choices: [5, 7] }, box({}))).toContain("1C's filament has no material set, so every loaded slot is offered.")
  })

  it('says Resume carries on from the slot a Box load during the pause moved the tool to', () => {
    // The operator loaded 2B from the Box card, which saved value_t2 = slot5 with 2B at the toolhead.
    const moved = box({ value_t2: 'slot5', last_load_slot: 'slot5', slot_sync: 'slot5' }, { box_extras: { b_endstop_state: 0 }, 'filament_switch_sensor filament_switch_sensor': { filament_detected: true } })
    const shown = render(TANGLED, moved)
    expect(shown).toContain('Resume carries on from 2B.')
    expect(shown).not.toContain("Free 1C's filament")
    // 1C's filament has already left the toolhead.
    expect(shown).not.toContain('Continuing unloads')
  })
})

describe('the runout card after a slot ran out', () => {
  it('keeps its text, with Resume trying the slot again once it has a spool the printer doesn’t offer', () => {
    const shown = render(RUNOUT, box({}))
    expect(shown).toContain('1C ran out')
    expect(shown).toContain('Resume tries 1C again.')
    expect(shown).toContain('External spool')
    expect(shown).not.toContain('Continuing unloads')
  })

  it('says Resume carries on from the slot loaded during the pause', () => {
    const moved = box({ value_t2: 'slot5', last_load_slot: 'slot5', slot_sync: 'slot5' }, { box_extras: { b_endstop_state: 0 }, 'filament_switch_sensor filament_switch_sensor': { filament_detected: true } })
    const shown = render(RUNOUT, moved)
    expect(shown).toContain('Resume carries on from 2B.')
    expect(shown).not.toContain('Resume tries')
  })
})

describe('the runout card for a tool the file uses that has no Box slot', () => {
  const NO_SLOT = { ...RUNOUT, cause: 'no_slot', tool: 9, runout_slot: 9, family: 'PLA', color: '#FAFAFA', choices: [5, 7], suggested: -1 }

  it('names the tool and its material, and offers only Box slots, with no Resume', () => {
    const shown = render(NO_SLOT, box({}))
    expect(shown).toContain('T9 has no Box slot')
    expect(shown).toContain('The file has PLA for T9. Choose the slot to print it from.')
    expect(shown).toContain('2B')
    expect(shown).toContain('2D')
    expect(shown).not.toContain('Resume')
    expect(shown).not.toContain('External spool')
  })

  it('says the same for a tool set to the external spool, and for a file without materials', () => {
    const shown = render({ ...NO_SLOT, runout_slot: 16, family: '', color: '' }, box({}))
    expect(shown).toContain('T9 has no Box slot Choose the slot to print it from.')
    expect(shown).not.toContain('external spool ran out')
  })
})
