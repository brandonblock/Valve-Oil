// A spool tag's colors, up to four for a multicolor spool: a chip for each, and the swatches set the picked one. Used by
// the spool tag writer and the blank tag question.
import { useState } from 'react'
import { Plus, X } from 'lucide-react'
import { ColorSwatches } from './FilamentPicker'
import { colorLabel, type InUseColor } from './filament-choices'
import { t } from '../../i18n'

/** The most colors a spool tag holds. */
const TAG_COLORS_MAX = 4

export function TagColors({ colors, onChange, inUse, disabled }: { colors: string[]; onChange: (colors: string[]) => void; inUse: InUseColor[]; disabled?: boolean }) {
  const [picked, setPicked] = useState(0)
  const setColor = (c: string) => onChange(colors.map((x, i) => (i === picked ? c.toUpperCase() : x)))
  return (
    <div className="grid gap-1.5">
      <span className="section-label">{t('box.tag.colors')}</span>
      <div className="flex flex-wrap items-center gap-1.5">
        {colors.map((c, i) => (
          <span key={i} className="relative">
            <button type="button" disabled={disabled} aria-label={t('box.tag.color_n', { n: i + 1 })} title={colorLabel(c)} onClick={() => setPicked(i)} className="h-8 w-8 rounded-full border-0" style={{ background: c, boxShadow: picked === i ? '0 0 0 2px var(--surface), 0 0 0 4px var(--accent)' : 'inset 0 0 0 1px oklch(0 0 0 / .25)' }} />
            {colors.length > 1 && picked === i && (
              <button
                type="button"
                disabled={disabled}
                aria-label={t('box.tag.remove_color', { n: i + 1 })}
                className="absolute -top-1.5 -right-1.5 grid h-4 w-4 place-items-center rounded-full border-0 bg-surface text-ink-2"
                style={{ boxShadow: 'var(--shadow-overlay)' }}
                onClick={() => {
                  onChange(colors.filter((_, j) => j !== i))
                  setPicked(0)
                }}
              >
                <X size={10} />
              </button>
            )}
          </span>
        ))}
        {colors.length < TAG_COLORS_MAX && (
          <button
            type="button"
            disabled={disabled}
            className="grid h-8 w-8 place-items-center rounded-full border border-dashed border-line-strong bg-transparent text-ink-3"
            aria-label={t('box.tag.add_color')}
            onClick={() => {
              onChange([...colors, colors[colors.length - 1]])
              setPicked(colors.length)
            }}
          >
            <Plus size={14} />
          </button>
        )}
      </div>
      <ColorSwatches value={colors[picked] ?? null} onChange={setColor} inUse={inUse} size={26} disabled={disabled} />
    </div>
  )
}
