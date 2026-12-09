// Valve Oil's installer reset the probe's Z offset to QIDI's value (installer/runtime/probe_offset_reset.py), which
// changes how high the nozzle prints. Klipper's vo_probe_offset_notice holds prints until the operator acknowledges
// it, so this covers every screen until someone does, here, on the VO screen, or in Fluidd. Only
// VO_PROBE_OFFSET_ACKNOWLEDGE closes it.
import { useId, useRef, useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { useModalFocus, Spinner } from './ui'
import { attempt } from './toast'
import { runGcode, usePrinter } from '../state/printer'
import { t } from '../i18n'

export type ProbeOffsetNotice = { pending: boolean; from: number | null; to: number | null; adjust: number | null }

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/** vo_probe_offset_notice's status, or null when there's nothing to acknowledge. */
export function probeOffsetNotice(status: unknown): ProbeOffsetNotice | null {
  if (!status || typeof status !== 'object') return null
  const s = status as Record<string, unknown>
  if (s.pending !== true) return null
  return { pending: true, from: num(s.from), to: num(s.to), adjust: num(s.adjust) }
}

const mm = (v: number, sign = false) => `${sign && v > 0 ? '+' : ''}${v.toFixed(3)}`

export function ProbeOffsetNoticeDialog() {
  const notice = usePrinter((s) => (s.conn === 'open' && s.klippy === 'ready' ? probeOffsetNotice(s.status.vo_probe_offset_notice) : null))
  const [busy, setBusy] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const titleId = useId()
  // Escape and clicks outside do nothing: only the button closes it.
  useModalFocus(!!notice, ref, () => {})
  if (!notice) return null
  const acknowledge = async () => {
    setBusy(true)
    await attempt(() => runGcode('VO_PROBE_OFFSET_ACKNOWLEDGE'))
    setBusy(false)
  }
  const { from, to, adjust } = notice
  return (
    <div className="dialog-backdrop z-[90]! bg-black/75!">
      <div ref={ref} className="dialog w-[min(680px,100%)]! border-2 border-[var(--red)]" role="alertdialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}>
        <div className="grid gap-4 p-6 sm:p-8">
          <div className="flex items-center gap-3 text-[var(--red)]">
            <TriangleAlert size={34} className="flex-none" />
            <h2 id={titleId} className="m-0 text-[24px] leading-tight font-bold sm:text-[28px]">
              {t('app.probe_offset.title')}
            </h2>
          </div>
          {from != null && to != null && adjust != null && (
            <p className="m-0 text-[16px] text-ink">
              {t(adjust > 0 ? 'app.probe_offset.changed_closer' : 'app.probe_offset.changed_farther', { to: mm(to), from: mm(from), shift: mm(Math.abs(adjust)) })}
            </p>
          )}
          <p className="m-0 text-[16px] text-ink">
            {t('app.probe_offset.from_now_on')} {adjust != null && t('app.probe_offset.adjust', { adjust: mm(adjust, true) })}
          </p>
          <p className="m-0 text-[16px] font-semibold text-ink">{t('app.probe_offset.prints_wait')}</p>
          <button className="btn btn-primary min-h-12 text-[16px]" disabled={busy} onClick={acknowledge}>
            {busy && <Spinner size={16} />}
            {t('app.probe_offset.understand')}
          </button>
        </div>
      </div>
    </div>
  )
}
