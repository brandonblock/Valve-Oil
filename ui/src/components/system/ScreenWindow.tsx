// The Printer screen: the printer's touchscreen in a window over any page, opened from the top bar. Dragged by its title
// bar and resized from its corner with the screen's shape kept, as the SSH console's pop-out; a sheet along the bottom
// on a phone.
import { useEffect, useRef, useState, type PointerEvent as RPointerEvent } from 'react'
import { Lock, LockOpen, Maximize, MonitorSmartphone, X } from 'lucide-react'
import { useMedia } from '../../lib/browser'
import { useStore } from '../../lib/store'
import { t } from '../../i18n'
import { SCREEN_RATIO, ScreenView, useScreenControl } from './ScreenView'
import { screenWindow, setScreenGeometry, setScreenPopped, type ScreenWindowGeometry } from './screen-window'
import './system.css'

const TOP = 60
const HEAD = 41
const MIN_W = 280

export default function ScreenWindowHost() {
  const popped = useStore(screenWindow, (s) => s.popped)
  return popped ? <ScreenWindow /> : null
}

function ScreenWindow() {
  const g = useStore(screenWindow, (s) => s.geometry)
  const phone = useMedia('(max-width: 767px)')
  const { control, touch, setTouch, toggle } = useScreenControl()
  const view = useRef<HTMLDivElement>(null)
  const drag = useRef<{ kind: 'move' | 'size'; x: number; y: number; start: ScreenWindowGeometry } | null>(null)
  const [, setViewport] = useState(0)
  useEffect(() => {
    const onResize = () => setViewport((n) => n + 1)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // Kept on the page: no wider than the page or tall enough to run off the bottom, with its title bar in reach.
  const vw = window.innerWidth
  const vh = window.innerHeight
  const w = Math.max(MIN_W, Math.min(g.w, vw, (vh - TOP - HEAD) * SCREEN_RATIO))
  const style: React.CSSProperties = phone
    ? {}
    : {
        left: Math.min(Math.max(0, g.x), vw - w),
        top: Math.min(Math.max(TOP, g.y), Math.max(TOP, vh - HEAD - w / SCREEN_RATIO)),
        width: w,
      }

  const begin = (kind: 'move' | 'size') => (e: RPointerEvent) => {
    if (phone || (kind === 'move' && (e.target as HTMLElement).closest('button'))) return
    e.preventDefault()
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    const rect = (e.currentTarget as HTMLElement).closest('.vo-screen-window')!.getBoundingClientRect()
    drag.current = { kind, x: e.clientX, y: e.clientY, start: { x: rect.left, y: rect.top, w: rect.width } }
  }
  const move = (e: RPointerEvent) => {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.x
    const dy = e.clientY - d.y
    if (d.kind === 'move') setScreenGeometry({ x: d.start.x + dx, y: d.start.y + dy })
    // The corner follows whichever of the pointer's moves makes the window bigger, so the shape stays the screen's.
    else setScreenGeometry({ w: Math.max(MIN_W, d.start.w + Math.max(dx, dy * SCREEN_RATIO)) })
  }
  const end = () => (drag.current = null)
  const handlers = (kind: 'move' | 'size') => ({ onPointerDown: begin(kind), onPointerMove: move, onPointerUp: end, onPointerCancel: end })

  const iconButton = (label: string, icon: React.ReactNode, onClick: () => void, opts: { on?: boolean; disabled?: boolean } = {}) => (
    <button className={`btn btn-sm ${opts.on ? 'btn-primary' : 'btn-ghost'}`} title={label} aria-label={label} aria-pressed={opts.on} disabled={opts.disabled} onClick={onClick}>
      {icon}
    </button>
  )
  return (
    <div className={`vo-screen-window ${phone ? 'sheet' : ''}`} style={style} role="dialog" aria-label={t('system.screen.title')}>
      <div className="vo-screen-window__head" {...handlers('move')}>
        <MonitorSmartphone size={15} className="flex-none text-accent-ink" />
        <b className="truncate text-[13px]">{t('system.screen.title')}</b>
        <div className="flex-1" />
        {iconButton(control ? t('system.screen.control_on') : t('system.screen.view_only'), control ? <LockOpen size={14} /> : <Lock size={14} />, toggle, { on: control, disabled: !touch && !control })}
        {iconButton(t('system.screen.full_screen'), <Maximize size={14} />, () => view.current?.requestFullscreen?.())}
        {iconButton(t('common.close'), <X size={14} />, () => setScreenPopped(false))}
      </div>
      <ScreenView ref={view} control={control} onTouch={setTouch} />
      {!phone && <div className="vo-screen-window__resize" {...handlers('size')} />}
    </div>
  )
}
