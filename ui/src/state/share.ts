// The network share's service on the printer, vo-services shares at /vo-shares/api (share-model.ts has its data). It
// is asked when Files or the share's settings open, when either changes something, and while a copy runs, never on a
// timer otherwise. Asking for its state doesn't contact the share.
import { serviceRequest } from '../lib/service-request'
import { createStore, useStore } from '../lib/store'
import { serviceOrigin, usePrinter } from './printer'
import { noShareService, shareRefusal, shareWaits, type ShareCopy, type ShareListing, type ShareState } from './share-model'

/** Null until the service answered. */
const state = createStore<ShareState | null>(null)

function request(path: string, body?: Record<string, unknown>): Promise<unknown> {
  return serviceRequest(`${serviceOrigin()}/vo-shares/api`, path, 'shares', {
    unreachable: noShareService,
    refused: (_response, answer) => shareRefusal(answer),
    invalid: noShareService,
  }, body ? { method: 'POST', body } : {})
}

const keep = (answer: unknown) => {
  const next = answer as ShareState
  state.set(next)
  return next
}

export const readShare = () => request('/state').then(keep)
/** Answers once the share opened with these settings and they're saved. */
export const saveShare = (body: Record<string, unknown>) => request('/save', body).then(keep)
export const removeShare = () => request('/remove', {}).then(keep)
export const listShare = (path: string) => request('/list', { path }) as Promise<ShareListing>
export const cancelShareCopy = (id: number) => request('/cancel', { id })
export async function copyFromShare(path: string): Promise<ShareCopy> {
  const { copy } = (await request('/copy', { path })) as { copy: ShareCopy }
  state.set((s) => s && { ...s, copy })
  return copy
}

export const useShare = () => useStore(state, (s) => s)

/** Whether Files offers the share: one is set up and the printer has nothing under way. */
export function useShareOffered() {
  const share = useStore(state, (s) => !!s?.share)
  return usePrinter((s) => !shareWaits(s.status.print_stats?.state as string | undefined, s.status.idle_timeout?.state as string | undefined)) && share
}
