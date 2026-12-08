// Shake&Tune's saved results for Motion: each tool's folder in config/vo_shaketune/, its results newest first, and
// the newest one read for the tool rail. A result file never changes once written, so a read is kept by its path.
import { useEffect, useMemo, useState } from 'react'
import { client } from '../../../state/printer'
import { useDirectory } from '../../../state/files'
import { parseResult, resultEntries, resultTool, SHAKETUNE_ROOT, shakeTuneFolder, type ResultEntry, type ShakeTuneResult, type ShakeTuneTool } from '../shaketune'
import { t } from '../../../i18n'

const cache = new Map<string, Promise<ShakeTuneResult>>()

export function readResult(path: string): Promise<ShakeTuneResult> {
  let p = cache.get(path)
  if (!p) {
    p = (async () => {
      const r = await fetch(client.fileUrl(SHAKETUNE_ROOT, path), { cache: 'no-store' })
      if (!r.ok) throw new Error(t('tune.shaketune.read_failed', { status: r.status }))
      const parsed = parseResult(await r.json(), resultTool(path) ?? undefined)
      if (!parsed) throw new Error(t('tune.shaketune.not_a_result'))
      return parsed
    })()
    cache.set(path, p)
    p.catch(() => cache.delete(path))
  }
  return p
}

/** Deletes a result through Moonraker's server.files.delete_file. */
export const deleteResult = (path: string) => {
  cache.delete(path)
  return client.call('server.files.delete_file', { path: `${SHAKETUNE_ROOT}/${path}` })
}

export const resultUrl = (path: string) => client.fileUrl(SHAKETUNE_ROOT, path)

/** A tool's results, newest first. */
export function useResults(tool: ShakeTuneTool) {
  const { dir, loading } = useDirectory(SHAKETUNE_ROOT, shakeTuneFolder(tool))
  const entries = useMemo<ResultEntry[]>(() => resultEntries(tool, (dir?.files ?? []).map((f) => ({ filename: f.name, modified: f.modified }))), [tool, dir])
  return { entries, loading: loading && !dir }
}

/** A result read from its path; null while it loads or when it can't be read. */
export function useResult(path: string | null | undefined) {
  const [state, setState] = useState<{ path: string; result: ShakeTuneResult | null; error: string | null } | null>(null)
  useEffect(() => {
    if (!path) return
    let live = true
    readResult(path).then(
      (result) => live && setState({ path, result, error: null }),
      (e: Error) => live && setState({ path, result: null, error: e.message }),
    )
    return () => {
      live = false
    }
  }, [path])
  return path && state?.path === path ? state : null
}
