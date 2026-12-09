// The printer's clock, read from Valve Oil's status service at start and every minute while the page is shown, so a
// pick on the VO screen or in Fluidd reaches an open page. Times follow it through the i18n clock store.
import { setClock } from '../i18n'
import { createStore } from '../lib/store'
import { parseClock, type ClockPick, type PrinterClock } from '../components/settings/clock'
import { VoStatusRequestError } from '../qidi/vo-status'
import { statusRequest } from './valve-oil'

/** How often the clock is read again. */
const READ_MS = 60_000

/** The printer's clock; null until the service says, and from an older Valve Oil without it. */
export const printerClock = createStore<PrinterClock | null>(null)

function take(clock: PrinterClock | null) {
  if (!clock) return
  printerClock.set(clock)
  setClock(clock.hours)
}

let timer: ReturnType<typeof setInterval> | undefined

async function read() {
  if (typeof document !== 'undefined' && document.hidden) return
  try {
    take(parseClock(await statusRequest('/clock')))
  } catch (e) {
    // An older Valve Oil, whose status service has no clock: the browser's clock stays.
    if (e instanceof VoStatusRequestError && e.status === 404) clearInterval(timer)
  }
}

let started = false
/** Reads the printer's clock now and every minute. */
export function startPrinterClock() {
  if (started) return
  started = true
  timer = setInterval(() => void read(), READ_MS)
  document.addEventListener('visibilitychange', () => void (!document.hidden && read()))
  void read()
}

/** Picks the printer's clock for every display. */
export async function pickClock(pick: ClockPick) {
  take(parseClock(await statusRequest('/clock', 'POST', undefined, { clock: pick })))
}
