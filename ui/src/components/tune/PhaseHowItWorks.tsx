// Its views follow the "How it works" tab of klipper-phase-correction's web panel
// (https://github.com/tetsu97/klipper-phase-correction, f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7), Copyright (C)
// tetsu97, GNU GPLv3. The math it draws is phase-math.ts.
//
// What the correction does to one motor, computed here from the saved profile with the step filter's own math
// (phase-math.ts, checked against the C filter's test vectors). Nothing here moves the printer.
import { useMemo, useState } from 'react'
import { Play } from 'lucide-react'
import { Segmented } from '../ui'
import { useWidth } from './common'
import { Caption, ChartHead, DASH, Panel, XYChart, fmtUm, harmonicColor, type XYSeries } from './PhaseCharts'
import { useTween } from './phase-anim'
import { niceDown, niceUp, shiftCycle, shiftGain, shiftModel, shiftWeight, stepTimes, type ShiftModel } from './phase-math'
import { hasTables, type Profile, type ProfileMotor } from './phase-correction'
import { t } from '../../i18n'

/** How long the slowed cycle takes on screen. */
const SLOW_MS = 4000

export function HowItWorks({ profile }: { profile: Profile }) {
  const motors = profile.motors.filter((m) => hasTables(m.tables) && m.periodMm)
  const [name, setName] = useState(motors[0]?.name ?? '')
  const m = motors.find((x) => x.name === name) ?? motors[0]
  if (!m) return <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.how_none')}</p>
  return (
    <div className="grid gap-3.5">
      <p className="m-0 text-[12.5px] text-ink-2">{t('tune.phase.how_intro')}</p>
      {motors.length > 1 && (
        <div className="-mx-1 overflow-x-auto px-1">
          <Segmented value={m.name} onChange={setName} label={t('tune.phase.motor')} options={motors.map((x) => ({ value: x.name, label: x.name }))} />
        </div>
      )}
      <MotorHow key={m.name} m={m} harmonics={profile.harmonics.length ? profile.harmonics : [1, 2, 4]} />
    </div>
  )
}

function MotorHow({ m, harmonics }: { m: ProfileMotor; harmonics: number[] }) {
  const period = m.periodMm!
  const stepDist = typeof m.fingerprint.step_dist === 'number' && m.fingerprint.step_dist > 0 ? m.fingerprint.step_dist : period / 128
  // The filter's angle turns with the motor's direction pin, as the Klipper module sets it up.
  const model = useMemo(() => shiftModel(m.tables, harmonics, period, m.dirInverted === false ? -1 : 1), [m, harmonics, period])
  const lo = Math.max(0.5, model.vmin * 0.8)
  const hi = Math.max(model.vfade1 * 1.1, lo * 4)
  const [speed, setSpeed] = useState(() => Math.min(Math.max(100, model.vfull * 1.2), model.vfade0 * 0.95))
  const [dir, setDir] = useState<'pos' | 'neg'>('pos')
  const v = dir === 'pos' ? speed : -speed
  const cyc = useMemo(() => shiftCycle(model, v, 256), [model, v])
  const steps = useMemo(() => stepTimes(model, v, stepDist, period), [model, v, stepDist, period])
  const peak = Math.max(0, ...cyc.sum.map(Math.abs))
  const peakUs = Math.max(0, ...steps.delta.map(Math.abs))
  const gain = shiftGain(model, speed)
  const w = shiftWeight(model, v)
  const cycleMs = (period / speed) * 1000
  // Position axis in full steps: one electrical cycle is four.
  const fullSteps = cyc.theta.map((th) => (th / (2 * Math.PI)) * 4)
  const sliderToSpeed = (u: number) => lo * (hi / lo) ** u
  const speedToSlider = (s: number) => Math.log(s / lo) / Math.log(hi / lo)
  const state =
    gain <= 0 ? (speed <= model.vmin ? t('tune.phase.how_state_off_low', { speed: fmtV(model.vmin) }) : t('tune.phase.how_state_off_high', { speed: fmtV(model.vfade1) })) : speed < model.vfull ? t('tune.phase.how_state_ramp') : speed > model.vfade0 ? t('tune.phase.how_state_fade') : t('tune.phase.how_state_full')
  const tablesUsed = gain <= 0 ? t('tune.phase.how_tables_none') : w >= 1 ? t('tune.phase.dir_pos') : w <= 0 ? t('tune.phase.dir_neg') : t('tune.phase.how_tables_blend', { pos: Math.round(w * 100), neg: Math.round((1 - w) * 100) })

  return (
    <>
      <Panel>
        <div className="grid gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <span className="lbl">{t('tune.phase.direction')}</span>
            <Segmented
              value={dir}
              onChange={setDir}
              label={t('tune.phase.direction')}
              options={[
                { value: 'pos', label: '+' },
                { value: 'neg', label: '−' },
              ]}
            />
          </div>
          <label className="flex items-center gap-3 text-[12.5px] text-ink-2">
            <span className="lbl whitespace-nowrap">{t('tune.phase.motor_speed')}</span>
            <input type="range" className="min-w-0 flex-1" min={0} max={1} step={0.001} value={speedToSlider(speed)} onChange={(e) => setSpeed(Number(sliderToSpeed(Number(e.target.value)).toPrecision(3)))} aria-valuetext={`${fmtV(speed)} mm/s`} />
            <b className="num w-20 text-right whitespace-nowrap">
              {fmtV(speed)} {t('tune.phase.unit_mms')}
            </b>
          </label>
        </div>
      </Panel>
      <div className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
        <Figure label={t('tune.phase.how_largest')} value={`±${fmtUm(peak)} µm`} sub={t('tune.phase.how_microsteps', { n: (peak / (stepDist * 1000)).toFixed(2), um: fmtUm(stepDist * 1000) })} />
        <Figure label={t('tune.phase.how_timing')} value={`±${peakUs < 10 ? peakUs.toFixed(1) : Math.round(peakUs)} µs`} sub={t('tune.phase.how_timing_sub', { us: ((stepDist / speed) * 1e6).toFixed(1) })} />
        <Figure label={t('tune.phase.how_strength')} value={`${Math.round(gain * 100)} %`} sub={state} />
        <Figure label={t('tune.phase.how_tables')} value={tablesUsed} sub={t('tune.phase.how_blend', { speed: fmtV(model.vband) })} />
      </div>
      <div className="grid gap-3.5 xl:grid-cols-2">
        <Panel>
          <CommandedChart fullSteps={fullSteps} sum={cyc.sum} period={period} />
        </Panel>
        <Panel>
          <CorrectionChart fullSteps={fullSteps} cyc={cyc} model={model} harmonics={harmonics} stepDist={stepDist} />
        </Panel>
      </div>
      <Panel>
        <StepStrip steps={steps} cycleMs={cycleMs} />
      </Panel>
    </>
  )
}

const fmtV = (v: number) => (v >= 100 ? String(Math.round(v)) : v >= 10 ? v.toFixed(1) : v.toFixed(2))

function Figure({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="tile min-w-0">
      <span className="section-label">{label}</span>
      <span className="v text-[22px]! leading-tight font-semibold">{value}</span>
      <span className="text-[12px] leading-snug text-ink-3">{sub}</span>
    </div>
  )
}

/** Commanded position against the estimated actual one over one cycle, the gap drawn larger by a stated factor. */
function CommandedChart({ fullSteps, sum, period }: { fullSteps: number[]; sum: number[]; period: number }) {
  const fullUm = (period * 1000) / 4
  const peak = Math.max(1e-9, ...sum.map(Math.abs))
  // The gap is drawn so its largest reaches about a fifth of a full step.
  const factor = niceDown((0.2 * fullUm) / peak)
  const commanded = fullSteps
  const actual = fullSteps.map((x, i) => x - (sum[i] * factor) / fullUm)
  const series: XYSeries[] = [
    { name: t('tune.phase.how_commanded'), color: 'var(--ink-3)', y: commanded, dash: DASH, width: 1.4 },
    { name: t('tune.phase.how_estimated'), color: 'var(--series-2)', y: actual, width: 2.2 },
  ]
  return (
    <>
      <ChartHead
        title={t('tune.phase.how_motor_title')}
        legend={[
          { name: t('tune.phase.how_commanded'), color: 'var(--ink-3)', dash: DASH },
          { name: t('tune.phase.how_estimated'), color: 'var(--series-2)' },
        ]}
        aside={<span className="pill tone-muted">{t('tune.phase.estimate')}</span>}
      />
      <XYChart x={fullSteps} series={series} yMin={-0.25} yMax={4.25} xFmt={(v) => String(v)} yFmt={(v) => String(Number(v.toFixed(1)))} xTitle={t('tune.phase.how_axis_steps', { mm: period.toFixed(2) })} yTitle={t('tune.phase.how_axis_full')} height={240} label={t('tune.phase.how_motor_title')} />
      <Caption>{t('tune.phase.how_motor_caption', { factor: factor.toLocaleString('en-US'), um: fmtUm(peak) })}</Caption>
    </>
  )
}

/** The shift the filter adds over one cycle: each harmonic thin, their sum thick. */
function CorrectionChart({ fullSteps, cyc, model, harmonics, stepDist }: { fullSteps: number[]; cyc: ReturnType<typeof shiftCycle>; model: ShiftModel; harmonics: number[]; stepDist: number }) {
  const series: XYSeries[] = [
    ...model.h.map((h, j) => ({ name: `H${h}`, color: harmonicColor(harmonics, h), y: cyc.parts[j], width: 1.2 })),
    { name: t('tune.phase.how_sum'), color: 'var(--ink)', y: cyc.sum, width: 2.6 },
  ]
  const peak = Math.max(0.5, ...cyc.sum.map(Math.abs), ...cyc.parts.flat().map(Math.abs))
  const lim = niceUp(peak * 1.1)
  const ms = stepDist * 1000
  return (
    <>
      <ChartHead title={t('tune.phase.how_correction_title')} legend={[...model.h.map((h) => ({ name: `H${h}`, color: harmonicColor(harmonics, h) })), { name: t('tune.phase.how_sum'), color: 'var(--ink)' }]} aside={<span className="pill tone-good">{t('tune.phase.exact')}</span>} />
      <XYChart x={fullSteps} series={series} yMin={-lim} yMax={lim} zeroLine xFmt={(v) => String(v)} yFmt={(v) => String(Number(v.toFixed(2))).replace('-', '−')} vFmt={fmtUm} xTitle={t('tune.phase.how_axis_steps_short')} yTitle="µm" height={240} label={t('tune.phase.how_correction_title')} />
      <Caption>{t('tune.phase.how_correction_caption', { um: fmtUm(ms) })}</Caption>
    </>
  )
}

/**
 * One electrical cycle's step pulses, slowed: commanded on top, with the correction below, each pulse joined to its
 * commanded one, leaning left when it lands early and right when late. Play sweeps through it once.
 */
function StepStrip({ steps, cycleMs }: { steps: ReturnType<typeof stepTimes>; cycleMs: number }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const [run, setRun] = useState(0)
  const [p] = useTween(SLOW_MS, run, 0, (u) => u)
  const played = run > 0
  const cursor = played ? p : 1
  const left = 12
  const plotW = Math.max(80, width - left * 2)
  // As many steps as stay at least 6 px apart: the whole cycle on a wide screen, a half or a quarter on a phone.
  let shown = steps.cmd.length
  while (shown > 16 && plotW / shown < 6) shown = Math.ceil(shown / 2)
  const part = shown / Math.max(1, steps.cmd.length)
  const T = cycleMs * 1000 * part
  const sx = (us: number) => left + (us / T) * plotW
  const y1 = 30
  const y2 = 92
  const height = 128
  const maxD = Math.max(1e-9, ...steps.delta.map(Math.abs))
  return (
    <>
      <ChartHead
        title={t('tune.phase.how_steps_title')}
        legend={[
          { name: t('tune.phase.how_early'), color: 'var(--series-1)', swatch: 'box' },
          { name: t('tune.phase.how_late'), color: 'var(--series-8)', swatch: 'box' },
        ]}
        aside={
          <button type="button" className="btn btn-sm" onClick={() => setRun((r) => r + 1)}>
            <Play size={13} /> {t('tune.phase.play')}
          </button>
        }
      />
      <div ref={wrap} style={{ height }}>
        <svg width={width} height={height} className="block" role="img" aria-label={t('tune.phase.how_steps_title')}>
          <text x={left} y={14} fontSize={11.5} fontWeight={700} fill="var(--ink-2)">
            {t('tune.phase.how_commanded')}
          </text>
          <text x={left} y={height - 6} fontSize={11.5} fontWeight={700} fill="var(--ink-2)">
            {t('tune.phase.how_with_correction')}
          </text>
          <line x1={left} x2={left + plotW} y1={y1 + 10} y2={y1 + 10} stroke="var(--line)" />
          <line x1={left} x2={left + plotW} y1={y2 - 10} y2={y2 - 10} stroke="var(--line)" />
          {steps.cmd.slice(0, shown).map((c, i) => {
            const d = steps.delta[i]
            const lit = c / T <= cursor + 1e-9
            const tone = d < 0 ? 'var(--series-1)' : 'var(--series-8)'
            const strength = Math.min(1, Math.abs(d) / maxD)
            return (
              <g key={i} opacity={lit ? 1 : 0.18}>
                <line x1={sx(c)} x2={sx(c)} y1={y1} y2={y1 + 10} stroke="var(--ink-2)" strokeWidth={1} />
                <line x1={sx(c)} x2={sx(steps.corr[i])} y1={y1 + 10} y2={y2 - 10} stroke={tone} strokeWidth={1} strokeOpacity={0.25 + 0.75 * strength} />
                <line x1={sx(steps.corr[i])} x2={sx(steps.corr[i])} y1={y2 - 10} y2={y2} stroke={tone} strokeWidth={1.4} />
              </g>
            )
          })}
          {played && p < 1 && <line x1={left + cursor * plotW} x2={left + cursor * plotW} y1={y1 - 6} y2={y2 + 6} stroke="var(--ink)" strokeWidth={1.5} />}
        </svg>
      </div>
      <Caption>{t('tune.phase.how_steps_caption', { slow: Math.round(SLOW_MS / (cycleMs * part)).toLocaleString('en-US'), ms: cycleMs * part < 10 ? (cycleMs * part).toFixed(2) : (cycleMs * part).toFixed(1), n: shown })}</Caption>
    </>
  )
}
