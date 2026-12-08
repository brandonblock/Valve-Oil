// System → SSH console: the shell in a card with its toolbar and quick commands.
import { useEffect, useRef } from 'react'
import { ClipboardPaste, Copy, Eraser, Maximize, Minus, PictureInPicture2, Plus, ShieldCheck, SquareTerminal, Type, Unplug } from 'lucide-react'
import { Card } from '../ui'
import { t } from '../../i18n'
import { markLoaded } from './launcher'
import { ConsoleSurface, copyWithToast } from './Surface'
import { QuickCommands } from './QuickCommands'
import { FONT_MAX, FONT_MIN, clearTerminal, disconnect, pasteFromClipboard, setFontSize, setPopped, useSession } from './session'

export function SshConsole() {
  const phase = useSession((s) => s.console.phase)
  const hasSelection = useSession((s) => s.hasSelection)
  const fontSize = useSession((s) => s.fontSize)
  const popped = useSession((s) => s.popped)
  const frame = useRef<HTMLDivElement>(null)
  useEffect(() => markLoaded(), [])
  const live = phase === 'attached'
  const signedIn = live || phase === 'locked'
  const divider = <span className="mx-1 w-px self-stretch bg-line" />
  return (
    <Card
      title={
        <>
          {t('system.ssh.title')}
          {signedIn && (
            <span className="pill tone-good ml-1.5 px-2 py-0.5 text-[11.5px]">
              {/* i18n-ignore: the user the shell runs as */}
              <ShieldCheck size={13} /> qidi
            </span>
          )}
        </>
      }
      icon={<SquareTerminal size={15} />}
      aside={
        <span className="flex flex-wrap items-center justify-end gap-1.5">
          <button className="btn btn-sm btn-ghost" aria-label={t('system.ssh.copy')} disabled={!live || !hasSelection} onClick={() => void copyWithToast()}>
            <Copy size={14} /> <span className="hidden md:inline">{t('system.ssh.copy')}</span>
          </button>
          <button className="btn btn-sm btn-ghost" aria-label={t('system.ssh.paste')} disabled={!live} onClick={() => void pasteFromClipboard()}>
            <ClipboardPaste size={14} /> <span className="hidden md:inline">{t('system.ssh.paste')}</span>
          </button>
          <button className="btn btn-sm btn-ghost" aria-label={t('system.ssh.clear')} disabled={!live} onClick={clearTerminal}>
            <Eraser size={14} /> <span className="hidden md:inline">{t('system.ssh.clear')}</span>
          </button>
          {divider}
          <button className="btn btn-sm" disabled={fontSize <= FONT_MIN} title={t('system.ssh.smaller')} aria-label={t('system.ssh.smaller')} onClick={() => setFontSize(fontSize - 1)}>
            <Minus size={14} />
          </button>
          <span className="flex items-center gap-1 text-[12.5px] font-semibold text-ink-2" title={t('system.ssh.text_size')}>
            <Type size={14} />
            <span className="num">{fontSize}</span>
          </span>
          <button className="btn btn-sm" disabled={fontSize >= FONT_MAX} title={t('system.ssh.larger')} aria-label={t('system.ssh.larger')} onClick={() => setFontSize(fontSize + 1)}>
            <Plus size={14} />
          </button>
          {divider}
          <button className={`btn btn-sm ${popped ? 'tool-on' : ''}`} aria-label={t('system.ssh.pop_out')} aria-pressed={popped} onClick={() => setPopped(!popped)}>
            <PictureInPicture2 size={14} /> <span className="hidden md:inline">{t('system.ssh.pop_out')}</span>
          </button>
          <button className="btn btn-sm" aria-label={t('system.ssh.full_screen')} disabled={popped} onClick={() => frame.current?.querySelector<HTMLElement>('.ssh-frame')?.requestFullscreen?.()}>
            <Maximize size={14} /> <span className="hidden md:inline">{t('system.ssh.full_screen')}</span>
          </button>
          {signedIn && (
            <button className="btn btn-sm btn-danger" aria-label={t('system.ssh.disconnect')} onClick={disconnect}>
              <Unplug size={14} /> <span className="hidden md:inline">{t('system.ssh.disconnect')}</span>
            </button>
          )}
        </span>
      }
    >
      <div ref={frame}>
        <ConsoleSurface slot="tab" className="ssh-tab" />
      </div>
      <QuickCommands />
    </Card>
  )
}
