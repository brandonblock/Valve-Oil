// Shake&Tune on the Calibrate tab: starts Valve Oil's Shake&Tune tools, shows the one running, and lists and draws
// each tool's results from config/vo_shaketune/<tool>/.
import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, AudioWaveform, Download, FolderOpen, Play, Trash2 } from 'lucide-react'
import { Card, Choices, Empty, Field, Segmented, Spinner, Stepper, confirm } from '../ui'
import { attempt } from '../toast'
import { client, useObject, usePrinter } from '../../state/printer'
import { useDirectory } from '../../state/files'
import { send } from '../control/common'
import { Banner, usePrinterFlags } from './common'
import { fmtDateTime } from './bed-soak-format'
import { ShakeTuneResultView } from './ShakeTuneResults'
import {
  SHAKETUNE_ROOT,
  SHAKETUNE_TOOLS,
  axesMapCommand,
  beltsCommand,
  parseResult,
  resultEntries,
  resultTool,
  shakeTuneFolder,
  shakeTuneStatus,
  shaperCommand,
  staticCommand,
  vibrationsCommand,
  vibrationsSpeedCount,
  type ResultEntry,
  type ShakeTuneResult,
  type ShakeTuneTool,
} from './shaketune'
import { t, type MessageKey } from '../../i18n'

const toolName = (tool: ShakeTuneTool) => t(`tune.shaketune.tool.${tool}` as MessageKey)

async function readResult(path: string): Promise<ShakeTuneResult> {
  const r = await fetch(client.fileUrl(SHAKETUNE_ROOT, path), { cache: 'no-store' })
  if (!r.ok) throw new Error(t('tune.shaketune.read_failed', { status: r.status }))
  const parsed = parseResult(await r.json(), resultTool(path) ?? undefined)
  if (!parsed) throw new Error(t('tune.shaketune.not_a_result'))
  return parsed
}

/** Deletes a result through Moonraker's server.files.delete_file. */
const deleteResult = (path: string) => client.call('server.files.delete_file', { path: `${SHAKETUNE_ROOT}/${path}` })

export function ShakeTuneCard() {
  const status = shakeTuneStatus(useObject('vo_shaketune'))
  const { busy } = usePrinterFlags()
  const [tool, setTool] = useState<ShakeTuneTool>('input_shaper')
  const [opened, setOpened] = useState<{ path: string; result: ShakeTuneResult | null; error: string | null } | null>(null)

  const open = (path: string) => {
    setOpened({ path, result: null, error: null })
    readResult(path).then(
      (result) => setOpened((o) => (o?.path === path ? { path, result, error: null } : o)),
      (e: Error) => setOpened((o) => (o?.path === path ? { path, result: null, error: e.message } : o)),
    )
  }

  // A run that ends with a new result opens it.
  const seen = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    const last = status.lastResult
    if (seen.current === undefined) {
      seen.current = last
      return
    }
    if (last && last !== seen.current && !status.active) {
      const tl = resultTool(last)
      if (tl) setTool(tl)
      open(last)
    }
    seen.current = last
  }, [status.lastResult, status.active])

  return (
    <Card title={t('tune.shaketune.title')} icon={<AudioWaveform size={14} />}>
      {opened ? (
        <OpenedResult opened={opened} busy={busy || status.active} onBack={() => setOpened(null)} />
      ) : (
        <>
          <div className="-mx-1 overflow-x-auto px-1">
            <Segmented value={tool} onChange={setTool} label={t('tune.shaketune.tools')} options={SHAKETUNE_TOOLS.map((v) => ({ value: v, label: toolName(v) }))} />
          </div>
          {status.active ? <Running status={status} /> : <ToolForm tool={tool} />}
          {!status.active && status.lastError && <Banner>{status.lastError}</Banner>}
          <div className="sep my-3.5" />
          <ResultList tool={tool} onOpen={open} />
        </>
      )}
    </Card>
  )
}

function Running({ status }: { status: ReturnType<typeof shakeTuneStatus> }) {
  return (
    <div className="mt-3 grid justify-items-center gap-1.5 rounded-xl bg-accent-tint px-4 py-5 text-center">
      <Spinner size={20} />
      <div className="text-[17px] font-bold tracking-tight text-accent-ink">
        {status.tool ? toolName(status.tool) : t('tune.shaketune.title')}
        {' · '}
        {status.phase === 'analyzing' ? t('tune.shaketune.phase_analyzing') : t('tune.shaketune.phase_moving')}
      </div>
      {status.message && <div className="text-[12.5px] text-ink-2">{status.message}</div>}
    </div>
  )
}

/** The resonance tester's settings, for the forms' starting values. */
function useTesterDefaults() {
  const rt = (usePrinter((s) => s.settings.resonance_tester) ?? {}) as Record<string, unknown>
  const n = (v: unknown, d: number) => (typeof v === 'number' && Number.isFinite(v) ? v : d)
  return { minFreq: n(rt.min_freq, 5), maxFreq: n(rt.max_freq, 133.33), accelPerHz: n(rt.accel_per_hz, 75) }
}

function ToolForm({ tool }: { tool: ShakeTuneTool }) {
  const { busy, homed } = usePrinterFlags()
  const d = useTesterDefaults()
  const [axis, setAxis] = useState<'all' | 'x' | 'y'>('all')
  const [freqStart, setFreqStart] = useState(d.minFreq)
  const [freqEnd, setFreqEnd] = useState(d.maxFreq)
  const [accelPerHz, setAccelPerHz] = useState(d.accelPerHz)
  const [size, setSize] = useState(100)
  const [minSpeed, setMinSpeed] = useState(2)
  const [maxSpeed, setMaxSpeed] = useState(200)
  const [speedIncrement, setSpeedIncrement] = useState(2)
  const [accel, setAccel] = useState(3000)
  const [zHeight, setZHeight] = useState(20)
  const [mapSpeed, setMapSpeed] = useState(80)
  const [mapAccel, setMapAccel] = useState(1500)
  const [staticAxis, setStaticAxis] = useState<'x' | 'y' | 'a' | 'b'>('x')
  const [frequency, setFrequency] = useState(25)
  const [duration, setDuration] = useState(30)

  const command = (): string => {
    switch (tool) {
      case 'input_shaper':
        return shaperCommand({ axis, freqStart, freqEnd, accelPerHz, maxSmoothing: null })
      case 'belts':
        return beltsCommand({ freqStart, freqEnd, accelPerHz })
      case 'vibrations':
        return vibrationsCommand({ size, minSpeed, maxSpeed, speedIncrement, accel, zHeight })
      case 'axes_map':
        return axesMapCommand({ speed: mapSpeed, accel: mapAccel, zHeight })
      case 'static_freq':
        return staticCommand({ axis: staticAxis, frequency, duration, accelPerHz })
    }
  }
  const moves = (): string => {
    switch (tool) {
      case 'input_shaper':
        return t('tune.shaketune.moves_input_shaper', { axes: axis === 'all' ? t('tune.shaper.axes_both') : axis.toUpperCase() })
      case 'belts':
        return t('tune.shaketune.moves_belts')
      case 'vibrations':
        return t('tune.shaketune.moves_vibrations', { count: vibrationsSpeedCount({ minSpeed, maxSpeed, speedIncrement }), size, z: zHeight })
      case 'axes_map':
        return t('tune.shaketune.moves_axes_map', { z: zHeight })
      case 'static_freq':
        return t('tune.shaketune.moves_static', { axis: staticAxis.toUpperCase(), freq: frequency, seconds: duration })
    }
  }
  const start = async () => {
    if (
      await confirm({
        title: t('tune.shaketune.confirm_title', { tool: toolName(tool) }),
        body: (
          <div className="grid gap-2">
            <p className="m-0 font-semibold text-ink">{t('tune.shaper.confirm_empty')}</p>
            <p className="m-0">{homed ? moves() : t('tune.shaketune.homes_first', { moves: moves() })}</p>
          </div>
        ),
        confirm: t('tune.shaketune.start'),
      })
    )
      send(`${homed ? '' : 'G28\n'}${command()}`)
  }
  const freqFields = (
    <>
      <Field label={t('tune.shaketune.freq_start')} className="gap-1">
        <Stepper value={freqStart} onChange={setFreqStart} min={1} max={freqEnd - 1} step={1} digits={0} unit="Hz" label={t('tune.shaketune.freq_start')} />
      </Field>
      <Field label={t('tune.shaketune.freq_end')} className="gap-1">
        <Stepper value={freqEnd} onChange={setFreqEnd} min={freqStart + 1} max={300} step={5} digits={1} unit="Hz" label={t('tune.shaketune.freq_end')} />
      </Field>
      <Field label={t('tune.shaketune.accel_per_hz')} className="gap-1">
        <Stepper value={accelPerHz} onChange={setAccelPerHz} min={10} max={300} step={5} label={t('tune.shaketune.accel_per_hz')} />
      </Field>
    </>
  )
  return (
    <div className="mt-3 grid gap-3">
      <p className="m-0 text-[12.5px] text-ink-3">{t(`tune.shaketune.about.${tool}` as MessageKey)}</p>
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 xl:grid-cols-3">
        {tool === 'input_shaper' && (
          <>
            <Field label={t('tune.shaketune.axis')} className="gap-1">
              <Choices
                value={axis}
                onChange={setAxis}
                options={[
                  { value: 'all', label: t('tune.shaper.both_axes') },
                  { value: 'x', label: 'X' },
                  { value: 'y', label: 'Y' },
                ]}
              />
            </Field>
            {freqFields}
          </>
        )}
        {tool === 'belts' && freqFields}
        {tool === 'vibrations' && (
          <>
            <Field label={t('tune.shaketune.size')} className="gap-1">
              <Stepper value={size} onChange={setSize} min={50} max={300} step={10} unit="mm" label={t('tune.shaketune.size')} />
            </Field>
            <Field label={t('tune.shaketune.min_speed')} className="gap-1">
              <Stepper value={minSpeed} onChange={setMinSpeed} min={1} max={maxSpeed - 1} step={5} unit="mm/s" label={t('tune.shaketune.min_speed')} />
            </Field>
            <Field label={t('tune.shaketune.max_speed')} className="gap-1">
              <Stepper value={maxSpeed} onChange={setMaxSpeed} min={Math.max(10, minSpeed + 1)} max={600} step={10} unit="mm/s" label={t('tune.shaketune.max_speed')} />
            </Field>
            <Field label={t('tune.shaketune.speed_increment')} className="gap-1">
              <Stepper value={speedIncrement} onChange={setSpeedIncrement} min={1} max={20} step={1} unit="mm/s" label={t('tune.shaketune.speed_increment')} />
            </Field>
            <Field label={t('tune.shaketune.accel')} className="gap-1">
              <Stepper value={accel} onChange={setAccel} min={100} max={20000} step={500} unit="mm/s²" label={t('tune.shaketune.accel')} />
            </Field>
            <Field label={t('tune.shaketune.z_height')} className="gap-1">
              <Stepper value={zHeight} onChange={setZHeight} min={1} max={200} step={5} unit="mm" label={t('tune.shaketune.z_height')} />
            </Field>
          </>
        )}
        {tool === 'axes_map' && (
          <>
            <Field label={t('tune.shaketune.speed')} className="gap-1">
              <Stepper value={mapSpeed} onChange={setMapSpeed} min={20} max={300} step={10} unit="mm/s" label={t('tune.shaketune.speed')} />
            </Field>
            <Field label={t('tune.shaketune.accel')} className="gap-1">
              <Stepper value={mapAccel} onChange={setMapAccel} min={100} max={10000} step={100} unit="mm/s²" label={t('tune.shaketune.accel')} />
            </Field>
            <Field label={t('tune.shaketune.z_height')} className="gap-1">
              <Stepper value={zHeight} onChange={setZHeight} min={1} max={200} step={5} unit="mm" label={t('tune.shaketune.z_height')} />
            </Field>
          </>
        )}
        {tool === 'static_freq' && (
          <>
            <Field label={t('tune.shaketune.axis')} className="gap-1">
              <Choices
                value={staticAxis}
                onChange={setStaticAxis}
                options={[
                  { value: 'x', label: 'X' },
                  { value: 'y', label: 'Y' },
                  { value: 'a', label: t('tune.shaketune.belt', { name: 'A' }) },
                  { value: 'b', label: t('tune.shaketune.belt', { name: 'B' }) },
                ]}
              />
            </Field>
            <Field label={t('tune.shaketune.frequency')} className="gap-1">
              <Stepper value={frequency} onChange={setFrequency} min={1} max={300} step={1} digits={1} unit="Hz" label={t('tune.shaketune.frequency')} />
            </Field>
            <Field label={t('tune.shaketune.duration')} className="gap-1">
              <Stepper value={duration} onChange={setDuration} min={1} max={600} step={5} unit="s" label={t('tune.shaketune.duration')} />
            </Field>
            <Field label={t('tune.shaketune.accel_per_hz')} className="gap-1">
              <Stepper value={accelPerHz} onChange={setAccelPerHz} min={10} max={300} step={5} label={t('tune.shaketune.accel_per_hz')} />
            </Field>
          </>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex-1" />
        <button className="btn btn-primary" disabled={busy} onClick={start}>
          <Play size={15} /> {t('tune.shaketune.start')}
        </button>
      </div>
      <Banner small className="mt-0">
        {t('tune.shaper.empty_bed')}
      </Banner>
    </div>
  )
}

function ResultList({ tool, onOpen }: { tool: ShakeTuneTool; onOpen: (path: string) => void }) {
  const folder = shakeTuneFolder(tool)
  const { dir, loading } = useDirectory(SHAKETUNE_ROOT, folder)
  const entries: ResultEntry[] = resultEntries(
    tool,
    (dir?.files ?? []).map((f) => ({ filename: f.name, modified: f.modified })),
  )
  const remove = async (e: ResultEntry) => {
    if (await confirm({ title: t('tune.shaketune.delete_title'), body: t('tune.shaketune.delete_body', { name: e.filename }), confirm: t('common.delete'), danger: true })) await attempt(() => deleteResult(e.path))
  }
  return (
    <div className="grid gap-2">
      <span className="section-label">{t('tune.shaketune.results', { tool: toolName(tool) })}</span>
      {loading && !dir ? (
        <Spinner />
      ) : entries.length ? (
        <div className="-mx-2 overflow-x-auto">
          <table className="table text-[12.5px]">
            <tbody>
              {entries.map((e) => (
                <tr key={e.path}>
                  <td className="whitespace-nowrap">
                    <button type="button" className="text-left font-semibold hover:underline" onClick={() => onOpen(e.path)}>
                      {fmtDateTime(e.time / 1000)}
                    </button>
                    {e.label && <span className="ml-2 text-ink-3">{e.label}</span>}
                  </td>
                  <td className="text-right whitespace-nowrap">
                    <button className="iconbtn inline-grid text-accent-ink!" title={t('tune.shaketune.open')} aria-label={t('tune.shaketune.open_named', { name: e.filename })} onClick={() => onOpen(e.path)}>
                      <FolderOpen size={15} />
                    </button>
                    <a className="iconbtn inline-grid" href={client.fileUrl(SHAKETUNE_ROOT, e.path)} download={e.filename} title={t('tune.shared.download')} aria-label={t('tune.shaketune.download_named', { name: e.filename })}>
                      <Download size={15} />
                    </a>
                    <button className="iconbtn inline-grid" title={t('common.delete')} aria-label={t('tune.shaketune.delete_named', { name: e.filename })} onClick={() => remove(e)}>
                      <Trash2 size={15} />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <Empty>{t('tune.shaketune.no_results')}</Empty>
      )}
    </div>
  )
}

function OpenedResult({ opened, busy, onBack }: { opened: { path: string; result: ShakeTuneResult | null; error: string | null }; busy: boolean; onBack: () => void }) {
  const tool = opened.result?.tool ?? resultTool(opened.path)
  const filename = opened.path.split('/').pop() ?? opened.path
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="btn btn-sm btn-ghost" onClick={onBack}>
          <ArrowLeft size={14} /> {t('tune.shaketune.back')}
        </button>
        <span className="font-semibold">{tool ? toolName(tool) : ''}</span>
        <span className="text-[12px] text-ink-3">{filename}</span>
        <span className="flex-1" />
        <a className="iconbtn inline-grid" href={client.fileUrl(SHAKETUNE_ROOT, opened.path)} download={filename} title={t('tune.shared.download')} aria-label={t('tune.shaketune.download_named', { name: filename })}>
          <Download size={15} />
        </a>
      </div>
      {opened.error ? <Banner>{opened.error}</Banner> : opened.result ? <ShakeTuneResultView result={opened.result} busy={busy} /> : <Spinner />}
    </div>
  )
}
