// The row of quick commands under the terminal: Valve Oil's, and the operator's own, saved in Moonraker's database for
// every browser. Each runs at the shell's prompt; one that stops a print asks first while one runs.
import { useState } from 'react'
import { Activity, FolderOpen, HardDrive, MemoryStick, Pencil, Plus, ScrollText, Server, Star, Wifi } from 'lucide-react'
import { Dialog, Field, confirm } from '../ui'
import { useDbItem, VALVE_OIL_UI } from '../../state/database'
import { usePrinter } from '../../state/printer'
import { attempt } from '../toast'
import { t, type MessageKey } from '../../i18n'
import { tr } from '../../i18n/rich'
import { QUICK_COMMANDS, commandById, stopsPrint } from './commands'
import { runCommand, useSession } from './session'

export type OperatorCommand = { name: string; command: string }

const ICONS: Record<(typeof QUICK_COMMANDS)[number], typeof ScrollText> = {
  klippy_follow: ScrollText,
  moonraker_log: ScrollText,
  status_services: Server,
  disk: HardDrive,
  memory: MemoryStick,
  top: Activity,
  network: Wifi,
  config: FolderOpen,
}

const printingNow = (state: unknown) => state === 'printing' || state === 'paused'

/** Runs a command at the prompt, asking first when it stops a print that's running. */
export async function runChecked(command: string, printing: boolean) {
  if (printing && stopsPrint(command)) {
    const ok = await confirm({
      title: t('system.ssh.stop.title'),
      body: tr('system.ssh.stop.body', { command: <span className="code">{command}</span> }),
      confirm: t('system.ssh.stop.confirm'),
      danger: true,
    })
    if (!ok) return
  }
  runCommand(command)
}

export function QuickCommands() {
  const atPrompt = useSession((s) => s.atPrompt && s.console.phase === 'attached')
  const printing = usePrinter((s) => printingNow(s.status.print_stats?.state))
  const [own, save] = useDbItem<OperatorCommand[]>(VALVE_OIL_UI, 'sshConsole.quickCommands', [])
  const [editing, setEditing] = useState<{ index: number; name: string; command: string } | null>(null)
  const list = Array.isArray(own) ? own.filter((c) => c && typeof c.name === 'string' && typeof c.command === 'string') : []
  const title = atPrompt ? undefined : t('system.ssh.quick.at_prompt')
  const store = (next: OperatorCommand[]) => void attempt(() => save(next))
  return (
    <div className="ssh-quick">
      <span className="section-label mr-1">{t('system.ssh.quick.label')}</span>
      {QUICK_COMMANDS.map((id) => {
        const Icon = ICONS[id]
        const entry = commandById(id)!
        return (
          <button key={id} type="button" className="choice" disabled={!atPrompt} title={title ?? entry.command} onClick={() => void runChecked(entry.command, printing)}>
            <Icon size={14} /> {t(`system.ssh.quick.${id}` as MessageKey)}
          </button>
        )
      })}
      {list.map((c, i) => (
        <span key={`${i}:${c.name}`} className="choice" title={c.command}>
          <button type="button" className="inline-flex items-center gap-1.5 border-0 bg-transparent p-0 font-[inherit] text-inherit" disabled={!atPrompt} title={title ?? c.command} onClick={() => void runChecked(c.command, printing)}>
            <Star size={14} /> {c.name}
          </button>
          <button type="button" className="edit border-0 bg-transparent p-0" aria-label={t('system.ssh.quick.edit', { name: c.name })} title={t('system.ssh.quick.edit', { name: c.name })} onClick={() => setEditing({ index: i, ...c })}>
            <Pencil size={12} />
          </button>
        </span>
      ))}
      <button type="button" className="choice add" onClick={() => setEditing({ index: -1, name: '', command: '' })}>
        <Plus size={14} /> {t('system.ssh.quick.add')}
      </button>
      {editing && (
        <EditDialog
          value={editing}
          onClose={() => setEditing(null)}
          onSave={(c) => {
            store(editing.index < 0 ? [...list, c] : list.map((o, i) => (i === editing.index ? c : o)))
            setEditing(null)
          }}
          onRemove={
            editing.index < 0
              ? undefined
              : () => {
                  store(list.filter((_, i) => i !== editing.index))
                  setEditing(null)
                }
          }
        />
      )}
    </div>
  )
}

function EditDialog({ value, onClose, onSave, onRemove }: { value: OperatorCommand & { index: number }; onClose: () => void; onSave: (c: OperatorCommand) => void; onRemove?: () => void }) {
  const [name, setName] = useState(value.name)
  const [command, setCommand] = useState(value.command)
  const ok = name.trim() && command.trim()
  const submit = () => ok && onSave({ name: name.trim(), command: command.trim() })
  return (
    <Dialog
      open
      onClose={onClose}
      title={value.index < 0 ? t('system.ssh.quick.add_title') : t('system.ssh.quick.edit_title')}
      footer={
        <>
          {onRemove && (
            <button className="btn btn-danger mr-auto" onClick={onRemove}>
              {t('common.remove')}
            </button>
          )}
          <button className="btn btn-ghost" onClick={onClose}>
            {t('common.cancel')}
          </button>
          <button className="btn btn-primary" disabled={!ok} onClick={submit}>
            {t('common.save')}
          </button>
        </>
      }
    >
      <form
        className="grid gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          submit()
        }}
      >
        <Field label={t('system.ssh.quick.name')}>
          <input className="field" value={name} autoFocus onChange={(e) => setName(e.target.value)} maxLength={40} />
        </Field>
        <Field label={t('system.ssh.quick.command')}>
          <input className="field code" value={command} onChange={(e) => setCommand(e.target.value)} spellCheck={false} autoCapitalize="off" autoCorrect="off" />
        </Field>
        <button type="submit" hidden />
      </form>
    </Dialog>
  )
}
