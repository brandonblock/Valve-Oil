// Settings → Network share: the one share Files offers. Saving has the printer open it first, so what's saved worked.
import { useEffect, useState, type FormEvent } from 'react'
import { FolderSync } from 'lucide-react'
import { confirm, Notice, Segmented, Spinner } from '../ui'
import { attempt, toast } from '../toast'
import { errorText } from '../../lib/browser'
import { readShare, removeShare, saveShare, useShare } from '../../state/share'
import { keepsPassword, SHARE_KINDS, shareBody, type ShareForm, type ShareKind, type ShareSettings } from '../../state/share-model'
import { Row, SettingsCard, WaitingCard } from './common'
import { t } from '../../i18n'

// Each protocol's name, the same in every language.
const NAMES: Record<ShareKind, string> = { smb: 'SMB', nfs: 'NFS', ftp: 'FTP' }
const FOLDERS: Record<ShareKind, string> = { smb: 'prints', nfs: '/volume1/prints', ftp: '/prints' }

const formOf = (share: ShareSettings | null): ShareForm => ({ kind: share?.kind ?? 'smb', server: share?.server ?? '', folder: share?.folder ?? '', user: share?.user ?? '', password: '' })

export function NetworkShareSettings() {
  const state = useShare()
  const [error, setError] = useState('')
  const load = () => void (setError(''), readShare().catch((e) => setError(errorText(e))))
  useEffect(load, [])
  if (!state)
    return (
      <WaitingCard title={t('settings.share.title')} icon={<FolderSync size={14} />} waiting={!error}>
        {error || t('common.loading')}
        {error && (
          <button className="btn btn-sm" onClick={load}>
            {t('common.try_again')}
          </button>
        )}
      </WaitingCard>
    )
  // The form starts over with what's saved.
  return <ShareFormCard key={JSON.stringify(state.share)} saved={state.share} />
}

function ShareFormCard({ saved }: { saved: ShareSettings | null }) {
  const [form, setForm] = useState(() => formOf(saved))
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const set = (changes: Partial<ShareForm>) => setForm((f) => ({ ...f, ...changes }))
  const signsIn = form.kind !== 'nfs'
  const ready = form.server.trim() !== '' && (form.kind === 'ftp' || form.folder.trim() !== '')

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!ready || working) return
    setWorking(true)
    setError('')
    try {
      await saveShare(shareBody(form, saved))
      toast(t('settings.share.saved'))
    } catch (e) {
      setError(errorText(e))
    }
    setWorking(false)
  }
  const remove = async () => {
    const ok = await confirm({ title: t('settings.share.remove_title'), body: t('settings.share.remove_body'), confirm: t('common.remove'), danger: true })
    if (ok) await attempt(removeShare)
  }

  return (
    <SettingsCard title={t('settings.share.title')} icon={<FolderSync size={14} />}>
      <form className="grid divide-y divide-line" onSubmit={submit} noValidate>
        <Row title={t('settings.share.kind')}>
          <Segmented value={form.kind} onChange={(kind) => set({ kind })} label={t('settings.share.kind')} options={SHARE_KINDS.map((kind) => ({ value: kind, label: NAMES[kind] }))} />
        </Row>
        <Row title={t('settings.share.server')} wide>
          {/* i18n-ignore: an example address */}
          <input className="field w-full" value={form.server} onChange={(e) => set({ server: e.target.value })} aria-label={t('settings.share.server')} placeholder="192.168.1.20" spellCheck={false} autoCapitalize="off" autoComplete="off" />
        </Row>
        <Row title={t('settings.share.folder')} wide>
          <input className="field w-full" value={form.folder} onChange={(e) => set({ folder: e.target.value })} aria-label={t('settings.share.folder')} placeholder={FOLDERS[form.kind]} spellCheck={false} autoCapitalize="off" autoComplete="off" />
        </Row>
        {signsIn && (
          <Row title={t('settings.share.user')} wide>
            <input className="field w-full" value={form.user} onChange={(e) => set({ user: e.target.value })} aria-label={t('settings.share.user')} spellCheck={false} autoCapitalize="off" autoComplete="off" />
          </Row>
        )}
        {signsIn && (
          <Row title={t('settings.share.password')} wide>
            <input className="field w-full" type="password" value={form.password} onChange={(e) => set({ password: e.target.value })} aria-label={t('settings.share.password')} placeholder={keepsPassword(form, saved) ? '••••••••' : undefined} autoComplete="new-password" />
          </Row>
        )}
        <div className="grid gap-2.5 py-3 last:pb-0">
          {error && (
            <Notice tone="bad" onClose={() => setError('')}>
              {error}
            </Notice>
          )}
          <div className="flex justify-end gap-2">
            {saved && (
              <button type="button" className="btn btn-ghost" onClick={remove} disabled={working}>
                {t('common.remove')}
              </button>
            )}
            <button type="submit" className="btn btn-primary" disabled={working || !ready}>
              {working && <Spinner size={13} />} {t('common.save')}
            </button>
          </div>
        </div>
      </form>
    </SettingsCard>
  )
}
