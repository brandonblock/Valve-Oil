// The network share (vo-services shares at /vo-shares/api): what the service answers, and what the UI makes of it.
import { t, type MessageKey } from '../i18n'
import { isRecord, text } from '../lib/json'

export type ShareKind = 'smb' | 'nfs' | 'ftp'
export const SHARE_KINDS: ShareKind[] = ['smb', 'nfs', 'ftp']

/** The share set up; `password` says whether one is saved. */
export type ShareSettings = { kind: ShareKind; server: string; folder: string; user: string; password: boolean }

export type ShareCopy = {
  id: number
  /** On the share, and among the printer's G-code files once it's whole. */
  path: string
  file: string
  size: number | null
  copied: number
  state: 'copying' | 'done' | 'failed'
  failure?: { code: string; detail: string }
}

export type ShareState = { share: ShareSettings | null; copy: ShareCopy | null }
export type ShareEntry = { name: string; folder: boolean; size: number; modified: number | null }
export type ShareListing = { entries: ShareEntry[]; more: boolean }

// The service's codes, each with its own message (files.share.error.<code>).
const CODES = ['address', 'folder', 'password', 'path', 'none', 'printing', 'waiting', 'space', 'storage', 'unreachable', 'signin', 'notfound', 'lost', 'cancelled', 'service']

/** A refusal in the UI's language. One without a message of its own comes with the server's words. */
export function shareErrorText(code: string, detail: string): string {
  if (CODES.includes(code)) return t(`files.share.error.${code}` as MessageKey)
  return detail ? t('files.share.error.other_detail', { detail }) : t('files.share.error.other')
}

export class ShareError extends Error {
  constructor(
    readonly code: string,
    detail = '',
  ) {
    super(shareErrorText(code, detail))
    this.name = 'ShareError'
  }
}

const NO_SERVICE = 'service'
/** The printer's own service, rather than the share's server, didn't answer. */
export const noShareService = () => new ShareError(NO_SERVICE)
/** The error for the service's refusal, or for an answer that isn't the service's. */
export const shareRefusal = (answer: unknown) => (isRecord(answer) && text(answer.code) ? new ShareError(text(answer.code), text(answer.detail)) : noShareService())

export type ShareForm = { kind: ShareKind; server: string; folder: string; user: string; password: string }

/** Whether the saved password goes with what the form names, which it does only for the same server and kind. */
export const keepsPassword = (form: ShareForm, saved: ShareSettings | null) => !!saved?.password && saved.kind === form.kind && saved.server === form.server.trim()

/** The body to save. The password is left out to keep the saved one, and NFS has neither a user nor a password. */
export function shareBody(form: ShareForm, saved: ShareSettings | null): Record<string, unknown> {
  const body: Record<string, unknown> = { kind: form.kind, server: form.server.trim(), folder: form.folder.trim() }
  if (form.kind === 'nfs') return body
  body.user = form.user.trim()
  if (form.password || !keepsPassword(form, saved)) body.password = form.password
  return body
}

/** Whether the printer leaves the share alone now: a print that runs or is paused, or commands still running. */
export const shareWaits = (printState: string | undefined, idleState: string | undefined) => printState === 'printing' || printState === 'paused' || idleState === 'Printing'

/** What a copy this page started leads to: its file to print, an error to show, or neither. */
export function copyOutcome(copy: ShareCopy | null, mine: number | null): { print: string } | { error: string } | null {
  if (!copy || copy.id !== mine || copy.state === 'copying') return null
  if (copy.state === 'done') return { print: copy.file }
  const failure = copy.failure ?? { code: 'other', detail: '' }
  if (failure.code === 'cancelled') return null
  return { error: failure.code === 'printing' ? t('files.share.stopped') : shareErrorText(failure.code, failure.detail) }
}
