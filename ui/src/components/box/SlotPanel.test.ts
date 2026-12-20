// @vitest-environment happy-dom
import { createElement } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../../test/dom'
import type { PrinterState } from '../../state/printer'

const sent = vi.hoisted(() => [] as string[])
// The printer's state, which re-renders what reads it when it changes, as the real store does.
const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState, listeners: new Set<() => void>() }))
vi.mock('../control/common', () => ({ send: (gcode: string) => sent.push(gcode) }))
vi.mock('../../state/printer', async () => {
  const { useSyncExternalStore } = await vi.importActual<typeof import('react')>('react')
  const subscribe = (listener: () => void) => (data.listeners.add(listener), () => data.listeners.delete(listener))
  return { usePrinter: <T,>(select: (s: PrinterState) => T) => select(useSyncExternalStore(subscribe, () => data.printer)) }
})
vi.mock('../../state/box', async () => ({
  ...(await vi.importActual<typeof import('../../state/box-model')>('../../state/box-model')),
  ...(await vi.importActual<typeof import('../../qidi/qidi-box')>('../../qidi/qidi-box')),
}))
vi.mock('./BoxUnits', () => ({ SLOT_SPOOL: 38 }))
vi.mock('./BackupDialog', () => ({ BackupButton: () => null }))
vi.mock('./FilamentDialog', () => ({ FilamentDialog: () => null }))

import { deriveBox, slotByIndex } from '../../state/box-model'
import { QIDI_BOX_EXTERNAL_SLOT } from '../../qidi/qidi-box'
import { SlotPanel, TangledNotice } from './SlotPanel'

// 2A (4) and 2B (5) hold filament at their inlets, and Valve Oil marked 2A Tangled.
function panel(index: number, status: Record<string, unknown> = {}) {
  data.printer = {
    conn: 'open', klippy: 'ready', objects: [], console: [], commands: [],
    status: {
      multi_color_controller: {},
      save_variables: { variables: { box_count: 2, enable_box: 1, slot_sync: 'slot-1' } },
      print_stats: { state: 'standby' },
      'box_stepper slot4': { runout_button: 0 },
      'box_stepper slot5': { runout_button: 0 },
      vo_box_runout_continue: { mode: 'pause', tangled: [4] },
      ...status,
    },
  } as unknown as PrinterState
  const box = deriveBox(data.printer, { database: null, databaseError: false })
  return render(createElement(SlotPanel, { box, slot: slotByIndex(box, index)! })).container
}

const buttons = (el: Element) => [...el.querySelectorAll('button')].map((b) => b.textContent!.trim()).filter(Boolean)

describe('a Box slot marked Tangled', () => {
  it('says so and what to do, offers Clear Tangled and Eject, and hides Load', () => {
    const el = panel(4)
    expect([...el.querySelectorAll('*')].map((e) => e.textContent)).toContain('Tangled')
    expect(el.textContent).toContain('Free its filament, then clear Tangled.')
    expect(buttons(el)).toContain('Clear Tangled')
    expect(buttons(el)).toContain('Eject')
    expect(buttons(el)).not.toContain('Load')
  })

  it('leaves a slot not marked as it was', () => {
    const el = panel(5)
    expect(el.textContent).not.toContain('Clear Tangled')
    expect(buttons(el)).toEqual(expect.arrayContaining(['Load', 'Eject']))
  })

  it('clears the mark with VO_BOX_TANGLE_CLEAR, once Klipper is ready', async () => {
    const ready = button(render(createElement(TangledNotice, { slot: 4, ready: true })).container, 'Clear Tangled')!
    expect(ready.disabled).toBe(false)
    await click(ready)
    expect(sent).toEqual(['VO_BOX_TANGLE_CLEAR SLOT=4'])
    expect(button(render(createElement(TangledNotice, { slot: 4, ready: false })).container, 'Clear Tangled')!.disabled).toBe(true)
  })
})

describe("a Box slot's NFC tag", () => {
  const chips = (el: Element) => [...el.querySelectorAll('svg[role="img"]')].map((c) => c.getAttribute('aria-label'))

  it('shows a chip beside the filament and names the tag format under it', () => {
    const el = panel(5, { vo_box_rfid: { slot_tags: { slot5: 'openspool' } } })
    expect(chips(el)).toEqual(["Read from the spool's NFC tag (OpenSpool)"])
    expect(el.querySelector('svg[role="img"] title')!.textContent).toBe("Read from the spool's NFC tag (OpenSpool)")
    expect(el.textContent).toContain("Read from the spool's NFC tag (OpenSpool)")
  })

  it("names a format it doesn't know only as an NFC tag", () => {
    const el = panel(5, { vo_box_rfid: { slot_tags: { slot5: 'smartspool' } } })
    expect(chips(el)).toEqual(["Read from the spool's NFC tag"])
  })

  it('shows no chip on a slot no tag identified', () => {
    expect(chips(panel(5, { vo_box_rfid: { slot_tags: { slot4: 'qidi' } } }))).toEqual([])
  })
})

describe("the external spool's USB tag reader", () => {
  const READER = 'ACS ACR1552U (072f:2224)'

  // The external spool on a printer without a Box, with the reader's status (none when undefined).
  function external(tagReader?: unknown, klippy = 'ready') {
    data.printer = {
      conn: 'open', klippy, objects: [], console: [], commands: [],
      status: {
        multi_color_controller: {},
        save_variables: { variables: { box_count: 0, slot_sync: 'slot16' } },
        print_stats: { state: 'standby' },
        ...(tagReader === undefined ? {} : { vo_usb_tag_reader: tagReader }),
      },
    } as unknown as PrinterState
    const box = deriveBox(data.printer, { database: null, databaseError: false })
    return render(createElement(SlotPanel, { box, slot: slotByIndex(box, QIDI_BOX_EXTERNAL_SLOT)! })).container
  }
  const row = (el: Element) => el.querySelector(`[title="${READER}"]`)
  const MESSAGES = ['Tag reader ready', 'Tag read:', 'Tag not recognized', 'Tag ignored during a print', 'Tag moved away too soon']
  const noRow = (el: Element) => {
    expect(el.querySelector('img[src$="valve-tag-mark.svg"]')).toBeNull()
    for (const m of MESSAGES) expect(el.textContent).not.toContain(m)
  }

  it('shows nothing without the object, without a reader, or while Klipper is not ready', () => {
    noRow(external())
    noRow(external({ reader: null, last: null }))
    noRow(external({ reader: '', last: null }))
    noRow(external({ reader: READER, last: null }, 'startup'))
  })

  it.each([
    [null, 'Tag reader ready'],
    [{ result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] }, 'Tag read: Generic PLA'],
    [{ result: 'unrecognized' }, 'Tag not recognized'],
    [{ result: 'printing' }, 'Tag ignored during a print'],
    [{ result: 'incomplete' }, 'Tag moved away too soon'],
  ])('shows the last read %j as "%s", with the mark and the reader named', (last, text) => {
    const el = row(external({ reader: READER, last }))!
    expect(el.textContent).toBe(text)
    expect(el.querySelector('img')!.getAttribute('src')).toMatch(/valve-tag-mark\.svg$/)
    expect(el.querySelector('img')!.getAttribute('alt')).toBe('')
  })

  it('appears when a reader is plugged in and goes when it is unplugged', () => {
    const el = external({ reader: null, last: null })
    const update = (tagReader: unknown) => act(() => {
      data.printer = { ...data.printer, status: { ...data.printer.status, vo_usb_tag_reader: tagReader } } as PrinterState
      data.listeners.forEach((l) => l())
    })
    noRow(el)
    update({ reader: READER, last: null })
    expect(row(el)?.textContent).toBe('Tag reader ready')
    update({ reader: READER, last: { result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] } })
    expect(row(el)?.textContent).toBe('Tag read: Generic PLA')
    update({ reader: null, last: { result: 'applied', filament: 'Generic PLA', colors: ['FF0000'] } })
    noRow(el)
  })
})
