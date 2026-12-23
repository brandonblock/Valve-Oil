// @vitest-environment happy-dom
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { button, click, render } from '../test/dom'
import type { HomeEditorOptions } from '../dashboard/home/editor/controller'

vi.stubGlobal('location', { search: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' })
const seen = vi.hoisted(() => ({ options: null as HomeEditorOptions | null }))
vi.mock('../dashboard/home/editor/useHomeEditor', () => ({
  useHomeEditor: (options: HomeEditorOptions) => {
    seen.options = options
    return { controller: { setMeasurements: () => {} }, editing: false, requestLeave: null, menu: null, controls: null, editor: undefined, activeTabs: {}, activeView: 'normal', view: null, resolved: null, revision: 0 }
  },
}))
vi.mock('../state/files', async (original) => ({ ...(await original<typeof import('../state/files')>()), useHistory: () => null }))
const sent = vi.hoisted(() => [] as string[])
vi.mock('../components/control/common', async (original) => ({ ...(await original<typeof import('../components/control/common')>()), send: async (gcode: string) => void sent.push(gcode) }))
vi.mock('../dashboard/home/layout', async (original) => ({ ...(await original<typeof import('../dashboard/home/layout')>()), HomeLayout: () => null }))

const { printer } = await import('../state/printer')
const { HomeScreen, JobCard, ReadyCard } = await import('./Home')

const editorOptions = (components: string[]) => {
  printer.set((s) => ({ ...s, server: { ...s.server, components } as NonNullable<typeof s.server> }))
  renderToStaticMarkup(createElement(HomeScreen))
  return seen.options
}

describe('Home editor', () => {
  it("offers Spoolman in the Add list only when Moonraker runs Spoolman", () => {
    expect(editorOptions([])?.capabilities).toEqual({ spoolman: false })
    expect(editorOptions(['spoolman'])?.capabilities).toEqual({ spoolman: true })
  })
})

// Dec 21 2026, 3:00 PM in the test's time zone.
const AT = new Date(2026, 11, 21, 15, 0).getTime() / 1000
const WHEN = new Date(AT * 1000).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })

function readyCard(schedule: Record<string, unknown>, status: Record<string, unknown> = {}) {
  printer.set((s) => ({ ...s, conn: 'open', klippy: 'ready', status: { print_stats: { state: 'standby', filename: '' }, vo_print_schedule: schedule, ...status } }))
  sent.length = 0
  const jobs = [{ job_id: '1', filename: 'last.gcode', status: 'completed', start_time: AT - 90_000, end_time: AT - 86_400 }] as Parameters<typeof ReadyCard>[0]['jobs']
  return render(createElement(ReadyCard, { jobs, offer: null })).container
}

describe("Home's scheduled print", () => {
  it('stands in for the last print, with Cancel schedule', async () => {
    const el = readyCard({ file: 'parts/bracket.gcode', at: AT, notice: null })
    expect(el.textContent).toContain('Scheduled print')
    expect(el.textContent).toContain('bracket')
    expect(el.textContent).toContain(`Starts ${WHEN}`)
    expect(el.textContent).not.toContain('Ready to print')
    await click(button(el, 'Cancel schedule')!)
    expect(sent).toEqual(['VO_PRINT_SCHEDULE CANCEL=1'])
  })

  it("says why a scheduled print didn't start, until OK", async () => {
    const notice = (reason: string, message = '') => readyCard({ file: '', at: null, notice: { file: 'bracket.gcode', at: AT, reason, message } })
    let el = notice('print_started')
    expect(el.textContent).toContain(`bracket didn't start at ${WHEN}.`)
    expect(el.textContent).toContain('Another print started first.')
    el = notice('missed')
    expect(el.textContent).toContain('The printer was off or Klipper was stopped at that time.')
    el = notice('failed', 'Filament is drying on the bed.')
    expect(el.textContent).toContain('Filament is drying on the bed.')
    await click(button(el, 'OK')!)
    expect(sent).toEqual(['VO_PRINT_SCHEDULE DISMISS=1'])
  })

  it('shows the last print when nothing is scheduled, and the schedule below a dry', () => {
    let el = readyCard({ file: '', at: null, notice: null })
    expect(el.textContent).toContain('Ready to print')
    expect(el.textContent).not.toContain('Scheduled print')
    el = readyCard({ file: 'bracket.gcode', at: AT, notice: null }, { vo_bed_dry: { temperature: 70, end_time: AT } })
    expect(el.textContent).toContain('Scheduled print')
    expect(button(el, 'Cancel schedule')).toBeDefined()
  })
})

describe("Home's Resume while the external spool's load waits for filament", () => {
  const card = (step: string, filament: boolean, reason: string | null) => {
    printer.set((s) => ({
      ...s,
      conn: 'open',
      klippy: 'ready',
      objects: ['toolhead', 'extruder', 'print_stats'],
      status: {
        print_stats: { state: 'paused', filename: 'part.gcode' },
        gcode_move: { speed_factor: 1, extrude_factor: 1, homing_origin: [0, 0, 0, 0] },
        'filament_switch_sensor filament_switch_sensor': { filament_detected: filament, enabled: true },
        multi_color_controller: { task: { flow_id: 6, current_queue: step ? [step, 'EXT_WIPE'] : [], current_step: step, is_paused: !!step } },
        vo_load_alert: { waiting: !!step, pause: reason ? { reason, step: '' } : null },
      },
    }))
    return render(createElement(JobCard)).container
  }

  it.each([null, 'external_runout'])('hides it, and keeps Cancel, with the pause reason %s', (reason) => {
    for (const step of ['EXT_BITE', 'EXT_LOAD']) {
      const el = card(step, false, reason)
      expect(button(el, 'Resume')).toBeUndefined()
      expect(el.textContent).toContain('Cancel')
    }
  })

  it.each([null, 'external_runout'])('shows it once the load has ended, with the pause reason %s', (reason) => {
    expect(button(card('', true, reason), 'Resume')).toBeDefined()
    expect(button(card('', false, reason), 'Resume')).toBeDefined()
  })
})
