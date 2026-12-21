// Valve Oil's update status, from the status service beside Moonraker (src/qidi/vo-status.ts). The polling and
// request handling follow the Fluidd fork's VoValveOilSettings.vue, kept outside React here so the app shell can
// keep saying an update is running while Moonraker and Klipper are down for it.
//
// The service is asked once when the page opens and whenever Moonraker or Klipper goes away, then polled while the
// Updates screen is open (every 10 s), while Settings → Touchscreen is open (every 30 s, and when a print starts or
// ends, which is what most often allows or blocks Try again), or while an update is running (every 2 s).
// Settings' Valve Oil row and About read it once when they open.
//
// While an update runs, a service that doesn't answer is taken to be restarting for it. Klipper's vo_printer_warnings
// reads the same run record as the service and says while a run is going, so once Klipper has been ready for a while
// without saying so, the page stops waiting: the update stopped (its own warning says so) or ended unseen.
import { createStore, patcher, useStore } from '../lib/store'
import { getRenamedItem, readIdList, withId } from '../lib/storage'
import { errorText, saveBlob } from '../lib/browser'
import { printer, serviceOrigin, type PrinterState } from './printer'
import {
  parseVoCheckNowAnswer,
  parseVoStatus,
  parseVoStatusJob,
  voStatusApiBase,
  voStatusPollFailure,
  voStatusPollInterval,
  voStatusRequest,
  VoStatusRequestError,
  voStatusView,
  voShownUpdate,
  voSupportBundle,
  VO_STATUS_RECONNECT_PATIENCE_MS,
  type VoCheckHours,
  type VoStatus,
  type VoStatusBlocker,
  type VoStatusView,
  type VoUpdateView,
  type VoUpdateWindowHours,
} from '../qidi/vo-status'
import { t } from '../i18n'

export type ValveOilState = {
  status: VoStatus | null
  /** The status was asked for since the Updates screen opened. Until then it may be hours old, from when the page loaded. */
  fresh: boolean
  /** The service answered that it isn't there, or with something this page doesn't understand. */
  unavailable: boolean
  failures: number
  /** An update is running or was just started, so failed requests mean the printer is restarting its services. */
  expectUpdate: boolean
  reconnectingSince: number | null
  now: number
  autoUpdateRequest: boolean | null
  autoUpdateError: string
  experimentalRequest: boolean | null
  experimentalError: string
  /** A change to the update window or its timezone is being saved. */
  windowPending: boolean
  windowError: string
  /** How often to check, being saved. */
  checkHoursRequest: VoCheckHours | null
  checkHoursError: string
  updateNowPending: boolean
  updateNowError: string
  /** Why the printer refused Update now, when it said. */
  updateNowBlockedBy: VoStatusBlocker[]
  /** Check now was asked for and hasn't been answered yet. */
  checkNowPending: boolean
  checkNowError: string
  /** Why the printer refused Check now, when it said. */
  checkNowBlockedBy: VoStatusBlocker[]
  dismissed: string[]
  supportPending: boolean
  supportError: string
  /** The file name the last support bundle was saved under; empty until one is. */
  supportBundleName: string
  /** Starting the VO screen again is being asked for, until the printer answers. */
  screenRequest: boolean
  screenError: string
  /** Why the printer refused to start the VO screen again, when it said. */
  screenBlockedBy: VoStatusBlocker[]
}

// The same keys as the Fluidd fork's section: both are served from the printer's one origin, so a result closed in
// one is closed in the other. Values saved under the keys' old tltg- names carry over.
const DISMISSED_UPDATES_KEY = 'vo-status.dismissed-updates'
const OLD_DISMISSED_UPDATES_KEY = 'tltg-status.dismissed-updates'
const DISMISSED_UPDATES_KEPT = 20
const UPDATING_KEY = 'vo-status.updating-since'
const OLD_UPDATING_KEY = 'tltg-status.updating-since'
const UPDATING_KEPT_MS = 6 * 60 * 60 * 1000
// How long the service goes unanswered, and Klipper ready without an update running, before the page stops waiting.
// Long enough for Update now's installer to start and record its run, and for Klipper to read it.
export const KLIPPER_QUIET_MS = 60 * 1000
const UPDATE_RUNNING_WARNING = 'valve_oil_update_running'

function loadUpdating(): boolean {
  try {
    const since = Number(getRenamedItem(sessionStorage, UPDATING_KEY, OLD_UPDATING_KEY))
    return Number.isFinite(since) && since > 0 && Date.now() - since < UPDATING_KEPT_MS
  } catch {
    return false
  }
}

function saveUpdating(updating: boolean) {
  try {
    if (!updating) sessionStorage.removeItem(UPDATING_KEY)
    else if (!sessionStorage.getItem(UPDATING_KEY)) sessionStorage.setItem(UPDATING_KEY, String(Date.now()))
  } catch {
    // Private browsing can refuse storage; this page still knows.
  }
}

export const valveOil = createStore<ValveOilState>({
  status: null,
  fresh: false,
  unavailable: false,
  failures: 0,
  expectUpdate: loadUpdating(),
  reconnectingSince: null,
  now: Date.now(),
  autoUpdateRequest: null,
  autoUpdateError: '',
  experimentalRequest: null,
  experimentalError: '',
  windowPending: false,
  windowError: '',
  checkHoursRequest: null,
  checkHoursError: '',
  updateNowPending: false,
  updateNowError: '',
  updateNowBlockedBy: [],
  checkNowPending: false,
  checkNowError: '',
  checkNowBlockedBy: [],
  dismissed: readIdList(DISMISSED_UPDATES_KEY, OLD_DISMISSED_UPDATES_KEY),
  supportPending: false,
  supportBundleName: '',
  supportError: '',
  screenRequest: false,
  screenError: '',
  screenBlockedBy: [],
})

const patch = patcher(valveOil)

const apiBase = () => voStatusApiBase(serviceOrigin(), location)

async function request(path: string, method: 'GET' | 'POST' = 'GET', signal?: AbortSignal, body?: Record<string, unknown>) {
  const base = apiBase()
  if (!base) throw new VoStatusRequestError(0, t('updates.status.not_connected'))
  return voStatusRequest(base, path, { method, token: null, signal, body })
}

/** Calls the status service of the page's own printer, as the Updates screen does: for the System screen's Diagnostics check. */
export const statusRequest = request

/** Why the printer refused a request (409), when it said. */
export const blockedBy = (e: unknown) => (e instanceof VoStatusRequestError && e.status === 409 ? e.blockedBy : [])

// ---- polling ----
/** How often Settings → Touchscreen asks while nothing runs. */
export const SWITCH_POLL_MS = 30_000
/** An answer this recent serves a screen that reads the status once when it opens. */
export const READ_ONCE_FRESH_MS = 10_000
/** How long a status poll waits for its answer. */
export const POLL_TIMEOUT_MS = 10_000

/** Screens that keep the status polled: the Updates screen, and Settings → Touchscreen. */
const watchers = { live: 0, switches: 0 }
let timer: ReturnType<typeof setTimeout> | undefined
let abortController: AbortController | null = null
/** When the service last answered with a status this page understood. */
let answeredAt = -Infinity

const updating = (s: ValveOilState) => s.expectUpdate || s.status?.busy === true

function wanted() {
  return !document.hidden && (watchers.live + watchers.switches > 0 || updating(valveOil.get()))
}

/** How long until the next poll: the Updates screen's pace, or Settings → Touchscreen's slower one while nothing runs. */
function interval(s: ValveOilState) {
  const base = voStatusPollInterval(s.status, s.reconnectingSince != null)
  return watchers.live > 0 || updating(s) || s.reconnectingSince != null || s.status?.check.running ? base : Math.max(base, SWITCH_POLL_MS)
}

// Whole answers, for what else reads the same body: the printer's clock (state/printer-clock.ts).
const bodyListeners = new Set<(body: unknown) => void>()
/** Calls `fn` with each status body the service answers. */
export function onStatusBody(fn: (body: unknown) => void) {
  bodyListeners.add(fn)
  return () => void bodyListeners.delete(fn)
}

/** Whether a status read is on its way, whose answer brings what else reads the same body. */
export const statusReading = () => abortController != null

/** The last status the service answered, when it answered within `maxAgeMs`. */
export function recentStatus(maxAgeMs: number): VoStatus | null {
  return Date.now() - answeredAt <= maxAgeMs ? valveOil.get().status : null
}

/**
 * Reads a status body: the parsed status, kept as the same object while the body is the one already shown, so
 * screens showing it don't render again for an answer that changed nothing.
 */
let lastBody = ''
let lastStatus: VoStatus | null = null
function readBody(body: unknown): VoStatus | null {
  const status = parseVoStatus(body)
  if (!status) return null
  answeredAt = Date.now()
  for (const fn of bodyListeners) fn(body)
  const text = JSON.stringify(body)
  if (text === lastBody && lastStatus && valveOil.get().status === lastStatus) return lastStatus
  lastBody = text
  lastStatus = status
  return status
}

function stop() {
  clearTimeout(timer)
  timer = undefined
  abortController?.abort()
  abortController = null
}

function schedule() {
  clearTimeout(timer)
  timer = undefined
  if (!wanted()) return
  timer = setTimeout(poll, interval(valveOil.get()))
}

function applyStatus(status: VoStatus) {
  const s = valveOil.get()
  if (s.status === status && s.fresh && !s.unavailable && !s.failures && s.reconnectingSince == null && s.expectUpdate === status.busy) return
  patch({ status, fresh: true, unavailable: false, failures: 0, reconnectingSince: null, expectUpdate: status.busy })
  saveUpdating(status.busy)
}

/** Since when Klipper has been ready and saying no update is running; null while it can't say or says one is. */
let klipperQuietSince: number | null = null

// Whether the warnings list says an update runs, worked out once per list Klipper sends.
let seenWarnings: unknown = undefined
let seenRunning: boolean | null = null
function klipperSeesUpdate(s: PrinterState): boolean | null {
  if (s.conn !== 'open' || s.klippy !== 'ready') return null
  const warnings = (s.status.vo_printer_warnings as { warnings?: unknown } | undefined)?.warnings
  if (warnings !== seenWarnings) {
    seenWarnings = warnings
    // QIDI's Klipper, and a Klipper without Valve Oil's macros, can't say.
    seenRunning = Array.isArray(warnings) ? valveOilWarningIds(warnings).includes(UPDATE_RUNNING_WARNING) : null
  }
  return seenRunning
}

function onPollFailed() {
  const s = valveOil.get()
  const failures = s.failures + 1
  const now = Date.now()
  const outcome = voStatusPollFailure({ hasStatus: s.status != null, failures, updating: updating(s) })
  const quiet = (since: number | null) => since != null && now - since >= KLIPPER_QUIET_MS
  if (outcome === 'reconnecting' && quiet(s.reconnectingSince) && quiet(klipperQuietSince)) {
    patch({ failures, now, status: null, unavailable: true, reconnectingSince: null, expectUpdate: false })
    saveUpdating(false)
  } else if (outcome === 'reconnecting') patch({ failures, now, reconnectingSince: s.reconnectingSince ?? now })
  else if (outcome === 'unavailable') patch({ failures, now, status: null, unavailable: true, reconnectingSince: null })
  else patch({ failures, now })
}

/** Asks for the status now, then keeps polling while something wants it. */
export async function poll() {
  stop()
  if (document.hidden) return
  const controller = new AbortController()
  abortController = controller
  // A request over a kept-alive connection to a printer that went away may never settle, so it fails after a while.
  let timedOut = false
  const timeout = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, POLL_TIMEOUT_MS)
  try {
    const body = await request('/status', 'GET', controller.signal)
    if (abortController !== controller) return
    const status = timedOut ? undefined : readBody(body)
    // A body this page doesn't understand, such as a newer schema, means the status isn't available.
    if (status) applyStatus(status)
    else if (timedOut) onPollFailed()
    else patch({ status: null, unavailable: true, reconnectingSince: null })
  } catch {
    if (abortController !== controller) return
    onPollFailed()
  } finally {
    clearTimeout(timeout)
  }
  if (abortController === controller) abortController = null
  schedule()
}

let started = false
/** Asks once at startup and whenever Moonraker or Klipper goes away, which is when an update would show. */
export function startValveOilStatus() {
  if (started) return
  started = true
  document.addEventListener('visibilitychange', () => (document.hidden ? stop() : wanted() && poll()))
  let ready = false
  // The hourly update check writes what's waiting to a file that both this service and Klipper's printer warnings read.
  // The warnings reach the page at once, so when Valve Oil's warnings change, the status is asked for again, and the
  // Updates screen agrees with the banner that led there.
  let voWarnings: unknown = undefined
  // A print starting or ending is what most often allows or blocks starting the VO screen again.
  let printState = printer.get().status.print_stats?.state
  if (klipperSeesUpdate(printer.get()) === false) klipperQuietSince = Date.now()
  printer.subscribe(() => {
    const s = printer.get()
    const now = s.conn === 'open' && s.klippy === 'ready'
    if (ready && !now && !timer && !abortController) poll()
    ready = now
    const state = s.status.print_stats?.state
    if (state !== printState) {
      printState = state
      if (watchers.switches > 0 && !abortController && !document.hidden) poll()
    }
    klipperQuietSince = klipperSeesUpdate(s) === false ? (klipperQuietSince ?? Date.now()) : null
    const w = (s.status.vo_printer_warnings as { warnings?: unknown } | undefined)?.warnings
    if (w !== voWarnings) {
      const changed = JSON.stringify(valveOilWarningIds(w)) !== JSON.stringify(valveOilWarningIds(voWarnings))
      voWarnings = w
      if (changed && !timer && !abortController) poll()
    }
  })
  poll()
}

function valveOilWarningIds(warnings: unknown): string[] {
  if (!Array.isArray(warnings)) return []
  return warnings.map((w) => (w && typeof w === 'object' ? String((w as { id?: unknown }).id ?? '') : '')).filter((id) => id.startsWith('valve_oil_'))
}

/**
 * Keeps the status polled while the calling screen is shown: every 10 s for the Updates screen (`live`), every 30 s
 * and when a print starts or ends for Settings → Touchscreen (`switches`).
 */
export function watchValveOil(pace: 'live' | 'switches' = 'live') {
  const first = watchers.live + watchers.switches === 0
  watchers[pace]++
  if (first) {
    // What the page already has may be from when it loaded; the screen says it's checking until this answer arrives.
    patch({ fresh: false })
    // A read already on its way answers this screen too, and schedules the next at this screen's pace.
    if (!abortController) poll()
  } else if (pace === 'live' && watchers.live === 1 && !abortController) schedule()
  return () => {
    watchers[pace]--
    if (!wanted()) stop()
  }
}

/** Reads the status once for a screen that shows what changes only with an update: unless an answer is recent. */
export function readValveOilOnce() {
  if (abortController || Date.now() - answeredAt < READ_ONCE_FRESH_MS) return
  poll()
}

// ---- actions ----
// Each action first stops a status read already on its way, whose answer, from before the action, would undo what
// the action's answer shows. The action reads the status again or schedules the next read when it ends.

/** Posts to api/auto-update, with `busy` set while it's saving and a failure kept in `error`. */
async function postAutoUpdate(body: Record<string, unknown>, busy: Partial<ValveOilState>, done: Partial<ValveOilState>, error: 'autoUpdateError' | 'experimentalError' | 'windowError' | 'checkHoursError') {
  stop()
  patch({ ...busy, [error]: '' })
  let answered = false
  try {
    // The answer is the whole status, so it isn't asked for again.
    const status = readBody(await request('/auto-update', 'POST', undefined, body))
    if (status) (applyStatus(status), (answered = true))
  } catch (e) {
    patch({ [error]: errorText(e) })
  } finally {
    patch(done)
  }
  if (answered) schedule()
  else poll()
}

export async function setAutoUpdate(enabled: boolean) {
  const s = valveOil.get()
  if (autoUpdateDisabled(s) || enabled === s.status?.auto_update.enabled) return
  await postAutoUpdate({ enabled }, { autoUpdateRequest: enabled }, { autoUpdateRequest: null }, 'autoUpdateError')
}

export async function setExperimentalUpdates(enabled: boolean) {
  const s = valveOil.get()
  if (autoUpdateDisabled(s) || enabled === s.status?.auto_update.experimental) return
  await postAutoUpdate({ experimental: enabled }, { experimentalRequest: enabled }, { experimentalRequest: null }, 'experimentalError')
}

/** Saves the update window or its timezone: any of {"window": {...} | null, "timezone": "<IANA name>"}. */
export async function setUpdateWindow(body: { window?: VoUpdateWindowHours | null; timezone?: string }) {
  if (autoUpdateDisabled(valveOil.get())) return
  await postAutoUpdate(body, { windowPending: true }, { windowPending: false }, 'windowError')
}

/** Saves how often the update check asks GitHub for a new release. */
export async function setCheckHours(hours: VoCheckHours) {
  const s = valveOil.get()
  if (autoUpdateDisabled(s) || hours === s.status?.auto_update.check_hours) return
  await postAutoUpdate({ check_hours: hours }, { checkHoursRequest: hours }, { checkHoursRequest: null }, 'checkHoursError')
}

export const clearCheckHoursError = () => patch({ checkHoursError: '' })
export const clearWindowError = () => patch({ windowError: '' })
export const clearExperimentalError = () => patch({ experimentalError: '' })

export async function updateNow() {
  if (updateNowDisabled(valveOil.get())) return
  stop()
  patch({ updateNowPending: true, updateNowError: '', updateNowBlockedBy: [] })
  try {
    const job = parseVoStatusJob(await request('/update-now', 'POST'))
    patch({ expectUpdate: true })
    saveUpdating(true)
    const status = valveOil.get().status
    if (job && status) patch({ status: { ...status, busy: job.state === 'running' || status.busy, job } })
  } catch (e) {
    patch({ updateNowError: errorText(e), updateNowBlockedBy: blockedBy(e) })
  } finally {
    patch({ updateNowPending: false })
  }
  poll()
}

/**
 * Runs the update check now. The printer only checks and shows what's waiting, whether or not automatic updates are on;
 * the status says while it runs and holds what it found once it has.
 */
export async function checkNow() {
  if (checkNowDisabled(valveOil.get())) return
  stop()
  patch({ checkNowPending: true, checkNowError: '', checkNowBlockedBy: [] })
  try {
    const checkNow = parseVoCheckNowAnswer(await request('/check-now', 'POST'))
    const status = valveOil.get().status
    if (checkNow && status) patch({ status: { ...status, check: { ...status.check, running: checkNow.last?.state === 'running' }, check_now: checkNow } })
  } catch (e) {
    patch({ checkNowError: errorText(e), checkNowBlockedBy: blockedBy(e) })
  } finally {
    patch({ checkNowPending: false })
  }
  poll()
}

export const clearCheckNowError = () => patch({ checkNowError: '', checkNowBlockedBy: [] })

export const checkNowDisabled = (s: ValveOilState) => {
  const view = s.status ? viewOf(s.status) : null
  return view?.checkNow == null || !view.checkNow.allowed || view.updating || s.checkNowPending || reconnecting(s)
}

export function dismissUpdate(id: string) {
  const dismissed = withId(valveOil.get().dismissed, id, DISMISSED_UPDATES_KEPT, DISMISSED_UPDATES_KEY)
  if (dismissed) patch({ dismissed })
}

async function saveSupportBundle(base: string) {
  patch({ supportPending: true, supportError: '', supportBundleName: '' })
  try {
    const { blob, name } = await voSupportBundle(base)
    saveBlob(blob, name)
    patch({ supportBundleName: name })
  } catch (e) {
    patch({ supportError: errorText(e) })
  } finally {
    patch({ supportPending: false })
  }
}

/**
 * Opens the prefilled issue in a new tab. Called from a click, which is what lets this page open one; Report a problem
 * downloads the bundle first, so it's in the downloads folder before the form is.
 */
export function openSupportIssue() {
  const s = valveOil.get()
  const url = s.status ? viewOf(s.status).supportIssueUrl : null
  if (url) window.open(url, '_blank', 'noopener,noreferrer')
}

/** Downloads the support bundle: for Report a problem, before its issue opens, and the System screen's Diagnostics check. */
export async function downloadSupportBundle() {
  const base = apiBase()
  if (!base || valveOil.get().supportPending) return
  await saveSupportBundle(base)
}

/**
 * Starts the VO screen again after it fell back. The printer starts the installer's screen mode as a job, which stops
 * the fallback screen, clears the record of the failure, and starts the VO screen. The status says while it runs and
 * how it ended.
 */
export async function retryScreen() {
  if (screenRetryDisabled(valveOil.get())) return
  stop()
  patch({ screenRequest: true, screenError: '', screenBlockedBy: [] })
  try {
    const job = parseVoStatusJob(await request('/screen', 'POST', undefined, { source: 'ui' }))
    const status = valveOil.get().status
    if (job && status) patch({ status: { ...status, job } })
  } catch (e) {
    patch({ screenError: errorText(e), screenBlockedBy: blockedBy(e) })
  } finally {
    patch({ screenRequest: false })
  }
  poll()
}

export const clearScreenError = () => patch({ screenError: '', screenBlockedBy: [] })

/** Starting the VO screen again is running. */
export const screenRetrying = (s: ValveOilState) => s.status?.job?.kind === 'screen' && s.status.job.state === 'running'

export const screenRetryDisabled = (s: ValveOilState) => s.status?.screen == null || s.screenRequest || screenRetrying(s) || reconnecting(s)

export const clearSupportError = () => patch({ supportError: '' })
export const clearAutoUpdateError = () => patch({ autoUpdateError: '' })
export const clearUpdateNowError = () => patch({ updateNowError: '', updateNowBlockedBy: [] })

// ---- derived ----
export const reconnecting = (s: ValveOilState) => s.reconnectingSince != null

export const autoUpdateDisabled = (s: ValveOilState) => s.status?.auto_update.enabled == null || s.autoUpdateRequest != null || s.experimentalRequest != null || s.windowPending || s.checkHoursRequest != null || reconnecting(s)

export const updateNowDisabled = (s: ValveOilState) => {
  const view = s.status ? viewOf(s.status) : null
  return view == null || !view.updateNow.offered || !view.updateNow.allowed || s.updateNowPending || s.experimentalRequest != null || reconnecting(s)
}

/** How long the printer hasn't answered during an update, in minutes, once that's unusually long; otherwise null. */
export const reconnectingLongMinutes = (s: ValveOilState): number | null => {
  const waited = s.reconnectingSince != null ? s.now - s.reconnectingSince : 0
  return waited >= VO_STATUS_RECONNECT_PATIENCE_MS ? Math.floor(waited / 60000) : null
}

export function useValveOil(): ValveOilState {
  return useStore(valveOil, (s) => s)
}

// The view of a status, worked out once per status object.
const views = new WeakMap<VoStatus, VoStatusView>()
function viewOf(status: VoStatus): VoStatusView {
  let view = views.get(status)
  if (!view) views.set(status, (view = voStatusView(status)))
  return view
}

export function useValveOilView(): VoStatusView | null {
  const status = useStore(valveOil, (s) => s.status)
  return status ? viewOf(status) : null
}

/** The update to show: a running one always, a finished one until it's closed, and a success for a day at most. */
export function shownUpdate(view: VoStatusView | null, dismissed: string[]): VoUpdateView | null {
  return voShownUpdate(view?.update ?? null, dismissed)
}

/** Whether an update is running, or the printer went quiet during one: what the app shell warns about. */
export const updateRunning = (s: ValveOilState) => s.status?.busy === true || (s.expectUpdate && s.reconnectingSince != null)

/** The live Klipper warning closes the gap before the status service poll sees an automatic update start. */
export const printerReportsUpdateRunning = (s: PrinterState) => klipperSeesUpdate(s) === true

/** Current imperative guard for actions that must not run while Valve Oil is updating. */
export const updateRunningNow = () => updateRunning(valveOil.get()) || printerReportsUpdateRunning(printer.get())

/** The fresh update state required before a consequential action can run. */
export type LiveUpdateState = 'running' | 'idle' | 'unknown'
const LIVE_UPDATE_STATE_TIMEOUT_MS = 5_000

/** Rechecks the status service immediately before a consequential action instead of trusting the last poll. */
export async function readLiveUpdateState(): Promise<LiveUpdateState> {
  if (updateRunningNow()) return 'running'
  try {
    const status = readBody(await request('/status', 'GET', AbortSignal.timeout(LIVE_UPDATE_STATE_TIMEOUT_MS)))
    // A poll or live Klipper warning may have observed the update while this request was in flight. Never let an
    // older idle response overwrite that newer safety state or authorize the action that requested this check.
    if (updateRunningNow()) return 'running'
    if (!status) return 'unknown'
    applyStatus(status)
    return status.busy || printerReportsUpdateRunning(printer.get()) ? 'running' : 'idle'
  } catch {
    // A live Klipper warning or an update already seen by the page still wins if the status service is restarting.
    return updateRunningNow() ? 'running' : 'unknown'
  }
}

export function useUpdateRunning(): boolean {
  const statusRunning = useStore(valveOil, updateRunning)
  const warningRunning = useStore(printer, printerReportsUpdateRunning)
  return statusRunning || warningRunning
}
