// The SSH console window's toolbar: copy, paste, and clear; the text size; full screen; and disconnect.
import { ClipboardPaste, Copy, Eraser, Maximize, Minus, Plus, Type, Unplug } from 'lucide-react'
import { t } from '../../i18n'
import { copyWithToast } from './Surface'
import { FONT_MAX, FONT_MIN, clearTerminal, disconnect, pasteFromClipboard, setFontSize, useSession } from './session'

export function ConsoleToolbar({ onFullScreen }: { onFullScreen: () => void }) {
  const phase = useSession((s) => s.console.phase)
  const hasSelection = useSession((s) => s.hasSelection)
  const fontSize = useSession((s) => s.fontSize)
  const live = phase === 'attached'
  const signedIn = live || phase === 'locked'
  const button = (label: string, icon: React.ReactNode, onClick: () => void, opts: { disabled?: boolean; danger?: boolean; text?: boolean } = {}) => (
    <button className={`btn btn-sm ${opts.danger ? 'btn-danger' : 'btn-ghost'}`} title={label} aria-label={label} disabled={opts.disabled} onClick={onClick}>
      {icon}
      {opts.text && <span className="ssh-tool-text">{label}</span>}
    </button>
  )
  const divider = <span className="mx-0.5 w-px self-stretch bg-line" />
  return (
    <div className="ssh-window-tools">
      {button(t('system.ssh.copy'), <Copy size={14} />, () => void copyWithToast(), { disabled: !live || !hasSelection, text: true })}
      {button(t('system.ssh.paste'), <ClipboardPaste size={14} />, () => void pasteFromClipboard(), { disabled: !live, text: true })}
      {button(t('system.ssh.clear'), <Eraser size={14} />, clearTerminal, { disabled: !live, text: true })}
      {divider}
      {button(t('system.ssh.smaller'), <Minus size={14} />, () => setFontSize(fontSize - 1), { disabled: fontSize <= FONT_MIN })}
      <span className="flex items-center gap-1 text-[12.5px] font-semibold text-ink-2" title={t('system.ssh.text_size')}>
        <Type size={14} />
        <span className="num">{fontSize}</span>
      </span>
      {button(t('system.ssh.larger'), <Plus size={14} />, () => setFontSize(fontSize + 1), { disabled: fontSize >= FONT_MAX })}
      {divider}
      {button(t('system.ssh.full_screen'), <Maximize size={14} />, onFullScreen)}
      <span className="flex-1" />
      {signedIn && button(t('system.ssh.disconnect'), <Unplug size={14} />, disconnect, { danger: true, text: true })}
    </div>
  )
}
