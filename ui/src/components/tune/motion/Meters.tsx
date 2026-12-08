// Each axis's level: RMS over the last 0.4 s on a log bar with a falling peak tick, updated on Motion's animation frame.
import { useEffect, useRef } from 'react'
import type { FrameLoop } from './frame-loop'
import type { LiveData } from './live-data'
import { meterPercent } from './scales'
import { locale, t } from '../../../i18n'

const AXES = ['x', 'y', 'z'] as const

export function Meters({ data, loop }: { data: LiveData; loop: FrameLoop }) {
  const rows = useRef<(HTMLDivElement | null)[]>([])
  useEffect(() => {
    let n = 0
    const fmt = new Intl.NumberFormat(locale(), { maximumFractionDigits: 0 })
    return loop.add(() => {
      if (n++ % 3) return
      AXES.forEach((a, i) => {
        const row = rows.current[i]
        if (!row) return
        ;(row.querySelector('i') as HTMLElement).style.width = `${meterPercent(data.rms[a])}%`
        ;(row.querySelector('b') as HTMLElement).style.left = `${meterPercent(data.rmsPeak[a])}%`
        ;(row.querySelector('.n') as HTMLElement).textContent = fmt.format(data.rms[a])
      })
    })
  }, [data, loop])
  return (
    <div className="grid gap-[9px]">
      {AXES.map((a, i) => (
        <div key={a} className="motion-meter" ref={(el) => void (rows.current[i] = el)}>
          <span className={`k ${a}`}>{a.toUpperCase()}</span>
          <span className="track">
            <i style={{ background: `var(--s${a})`, width: 0 }} />
            <b style={{ left: 0 }} />
          </span>
          <span className="val">
            <span className="n">0</span> <small>{t('motion.live.rms_unit')}</small>
          </span>
        </div>
      ))}
    </div>
  )
}
