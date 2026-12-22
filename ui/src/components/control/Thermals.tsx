import { useState, type ReactNode } from 'react'
import { ChevronDown, Ellipsis, Fan, Flame, Snowflake, Thermometer } from 'lucide-react'
import { CancelButton, Card, Dialog, Empty, Field, MenuButton, KV } from '../ui'
import { TempChart } from '../TempChart'
import { Note, pickObjects, send } from './common'
import { prettyName } from '../../lib/format'
import { isActive, useJobActive, usePrinting } from '../../state/job'
import { TargetStepper, startTarget } from './TargetStepper'
import { advertisedMax, boxHeaterNumber, heaterGcode, heaterLabel, heaterParam, targetError, targetRange, type HeaterConfig } from './heaters'
import { encodeGcodeParamValue, gcode } from './gcode'
import { attempt } from '../toast'
import { printer, useHasCommand, useKlippyReady, usePrinter } from '../../state/printer'
import { applyPreset, usePresets } from '../../state/presets'
import { boxHeaterMax } from '../../state/box'
import { useBoxSelect } from '../box/use-box-select'
import { navigate } from '../../lib/router'
import { t } from '../../i18n'
import { tr } from '../../i18n/rich'
import { useCoolDownAction } from './use-cool-down'

const heaterName = (obj: string) => heaterLabel(obj, (n) => t('control.temps.box_heater', { n }))

/** Temperature history, independent of heater controls. */
export function TemperatureChartCard() {
  return <div className="h-[300px]"><TempChart className="h-full" /></div>
}

/** Presets and Cool down, beside the temperatures. Home hides Presets while filament dries on the bed, and puts its Dry button between. */
export function TempsActions({ presets: showPresets = true, children }: { presets?: boolean; children?: ReactNode }) {
  const [presets] = usePresets()
  const coolDown = useCoolDownAction()
  const ready = useKlippyReady()
  return (
    <>
      {!showPresets ? null : presets.length ? (
        <MenuButton
          className="btn btn-sm px-2! py-0.5! text-[11.5px]"
          label={t('control.temps.presets')}
          button={
            <>
              {t('control.temps.presets')} <ChevronDown size={12} />
            </>
          }
          items={presets.map((p) => ({ label: p.name, onSelect: () => void attempt(() => applyPreset(p)), disabled: !ready }))}
        />
      ) : (
        <button type="button" className="btn btn-sm px-2! py-0.5! text-[11.5px]" aria-label={`${t('control.temps.presets')}: ${t('control.temps.no_presets')}`} onClick={() => navigate('settings', 'presets')}>
          {t('control.temps.presets')}
        </button>
      )}
      {children}
      <button
        type="button"
        className="btn btn-sm px-2! py-0.5! text-[11.5px]"
        disabled={!ready}
        onClick={coolDown}
      >
        <Snowflake size={12} /> {t('control.temps.cool_down')}
      </button>
    </>
  )
}

export function HeatersCard() {
  const heaters = usePrinter((s) => pickObjects(s.objects, 'heaters', (objects) => objects.filter((o) => o === 'extruder' || o === 'heater_bed' || o.startsWith('heater_generic '))))
  const plain = heaters.filter((o) => boxHeaterNumber(o) == null)
  const box = heaters.filter((o) => boxHeaterNumber(o) != null)
  return (
    <Card title={t('control.temps.heaters')} icon={<Flame size={14} />}>
      <div className="grid gap-1">
        {plain.map((o) => (
          <HeaterRow key={o} obj={o} boxLimit={null} />
        ))}
        {box.length > 0 && <BoxHeaterRows objs={box} />}
      </div>
      <Note>{t('control.temps.heaters_note')}</Note>
    </Card>
  )
}

// The Box heaters' filament limits, read together, which re-render the rows only when a limit changes.
function BoxHeaterRows({ objs }: { objs: string[] }) {
  const limits = useBoxSelect((box) => objs.map((o) => boxHeaterMax(box, boxHeaterNumber(o)!, Infinity)))
  return (
    <>
      {objs.map((o, i) => {
        const limit = limits[i]
        return <HeaterRow key={o} obj={o} boxLimit={Number.isFinite(limit) ? limit : null} />
      })}
    </>
  )
}

function HeaterRow({ obj, boxLimit }: { obj: string; boxLimit: number | null }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const advertised = usePrinter((s) => advertisedMax(s.settings, obj))
  const printing = usePrinting()
  const ready = useKlippyReady()
  const mpc = useHasCommand('MPC_CALIBRATE')
  const [calibrate, setCalibrate] = useState<'pid' | 'mpc' | null>(null)
  const target = (st.target as number | undefined) ?? 0
  const temp = st.temperature as number | undefined
  const power = (st.power as number | undefined) ?? 0
  const range = targetRange(cfg, boxLimit ?? advertised, target)
  const label = heaterName(obj)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1.5 rounded-lg px-1 py-1.5 sm:grid-cols-[minmax(0,1fr)_minmax(150px,190px)_auto]">
      <div className="min-w-0">
        <div className="flex items-baseline gap-2">
          <span className="min-w-0 truncate font-semibold">{label}</span>
          <span className={`num ml-auto text-[17px] font-bold ${target > 0 ? 'text-accent-ink' : ''}`}>
            {temp != null ? temp.toFixed(1) : '—'}
            <span className="text-[12px] text-ink-3">°C</span>
          </span>
        </div>
        <div className="mt-1 flex items-center gap-2">
          <span className="h-1 flex-1 overflow-hidden rounded-full bg-inset" title={t('control.temps.heater_power')}>
            <i className="block h-full rounded-full transition-[width] duration-500" style={{ width: `${Math.round(power * 100)}%`, background: 'var(--orange)' }} />
          </span>
          <span className="num w-9 text-right text-[11.5px] text-ink-3" title={t('control.temps.heater_power')}>{target > 0 ? `${Math.round(power * 100)}%` : ''}</span>
        </div>
      </div>
      <div className="col-span-2 row-start-2 sm:col-span-1 sm:col-start-2 sm:row-start-1">
        <TargetStepper label={label} start={startTarget(obj)} target={target} range={range} disabled={!ready} onSet={(v) => send(heaterGcode(obj, v))} />
      </div>
      <div className="col-start-2 row-start-1 sm:col-start-3">
        <MenuButton
          label={t('control.temps.actions', { name: label })}
          button={<Ellipsis size={16} />}
          items={[
            { label: t('control.temps.turn_off'), onSelect: () => send(heaterGcode(obj, 0)), disabled: printing || !ready || target === 0 },
            { label: <span className="code">PID_CALIBRATE</span>, onSelect: () => setCalibrate('pid'), disabled: printing || !ready }, // i18n-ignore: command names
            mpc && obj === 'extruder' && { label: <span className="code">MPC_CALIBRATE</span>, onSelect: () => setCalibrate('mpc'), disabled: printing || !ready }, // i18n-ignore: command names
          ]}
        />
      </div>
      {range.locked && <div className="col-span-2 text-[12px] text-ink-3 sm:col-span-3">{t('control.temps.box_locked')}</div>}
      {calibrate && <CalibrateDialog obj={obj} kind={calibrate} onClose={() => setCalibrate(null)} />}
    </div>
  )
}

function CalibrateDialog({ obj, kind, onClose }: { obj: string; kind: 'pid' | 'mpc'; onClose: () => void }) {
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const advertised = usePrinter((s) => advertisedMax(s.settings, obj))
  const printing = useJobActive()
  const ready = useKlippyReady()
  const [target, setTarget] = useState(kind === 'mpc' ? '200' : '100')
  const [breakpoints, setBreakpoints] = useState('')
  const range = targetRange(cfg, advertised)
  const value = Number(target)
  const error = target.trim() === '' || !(value > 0) ? t('control.temps.target_positive') : targetError(value, range)
  const bp = breakpoints.trim() === '' ? null : Number(breakpoints)
  const bpError = bp != null && !(Number.isInteger(bp) && bp >= 2 && bp <= 11) ? t('control.temps.breakpoints_error') : null
  const name = heaterName(obj)
  const command = kind === 'pid' ? 'PID_CALIBRATE' : 'MPC_CALIBRATE'
  const run = () => {
    if (error || bpError || !ready || isActive(printer.get().status.print_stats?.state)) return
    send(gcode`${command} HEATER=${heaterParam(obj)} TARGET=${value}${kind === 'mpc' && bp != null ? gcode` FAN_BREAKPOINTS=${bp}` : ''}`)
    onClose()
  }
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('control.temps.calibrate_title', { kind: kind === 'pid' ? 'PID' : 'MPC', name })}
      footer={
        <>
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={!!error || !!bpError || printing || !ready} onClick={run}>
            {t('control.temps.calibrate')}
          </button>
        </>
      }
    >
      <div className="grid gap-3">
        <Field label={t('control.temps.target_temperature')}>
          <input className="field" inputMode="numeric" autoFocus value={target} onChange={(e) => setTarget(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && run()} />
          {error && <span className="text-[12px] text-bad">{error}</span>}
        </Field>
        {kind === 'mpc' && (
          <Field label={t('control.temps.fan_breakpoints')}>
            <input className="field" inputMode="numeric" value={breakpoints} onChange={(e) => setBreakpoints(e.target.value)} />
            {bpError && <span className="text-[12px] text-bad">{bpError}</span>}
          </Field>
        )}
        <div className="text-[12.5px] text-ink-2">
          {tr('control.temps.calibrate_note', { command: <span className="code">{command}</span>, name: name.toLowerCase() })}
        </div>
        {printing && <Note tone="warn">{t('control.temps.calibrate_locked')}</Note>}
      </div>
    </Dialog>
  )
}

export function TemperatureFansCard() {
  const fans = usePrinter((s) => pickObjects(s.objects, 'temperature fans', (objects) => objects.filter((o) => o.startsWith('temperature_fan ') && !o.slice(16).startsWith('_'))))
  if (!fans.length) return null
  return (
    <Card title={t('control.temps.temperature_fans')} icon={<Fan size={14} />}>
      <div className="grid gap-1">
        {fans.map((o) => (
          <TemperatureFanRow key={o} obj={o} />
        ))}
      </div>
    </Card>
  )
}

export function TemperatureFanRow({ obj }: { obj: string }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const cfg = usePrinter((s) => s.settings[obj.toLowerCase()] as HeaterConfig | undefined)
  const target = (st.target as number | undefined) ?? 0
  const label = prettyName(obj)
  const ready = useKlippyReady()
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(150px,190px)] items-center gap-3 py-1.5">
      <div className="min-w-0">
        <div className="truncate font-semibold">{label}</div>
        <div className="num text-[12.5px] text-ink-3">
          {t('control.temps.fan_speed', { temp: typeof st.temperature === 'number' ? `${st.temperature.toFixed(1)} °C` : '—', speed: Math.round(((st.speed as number | undefined) ?? 0) * 100) })}
        </div>
      </div>
      <TargetStepper label={label} target={target} range={targetRange(cfg, null, target)} disabled={!ready} onSet={(v) => send(gcode`SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN=${encodeGcodeParamValue(obj.slice(16))} TARGET=${v}`)} />
    </div>
  )
}

export function SensorsCard() {
  const sensors = usePrinter((s) => pickObjects(s.objects, 'sensors', (objects) => objects.filter((o) => (o.startsWith('temperature_sensor ') || o.startsWith('temperature_probe ')) && !o.split(' ')[1].startsWith('_'))))
  return (
    <Card title={t('control.temps.sensors')} icon={<Thermometer size={14} />}>
      {sensors.length ? (
        <div className="grid">
          {sensors.map((o) => (
            <SensorRow key={o} obj={o} />
          ))}
        </div>
      ) : (
        <Empty>{t('control.temps.no_sensors')}</Empty>
      )}
    </Card>
  )
}

function SensorRow({ obj }: { obj: string }) {
  const st = usePrinter((s) => s.status[obj] ?? {})
  const temp = st.temperature as number | undefined
  const lo = st.measured_min_temp as number | undefined
  const hi = st.measured_max_temp as number | undefined
  return (
    <KV k={prettyName(obj)} kClassName="truncate">
      {temp != null ? `${temp.toFixed(1)} °C` : '—'}
      {lo != null && hi != null && <span className="ml-2 text-[11.5px] font-medium text-ink-3">{`${lo.toFixed(0)}–${hi.toFixed(0)}`}</span>}
    </KV>
  )
}
