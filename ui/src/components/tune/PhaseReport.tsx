// One phase correction report drawn: the hero row, then the calibration or verification detail, per motor.
import { useMemo, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import { Segmented } from '../ui'
import { useTheme } from '../../lib/theme'
import { AFTER, BEFORE, Caption, Panel, ChangeBars, ChartHead, DASH, DOT, HeatmapWipe, ScaleBar, XYChart, fmtPct, fmtSpeed, fmtUm, harmonicColor, seqStops, type XYSeries } from './PhaseCharts'
import { HeadlineFigure, MotorRing, ToolheadTrace } from './PhaseHero'
import { ChangeHeatmap, LandscapeSurface } from './PhaseLandscape'
import { binCenters, calHarmonicCurves, calHeatmap, changeBars, harmonicHz, headline, landscape, motorRing, nearestIndex, residualRatios, shiftModel, tableCurves, tracePhasors, worstSpeed } from './phase-math'
import { hasTables, type CalMotor, type CalibrationReport, type PhaseReport, type Profile, type VerifyMotor, type VerifyReport } from './phase-correction'
import { t } from '../../i18n'

export function PhaseReportView({ report, profile }: { report: PhaseReport; profile: Profile | null }) {
  const [motor, setMotor] = useState(report.motors[0]?.name ?? '')
  const m = report.motors.find((x) => x.name === motor) ?? report.motors[0]
  if (!m) return <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.no_motors')}</p>
  return (
    <div className="grid gap-3.5">
      {report.motors.length > 1 && (
        <div className="-mx-1 overflow-x-auto px-1">
          <Segmented value={m.name} onChange={setMotor} label={t('tune.phase.motor')} options={report.motors.map((x) => ({ value: x.name, label: x.name }))} />
        </div>
      )}
      {report.kind === 'calibration' ? <CalibrationView key={m.name} report={report} m={m as CalMotor} /> : <VerifyView key={m.name} report={report} m={m as VerifyMotor} profile={profile} />}
      {report.warnings.length > 0 && (
        <div className="tone-warn grid gap-1 rounded-lg px-3 py-2 text-[12.5px]">
          {report.warnings.map((w, i) => (
            <span key={i} className="text-ink">
              {w}
            </span>
          ))}
        </div>
      )}
      {report.summary.length > 0 && <ConsoleSummary lines={report.summary} />}
    </div>
  )
}

function ConsoleSummary({ lines }: { lines: string[] }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <button type="button" className="btn btn-sm btn-ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        <ChevronDown size={14} className={open ? 'rotate-180' : ''} /> {t('tune.phase.console_output')}
      </button>
      {open && <pre className="mt-2 overflow-x-auto rounded-lg bg-inset px-3 py-2 text-[12px] leading-snug whitespace-pre-wrap text-ink-2">{lines.join('\n')}</pre>}
    </div>
  )
}

/** The hero row: the motor ring, the headline, and the toolhead trace. */
function Hero({ m, kind, harmonics, tables }: { m: CalMotor | VerifyMotor; kind: 'calibration' | 'verify'; harmonics: number[]; tables: CalMotor['tables'] | null }) {
  const speed = worstSpeed(m)
  const h = headline(m)
  const ring = useMemo(() => {
    if (!tables || !hasTables(tables) || speed == null) return null
    const model = shiftModel(tables, harmonics, m.periodMm)
    // The ring looks where the correction is at full strength; above its fade the worst speed would show nothing.
    const v = speed >= model.vfade0 || speed <= model.vfull ? Math.min(Math.max(speed, model.vfull * 1.01), model.vfade0 * 0.99) : speed
    return motorRing(model, residualRatios(m, v, harmonics), v, m.periodMm)
  }, [tables, harmonics, m, speed])
  const ph = speed != null ? tracePhasors(m, speed) : null
  const offLabel = kind === 'verify' ? t('tune.phase.off') : t('tune.phase.before')
  const onLabel = kind === 'verify' ? t('tune.phase.on') : t('tune.phase.after')
  return (
    <div className="grid gap-3.5 lg:grid-cols-[minmax(0,1fr)_minmax(0,0.9fr)_minmax(0,1.3fr)]">
      <Panel>
        <ChartHead title={t('tune.phase.ring_title')} aside={<span className="pill tone-muted">{t('tune.phase.estimate')}</span>} />
        {ring ? <MotorRing ring={ring} /> : <p className="m-0 py-10 text-center text-[12.5px] text-ink-3">{t('tune.phase.ring_none')}</p>}
      </Panel>
      <Panel className="grid content-center">{h ? <HeadlineFigure h={h} kind={kind} /> : <p className="m-0 text-center text-[12.5px] text-ink-3">{t('tune.phase.no_summary')}</p>}</Panel>
      <Panel>
        <ChartHead title={t('tune.phase.trace_title')} />
        {ph && speed != null && ph.off.length > 0 && ph.on.length > 0 ? (
          <ToolheadTrace off={ph.off} on={ph.on} speed={speed} periodMm={m.periodMm} offLabel={offLabel} onLabel={onLabel} />
        ) : (
          <p className="m-0 py-10 text-center text-[12.5px] text-ink-3">{t('tune.phase.trace_none')}</p>
        )}
      </Panel>
    </div>
  )
}

const mms = (v: number) => fmtSpeed(v)
/** A log axis tick: 100, 10, 1, 0.1, 0.01. */
const tickFmt = (v: number) => String(Number(v.toPrecision(2)))

function CalibrationView({ report, m }: { report: CalibrationReport; m: CalMotor }) {
  const [theme] = useTheme()
  const hs = useMemo(() => (report.harmonics.length ? report.harmonics : [...new Set(m.points.map((p) => p.h))].sort((a, b) => a - b)), [report, m])
  const map = useMemo(() => calHeatmap(m, hs), [m, hs])
  const curves = useMemo(() => calHarmonicCurves(m, hs), [m, hs])
  const tables = useMemo(() => tableCurves(m.tables, hs, m.periodMm), [m, hs])
  const harmonicSeries: XYSeries[] = curves.flatMap((c) => [
    { name: t('tune.phase.series_before', { h: c.h }), color: harmonicColor(hs, c.h), y: c.before, dash: DASH, width: 1.6 },
    { name: t('tune.phase.series_after', { h: c.h }), color: harmonicColor(hs, c.h), y: c.after, markers: true },
  ])
  const tableSeries: XYSeries[] = tables
    .filter((c) => c.speeds.length > 0)
    .map((c) => ({ name: t(c.dir > 0 ? 'tune.phase.series_pos' : 'tune.phase.series_neg', { h: c.h }), color: harmonicColor(hs, c.h), x: c.speeds, y: c.um, dash: c.dir > 0 ? undefined : DOT, markers: c.dir > 0 }))
  const positive = [...curves.flatMap((c) => [...c.before, ...c.after])].filter((v) => v > 0)
  const yMin = positive.length ? 10 ** Math.floor(Math.log10(Math.min(...positive))) : 0.01
  return (
    <>
      <Hero m={m} kind="calibration" harmonics={hs} tables={m.tables} />
      {m.keptPrevious && <p className="tone-warn m-0 rounded-lg px-3 py-2 text-[12.5px]">{t('tune.phase.kept_previous')}</p>}
      <div className="grid gap-3.5 xl:grid-cols-2">
        <Panel>
          <ChartHead title={t('tune.phase.heatmap_title')} aside={<ScaleBar stops={seqStops(theme)} lo={fmtUm(map.max / 300)} hi={fmtUm(map.max)} unit="µm" />} />
          <HeatmapWipe map={map} />
          <Caption>{t('tune.phase.heatmap_caption')}</Caption>
        </Panel>
        <Panel>
          <ChartHead
            title={t('tune.phase.per_harmonic_title')}
            legend={[
              ...hs.map((h) => ({ name: `H${h}`, color: harmonicColor(hs, h) })),
              { name: t('tune.phase.before'), color: 'var(--ink-3)', dash: DASH },
              { name: t('tune.phase.after'), color: 'var(--ink-3)' },
            ]}
          />
          <XYChart x={m.speeds} series={harmonicSeries} xLog yLog yMin={yMin} xFmt={mms} yFmt={tickFmt} vFmt={fmtUm} xTitle={t('tune.phase.axis_motor_speed')} yTitle="µm" label={t('tune.phase.per_harmonic_title')} />
          <Caption>{t('tune.phase.per_harmonic_caption')}</Caption>
        </Panel>
        <Panel className="xl:col-span-2">
          <ChartHead
            title={t('tune.phase.stored_title')}
            legend={[
              ...hs.map((h) => ({ name: `H${h}`, color: harmonicColor(hs, h) })),
              { name: t('tune.phase.dir_pos'), color: 'var(--ink-3)' },
              { name: t('tune.phase.dir_neg'), color: 'var(--ink-3)', dash: DOT },
            ]}
          />
          {tableSeries.length ? (
            <XYChart x={m.speeds} series={tableSeries} xLog xFmt={mms} yFmt={tickFmt} vFmt={fmtUm} xTitle={t('tune.phase.axis_motor_speed')} yTitle="µm" height={210} label={t('tune.phase.stored_title')} />
          ) : (
            <p className="m-0 py-6 text-center text-[12.5px] text-ink-3">{t('tune.phase.no_tables')}</p>
          )}
          <Caption>{t('tune.phase.stored_caption')}</Caption>
        </Panel>
      </div>
      {m.skipped.length > 0 && <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.skipped', { speeds: m.skipped.map((s) => fmtSpeed(s.speed)).join(', ') })}</p>}
    </>
  )
}

function VerifyView({ report, m, profile }: { report: VerifyReport; m: VerifyMotor; profile: Profile | null }) {
  const hs = useMemo(() => (report.harmonics.length ? report.harmonics : (m.perHarmonic?.harmonics ?? [])), [report, m])
  const tables = profile?.motors.find((x) => x.name === m.name)?.tables ?? null
  const cells = m.harmonic?.cells ?? []
  const land = useMemo(() => (m.spectra ? landscape(m.spectra) : null), [m])
  const bars = useMemo(
    () => [
      { name: t('tune.phase.motor_harmonics'), color: 'var(--series-1)', bars: changeBars(m.harmonic, m.speeds) },
      { name: t('tune.phase.all_above', { hz: m.band?.bandHz?.[0] ?? 20 }), color: 'var(--series-3)', bars: changeBars(m.band, m.speeds) },
    ],
    [m],
  )
  return (
    <>
      <Hero m={m} kind="verify" harmonics={hs} tables={tables} />
      <div className="grid gap-3.5 xl:grid-cols-2">
        <Panel>
          <ChartHead
            title={t('tune.phase.offon_title', { change: m.harmonic?.total ? fmtPct(m.harmonic.total.change) : '—' })}
            legend={[
              { name: t('tune.phase.off'), color: BEFORE, dash: DASH },
              { name: t('tune.phase.on'), color: AFTER },
            ]}
          />
          <XYChart
            x={cells.map((c) => c.speed)}
            series={[
              { name: t('tune.phase.off'), color: BEFORE, y: cells.map((c) => c.offUm), dash: DASH, markers: true },
              { name: t('tune.phase.on'), color: AFTER, y: cells.map((c) => c.onUm), markers: true },
            ]}
            gap={{ upper: 0, lower: 1, color: AFTER }}
            xLog
            xFmt={mms}
            yFmt={tickFmt}
            vFmt={fmtUm}
            xTitle={t('tune.phase.axis_motor_speed')}
            yTitle="µm"
            label={t('tune.phase.offon_title', { change: '' })}
          />
          <Caption>{t('tune.phase.offon_caption')}</Caption>
        </Panel>
        <Panel>
          <ChartHead title={t('tune.phase.bars_title')} legend={bars.map((g) => ({ name: g.name, color: g.color, swatch: 'box' as const }))} />
          <ChangeBars groups={bars} speedFmt={mms} label={t('tune.phase.bars_title')} />
          <Caption>{t('tune.phase.bars_caption')}</Caption>
        </Panel>
      </div>
      {land && (
        <div className="grid gap-3.5 xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
          <Panel>
            <LandscapeSurface land={land} periodMm={m.periodMm} harmonics={hs} />
          </Panel>
          <Panel>
            <ChangeHeatmap land={land} periodMm={m.periodMm} harmonics={hs} />
          </Panel>
        </div>
      )}
      {m.spectra && <SpectrumPanel m={m} harmonics={hs} />}
      {m.skipped.length > 0 && <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.skipped', { speeds: m.skipped.map((s) => fmtSpeed(s.speed)).join(', ') })}</p>}
    </>
  )
}

/** The off and on spectrum at a speed picked with the slider, the worst one first, with the motor harmonics marked. */
function SpectrumPanel({ m, harmonics }: { m: VerifyMotor; harmonics: number[] }) {
  const sp = m.spectra!
  const worst = worstSpeed(m)
  const [i, setI] = useState(() => (worst != null ? nearestIndex(sp.speeds, worst) : 0))
  // The frequencies any speed has a line at, so the axis ends where the data does.
  const [x, j0, j1] = useMemo(() => {
    const has = (j: number) => sp.off.some((r) => r[j] > 0) || sp.on.some((r) => r[j] > 0)
    let a = 0
    let b = sp.edges.length - 2
    while (a < b && !has(a)) a++
    while (b > a && !has(b)) b--
    return [binCenters(sp.edges).slice(a, b + 1), a, b] as const
  }, [sp])
  const speed = sp.speeds[i]
  const clean = (row: number[] | undefined) => (row ?? []).slice(j0, j1 + 1).map((v) => (Number.isFinite(v) && v > 0 ? v : NaN))
  return (
    <Panel>
      <ChartHead
        title={t('tune.phase.spectrum_title', { speed: fmtSpeed(speed) })}
        legend={[
          { name: t('tune.phase.off'), color: BEFORE, dash: DASH },
          { name: t('tune.phase.on'), color: AFTER },
        ]}
      />
      <XYChart
        x={x}
        series={[
          { name: t('tune.phase.off'), color: BEFORE, y: clean(sp.off[i]), dash: DASH, width: 1.6 },
          { name: t('tune.phase.on'), color: AFTER, y: clean(sp.on[i]), width: 1.8 },
        ]}
        xLog
        yLog
        vlines={harmonics.map((h) => ({ x: harmonicHz(h, speed, m.periodMm), label: `H${h}` }))}
        xFmt={(v) => String(Math.round(v))}
        yFmt={tickFmt}
        vFmt={fmtUm}
        xTitle={t('tune.phase.axis_hz')}
        yTitle="µm"
        height={250}
        label={t('tune.phase.spectrum_title', { speed: fmtSpeed(speed) })}
      />
      <label className="mt-2 flex items-center gap-3 text-[12.5px] text-ink-2">
        <span className="whitespace-nowrap">{t('tune.phase.motor_speed')}</span>
        <input type="range" className="min-w-0 flex-1" min={0} max={sp.speeds.length - 1} step={1} value={i} onChange={(e) => setI(Number(e.target.value))} aria-valuetext={`${fmtSpeed(speed)} mm/s`} />
        <b className="num w-20 text-right whitespace-nowrap">
          {fmtSpeed(speed)} {t('tune.phase.unit_mms')}
        </b>
      </label>
      <Caption>{t('tune.phase.spectrum_caption')}</Caption>
    </Panel>
  )
}
