// A Box's heater. Heat holds a temperature, during a print or between prints, and can turn itself off after a number
// of hours through Valve Oil's timed heat (vo_box_heat, which takes over QIDI's BOX_START_DRYING). It can't go above the
// lowest Box limit among the filaments loaded in that Box, as on the touchscreen, and a limit of 0 forbids it.
//
// While the heater runs, the dialog is that run: how close to its target, the time left when it has one, and the ways
// to change it. While it's off, it's the temperature and when to turn off.
import { useState, type ReactNode } from 'react'
import { Droplet, Flame, Thermometer, TriangleAlert } from 'lucide-react'
import { Choices, Dialog, Stepper } from '../ui'
import { send } from '../control/common'
import { boxCommands, boxHeatLimiters, boxHeaterMax, useHeatLeft, type BoxState } from '../../state/box'
import { listAnd } from '../../state/box-model'
import { usePrinter } from '../../state/printer'
import { fmtDuration, fmtEta } from '../../lib/format'
import { humidityLevel } from './BoxUnits'
import { t } from '../../i18n'

const TEMPS = [40, 45, 50, 55, 60, 65]
const HOURS = [4, 8, 12, 24]
// The stepper's hours before any are chosen, as QIDI's filament list dries for 12 hours.
const HOURS_SHOWN = 12

/** When the heat turns off: as it is now (keep), never, or after a number of hours from when it's sent. */
type TurnOff = 'keep' | 'never' | number

const clampHours = (h: number) => Math.max(1, Math.min(24, Math.round(h)))

export function HeaterDialog({ box, boxNumber, onClose }: { box: BoxState; boxNumber: number; onClose: () => void }) {
  const c = box.climates.find((x) => x.box === boxNumber)
  const cfg = usePrinter((s) => (c?.heater ? s.heaterSettings[c.heater] : undefined))
  const cfgMax = cfg?.target_max_temp ?? cfg?.max_temp ?? 65
  const max = boxHeaterMax(box, boxNumber, cfgMax)
  const [heatTo, setHeatTo] = useState<number>(c?.target ? c.target : Math.min(max, 45))
  const [turnOff, setTurnOff] = useState<TurnOff>(c?.target ? 'keep' : 'never')
  const left = useHeatLeft(c)
  if (!c) return null
  const limiters = boxHeatLimiters(box, boxNumber)
  const types = listAnd([...new Set(limiters.map((sl) => sl.type ?? sl.name ?? t('box.heater.filament')))])
  const where = listAnd(limiters.map((sl) => sl.label))
  const heater = c.heater
  const timed = left != null
  const hours = typeof turnOff === 'number' ? turnOff : null
  const fits = heatTo > 0 && heatTo <= max
  const startLabel = hours != null ? t('box.heater.heat_for', { temp: heatTo, hours }) : t('box.heater.heat_to', { temp: heatTo })
  // With hours, the heat starts again for them; clearing the time puts the target back at once; otherwise only the
  // target changes, which keeps any time running.
  const apply = () => {
    if (!heater) return
    if (hours != null) send(boxCommands.heatFor(boxNumber, heatTo, hours))
    else if (turnOff === 'never' && timed) send(boxCommands.clearTime(boxNumber, heater, heatTo))
    else send(boxCommands.heater(heater, heatTo))
    onClose()
  }
  const turnOffField = box.canTimeHeat && (
    <TurnOffAfter value={turnOff} timed={timed} shown={hours ?? (left ? clampHours(Math.ceil(left / 3600)) : HOURS_SHOWN)} onChange={setTurnOff} />
  )

  // ---- running: the run itself ----
  if (c.target) {
    const changed = heatTo !== c.target || hours != null || (turnOff === 'never' && timed)
    return (
      <Dialog
        open
        onClose={onClose}
        title={t('box.heater.dialog_title', { n: boxNumber })}
        footer={
          <>
            <button className="btn btn-danger mr-auto" onClick={() => heater && send(boxCommands.heater(heater, 0))}>
              {t('box.heater.turn_off')}
            </button>
            {changed && max > 0 && (
              <button className="btn btn-primary" disabled={!heater || !fits} onClick={apply}>
                {startLabel}
              </button>
            )}
          </>
        }
      >
        <div className="grid gap-4">
          <Readings temp={c.temperature} humidity={c.humidity} />
          <div className="hd-status">
            <div className="flex items-center gap-2 text-[15px] font-semibold text-accent-ink">
              <Flame size={16} />
              {t('box.heater.heating_to', { temp: c.target })}
            </div>
            {left != null ? <TimeLeft left={left} /> : <div className="text-ink-2">{t('box.heater.holds')}</div>}
            <Progress temp={c.temperature} target={c.target} />
          </div>
          {max > 0 && (
            <>
              <Temps label={t('box.heater.change_to')} value={heatTo} onChange={setHeatTo} max={max} />
              {turnOffField}
            </>
          )}
        </div>
      </Dialog>
    )
  }

  // ---- off: the temperature and when to turn off ----
  const heatLocked = max === 0
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('box.heater.dialog_title', { n: boxNumber })}
      footer={
        heatLocked ? undefined : (
          <button className="btn btn-primary" disabled={!heater || !fits} onClick={apply}>
            {startLabel}
          </button>
        )
      }
    >
      <div className="grid gap-4">
        <Readings temp={c.temperature} humidity={c.humidity} />
        {heatLocked ? (
          <Warn>{t('box.heater.zero_limit', { types, where })}</Warn>
        ) : (
          <>
            <Temps label={t('box.heater.temperature')} value={heatTo} onChange={setHeatTo} max={max} />
            {limiters.length > 0 && max < cfgMax && <div className="text-ink-3">{t('box.heater.limit', { max, types, where })}</div>}
            {turnOffField}
          </>
        )}
      </div>
    </Dialog>
  )
}

/** The Box's temperature and humidity, in one strip. */
function Readings({ temp, humidity }: { temp: number | null; humidity: number | null }) {
  return (
    <div className="hd-read">
      <span>
        <Thermometer size={14} className="text-ink-3" />
        <b className="num">{temp != null ? `${Math.round(temp)} °C` : '—'}</b>
        <span className="text-ink-3">{t('box.heater.in_box')}</span>
      </span>
      <span title={humidity != null ? humidityLevel(humidity).label : undefined}>
        <Droplet size={14} className={humidity != null ? humidityLevel(humidity).cls : 'text-ink-3'} />
        <b className="num">{humidity != null ? `${humidity}%` : '—'}</b>
        <span className="text-ink-3">{t('box.heater.humidity_label')}</span>
      </span>
    </div>
  )
}

/** How far the Box has come from room temperature to its target; full once it's within a degree. */
function Progress({ temp, target }: { temp: number | null; target: number }) {
  const now = temp ?? 0
  const there = target - now <= 1
  const p = there ? 1 : Math.max(0, Math.min(1, (now - 25) / Math.max(1, target - 25)))
  return (
    <div className="grid gap-1">
      <div className="hd-bar" aria-hidden>
        <span style={{ width: `${p * 100}%` }} />
      </div>
      <div className="num text-[12px] text-ink-3">{there ? t('box.heater.at_temp', { temp: target }) : t('box.heater.temp_of', { temp: temp != null ? Math.round(temp) : '—', target })}</div>
    </div>
  )
}

/** A timed heat's time left and when it turns off. */
function TimeLeft({ left }: { left: number }) {
  return (
    <div className="num text-ink-2">
      <b className="font-semibold text-ink">{left > 0 ? t('box.heater.time_left', { time: fmtDuration(left) }) : t('box.heater.ending')}</b>
      {left > 0 && ` · ${t('box.heater.ends', { time: fmtEta(left) })}`}
    </div>
  )
}

/**
 * Never, a few common lengths, or any whole number of hours from 1 to 24. While a timed heat runs and nothing's chosen
 * yet, none is picked and the stepper starts from the hours left.
 */
function TurnOffAfter({ value, timed, shown, onChange }: { value: TurnOff; timed: boolean; shown: number; onChange: (v: TurnOff) => void }) {
  const never = value === 'never' || (value === 'keep' && !timed)
  return (
    <div className="hd-field">
      <span className="k">{t('box.heater.turn_off_after')}</span>
      <div className="flex flex-wrap items-center gap-1.5">
        <button type="button" className={`choice ${never ? 'on' : ''}`} onClick={() => onChange('never')}>
          {t('box.heater.never')}
        </button>
        {HOURS.map((h) => (
          <button key={h} type="button" className={`choice ${value === h ? 'on' : ''}`} onClick={() => onChange(h)}>
            {t('box.heater.hours', { h })}
          </button>
        ))}
        <div className="w-[156px]">
          <Stepper value={shown} onChange={(v) => onChange(clampHours(v))} step={1} min={1} max={24} unit={t('box.heater.hours_unit')} label={t('box.heater.turn_off_after')} />
        </div>
      </div>
    </div>
  )
}

function Temps({ label, value, onChange, max }: { label: string; value: number; onChange: (t: number) => void; max: number }) {
  return (
    <div className="hd-field">
      <span className="k">{label}</span>
      <Choices value={value} options={TEMPS.filter((x) => x <= max).map((x) => ({ value: x, label: `${x} °C` }))} onChange={onChange} />
    </div>
  )
}

function Warn({ children }: { children: ReactNode }) {
  return (
    <div className="hd-warn">
      <TriangleAlert size={15} className="mt-px shrink-0" />
      <span>{children}</span>
    </div>
  )
}
