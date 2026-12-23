import { afterEach, beforeEach, expect, it, vi } from 'vitest'

// Each RPC waits for an explicit answer so tests can interleave reconnects, notifications and slow history.
type Call = { method: string; params?: Record<string, unknown>; resolve: (v: unknown) => void; reject: (e: Error) => void }
const fake = vi.hoisted(() => ({
  calls: [] as Call[],
  handlers: new Map<string, (params: unknown[]) => void>(),
  onState: null as ((s: string) => void) | null,
}))

vi.mock('../moonraker/client', () => ({
  resolveMoonrakerOrigin: () => 'http://printer.test',
  MoonrakerClient: class {
    call(method: string, params?: Record<string, unknown>) {
      return new Promise((resolve, reject) => fake.calls.push({ method, params, resolve, reject }))
    }
    on(method: string, fn: (params: unknown[]) => void) {
      fake.handlers.set(method, fn)
    }
    onState(fn: (s: string) => void) {
      fake.onState = fn
    }
    connect() {}
  },
}))

const tick = () => vi.advanceTimersByTimeAsync(0)
const frame = () => vi.advanceTimersByTimeAsync(20)
function take(method: string) {
  const i = fake.calls.findIndex((c) => c.method === method)
  if (i < 0) throw new Error(`no pending ${method}; pending: ${fake.calls.map((c) => c.method).join(', ')}`)
  return fake.calls.splice(i, 1)[0]
}
async function answer(method: string, value: unknown) {
  take(method).resolve(value)
  await tick()
}
const READY_INFO = { klippy_state: 'ready', components: [], registered_directories: [], warnings: [] }
const SETTINGS = { status: { gcode: { commands: { M104: {} } }, configfile: { settings: { extruder: { max_temp: 280 } } } } }

async function load() {
  vi.resetModules()
  fake.calls.length = 0
  fake.handlers.clear()
  vi.stubGlobal('__APP_VERSION__', 'test')
  vi.stubGlobal('requestAnimationFrame', (fn: () => void) => setTimeout(fn, 0))
  const mod = await import('./printer')
  mod.startPrinterConnection()
  fake.onState?.('open')
  return mod
}
async function subscribe() {
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['idle_timeout', 'extruder'] })
  await answer('printer.objects.subscribe', { status: { idle_timeout: { state: 'Printing' }, extruder: { temperature: 22, target: 0 } } })
}
async function finishLoad() {
  await answer('printer.objects.query', SETTINGS)
  await answer('server.temperature_store', {})
}
beforeEach(() => vi.useFakeTimers())
afterEach(() => {
  vi.clearAllTimers()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('opens with safety settings without waiting for identification or temperature history', async () => {
  const { printer, onKlippyReady } = await load()
  const ready = vi.fn()
  onKlippyReady(ready)
  expect(printer.get().klippy).toBe('unknown')
  await subscribe()
  expect(printer.get().klippy).toBe('unknown')
  await answer('printer.objects.query', SETTINGS)
  expect(printer.get().klippy).toBe('ready')
  expect(printer.get().heaterSettings.extruder.max_temp).toBe(280)
  expect(printer.get().commands).toContain('M104')
  expect(ready).toHaveBeenCalledOnce()
  expect(fake.calls.map((c) => c.method)).toEqual(expect.arrayContaining(['server.connection.identify', 'server.temperature_store']))
  expect(fake.calls.some((c) => c.method === 'server.gcode_store')).toBe(false)
})

it('waits for the status snapshot even when configuration arrives first', async () => {
  const { printer } = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['idle_timeout'] })
  await answer('printer.objects.query', SETTINGS)
  expect(printer.get().klippy).toBe('unknown')
  await answer('printer.objects.subscribe', { status: { idle_timeout: { state: 'Ready' } } })
  expect(printer.get().klippy).toBe('ready')
})

it('keeps a status change that arrives while a Klipper restart is still loading', async () => {
  const { printer } = await load()
  await subscribe()
  fake.handlers.get('notify_status_update')?.([{ idle_timeout: { state: 'Ready' } }])
  await tick()
  await finishLoad()
  expect(printer.get().klippy).toBe('ready')
  expect(printer.get().status.idle_timeout?.state).toBe('Ready')
})

it('keeps the newest load when requests from before a restart finish last', async () => {
  const { printer } = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['idle_timeout'] })
  const oldStatus = take('printer.objects.subscribe')
  const oldSettings = take('printer.objects.query')
  fake.handlers.get('notify_klippy_ready')?.([])
  await subscribe()
  await finishLoad()
  oldStatus.resolve({ status: { idle_timeout: { state: 'Old' } } })
  oldSettings.resolve({ status: {} })
  await tick()
  expect(printer.get().status.idle_timeout?.state).toBe('Printing')
  expect(printer.get().heaterSettings.extruder.max_temp).toBe(280)
})

it('does not let bootstrap from before shutdown attach a stale status subscription', async () => {
  const { printer } = await load()
  const oldInfo = take('server.info')
  fake.handlers.get('notify_klippy_shutdown')?.([])
  const shutdownInfo = take('server.info')
  oldInfo.resolve(READY_INFO)
  await tick()
  expect(fake.calls.some((call) => call.method === 'printer.objects.list')).toBe(false)

  shutdownInfo.resolve({ ...READY_INFO, klippy_state: 'shutdown' })
  await tick()
  await answer('printer.info', { state_message: 'Klipper shutdown' })
  expect(printer.get().klippy).toBe('shutdown')
  expect(printer.get().klippyMessage).toBe('Klipper shutdown')
  expect(fake.calls.some((call) => call.method === 'printer.objects.subscribe')).toBe(false)
})

it.each(['closed', 'disconnected', 'shutdown'])('discards delayed optional state after %s', async (state) => {
  const { printer } = await load()
  await subscribe()
  await answer('printer.objects.query', SETTINGS)
  if (state === 'closed') fake.onState?.('closed')
  else fake.handlers.get(`notify_klippy_${state}`)?.([])
  await answer('server.temperature_store', { extruder: { temperatures: [999] } })
  expect(printer.get().klippy).toBe(state === 'closed' ? 'unknown' : state)
  expect(printer.get().temps.extruder.temperatures).toEqual([])
  expect(printer.get().console).toEqual([])
})

it('takes delayed temperature history in place of the live samples it already holds', async () => {
  const { printer, pushConsole } = await load()
  await subscribe()
  await answer('printer.objects.query', SETTINGS)
  pushConsole('live reply', 'response')
  await vi.advanceTimersByTimeAsync(3000)
  // Samples are applied with the next frame.
  await frame()
  expect(printer.get().temps.extruder.temperatures).toEqual([22, 22, 22])
  // Moonraker sampled the same three seconds; joining them would chart those seconds twice.
  await answer('server.temperature_store', { extruder: { temperatures: [20, 21, 22, 22, 22], targets: [0, 0, 0, 0, 0] } })
  expect(printer.get().temps.extruder).toEqual({ temperatures: [20, 21, 22, 22, 22], targets: [0, 0, 0, 0, 0] })
  await vi.advanceTimersByTimeAsync(1000)
  await frame()
  expect(printer.get().temps.extruder).toEqual({ temperatures: [20, 21, 22, 22, 22, 22], targets: [0, 0, 0, 0, 0, 0], end: 6 })
  expect(printer.get().console.map((l) => [l.text, l.origin])).toEqual([['live reply', 'live']])
})

it('projects canonical console history for Box diagnostics', async () => {
  const { printer, replaceConsoleHistory } = await load()
  replaceConsoleHistory([
    { message: 'G28', time: 1, type: 'command' },
    { message: '!! Box failed', time: 2, type: 'response' },
  ])
  expect(printer.get().console.map((line) => [line.text, line.kind, line.origin])).toEqual([
    ['G28', 'command', 'history'],
    ['!! Box failed', 'error', 'history'],
  ])
})

it.each(['error', 'shutdown', 'disconnected', 'startup'])('shows confirmed %s before the detail request finishes', async (state) => {
  const { printer } = await load()
  await answer('server.info', { ...READY_INFO, klippy_state: state })
  expect(printer.get().klippy).toBe(state)
  await answer('printer.info', { state_message: 'Klipper detail' })
  expect(printer.get().klippyMessage).toBe('Klipper detail')
})

it.each(['server.info', 'printer.objects.list', 'printer.objects.subscribe'])('retries a failed required %s without claiming readiness', async (method) => {
  const { printer } = await load()
  if (method !== 'server.info') await answer('server.info', READY_INFO)
  if (method !== 'server.info' && method !== 'printer.objects.list') await answer('printer.objects.list', { objects: [] })
  take(method).reject(new Error('request failed'))
  await tick()
  expect(printer.get().klippy).toBe('unknown')
  expect(printer.get().klippyMessage).toBe('request failed')
  await vi.advanceTimersByTimeAsync(2000)
  expect(fake.calls.some((c) => c.method === 'server.info')).toBe(true)
})

it('goes ready without Klipper settings that fail to load, and loads them in the background', async () => {
  const { printer } = await load()
  await subscribe()
  take('printer.objects.query').reject(new Error('timed out'))
  await tick()
  expect(printer.get().klippy).toBe('ready')
  expect(printer.get().heaterSettings).toEqual({})
  await vi.advanceTimersByTimeAsync(2000)
  take('printer.objects.query').reject(new Error('timed out'))
  await vi.advanceTimersByTimeAsync(2000)
  await answer('printer.objects.query', SETTINGS)
  expect(printer.get().klippy).toBe('ready')
  expect(printer.get().commands).toEqual(['M104'])
  expect(printer.get().heaterSettings).toEqual({ extruder: { max_temp: 280 } })
  expect(fake.calls.some((c) => c.method === 'server.info')).toBe(false)
})

it('stops loading Klipper settings for a Klipper session that has ended', async () => {
  const { printer } = await load()
  await subscribe()
  take('printer.objects.query').reject(new Error('timed out'))
  await tick()
  fake.onState?.('closed')
  await vi.advanceTimersByTimeAsync(5000)
  expect(fake.calls.some((c) => c.method === 'printer.objects.query')).toBe(false)
  expect(printer.get().settings).toEqual({})
})

it('does not retry or accept an initialization response after the socket closes', async () => {
  const { printer } = await load()
  fake.onState?.('closed')
  await answer('server.info', READY_INFO)
  await vi.advanceTimersByTimeAsync(3000)
  expect(printer.get().klippy).toBe('unknown')
  expect(fake.calls.map((c) => c.method)).toEqual(['server.connection.identify'])
})

it('schedules only one retry when the Klipper error detail request fails', async () => {
  const { printer } = await load()
  await answer('server.info', { ...READY_INFO, klippy_state: 'error' })
  take('printer.info').reject(new Error('detail unavailable'))
  await tick()
  await vi.advanceTimersByTimeAsync(2000)
  expect(printer.get().klippy).toBe('error')
  expect(fake.calls.filter((c) => c.method === 'server.info')).toHaveLength(1)
})

it("starts a new page from the state the last one saw, until Klipper's own arrives", async () => {
  const stored = new Map<string, string>()
  vi.stubGlobal('localStorage', { getItem: (k: string) => stored.get(k) ?? null, setItem: (k: string, v: string) => void stored.set(k, v) })
  await load()
  await subscribe()
  await finishLoad()
  // The next page: Klipper not heard from yet, so it shows what the last page saw.
  const { printer } = await load()
  expect(printer.get().klippy).toBe('unknown')
  expect(printer.get().status.idle_timeout?.state).toBe('Printing')
  expect(printer.get().commands).toContain('M104')
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['idle_timeout'] })
  await answer('printer.objects.subscribe', { status: { idle_timeout: { state: 'Ready' } } })
  expect(printer.get().status.idle_timeout?.state).toBe('Ready')
})

it('holds requests that can wait until Klipper is ready', async () => {
  const { afterKlipperAnswers } = await load()
  const waited = vi.fn()
  void afterKlipperAnswers()?.then(waited)
  await subscribe()
  expect(waited).not.toHaveBeenCalled()
  await answer('printer.objects.query', SETTINGS)
  expect(waited).toHaveBeenCalledOnce()
  expect(afterKlipperAnswers()).toBeNull()
})

it('takes file changes per root, back-to-back ones at most once a second (issue #489)', async () => {
  const { printer } = await load()
  const changed = fake.handlers.get('notify_filelist_changed')!
  const change = (root: string, source?: string) => changed([{ action: 'move_file', item: { root, path: 'a' }, ...(source ? { source_item: { root: source, path: 'b' } } : {}) }])
  // The first change after a quiet second is taken at once, and only for its root.
  change('config')
  expect(printer.get().fileRevs).toEqual({ config: 1 })
  for (let i = 0; i < 50; i++) change('gcodes')
  change('timelapse', 'gcodes')
  expect(printer.get().fileRevs).toEqual({ config: 1 })
  await vi.advanceTimersByTimeAsync(1000)
  expect(printer.get().fileRevs).toEqual({ config: 1, gcodes: 1, timelapse: 1 })
  await vi.advanceTimersByTimeAsync(5000)
  changed([{}])
  expect(printer.get().fileRevs.gcodes).toBe(2)
})

it("samples the motor drivers' temperatures, with a gap while a motor is off", async () => {
  const { printer } = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['tmc2240 stepper_x', 'tmc2209 extruder', 'extruder'] })
  const sub = take('printer.objects.subscribe')
  expect(sub.params).toEqual({ objects: { 'tmc2240 stepper_x': ['temperature'], extruder: null } })
  sub.resolve({ status: { 'tmc2240 stepper_x': { temperature: 58.3 }, extruder: { temperature: 220 } } })
  await tick()
  await answer('printer.objects.query', SETTINGS)
  const store = take('server.temperature_store')
  expect(store.params).toEqual({ include_monitors: true })
  store.resolve({ 'tmc2240 stepper_x': { temperatures: [null, 57.9] }, extruder: { temperatures: [219, 220] } })
  await tick()
  await vi.advanceTimersByTimeAsync(1000)
  await frame()
  fake.handlers.get('notify_status_update')?.([{ 'tmc2240 stepper_x': { temperature: null } }])
  await vi.advanceTimersByTimeAsync(1000)
  await frame()
  expect(printer.get().temps['tmc2240 stepper_x'].temperatures).toEqual([0, 57.9, 58.3, 0])
  expect(printer.get().temps.extruder.temperatures).toEqual([219, 220, 220, 220])
})

it("subscribes box_extras without its boxes list when the Box controller carries them, and in full without it", async () => {
  const { partlySubscribed } = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['multi_color_controller', 'box_extras', 'extruder'] })
  expect(fake.calls.find((c) => c.method === 'printer.objects.subscribe')?.params).toEqual({
    objects: { multi_color_controller: null, box_extras: ['box_button_state', 'b_endstop_state'], extruder: null },
  })
  expect(partlySubscribed('box_extras') && !partlySubscribed('multi_color_controller')).toBe(true)

  await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['box_extras'] })
  expect(fake.calls.find((c) => c.method === 'printer.objects.subscribe')?.params).toEqual({ objects: { box_extras: null } })
})

it("merges the Box controller's partial updates at every depth and keeps other objects' fields whole", async () => {
  const { printer } = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: ['multi_color_controller', 'box_extras'] })
  await answer('printer.objects.subscribe', {
    status: {
      multi_color_controller: { box: { b_endstop_state: 0, box0_aht20_temp: 25.7 }, extra: { filament_info: { filament_id: 'QFA00', min_temp: 190 } } },
      box_extras: { buffer: { photo0: true, photo1: false } },
    },
  })
  // As the Max 4 sends once a second: only the keys that changed.
  fake.handlers.get('notify_status_update')?.([{ multi_color_controller: { box: { box0_aht20_temp: 25.76 }, extra: { filament_info: { min_temp: 200 } } } }])
  fake.handlers.get('notify_status_update')?.([{ box_extras: { buffer: { photo0: false } } }])
  await tick()
  const mc = printer.get().status.multi_color_controller as Record<string, Record<string, unknown>>
  expect(mc.box).toEqual({ b_endstop_state: 0, box0_aht20_temp: 25.76 })
  expect(mc.extra.filament_info).toEqual({ filament_id: 'QFA00', min_temp: 200 })
  expect(printer.get().status.box_extras?.buffer).toEqual({ photo0: false })
})

// ---- hidden tabs ----

/** A page whose visibility the test sets; rAF never runs while it's hidden, as in a browser. */
function stubPage() {
  const page = { visibilityState: 'visible' as 'visible' | 'hidden', listeners: [] as (() => void)[] }
  vi.stubGlobal('document', {
    get visibilityState() {
      return page.visibilityState
    },
    addEventListener: (type: string, fn: () => void) => {
      if (type === 'visibilitychange') page.listeners.push(fn)
    },
  })
  const set = (v: 'visible' | 'hidden') => {
    page.visibilityState = v
    for (const fn of page.listeners) fn()
  }
  return { hide: () => set('hidden'), show: () => set('visible') }
}

const PRINTING_OBJECTS = ['webhooks', 'tmc2209 stepper_x', 'print_stats', 'virtual_sdcard', 'display_status', 'extruder', 'box_extras', 'vo_printer_warnings', 'mcu']
// Nothing on the page reads these from the subscription.
const UNREAD = ['webhooks', 'tmc2209 stepper_x']
const FULL = PRINTING_OBJECTS.filter((o) => !UNREAD.includes(o))
async function loadPrinting() {
  const page = stubPage()
  const mod = await load()
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: PRINTING_OBJECTS })
  await answer('printer.objects.subscribe', {
    status: { print_stats: { state: 'printing', filename: 'a.gcode' }, virtual_sdcard: { progress: 0.1 }, extruder: { temperature: 220, target: 220 }, mcu: { last_stats: { mcu_awake: 0.01 } } },
  })
  await finishLoad()
  fake.calls.length = 0
  return { ...mod, ...page }
}

it('keeps applying status in a hidden tab, where animation frames never run, so the title progress moves', async () => {
  const { printer, hide } = await loadPrinting()
  vi.stubGlobal('requestAnimationFrame', () => 0)
  hide()
  fake.handlers.get('notify_status_update')?.([{ virtual_sdcard: { progress: 0.4 } }])
  await vi.advanceTimersByTimeAsync(1000)
  expect(printer.get().status.virtual_sdcard?.progress).toBe(0.4)
})

it('subscribes to the slim set, twice, once the tab has been hidden for the delay, and stops sampling temperatures', async () => {
  const { printer, hide, HIDDEN_NARROW_MS } = await loadPrinting()
  hide()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS - 1000)
  expect(fake.calls.some((c) => c.method === 'printer.objects.subscribe')).toBe(false)
  await vi.advanceTimersByTimeAsync(1000)
  const slim = {
    print_stats: ['state', 'filename', 'message'],
    virtual_sdcard: ['progress'],
    display_status: ['progress'],
    vo_printer_warnings: null,
    box_extras: ['box_button_state'],
  }
  expect(take('printer.objects.subscribe').params).toEqual({ objects: slim })
  // The state explorer and Diagnostics query whatever the slim subscription doesn't carry whole.
  const { partlySubscribed } = await import('./printer')
  expect(['print_stats', 'extruder', 'mcu', 'box_extras'].every(partlySubscribed)).toBe(true)
  expect(partlySubscribed('vo_printer_warnings')).toBe(false)
  await answer('printer.objects.subscribe', { status: {} }).catch(() => {})
  // The first answer comes before the second is sent, for QIDI's Moonraker to narrow Klipper at once.
  fake.calls.length = 0
  const before = printer.get().temps.extruder.temperatures.length
  await vi.advanceTimersByTimeAsync(5000)
  expect(printer.get().temps.extruder.temperatures.length).toBe(before)
  expect(fake.calls.map((c) => c.method)).toEqual([])
  // The websocket stays open and Klipper stays ready: nothing reconnects.
  expect(printer.get().conn).toBe('open')
  expect(printer.get().klippy).toBe('ready')
})

it('sends the slim subscribe a second time after the first answer', async () => {
  const { hide, HIDDEN_NARROW_MS } = await loadPrinting()
  hide()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS)
  await answer('printer.objects.subscribe', { status: { print_stats: { state: 'printing' } } })
  const second = take('printer.objects.subscribe')
  expect(Object.keys(second.params!.objects as object)).toContain('print_stats')
  expect(Object.keys(second.params!.objects as object)).not.toContain('extruder')
})

it('subscribes in full at once when shown again, takes the whole answer, and reads the temperature store', async () => {
  const { printer, hide, show, HIDDEN_NARROW_MS } = await loadPrinting()
  hide()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS)
  await answer('printer.objects.subscribe', { status: {} })
  await answer('printer.objects.subscribe', { status: {} })
  // While slim, only the slim objects move.
  fake.handlers.get('notify_status_update')?.([{ virtual_sdcard: { progress: 0.7 } }])
  await vi.advanceTimersByTimeAsync(1000)
  expect(printer.get().status.virtual_sdcard?.progress).toBe(0.7)
  show()
  const full = take('printer.objects.subscribe')
  expect(Object.keys(full.params!.objects as object).sort()).toEqual([...FULL].sort())
  // The page keeps drawing what it has meanwhile, with Klipper ready.
  expect(printer.get().klippy).toBe('ready')
  full.resolve({ status: { print_stats: { state: 'printing', filename: 'a.gcode' }, virtual_sdcard: { progress: 0.7 }, extruder: { temperature: 180, target: 220 } } })
  await tick()
  expect(printer.get().status.extruder?.temperature).toBe(180)
  const { partlySubscribed } = await import('./printer')
  expect(['print_stats', 'extruder', 'mcu'].some(partlySubscribed)).toBe(false)
  await answer('server.temperature_store', { extruder: { temperatures: [220, 200, 180], targets: [220, 220, 220] } })
  expect(printer.get().temps.extruder.temperatures).toEqual([220, 200, 180])
  expect(fake.calls.map((c) => c.method)).toEqual([])
  // Sampling goes on from there.
  await vi.advanceTimersByTimeAsync(1000)
  await frame()
  expect(printer.get().temps.extruder.temperatures).toEqual([220, 200, 180, 180])
})

it('keeps the full subscription and needs no temperature store for a short hide', async () => {
  const { hide, show, HIDDEN_NARROW_MS } = await loadPrinting()
  hide()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS / 2)
  show()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS)
  expect(fake.calls.map((c) => c.method)).toEqual([])
})

it('reads the temperature store when shown after samples were missed', async () => {
  const { hide, show } = await loadPrinting()
  hide()
  // The computer slept: no timer ran for a minute.
  vi.setSystemTime(Date.now() + 60_000)
  show()
  expect(fake.calls.map((c) => c.method)).toEqual(['server.temperature_store'])
})

it('lists only the slim objects the printer has', async () => {
  const { hiddenSubscription } = await load()
  expect(hiddenSubscription(['extruder', 'idle_timeout', 'vo_box_runout_continue', 'gcode_macro _VO_START_SPOOL_CHOICE'])).toEqual({
    idle_timeout: ['state'],
    vo_box_runout_continue: null,
    'gcode_macro _VO_START_SPOOL_CHOICE': null,
  })
})

it("keeps the Box's blank spool tag questions in a hidden tab, and not its tag jobs", async () => {
  const { hiddenSubscription } = await load()
  expect(hiddenSubscription(['vo_box_rfid'])).toEqual({ vo_box_rfid: ['blank_tags'] })
})

it('narrows again after a Klipper restart while the tab stays hidden', async () => {
  const { hide, HIDDEN_NARROW_MS } = await loadPrinting()
  hide()
  await vi.advanceTimersByTimeAsync(HIDDEN_NARROW_MS)
  await answer('printer.objects.subscribe', { status: {} })
  await answer('printer.objects.subscribe', { status: {} })
  fake.handlers.get('notify_klippy_ready')?.([])
  await answer('server.info', READY_INFO)
  await answer('printer.objects.list', { objects: PRINTING_OBJECTS })
  expect(Object.keys(take('printer.objects.subscribe').params!.objects as object).sort()).toEqual([...FULL].sort())
})

it('checks a stopped Klipper every 10 s, and one that is starting every 2 s', async () => {
  await load()
  await answer('server.info', { ...READY_INFO, klippy_state: 'error' })
  await answer('printer.info', { state_message: 'MCU error' })
  await vi.advanceTimersByTimeAsync(9000)
  expect(fake.calls.some((c) => c.method === 'server.info')).toBe(false)
  await vi.advanceTimersByTimeAsync(1000)
  await answer('server.info', { ...READY_INFO, klippy_state: 'startup' })
  await answer('printer.info', { state_message: 'Starting' })
  await vi.advanceTimersByTimeAsync(2000)
  expect(fake.calls.some((c) => c.method === 'server.info')).toBe(true)
})

it('applies host statistics with the status batch', async () => {
  const { printer } = await loadPrinting()
  const sets = vi.fn()
  printer.subscribe(sets)
  fake.handlers.get('notify_status_update')?.([{ virtual_sdcard: { progress: 0.2 } }])
  fake.handlers.get('notify_proc_stat_update')?.([{ system_cpu_usage: { cpu: 12 }, moonraker_stats: { time: Date.now() / 1000, cpu_usage: 3 } }])
  await frame()
  expect(sets).toHaveBeenCalledOnce()
  expect(printer.get().host?.cpu).toBe(12)
  expect(printer.get().status.virtual_sdcard?.progress).toBe(0.2)
})
