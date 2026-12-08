// Motion's tools with their last values: a column beside the scope on wide screens, a row of chips above it on narrower ones.
import type { ReactNode } from 'react'
import { Activity, AudioWaveform, Axis3d, Infinity as BeltIcon, Vibrate } from 'lucide-react'
import { usePrinter } from '../../../state/printer'
import { compactAxesMap, isValidAxesMap, type ShakeTuneResult } from '../shaketune'
import { savedShaper, type MotionTool, MOTION_TOOLS } from './motion-tools'
import { readResult, useResults } from './results'
import { useEffect, useState } from 'react'
import { t, type MessageKey } from '../../../i18n'

export const TOOL_ICONS: Record<MotionTool, ReactNode> = {
  live: <Activity size={15} />,
  input_shaper: <AudioWaveform size={15} />,
  belts: <BeltIcon size={15} />,
  vibrations: <Vibrate size={15} />,
  axes_map: <Axis3d size={15} />,
}

export const toolName = (tool: MotionTool) => (tool === 'live' ? t('motion.tool.live') : t(`tune.shaketune.tool.${tool}` as MessageKey))

export function ToolRail({ tool, onSelect, live, running }: { tool: MotionTool; onSelect: (t: MotionTool) => void; live: string; running: { tool: MotionTool; text: string } | null }) {
  return (
    <nav className="motion-rail" aria-label={t('motion.tools')}>
      <div className="section-label motion-rail-label">{t('motion.title')}</div>
      {MOTION_TOOLS.map((id) => (
        <button key={id} type="button" className={`motion-tool ${tool === id ? 'on' : ''}`} aria-pressed={tool === id} onClick={() => onSelect(id)}>
          <span className="nm">
            {TOOL_ICONS[id]}
            {toolName(id)}
          </span>
          {running?.tool === id ? <span className="vl run">{running.text}</span> : id === 'live' ? <span className="vl">{live}</span> : <ToolValue tool={id} />}
        </button>
      ))}
    </nav>
  )
}

/** The newest result of a tool, read once. */
function useNewest(tool: Exclude<MotionTool, 'live'>) {
  const { entries } = useResults(tool)
  const path = entries[0]?.path ?? null
  const [result, setResult] = useState<{ path: string; r: ShakeTuneResult } | null>(null)
  useEffect(() => {
    if (!path) return
    let live = true
    readResult(path).then(
      (r) => live && setResult({ path, r }),
      () => {},
    )
    return () => {
      live = false
    }
  }, [path])
  return path && result?.path === path ? result.r : null
}

function ToolValue({ tool }: { tool: Exclude<MotionTool, 'live'> }) {
  const r = useNewest(tool)
  const cfg = usePrinter((s) => s.settings.input_shaper) as Record<string, unknown> | undefined
  const text = summary(tool, r, cfg)
  return <span className="vl">{text ?? '—'}</span>
}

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
    if (!isValidAxesMap(r.data.axesMap)) return t('tune.shaketune.undetermined')
    const map = r.data.axesMap.replace(/\s+/g, '').split(',').join(', ')
    const current = r.data.current && isValidAxesMap(r.data.current) ? compactAxesMap(r.data.current) : null
    if (!current) return map
    return current === compactAxesMap(r.data.axesMap) ? t('motion.rail.axes_matches', { map }) : t('motion.rail.axes_differs', { map })
  }
  return null
}
