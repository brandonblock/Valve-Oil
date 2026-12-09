import { createStore } from '../../lib/store'
import { printer } from '../../state/printer'
import { ACCURACY_START, PROBE_SAMPLE, consoleLines } from './calibrate'

// Probe accuracy results reach the UI only as console lines, and later output pushes them out of the console. So the
// result lines are kept here as they arrive, from page load on, with each run's samples. A bed mesh reports its samples
// the same way, so only as many as the run asked for are kept after its first line.
const RESULT = /probe accuracy results/i
let samplesLeft = 0
function keep(text: string) {
  const start = ACCURACY_START.exec(text)
  if (start) {
    samplesLeft = Number(start[4])
    return true
  }
  if (samplesLeft > 0 && PROBE_SAMPLE.test(text)) {
    samplesLeft--
    return true
  }
  if (!RESULT.test(text)) return false
  samplesLeft = 0
  return true
}

export const calibrationLog = createStore<{ text: string; time: number }[]>([])

let lastId = 0
printer.subscribe(() => {
  const c = printer.get().console
  const last = c[c.length - 1]
  if (!last || last.id <= lastId) return
  const fresh = c.filter((l) => l.id > lastId && l.kind === 'response')
  lastId = last.id
  const lines = consoleLines(fresh).filter((l) => keep(l.text))
  if (!lines.length) return
  // A reconnect reloads the console from Moonraker's store, repeating lines already kept.
  calibrationLog.set((prev) => {
    const seen = new Set(prev.map((l) => `${l.time}|${l.text}`))
    return [...prev, ...lines.filter((l) => !seen.has(`${l.time}|${l.text}`))].slice(-400)
  })
})
