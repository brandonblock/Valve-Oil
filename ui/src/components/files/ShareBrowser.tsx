import { useCallback, useEffect, useMemo, useState } from 'react'
import { ChevronRight, House, RefreshCw } from 'lucide-react'
import { Card, Empty, Notice, SearchField, SortHeader, Spinner } from '../ui'
import { attempt } from '../toast'
import { errorText, useWide } from '../../lib/browser'
import { displayName, fmtSize } from '../../lib/format'
import { fmtDate } from './cells'
import { EntryIcon, MoreRows, PAGE_ROWS } from './FileBrowser'
import { joinPath, sortEntries, type FsEntry } from './fs'
import { cancelShareCopy, copyFromShare, listShare, useShare } from '../../state/share'
import type { ShareCopy } from '../../state/share-model'
import { t } from '../../i18n'

type Sort = { by: 'name' | 'modified' | 'size'; desc: boolean }

/**
 * A folder of the network share. It's read when opened and when Refresh is pressed. Picking a file has the printer copy it, and
 * `onCopy` gets the copy, which opens the print dialog once it's whole.
 */
export function ShareBrowser({ path, dirHref, onCopy }: { path: string; dirHref: (path: string) => string; onCopy: (copy: ShareCopy) => void }) {
  const state = useShare()
  const copying = state?.copy?.state === 'copying' ? state.copy : null
  const [listed, setListed] = useState<{ entries: FsEntry[]; more: boolean } | null>(null)
  const [error, setError] = useState('')
  const [turn, setTurn] = useState(0)
  const [starting, setStarting] = useState(false)
  const [query, setQuery] = useState('')
  const [sort, setSort] = useState<Sort>({ by: 'name', desc: false })
  const [shown, setShown] = useState(PAGE_ROWS)
  const wide = useWide()
  const busy = !!copying

  useEffect(() => {
    // The printer uses the share for one thing at a time, so the folder waits for a copy to end.
    if (busy) return
    let current = true
    setError('')
    listShare(path).then(
      (listing) =>
        current &&
        setListed({
          entries: listing.entries.map((e) => ({ kind: e.folder ? 'dir' : 'file', name: e.name, path: joinPath(path, e.name), size: e.size, modified: e.modified ?? 0, permissions: 'r' })),
          more: listing.more,
        }),
      // A share that waits for the printer is about to leave Files, or comes back with a refresh.
      (e) => current && setError(errorText(e)),
    )
    return () => void (current = false)
  }, [path, turn, busy])
  // Another folder starts empty, at its first page, without the last one's search.
  const [place, setPlace] = useState(path)
  if (place !== path) {
    setPlace(path)
    setListed(null)
    setQuery('')
    setShown(PAGE_ROWS)
  }
  const refresh = useCallback(() => (setListed(null), setTurn((n) => n + 1)), [])

  const entries = useMemo(() => {
    const q = query.trim().toLowerCase()
    return sortEntries((listed?.entries ?? []).filter((e) => e.name.toLowerCase().includes(q)), sort.by, sort.desc)
  }, [listed, query, sort])
  const loading = !listed && !error

  const open = async (e: FsEntry) => {
    if (e.kind === 'dir') return void (location.hash = dirHref(e.path))
    setStarting(true)
    const copy = await attempt(() => copyFromShare(e.path))
    setStarting(false)
    if (copy) onCopy(copy)
  }

  const parts = path ? path.split('/') : []
  const crumb = (label: string, to: string, last: boolean) => (
    <a href={dirHref(to)} className={`btn btn-ghost btn-sm max-w-[220px] ${last ? 'text-ink!' : ''}`}>
      {to === '' && <House size={14} />} <span className="truncate">{label}</span>
    </a>
  )

  const name = (e: FsEntry) => (
    <span className="flex min-w-0 flex-1 items-center gap-2.5">
      <span className="grid h-9 w-9 flex-none place-items-center overflow-hidden rounded-md well">
        <EntryIcon entry={e} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate font-medium" title={e.name}>
          {e.name}
        </span>
        {!wide && <span className="block truncate text-[12px] text-ink-3">{e.kind === 'dir' ? t('files.browser.folder') : [fmtSize(e.size), fmtDate(e.modified)].join(' · ')}</span>}
      </span>
    </span>
  )
  const page = entries.slice(0, shown)
  const header = (by: Sort['by'], label: string) => <SortHeader label={label} on={sort.by === by} desc={sort.desc} onSort={() => setSort({ by, desc: sort.by === by ? !sort.desc : by !== 'name' })} />
  const rows = wide ? (
    <div className="overflow-x-auto">
      <table className="table">
        <thead>
          <tr>
            {header('name', t('common.name'))}
            {header('modified', t('files.columns.modified'))}
            {header('size', t('files.columns.size'))}
          </tr>
        </thead>
        <tbody>
          {page.map((e) => (
            <tr key={e.path} className="cursor-pointer" onClick={() => !starting && open(e)}>
              <td className="max-w-[420px] min-w-[200px]">
                <button className="flex w-full min-w-0 border-0 bg-transparent p-0 text-left text-inherit" disabled={starting}>
                  {name(e)}
                </button>
              </td>
              <td className="num whitespace-nowrap text-ink-2">{fmtDate(e.modified)}</td>
              <td className="num whitespace-nowrap text-ink-2">{e.kind === 'dir' ? '—' : fmtSize(e.size)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <div className="grid gap-0.5">
      {page.map((e) => (
        <button key={e.path} className="flex min-w-0 items-center gap-2.5 border-0 bg-transparent px-1 py-2 text-left text-inherit" disabled={starting} onClick={() => open(e)}>
          {name(e)}
        </button>
      ))}
    </div>
  )

  return (
    <Card>
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <nav className="flex min-w-0 flex-1 flex-wrap items-center gap-0.5" aria-label={t('files.browser.folder')}>
            {crumb(t('files.share.tab'), '', !parts.length)}
            {parts.map((p, i) => {
              const to = parts.slice(0, i + 1).join('/')
              return (
                <span key={to} className="flex min-w-0 items-center gap-0.5">
                  <ChevronRight size={14} className="flex-none text-ink-3" />
                  {crumb(p, to, i === parts.length - 1)}
                </span>
              )
            })}
          </nav>
          <span className="text-[12px] font-semibold text-ink-3">
            {(loading || starting) && !copying && <Spinner size={12} className="mr-1.5 align-[-2px]" />}
            {listed && !copying && t('files.browser.items', { count: entries.length })}
          </span>
        </div>
        {copying ? (
          <CopyProgress copy={copying} />
        ) : (
          <>
            <div className="flex items-center gap-2">
              <SearchField className="min-w-[180px] flex-1" placeholder={query ? '' : t('common.search')} value={query} onChange={setQuery} clearLabel={t('files.browser.clear_search')} />
              <button className="iconbtn" onClick={refresh} disabled={loading} aria-label={t('common.refresh')} title={t('common.refresh')}>
                <RefreshCw size={16} />
              </button>
            </div>
            {error ? (
              <Notice
                tone="warn"
                action={
                  <button className="btn btn-sm" onClick={refresh}>
                    {t('common.try_again')}
                  </button>
                }
              >
                {error}
              </Notice>
            ) : (
              listed && (entries.length ? rows : <Empty>{query ? t('files.browser.no_results') : t('files.share.empty')}</Empty>)
            )}
            {!error && shown < entries.length && <MoreRows key={shown} onSeen={() => setShown((n) => n + PAGE_ROWS)} />}
            {!error && listed?.more && <Notice tone="info">{t('files.share.more', { limit: listed.entries.length })}</Notice>}
          </>
        )}
      </div>
    </Card>
  )
}

function CopyProgress({ copy }: { copy: ShareCopy }) {
  const [cancelling, setCancelling] = useState(false)
  const cancel = async () => {
    setCancelling(true)
    if ((await attempt(() => cancelShareCopy(copy.id))) === undefined) setCancelling(false)
  }
  const done = copy.size ? copy.copied / copy.size : 0
  return (
    <div className="grid gap-3 py-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="truncate font-medium">{t('files.share.copying', { name: displayName(copy.path) })}</div>
          <div className="num text-[12.5px] text-ink-3">{copy.size == null ? t('common.loading') : t('files.share.progress', { copied: fmtSize(copy.copied), size: fmtSize(copy.size) })}</div>
        </div>
        <button className="btn btn-sm" onClick={cancel} disabled={cancelling}>
          {cancelling && <Spinner size={13} />} {t('common.cancel')}
        </button>
      </div>
      <div className="bar h-1.5" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(done * 100)} aria-label={t('files.share.copying', { name: displayName(copy.path) })}>
        <i style={{ width: `${Math.round(done * 100)}%` }} />
      </div>
    </div>
  )
}
