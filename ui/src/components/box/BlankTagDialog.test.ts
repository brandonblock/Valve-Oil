// @vitest-environment happy-dom
import { createElement } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { button, click, render } from '../../test/dom'
import type { PrinterState } from '../../state/printer'

const sent = vi.hoisted(() => [] as string[])
const notNow = vi.hoisted(() => [] as string[])
const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState }))
vi.mock('../control/common', () => ({ send: async (gcode: string) => void sent.push(gcode) }))
vi.mock('../../state/printer', () => ({ usePrinter: <T,>(select: (s: PrinterState) => T) => select(data.printer) }))
// Valve Oil's filament library, within this printer's nozzle.
vi.mock('../../state/filament-library', () => ({
  useNozzleFilaments: () => [
    { id: 'QFA01', name: 'QIDI PLA Rapido', type: 'PLA', vendor: 'QIDI', nozzleMax: 240 },
    { id: 'QFB01', name: 'QIDI PETG Tough', type: 'PETG', vendor: 'QIDI', nozzleMax: 260 },
  ],
}))
vi.mock('../../state/box', async () => {
  const model = await vi.importActual<typeof import('../../state/box-model')>('../../state/box-model')
  return {
    ...model,
    useBox: () => model.deriveBox(data.printer, { database: null, databaseError: false }),
    blankTagNotNow: (key: string) => notNow.push(key),
  }
})

import { BlankTagDialog } from './BlankTagDialog'

// 2A (slot 4) holds filament at its inlet; `variables` are its saved filament and color.
function dialog(variables: Record<string, unknown> = {}) {
  data.printer = {
    conn: 'open', klippy: 'ready', objects: [], console: [], commands: ['VO_BOX_RFID_BLANK_TAG'],
    status: {
      multi_color_controller: {},
      save_variables: { variables: { box_count: 2, enable_box: 1, slot_sync: 'slot-1', ...variables } },
      print_stats: { state: 'standby' },
      'box_stepper slot4': { runout_button: 0 },
      vo_box_rfid: { blank_tags: [{ slot: 4, label: '2A', tag: 'a2' }] },
    },
  } as unknown as PrinterState
  return render(createElement(BlankTagDialog, { question: { slot: 4, label: '2A', tag: 'a2' } })).container.ownerDocument.body
}

beforeEach(() => {
  sent.length = 0
  notNow.length = 0
})

describe("a Box spool's blank tag question", () => {
  it('names the slot and says when the tag is written', () => {
    const el = dialog()
    expect(el.textContent).toContain('2A’s spool has a blank tag')
    expect(el.textContent).toContain('the tag is written the next time it comes past the reader')
  })

  it("starts on the slot's filament and colors, and sets the slot and writes the tag with them", async () => {
    const el = dialog({ filament_slot4: 'QFB01', color_slot4: ['FF8800', '00AA00'] })
    await click(button(el, 'Set and write tag')!)
    expect(sent).toEqual(['VO_BOX_RFID_BLANK_TAG SLOT=4 FILAMENT=QFB01 COLORS=FF8800,00AA00'])
  })

  it('waits for a filament when the slot has none from the library', async () => {
    const el = dialog()
    expect(button(el, 'Set and write tag')!.disabled).toBe(true)
    await click(button(el, 'PLA')!)
    await click(button(el, 'Set and write tag')!)
    expect(sent).toEqual(['VO_BOX_RFID_BLANK_TAG SLOT=4 FILAMENT=QFA01 COLORS=FFFFFF'])
  })

  it('puts the question off for this session with Not now, sending nothing', async () => {
    await click(button(dialog(), 'Not now')!)
    expect(notNow).toEqual(['4:a2'])
    expect(sent).toEqual([])
  })

  it("has Klipper never ask about the spool's tag again", async () => {
    await click(button(dialog(), 'Don’t ask for this spool')!)
    expect(sent).toEqual(['VO_BOX_RFID_BLANK_TAG SLOT=4 IGNORE=1'])
    expect(notNow).toEqual([])
  })
})
