// The SSH console's logic that needs no terminal or socket, so it can be tested: reading the command line from the
// terminal's buffer between the shell's prompt marks, ranking suggestions, checking a paste, and the page's state as
// the service's messages arrive (openspec/changes/archive/2026-12-08-add-ssh-console/design.md has the protocol).
import { COMMANDS, stopsPrint, type ConsoleCommand } from './commands'

// ---- The command line ----

/** The rows of the terminal's buffer the reader needs: text with trailing blanks kept, and whether a row continues the one above. */
export type BufferRows = { line: (y: number) => { text: string; wrapped: boolean } | undefined; length: number }

/**
 * The command line typed at the shell's prompt: the text from where the prompt ended (the `B` mark) to the cursor,
 * across rows the terminal wrapped. Null when the cursor isn't at the end of it, or the line doesn't continue from
 * the mark, as while bash's reverse search shows its own prompt.
 */
export function commandLine(rows: BufferRows, mark: { y: number; x: number }, cursor: { y: number; x: number }): string | null {
  if (cursor.y < mark.y || (cursor.y === mark.y && cursor.x < mark.x)) return null
  let text = ''
  for (let y = mark.y; y <= cursor.y; y++) {
    const row = rows.line(y)
    if (!row) return null
    if (y > mark.y && !row.wrapped) return null
    const start = y === mark.y ? mark.x : 0
    if (y === cursor.y) {
      if (row.text.slice(cursor.x).trim()) return null
      text += row.text.slice(start, cursor.x).padEnd(cursor.x - start, ' ')
    } else text += row.text.slice(start)
  }
  // Nothing typed may follow on a row the line wraps onto.
  for (let y = cursor.y + 1; y < rows.length; y++) {
    const row = rows.line(y)
    if (!row?.wrapped) break
    if (row.text.trim()) return null
  }
  return text
}

// ---- Suggestions ----

export type Suggestion = {
  command: string
  /** Valve Oil's entry for it, with its description and tag. */
  entry?: ConsoleCommand
  /** It starts with the typed line, so accepting it types only the rest. */
  prefix: boolean
  stopsPrint: boolean
}

const MAX_SUGGESTIONS = 6

/**
 * Commands for the typed line: those that start with it first, Valve Oil's before the operator's history, shorter
 * first; then, for a typed word of three letters or more, those that contain it.
 */
export function suggest(line: string, history: string[], commands: ConsoleCommand[] = COMMANDS): Suggestion[] {
  const typed = line.replace(/^\s+/, '')
  if (!typed.trim()) return []
  const byText = new Map(commands.map((c) => [c.command, c]))
  const seen = new Set<string>()
  const all: { command: string; entry?: ConsoleCommand; source: number }[] = []
  for (const c of commands) if (!seen.has(c.command)) (seen.add(c.command), all.push({ command: c.command, entry: c, source: 0 }))
  // The newest history first, so a tie keeps the latest.
  for (let i = history.length - 1; i >= 0; i--) {
    const h = history[i].trim()
    if (!h || seen.has(h)) continue
    seen.add(h)
    all.push({ command: h, entry: byText.get(h), source: 1 })
  }
  const prefix = all.filter((c) => c.command.startsWith(typed) && c.command !== typed)
  prefix.sort((a, b) => a.source - b.source || a.command.length - b.command.length)
  // One word of three letters or more also finds the commands that contain it, as `klippy` finds the log commands.
  const word = typed.trim()
  const contains = word.length >= 3 && !/\s/.test(word) ? all.filter((c) => !c.command.startsWith(typed) && c.command.includes(word)) : []
  contains.sort((a, b) => a.source - b.source || a.command.length - b.command.length)
  return [...prefix.map((c) => ({ ...c, prefix: true })), ...contains.map((c) => ({ ...c, prefix: false }))]
    .slice(0, MAX_SUGGESTIONS)
    .map(({ command, entry, prefix: p }) => ({ command, entry, prefix: p, stopsPrint: entry?.stopsPrint ?? stopsPrint(command) }))
}

/** What to send the shell to put a suggestion on the command line: the rest of it, or Ctrl+U and the whole command. */
export function acceptInput(line: string, s: Suggestion): string {
  const typed = line.replace(/^\s+/, '')
  return s.prefix ? s.command.slice(typed.length) : `\x15${s.command}`
}

/**
 * The command the shell just started, read when its `C` mark arrives: the rows from where the prompt ended to the row
 * above the cursor, which has moved to the next line.
 */
export function startedCommand(rows: BufferRows, mark: { y: number; x: number }, cursorY: number): string | null {
  if (cursorY <= mark.y) return null
  let text = ''
  for (let y = mark.y; y < cursorY; y++) {
    const row = rows.line(y)
    if (!row) return null
    text += y === mark.y ? row.text.slice(mark.x) : row.wrapped ? row.text : `\n${row.text}`
  }
  return text.replace(/[ \t]+$/gm, '').trim() || null
}

/** The ghost text after the cursor: the rest of the best suggestion when it starts with the typed line. */
export function ghostText(line: string, list: Suggestion[], selected = 0): string {
  const s = list[selected]
  return s?.prefix ? acceptInput(line, s) : ''
}

/** History lines from ~/.bash_history and this page, newest last, without repeats or blank lines. */
export function mergeHistory(history: string[], ran: string[], limit = 1000): string[] {
  const out: string[] = []
  const seen = new Set<string>()
  const all = [...history, ...ran]
  for (let i = all.length - 1; i >= 0 && out.length < limit; i--) {
    const h = all[i].trim()
    if (!h || seen.has(h)) continue
    seen.add(h)
    out.push(h)
  }
  return out.reverse()
}

// ---- Paste ----

/** A paste's lines, without the line break at its end; one line pastes without asking. */
export function pasteLines(text: string): string[] {
  const lines = text.replace(/\r\n?/g, '\n').replace(/\n+$/, '').split('\n')
  return lines
}

/** The lines of a paste that stop a print, by index. */
export function flaggedLines(lines: string[]): number[] {
  return lines.flatMap((l, i) => (stopsPrint(l) ? [i] : []))
}

/** Copied text: each line without the blanks the terminal pads it with. */
export function trimCopy(text: string): string {
  return text
    .split('\n')
    .map((l) => l.replace(/[ \t]+$/, ''))
    .join('\n')
}

// ---- The page's state ----

export type Phase =
  /** Opening the socket, or attaching with a kept key. */
  | 'connecting'
  | 'sign_in'
  | 'attached'
  | 'locked'
  /** Another page has the shell. */
  | 'elsewhere'
  /** The shell ended while this page showed it. */
  | 'ended'
  /** The service didn't answer. */
  | 'unavailable'

export type Notice = 'wrong' | 'full' | 'session_ended' | null

export type ConsoleState = {
  phase: Phase
  /** Seconds left of the sign-in wait when it was reported, and when. */
  wait: number
  waitAt: number
  notice: Notice
  /** The kept session key; null once its shell ended. */
  key: string | null
  history: string[]
  ended: { reason: string; status?: number } | null
  /** A sign-in sent and not yet answered. */
  pending: boolean
  /** The printer's password is QIDI's default, so the page signs in without asking. */
  auto: boolean
}

export const initialState = (key: string | null): ConsoleState => ({ phase: 'connecting', wait: 0, waitAt: 0, notice: null, key, history: [], ended: null, pending: false, auto: false })

export type ServerMessage =
  | { type: 'ready'; wait?: number; default_password?: boolean }
  | { type: 'attached'; session: string; history?: string[] }
  | { type: 'unknown_session' }
  | { type: 'wrong_password'; wait?: number }
  | { type: 'full' }
  | { type: 'locked' }
  | { type: 'elsewhere' }
  | { type: 'ended'; reason: string; status?: number }

export type ClientMessage =
  | { type: 'sign_in'; password: string; cols: number; rows: number; session?: string }
  | { type: 'sign_in'; default: true; cols: number; rows: number; session?: string }
  | { type: 'attach'; session: string; cols: number; rows: number }
  | { type: 'resize'; cols: number; rows: number }
  | { type: 'end' }

/** The message a page sends when its socket opens: attach with a kept key, or nothing and wait for `ready`. */
export function onOpen(s: ConsoleState, size: { cols: number; rows: number }): { state: ConsoleState; send: ClientMessage | null } {
  return { state: { ...s, phase: 'connecting', pending: false }, send: s.key ? { type: 'attach', session: s.key, ...size } : null }
}

/** The page's state after a message from the service. */
export function onMessage(s: ConsoleState, m: ServerMessage, now = Date.now()): ConsoleState {
  switch (m.type) {
    case 'ready': {
      const wait = Number(m.wait) || 0
      const auto = m.default_password === true
      // With a key, the attach already sent decides the phase.
      if (s.key && s.phase === 'connecting') return { ...s, wait, waitAt: now, auto }
      return { ...s, phase: s.phase === 'locked' ? 'locked' : 'sign_in', wait, waitAt: now, auto, pending: false }
    }
    case 'attached':
      return { ...s, phase: 'attached', key: m.session, history: Array.isArray(m.history) ? m.history.map(String) : s.history, notice: null, ended: null, pending: false, wait: 0 }
    case 'unknown_session':
      return { ...s, phase: 'sign_in', key: null, notice: 'session_ended', pending: false }
    case 'wrong_password':
      return { ...s, phase: s.phase === 'locked' ? 'locked' : 'sign_in', notice: 'wrong', wait: Number(m.wait) || 0, waitAt: now, pending: false }
    case 'full':
      return { ...s, phase: 'sign_in', notice: 'full', pending: false }
    case 'locked':
      return { ...s, phase: 'locked', notice: null, pending: false }
    case 'elsewhere':
      return { ...s, phase: 'elsewhere', pending: false }
    case 'ended':
      return { ...s, phase: 'ended', key: null, ended: { reason: String(m.reason), status: m.status }, pending: false }
    default:
      return s
  }
}

/**
 * Whether to sign in with QIDI's default password, without asking: the service said the password is the default,
 * and the page would otherwise show its sign-in. Not after "four consoles are already open", which would ask again.
 */
export function autoSignIn(s: ConsoleState): boolean {
  return s.auto && !s.pending && (s.phase === 'sign_in' || s.phase === 'locked') && s.notice !== 'full'
}

/** Seconds left of the sign-in wait. */
export function waitLeft(s: ConsoleState, now = Date.now()): number {
  return Math.max(0, Math.ceil(s.wait - (now - s.waitAt) / 1000))
}

/** Parses a text frame from the service; null for anything that isn't one of its messages. */
export function parseMessage(text: string): ServerMessage | null {
  try {
    const m = JSON.parse(text)
    return m && typeof m === 'object' && typeof m.type === 'string' ? (m as ServerMessage) : null
  } catch {
    return null
  }
}
