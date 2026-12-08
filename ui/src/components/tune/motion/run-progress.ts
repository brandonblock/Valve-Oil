// A running Shake&Tune test as Motion shows it: how far along, the measurement in words, and the seconds left.
import { useEffect, useRef, useState } from 'react'
import type { ShakeTuneStatus } from '../shaketune'
import type { LiveData } from './live-data'
import { parseMeasurement, sweepFraction, sweeps, SweepPace, type Measurement } from './motion-tools'
import { t } from '../../../i18n'

/** What Run started, for the progress of its sweep: the range, and the axes in order. */
export type RunPlan = { from: number; to: number; parts: string[] }

export type RunProgress = {
  /** 0 to 1, or null when it can't be told (analyzing, or before the first frame). */
  fraction: number | null
  analyzing: boolean
  /** The measurement in words, such as "Shaking X", "Belt A", "45° · 12.5 mm/s", "Moving Z". */
  what: string
  /** The excitation frequency, for sweeps. */
  freq: number | null
  /** Seconds left in this sweep, or a step count such as "3 of 40". */
  detail: string
  measurement: Measurement
}

export function measurementText(m: Measurement): string {
  if (!m) return t('motion.run.measuring')
  switch (m.kind) {
    case 'axis':
      return t('motion.run.shaking', { axis: m.axis })
    case 'belt':
      return t('motion.run.belt', { belt: m.belt })
    case 'speed':
      return t('motion.run.speed', { angle: Number(m.angle.toFixed(1)), speed: Number(m.speed.toFixed(1)) })
    case 'move':
      return t('motion.run.moving', { axis: m.axis })
    case 'other':
      return m.name
  }
}

export function runProgress(status: ShakeTuneStatus, frame: { freq: number | null; phase: string } | null, plan: RunPlan | null, remaining: number | null): RunProgress | null {
  if (!status.active) return null
  const analyzing = status.phase === 'analyzing'
  const name = status.measurement || frame?.phase || ''
  const m = parseMeasurement(name, status.tool)
  if (analyzing) return { fraction: null, analyzing, what: t('motion.run.analyzing'), freq: null, detail: '', measurement: m }
  if (sweeps(status.tool)) {
    const freq = frame?.freq ?? null
    const from = plan?.from ?? 5
    const to = plan?.to ?? 133.33
    const parts = plan?.parts.length ? plan.parts : [name]
    const index = Math.max(0, parts.findIndex((p) => p.toLowerCase() === name.toLowerCase()))
    const count = status.steps || parts.length || 1
    const at = status.steps ? Math.max(0, status.step - 1) : index
    const within = freq != null ? sweepFraction(freq, from, to) : 0
    return {
      fraction: freq != null ? Math.min(1, (at + within) / count) : null,
      analyzing,
      what: measurementText(m),
      freq,
      detail: remaining != null ? t('motion.run.seconds_left', { seconds: Math.ceil(remaining) }) : '',
      measurement: m,
    }
  }
  const steps = status.steps
  return {
    fraction: steps ? Math.min(1, Math.max(0, status.step - 1) / steps) : null,
    analyzing,
    what: measurementText(m),
    freq: null,
    detail: steps ? t('motion.run.step_of', { step: Math.max(1, status.step), steps }) : '',
    measurement: m,
  }
}

/** The running test's progress, read from the stream four times a second. */
export function useRunProgress(status: ShakeTuneStatus, data: LiveData, plan: RunPlan | null): RunProgress | null {
  const pace = useRef(new SweepPace())
  const [frame, setFrame] = useState<{ freq: number | null; phase: string } | null>(null)
  const [remaining, setRemaining] = useState<number | null>(null)
  const active = status.active
  useEffect(() => {
    if (!active) {
      pace.current.reset()
      setFrame(null)
      setRemaining(null)
      return
    }
    const id = setInterval(() => {
      const f = data.spectrum
      if (!f) return
      if (f.freq != null) pace.current.update(f.freq, performance.now() / 1000)
      setFrame((old) => (old && old.freq === f.freq && old.phase === f.phase ? old : { freq: f.freq, phase: f.phase }))
      setRemaining(f.freq != null ? pace.current.remaining(f.freq, plan?.to ?? 133.33) : null)
    }, 250)
    return () => clearInterval(id)
  }, [active, data, plan])
  return runProgress(status, frame, plan, remaining)
}
