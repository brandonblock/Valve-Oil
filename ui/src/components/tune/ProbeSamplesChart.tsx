import { sampleScale } from './calibrate'
import { useWidth } from './common'
import { t } from '../../i18n'

const HEIGHT = 260
const LEFT = 58
const RIGHT = 16
const TOP = 14
const BOTTOM = 30

/**
 * PROBE_ACCURACY's samples in the order they were taken, as µm above or below their median, with the spread between
 * the lowest and highest shaded and those two marked.
 */
export function ProbeSamplesChart({ points }: { points: number[] }) {
  const [wrap, width] = useWidth<HTMLDivElement>()
  const sorted = [...points].sort((a, b) => a - b)
  const mid = sorted.length % 2 ? sorted[(sorted.length - 1) / 2] : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2
  const um = points.map((p) => (p - mid) * 1000)
  const lo = Math.min(...um)
  const hi = Math.max(...um)
  const { step, limit } = sampleScale(um)
  const plotW = Math.max(100, width - LEFT - RIGHT)
  const plotH = HEIGHT - TOP - BOTTOM
  const sx = (i: number) => LEFT + (points.length > 1 ? (i / (points.length - 1)) * plotW : plotW / 2)
  const sy = (v: number) => TOP + plotH * (1 - (v + limit) / (2 * limit))
  const yTicks: number[] = []
  for (let v = -limit; v <= limit + 1e-9; v += step) yTicks.push(Math.round(v * 1000) / 1000)
  // Sample numbers along the bottom, at least 36 px apart, always the first and the last.
  const every = Math.max(1, Math.ceil(36 / (plotW / Math.max(1, points.length - 1))))
  const xTicks = points.map((_, i) => i).filter((i) => i === 0 || i === points.length - 1 || (i % every === 0 && points.length - 1 - i >= every / 2))
  const signed = (v: number, digits = 0) => {
    const r = Number(v.toFixed(digits))
    return `${r > 0 ? '+' : r < 0 ? '−' : ''}${Math.abs(r).toFixed(digits)}`
  }
  return (
    <div ref={wrap} className="min-w-0 rounded-xl bg-field" style={{ height: HEIGHT, boxShadow: '0 0 0 1px var(--line)' }}>
      <svg width={width} height={HEIGHT} className="block" role="img" aria-label={t('tune.calibrate.samples_chart')}>
        <rect x={LEFT} y={sy(hi)} width={plotW} height={Math.max(1, sy(lo) - sy(hi))} fill="var(--accent)" fillOpacity={0.1} />
        {yTicks.map((v) => (
          <g key={v}>
            {v !== 0 && <line x1={LEFT} x2={LEFT + plotW} y1={sy(v)} y2={sy(v)} stroke="var(--line)" />}
            <text x={LEFT - 8} y={sy(v) + 4} textAnchor="end" fontSize={11} fill="var(--ink-3)" className="num">
              {t('tune.calibrate.axis_um', { v: signed(v) })}
            </text>
          </g>
        ))}
        <line x1={LEFT} x2={LEFT + plotW} y1={sy(0)} y2={sy(0)} stroke="var(--accent)" strokeWidth={1.5} strokeDasharray="6 5" />
        <text x={LEFT + plotW - 2} y={sy(0) - 6} textAnchor="end" fontSize={11} fontWeight={600} fill="var(--accent-ink)">
          {t('tune.shared.median')}
        </text>
        <polyline fill="none" stroke="var(--ink-2)" strokeOpacity={0.4} strokeWidth={1.5} points={um.map((v, i) => `${sx(i)},${sy(v)}`).join(' ')} />
        {um.map((v, i) => {
          const edge = v === lo || v === hi
          return (
            <circle key={i} cx={sx(i)} cy={sy(v)} r={edge ? 5.5 : 4.5} fill={edge ? 'var(--accent)' : 'var(--ink)'} stroke="var(--field)" strokeWidth={1.5}>
              <title>{t('tune.calibrate.sample_tip', { n: i + 1, off: signed(v, 1) })}</title>
            </circle>
          )
        })}
        {xTicks.map((i) => (
          <text key={i} x={sx(i)} y={HEIGHT - 8} textAnchor="middle" fontSize={11} fill="var(--ink-3)" className="num">
            {i + 1}
          </text>
        ))}
      </svg>
    </div>
  )
}
