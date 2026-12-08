// What the app shell mounts once the SSH console has opened on this page: the pop-out window, and the console's
// questions (a paste of several lines, the box to paste into where the browser can't read the clipboard, and a
// command that stops the print).
import { useEffect, useRef, useState, type PointerEvent as RPointerEvent } from 'react'
import { Minimize2, PanelBottom, PanelRight, ShieldCheck, SquareTerminal, TriangleAlert, X } from 'lucide-react'
import { Dialog, confirm } from '../ui'
import { useMedia } from '../../lib/browser'
import { useStore } from '../../lib/store'
import { t } from '../../i18n'
import { tr } from '../../i18n/rich'
import { ConsoleSurface } from './Surface'
import { ConsoleToolbar } from './SshConsole'
import { QuickCommands } from './QuickCommands'
import { answerPaste, answerStop, pasteInputRequests, requestPaste, setGeometry, setPopped, useSession, type WindowGeometry } from './session'
import './ssh-console.css'

export default function ConsoleHost() {
  const popped = useSession((s) => s.popped)
  return (
    <>
      {popped && <PopOutWindow />}
      <PasteAskDialog />
      <PasteInputDialog />
      <StopQuestion />
    </>
  )
}

const RAIL = 88
const TOP = 60
const MIN_W = 360
const MIN_H = 220

function PopOutWindow() {
  const g = useSession((s) => s.geometry)
  const phase = useSession((s) => s.console.phase)
  const signedIn = phase === 'attached' || phase === 'locked'
  const box = useRef<HTMLDivElement>(null)
  const phone = useMedia('(max-width: 767px)')
  const drag = useRef<{ kind: 'move' | 'se' | 'n' | 'w'; x: number; y: number; start: WindowGeometry } | null>(null)
  const [, setSize] = useState(0)
  useEffect(() => {
    const onResize = () => setSize((n) => n + 1)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  if (g.minimized)
    return (
      <button className="ssh-window-min" onClick={() => setGeometry({ minimized: false })}>
        <SquareTerminal size={16} /> {t('system.ssh.title')}
      </button>
    )

  const vw = window.innerWidth
  const vh = window.innerHeight
  const left = vw >= 768 ? RAIL : 0
  const style: React.CSSProperties =
    g.dock === 'bottom'
      ? { left, right: 0, bottom: 0, height: Math.min(Math.max(g.h, MIN_H), vh - TOP) }
      : g.dock === 'right'
        ? { top: TOP, right: 0, bottom: 0, width: Math.min(Math.max(g.w, MIN_W), vw - left) }
        : {
            left: Math.min(Math.max(0, g.x), vw - 120),
            top: Math.min(Math.max(TOP, g.y), vh - 60),
            width: Math.min(Math.max(g.w, MIN_W), vw),
            height: Math.min(Math.max(g.h, MIN_H), vh - TOP),
          }

  const begin = (kind: 'move' | 'se' | 'n' | 'w') => (e: RPointerEvent) => {
    if (phone || (kind === 'move' && (e.target as HTMLElement).closest('button'))) return
    e.preventDefault()
    ;(e.currentTarget as HTMLElement).setPointerCapture(e.pointerId)
    const rect = (e.currentTarget as HTMLElement).closest('.ssh-window')!.getBoundingClientRect()
    // Dragging a docked window by its title floats it under the pointer.
    const start = kind === 'move' && g.dock !== 'float' ? { ...g, dock: 'float' as const, x: e.clientX - Math.min(rect.width, g.w) / 2, y: e.clientY - 18, w: Math.min(g.w, 780), h: Math.min(g.h, 520) } : { ...g, x: rect.left, y: rect.top, w: rect.width, h: rect.height }
    drag.current = { kind, x: e.clientX, y: e.clientY, start }
    if (start.dock !== g.dock) setGeometry(start)
  }
  const move = (e: RPointerEvent) => {
    const d = drag.current
    if (!d) return
    const dx = e.clientX - d.x
    const dy = e.clientY - d.y
    if (d.kind === 'move') setGeometry({ x: d.start.x + dx, y: d.start.y + dy })
    else if (d.kind === 'se') setGeometry({ w: Math.max(MIN_W, d.start.w + dx), h: Math.max(MIN_H, d.start.h + dy) })
    else if (d.kind === 'n') setGeometry({ h: Math.max(MIN_H, d.start.h - dy) })
    else setGeometry({ w: Math.max(MIN_W, d.start.w - dx) })
  }
  const end = () => (drag.current = null)
  const handlers = (kind: 'move' | 'se' | 'n' | 'w') => ({ onPointerDown: begin(kind), onPointerMove: move, onPointerUp: end, onPointerCancel: end })

  const iconButton = (label: string, icon: React.ReactNode, onClick: () => void, on = false) => (
    <button className={`btn btn-sm ${on ? 'tool-on' : 'btn-ghost'}`} title={label} aria-label={label} onClick={onClick}>
      {icon}
    </button>
  )
  const cls = phone ? 'sheet' : g.dock === 'bottom' ? 'docked-bottom' : g.dock === 'right' ? 'docked-right' : ''
  return (
    <div className={`ssh-window ${cls}`} style={phone ? { top: document.querySelector('.topbar')?.getBoundingClientRect().bottom ?? TOP } : style} role="dialog" aria-label={t('system.ssh.title')}>
      {!phone && g.dock === 'float' && <div className="ssh-window-resize se" {...handlers('se')} />}
      {!phone && g.dock === 'bottom' && <div className="ssh-window-resize n" {...handlers('n')} />}
      {!phone && g.dock === 'right' && <div className="ssh-window-resize w" {...handlers('w')} />}
      <div className="ssh-window-head" {...handlers('move')}>
        <SquareTerminal size={15} className="flex-none text-accent-ink" />
        <b className="text-[13px]">{t('system.ssh.title')}</b>
        {signedIn && (
          <span className="pill tone-good px-2 py-0.5 text-[11.5px]">
            {/* i18n-ignore: the user the shell runs as */}
            <ShieldCheck size={13} /> qidi
          </span>
        )}
        <div className="flex-1" />
        {!phone && (
          <>
            {iconButton(t('system.ssh.window.dock_bottom'), <PanelBottom size={14} />, () => setGeometry({ dock: g.dock === 'bottom' ? 'float' : 'bottom' }), g.dock === 'bottom')}
            {iconButton(t('system.ssh.window.dock_right'), <PanelRight size={14} />, () => setGeometry({ dock: g.dock === 'right' ? 'float' : 'right' }), g.dock === 'right')}
          </>
        )}
        {!phone && iconButton(t('system.ssh.window.minimize'), <Minimize2 size={14} />, () => setGeometry({ minimized: true }))}
        {iconButton(t('system.ssh.window.close'), <X size={14} />, () => setPopped(false))}
      </div>
      <ConsoleToolbar onFullScreen={() => box.current?.querySelector<HTMLElement>('.ssh-frame')?.requestFullscreen?.()} />
      <div ref={box} className="flex min-h-0 flex-1 flex-col">
        <ConsoleSurface slot="window" compact />
      </div>
      <QuickCommands />
    </div>
  )
}

function PasteAskDialog() {
  const ask = useSession((s) => s.pasteAsk)
  if (!ask) return null
  const flagged = ask.flagged.map((i) => i + 1)
  return (
    <Dialog
      open
      onClose={() => answerPaste('cancel')}
      title={t('system.ssh.paste_ask.title', { count: ask.lines.length })}
      footer={
        <>
          <button className="btn btn-ghost" onClick={() => answerPaste('cancel')}>
            {t('common.cancel')}
          </button>
          <button className="btn" disabled={!ask.bracketed} title={ask.bracketed ? undefined : t('system.ssh.paste_ask.no_bracketed')} onClick={() => answerPaste('insert')}>
            {t('system.ssh.paste_ask.insert')}
          </button>
          <button className="btn btn-primary" onClick={() => answerPaste('run')}>
            {t('system.ssh.paste_ask.run')}
          </button>
        </>
      }
    >
      <div className="mb-3 text-ink-2">{t('system.ssh.paste_ask.body')}</div>
      <div className="ssh-pre">
        {ask.lines.map((l, i) => (
          <div key={i} className={ask.flagged.includes(i) ? 'flag' : ''}>
            <span className="ln">{i + 1}</span>
            {l}
          </div>
        ))}
      </div>
      {flagged.length > 0 && (
        <div className="hd-warn mt-3">
          <TriangleAlert size={16} className="mt-0.5 flex-none" />
          <span>{t('system.ssh.paste_ask.flagged', { count: flagged.length, lines: flagged.join(', ') })}</span>
        </div>
      )}
    </Dialog>
  )
}

function PasteInputDialog() {
  const request = useStore(pasteInputRequests, (r) => r)
  const [text, setText] = useState('')
  useEffect(() => setText(''), [request])
  if (!request) return null
  const close = () => pasteInputRequests.set(null)
  const submit = () => {
    close()
    requestPaste(text, request.run)
  }
  return (
    <Dialog
      open
      onClose={close}
      title={t('system.ssh.paste_input.title')}
      footer={
        <>
          <button className="btn btn-ghost" onClick={close}>
            {t('common.cancel')}
          </button>
          <button className="btn btn-primary" disabled={!text} onClick={submit}>
            {request.run ? t('system.ssh.paste_input.paste_run') : t('system.ssh.paste_input.paste')}
          </button>
        </>
      }
    >
      <textarea className="field code min-h-[140px]" autoFocus placeholder={t('system.ssh.paste_input.placeholder')} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} autoCapitalize="off" autoCorrect="off" />
    </Dialog>
  )
}

function StopQuestion() {
  const line = useSession((s) => s.confirmStop)
  useEffect(() => {
    if (!line) return
    void confirm({
      title: t('system.ssh.stop.title'),
      body: tr('system.ssh.stop.body', { command: <span className="code">{line}</span> }),
      confirm: t('system.ssh.stop.confirm'),
      danger: true,
    }).then(answerStop)
  }, [line])
  return null
}

