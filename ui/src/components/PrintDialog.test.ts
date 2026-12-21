// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, button, click, render } from '../test/dom'
import type { PrinterState } from '../state/printer'

const sent = vi.hoisted(() => [] as string[])
const toasts = vi.hoisted(() => [] as string[])
const data = vi.hoisted(() => ({ printer: null as unknown as PrinterState }))
vi.mock('../state/printer', () => ({
  usePrinter: <T,>(select: (s: PrinterState) => T) => select(data.printer),
  runGcode: async (script: string) => void sent.push(script),
  client: { call: async () => null, print: async () => 'ok' },
  printerNow: () => Date.now() / 1000,
}))
vi.mock('../state/files', () => ({
  // A one-color PLA file whose tool the Box's 1C matches.
  fetchMeta: async () => ({ filename: 'cube.gcode', filament_type: 'PLA', filament_colors: ['#000000'], used_extruders: [0] }),
  thumbnailUrl: () => null,
  deleteItem: async () => {},
}))
vi.mock('../state/box', async () => {
  const { QIDI_BOX_EXTERNAL_SLOT } = await vi.importActual<typeof import('../qidi/qidi-box')>('../qidi/qidi-box')
  const slot = { index: 2, label: '1C', present: true, filamentId: null, name: 'QIDI PLA', type: 'PLA', vendor: 'QIDI', color: '#000000', minTemp: null, maxTemp: null, boxMaxTemp: null, reading: false }
  return { QIDI_BOX_EXTERNAL_SLOT, useBox: () => ({ boxCount: 1, enabled: true, slots: [slot], toolheadFilament: true }) }
})
vi.mock('./toast', () => ({ toast: (text: string) => void toasts.push(text), attempt: async (run: () => Promise<unknown>) => run() }))

import { PrintDialog } from './PrintDialog'

// 2026-12-20 14:25 in the test's time zone; Later starts on 15:00.
const NOW = new Date(2026, 11, 20, 14, 25)
const NEXT_HOUR = new Date(2026, 11, 20, 15, 0).getTime() / 1000

function printer(status: Record<string, unknown> = {}, objects = ['vo_print_schedule']) {
  data.printer = {
    conn: 'open', klippy: 'ready', objects, console: [], commands: [],
    status: { print_stats: { state: 'standby', filename: '' }, save_variables: { variables: {} }, vo_print_schedule: { file: '', at: null, notice: null }, ...status },
  } as unknown as PrinterState
}

const onClose = vi.fn()
let shown: (() => void) | null = null
async function dialog() {
  // One dialog at a time, as the page shows it.
  shown?.()
  const { container, unmount } = render(createElement(PrintDialog, { filename: 'cube.gcode', onClose }))
  shown = unmount
  // The file's metadata arrives.
  await act(async () => {})
  return container.ownerDocument.body
}

/** Types into a native input, as the browser does. */
function type(input: HTMLInputElement, value: string) {
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

const input = (el: HTMLElement, kind: 'date' | 'time') => el.querySelector<HTMLInputElement>(`input[type=${kind}]`)!

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(NOW)
  sent.length = 0
  toasts.length = 0
  onClose.mockReset()
  printer()
})
afterEach(() => {
  vi.useRealTimers()
  shown = null
})

describe('print dialog Later', () => {
  it('starts on Now, and Later offers a date and time from the next whole hour', async () => {
    const el = await dialog()
    expect(button(el, 'Now')?.getAttribute('aria-pressed')).toBe('true')
    expect(button(el, 'Start print')).toBeDefined()
    expect(el.querySelector('input[type=date]')).toBeNull()
    await click(button(el, 'Later')!)
    expect(input(el, 'date').value).toBe('2026-12-20')
    expect(input(el, 'date').min).toBe('2026-12-20')
    expect(input(el, 'date').max).toBe('2026-12-27')
    expect(input(el, 'time').value).toBe('15:00')
    expect(button(el, 'Start print')).toBeUndefined()
    expect(button(el, 'Schedule')?.disabled).toBe(false)
  })

  it("schedules with one line carrying the slots, without saving them or sending the print's choices now", async () => {
    const el = await dialog()
    await click(button(el, 'Later')!)
    await click(button(el, 'Schedule')!)
    expect(sent).toEqual([`VO_PRINT_SCHEDULE FILE="cube.gcode" AT=${NEXT_HOUR} SLOTS=0:2`])
    expect(toasts).toEqual([`cube will start ${new Date(NEXT_HOUR * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}.`])
    expect(onClose).toHaveBeenCalled()
  })

  it('turns Schedule off for a time that has passed or is more than 7 days ahead', async () => {
    const el = await dialog()
    await click(button(el, 'Later')!)
    type(input(el, 'time'), '14:00')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
    type(input(el, 'date'), '2026-12-27')
    expect(button(el, 'Schedule')?.disabled).toBe(false)
    type(input(el, 'time'), '14:30')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
    type(input(el, 'time'), '')
    expect(button(el, 'Schedule')?.disabled).toBe(true)
  })

  it('says which scheduled print a new one replaces', async () => {
    printer({ vo_print_schedule: { file: 'old/benchy.gcode', at: NEXT_HOUR + 7200, notice: null } })
    const el = await dialog()
    expect(el.textContent).not.toContain('Replaces')
    await click(button(el, 'Later')!)
    expect(el.textContent).toContain('Replaces benchy, scheduled for')
  })

  it('is offered only where Start is, on a printer that can schedule', async () => {
    for (const state of ['printing', 'paused']) {
      printer({ print_stats: { state, filename: 'other.gcode' } })
      const el = await dialog()
      expect(button(el, 'Later')).toBeUndefined()
      expect(button(el, 'Start print')?.disabled).toBe(true)
    }
    printer({ vo_bed_dry: { temperature: 70, end_time: NOW.getTime() / 1000 + 3600 } })
    let el = await dialog()
    expect(button(el, 'Later')).toBeUndefined()
    expect(button(el, 'Start print')).toBeUndefined()
    printer({}, [])
    el = await dialog()
    expect(button(el, 'Later')).toBeUndefined()
    expect(button(el, 'Start print')).toBeDefined()
  })
})
