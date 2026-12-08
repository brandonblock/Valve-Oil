import { describe, it, expect } from 'vitest'
import { homingStatus, tuneTab, tuneTabs } from './tabs'

const full = { bed: true, motion: true }

describe('tuneTabs', () => {
  it('shows Bed, Probe and Motion on a printer with a bed mesh and a resonance tester', () => {
    expect(tuneTabs(full)).toEqual(['bed', 'probe', 'motion'])
  })

  it('shows no Motion tab without a resonance tester', () => {
    expect(tuneTabs({ bed: true, motion: false })).toEqual(['bed', 'probe'])
  })

  it('shows no Bed tab when the printer has nothing for it', () => {
    expect(tuneTabs({ bed: false, motion: true })).toEqual(['probe', 'motion'])
  })
})

describe('tuneTab', () => {
  it('opens each tab by its own path', () => {
    expect(tuneTab('bed', full)).toBe('bed')
    expect(tuneTab('probe', full)).toBe('probe')
    expect(tuneTab('motion', full)).toBe('motion')
  })

  it('opens the first tab with no path or an unknown one', () => {
    expect(tuneTab(undefined, full)).toBe('bed')
    expect(tuneTab('', full)).toBe('bed')
    expect(tuneTab('shaper', full)).toBe('bed')
    expect(tuneTab(undefined, { bed: false, motion: true })).toBe('probe')
  })

  it('opens Probe from an old Calibrate link', () => {
    expect(tuneTab('calibrate', full)).toBe('probe')
  })

  it('opens Bed from an old bed soak link', () => {
    expect(tuneTab('soak', full)).toBe('bed')
  })

  it('falls back when the printer lacks the tab asked for', () => {
    expect(tuneTab('motion', { bed: true, motion: false })).toBe('bed')
    expect(tuneTab('soak', { bed: false, motion: false })).toBe('probe')
  })
})

describe('homingStatus', () => {
  it.each(['printing', 'paused'])('shows a homed printer that is %s as homed, with Home all disabled', (state) => {
    expect(homingStatus('xyz', state, 'Ready')).toEqual({ homed: true, axes: '', hint: false, canHome: false })
  })

  it('shows the hint on an idle printer only until every axis is homed, and keeps Home all available', () => {
    expect(homingStatus('', 'standby', 'Idle')).toEqual({ homed: false, axes: '', hint: true, canHome: true })
    expect(homingStatus('xy', 'standby', 'Idle')).toEqual({ homed: false, axes: 'X Y', hint: true, canHome: true })
    expect(homingStatus('xyz', 'standby', 'Idle')).toEqual({ homed: true, axes: '', hint: false, canHome: true })
  })

  it('disables Home all while commands run outside a print', () => {
    expect(homingStatus('xyz', 'complete', 'Printing').canHome).toBe(false)
  })
})
