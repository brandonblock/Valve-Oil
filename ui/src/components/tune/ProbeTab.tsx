import { useMemo, useState } from 'react'
import { Crosshair, Hand, RefreshCw, Ruler } from 'lucide-react'
import { Card, Field, Spinner, Stepper, confirm } from '../ui'
import { attempt } from '../toast'
import { client, useHasCommand, useObject, usePrinter } from '../../state/printer'
import { send } from '../control/common'
import { useStore } from '../../lib/store'
import { calibrationLog } from './calibration-log'
import { lastProbeAccuracy } from './calibrate'
import { Banner, Stat, usePrinterFlags } from './common'
import { ProbeSamplesChart } from './ProbeSamplesChart'
import { TuneCamera, useTuneCamera } from './TuneCamera'
import { locale, t, type MessageKey } from '../../i18n'
import { HelpTip } from './HelpTip'

/** Tune's Probe tab: probe accuracy, the load-cell check and endstops, with the camera in a column of its own. */
export function ProbeTab() {
  const probeAccuracy = useHasCommand('PROBE_ACCURACY')
  const centerAccuracy = useHasCommand('VO_PROBE_ACCURACY_CENTER')
  const accuracy = probeAccuracy || centerAccuracy
  const loadCell = useHasCommand('VO_TEST_PROBE')
  const camera = !!useTuneCamera()
  // Wide, the camera takes the right column and stays in view; narrower, it goes on top and the cards follow.
  return (
    <div className={`grid items-start gap-3.5 ${camera ? 'xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]' : ''}`}>
      {camera && (
        <div className="min-w-0 xl:sticky xl:top-3 xl:col-start-2 xl:row-start-1">
          <TuneCamera card tall />
        </div>
      )}
      <div className="grid min-w-0 content-start gap-3.5 xl:col-start-1 xl:row-start-1">
        {accuracy && <ProbeAccuracyCard />}
        <div className={`grid gap-3.5 ${loadCell ? 'md:grid-cols-2' : ''}`}>
          {loadCell && <LoadCellCard />}
          <EndstopsCard />
        </div>
      </div>
    </div>
  )
}

function ProbeAccuracyCard() {
  const { busy, homed } = usePrinterFlags()
  const log = useStore(calibrationLog, (l) => l)
  const acc = useMemo(() => lastProbeAccuracy(log), [log])
  const [samples, setSamples] = useState(20)
  const center = useHasCommand('VO_PROBE_ACCURACY_CENTER')
  const stats = [
    [t('tune.shared.range'), acc?.range],
    [t('tune.shared.deviation'), acc?.deviation],
    [t('tune.shared.average'), acc?.average],
    [t('tune.shared.median'), acc?.median],
    [t('tune.shared.lowest'), acc?.minimum],
    [t('tune.shared.highest'), acc?.maximum],
  ] as const
  const aside = acc
    ? [acc.samples != null ? t('tune.calibrate.samples_count', { count: acc.samples }) : null, acc.at, new Date(acc.time).toLocaleTimeString(locale(), { hour: 'numeric', minute: '2-digit' })].filter(Boolean).join(' · ')
    : undefined
  return (
    <Card title={t('tune.calibrate.probe_accuracy')} icon={<Ruler size={14} />} help={<HelpTip topic="probe_accuracy" />} aside={aside}>
      <div className="flex flex-wrap items-end gap-2.5">
        <Field label={t('tune.calibrate.samples')} className="w-[150px] gap-1">
          <Stepper value={samples} onChange={setSamples} min={2} max={100} step={5} label={t('tune.calibrate.samples')} />
        </Field>
        <span className="flex-1" />
        {center ? (
          <button className="btn btn-primary" disabled={busy} onClick={() => send(`VO_PROBE_ACCURACY_CENTER SAMPLES=${samples}`)}>
            {t('tune.calibrate.run_center')}
          </button>
        ) : (
          <button className="btn btn-primary" disabled={busy || !homed} onClick={() => send(`PROBE_ACCURACY SAMPLES=${samples}`)}>
            {t('tune.calibrate.run_here')}
          </button>
        )}
      </div>
      {acc?.points.length ? (
        <div className="mt-3">
          <ProbeSamplesChart points={acc.points} />
        </div>
      ) : (
        !acc && <div className="mt-3 grid h-[260px] place-items-center rounded-xl bg-field text-[13px] text-ink-3 shadow-[0_0_0_1px_var(--line)]">{t('tune.calibrate.no_run')}</div>
      )}
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3 2xl:grid-cols-6">
        {stats.map(([label, v], i) => (
          <Stat key={label} label={label} value={v == null ? '—' : v.toFixed(4)} unit="mm" hot={acc != null && i === 0} />
        ))}
      </div>
    </Card>
  )
}

function EndstopsCard() {
  const last = useObject('query_endstops').last_query as Record<string, string | number> | undefined
  const [queried, setQueried] = useState<Record<string, string> | null>(null)
  const [loading, setLoading] = useState(false)
  const states = queried ?? (last && Object.keys(last).length ? Object.fromEntries(Object.entries(last).map(([k, v]) => [k, v === 1 || v === 'TRIGGERED' ? 'TRIGGERED' : 'open'])) : null)
  const refresh = async () => {
    setLoading(true)
    const r = await attempt(() => client.call<Record<string, string>>('printer.query_endstops.status'))
    setLoading(false)
    if (r) setQueried(r)
  }
  return (
    <Card
      title={t('tune.calibrate.endstops')}
      icon={<Crosshair size={14} />}
      help={<HelpTip topic="endstops" />}
      aside={
        <button className="iconbtn" onClick={refresh} disabled={loading} title={t('tune.calibrate.refresh')} aria-label={t('tune.calibrate.refresh_endstops')}>
          {loading ? <Spinner size={15} /> : <RefreshCw size={15} />}
        </button>
      }
    >
      <div className="grid grid-cols-3 gap-2">
        {Object.keys(states ?? { x: '', y: '', z: '' })
          .sort()
          .map((k) => {
            const state = states?.[k]
            const on = state?.toUpperCase() === 'TRIGGERED'
            return (
              <div key={k} className="flex items-center justify-between gap-2 rounded-[10px] bg-inset px-2.5 py-2">
                <b className="text-[13px]">{k.toUpperCase()}</b>
                <span className={`pill ${on ? 'tone-warn' : 'tone-muted'}`}>{state == null ? '—' : on ? t('tune.calibrate.triggered') : t('tune.calibrate.open')}</span>
              </div>
            )
          })}
      </div>
    </Card>
  )
}

const LOAD_CELL_RESULTS: Record<string, { key: MessageKey; tone: string }> = {
  RESPONSE_DETECTED: { key: 'tune.load_cell.result_ok', tone: 'tone-good' },
  NO_RELIABLE_RESPONSE: { key: 'tune.load_cell.result_bad', tone: 'tone-bad' },
  INCONCLUSIVE: { key: 'tune.load_cell.result_unclear', tone: 'tone-warn' },
}

/** VO_TEST_PROBE: a guided, motion-free check that the nozzle load cell responds to light pressure. */
function LoadCellCard() {
  const test = useObject('vo_probe_test')
  const { busy } = usePrinterFlags()
  const last = usePrinter((s) => {
    for (let i = s.console.length - 1; i >= 0; i--) if (s.console[i].kind === 'response') return s.console[i].text.replace(/^\/\/\s?/, '')
    return ''
  })
  const active = !!test.active
  const result = LOAD_CELL_RESULTS[test.result as string]
  const metrics = test.metrics as Record<string, number> | undefined
  const start = async () => {
    if (
      await confirm({
        title: t('tune.load_cell.title'),
        body: (
          <div className="grid gap-2">
            <p className="m-0">{t('tune.load_cell.intro')}</p>
            <ul className="m-0 grid gap-1 pl-4">
              <li>{t('tune.load_cell.rule_idle')}</li>
              <li>{t('tune.load_cell.rule_reach')}</li>
              <li>{t('tune.load_cell.rule_prompts')}</li>
            </ul>
          </div>
        ),
        confirm: t('tune.load_cell.start'),
      })
    )
      send('VO_TEST_PROBE CONFIRM=1')
  }
  return (
    <Card title={t('tune.load_cell.title')} icon={<Hand size={14} />} help={<HelpTip topic="load_cell" />}>
      {active ? (
        <div className="grid justify-items-center gap-2 rounded-xl bg-accent-tint px-4 py-5 text-center">
          <Spinner size={20} />
          <div className="text-[22px] font-bold tracking-tight text-accent-ink">{last || t('tune.load_cell.measuring')}</div>
          <div className="text-[12.5px] text-ink-2">{t('tune.load_cell.press_hint')}</div>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <button className="btn btn-primary" disabled={busy} onClick={start}>
              {t('tune.load_cell.start')}
            </button>
            <span className="text-[12.5px] text-ink-3">{t('tune.load_cell.duration')}</span>
          </div>
          {result && (
            <div className={`${result.tone} mt-3 rounded-lg px-3 py-2.5`}>
              <div className="font-semibold">{String(test.result)}</div>
              <div className="text-ink">{t(result.key)}</div>
              {metrics && metrics.change != null && (
                <div className="num mt-1 text-[12px] text-ink-2">
                  {t('tune.load_cell.metrics', { change: Math.round(metrics.change), needed: Math.round(metrics.required_change), noise: Math.round(metrics.noise), release: Math.round(metrics.release_error) })}
                </div>
              )}
            </div>
          )}
        </>
      )}
      {result && !active && (
        <Banner small className="mt-2.5">
          {t('tune.load_cell.caution')}
        </Banner>
      )}
    </Card>
  )
}
