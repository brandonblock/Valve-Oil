// The terminal as the System tab and the pop-out window show it: the slot xterm.js renders into, what floats over it
// (suggestions, sign-in and the console's other states, the find bar, the right-click menu), the status strip, and on
// a touch screen the suggestion chips and the keys a phone keyboard lacks.
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import {
  ChevronDown,
  ChevronUp,
  ClipboardPaste,
  Clock,
  Copy,
  CornerDownLeft,
  Eraser,
  KeyRound,
  Lock,
  PictureInPicture2,
  Search,
  Server,
  Sparkles,
  TextCursorInput,
  Unplug,
  X,
} from 'lucide-react'
import { Spinner } from '../ui'
import { useMedia } from '../../lib/browser'
import { useStore } from '../../lib/store'
import { useTheme } from '../../lib/theme'
import { client } from '../../state/printer'
import { t, type MessageKey } from '../../i18n'
import { tr } from '../../i18n/rich'
import { toast } from '../toast'
import { waitLeft, type Suggestion } from './model'
import {
  acceptSuggestion,
  applyTheme,
  arrow,
  attachSlot,
  clearSearch,
  clearTerminal,
  copySelection,
  cursorGeometry,
  detachSlot,
  findRequests,
  fit,
  focusTerminal,
  pasteFromClipboard,
  reconnect,
  search,
  selectAll,
  sendKey,
  setLatch,
  setPopped,
  signIn,
  start,
  useSession,
  type Slot,
} from './session'
import './ssh-console.css'

const isMac = () => /Mac|iPhone|iPad/.test(navigator.platform)

export async function copyWithToast() {
  if (await copySelection()) toast(t('system.ssh.copied'))
  else toast(t('system.ssh.copy_failed'), 'error')
}

export function ConsoleSurface({ slot, className = '', compact = false }: { slot: Slot; className?: string; compact?: boolean }) {
  const screen = useRef<HTMLDivElement>(null)
  const frame = useRef<HTMLDivElement>(null)
  const owner = useSession((s) => s.slot)
  const phase = useSession((s) => s.console.phase)
  const ready = useSession((s) => s.ready)
  const coarse = useMedia('(pointer: coarse)')
  const [theme] = useTheme()
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null)
  const [findOpen, setFindOpen] = useState(false)
  const findRequest = useStore(findRequests, (n) => n)
  const firstFind = useRef(findRequest)

  useEffect(() => {
    const el = screen.current!
    start()
    attachSlot(slot, el)
    const ro = new ResizeObserver(() => fit())
    ro.observe(el)
    return () => {
      ro.disconnect()
      detachSlot(slot, el)
    }
  }, [slot])
  useEffect(() => applyTheme(), [theme, ready])
  useEffect(() => {
    if (findRequest !== firstFind.current && owner === slot) setFindOpen(true)
  }, [findRequest, owner, slot])

  const mine = owner === slot
  const attached = phase === 'attached'
  return (
    <div ref={frame} className={`ssh-frame ${className}`}>
      <div
        ref={screen}
        className="ssh-screen"
        onContextMenu={(e) => {
          if (!mine || !attached) return
          e.preventDefault()
          const r = e.currentTarget.getBoundingClientRect()
          setMenu({ x: Math.min(e.clientX - r.left, r.width - 240), y: Math.min(e.clientY - r.top, r.height - 270) })
        }}
      >
        {!mine && owner === 'window' && slot === 'tab' && (
          <Panel>
            <PictureInPicture2 size={22} className="text-accent-ink" />
            <div className="font-semibold">{t('system.ssh.window.in_window')}</div>
            <div>
              <button className="btn" onClick={() => setPopped(false)}>
                {t('system.ssh.window.bring_back')}
              </button>
            </div>
          </Panel>
        )}
        {mine && <StatePanel />}
        {mine && attached && !coarse && <Suggestions />}
        {mine && attached && findOpen && <FindBar onClose={() => (setFindOpen(false), clearSearch(), focusTerminal())} />}
        {menu && <ContextMenu at={menu} onClose={() => setMenu(null)} onFind={() => setFindOpen(true)} />}
      </div>
      {mine && attached && coarse && <PhoneRows />}
      <StatusStrip compact={compact || coarse} />
    </div>
  )
}

function Panel({ children }: { children: ReactNode }) {
  return (
    <div className="ssh-panel">
      <div className="ssh-panel-inner justify-items-center text-center">{children}</div>
    </div>
  )
}

function StatePanel() {
  const phase = useSession((s) => s.console.phase)
  const ended = useSession((s) => s.console.ended)
  if (phase === 'attached') return null
  if (phase === 'sign_in' || phase === 'locked') return <SignIn />
  if (phase === 'connecting')
    return (
      <Panel>
        <Spinner size={22} />
        <div className="text-ink-2">{t('system.ssh.state.connecting')}</div>
      </Panel>
    )
  const [text, button]: [MessageKey, MessageKey] =
    phase === 'elsewhere'
      ? ['system.ssh.state.elsewhere', 'system.ssh.state.use_here']
      : phase === 'ended'
        ? [ended?.reason === 'exit' ? 'system.ssh.state.exited' : 'system.ssh.state.ended', 'system.ssh.state.sign_in']
        : ['system.ssh.state.unavailable', 'system.ssh.state.retry']
  return (
    <Panel>
      <Unplug size={22} className="text-ink-3" />
      <div className="font-semibold">{t(text)}</div>
      <div>
        <button className="btn btn-primary" onClick={reconnect}>
          {t(button)}
        </button>
      </div>
    </Panel>
  )
}

function useTick(active: boolean) {
  const [, setN] = useState(0)
  useEffect(() => {
    if (!active) return
    const id = setInterval(() => setN((n) => n + 1), 1000)
    return () => clearInterval(id)
  }, [active])
}

function SignIn() {
  const state = useSession((s) => s.console)
  const [password, setPassword] = useState('')
  const field = useRef<HTMLInputElement>(null)
  const wait = waitLeft(state)
  useTick(wait > 0)
  useEffect(() => {
    if (state.notice === 'wrong') setPassword('')
    field.current?.focus()
  }, [state.notice, state.waitAt])
  const locked = state.phase === 'locked'
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (password && !wait && !state.pending) signIn(password)
  }
  const notice = state.notice === 'wrong' ? 'system.ssh.sign_in.wrong' : state.notice === 'full' ? 'system.ssh.sign_in.full' : state.notice === 'session_ended' ? 'system.ssh.sign_in.session_ended' : null
  return (
    <div className="ssh-panel">
      <form className="ssh-panel-inner" onSubmit={submit}>
        <div className="big-ic">{locked ? <Lock size={24} /> : <KeyRound size={24} />}</div>
        <h4>{locked ? t('system.ssh.sign_in.locked_title') : t('system.ssh.sign_in.title')}</h4>
        {notice && <div className={state.notice === 'session_ended' ? 'text-ink-2' : 'text-bad'}>{t(notice)}</div>}
        <label className="grid gap-1.5">
          <span className="lbl">{t('system.ssh.sign_in.password')}</span>
          <input ref={field} className="field" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} disabled={state.pending} />
        </label>
        <button className="btn btn-primary btn-lg w-full" type="submit" disabled={!password || wait > 0 || state.pending}>
          {state.pending ? <Spinner size={16} /> : <KeyRound size={17} />}
          {wait > 0 ? t('system.ssh.sign_in.wait', { seconds: wait }) : t('system.ssh.sign_in.connect')}
        </button>
      </form>
    </div>
  )
}

function Suggestions() {
  const line = useSession((s) => s.line)
  const list = useSession((s) => s.suggestions)
  const selected = useSession((s) => s.selected)
  const fontSize = useSession((s) => s.fontSize)
  if (!line || !list.length) return null
  const g = cursorGeometry()
  if (!g) return null
  const best = list[selected]
  const ghost = best?.prefix ? best.command.slice(line.replace(/^\s+/, '').length) : ''
  // Below the line when the list fits there, else above, else as many rows as fit on the roomier side, keeping the
  // chosen one in view: the list never covers the line being typed.
  const ROW = 50
  const FOOT = 48
  const below = g.height - (g.top + g.ch) - 8
  const above = g.top - 8
  const need = list.length * ROW + FOOT
  const down = need <= below || (need > above && below >= above)
  const rows = Math.max(1, Math.min(list.length, Math.floor(((down ? below : above) - FOOT) / ROW)))
  const first = Math.min(Math.max(0, selected - rows + 1), list.length - rows)
  const shown = list.slice(first, first + rows)
  const height = rows * ROW + FOOT
  const top = down ? g.top + g.ch + 4 : Math.max(4, g.top - height - 4)
  const width = Math.min(600, g.width - 16)
  const left = Math.max(8, Math.min(g.lineLeft - 8, g.width - width - 8))
  return (
    <>
      {ghost && (
        <div className="ssh-ghost" style={{ left: g.left, top: g.top, height: g.ch, fontSize }}>
          {ghost}
        </div>
      )}
      <div className="ssh-ac" style={{ top, left, width }} onMouseDown={(e) => e.preventDefault()}>
        {shown.map((s, i) => (
          <SuggestionRow key={s.command} s={s} typed={line} on={first + i === selected} onPick={() => acceptSuggestion(first + i)} />
        ))}
        <div className="ssh-ac-foot">
          <span>
            {/* i18n-ignore: a key's name */}
            <span className="ssh-kbd">Tab</span> {t('system.ssh.ac.accept')}
          </span>
          <span>
            {/* i18n-ignore: arrow keys */}
            <span className="ssh-kbd">↑</span>
            {/* i18n-ignore: arrow keys */}
            <span className="ssh-kbd">↓</span> {t('system.ssh.ac.choose')}
          </span>
          <span>
            {/* i18n-ignore: a key's name */}
            <span className="ssh-kbd">Esc</span> {t('system.ssh.ac.dismiss')}
          </span>
          <span className="ml-auto">
            <Sparkles size={13} /> {t('system.ssh.ac.source')}
          </span>
        </div>
      </div>
    </>
  )
}

function SuggestionRow({ s, typed, on, onPick }: { s: Suggestion; typed: string; on: boolean; onPick: () => void }) {
  const start = typed.replace(/^\s+/, '')
  const at = s.prefix ? 0 : s.command.indexOf(start.trim())
  const len = s.prefix ? start.length : at >= 0 ? start.trim().length : 0
  return (
    <button type="button" className={`ssh-ac-item ${on ? 'on' : ''}`} onClick={onPick}>
      <span className="ico">{s.entry ? <Server size={15} /> : <Clock size={15} />}</span>
      <span className="min-w-0">
        <span className="cmd block">
          {s.command.slice(0, Math.max(0, at))}
          <em>{s.command.slice(Math.max(0, at), Math.max(0, at) + len)}</em>
          {s.command.slice(Math.max(0, at) + len)}
        </span>
        <span className="desc block">{s.entry ? t(`system.ssh.commands.${s.entry.id}` as MessageKey) : t('system.ssh.ac.history')}</span>
      </span>
      {s.stopsPrint ? <span className="pill tone-warn px-2 py-0.5 text-[11.5px]">{t('system.ssh.ac.stops')}</span> : s.entry ? <span className="chip">{t(`system.ssh.groups.${s.entry.group}` as MessageKey)}</span> : <span className="chip">{t('system.ssh.ac.history')}</span>}
    </button>
  )
}

function FindBar({ onClose }: { onClose: () => void }) {
  const [text, setText] = useState('')
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => input.current?.focus(), [])
  return (
    <div className="ssh-find">
      <Search size={15} className="ml-1.5 text-ink-3" />
      <input
        ref={input}
        className="field py-1"
        placeholder={t('system.ssh.find.placeholder')}
        value={text}
        onChange={(e) => {
          setText(e.target.value)
          search(e.target.value)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') search(text, e.shiftKey)
          if (e.key === 'Escape') onClose()
        }}
      />
      <button className="btn btn-sm btn-ghost" title={t('system.ssh.find.previous')} aria-label={t('system.ssh.find.previous')} onClick={() => search(text, true)}>
        <ChevronUp size={14} />
      </button>
      <button className="btn btn-sm btn-ghost" title={t('system.ssh.find.next')} aria-label={t('system.ssh.find.next')} onClick={() => search(text)}>
        <ChevronDown size={14} />
      </button>
      <button className="btn btn-sm btn-ghost" title={t('system.ssh.find.close')} aria-label={t('system.ssh.find.close')} onClick={onClose}>
        <X size={14} />
      </button>
    </div>
  )
}

function ContextMenu({ at, onClose, onFind }: { at: { x: number; y: number }; onClose: () => void; onFind: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const hasSelection = useSession((s) => s.hasSelection)
  const mac = isMac()
  useEffect(() => {
    const away = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) onClose()
    }
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('pointerdown', away, true)
    document.addEventListener('keydown', esc)
    ref.current?.querySelector('button')?.focus()
    return () => {
      document.removeEventListener('pointerdown', away, true)
      document.removeEventListener('keydown', esc)
    }
  }, [onClose])
  const item = (icon: ReactNode, label: string, keys: string | null, action: () => void, disabled = false) => (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      onClick={() => {
        onClose()
        action()
      }}
    >
      {icon}
      {label}
      {keys && <span className="k">{keys}</span>}
    </button>
  )
  return (
    <div ref={ref} className="menu ssh-menu" role="menu" style={{ left: Math.max(4, at.x), top: Math.max(4, at.y) }}>
      {/* i18n-ignore: shortcut keys */}
      {item(<Copy size={15} />, t('system.ssh.menu.copy'), mac ? '⌘C' : 'Ctrl+Shift+C', () => void copyWithToast(), !hasSelection)}
      {/* i18n-ignore: shortcut keys */}
      {item(<ClipboardPaste size={15} />, t('system.ssh.menu.paste'), mac ? '⌘V' : 'Ctrl+Shift+V', () => void pasteFromClipboard())}
      {item(<CornerDownLeft size={15} />, t('system.ssh.menu.paste_run'), null, () => void pasteFromClipboard(true))}
      <hr />
      {item(<TextCursorInput size={15} />, t('system.ssh.menu.select_all'), null, selectAll)}
      {/* i18n-ignore: shortcut keys */}
      {item(<Search size={15} />, t('system.ssh.menu.find'), mac ? '⌘⇧F' : 'Ctrl+Shift+F', onFind)}
      <hr />
      {item(<Eraser size={15} />, t('system.ssh.menu.clear'), null, clearTerminal)}
    </div>
  )
}

function StatusStrip({ compact }: { compact: boolean }) {
  const phase = useSession((s) => s.console.phase)
  const cols = useSession((s) => s.cols)
  const rows = useSession((s) => s.rows)
  const host = new URL(client.httpBase).hostname
  const kbd = (c: ReactNode) => <span className="ssh-kbd">{c}</span>
  const label: MessageKey =
    phase === 'attached' ? 'system.ssh.status.connected' : phase === 'locked' ? 'system.ssh.status.locked' : phase === 'connecting' ? 'system.ssh.status.connecting' : 'system.ssh.status.offline'
  return (
    <div className="ssh-strip">
      <span className="text-ink-2">{t(label)}</span>
      <span className="sep" />
      {/* i18n-ignore: the user and the printer's address */}
      <span className="code truncate text-[12px]">qidi@{host}</span>
      <span className="flex-1" />
      {!compact && phase === 'attached' && (
        <>
          {/* i18n-ignore: the terminal's size */}
          <span className="num">{cols} × {rows}</span>
          <span className="sep" />
          <span>{t('system.ssh.select_to_copy')}</span>
          <span className="sep" />
          <span className="flex items-center gap-1">{tr(isMac() ? 'system.ssh.paste_keys_mac' : 'system.ssh.paste_keys', {}, { k: kbd })}</span>
        </>
      )}
    </div>
  )
}

/** On a touch screen: the suggestions as chips, and the keys a phone keyboard lacks. */
function PhoneRows() {
  const line = useSession((s) => s.line)
  const list = useSession((s) => s.suggestions)
  const latch = useSession((s) => s.latch)
  const keys: { label: string; on?: boolean; press: () => void }[] = [
    // i18n-ignore: a key's name
    { label: 'Esc', press: () => sendKey('\x1b') },
    // i18n-ignore: a key's name
    { label: 'Tab', press: () => sendKey('\t') },
    // i18n-ignore: a key's name
    { label: 'Ctrl', on: latch.ctrl, press: () => setLatch('ctrl') },
    // i18n-ignore: a key's name
    { label: 'Alt', on: latch.alt, press: () => setLatch('alt') },
    { label: '←', press: () => arrow('D') },
    { label: '↑', press: () => arrow('A') },
    { label: '↓', press: () => arrow('B') },
    { label: '→', press: () => arrow('C') },
  ]
  const typed = (line ?? '').replace(/^\s+/, '')
  return (
    <>
      {line && list.length > 0 && (
        <div className="ssh-chips">
          {list.map((s, i) => (
            <button key={s.command} type="button" className={`choice ${i === 0 ? 'on' : ''}`} onMouseDown={(e) => e.preventDefault()} onClick={() => acceptSuggestion(i)}>
              {s.prefix ? s.command.slice(Math.max(0, typed.lastIndexOf(' ', typed.length - 1) + 1)) : s.command}
            </button>
          ))}
        </div>
      )}
      <div className="ssh-keys">
        {keys.map((k) => (
          <button key={k.label} type="button" className={`ssh-key ${k.on ? 'on' : ''}`} onMouseDown={(e) => e.preventDefault()} onClick={k.press}>
            {k.label}
          </button>
        ))}
      </div>
    </>
  )
}
