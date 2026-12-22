// The System screen's calculations, one block per source file.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createBuffer, klipperChartValues, mcuChartValues, pushSample } from './chart-data'
import { collectorObjects, collectorPath, referencedObjects } from './collectors'
import { MAX_LINES, hasMore, readEarlier, readNew, readTail, shownBytes, tailFrom } from './log-tail'
import { FAULT_CHECK_POLL_MS, faultCheckPollDelay, faultReportName, parseFaultCheck } from './fault-check'
import { answering, statusResponse, stubPage } from '../../state/test-page'

type LiveCase = 'idle' | 'running' | 'network failure' | 'HTTP failure' | 'timeout' | 'malformed payload' | 'stale cache'
type ActionCase = 'klipper service start' | 'klipper service stop' | 'klipper service restart' | 'moonraker service start' | 'moonraker service restart' | 'VO screen restart' | 'Klipper restart' | 'firmware restart' | 'Klipper service recovery' | 'host reboot' | 'host shutdown'

async function actionHarness(state: LiveCase) {
  const response = state === 'idle' || state === 'stale cache' ? statusResponse(false)
    : state === 'running' ? statusResponse(true)
      : state === 'malformed payload' ? new Response('{}', { status: 200 })
        : state === 'HTTP failure' ? new Response(JSON.stringify({ error: 'unavailable' }), { status: 503, headers: { 'Content-Type': 'application/json' } })
          : state === 'timeout' ? new DOMException('The operation timed out', 'TimeoutError')
            : new TypeError('Failed to fetch')
  const fetchMock = answering(response)
  stubPage(fetchMock)
  const actions = await import('./Services')
  const { client } = await import('../../state/printer')
  if (state === 'stale cache') {
    const { readLiveUpdateState } = await import('../../state/valve-oil')
    expect(await readLiveUpdateState()).toBe('idle')
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  }
  const call = vi.spyOn(client, 'call').mockResolvedValue(undefined)
  return { actions, call }
}

async function runAction(action: ActionCase, state: LiveCase, goAheadUnchecked = false) {
  const { actions, call } = await actionHarness(state)
  const unchecked = vi.fn().mockResolvedValue(goAheadUnchecked)
  if (action === 'klipper service start') await actions.dispatchServiceAction('klipper', 'start', 'idle', unchecked)
  else if (action === 'klipper service stop') await actions.dispatchServiceAction('klipper', 'stop', 'idle', unchecked)
  else if (action === 'klipper service restart') await actions.dispatchServiceAction('klipper', 'restart', 'idle', unchecked)
  else if (action === 'moonraker service start') await actions.dispatchServiceAction('moonraker', 'start', 'idle', unchecked)
  else if (action === 'moonraker service restart') await actions.dispatchServiceAction('moonraker', 'restart', 'idle', unchecked)
  else if (action === 'VO screen restart') await actions.dispatchServiceAction('vo-screen', 'restart', 'idle', unchecked)
  else if (action === 'Klipper restart') await actions.dispatchKlipperAction('restart', 'idle', unchecked)
  else if (action === 'firmware restart') await actions.dispatchKlipperAction('firmware-restart', 'idle', unchecked)
  else if (action === 'Klipper service recovery') await actions.dispatchKlipperAction('service-restart', 'idle', unchecked)
  else if (action === 'host reboot') await actions.dispatchHostPowerAction('reboot', 'idle', unchecked)
  else await actions.dispatchHostPowerAction('shutdown', 'idle', unchecked)
  const expectedMethod = action === 'Klipper restart' ? 'printer.restart'
    : action === 'firmware restart' ? 'printer.firmware_restart'
      : action === 'host reboot' ? 'machine.reboot'
        : action === 'host shutdown' ? 'machine.shutdown'
          : action === 'klipper service start' || action === 'moonraker service start' ? 'machine.services.start'
            : action === 'klipper service stop' ? 'machine.services.stop'
              : 'machine.services.restart'
  const expectedService = action === 'moonraker service start' || action === 'moonraker service restart' ? 'moonraker'
    : action === 'VO screen restart' ? 'vo-screen'
    : action === 'klipper service start' || action === 'klipper service stop' || action === 'klipper service restart' || action === 'Klipper service recovery' ? 'klipper'
      : null
  return { sent: call.mock.calls.filter(([method, params]) => method === expectedMethod && (expectedService == null || params?.service === expectedService)), asked: unchecked.mock.calls.length }
}

afterEach(() => vi.unstubAllGlobals())

describe('consequential actions', () => {
  const actions: ActionCase[] = ['klipper service start', 'klipper service stop', 'klipper service restart', 'moonraker service start', 'moonraker service restart', 'VO screen restart', 'Klipper restart', 'firmware restart', 'Klipper service recovery', 'host reboot', 'host shutdown']

  const unknownStates: LiveCase[] = ['network failure', 'HTTP failure', 'timeout', 'malformed payload', 'stale cache']

  it.each(actions)('dispatches %s once after a fresh idle read, without asking', async (action) => {
    expect(await runAction(action, 'idle')).toEqual({ sent: [expect.anything()], asked: 0 })
  })

  it.each(actions)('does not dispatch %s, or offer to, while an update runs', async (action) => {
    expect(await runAction(action, 'running', true)).toEqual({ sent: [], asked: 0 })
  })

  it.each(actions.flatMap((action) => unknownStates.map((state) => [action, state] as const)))('asks before %s when the live state is %s, and holds it when declined', async (action, state) => {
    expect(await runAction(action, state, false)).toEqual({ sent: [], asked: 1 })
  })

  // Restarting Klipper or rebooting is how an operator recovers a status service that doesn't answer.
  it.each(actions.flatMap((action) => unknownStates.map((state) => [action, state] as const)))('dispatches %s once when the operator goes ahead with the live state %s', async (action, state) => {
    expect(await runAction(action, state, true)).toEqual({ sent: [expect.anything()], asked: 1 })
  })
})

describe('chart-data.ts', () => {
  describe('mcuChartValues', () => {
    it('charts load and awake time as Fluidd does', () => {
      expect(mcuChartValues({ mcu_awake: 0.039, mcu_task_avg: 0.000026, mcu_task_stddev: 0.000018 })).toEqual({ load: 3.2, awake: 0.78 })
    })
    it('charts only what an MCU reports', () => {
      expect(mcuChartValues({ mcu_awake: 0.012 })).toEqual({ awake: 0.24 })
      expect(mcuChartValues(undefined)).toEqual({})
    })
  })

  describe('klipperChartValues', () => {
    it("turns cputime into a percent of a core over Klipper's clock", () => {
      expect(klipperChartValues({ sysload: 0.65 }, { cputime: 100, eventtime: 500 }, { cputime: 101.5, eventtime: 502 }, { timers: 80, main_thread_load: 0.251 })).toEqual({ load: 0.65, cputime_change: 75, timers: 80, main_thread: 25.1 })
    })
    it('waits for a second sample before charting Klipper load', () => {
      expect(klipperChartValues({ sysload: 0.5 }, null, { cputime: 10, eventtime: 500 })).toEqual({ load: 0.5 })
    })
    it('averages updates a hidden page gets late over the time they cover, without a spike', () => {
      // A page hidden for six minutes at 25 % gets 90 s of CPU at once. Over the browser's one second between samples
      // it charted 9000 %.
      expect(klipperChartValues({}, { cputime: 100, eventtime: 1000 }, { cputime: 100, eventtime: 1000 })).toEqual({})
      expect(klipperChartValues({}, { cputime: 100, eventtime: 1000 }, { cputime: 190, eventtime: 1360 })).toEqual({ cputime_change: 25 })
    })
  })

  describe('pushSample', () => {
    it('keeps columns aligned and drops the oldest past retention', () => {
      const b = createBuffer()
      pushSample(b, 1, { a: 1 }, 3)
      pushSample(b, 2, { a: 2, b: 5 }, 3)
      pushSample(b, 3, { b: 6 }, 3)
      pushSample(b, 4, { a: 4, b: 7 }, 3)
      expect(b.times).toEqual([2, 3, 4])
      expect(b.cols.a).toEqual([2, NaN, 4])
      expect(b.cols.b).toEqual([5, 6, 7])
    })
  })
})

describe('collectors.ts', () => {
  describe('referencedObjects', () => {
    it('finds dotted and bracketed objects', () => {
      expect(referencedObjects("printer.motion_report.live_extruder_velocity * Math.PI * (printer.configfile.settings.extruder.filament_diameter / 2) ** 2 + printer['tmc2209 extruder'].run_current")).toEqual([
        'motion_report',
        'configfile',
        'tmc2209 extruder',
      ])
    })
    it('finds nothing in a constant', () => {
      expect(referencedObjects('12')).toEqual([])
    })
  })

  describe('collectorObjects', () => {
    it('lists the objects plain names read', () => {
      expect(collectorObjects(["printer.toolhead.max_velocity * 2", "printer['mcu THR'].last_stats.mcu_awake", '12'])).toEqual(['toolhead', 'mcu THR'])
    })
    it('asks for everything when a collector reads printer some other way', () => {
      expect(collectorObjects(['printer.toolhead.max_velocity', 'Object.keys(printer).length'])).toBeNull()
      expect(collectorObjects(['printer[name].value'])).toBeNull()
    })
  })
  describe('collectorPath', () => {
    it('builds paths a collector can evaluate', () => {
      expect(collectorPath(['toolhead', 'position', 0])).toBe('printer.toolhead.position[0]')
      expect(collectorPath(['mcu THR', 'last_stats', 'mcu_awake'])).toBe("printer['mcu THR'].last_stats.mcu_awake")
      expect(collectorPath(['gcode_macro _X', "it's"])).toBe("printer['gcode_macro _X']['it\\'s']")
    })
  })
})

describe('log-tail.ts', () => {
  const enc = new TextEncoder()
  const bytes = (s: string) => enc.encode(s)

  describe('tailFrom', () => {
    it('keeps a whole log whole', () => {
      const t = tailFrom(0, bytes('a\nb\n'), 4)
      expect([t.lines, t.partial, t.first, t.end, t.total]).toEqual([['a', 'b'], '', 0, 4, 4])
    })
    it('drops the partial first line of a tail', () => {
      const t = tailFrom(100, bytes('ial line\nnext\nlast\n'), 119)
      expect([t.lines, t.first, shownBytes(t), t.total]).toEqual([['next', 'last'], 109, 10, 119])
    })
    it('keeps an unfinished last line apart, and reads Windows line ends as Klipper does', () => {
      const t = tailFrom(0, bytes('a\r\nb\npart'), 0)
      expect([t.lines, t.partial, t.end, t.size]).toEqual([['a', 'b'], 'part', 5, 9])
    })
    it('caps very long logs to the newest lines', () => {
      const t = tailFrom(0, bytes(Array.from({ length: MAX_LINES + 5 }, (_, i) => `l${i}\n`).join('')), 1)
      expect(t.lines.length).toBe(MAX_LINES)
      expect(t.lines[0]).toBe('l5')
      expect(t.cut).toBe(true)
      expect(t.first).toBe(15)
      expect(hasMore(t)).toBe(false)
    })
    it('counts the size shown in bytes, not characters', () => {
      const t = tailFrom(0, bytes('größe 20 °C\n'), 0)
      expect(shownBytes(t)).toBe(15)
    })
  })

  // A log file behind Moonraker's file handler, answering range requests as Tornado does.
  function logServer(initial: string) {
    let file = bytes(initial)
    const requests: (string | null)[] = []
    const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
      const range = (init?.headers as Record<string, string> | undefined)?.Range ?? null
      requests.push(range)
      const size = file.length
      if (!range) return new Response(file.slice(), { status: 200 })
      const [, a, b] = /bytes=(\d+)-(\d*)/.exec(range)!
      const start = Number(a)
      const end = b ? Number(b) + 1 : size
      if (start >= size) return new Response('', { status: 416, headers: { 'Content-Range': `bytes */${size}` } })
      if (start === 0 && end >= size) return new Response(file.slice(), { status: 200 })
      return new Response(file.slice(start, Math.min(end, size)), { status: 206, headers: { 'Content-Range': `bytes ${start}-${Math.min(end, size) - 1}/${size}` } })
    })
    vi.stubGlobal('fetch', fetchMock)
    return {
      requests,
      write: (s: string) => void (file = new Uint8Array([...file, ...bytes(s)])),
      replace: (s: string) => void (file = bytes(s)),
    }
  }
  const lines = (from: number, n: number) => Array.from({ length: n }, (_, i) => `line ${from + i}\n`).join('')

  afterEach(() => vi.unstubAllGlobals())

  it('follows a log reading only what was written since', async () => {
    const log = logServer(lines(0, 100))
    const size = bytes(lines(0, 100)).length
    let t = await readTail('/log', size, 200)
    expect(log.requests).toEqual([`bytes=${size - 200}-`])
    log.write('line 100\nline 1')
    t = await readNew('/log', t, 200)
    // One byte early, to check the file is the same one.
    expect(log.requests[1]).toBe(`bytes=${size - 1}-`)
    expect(t.lines.at(-1)).toBe('line 100')
    expect(t.partial).toBe('line 1')
    log.write('01\n')
    t = await readNew('/log', t, 200)
    expect(t.lines.slice(-2)).toEqual(['line 100', 'line 101'])
    expect(t.partial).toBe('')
    const same = await readNew('/log', t, 200)
    expect(same).toBe(t)
  })

  it('reads a log again from its new end after a rollover, at any size', async () => {
    const log = logServer(lines(0, 100))
    let t = await readTail('/log', bytes(lines(0, 100)).length, 300)
    log.replace('new 1\nnew 2\n')
    t = await readNew('/log', t, 300)
    expect(t.lines).toEqual(['new 1', 'new 2'])
    expect(t.first).toBe(0)
    // Written past the old end before the next read: the byte before the old end isn't a line end any more.
    log.replace(lines(500, 200))
    t = await readNew('/log', t, 300)
    expect(t.lines.at(-1)).toBe('line 699')
    expect(t.first + shownBytes(t)).toBe(bytes(lines(500, 200)).length)
    log.write('line 700\n')
    t = await readNew('/log', t, 300)
    expect(t.lines.at(-1)).toBe('line 700')
    expect(t.lines.filter((l) => l === 'line 699').length).toBe(1)
  })

  it('reads only earlier lines for Show more, and stops offering more at the line cap', async () => {
    const log = logServer(lines(0, 100))
    const size = bytes(lines(0, 100)).length
    let t = await readTail('/log', size, 100)
    const first = t.first
    const before = t.lines.length
    t = await readEarlier('/log', t, 400)
    expect(log.requests[1]).toBe(`bytes=${size - 400}-${first - 1}`)
    expect(t.lines.length).toBeGreaterThan(before)
    expect(t.lines.at(-1)).toBe('line 99')
    expect(t.lines.join('\n') + '\n').toBe(lines(100 - t.lines.length, t.lines.length))
    t = await readEarlier('/log', t, 1e6)
    expect(t.first).toBe(0)
    expect(hasMore(t)).toBe(false)

    logServer(lines(0, MAX_LINES + 50))
    const big = bytes(lines(0, MAX_LINES + 50)).length
    let c = await readTail('/log', big, 1000)
    c = await readEarlier('/log', c, big)
    expect(c.lines.length).toBe(MAX_LINES)
    expect(c.cut).toBe(true)
    expect(hasMore(c)).toBe(false)
  })
})

describe('fault-check.ts', () => {
  it('asks about a running check only while the page shows, and at once when it shows again', () => {
    expect(faultCheckPollDelay(true, false)).toBe(FAULT_CHECK_POLL_MS)
    expect(faultCheckPollDelay(false, false)).toBeNull()
    expect(faultCheckPollDelay(false, true)).toBeNull()
    expect(faultCheckPollDelay(true, true)).toBe(0)
  })

  // A finished check as the status service (`vo-services status`) sends it.
  const finding = (over: Record<string, unknown> = {}) => ({
    id: 'box_step_clock_offset',
    title: "A Box slot motor's step clock is off Klipper's",
    severity: 'fixed',
    meaning: 'The Box kept a slot motor’s step clock seconds away from Klipper’s.',
    action: 'Nothing, on Valve Oil 26.11.22.2 or later.',
    fixed_in: '26.11.22.2',
    docs: 'https://github.com/thelegendtubaguy/valve-oil/blob/main/docs/troubleshooting.md#box-slot-step-clock',
    count: 2,
    first: '2026-11-22 09:07:58',
    last: '2026-11-22 11:40:02',
    details: ["Box 1 slot stepper oid 11: 23.7 s behind Klipper's"],
    evidence: ["2026-11-22 09:07:58 - mcu 'mcu_box1': got {'oid': 11, 'clk': 4035537278, '#name': 'last_step_clk'}"],
    ...over,
  })
  const done = (findings: unknown[], checked: Record<string, unknown> = {}) => ({
    state: 'done',
    since: 'all',
    started_at: '2026-11-22T12:00:00Z',
    finished_at: '2026-11-22T12:00:09Z',
    error: null,
    result: {
      schema: 1,
      checked: { since: 'all', files: [{ name: 'klippy.log', size: 2048, read_from: 0, bytes_read: 2048 }], from: '2026-11-20 08:00:00', to: '2026-11-22 11:59:59', complete: true, stopped: null, elapsed: 4.2, ...checked },
      installed: '26.11.22.2',
      findings,
    },
    report: 'Valve Oil diagnostics\n',
  })

  describe('parseFaultCheck', () => {
    it('reads a finished check', () => {
      const check = parseFaultCheck(done([finding()]))
      expect(check?.state).toBe('done')
      expect(check?.report).toBe('Valve Oil diagnostics\n')
      expect(check?.result?.checked).toMatchObject({ from: '2026-11-20 08:00:00', to: '2026-11-22 11:59:59', complete: true, stopped: null })
      expect(check?.result?.findings).toEqual([finding({ fixed_in: undefined })])
    })

    it('reads no check, a running one, and a failed one', () => {
      expect(parseFaultCheck({ state: 'idle', since: null, started_at: null, finished_at: null, error: null, result: null, report: null })?.state).toBe('idle')
      expect(parseFaultCheck({ state: 'running', since: 'day', started_at: '2026-11-22T12:00:00Z' })).toMatchObject({ state: 'running', result: null })
      expect(parseFaultCheck({ state: 'failed', error: 'The check could not be run.' })).toMatchObject({ state: 'failed', error: 'The check could not be run.', result: null })
    })

    it('is no check for a body it does not understand', () => {
      for (const body of [null, 'done', [], {}, { state: 'paused' }]) expect(parseFaultCheck(body)).toBeNull()
    })

    it('reads no result from another schema or a malformed one', () => {
      expect(parseFaultCheck({ ...done([finding()]), result: { ...done([]).result, schema: 2 } })?.result).toBeNull()
      expect(parseFaultCheck({ ...done([]), result: 'nothing' })?.result).toBeNull()
    })

    it('leaves out findings without an id or a title', () => {
      const check = parseFaultCheck(done([finding({ id: undefined }), finding({ id: 'qidi_error', title: '' }), 'qidi_error', null, finding({ id: 'kept' })]))
      expect(check?.result?.findings.map((f) => f.id)).toEqual(['kept'])
    })

    it('reads an unknown severity as info and lists the most severe first', () => {
      const check = parseFaultCheck(done([finding({ id: 'a', severity: 'info' }), finding({ id: 'b', severity: 'critical' }), finding({ id: 'c', severity: 'repaired' }), finding({ id: 'd', severity: 'fault' })]))
      expect(check?.result?.findings.map((f) => [f.id, f.severity])).toEqual([['d', 'fault'], ['c', 'repaired'], ['a', 'info'], ['b', 'info']])
    })

    it('ignores unknown keys and fields of the wrong type', () => {
      const check = parseFaultCheck({ ...done([finding({ extra: 1, count: 'two', details: ['kept', 3, null], evidence: 'one line', docs: 'javascript:alert(1)' })]), extra: true })
      expect(check?.result?.findings[0]).toMatchObject({ count: 0, details: ['kept'], evidence: [], docs: null })
      expect(check?.result?.findings[0]).not.toHaveProperty('extra')
    })

    it('reads a check that did not say it read the whole period as partial', () => {
      expect(parseFaultCheck(done([], { complete: false, stopped: 'time' }))?.result?.checked).toMatchObject({ complete: false, stopped: 'time' })
      expect(parseFaultCheck(done([], { complete: 'yes' }))?.result?.checked.complete).toBe(false)
    })
  })

  describe('faultReportName', () => {
    it('names the report for when the check finished, in UTC', () => {
      expect(faultReportName('2026-11-22T12:00:09Z')).toBe('valve-oil-diagnostics-20261122T120009Z.txt')
      expect(faultReportName(null, new Date('2026-11-22T13:04:05.678Z'))).toBe('valve-oil-diagnostics-20261122T130405Z.txt')
    })
  })
})
