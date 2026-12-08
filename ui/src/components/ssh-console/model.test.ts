import { describe, expect, it } from 'vitest'
import { stopsPrint, COMMANDS } from './commands'
import { acceptInput, autoSignIn, commandLine, startedCommand, flaggedLines, ghostText, initialState, mergeHistory, onMessage, onOpen, pasteLines, suggest, trimCopy, waitLeft, type BufferRows } from './model'

function rows(lines: [string, boolean?][], cols = 20): BufferRows {
  return { length: lines.length, line: (y) => (lines[y] ? { text: lines[y][0].padEnd(cols, ' '), wrapped: !!lines[y][1] } : undefined) }
}

describe('commandLine', () => {
  it('reads from the prompt mark to the cursor', () => {
    expect(commandLine(rows([['qidi@max4:~$ df -h']]), { y: 0, x: 13 }, { y: 0, x: 18 })).toBe('df -h')
  })
  it('keeps a typed trailing space', () => {
    expect(commandLine(rows([['qidi@max4:~$ df ']]), { y: 0, x: 13 }, { y: 0, x: 16 })).toBe('df ')
  })
  it('follows rows the terminal wrapped', () => {
    const r = rows([['$ tail -f ~/printer_'], ['data/logs', true]])
    expect(commandLine(r, { y: 0, x: 2 }, { y: 1, x: 9 })).toBe('tail -f ~/printer_data/logs')
  })
  it('is null with the cursor inside the line', () => {
    expect(commandLine(rows([['$ df -h']]), { y: 0, x: 2 }, { y: 0, x: 4 })).toBeNull()
  })
  it('is null when a row in between is not a wrap, as in reverse search', () => {
    const r = rows([['$ '], ["(reverse-i-search)`d': df"]])
    expect(commandLine(r, { y: 0, x: 2 }, { y: 1, x: 23 })).toBeNull()
  })
  it('is null when typed text continues on a wrapped row below the cursor', () => {
    const r = rows([['$ sudo systemctl re'], ['start', true]])
    expect(commandLine(r, { y: 0, x: 2 }, { y: 0, x: 19 })).toBeNull()
  })
  it('is null with the cursor before the mark', () => {
    expect(commandLine(rows([['$ ']]), { y: 1, x: 2 }, { y: 0, x: 2 })).toBeNull()
  })
})

describe('suggest', () => {
  it('ranks prefix matches, Valve Oil list first, shorter first', () => {
    const list = suggest('sudo systemctl rest', ['sudo systemctl restart crowsnest'])
    expect(list[0].command).toBe('sudo systemctl restart nginx')
    expect(list.every((s) => s.prefix)).toBe(true)
    expect(list.map((s) => s.command)).toContain('sudo systemctl restart klipper')
    expect(list.find((s) => s.command === 'sudo systemctl restart klipper')?.stopsPrint).toBe(true)
  })
  it('puts history after the list and tags its print stoppers', () => {
    const list = suggest('sudo reb', ['sudo reboot now'])
    expect(list.map((s) => s.command)).toEqual(['sudo reboot', 'sudo reboot now'])
    expect(list[1].stopsPrint).toBe(true)
    expect(list[1].entry).toBeUndefined()
  })
  it('finds commands containing a single typed word only', () => {
    expect(suggest('sudo systemctl restart klipper', []).every((s) => s.prefix)).toBe(true)
  })
  it('adds commands that contain a typed word, after the prefix matches', () => {
    const list = suggest('klippy', [])
    expect(list.length).toBeGreaterThan(0)
    expect(list.every((s) => !s.prefix && s.command.includes('klippy'))).toBe(true)
  })
  it('suggests nothing for an empty line or the exact command', () => {
    expect(suggest('  ', [])).toEqual([])
    expect(suggest('df -h', []).some((s) => s.command === 'df -h')).toBe(false)
  })
  it('accepts a prefix by typing the rest, and another by replacing the line', () => {
    const [first] = suggest('df', [])
    expect(acceptInput('df', first)).toBe(' -h')
    expect(ghostText('df', [first])).toBe(' -h')
    const [other] = suggest('klippy', [])
    expect(acceptInput('klippy', other)).toBe(`\x15${other.command}`)
    expect(ghostText('klippy', [other])).toBe('')
  })
  it('keeps at most six', () => {
    expect(suggest('sudo', []).length).toBe(6)
  })
})

describe('mergeHistory', () => {
  it('keeps the newest of repeats, newest last', () => {
    expect(mergeHistory(['ls', 'df -h', 'ls'], ['free -h', 'df -h', ' '])).toEqual(['ls', 'free -h', 'df -h'])
  })
})

describe('stopsPrint', () => {
  it.each([
    ['sudo systemctl restart klipper', true],
    ['sudo systemctl stop klipper.service', true],
    ['sudo service klipper restart', true],
    ['sudo reboot', true],
    ['sudo -n shutdown -h now', true],
    ['systemctl poweroff', true],
    ['cd x && sudo reboot', true],
    ['sudo systemctl restart moonraker', false],
    ['systemctl status klipper', false],
    ['tail -f ~/printer_data/logs/klippy.log', false],
    ['echo rebooting', false],
  ])('%s → %s', (line, stops) => expect(stopsPrint(line)).toBe(stops))
  it('agrees with the list tags', () => {
    for (const c of COMMANDS) expect(stopsPrint(c.command)).toBe(!!c.stopsPrint)
  })
})

describe('paste', () => {
  it('splits lines and drops the final break', () => {
    expect(pasteLines('a\r\nb\nc\n')).toEqual(['a', 'b', 'c'])
    expect(pasteLines('one line\n')).toEqual(['one line'])
  })
  it('flags lines that stop a print', () => {
    expect(flaggedLines(['cp a b', 'sudo systemctl restart klipper', 'ls'])).toEqual([1])
  })
  it('trims the padding the terminal copies', () => {
    expect(trimCopy('df -h   \n/dev/a  25G   ')).toBe('df -h\n/dev/a  25G')
  })
})

describe('the page state', () => {
  const size = { cols: 80, rows: 24 }
  it('attaches with a kept key on open', () => {
    const { send } = onOpen(initialState('k1'), size)
    expect(send).toEqual({ type: 'attach', session: 'k1', cols: 80, rows: 24 })
    expect(onOpen(initialState(null), size).send).toBeNull()
  })
  it('signs in without a key', () => {
    let s = onOpen(initialState(null), size).state
    s = onMessage(s, { type: 'ready', wait: 0 })
    expect(s.phase).toBe('sign_in')
    s = onMessage(s, { type: 'wrong_password', wait: 0 })
    expect(s).toMatchObject({ phase: 'sign_in', notice: 'wrong' })
    s = onMessage(s, { type: 'attached', session: 'k2', history: ['ls'] })
    expect(s).toMatchObject({ phase: 'attached', key: 'k2', history: ['ls'], notice: null })
  })
  it("signs in by itself while the password is QIDI's default", () => {
    let s = onOpen(initialState(null), size).state
    s = onMessage(s, { type: 'ready', wait: 0, default_password: true })
    expect(s).toMatchObject({ phase: 'sign_in', auto: true })
    expect(autoSignIn(s)).toBe(true)
    expect(autoSignIn({ ...s, pending: true })).toBe(false)
    const locked = onMessage(onMessage(s, { type: 'attached', session: 'k1' }), { type: 'locked' })
    expect(autoSignIn(locked)).toBe(true)
    expect(autoSignIn(onMessage(s, { type: 'full' }))).toBe(false)
    // The password changed since: the service says so, and the page asks for it.
    s = onMessage({ ...s, pending: true }, { type: 'ready', wait: 0, default_password: false })
    expect(s).toMatchObject({ phase: 'sign_in', auto: false, pending: false })
    expect(autoSignIn(s)).toBe(false)
    expect(autoSignIn(onMessage(onOpen(initialState(null), size).state, { type: 'ready', wait: 0 }))).toBe(false)
  })
  it('waits for the attach answer with a key', () => {
    let s = onOpen(initialState('k1'), size).state
    s = onMessage(s, { type: 'ready', wait: 0 })
    expect(s.phase).toBe('connecting')
    s = onMessage(s, { type: 'unknown_session' })
    expect(s).toMatchObject({ phase: 'sign_in', key: null, notice: 'session_ended' })
  })
  it('locks, stays locked on a wrong password, and unlocks', () => {
    let s = onMessage(initialState('k1'), { type: 'attached', session: 'k1' })
    s = onMessage(s, { type: 'locked' })
    expect(s.phase).toBe('locked')
    s = onMessage(s, { type: 'wrong_password', wait: 30 }, 1000)
    expect(s).toMatchObject({ phase: 'locked', notice: 'wrong', key: 'k1' })
    expect(waitLeft(s, 11_000)).toBe(20)
    s = onMessage(s, { type: 'attached', session: 'k1' })
    expect(s.phase).toBe('attached')
  })
  it('is moved elsewhere, full, and ended', () => {
    const a = onMessage(initialState('k1'), { type: 'attached', session: 'k1' })
    expect(onMessage(a, { type: 'elsewhere' }).phase).toBe('elsewhere')
    expect(onMessage(initialState(null), { type: 'full' })).toMatchObject({ phase: 'sign_in', notice: 'full' })
    expect(onMessage(a, { type: 'ended', reason: 'exit', status: 0 })).toMatchObject({ phase: 'ended', key: null, ended: { reason: 'exit', status: 0 } })
  })
})

describe('startedCommand', () => {
  it('reads the command from the mark to the row above the cursor', () => {
    expect(startedCommand(rows([['qidi@max4:~$ df -h'], ['']]), { y: 0, x: 13 }, 1)).toBe('df -h')
  })
  it('joins wrapped rows', () => {
    expect(startedCommand(rows([['$ tail -f ~/printer_'], ['data/logs', true], ['']]), { y: 0, x: 2 }, 2)).toBe('tail -f ~/printer_data/logs')
  })
  it('is null before the cursor moves on', () => {
    expect(startedCommand(rows([['$ ls']]), { y: 0, x: 2 }, 0)).toBeNull()
  })
})
