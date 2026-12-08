// A small ? beside a calibration's title that opens what it does and how to use what it finds. The text is in
// tune.json's `help`, one entry per topic.
import { useEffect, useState, type MouseEvent } from 'react'
import { CircleHelp } from 'lucide-react'
import { usePopup } from '../../lib/browser'
import { t, type MessageKey } from '../../i18n'

export const HELP_TOPICS = ['mesh', 'leveling', 'soak', 'probe_accuracy', 'z_offset', 'load_cell', 'endstops', 'live', 'shake', 'peaks', 'input_shaper', 'belts', 'vibrations', 'axes_map'] as const
export type HelpTopic = (typeof HELP_TOPICS)[number]

export const helpKey = (topic: HelpTopic, part: 'title' | 'what' | 'use') => `tune.help.${topic}.${part}` as MessageKey

/** Where the panel goes: under the button, moved left as far as it must to stay on the screen. */
export function helpPlace(button: { left: number; bottom: number }, viewport: number) {
  const width = Math.min(320, viewport - 24)
  return { top: button.bottom + 6, left: Math.max(12, Math.min(button.left, viewport - width - 12)), width }
}

export function HelpTip({ topic }: { topic: HelpTopic }) {
  const { open, setOpen, ref } = usePopup<HTMLSpanElement>()
  const [place, setPlace] = useState<ReturnType<typeof helpPlace> | null>(null)
  const title = t(helpKey(topic, 'title'))
  // The panel is placed on the screen rather than in its card, so it never runs off a narrow screen or a card's edge.
  // Scrolling would leave it behind, so it closes.
  useEffect(() => {
    if (!open) return
    const close = () => setOpen(false)
    window.addEventListener('scroll', close, true)
    window.addEventListener('resize', close)
    return () => (window.removeEventListener('scroll', close, true), window.removeEventListener('resize', close))
  }, [open, setOpen])
  const toggle = (e: MouseEvent<HTMLButtonElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    setPlace(helpPlace(r, window.innerWidth))
    setOpen((o) => !o)
  }
  return (
    <span className="help-tip" ref={ref}>
      <button type="button" className={`help-tip-btn ${open ? 'on' : ''}`} aria-expanded={open} aria-label={t('tune.help.about', { topic: title })} title={t('tune.help.about', { topic: title })} onClick={toggle}>
        <CircleHelp size={15} />
      </button>
      {open && place && (
        <span role="dialog" aria-label={title} className="help-tip-pop" style={place}>
          <b>{title}</b>
          <span>{t(helpKey(topic, 'what'))}</span>
          <span className="help-tip-use">{t(helpKey(topic, 'use'))}</span>
        </span>
      )}
    </span>
  )
}
