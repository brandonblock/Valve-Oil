// Motion's right-hand column: the live tools (levels, Shake, Tap test, peaks), or a Shake&Tune tool's options and Run,
// its progress while it runs, its saved values and its past results.
import { useEffect, useState, type ReactNode } from 'react'
import { Hand, Play, Square, X } from 'lucide-react'
import { Choices, confirm, Spinner } from '../../ui'
import { send } from '../../control/common'
import { usePrinter, useObject } from '../../../state/printer'
import { fmtDateTime } from '../bed-soak-format'
import { axesMapCommand, beltsCommand, compactAxesMap, shaperCommand, vibrationsCommand, vibrationsSpeedCount, type ResultEntry, type ShakeTuneStatus } from '../shaketune'
import type { LiveAccel } from './useLiveAccel'
import type { FrameLoop } from './frame-loop'
import { Meters } from './Meters'
import { savedShaper, type HoldBlock, type MotionTool } from './motion-tools'
import type { RunPlan, RunProgress } from './run-progress'
import { useResults } from './results'
import { toolName } from './ToolRail'
import { HelpTip, type HelpTopic } from '../HelpTip'
import type { LivePeak } from './live-protocol'
import { t, type MessageKey } from '../../../i18n'

export type HoldControl = {
  axis: 'x' | 'y'
  freq: number
  min: number
  max: number
  holding: boolean
  remaining: number | null
  block: HoldBlock
  setAxis(a: 'x' | 'y'): void
  setFreq(f: number): void
  start(): void
  stop(): void
}

const Label = ({ children, topic }: { children: ReactNode; topic?: HelpTopic }) => (
  <div className="section-label flex items-center gap-1">
    {children}
    {topic && <HelpTip topic={topic} />}
  </div>
)
/** The inspector's title: the tool's name and its help. */
const Head = ({ tool }: { tool: MotionTool }) => (
  <h3 className="motion-head">
    {toolName(tool)}
    <HelpTip topic={tool} />
  </h3>
)
const Sep = () => <div className="sep" />

// ---------------------------------------------------------------- live

export function LiveInspector({ live, loop, hold, tapBlock, opened, onOpen }: { live: LiveAccel; loop: FrameLoop; hold: HoldControl; tapBlock: string | null; opened: string | null; onOpen: (path: string) => void }) {
  const tap = live.tap
  const tapping = tap?.state === 'armed' || tap?.state === 'recording'
  return (
    <>
      <Head tool="live" />
      <Label>{t('motion.live.level')}</Label>
      <Meters data={live.data} loop={loop} />
      <Sep />
      <Label topic="shake">{t('motion.live.shake')}</Label>
      <div className="flex items-center gap-1.5">
        <Choices
          value={hold.axis}
          onChange={hold.setAxis}
          disabled={!hold.holding && !!hold.block}
          options={[
            { value: 'x', label: 'X' },
            { value: 'y', label: 'Y' },
          ]}
        />
        <b className="num ml-auto text-[16px]">{t('motion.live.hz', { value: hold.freq.toFixed(1) })}</b>
      </div>
      <input
        type="range"
        min={hold.min}
        max={hold.max}
        step={0.5}
        value={hold.freq}
        aria-label={t('motion.live.frequency')}
        disabled={!hold.holding && !!hold.block}
        onChange={(e) => hold.setFreq(Number(e.target.value))}
      />
      <div className="motion-pair flex gap-2">
        {hold.holding ? (
          <button type="button" className="btn btn-danger" onClick={hold.stop}>
            <Square size={14} /> {t('motion.live.stop')}
          </button>
        ) : (
          <button type="button" className="btn btn-primary" disabled={!!hold.block} onClick={hold.start}>
            <Play size={15} /> {t('motion.live.hold')}
          </button>
        )}
        <button type="button" className="btn" disabled={!!tapBlock || tapping} onClick={() => live.sendTap()}>
          <Hand size={15} /> {t('motion.live.tap')}
        </button>
      </div>
      {hold.holding && hold.remaining != null && <div className="text-[12.5px] text-ink-3 num">{t('motion.run.seconds_left', { seconds: Math.ceil(hold.remaining) })}</div>}
      {!hold.holding && hold.block && <div className="text-[12.5px] text-ink-3">{t(`motion.block.${hold.block}` as MessageKey)}</div>}
      {tap && (
        <>
          <Sep />
          <div className="flex items-center gap-2">
            <Label>{t('motion.live.tap')}</Label>
            <span className="flex-1" />
            {!tapping && (
              <button type="button" className="iconbtn -my-1.5" title={t('common.close')} aria-label={t('common.close')} onClick={live.clearTap}>
                <X size={15} />
              </button>
            )}
          </div>
          {tap.state === 'armed' && (
            <div className="tone-accent flex items-center gap-2.5 rounded-xl px-3 py-2.5 font-semibold">
              <Spinner size={14} /> {t('motion.live.tap_armed')}
            </div>
          )}
          {tap.state === 'recording' && (
            <div className="tone-accent flex items-center gap-2.5 rounded-xl px-3 py-2.5 font-semibold">
              <Spinner size={14} /> {t('motion.live.tap_recording')}
            </div>
          )}
          {tap.state === 'none' && <div className="text-[12.5px] text-ink-3">{t('motion.live.tap_none')}</div>}
          {tap.state === 'done' && <PeakList peaks={tap.peaks} />}
        </>
      )}
      <Sep />
      <Label topic="peaks">{t('motion.live.peaks')}</Label>
      <PeakList peaks={live.peaks} />
      <ExcitationResults opened={opened} onOpen={onOpen} />
    </>
  )
}

function PeakList({ peaks }: { peaks: LivePeak[] }) {
  if (!peaks.length) return <div className="text-[12.5px] text-ink-3">{t('motion.live.no_peaks')}</div>
  const sorted = [...peaks].sort((a, b) => a.freq - b.freq)
  return (
    <div className="motion-peaks">
      {sorted.map((p, i) => (
        <div key={i} className="motion-peak">
          <span className="n">{i + 1}</span>
          <span>
            <b className="num">{p.freq.toFixed(1)}</b> Hz
          </span>
          <span className="num text-[12.5px] text-ink-3">{p.zeta != null ? `ζ ${p.zeta.toFixed(3)}` : ''}</span>
          <span className={`a ${p.axis}`}>{p.axis.toUpperCase()}</span>
        </div>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- Shake&Tune tools

type ToolId = Exclude<MotionTool, 'live'>

export type ToolOptions = {
  axis: 'all' | 'x' | 'y'
  freqStart: number
  freqEnd: number
  accelPerHz: number
  size: number
  minSpeed: number
  maxSpeed: number
  speedIncrement: number
  accel: number
  zHeight: number
  mapSpeed: number
  mapAccel: number
}

export function defaultOptions(rt: Record<string, unknown> | undefined): ToolOptions {
  const n = (v: unknown, d: number) => (typeof v === 'number' && Number.isFinite(v) ? v : d)
  return {
    axis: 'all',
    freqStart: n(rt?.min_freq, 5),
    freqEnd: n(rt?.max_freq, 133.33),
    accelPerHz: n(rt?.accel_per_hz, 75),
    size: 100,
    minSpeed: 2,
    maxSpeed: 200,
    speedIncrement: 2,
    accel: 3000,
    zHeight: 20,
    mapSpeed: 80,
    mapAccel: 1500,
  }
}

/** A number typed in place with its unit after it, kept within bounds; it takes effect on Enter or leaving the field. */
function NumField({ label, value, onChange, unit, min, max, digits = 0, wide }: { label: string; value: number; onChange: (v: number) => void; unit?: string; min: number; max: number; digits?: number; wide?: boolean }) {
  const [draft, setDraft] = useState<string | null>(null)
  const commit = () => {
    if (draft == null) return
    const v = Number(draft.replace(',', '.'))
    setDraft(null)
    if (draft.trim() !== '' && Number.isFinite(v)) onChange(Math.min(max, Math.max(min, v)))
  }
  const shown = Number(value.toFixed(digits)).toString()
  return (
    <label className={`grid min-w-0 gap-[5px] text-[12.5px] font-[650] text-ink-3 ${wide ? 'col-span-2' : ''}`}>
      {label}
      <span className="motion-num">
        <input
          className="field num"
          inputMode="decimal"
          value={draft ?? shown}
          onFocus={(e) => (setDraft(shown), e.target.select())}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
            if (e.key === 'Escape') (setDraft(null), (e.target as HTMLInputElement).blur())
          }}
        />
        {unit && <span>{unit}</span>}
      </span>
    </label>
  )
}

export function toolCommand(tool: ToolId, o: ToolOptions): string {
  switch (tool) {
    case 'input_shaper':
      return shaperCommand({ axis: o.axis, freqStart: o.freqStart, freqEnd: o.freqEnd, accelPerHz: o.accelPerHz, maxSmoothing: null })
    case 'belts':
      return beltsCommand({ freqStart: o.freqStart, freqEnd: o.freqEnd, accelPerHz: o.accelPerHz })
    case 'vibrations':
      return vibrationsCommand({ size: o.size, minSpeed: o.minSpeed, maxSpeed: o.maxSpeed, speedIncrement: o.speedIncrement, accel: o.accel, zHeight: o.zHeight })
    case 'axes_map':
      return axesMapCommand({ speed: o.mapSpeed, accel: o.mapAccel, zHeight: o.zHeight })
  }
}

function moves(tool: ToolId, o: ToolOptions): string {
  switch (tool) {
    case 'input_shaper':
      return t('tune.shaketune.moves_input_shaper', { axes: o.axis === 'all' ? t('motion.tool_options.axes_both') : o.axis.toUpperCase() })
    case 'belts':
      return t('tune.shaketune.moves_belts')
    case 'vibrations':
      return t('tune.shaketune.moves_vibrations', { count: vibrationsSpeedCount(o), size: o.size, z: o.zHeight })
    case 'axes_map':
      return t('tune.shaketune.moves_axes_map', { z: o.zHeight })
  }
}

/** The sweep Run starts, for its progress. */
export const runPlan = (tool: ToolId, o: ToolOptions): RunPlan => ({
  from: o.freqStart,
  to: o.freqEnd,
  parts: tool === 'input_shaper' ? (o.axis === 'all' ? ['X', 'Y'] : [o.axis.toUpperCase()]) : tool === 'belts' ? ['A', 'B'] : [],
})

export function ToolInspector({
  tool,
  status,
  progress,
  options,
  setOptions,
  block,
  homed,
  opened,
  onOpen,
  onNewest,
  onRun,
}: {
  tool: ToolId
  status: ShakeTuneStatus
  progress: RunProgress | null
  options: ToolOptions
  setOptions: (o: ToolOptions) => void
  block: string | null
  homed: boolean
  opened: string | null
  onOpen: (path: string) => void
  onNewest: (tool: ToolId, path: string) => void
  onRun: (plan: RunPlan) => void
}) {
  const o = options
  const set = <K extends keyof ToolOptions>(k: K) => (v: ToolOptions[K]) => setOptions({ ...o, [k]: v })
  const running = status.active && status.tool === tool
  const run = async () => {
    const ok = await confirm({
      title: t('motion.tool_options.confirm_title', { tool: toolName(tool) }),
      body: (
        <div className="grid gap-2">
          <p className="m-0 font-semibold text-ink">{t('motion.tool_options.confirm_empty')}</p>
          <p className="m-0">{homed ? moves(tool, o) : t('tune.shaketune.homes_first', { moves: moves(tool, o) })}</p>
        </div>
      ),
      confirm: tool === 'input_shaper' ? t('motion.tool_options.calibrate') : t('motion.tool_options.run'),
    })
    if (!ok) return
    onRun(runPlan(tool, o))
    send(`${homed ? '' : 'G28\n'}${toolCommand(tool, o)}`)
  }
  const freqFields = (
    <div className="grid grid-cols-2 gap-2">
      <NumField label={t('tune.shaketune.freq_start')} value={o.freqStart} onChange={set('freqStart')} unit="Hz" min={1} max={o.freqEnd - 1} digits={1} />
      <NumField label={t('tune.shaketune.freq_end')} value={o.freqEnd} onChange={set('freqEnd')} unit="Hz" min={o.freqStart + 1} max={400} digits={1} />
      <NumField label={t('tune.shaketune.accel_per_hz')} value={o.accelPerHz} onChange={set('accelPerHz')} min={10} max={300} wide />
    </div>
  )
  return (
    <>
      <Head tool={tool} />
      {tool === 'input_shaper' && (
        <>
          <Label>{t('tune.shaketune.axis')}</Label>
          <Choices
            value={o.axis}
            onChange={set('axis')}
            options={[
              { value: 'x', label: 'X' },
              { value: 'y', label: 'Y' },
              { value: 'all', label: t('motion.tool_options.both') },
            ]}
          />
          {freqFields}
        </>
      )}
      {tool === 'belts' && freqFields}
      {tool === 'vibrations' && (
        <div className="grid grid-cols-2 gap-2">
          <NumField label={t('tune.shaketune.min_speed')} value={o.minSpeed} onChange={set('minSpeed')} unit="mm/s" min={1} max={o.maxSpeed - 1} />
          <NumField label={t('tune.shaketune.max_speed')} value={o.maxSpeed} onChange={set('maxSpeed')} unit="mm/s" min={o.minSpeed + 1} max={600} />
          <NumField label={t('tune.shaketune.speed_increment')} value={o.speedIncrement} onChange={set('speedIncrement')} unit="mm/s" min={1} max={20} />
          <NumField label={t('tune.shaketune.size')} value={o.size} onChange={set('size')} unit="mm" min={50} max={300} />
          <NumField label={t('tune.shaketune.accel')} value={o.accel} onChange={set('accel')} unit="mm/s²" min={100} max={20000} />
          <NumField label={t('tune.shaketune.z_height')} value={o.zHeight} onChange={set('zHeight')} unit="mm" min={1} max={200} />
        </div>
      )}
      {tool === 'axes_map' && (
        <div className="grid grid-cols-2 gap-2">
          <NumField label={t('tune.shaketune.speed')} value={o.mapSpeed} onChange={set('mapSpeed')} unit="mm/s" min={20} max={300} />
          <NumField label={t('tune.shaketune.accel')} value={o.mapAccel} onChange={set('mapAccel')} unit="mm/s²" min={100} max={10000} />
          <NumField label={t('tune.shaketune.z_height')} value={o.zHeight} onChange={set('zHeight')} unit="mm" min={1} max={200} />
        </div>
      )}
      {running && progress ? (
        <div className="grid gap-2" aria-live="polite">
          <div className={`motion-bar ${progress.fraction == null ? 'busy' : ''}`}>
            <i style={{ width: `${(progress.fraction ?? 0) * 100}%` }} />
          </div>
          <div className="flex flex-wrap items-baseline gap-x-2 text-[12.5px]">
            <span className="font-semibold text-accent-ink">{progress.what}</span>
            <span className="num ml-auto text-ink-3">{progress.detail}</span>
          </div>
        </div>
      ) : (
        <button type="button" className="btn btn-primary btn-lg" disabled={!!block} onClick={run}>
          <Play size={16} /> {tool === 'input_shaper' ? t('motion.tool_options.calibrate') : t('motion.tool_options.run')}
        </button>
      )}
      {!running && block && <div className="-mt-1 text-[12.5px] text-ink-3">{block}</div>}
      {!running && status.lastError && status.tool === tool && <div className="tone-warn rounded-lg px-3 py-2 text-[12.5px] text-ink">{status.lastError}</div>}
      <Saved tool={tool} />
      <ResultList tool={tool} opened={opened} onOpen={onOpen} onNewest={onNewest} />
    </>
  )
}

function Saved({ tool }: { tool: ToolId }) {
  const settings = usePrinter((s) => s.settings)
  const cf = useObject('configfile')
  const chip = (settings.resonance_tester as Record<string, unknown> | undefined)?.accel_chip
  if (tool === 'input_shaper') {
    const cfg = settings.input_shaper as Record<string, unknown> | undefined
    const pending = ((cf.save_config_pending_items as Record<string, Record<string, string>> | undefined) ?? {}).input_shaper
    return (
      <>
        <Sep />
        <Label>{t('motion.saved.title')}</Label>
        {(['x', 'y'] as const).map((a) => {
          const s = savedShaper(cfg, a)
          const p = pending && (pending[`shaper_type_${a}`] || pending[`shaper_freq_${a}`])
          return (
            <div key={a} className="tile">
              <span className="section-label">{a.toUpperCase()}</span>
              {s ? (
                <span className="v num">
                  {s.type} {s.freq.toFixed(1)} <small>Hz</small>
                </span>
              ) : (
                <span className="v text-ink-3">{t('common.off')}</span>
              )}
              {p && <span className="text-[12px] font-semibold text-accent-ink">{t('motion.saved.pending', { type: String(pending[`shaper_type_${a}`] ?? s?.type ?? '').toUpperCase(), freq: Number(pending[`shaper_freq_${a}`] ?? s?.freq ?? 0).toFixed(1) })}</span>}
            </div>
          )
        })}
      </>
    )
  }
  if (tool === 'axes_map' && typeof chip === 'string') {
    const section = settings[chip] as Record<string, unknown> | undefined
    const map = typeof section?.axes_map === 'string' ? compactAxesMap(section.axes_map).split(',').join(', ') : 'x, y, z'
    return (
      <>
        <Sep />
        <Label>{t('motion.saved.title')}</Label>
        <div className="tile">
          {/* i18n-ignore: Klipper's option name */}
          <span className="section-label">axes_map</span>
          <span className="v num">{map}</span>
        </div>
      </>
    )
  }
  return null
}

function ResultList({ tool, opened, onOpen, onNewest }: { tool: ToolId; opened: string | null; onOpen: (path: string) => void; onNewest: (tool: ToolId, path: string) => void }) {
  const { entries, loading } = useResults(tool)
  const newest = entries[0]?.path
  useEffect(() => {
    if (newest) onNewest(tool, newest)
  }, [tool, newest, onNewest])
  return (
    <>
      <Sep />
      <Label>{t('motion.results')}</Label>
      {loading ? <Spinner /> : entries.length ? <ResultRows entries={entries} opened={opened} onOpen={onOpen} /> : <div className="text-[12.5px] text-ink-3">{t('tune.shaketune.no_results')}</div>}
    </>
  )
}

function ResultRows({ entries, opened, onOpen }: { entries: ResultEntry[]; opened: string | null; onOpen: (path: string) => void }) {
  return (
    <div className="grid gap-1">
      {entries.map((e) => (
        <button key={e.path} type="button" className={`motion-result-row ${opened === e.path ? 'on' : ''}`} onClick={() => onOpen(e.path)}>
          <span className="num">{fmtDateTime(e.time / 1000)}</span>
          {e.label && <small>{e.label}</small>}
        </button>
      ))}
    </div>
  )
}

/**
 * EXCITATE_AXIS_AT_FREQ's past results. Shake replaces the tool, so it has no place on the rail, but what it saved
 * stays readable from Live; the section shows only when there are some.
 */
function ExcitationResults({ opened, onOpen }: { opened: string | null; onOpen: (path: string) => void }) {
  const { entries } = useResults('static_freq')
  if (!entries.length) return null
  return (
    <>
      <Sep />
      <Label>{t('tune.shaketune.tool.static_freq')}</Label>
      <ResultRows entries={entries} opened={opened} onOpen={onOpen} />
    </>
  )
}
