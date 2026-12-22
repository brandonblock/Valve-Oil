import { describe, expect, it } from 'vitest'
import { copyOutcome, keepsPassword, shareBody, shareErrorText, shareRefusal, shareWaits, type ShareCopy, type ShareForm, type ShareSettings } from './share-model'

const saved: ShareSettings = { kind: 'smb', server: 'nas', folder: 'prints', user: 'printer', password: true }
const form: ShareForm = { kind: 'smb', server: 'nas', folder: 'prints', user: 'printer', password: '' }
const copy: ShareCopy = { id: 4, path: 'a/b.gcode', file: 'Share/a/b.gcode', size: 10, copied: 10, state: 'done' }

describe('what is sent to save a share', () => {
  it('leaves the saved password out for the same server and kind only', () => {
    expect(shareBody(form, saved)).toEqual({ kind: 'smb', server: 'nas', folder: 'prints', user: 'printer' })
    expect(shareBody({ ...form, folder: ' other ' }, saved)).toEqual({ kind: 'smb', server: 'nas', folder: 'other', user: 'printer' })
    expect(shareBody({ ...form, server: 'nas2' }, saved)).toMatchObject({ server: 'nas2', password: '' })
    expect(shareBody({ ...form, kind: 'ftp' }, saved)).toMatchObject({ kind: 'ftp', password: '' })
    expect(shareBody({ ...form, password: 'new' }, saved)).toMatchObject({ password: 'new' })
    expect(keepsPassword(form, { ...saved, password: false })).toBe(false)
  })

  it('has no user or password for NFS', () => {
    expect(shareBody({ ...form, kind: 'nfs', folder: '/volume1/prints', password: 'typed before' }, saved)).toEqual({ kind: 'nfs', server: 'nas', folder: '/volume1/prints' })
  })
})

describe('when the share waits for the printer', () => {
  it('waits for a print that runs or is paused, and for commands', () => {
    expect(shareWaits('printing', 'Printing')).toBe(true)
    expect(shareWaits('paused', 'Ready')).toBe(true)
    expect(shareWaits('standby', 'Printing')).toBe(true)
    expect(shareWaits('complete', 'Idle')).toBe(false)
    expect(shareWaits(undefined, undefined)).toBe(false)
  })
})

describe('how a copy ends', () => {
  it('opens its file, for the page that picked it only', () => {
    expect(copyOutcome(copy, 4)).toEqual({ print: 'Share/a/b.gcode' })
    expect(copyOutcome(copy, 3)).toBeNull()
    expect(copyOutcome(copy, null)).toBeNull()
    expect(copyOutcome({ ...copy, state: 'copying' }, 4)).toBeNull()
  })

  it('says why it stopped, and nothing for a cancelled one', () => {
    const failed = (code: string, detail = '') => copyOutcome({ ...copy, state: 'failed', failure: { code, detail } }, 4)
    expect(failed('cancelled')).toBeNull()
    expect(failed('printing')).toEqual({ error: 'The copy stopped because the printer started something else.' })
    expect(failed('lost')).toEqual({ error: 'The server stopped answering.' })
    expect(failed('other', 'STATUS_IO')).toEqual({ error: 'The share couldn’t be used. STATUS_IO' })
  })
})

describe('refusals', () => {
  it("are the service's, or that it doesn't answer", () => {
    expect(shareRefusal({ error: 'x', code: 'signin', detail: '' }).message).toContain('The server refused the printer.')
    expect(shareRefusal(null).message).toBe('The printer’s network share service doesn’t answer.')
    expect(shareRefusal({ error: 'Bad Gateway' }).code).toBe('service')
    expect(shareErrorText('a new code', '')).toBe('The share couldn’t be used.')
  })
})
