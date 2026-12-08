import { CircleCheck, CircleDot, RotateCcw, RotateCw, Scale } from 'lucide-react'
import { Card } from '../ui'
import { useHasCommand, useObject, usePrinter } from '../../state/printer'
import { send } from '../control/common'
import { tiltScrews, type TiltScrew } from './calibrate'
import { usePrinterFlags } from './common'
import { t } from '../../i18n'
import { HelpTip } from './HelpTip'

/** The leveling tools the printer has: Z tilt, SCREWS_TILT_CALCULATE, and Klipper's by-hand bed screws helper. */
export function useLeveling() {
  const settings = usePrinter((s) => s.settings)
  const zTilt = useHasCommand('Z_TILT_ADJUST') && !!settings.z_tilt
  const screws = useHasCommand('SCREWS_TILT_CALCULATE') && !!settings.screws_tilt_adjust
  const byHand = useHasCommand('BED_SCREWS_ADJUST') && !!settings.bed_screws
  return { zTilt, screws, byHand, any: zTilt || screws || byHand }
}

export function LevelingCard() {
  const { zTilt, screws, byHand } = useLeveling()
  const { busy, homed } = usePrinterFlags()
  const zt = useObject('z_tilt')
  const sta = useObject('screws_tilt_adjust')
  const settings = usePrinter((s) => s.settings)
  const toolhead = useObject('toolhead')
  const list = tiltScrews(settings.screws_tilt_adjust, sta)
  const hasResults = list.some((s) => s.adjust != null)
  const corner = useHasCommand('VO_CORNER_BED_SCREW_CHECK')
  const thread = settings.screws_tilt_adjust?.screw_thread as string | undefined
  const byHandButton = (
    <button className="btn btn-sm" disabled={busy || !homed} onClick={() => send('BED_SCREWS_ADJUST')}>
      {t('tune.shared.bed_screws_adjust')}
    </button>
  )
  return (
    <Card title={t('tune.calibrate.leveling')} icon={<Scale size={14} />} help={<HelpTip topic="leveling" />}>
      {zTilt && (
        <div className="grid gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="section-label">{t('tune.calibrate.z_tilt')}</span>
            <span className={`pill ${zt.applied ? 'tone-good' : 'tone-muted'}`}>
              {zt.applied ? t('tune.calibrate.applied') : t('tune.calibrate.not_applied')}
            </span>
            <span className="flex-1" />
            <button className="btn btn-sm" disabled={busy || !homed} title={homed ? undefined : t('tune.shared.home_first')} onClick={() => send('Z_TILT_ADJUST')}>
              {t('tune.calibrate.z_tilt_adjust')}
            </button>
          </div>
          <p className="m-0 text-[12.5px] text-ink-3">{t('tune.calibrate.z_tilt_hint')}</p>
        </div>
      )}
      {zTilt && (screws || byHand) && <div className="sep my-3.5" />}
      {screws && (
        <div className="grid gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="section-label">{t('tune.calibrate.bed_screws')}</span>
            {sta.max_deviation != null && <span className={`pill ${sta.error ? 'tone-bad' : 'tone-muted'}`}>{t('tune.calibrate.max_deviation', { value: Number(sta.max_deviation).toFixed(3) })}</span>}
            <span className="flex-1" />
            {corner ? (
              <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => send('VO_CORNER_BED_SCREW_CHECK')}>
                {t('tune.calibrate.check_screws')}
              </button>
            ) : (
              <button className="btn btn-sm btn-primary" disabled={busy || !homed} onClick={() => send('SCREWS_TILT_CALCULATE')}>
                {t('tune.calibrate.calculate')}
              </button>
            )}
          </div>
          <ScrewMap screws={list} min={toolhead.axis_minimum as number[] | undefined} max={toolhead.axis_maximum as number[] | undefined} />
          <p className="m-0 text-[12.5px] text-ink-3">
            {[corner ? t('tune.calibrate.corner_hint') : '', hasResults ? t('tune.calibrate.results_hint') : t('tune.calibrate.no_results'), thread ? t('tune.calibrate.screw_thread', { thread }) : '']
              .filter(Boolean)
              .join(' ')}
          </p>
          {corner && homed && (
            <button className="btn btn-sm btn-ghost justify-self-start" disabled={busy} onClick={() => send('SCREWS_TILT_CALCULATE')}>
              {t('tune.calibrate.calculate_again')}
            </button>
          )}
          {byHand && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg bg-inset px-3 py-2">
              <span className="min-w-0 flex-1 text-[12.5px] text-ink-2">{t('tune.calibrate.by_hand')}</span>
              {byHandButton}
            </div>
          )}
        </div>
      )}
      {!screws && byHand && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="section-label">{t('tune.calibrate.bed_screws')}</span>
          <span className="flex-1" />
          {byHandButton}
        </div>
      )}
    </Card>
  )
}

/** The bed from above, front at the bottom, each screw with its turn. */
function ScrewMap({ screws, min, max }: { screws: TiltScrew[]; min?: number[]; max?: number[] }) {
  const xs = screws.map((s) => s.x)
  const ys = screws.map((s) => s.y)
  const minX = Math.max(0, min?.[0] ?? 0)
  const minY = Math.max(0, min?.[1] ?? 0)
  const maxX = max?.[0] ?? Math.max(...xs) + 30
  const maxY = max?.[1] ?? Math.max(...ys) + 30
  const w = maxX - minX || 1
  const h = maxY - minY || 1
  return (
    // The labels hang outside the bed's outline, so the outline sits inside a padded frame.
    <div className="mx-auto w-full max-w-[380px] px-12 pt-3 pb-16">
      <div className="relative w-full rounded-xl border border-line-strong bg-inset" style={{ aspectRatio: `${w} / ${h}` }}>
      <span className="absolute -bottom-6 left-1/2 -translate-x-1/2 text-[10.5px] font-semibold tracking-wider text-ink-3 uppercase">{t('tune.calibrate.front')}</span>
      {screws.map((s) => {
        const good = s.minutes != null && s.minutes < 6
        const tone = s.isBase ? 'tone-muted' : s.adjust == null ? 'tone-muted' : good ? 'tone-good' : 'tone-warn'
        const left = ((s.x - minX) / w) * 100
        const top = (1 - (s.y - minY) / h) * 100
        return (
          <div key={s.key} className="absolute grid -translate-x-1/2 -translate-y-1/2 justify-items-center gap-1 text-center" style={{ left: `${left}%`, top: `${top}%` }}>
            <span className={`pill ${tone} px-2.5!`} title={s.z != null ? `Z ${s.z.toFixed(4)}` : undefined}>
              {s.isBase ? (
                t('tune.calibrate.base')
              ) : s.adjust == null ? (
                <CircleDot size={13} />
              ) : (
                <>
                  {s.minutes === 0 ? <CircleCheck size={13} /> : s.sign === 'CW' ? <RotateCw size={13} /> : <RotateCcw size={13} />}
                  <span className="num">{s.adjust}</span>
                </>
              )}
            </span>
            <span className="rounded-md px-1 text-[11px] leading-tight font-semibold whitespace-nowrap text-ink-2" style={{ background: "color-mix(in srgb, var(--surface) 85%, transparent)" }}>
              {s.name}
              {s.relativeZ != null && !s.isBase && <span className="num block font-normal text-ink-3">{`${s.relativeZ < 0 ? '−' : '+'}${Math.abs(s.relativeZ).toFixed(3)} mm`}</span>}
              {s.sign && !s.isBase && s.minutes !== 0 && <span className="block font-normal text-ink-3">{s.sign === 'CW' ? t('tune.calibrate.clockwise') : t('tune.calibrate.counterclockwise')}</span>}
            </span>
          </div>
        )
      })}
      </div>
    </div>
  )
}
