import { MoonrakerClient, resolveMoonrakerOrigin, type ConnectionState } from '../moonraker/client'
import { createStore, useStore } from '../lib/store'
import { isRecord, record, strings } from '../lib/json'
import { readLocal, saveLocal } from '../lib/browser'
import { misreadGcodeNumber } from '../components/control/gcode'
import { t } from '../i18n'
import { START_SPOOL_CHOICE_OBJECT } from './start-spool-choice'
import { hasCommand } from './klipper-commands'

export type KlippyState = 'startup' | 'ready' | 'error' | 'shutdown' | 'disconnected' | 'unknown'
// Klipper object status: object name -> field -> value. Values are whatever Klipper reports, narrowed where read.
export type Status = Record<string, Record<string, unknown>>

export type ConsoleLine = { id: number; time: number; text: string; kind: 'command' | 'response' | 'error'; origin: 'live' | 'history' }

/** `end` counts every sample this page has had for the series, so the chart can tell samples apart as old ones drop off. */
export type TempSeries = { temperatures: number[]; targets?: number[]; powers?: number[]; end?: number }

export type HostStats = {
  cpuTemp: number | null
  cpu: number | null
  memory: { total: number; available: number; used: number } | null
  uptime: number | null
  moonrakerCpu: number | null
}

export type PrinterState = {
  conn: ConnectionState
  /** The connection has dropped or failed since it was last open, so a new attempt isn't a first load. */
  connLost: boolean
  /** The connection has been open on this page, so its screens hold what the printer reported. */
  wasOpen: boolean
  klippy: KlippyState
  klippyMessage: string
  objects: string[]
  status: Status
  temps: Record<string, TempSeries>
  console: ConsoleLine[]
  /** G-code commands Klipper knows, for feature detection. */
  commands: string[]
  /** Each command's help, from the same query, for the console. */
  commandHelp?: Record<string, string>
  /** configfile.settings for heaters, for target limits. */
  heaterSettings: Record<string, { min_temp?: number; max_temp?: number; target_max_temp?: number; target_min_temp?: number }>
  /** All of configfile.settings (lower-case section names), queried once per Klipper start. */
  settings: Record<string, Record<string, unknown>>
  /** Moonraker's server.info: loaded components and registered file roots. */
  server: { components: string[]; registered_directories: string[]; warnings: string[] } | null
  /** Moonraker's host statistics (machine.proc_stats / notify_proc_stat_update). */
  host: HostStats | null
  /** Per file root (gcodes, config, timelapse, ...), bumped when Moonraker reports a change in it; see fileChanged. */
  fileRevs: Record<string, number>
  /** Bumped when Moonraker reports a print-history change. */
  historyRev: number
}

export const client = new MoonrakerClient(resolveMoonrakerOrigin())

/**
 * Where Valve Oil's services beside Moonraker are asked (/vo-status, /vo-addons, /vo-filaments): Valve Oil UI talks only
 * to the web server that served it. In development the dev server proxies them to the printer or the fake
 * (vite.config.ts), so the page's own origin is used there too.
 */
export const serviceOrigin = () => (import.meta.env.DEV ? location.origin : client.httpBase)

// ---- the last state this browser saw, to start from: a page shows the printer as it last was while Klipper's live
// state is read again (about a second and a half on a Max 4), as it does while Klipper restarts. Screens draw at
// once and keep their shape, and what needs Klipper waits for it to be ready. ----

type Snapshot = Pick<PrinterState, 'objects' | 'status' | 'commands'>
const SNAPSHOT_KEY = `vo-printer-snapshot:${client.httpBase}`

function loadSnapshot(): Snapshot | null {
  try {
    const v: unknown = JSON.parse(readLocal(SNAPSHOT_KEY) ?? 'null')
    if (!isRecord(v) || !Array.isArray(v.objects) || !Array.isArray(v.commands) || !isRecord(v.status)) return null
    const status: Status = {}
    for (const [name, fields] of Object.entries(v.status)) if (isRecord(fields)) status[name] = fields
    return { objects: strings(v.objects), status, commands: strings(v.commands) }
  } catch {
    return null
  }
}

function saveSnapshot() {
  const s = printer.get()
  if (s.klippy !== 'ready' || !s.objects.length) return
  saveLocal(SNAPSHOT_KEY, JSON.stringify({ objects: s.objects, status: s.status, commands: s.commands } satisfies Snapshot))
}

export const printer = createStore<PrinterState>({
  conn: 'closed',
  connLost: false,
  wasOpen: false,
  klippy: 'unknown',
  klippyMessage: '',
  objects: [],
  status: {},
  temps: {},
  console: [],
  commands: [],
  commandHelp: {},
  heaterSettings: {},
  settings: {},
  server: null,
  host: null,
  fileRevs: {},
  historyRev: 0,
  ...loadSnapshot(),
})

export function usePrinter<S>(selector: (s: PrinterState) => S): S {
  return useStore(printer, selector)
}

export const useConnected = () => usePrinter((s) => s.conn === 'open')
export const useKlippyReady = () => usePrinter((s) => s.klippy === 'ready')

/** The revision of one file root's contents, which moves when Moonraker reports a change in that root. */
export const useFilesRev = (root = 'gcodes') => usePrinter((s) => s.fileRevs[root] ?? 0)

/** Whether Klipper knows a G-code command. */
export const useHasCommand = (name: string) => usePrinter((s) => hasCommand(s.commands, name))

/** Status of one Klipper object, or an empty object when it doesn't exist. */
export function useObject(name: string) {
  return usePrinter((s) => s.status[name] ?? EMPTY)
}
const EMPTY = Object.freeze({}) as Record<string, never>

// Objects subscribed in full. Prefix entries end with a space and match every object of that type. Each one costs
// Klipper a status call every pass and Moonraker an encode per tab, so objects nothing here reads (webhooks,
// pause_resume, probe, the TMC drivers without a thermometer, closed_loop, box_heater_fan, smart_output_pin) aren't
// subscribed; the state explorer and diagnostics charts query what isn't.
const SUBSCRIBE = [
  'print_stats',
  'virtual_sdcard',
  'display_status',
  'idle_timeout',
  'toolhead',
  'gcode_move',
  'extruder',
  'heater_bed',
  'fan',
  'exclude_object',
  'motion_report',
  'save_variables',
  'heater_generic ',
  'temperature_sensor ',
  'temperature_fan ',
  'heater_fan ',
  'controller_fan ',
  'fan_generic ',
  'output_pin ',
  'filament_switch_sensor ',
  'filament_motion_sensor ',
  'box_extras',
  'multi_color_controller',
  'box_stepper ',
  'aht20_f ',
  'vo_',
  'mcu',
  'mcu ',
  'configfile',
  'bed_mesh',
  'heaters',
  'system_stats',
  'stepper_enable',
  'query_endstops',
  'z_tilt',
  'quad_gantry_level',
  'screws_tilt_adjust',
  'manual_probe',
  'bed_screws',
  'firmware_retraction',
  'input_shaper',
  'neopixel ',
  'led ',
  'dotstar ',
  'pwm_cycle_time ',
  'gcode_macro VO_LIGHT_EFFECT',
  // Valve Oil's print start asking to print from the external spool.
  START_SPOOL_CHOICE_OBJECT,
]
const extraMatchers: ((name: string) => boolean)[] = []
/** The motor drivers that measure their own temperature: X and Y on the Plus 5, Q2, and Q2C. It's null while the motor is off. */
export const isDriverTemp = (name: string) => name.startsWith('tmc2240 ')
// Objects subscribed to only some fields: configfile's settings are large and queried once instead.
const FIELDS: Record<string, string[]> = { configfile: ['save_config_pending', 'save_config_pending_items', 'warnings'] }
// box_extras' boxes list is resent whole whenever a Box's humidity or temperature moves. multi_color_controller.box
// carries the same values and sends only the keys that change, so with it box_extras gives only what isn't there.
const BOX_EXTRAS_FIELDS = ['box_button_state', 'b_endstop_state']
let partial = new Set<string>()

/** Whether this page subscribes to only some of an object's fields, so its status here lacks the others. */
export const partlySubscribed = (name: string) => partial.has(name)

/** Lets feature modules subscribe to more objects (for example the QIDI Box). */
export function registerObjects(match: (name: string) => boolean) {
  extraMatchers.push(match)
}

function wanted(name: string) {
  for (const p of SUBSCRIBE) {
    if (p.endsWith(' ') || p.endsWith('_') ? name.startsWith(p) : name === p) return true
  }
  return extraMatchers.some((m) => m(name))
}

const TEMP_TYPES = ['extruder', 'heater_bed', 'heater_generic ', 'temperature_sensor ', 'temperature_fan ', 'tmc2240 ']
export function isTempObject(name: string) {
  return TEMP_TYPES.some((t) => name === t || (t.endsWith(' ') && name.startsWith(t)))
}

// ---- batching: status, host statistics and the temperature sample are applied together, at most once per animation
// frame, so every selector runs once for them. Browsers don't run animation frames in a hidden tab, so there a timer
// applies them instead: the tab title's print progress and the notices a hidden tab raises stay current. ----
const HIDDEN_FLUSH_MS = 1000
let queued: Status | null = null
let hostQueued: ProcStat | null = null
let sampleDue = false
let frame: number | null = null
let frameTimer: ReturnType<typeof setTimeout> | null = null

const pageHidden = () => typeof document !== 'undefined' && document.visibilityState === 'hidden'

function scheduleFlush() {
  if (frameTimer) return
  if (!pageHidden() && typeof requestAnimationFrame === 'function') frame = requestAnimationFrame(flush)
  // Also when shown: the tab can be hidden before the frame comes.
  frameTimer = setTimeout(flush, HIDDEN_FLUSH_MS)
}

// Klipper's process CPU time with Klipper's clock when it was read, from the newest status carrying it. The Klipper
// load chart takes its rate over Klipper's clock: a page that's hidden or frozen gets its updates late or all at once,
// so the browser's clock between two samples says nothing about the CPU time between them.
let klipperCpu: { cputime: number; eventtime: number } | null = null
export const klipperCpuTime = () => klipperCpu
function noteCpu(status: Status | undefined, eventtime: unknown) {
  const cputime = status?.system_stats?.cputime
  if (typeof cputime === 'number' && typeof eventtime === 'number') klipperCpu = { cputime, eventtime }
}

function queueStatus(update: Status) {
  if (!queued) queued = {}
  for (const [obj, fields] of Object.entries(update)) queued[obj] = mergeFields(obj, queued[obj], fields)
  scheduleFlush()
}

function flush() {
  if (frame != null && typeof cancelAnimationFrame === 'function') cancelAnimationFrame(frame)
  if (frameTimer) clearTimeout(frameTimer)
  frame = null
  frameTimer = null
  const q = queued
  const host = hostQueued
  const sample = sampleDue
  queued = null
  hostQueued = null
  sampleDue = false
  if (!q && !host && !sample) return
  printer.set((s) => {
    let next = s
    if (q) {
      const status = { ...s.status }
      for (const [obj, fields] of Object.entries(q)) status[obj] = mergeFields(obj, status[obj], fields)
      next = { ...next, status }
    }
    if (host) next = { ...next, host: hostStats(host, next.host, false) }
    if (sample) {
      const temps = sampleTemps(next)
      if (temps) next = { ...next, temps }
    }
    return next
  })
}

// QIDI's Klipper sends only what changed inside multi_color_controller's objects, at any depth
// (DEEP_COMPARISON_MODULES in its webhooks.py), so they merge all the way down, as extra.filament_info needs.
// Every other object's fields arrive whole.
const DEEP_MERGE = new Set(['multi_color_controller'])
function mergeChanges(prev: Record<string, unknown>, next: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...prev }
  for (const [k, v] of Object.entries(next)) {
    const old = out[k]
    out[k] = isRecord(v) && isRecord(old) ? mergeChanges(old, v) : v
  }
  return out
}
function mergeFields(obj: string, prev: Record<string, unknown> | undefined, next: Record<string, unknown>) {
  if (!DEEP_MERGE.has(obj) || !prev) return { ...prev, ...next }
  return mergeChanges(prev, next)
}

// ---- temperature history: Moonraker keeps 20 min at 1 s; we append once a second ----
export const TEMP_POINTS = 1200
// A sample later than this after the last means samples were missed (the computer slept, or the browser held the
// page's timers back), and Moonraker's store is read again so the chart doesn't draw the gap as a flat line.
const TEMP_GAP_MS = 2500
let lastSampleAt = 0
// Samples weren't taken (the tab was hidden with the slim subscription), so the next look reads Moonraker's store.
let tempsMissed = false

/** The series with one more value, keeping the last TEMP_POINTS, copied once. */
function appended(series: number[], value: number) {
  const out = series.length >= TEMP_POINTS ? series.slice(series.length - TEMP_POINTS + 1) : series.slice()
  out.push(value)
  return out
}

function sampleTemps(s: PrinterState): Record<string, TempSeries> | null {
  if (s.klippy !== 'ready') return null
  lastSampleAt = Date.now()
  const temps: Record<string, TempSeries> = {}
  let changed = false
  for (const [name, series] of Object.entries(s.temps)) {
    const st = s.status[name]
    // A driver whose motor is off has no reading, which is a gap in its line, as 0 is to the charts.
    const temperature = isDriverTemp(name) ? (st?.temperature ?? 0) : st?.temperature
    if (!st || typeof temperature !== 'number') {
      temps[name] = series
      continue
    }
    changed = true
    temps[name] = {
      temperatures: appended(series.temperatures, temperature),
      targets: series.targets && typeof st.target === 'number' ? appended(series.targets, st.target) : series.targets,
      powers: series.powers && typeof st.power === 'number' ? appended(series.powers, st.power) : series.powers,
      end: (series.end ?? series.temperatures.length) + 1,
    }
  }
  return changed ? temps : null
}

setInterval(() => {
  if (printer.get().klippy !== 'ready') return
  // The slim subscription doesn't carry temperatures.
  if (narrowed) {
    tempsMissed = true
    return
  }
  sampleDue = true
  scheduleFlush()
}, 1000)

/** Reads Moonraker's temperature store in place of the series this page holds, unless `stale` says it's too late. */
function loadTempStore(stale: () => boolean) {
  void client
    .call<Record<string, TempSeries>>('server.temperature_store', { include_monitors: true })
    .then((store) => {
      if (stale()) return
      tempsMissed = false
      lastSampleAt = Date.now()
      // Moonraker's store already holds every sample taken since ready, so it replaces the live series rather than
      // being joined to them.
      printer.set((s) => {
        const temps = { ...s.temps }
        for (const [name, history] of Object.entries(store)) if (isTempObject(name)) temps[name] = isDriverTemp(name) ? { ...history, temperatures: history.temperatures.map((v) => v ?? 0) } : history
        return { ...s, temps }
      })
    })
    .catch(() => {})
}

// ---- console ----
let lineId = 0
const CONSOLE_MAX = 300
// Klipper's replies come one message each; they're added together a frame's time later, so a burst updates the
// screens once rather than once a line.
let consoleQueue: ConsoleLine[] = []
let consoleTimer: ReturnType<typeof setTimeout> | undefined
function flushConsole() {
  clearTimeout(consoleTimer)
  consoleTimer = undefined
  const lines = consoleQueue
  if (!lines.length) return
  consoleQueue = []
  printer.set((s) => ({ ...s, console: [...s.console, ...lines].slice(-CONSOLE_MAX) }))
}
/** Records a console line now, after any queued replies. */
export function pushConsole(text: string, kind: ConsoleLine['kind']) {
  consoleQueue.push({ id: ++lineId, time: Date.now(), text, kind, origin: 'live' })
  flushConsole()
}
/** Records a reply from Klipper with the others that arrive within the same frame. */
export function queueConsole(text: string, kind: ConsoleLine['kind']) {
  consoleQueue.push({ id: ++lineId, time: Date.now(), text, kind, origin: 'live' })
  consoleTimer ??= setTimeout(flushConsole, 16)
}

/** Replaces the bounded diagnostic projection from the canonical console store. */
export function replaceConsoleHistory(entries: readonly { message: string; time: number; type: 'command' | 'response' }[]) {
  // Queued replies are in the history already.
  clearTimeout(consoleTimer)
  consoleTimer = undefined
  consoleQueue = []
  const console = entries.slice(-CONSOLE_MAX).map((entry) => ({
    id: ++lineId,
    time: entry.time * 1000,
    text: entry.message,
    kind: entry.type === 'command' ? ('command' as const) : entry.message.startsWith('!!') ? ('error' as const) : ('response' as const),
    origin: 'history' as const,
  }))
  printer.set((state) => ({ ...state, console }))
}

/**
 * Runs G-code and records it, and any error, in the console. A command with a number Klipper would misread, such as
 * `G1 X1e-7` (X1 and an extruder move), is refused instead of sent; `typed` sends what the operator typed, in the
 * console or a macro's parameters, as they typed it.
 */
export async function runGcode(script: string, { typed = false }: { typed?: boolean } = {}) {
  pushConsole(script, 'command')
  try {
    const misread = typed ? null : misreadGcodeNumber(script)
    if (misread) throw new Error(t('app.moonraker.misread', { command: misread }))
    return await client.gcode(script)
  } catch (e) {
    pushConsole(e instanceof Error ? e.message : String(e), 'error')
    throw e
  }
}

// ---- lifecycle ----
// While Klipper starts, or Moonraker has lost it, its state is asked for every 2 s, so the page follows the start and
// comes back quickly. Klipper leaves error and shutdown only through a restart, which Moonraker announces, so those are
// checked less often.
const KLIPPY_POLL_MS = 2000
const KLIPPY_STOPPED_POLL_MS = 10_000
let klippyPoll: ReturnType<typeof setTimeout> | null = null
// A Klipper restart can start a second load while one is still waiting on Moonraker; only the newest may store
// what it read.
let klippyLoad = 0

async function initKlippy() {
  if (klippyPoll) clearTimeout(klippyPoll)
  if (printer.get().conn !== 'open') return
  const load = ++klippyLoad
  const stale = () => load !== klippyLoad
  if (printer.get().klippy === 'ready') printer.set((s) => ({ ...s, klippy: 'unknown', klippyMessage: '' }))
  try {
    const info = await client.call<{ klippy_state: KlippyState; components?: string[]; registered_directories?: string[]; warnings?: string[] }>('server.info')
    if (stale()) return
    printer.set((s) => ({ ...s, server: { components: info.components ?? [], registered_directories: info.registered_directories ?? [], warnings: info.warnings ?? [] } }))
    if (info.klippy_state !== 'ready') {
      // Show a confirmed failure immediately, even if its detailed message is slow to arrive.
      printer.set((s) => ({ ...s, klippy: info.klippy_state }))
      markAnswered()
      klippyPoll = setTimeout(initKlippy, info.klippy_state === 'error' || info.klippy_state === 'shutdown' ? KLIPPY_STOPPED_POLL_MS : KLIPPY_POLL_MS)
      const pi = await client.call<{ state_message: string }>('printer.info')
      if (!stale()) printer.set((s) => ({ ...s, klippyMessage: pi.state_message }))
      return
    }
    printer.set((s) => ({ ...s, klippy: 'unknown', klippyMessage: '' }))
    const { objects } = await client.call<{ objects: string[] }>('printer.objects.list')
    if (stale()) return
    const sub: Record<string, string[] | null> = {}
    for (const o of objects) if (FIELDS[o]) sub[o] = FIELDS[o]
    else if (o === 'box_extras' && objects.includes('multi_color_controller')) sub[o] = BOX_EXTRAS_FIELDS
    else if (isDriverTemp(o)) sub[o] = ['temperature']
    else if (wanted(o)) sub[o] = null
    partial = new Set(Object.keys(sub).filter((o) => sub[o] != null))
    fullSubscription = sub
    narrowed = false
    ++subscriptionLoad
    // Status and Klipper's settings are independent reads; neither history nor client identification gates readiness.
    // The settings (heater limits, known commands) don't gate it either: Klipper enforces its own limits, and a query
    // that keeps failing would otherwise hold every screen at Loading. They load in the background until they arrive.
    const [, q] = await Promise.all([
      client.call<{ status: Status; eventtime?: number }>('printer.objects.subscribe', { objects: sub }).then((res) => {
        if (stale()) return
        noteCpu(res.status, res.eventtime)
        // Apply the snapshot immediately so later notifications cannot be overwritten by it.
        queued = null
        printer.set((s) => ({ ...s, objects, status: res.status }))
      }),
      querySettings().catch(() => null),
    ])
    if (stale()) return
    const temps = Object.fromEntries(
      objects.filter(isTempObject).map((o) => {
        const st = printer.get().status[o]
        return [o, { temperatures: [], ...(typeof st?.target === 'number' ? { targets: [] } : {}), ...(typeof st?.power === 'number' ? { powers: [] } : {}) }]
      }),
    )
    printer.set((s) => ({ ...s, klippy: 'ready', klippyMessage: '', temps, ...(q ? settingsFrom(q) : { commands: [], commandHelp: {}, heaterSettings: {}, settings: {} }) }))
    if (!q) retrySettings(stale)
    saveSnapshot()
    markAnswered()
    // Klipper restarted while the tab was hidden past the delay: back to the slim subscription.
    if (pageHidden() && hiddenSince != null && Date.now() - hiddenSince >= HIDDEN_NARROW_MS) void narrow()

    loadTempStore(stale)
    void client.call<ProcStat>('machine.proc_stats').then((p) => {
      if (!stale()) printer.set((s) => ({ ...s, host: hostStats(p, s.host, true) }))
    }).catch(() => {})
    for (const fn of readyHandlers) fn()
  } catch (error) {
    if (stale()) return
    ++klippyLoad
    if (klippyPoll) clearTimeout(klippyPoll)
    printer.set((s) => ({ ...s, klippyMessage: error instanceof Error ? error.message : String(error) }))
    markAnswered()
    klippyPoll = setTimeout(initKlippy, KLIPPY_POLL_MS)
  }
}

// Large, rarely-changing fields are queried once per Klipper start rather than subscribed.
const querySettings = () => client.call<{ status: Status }>('printer.objects.query', { objects: { gcode: ['commands'], configfile: ['settings'] } })

function settingsFrom(q: { status: Status }): Pick<PrinterState, 'commands' | 'commandHelp' | 'heaterSettings' | 'settings'> {
  const settings: PrinterState['settings'] = {}
  for (const [k, v] of Object.entries(record(q.status.configfile?.settings))) if (isRecord(v)) settings[k] = v
  const known = record(q.status.gcode?.commands)
  const commands = Object.keys(known).map((c) => c.toUpperCase())
  const commandHelp: Record<string, string> = {}
  for (const [c, v] of Object.entries(known)) {
    const help = record(v).help
    if (typeof help === 'string') commandHelp[c.toUpperCase()] = help
  }
  const heaterSettings: PrinterState['heaterSettings'] = {}
  for (const [k, v] of Object.entries(settings)) if (k === 'extruder' || k === 'heater_bed' || k.startsWith('heater_generic ')) heaterSettings[k] = v as PrinterState['heaterSettings'][string]
  return { commands, commandHelp, heaterSettings, settings }
}

/** Retries Klipper's settings every 2 s until they arrive or this Klipper session ends. */
function retrySettings(stale: () => boolean) {
  setTimeout(() => {
    if (stale()) return
    querySettings().then(
      (q) => {
        if (stale()) return
        printer.set((s) => ({ ...s, ...settingsFrom(q) }))
        saveSnapshot()
      },
      () => retrySettings(stale),
    )
  }, 2000)
}

type ProcStat = Record<string, unknown>
// The printer's clock minus this browser's, in seconds. Moonraker stamps its stored console lines with the printer's
// time; its live host statistics carry that time as they're sent, which measures the difference.
let hostClockOffsetSeconds = 0
export const hostClockOffset = () => hostClockOffsetSeconds
/** The printer's clock now, in epoch seconds, as Klipper's and Valve Oil's end times count. */
export const printerNow = () => Date.now() / 1000 + hostClockOffsetSeconds

function hostStats(p: ProcStat, prev: HostStats | null, initial: boolean): HostStats {
  const stats = p.moonraker_stats
  const mr = record(initial ? (Array.isArray(stats) ? stats[stats.length - 1] : undefined) : stats)
  const cpu = record(p.system_cpu_usage).cpu
  return {
    cpuTemp: typeof p.cpu_temp === 'number' ? p.cpu_temp : (prev?.cpuTemp ?? null),
    cpu: typeof cpu === 'number' ? cpu : (prev?.cpu ?? null),
    memory: hostMemory(p.system_memory) ?? prev?.memory ?? null,
    uptime: typeof p.system_uptime === 'number' ? p.system_uptime : prev?.uptime != null ? prev.uptime + 1 : null,
    moonrakerCpu: typeof mr.cpu_usage === 'number' ? mr.cpu_usage : (prev?.moonrakerCpu ?? null),
  }
}

/** Moonraker's system_memory, in KiB, when it has all three figures. */
function hostMemory(value: unknown): HostStats['memory'] {
  const m = record(value)
  return typeof m.total === 'number' && typeof m.available === 'number' && typeof m.used === 'number' ? { total: m.total, available: m.available, used: m.used } : null
}

/** Moonraker's live host statistics, sent once a second, applied with the next status batch. */
function liveHost(p: ProcStat) {
  // A stored sample can be a second old; only a live one is sent when it's taken.
  const time = record(p.moonraker_stats).time
  if (typeof time === 'number') hostClockOffsetSeconds = time - Date.now() / 1000
  // A sample still waiting is replaced: missing fields fall back to the last applied ones, as they always did.
  hostQueued = p
  scheduleFlush()
}

// Klipper has answered on this connection: it's ready, with its state and settings, or has said why it isn't.
// Requests that can wait, such as the console's history and Home's files and print history, wait for it, so they
// don't queue at Moonraker ahead of what the screens and their buttons need.
let answered = false
let answerWaiters: (() => void)[] = []
function markAnswered() {
  answered = true
  for (const wake of answerWaiters.splice(0)) wake()
}

/** Null once Klipper has answered on this connection; until then, a promise of its answer or of `maxMs` passing. */
export function afterKlipperAnswers(maxMs = 3000): Promise<void> | null {
  if (answered) return null
  return new Promise((resolve) => {
    const wake = () => {
      clearTimeout(timer)
      const i = answerWaiters.indexOf(wake)
      if (i >= 0) answerWaiters.splice(i, 1)
      resolve()
    }
    const timer = setTimeout(wake, maxMs)
    answerWaiters.push(wake)
  })
}

const readyHandlers = new Set<() => void>()
/** Runs after each Klipper (re)connect once status is loaded. */
export function onKlippyReady(fn: () => void) {
  readyHandlers.add(fn)
  return () => readyHandlers.delete(fn)
}

// ---- file changes ----
// Every list and folder on screen is read again when its root changes, and Moonraker reads a whole root for a list,
// which takes seconds with a large library or a USB drive in gcodes. A change in config (a saved variable, a bed soak
// run) no longer re-reads gcodes, and changes that come back to back are taken together, at most once a second, so
// Valve Oil UI doesn't keep Moonraker reading (issue #489). The first change after a quiet second is taken at once.
const FILE_CHANGES_EVERY_MS = 1000
let changedRoots = new Set<string>()
let fileChangeTimer: ReturnType<typeof setTimeout> | null = null
let fileChangesTaken = 0

function fileChanged(params: unknown[]) {
  const change = params[0] as { item?: { root?: unknown }; source_item?: { root?: unknown } } | undefined
  for (const item of [change?.item, change?.source_item]) if (typeof item?.root === 'string') changedRoots.add(item.root)
  // A change that doesn't say where is taken as one in gcodes, as every change was before.
  if (!changedRoots.size) changedRoots.add('gcodes')
  if (fileChangeTimer) return
  const wait = fileChangesTaken + FILE_CHANGES_EVERY_MS - Date.now()
  if (wait <= 0) takeFileChanges()
  else fileChangeTimer = setTimeout(takeFileChanges, wait)
}

function takeFileChanges() {
  fileChangeTimer = null
  fileChangesTaken = Date.now()
  const roots = changedRoots
  changedRoots = new Set()
  printer.set((s) => {
    const fileRevs = { ...s.fileRevs }
    for (const root of roots) fileRevs[root] = (fileRevs[root] ?? 0) + 1
    return { ...s, fileRevs }
  })
}

// ---- hidden tabs: after HIDDEN_NARROW_MS hidden, the Klipper subscription shrinks to what a hidden tab still shows or
// reacts to: the tab title's print state and progress, the update banner and printer warnings, the pause, runout, Box
// failure and probe offset notices, and the Box's blank spool tag questions. The websocket stays open, so console lines
// and Moonraker's notifications keep coming. Shown again, the page subscribes to everything at once and takes the whole
// answer, and reads Moonraker's temperature store for the time it didn't sample. ----
export const HIDDEN_NARROW_MS = 60_000
/** Objects (with the fields, or null for all) a hidden tab keeps, of those the printer has. */
export const HIDDEN_SUBSCRIPTION: Record<string, string[] | null> = {
  print_stats: ['state', 'filename', 'message'],
  virtual_sdcard: ['progress'],
  display_status: ['progress'],
  idle_timeout: ['state'],
  vo_printer_warnings: null,
  vo_probe_offset_notice: null,
  vo_load_alert: null,
  vo_pause_timeout: null,
  vo_box_runout_continue: null,
  vo_box_rfid: ['blank_tags'],
  [START_SPOOL_CHOICE_OBJECT]: null,
  multi_color_controller: ['task', 'box_warning_info', 'box'],
  box_extras: ['box_button_state'],
}
// The full subscription of the current Klipper session, as initKlippy built it.
let fullSubscription: Record<string, string[] | null> = {}
// This connection's subscription is the hidden one.
let narrowed = false
// Each subscribe bumps it, so an answer to an older one is let go.
let subscriptionLoad = 0
let hiddenSince: number | null = null
let narrowTimer: ReturnType<typeof setTimeout> | null = null

export function hiddenSubscription(objects: readonly string[]) {
  const sub: Record<string, string[] | null> = {}
  for (const o of objects) if (o in HIDDEN_SUBSCRIPTION) sub[o] = HIDDEN_SUBSCRIPTION[o]
  return sub
}

async function narrow() {
  narrowTimer = null
  const s = printer.get()
  if (!pageHidden() || narrowed || s.conn !== 'open' || s.klippy !== 'ready') return
  narrowed = true
  const load = ++subscriptionLoad
  const objects = hiddenSubscription(s.objects)
  // Every other object's status here is now what it was when the tab went slim.
  partial = new Set([...Object.keys(fullSubscription), ...Object.keys(objects)].filter((o) => objects[o] !== null))
  try {
    // QIDI's Moonraker sends Klipper the union of every connection's subscription with this connection's old one in it,
    // so Klipper narrows only on the next subscribe; the second one makes it narrow now.
    for (let i = 0; i < 2; i++) {
      const res = await client.call<{ status: Status; eventtime?: number }>('printer.objects.subscribe', { objects })
      if (load !== subscriptionLoad) return
      noteCpu(res.status, res.eventtime)
      queueStatus(res.status)
    }
  } catch {
    // A lost connection subscribes again in full when it's back; an open one stays as it is until the tab is shown.
  }
}

async function widen() {
  narrowed = false
  partial = new Set(Object.keys(fullSubscription).filter((o) => fullSubscription[o] != null))
  const load = ++subscriptionLoad
  const klippy = klippyLoad
  try {
    const res = await client.call<{ status: Status; eventtime?: number }>('printer.objects.subscribe', { objects: fullSubscription })
    if (load !== subscriptionLoad || klippy !== klippyLoad) return
    noteCpu(res.status, res.eventtime)
    // As initKlippy does: the answer is newer than any update still waiting.
    queued = null
    printer.set((s) => ({ ...s, status: res.status }))
    loadTempStore(() => klippy !== klippyLoad)
  } catch {
    // Read Klipper again from the start, which retries until it answers.
    if (load === subscriptionLoad && klippy === klippyLoad && printer.get().conn === 'open') void initKlippy()
  }
}

function onVisibility() {
  if (pageHidden()) {
    hiddenSince ??= Date.now()
    if (!narrowTimer && !narrowed) narrowTimer = setTimeout(() => void narrow(), HIDDEN_NARROW_MS)
    return
  }
  hiddenSince = null
  if (narrowTimer) clearTimeout(narrowTimer)
  narrowTimer = null
  // Shown: what's waiting draws now, not at the hidden tab's timer.
  if (queued || hostQueued || sampleDue) scheduleFlush()
  const s = printer.get()
  if (s.conn !== 'open') return
  if (narrowed) void widen()
  else if (s.klippy === 'ready' && (tempsMissed || (lastSampleAt > 0 && Date.now() - lastSampleAt > TEMP_GAP_MS))) {
    const klippy = klippyLoad
    loadTempStore(() => klippy !== klippyLoad)
  }
}

let started = false
export function startPrinterConnection() {
  if (started) return
  started = true
  client.onState((conn) => {
    ++klippyLoad
    if (klippyPoll) clearTimeout(klippyPoll)
    queued = null
    // A new connection starts with no subscription; initKlippy subscribes it in full.
    narrowed = false
    ++subscriptionLoad
    answered = false
    printer.set((s) => ({ ...s, conn, connLost: conn === 'open' ? false : conn === 'closed' ? true : s.connLost, wasOpen: s.wasOpen || conn === 'open', klippy: 'unknown', klippyMessage: '' }))
    if (conn === 'open') {
      client
        .call('server.connection.identify', { client_name: 'Valve Oil UI', version: __APP_VERSION__, type: 'web', url: 'https://github.com/thelegendtubaguy/Valve-Oil' })
        .catch(() => {})
      void initKlippy()
    }
  })
  client.on('notify_status_update', (p) => {
    noteCpu(p[0] as Status, p[1])
    queueStatus(p[0] as Status)
  })
  // The newest state for the next page, as this one closes or reloads.
  if (typeof window !== 'undefined') window.addEventListener('pagehide', saveSnapshot)
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', onVisibility)
    onVisibility()
  }
  client.on('notify_klippy_ready', () => initKlippy())
  client.on('notify_klippy_shutdown', () => {
    printer.set((s) => ({ ...s, klippy: 'shutdown', klippyMessage: '' }))
    void initKlippy()
  })
  client.on('notify_klippy_disconnected', () => {
    ++klippyLoad
    if (klippyPoll) clearTimeout(klippyPoll)
    queued = null
    printer.set((s) => ({ ...s, klippy: 'disconnected', klippyMessage: '' }))
    klippyPoll = setTimeout(initKlippy, 2000)
  })
  client.on('notify_proc_stat_update', (p) => liveHost(p[0] as ProcStat))
  client.on('notify_filelist_changed', fileChanged)
  client.on('notify_history_changed', () => printer.set((s) => ({ ...s, historyRev: s.historyRev + 1 })))
  client.connect()
}
