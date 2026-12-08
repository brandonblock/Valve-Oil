// Which Tune tab shows, and what Tune's header says about homing. Kept apart from the printer state so it can be tested.

export type TuneTab = 'bed' | 'probe' | 'motion'

/** What the printer has that a tab needs. Probe always shows, since every printer has endstops. */
export type TuneHas = { bed: boolean; motion: boolean }

/** Earlier Tune tabs, opened through old links: Calibrate is now Probe, and the bed soak is on Bed. */
const OLD: Record<string, TuneTab> = { calibrate: 'probe', soak: 'bed' }

export function tuneTabs(has: TuneHas): TuneTab[] {
  return [...(has.bed ? (['bed'] as const) : []), 'probe', ...(has.motion ? (['motion'] as const) : [])]
}

/** The tab for #/tune/<sub>. A tab the printer can't show, or no sub path, opens the first one. */
export function tuneTab(sub: string | undefined, has: TuneHas): TuneTab {
  const tabs = tuneTabs(has)
  const asked = sub ? (OLD[sub] ?? sub) : ''
  return tabs.includes(asked as TuneTab) ? (asked as TuneTab) : tabs[0]
}

export type HomingStatus = {
  /** X, Y and Z are all homed. */
  homed: boolean
  /** The homed axes, as "X Y", when only some are. */
  axes: string
  /** Show that most tools need the printer homed. */
  hint: boolean
  /** Home all can run: no print running or paused, and no commands running. */
  canHome: boolean
}

/** Tune's homing status. It says only what is homed, never that the printer is ready. */
export function homingStatus(homedAxes: string, printState: string | undefined, idleState: string | undefined): HomingStatus {
  const axes = ['x', 'y', 'z'].filter((a) => homedAxes.includes(a))
  const homed = axes.length === 3
  const busy = printState === 'printing' || printState === 'paused' || idleState === 'Printing'
  return { homed, axes: homed ? '' : axes.join(' ').toUpperCase(), hint: !homed, canHome: !busy }
}
