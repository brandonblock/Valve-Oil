// The tool rail's last values, kept apart from the component so they can be tested.
import { compactAxesMap, isValidAxesMap, type ShakeTuneResult } from '../shaketune'
import { savedShaper, type MotionTool } from './motion-tools'
import { t } from '../../../i18n'

/** A tool's last values in a few words: the saved shapers, the belts' similarity, the smoothest speeds, the axes map. */
export function summary(tool: Exclude<MotionTool, 'live'>, r: ShakeTuneResult | null, shaperCfg?: Record<string, unknown>): string | null {
  if (tool === 'input_shaper') {
    const saved = (['x', 'y'] as const).map((a) => ({ a, s: savedShaper(shaperCfg, a) })).filter((x) => x.s)
    if (saved.length) return saved.map(({ a, s }) => `${a.toUpperCase()} ${s!.type} ${s!.freq.toFixed(1)}`).join(' · ')
    if (r?.tool !== 'input_shaper') return null
    const best = r.data.performance ?? r.data.lowVibration
    return best ? `${(r.data.axis ?? '').toUpperCase()} ${best.name.toUpperCase()} ${best.freq.toFixed(1)}`.trim() : null
  }
  if (!r) return null
  if (r.tool === 'belts') {
    const parts = [r.data.similarity != null ? `${Math.round(r.data.similarity)}%` : r.data.mhi]
    const im = r.data.imbalance
    if (im) parts.push(im.from != null && im.to != null ? t('motion.rail.stronger_range', { belt: im.belt, from: Math.round(im.from), to: Math.round(im.to) }) : t('motion.rail.stronger', { belt: im.belt }))
    return parts.filter(Boolean).join(' · ') || null
  }
  if (r.tool === 'vibrations') {
    const g = r.data.goodSpeeds[0]
    return g ? t('motion.rail.smoothest', { from: Math.round(g[0]), to: Math.round(g[1]) }) : t('motion.rail.no_smooth_range')
  }
  if (r.tool === 'axes_map') {
    if (!isValidAxesMap(r.data.axesMap)) return r.data.mapState === 'no_motion' ? t('motion.result.no_motion') : t('tune.shaketune.undetermined')
    const map = r.data.axesMap.replace(/\s+/g, '').split(',').join(', ')
    const current = r.data.current && isValidAxesMap(r.data.current) ? compactAxesMap(r.data.current) : null
    if (!current) return map
    return current === compactAxesMap(r.data.axesMap) ? t('motion.rail.axes_matches', { map }) : t('motion.rail.axes_differs', { map })
  }
  return null
}
