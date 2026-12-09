// Probe accuracy, which Klipper reports only in the console, and screws_tilt_adjust's status, read into something
// Tune's Probe and Bed tabs can draw.
import { t } from '../../i18n'

/** Console entries as lines, without Klipper's "// " prefix. An entry can hold several lines. */
export function consoleLines(entries: { text: string; time: number }[]): { text: string; time: number }[] {
  return entries.flatMap((e) => e.text.split('\n').map((l) => ({ text: l.replace(/^\/\/\s?/, '').trim(), time: e.time })))
}

export type ProbeAccuracy = {
  maximum: number
  minimum: number
  range: number
  average: number
  median: number
  deviation: number
  samples: number | null
  at: string | null
  time: number
  /** Each sample's trigger height, in order, when the console still has them. */
  points: number[]
}

const NUM = '(-?[\\d.]+)'
const ACCURACY = new RegExp(`probe accuracy results: maximum ${NUM}, minimum ${NUM}, range ${NUM}, average ${NUM}, median ${NUM}, standard deviation ${NUM}`, 'i')
export const ACCURACY_START = /^PROBE_ACCURACY at X:(-?[\d.]+) Y:(-?[\d.]+) Z:(-?[\d.]+) \(samples=(\d+)/
/** A probe's report of one sample, which Klipper prints for each of PROBE_ACCURACY's samples. */
export const PROBE_SAMPLE = /^probe at -?[\d.]+,-?[\d.]+ is z=(-?[\d.]+)$/

/** The latest PROBE_ACCURACY result, with where it probed and how many samples, when the console still has them. */
export function lastProbeAccuracy(lines: { text: string; time: number }[]): ProbeAccuracy | null {
  for (let i = lines.length - 1; i >= 0; i--) {
    const m = ACCURACY.exec(lines[i].text)
    if (!m) continue
    let samples: number | null = null
    let at: string | null = null
    let points: number[] = []
    for (let j = i - 1; j >= 0 && j >= i - 400; j--) {
      const s = ACCURACY_START.exec(lines[j].text)
      if (s) {
        samples = Number(s[4])
        at = `X${Math.round(Number(s[1]))} Y${Math.round(Number(s[2]))}`
        points = lines.slice(j + 1, i).flatMap((l) => {
          const p = PROBE_SAMPLE.exec(l.text)
          return p ? [Number(p[1])] : []
        })
        // A partial set, such as one the console pushed out the start of, would draw the wrong spread.
        if (points.length !== samples) points = []
        break
      }
    }
    const [maximum, minimum, range, average, median, deviation] = m.slice(1).map(Number)
    return { maximum, minimum, range, average, median, deviation, samples, at, time: lines[i].time, points }
  }
  return null
}

const SAMPLE_STEPS = [1, 2, 5, 10, 20, 50, 100, 200, 500]

/** The axis around the median of probe accuracy's samples: a round step in µm and a limit of at most three steps either side that holds every sample. */
export function sampleScale(deviations: number[]) {
  const reach = Math.max(0, ...deviations.map(Math.abs)) * 1.15
  const step = SAMPLE_STEPS.find((s) => Math.ceil(reach / s) <= 3) ?? Math.ceil(reach / 3)
  return { step, limit: Math.max(step, Math.ceil(reach / step) * step) }
}

export type TiltScrew = { key: string; name: string; x: number; y: number; z: number | null; sign: 'CW' | 'CCW' | null; adjust: string | null; minutes: number | null; isBase: boolean; relativeZ: number | null }

/**
 * Screws from [screws_tilt_adjust] with SCREWS_TILT_CALCULATE's results. Klipper reports results keyed screw1…,
 * and an empty list before the first run.
 */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function tiltScrews(config: Record<string, any> | undefined, status: Record<string, any> | undefined): TiltScrew[] {
  if (!config) return []
  const results = status?.results && typeof status.results === 'object' && !Array.isArray(status.results) ? status.results : {}
  const screws: TiltScrew[] = []
  for (let i = 1; Array.isArray(config[`screw${i}`]); i++) {
    const key = `screw${i}`
    const r = results[key]
    const [h, m] = typeof r?.adjust === 'string' ? r.adjust.split(':').map(Number) : [NaN, NaN]
    screws.push({
      key,
      name: config[`${key}_name`] || t('tune.helpers.screw_n', { n: i }),
      x: config[key][0],
      y: config[key][1],
      z: typeof r?.z === 'number' ? r.z : null,
      sign: r?.sign === 'CW' || r?.sign === 'CCW' ? r.sign : null,
      adjust: typeof r?.adjust === 'string' ? r.adjust : null,
      minutes: Number.isFinite(h) && Number.isFinite(m) ? h * 60 + m : null,
      isBase: !!r?.is_base,
      relativeZ: null,
    })
  }
  const base = screws.find((s) => s.isBase)?.z
  if (base != null) for (const s of screws) s.relativeZ = s.z != null ? s.z - base : null
  return screws
}
