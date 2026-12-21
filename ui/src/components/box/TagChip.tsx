// The gold chip on a Box slot whose spool was read from its NFC tag (vo_box_rfid's slot_tags): a smart card's contact
// plate, gold in both themes, with a darker edge so it holds on white and on the dark surfaces alike.
import { useId } from 'react'
import { slotTagLabel, type SlotTagFormat } from '../../state/box'

export function TagChip({ format, size = 12, className = '' }: { format: SlotTagFormat; size?: number; className?: string }) {
  const gid = useId()
  const label = slotTagLabel(format)
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" role="img" aria-label={label} className={`shrink-0 ${className}`}>
      <title>{label}</title>
      <defs>
        <linearGradient id={gid} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#fbe7a1" />
          <stop offset=".45" stopColor="#e6b74a" />
          <stop offset="1" stopColor="#b7831f" />
        </linearGradient>
      </defs>
      <rect x="1.25" y="2.75" width="13.5" height="10.5" rx="2.25" fill={`url(#${gid})`} stroke="#7a5410" strokeWidth=".9" />
      {/* The contact pads: a middle pad, and three rows to each side of it. */}
      <g fill="none" stroke="#8a6216" strokeWidth=".8" strokeLinecap="round">
        <rect x="6" y="5.5" width="4" height="5" rx=".9" />
        <path d="M1.7 6.25H6M1.7 9.75H6M10 6.25h4.3M10 9.75h4.3M8 3.2v2.3M8 10.5v2.3" />
      </g>
    </svg>
  )
}
