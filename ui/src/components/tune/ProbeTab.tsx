import { useMemo, useState } from 'react'
import { Crosshair, Hand, RefreshCw, Ruler, Target } from 'lucide-react'
import { Card, Empty, Field, Spinner, Stepper, confirm } from '../ui'
import { attempt } from '../toast'
import { client, useHasCommand, useObject, usePrinter } from '../../state/printer'
import { send } from '../control/common'
import { useStore } from '../../lib/store'
import { reopenHelper } from './HelperDialogs'
import { calibrationLog } from './calibration-log'
import { lastProbeAccuracy } from './calibrate'
import { Banner, Stat, usePrinterFlags } from './common'
import { TuneCamera } from './TuneCamera'
import { locale, t, type MessageKey } from '../../i18n'
import { HelpTip } from './HelpTip'

/** Tune's Probe tab: probe accuracy, Z offset, the load-cell check and endstops. */
export function ProbeTab() {
  const probeAccuracy = useHasCommand('PROBE_ACCURACY')
  const centerAccuracy = useHasCommand('VO_PROBE_ACCURACY_CENTER')
  const probeCalibrate = useHasCommand('PROBE_CALIBRATE')
  const endstopCalibrate = useHasCommand('Z_ENDSTOP_CALIBRATE')
  const loadCell = useHasCommand('VO_TEST_PROBE')
  const accuracy = probeAccuracy || centerAccuracy
  const zOffset = probeCalibrate || endstopCalibrate
  // Two columns put the load cell under probe accuracy, beside Z offset and endstops. Three give each its own.
  return (
    <div className="grid items-start gap-3.5 lg:grid-cols-2 2xl:grid-cols-3">
      {accuracy && (
        <div className="min-w-0 lg:col-start-1 lg:row-start-1">
          <ProbeAccuracyCard />
        </div>
      )}
      <div className="grid min-w-0 content-start gap-3.5 lg:col-start-2 lg:row-span-2 lg:row-start-1 2xl:row-span-1">
        <TuneCamera card />
        {zOffset && <ZOffsetCard />}
        <EndstopsCard />
      </div>
      {loadCell && (
        <div className={`min-w-0 lg:col-start-1 2xl:col-start-3 2xl:row-start-1 ${accuracy ? 'lg:row-start-2' : 'lg:row-start-1'}`}>
          <LoadCellCard />
        </div>
      )}
    </div>
  )
}

function ProbeAccuracyCard() {
  const { busy, homed } = usePrinterFlags()
  const log = useStore(calibrationLog, (l) => l)
  const acc = useMemo(() => lastProbeAccuracy(log), [log])
  const [samples, setSamples] = useState(20)
  const center = useHasCommand('VO_PROBE_ACCURACY_CENTER')
  return (
    <Card title={t('tune.calibrate.probe_accuracy')} icon={<Ruler size={14} />} help={<HelpTip topic="probe_accuracy" />}>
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
      <p className="mt-2 mb-0 text-[12.5px] text-ink-3">
        {center ? t('tune.calibrate.accuracy_hint_center') : t('tune.calibrate.accuracy_hint_here')}
      </p>
      {acc ? (
        <>
          <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
            {([[t('tune.shared.range'), acc.range], [t('tune.shared.deviation'), acc.deviation], [t('tune.shared.average'), acc.average], [t('tune.shared.median'), acc.median], [t('tune.shared.lowest'), acc.minimum], [t('tune.shared.highest'), acc.maximum]] as const).map(([label, v], i) => (
              <Stat key={label} label={label} value={v.toFixed(4)} unit="mm" hot={i === 0} />
            ))}
          </div>
          <div className="mt-1.5 text-[12px] text-ink-3">
            {[acc.samples != null ? t('tune.calibrate.samples_count', { count: acc.samples }) : null, acc.at, new Date(acc.time).toLocaleTimeString(locale(), { hour: 'numeric', minute: '2-digit' })].filter(Boolean).join(' · ')}
          </div>
        </>
      ) : null}
    </Card>
  )
}

/** Klipper's probe sections that carry a z_offset, as the pending-save notice names them. */
const PROBE_SECTIONS = ['probe', 'probe_air', 'bltouch']

function ZOffsetCard() {
  const { busy, homed } = usePrinterFlags()
  const settings = usePrinter((s) => s.settings)
  const cf = useObject('configfile')
  const probeCalibrate = useHasCommand('PROBE_CALIBRATE')
  const endstopCalibrate = useHasCommand('Z_ENDSTOP_CALIBRATE')
  const manual = !!useObject('manual_probe').is_active
  const section = PROBE_SECTIONS.find((k) => settings[k]?.z_offset != null)
  const saved = section ? Number(settings[section].z_offset) : null
  const pendingItems = (cf.save_config_pending_items as Record<string, Record<string, string>> | undefined) ?? {}
  const pending = section && pendingItems[section]?.z_offset != null ? Number(pendingItems[section].z_offset) : null
  return (
    <Card title={t('tune.calibrate.z_offset')} icon={<Target size={14} />} help={<HelpTip topic="z_offset" />}>
      {saved != null && (
        <div className="mb-3 grid grid-cols-2 gap-2">
          <Stat label={t('tune.probe.saved')} value={saved.toFixed(3)} unit="mm" />
          {pending != null && <Stat label={t('tune.probe.new')} value={pending.toFixed(3)} unit="mm" hot />}
        </div>
      )}
      {probeCalibrate && <p className="mt-0 mb-2.5 text-[12.5px] text-ink-3">{t('tune.calibrate.z_offset_hint')}</p>}
      <div className="flex flex-wrap gap-2">
        {probeCalibrate && (
          <button className="btn" disabled={busy || !homed || manual} title={homed ? undefined : t('tune.shared.home_first')} onClick={() => send('PROBE_CALIBRATE')}>
            {t('tune.calibrate.probe_calibrate')}
          </button>
        )}
        {endstopCalibrate && (
          <button className="btn" disabled={busy || !homed || manual} onClick={() => send('Z_ENDSTOP_CALIBRATE')}>
            {t('tune.calibrate.z_endstop_calibrate')}
          </button>
        )}
        {manual && (
          <button className="btn btn-primary" onClick={() => reopenHelper('manual')}>
            {t('tune.shared.manual_probe')}
          </button>
        )}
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
      {states ? (
        <div className="grid gap-1.5">
          {Object.keys(states)
            .sort()
            .map((k) => {
              const on = states[k].toUpperCase() === 'TRIGGERED'
              return (
                <div key={k} className="row-k items-center!">
                  <span className="k">{t('tune.calibrate.endstop', { name: k.toUpperCase() })}</span>
                  <span className={`pill ${on ? 'tone-warn' : 'tone-muted'} justify-self-end`}>
                    {on ? t('tune.calibrate.triggered') : t('tune.calibrate.open')}
                  </span>
                </div>
              )
            })}
        </div>
      ) : (
        <Empty>{t('tune.calibrate.endstops_empty')}</Empty>
      )}
      <p className="mt-2.5 mb-0 text-[12.5px] text-ink-3">{t('tune.calibrate.endstops_note')}</p>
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
          <p className="mt-0 mb-3 text-[12.5px] text-ink-3">{t('tune.load_cell.about')}</p>
          {result && (
            <div className={`${result.tone} mb-3 rounded-lg px-3 py-2.5`}>
              <div className="font-semibold">{String(test.result)}</div>
              <div className="text-ink">{t(result.key)}</div>
              {metrics && metrics.change != null && (
                <div className="num mt-1 text-[12px] text-ink-2">
                  {t('tune.load_cell.metrics', { change: Math.round(metrics.change), needed: Math.round(metrics.required_change), noise: Math.round(metrics.noise), release: Math.round(metrics.release_error) })}
                </div>
              )}
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn btn-primary" disabled={busy} onClick={start}>
              {t('tune.load_cell.start')}
            </button>
          </div>
        </>
      )}
      <Banner small>{t('tune.load_cell.caution')}</Banner>
    </Card>
  )
}
