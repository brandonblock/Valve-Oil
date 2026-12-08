// Phase correction on the Calibrate tab: each motor's state, the on/off switch, Calibrate, Verify, Stop and Restore,
// the live progress of a running measurement, the reports in config/vo_phase_correction/, and the explanation view.
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Download, FolderOpen, Lightbulb, Play, RotateCcw, ScanLine, Square, Trash2, Waves } from 'lucide-react'
import { Card, Empty, Spinner, Toggle, confirm } from '../ui'
import { attempt } from '../toast'
import { client, useObject, usePrinter } from '../../state/printer'
import { useDirectory } from '../../state/files'
import { send } from '../control/common'
import { Banner, usePrinterFlags } from './common'
import { fmtDateTime } from './bed-soak-format'
import { PhaseReportView } from './PhaseReport'
import { HowItWorks } from './PhaseHowItWorks'
import { fmtPct, fmtSpeed, fmtUm, seqColor } from './PhaseCharts'
import { useTheme } from '../../lib/theme'
import {
  PHASE_COMMANDS,
  STOP_METHOD,
  PHASE_FOLDER,
  PHASE_ROOT,
  PROFILE_PATH,
  PROGRESS_PATH,
  calibrateCommand,
  gridKey,
  hasTables,
  parseProfile,
  parseProgress,
  parseReport,
  phaseStatus,
  progressGrids,
  reportEntries,
  type PhaseReport,
  type PhaseStatus,
  type Profile,
  type Progress,
  type ProgressGrid,
  type ReportEntry,
  verifyCommand,
} from './phase-correction'
import { t, type MessageKey } from '../../i18n'

async function readJson(path: string): Promise<unknown> {
  const r = await fetch(client.fileUrl(PHASE_ROOT, path), { cache: 'no-store' })
  if (!r.ok) throw new Error(t('tune.phase.read_failed', { status: r.status }))
  return r.json()
}

const deleteReport = (path: string) => client.call('server.files.delete_file', { path: `${PHASE_ROOT}/${path}` })

/** A motor's reason for not being corrected, in the operator's language when it's one the module names. */
function whyMotor(why: string | null) {
  if (!why) return t('tune.phase.motor_why.off')
  const key = why.replace(/ /g, '_')
  return ['not_calibrated', 'setup_changed', 'no_angle', 'steps_lost', 'off'].includes(key) ? t(`tune.phase.motor_why.${key}` as MessageKey) : why
}

/** The calibration centre and area from [vo_phase_correction], for the confirmation. */
function useArea() {
  const s = (usePrinter((st) => st.settings.vo_phase_correction) ?? {}) as Record<string, unknown>
  const nums = (v: unknown) => (Array.isArray(v) ? v.map(Number) : typeof v === 'string' ? v.split(/[\s,]+/).filter(Boolean).map(Number) : []).filter(Number.isFinite)
  const center = nums(s.calibration_center)
  const area = nums(s.calibration_area)
  return { center: center.length >= 2 ? center : null, area: area.length >= 4 ? area : null }
}

type Opened = { path: string; report: PhaseReport | null; error: string | null }

export function PhaseCorrectionCard() {
  const status = phaseStatus(useObject('vo_phase_correction'))
  const { busy } = usePrinterFlags()
  const [view, setView] = useState<'main' | 'how'>('main')
  const [opened, setOpened] = useState<Opened | null>(null)
  const { dir } = useDirectory(PHASE_ROOT, PHASE_FOLDER)
  const files = dir?.files ?? []
  const profileFile = files.find((f) => f.name === 'profile.json')
  const hasPrevious = files.some((f) => f.name === 'profile.prev.json')
  const profile = useProfile(profileFile?.modified ?? null)
  const progress = useProgress(status)

  const open = (path: string) => {
    setView('main')
    setOpened({ path, report: null, error: null })
    readJson(path).then(
      (raw) => {
        const report = parseReport(raw)
        setOpened((o) => (o?.path === path ? { path, report, error: report ? null : t('tune.phase.not_a_report') } : o))
      },
      (e: Error) => setOpened((o) => (o?.path === path ? { path, report: null, error: e.message } : o)),
    )
  }

  // A measurement that ends with a new report opens it.
  const seen = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    const last = status.lastReport
    if (seen.current === undefined) {
      seen.current = last
      return
    }
    if (last && last !== seen.current && !status.active) open(last)
    seen.current = last
  }, [status.lastReport, status.active])

  const back = () => (setOpened(null), setView('main'))
  return (
    <Card title={t('tune.phase.title')} icon={<Waves size={14} />} aside={status.present && status.available ? <span className={`pill ${status.enabled ? 'tone-good' : 'tone-muted'}`}>{status.enabled ? t('tune.phase.on') : t('tune.phase.off')}</span> : undefined}>
      {opened ? (
        <OpenedReport opened={opened} profile={profile} onBack={back} />
      ) : view === 'how' && profile ? (
        <div className="grid gap-3">
          <BackRow onBack={back} title={t('tune.phase.how_title')} />
          <HowItWorks profile={profile} />
        </div>
      ) : !status.available ? (
        <Unavailable status={status} />
      ) : (
        <div className="grid gap-3.5">
          <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.about')}</p>
          {status.active ? <Running status={status} progress={progress} harmonics={profile?.harmonics ?? []} /> : <Controls status={status} busy={busy} profile={profile} hasPrevious={hasPrevious} onHow={() => setView('how')} />}
          {!status.active && status.lastError && <Banner className="mt-0">{status.lastError}</Banner>}
          <div className="sep" />
          <ReportList entries={reportEntries(files.map((f) => ({ filename: f.name, modified: f.modified })))} onOpen={open} />
        </div>
      )}
    </Card>
  )
}

/** The profile, read again whenever its file changes. */
function useProfile(modified: number | null): Profile | null {
  const [profile, setProfile] = useState<Profile | null>(null)
  useEffect(() => {
    if (modified == null) return setProfile(null)
    let live = true
    readJson(PROFILE_PATH).then(
      (raw) => live && setProfile(parseProfile(raw)),
      () => live && setProfile(null),
    )
    return () => {
      live = false
    }
  }, [modified])
  return profile
}

/** progress.json, fetched again each time the status's progress.done changes while a measurement runs. */
function useProgress(status: PhaseStatus): Progress | null {
  const [progress, setProgress] = useState<Progress | null>(null)
  const done = status.progress?.done ?? null
  useEffect(() => {
    if (!status.active) return
    let live = true
    readJson(PROGRESS_PATH).then(
      (raw) => live && setProgress(parseProgress(raw)),
      () => undefined,
    )
    return () => {
      live = false
    }
  }, [status.active, done])
  useEffect(() => {
    if (!status.active) setProgress(null)
  }, [status.active])
  return progress
}

function Unavailable({ status }: { status: PhaseStatus }) {
  return (
    <div className="grid gap-2">
      <p className="m-0 text-[12.5px] text-ink-3">{t('tune.phase.about')}</p>
      <Banner tone="info" className="mt-0">
        {status.present ? (status.reason ?? t('tune.phase.unavailable')) : t('tune.phase.not_loaded')}
      </Banner>
    </div>
  )
}

function Controls({ status, busy, profile, hasPrevious, onHow }: { status: PhaseStatus; busy: boolean; profile: Profile | null; hasPrevious: boolean; onHow: () => void }) {
  const { homed } = usePrinterFlags()
  const area = useArea()
  const calibrated = status.motors.some((m) => m.why !== 'not calibrated') && !!profile?.motors.some((m) => hasTables(m.tables))
  const homesFirst = (text: string) => (homed ? text : t('tune.phase.homes_first', { moves: text }))
  const where = area.area
    ? t('tune.phase.moves_area', { x0: area.area[0], y0: area.area[1], x1: area.area[2], y1: area.area[3] })
    : t('tune.phase.moves_no_area')
  const center = area.center ? t('tune.phase.moves_center', { x: area.center[0], y: area.center[1] }) : t('tune.phase.moves_center_bed')
  const calibrate = async () => {
    if (
      await confirm({
        title: t('tune.phase.calibrate_title'),
        body: (
          <div className="grid gap-2">
            <p className="m-0 font-semibold text-ink">{t('tune.phase.confirm_empty')}</p>
            <p className="m-0">{homesFirst(t('tune.phase.calibrate_moves', { center, where }))}</p>
            <p className="m-0">{t('tune.phase.calibrate_after')}</p>
          </div>
        ),
        confirm: t('tune.phase.calibrate'),
      })
    )
      send(`${homed ? '' : 'G28\n'}${calibrateCommand()}`)
  }
  const verify = async () => {
    if (
      await confirm({
        title: t('tune.phase.verify_title'),
        body: (
          <div className="grid gap-2">
            <p className="m-0 font-semibold text-ink">{t('tune.phase.confirm_empty')}</p>
            <p className="m-0">{homesFirst(t('tune.phase.verify_moves', { center, where }))}</p>
            <p className="m-0">{t('tune.phase.verify_after')}</p>
          </div>
        ),
        confirm: t('tune.phase.verify'),
      })
    )
      send(`${homed ? '' : 'G28\n'}${verifyCommand()}`)
  }
  const restore = async () => {
    if (await confirm({ title: t('tune.phase.restore_title'), body: t('tune.phase.restore_body'), confirm: t('tune.phase.restore') })) send(PHASE_COMMANDS.restore)
  }
  return (
    <div className="grid gap-3">
      <div className="grid gap-2 sm:grid-cols-2">
        {status.motors.map((m) => (
          <div key={m.name} className="tile flex! flex-row! items-center gap-3">
            <span className="min-w-0 flex-1">
              <span className="block font-semibold">{m.name}</span>
              <span className="block text-[12px] text-ink-3">{m.corrected ? t('tune.phase.motor_corrected') : whyMotor(m.why)}</span>
            </span>
            <span className={`pill ${m.corrected ? 'tone-good' : m.why === 'setup changed' || m.why === 'steps lost' || m.why === 'no angle' ? 'tone-warn' : 'tone-muted'}`}>{m.corrected ? t('tune.phase.corrected') : t('tune.phase.not_corrected')}</span>
          </div>
        ))}
      </div>
      {status.motors.some((m) => m.why === 'setup changed') && (
        <Banner small className="mt-0">
          {t('tune.phase.setup_changed_hint')}
        </Banner>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <label className="mr-2 flex items-center gap-2.5 text-[13px] font-semibold">
          <Toggle checked={status.enabled} disabled={busy || !calibrated} label={t('tune.phase.switch')} onChange={(on) => send(on ? PHASE_COMMANDS.enable : PHASE_COMMANDS.disable)} />
          {t('tune.phase.switch')}
        </label>
        <span className="flex-1" />
        {profile && profile.motors.some((m) => hasTables(m.tables)) && (
          <button className="btn btn-sm btn-ghost" onClick={onHow}>
            <Lightbulb size={14} /> {t('tune.phase.how_title')}
          </button>
        )}
        {hasPrevious && (
          <button className="btn btn-sm" disabled={busy} onClick={restore}>
            <RotateCcw size={14} /> {t('tune.phase.restore')}
          </button>
        )}
        <button className="btn" disabled={busy || !calibrated} onClick={verify} title={calibrated ? undefined : t('tune.phase.verify_needs')}>
          <ScanLine size={15} /> {t('tune.phase.verify')}
        </button>
        <button className="btn btn-primary" disabled={busy} onClick={calibrate}>
          <Play size={15} /> {t('tune.phase.calibrate')}
        </button>
      </div>
      <Banner small className="mt-0">
        {t('tune.phase.empty_bed')}
      </Banner>
    </div>
  )
}

function Running({ status, progress, harmonics }: { status: PhaseStatus; progress: Progress | null; harmonics: number[] }) {
  const p = status.progress
  const frac = p ? Math.min(1, p.done / p.total) : 0
  const grids = useMemo(() => (progress ? progressGrids(progress, harmonics) : []), [progress, harmonics])
  const cur = progress?.current
  const mode = progress?.mode
  const [stopping, setStopping] = useState(false)
  const stop = async () => {
    setStopping(true)
    if (!(await attempt(() => client.call(STOP_METHOD)))) setStopping(false)
  }
  return (
    <div className="grid gap-3">
      <div className="grid gap-2 rounded-xl bg-accent-tint px-4 py-3.5">
        <div className="flex flex-wrap items-center gap-2.5">
          <Spinner size={18} />
          <span className="text-[16px] font-bold tracking-tight text-accent-ink">
            {mode === 'verify' ? t('tune.phase.verifying') : t('tune.phase.calibrating')} · {status.phase === 'analyzing' ? t('tune.phase.phase_analyzing') : t('tune.phase.phase_moving')}
          </span>
          <span className="flex-1" />
          <button className="btn btn-sm btn-danger" disabled={stopping} onClick={stop}>
            {stopping ? <Spinner size={12} /> : <Square size={12} />} {stopping ? t('tune.phase.stopping') : t('tune.phase.stop')}
          </button>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-surface" role="progressbar" aria-valuemin={0} aria-valuemax={p?.total ?? 0} aria-valuenow={p?.done ?? 0}>
          <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${frac * 100}%` }} />
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-[12.5px] text-ink-2">
          {p && <span className="num">{t(mode === 'verify' ? 'tune.phase.progress_runs' : 'tune.phase.progress_points', { done: p.done, total: p.total })}</span>}
          {cur && (
            <span className="num">
              {t('tune.phase.current_run', { motor: cur.motor, speed: fmtSpeed(cur.speed), dir: cur.dir > 0 ? '+' : '−' })}
              {cur.arm ? ` · ${cur.arm === 'on' ? t('tune.phase.on') : t('tune.phase.off')}` : ''}
            </span>
          )}
          {status.message && <span>{status.message}</span>}
        </div>
      </div>
      {grids.map((g) => (
        <LiveGrid key={g.motor} grid={g} mode={progress!.mode} />
      ))}
    </div>
  )
}

/** The live grid: a cell per speed and harmonic and direction, before over after, filling in as points finish. */
function LiveGrid({ grid, mode }: { grid: ProgressGrid; mode: 'calibrate' | 'verify' }) {
  const [theme] = useTheme()
  let max = 0
  for (const c of grid.cells.values()) max = Math.max(max, c.before ?? 0, c.after ?? 0)
  const lo = max / 300
  const f = (v: number | null) => (v != null && v > lo ? Math.log(v / lo) / Math.log(max / lo) : 0)
  const rowLabel = (r: string) => (mode === 'calibrate' ? `H${r.slice(0, -1)} ${r.endsWith('+') ? '+' : '−'}` : r === '+' ? '+' : '−')
  return (
    <div className="grid gap-1.5">
      <div className="flex flex-wrap items-baseline gap-x-3">
        <span className="text-[13px] font-semibold">{grid.motor}</span>
        <span className="text-[12px] text-ink-3">{mode === 'calibrate' ? t('tune.phase.grid_legend_cal') : t('tune.phase.grid_legend_verify')}</span>
      </div>
      <div className="-mx-1 overflow-x-auto px-1 pb-1">
        <div className="grid gap-[3px]" style={{ gridTemplateColumns: `44px repeat(${Math.max(1, grid.speeds.length)}, minmax(30px, 1fr))` }}>
          {grid.rows.map((r) => (
            <div key={r} className="contents">
              <span className="num self-center pr-1 text-right text-[11px] text-ink-3">{rowLabel(r)}</span>
              {grid.speeds.map((s) => {
                const c = grid.cells.get(gridKey(r, s))
                const current = grid.current && grid.current.speed === s && r.endsWith(grid.current.dir)
                const change = c && c.before && c.after != null ? c.after / c.before - 1 : null
                return (
                  <div
                    key={s}
                    className={`pc-cell relative grid h-9 overflow-hidden rounded-[5px] ${c ? 'pc-cell-in' : ''}`}
                    style={{ background: 'var(--inset)', boxShadow: current ? 'inset 0 0 0 2px var(--accent)' : undefined }}
                    // i18n-ignore: numbers and units
                    title={c ? `${rowLabel(r)} · ${fmtSpeed(s)} mm/s · ${fmtUm(c.before ?? NaN)} → ${fmtUm(c.after ?? NaN)} µm` : undefined}
                  >
                    {c && (
                      <>
                        <span style={{ background: seqColor(theme, f(c.before)) }} />
                        <span style={{ background: seqColor(theme, f(c.after)) }} />
                        {!c.ok ? (
                          <span className="absolute inset-0 grid place-items-center" title={t('tune.phase.grid_none')}>
                            <i className="h-1.5 w-1.5 rounded-full" style={{ background: f(c.before) > 0.55 ? '#fff' : 'var(--ink-2)' }} />
                          </span>
                        ) : change != null && (
                          <span className="num absolute inset-0 grid place-items-center text-[10px] font-bold whitespace-nowrap" style={{ color: f(c.before) > 0.55 ? '#fff' : 'var(--ink)', textShadow: f(c.before) > 0.55 ? '0 0 3px rgb(0 0 0 / 0.5)' : undefined }}>
                            {fmtPct(change).replace(' ', '')}
                          </span>
                        )}
                      </>
                    )}
                  </div>
                )
              })}
            </div>
          ))}
          <span />
          {grid.speeds.map((s) => (
            <span key={s} className="num text-center text-[10.5px] text-ink-3">
              {fmtSpeed(s)}
            </span>
          ))}
        </div>
      </div>
    </div>
  )
}

function ReportList({ entries, onOpen }: { entries: ReportEntry[]; onOpen: (path: string) => void }) {
  const remove = async (e: ReportEntry) => {
    if (await confirm({ title: t('tune.phase.delete_title'), body: t('tune.phase.delete_body', { name: e.filename }), confirm: t('common.delete'), danger: true })) await attempt(() => deleteReport(e.path))
  }
  return (
    <div className="grid gap-2">
      <span className="section-label">{t('tune.phase.reports')}</span>
      {entries.length ? (
        <div className="-mx-2 overflow-x-auto">
          <table className="table text-[12.5px]">
            <tbody>
              {entries.map((e) => (
                <tr key={e.path}>
                  <td className="whitespace-nowrap">
                    <button type="button" className="text-left font-semibold hover:underline" onClick={() => onOpen(e.path)}>
                      {fmtDateTime(e.time / 1000)}
                    </button>
                    <span className="ml-2 text-ink-3">{e.kind === 'calibration' ? t('tune.phase.kind_calibration') : t('tune.phase.kind_verify')}</span>
                  </td>
                  <td className="text-right whitespace-nowrap">
                    <button className="iconbtn inline-grid text-accent-ink!" title={t('tune.phase.open')} aria-label={t('tune.phase.open_named', { name: e.filename })} onClick={() => onOpen(e.path)}>
                      <FolderOpen size={15} />
                    </button>
                    <a className="iconbtn inline-grid" href={client.fileUrl(PHASE_ROOT, e.path)} download={e.filename} title={t('tune.shared.download')} aria-label={t('tune.phase.download_named', { name: e.filename })}>
                      <Download size={15} />
                    </a>
                    <button className="iconbtn inline-grid" title={t('common.delete')} aria-label={t('tune.phase.delete_named', { name: e.filename })} onClick={() => remove(e)}>
                      <Trash2 size={15} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>{t('tune.phase.no_reports')}</Empty>
      )}
    </div>
  )
}

function BackRow({ onBack, title, children }: { onBack: () => void; title: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" className="btn btn-sm btn-ghost" onClick={onBack}>
        <ArrowLeft size={14} /> {t('tune.phase.back')}
      </button>
      <span className="font-semibold">{title}</span>
      {children}
    </div>
  )
}

function OpenedReport({ opened, profile, onBack }: { opened: Opened; profile: Profile | null; onBack: () => void }) {
  const filename = opened.path.split('/').pop() ?? opened.path
  const kind = opened.report?.kind ?? (filename.startsWith('verify') ? 'verify' : 'calibration')
  return (
    <div className="grid gap-3">
      <BackRow onBack={onBack} title={kind === 'verify' ? t('tune.phase.kind_verify') : t('tune.phase.kind_calibration')}>
        <span className="text-[12px] text-ink-3">{filename}</span>
        {opened.report?.source === 'upstream' && <span className="pill tone-muted">{t('tune.phase.from_upstream')}</span>}
        <span className="flex-1" />
        <a className="iconbtn inline-grid" href={client.fileUrl(PHASE_ROOT, opened.path)} download={filename} title={t('tune.shared.download')} aria-label={t('tune.phase.download_named', { name: filename })}>
          <Download size={15} />
        </a>
      </BackRow>
      {opened.error ? <Banner className="mt-0">{opened.error}</Banner> : opened.report ? <PhaseReportView report={opened.report} profile={profile} /> : <Spinner />}
    </div>
  )
}
