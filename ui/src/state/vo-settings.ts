// Valve Oil's saved settings (docs/settings.md), for Settings → Printer: what each one is, its default, its range, and
// which printers have it. Kept apart from src/state/printer.ts so the commands they send can be tested.
import { gcode } from '../components/control/gcode'

export type VoSettingGroup = 'print' | 'motion' | 'fans' | 'box' | 'alerts' | 'quiet' | 'calibration' | 'diagnostics'

/** What the section knows about the printer, to leave out settings it doesn't have. */
export type VoSettingContext = {
  /** Klipper objects. */
  objects: string[]
  /** QIDI's closed-loop X/Y drivers (the Max 4). */
  closedLoop: boolean
  /** A QIDI Box is connected. */
  box: boolean
  /** vo_bed_mesh_grid can set the bed mesh's area and probe points. */
  meshGrid?: boolean
}

type Base = {
  /** The saved variable. Its title and help are settings.printer.<name> and settings.printer.<name>_sub. */
  name: string
  group: VoSettingGroup
  /** The docs/ page and heading that explain it. */
  doc: string
  /** Whether this printer has it; every printer when left out. */
  when?: (c: VoSettingContext) => boolean
  /** Another switch that must be on for this one to do anything. */
  needs?: string
  /** Turning this on turns `needs` on too, which then can't be turned off until this is. */
  forces?: boolean
  /** It takes effect when Klipper next restarts. */
  restart?: boolean
  /** No settings.printer.<name>_sub under its title, since the title and its value say it all. */
  bare?: boolean
  /** The [object, field] of the module's status that says what's in use while nothing is saved, which Klipper soon
   * saves, shown instead of the default. */
  inUse?: [string, string]
}
export type VoSwitch = Base & { kind: 'switch'; default: boolean }
export type VoNumber = Base & { kind: 'number'; default: number; min: number; max: number; step: number; digits: number; unit: string }
export type VoMeshProfile = Base & { kind: 'mesh'; default: '' }
/** One of `options`, each titled settings.printer.<name>_<option>. `test` is the command that plays an option.
 * A `numeric` choice's options are numbers, saved unquoted. */
export type VoChoice = Base & { kind: 'choice'; default: string; options: string[]; test?: string; numeric?: boolean }
/** An X and a Y for [bed_mesh] `option`, whose default and limits come from vo_bed_mesh_grid (meshGrid*). */
export type VoMeshGrid = Base & { kind: 'grid'; option: MeshGridOption; default: null }
/** Whole hours 0–23 from `name`, the start, to `end.name`, each its own saved variable with its own default, across
 * midnight when the end is earlier. Equal hours make no window. */
export type VoHourWindow = Base & { kind: 'window'; default: number; end: { name: string; default: number } }
export type VoSetting = VoSwitch | VoNumber | VoMeshProfile | VoChoice | VoMeshGrid | VoHourWindow
/** A setting saved as one value with a default of its own. */
export type VoValueSetting = Exclude<VoSetting, VoMeshGrid | VoHourWindow>

const has = (object: string) => (c: VoSettingContext) => c.objects.includes(object)
/** vo_motors_off's choices, in minutes; 0 never turns the motors off. */
export const MOTORS_OFF_MINUTES = ['0', '5', '10', '30', '60']
/** vo_chamber_heat_aux_fan's speeds, in %; 0 leaves the auxiliary fan off while the chamber heats. */
export const CHAMBER_HEAT_AUX_FAN = ['0', '25', '50', '75', '100']
/** vo_load_alert's tunes, as its TUNES has them, then off. */
export const LOAD_ALERT_TUNES = ['fanfare', 'chime', 'cuckoo', 'arcade', 'robot', 'waltz', 'off']
/** vo_hotend_fan_pin's pins (PINS in vo_max4_fans), QIDI's first, in lower case as a choice reads them. */
export const HOTEND_FAN_PINS = ['thr:pa15', 'thr:pb10']
/** What vo_box_runout_continue does when a Box slot runs out: pause, or continue from a loaded slot of the same type,
 * or of the same type and color. */
export const BOX_RUNOUT_MODES = ['pause', 'type', 'type_color'] as const
export type BoxRunoutMode = (typeof BOX_RUNOUT_MODES)[number]

const usbBox = (c: VoSettingContext) => c.box && c.objects.includes('vo_box_circulation')
/** vo_quiet_hours, and one of `objects`, what the setting quiets, where any are given. */
const quiet =
  (...objects: string[]) =>
  (c: VoSettingContext) =>
    c.objects.includes('vo_quiet_hours') && (!objects.length || objects.some((o) => c.objects.includes(o)))

export const VO_SETTINGS: VoSetting[] = [
  { name: 'vo_start_bed_mesh_profile', group: 'print', kind: 'mesh', default: '', doc: 'print-start.md#reuse-a-saved-bed-mesh' },
  { name: 'vo_staggered_start_heating', group: 'print', kind: 'switch', default: false, doc: 'print-start.md#staggered-heating' },
  { name: 'vo_staggered_start_heating_dwell_seconds', group: 'print', kind: 'number', default: 10, min: 0, max: 300, step: 5, digits: 0, unit: 's', needs: 'vo_staggered_start_heating', doc: 'print-start.md#staggered-heating' },
  { name: 'vo_chamber_heat_aux_fan', group: 'print', kind: 'choice', numeric: true, default: '50', options: CHAMBER_HEAT_AUX_FAN, bare: true, when: (c) => c.objects.includes('heater_generic chamber') && c.objects.includes('fan_generic auxiliary_cooling_fan'), doc: 'print-start.md#auxiliary-fan-while-heating-the-chamber' },
  { name: 'vo_pause_timeout_hours', group: 'print', kind: 'number', default: 72, min: 1, max: 720, step: 1, digits: 0, unit: 'h', when: has('vo_pause_timeout'), doc: 'print-start.md#long-pauses' },
  { name: 'vo_bed_mesh_fade_end', group: 'print', kind: 'number', default: 10, min: 0, max: 100, step: 1, digits: 0, unit: 'mm', restart: true, when: has('vo_bed_mesh_fade'), doc: 'print-start.md#bed-mesh-fade' },
  { name: 'vo_bed_mesh_min', group: 'print', kind: 'grid', option: 'mesh_min', default: null, restart: true, bare: true, when: (c) => !!c.meshGrid, doc: 'print-start.md#bed-mesh-area-and-probe-points' },
  { name: 'vo_bed_mesh_max', group: 'print', kind: 'grid', option: 'mesh_max', default: null, restart: true, bare: true, when: (c) => !!c.meshGrid, doc: 'print-start.md#bed-mesh-area-and-probe-points' },
  { name: 'vo_bed_mesh_probe_count', group: 'print', kind: 'grid', option: 'probe_count', default: null, restart: true, bare: true, when: (c) => !!c.meshGrid, doc: 'print-start.md#bed-mesh-area-and-probe-points' },
  { name: 'vo_measure_z_offset', group: 'print', kind: 'switch', default: false, when: has('vo_measure_z_offset'), doc: 'print-start.md#measure-the-z-offset-before-each-print' },
  { name: 'vo_measure_z_offset_pause', group: 'print', kind: 'switch', default: true, bare: true, needs: 'vo_measure_z_offset', when: has('vo_measure_z_offset'), doc: 'print-start.md#measure-the-z-offset-before-each-print' },
  { name: 'vo_polar_cooler_attached', group: 'print', kind: 'switch', default: true, when: has('output_pin polar_cooler'), doc: 'print-start.md#polar-cooler' },
  { name: 'vo_keep_loaded_between_prints', group: 'print', kind: 'switch', default: true, bare: true, when: (c) => c.box, doc: 'print-start.md#end-of-print-filament' },

  { name: 'vo_motors_off_minutes', group: 'motion', kind: 'choice', numeric: true, default: '5', options: MOTORS_OFF_MINUTES, when: has('vo_motors_off'), doc: 'print-start.md#motors-off-between-prints' },
  { name: 'vo_homing_guard', group: 'motion', kind: 'switch', default: true, bare: true, when: (c) => c.closedLoop, doc: 'fixes.md#xy-homing-grinding-into-the-frame' },
  { name: 'vo_step_loss_monitor', group: 'motion', kind: 'switch', default: true, when: (c) => c.closedLoop, doc: 'tools.md#xy-step-loss-monitor' },
  { name: 'vo_step_loss_recovery', group: 'motion', kind: 'switch', default: false, needs: 'vo_step_loss_monitor', forces: true, when: (c) => c.closedLoop, doc: 'tools.md#correcting-the-position-after-a-slip' },

  { name: 'vo_hotend_fan_pin', group: 'fans', kind: 'choice', default: 'thr:pa15', options: HOTEND_FAN_PINS, restart: true, bare: true, inUse: ['vo_max4_fans', 'hotend_fan_pin'], when: has('vo_max4_fans'), doc: 'tools.md#max-4-fans' },
  { name: 'vo_board_fan_speed', group: 'fans', kind: 'number', default: 60, min: 60, max: 100, step: 5, digits: 0, unit: '%', bare: true, when: has('vo_max4_fans'), doc: 'tools.md#max-4-fans' },

  { name: 'vo_box_humidity_warning', group: 'box', kind: 'switch', default: true, when: (c) => c.box && c.objects.includes('vo_box_humidity'), doc: 'qidi-box.md#box-humidity' },
  { name: 'vo_box_humidity_threshold', group: 'box', kind: 'number', default: 40, min: 10, max: 90, step: 5, digits: 0, unit: '%', needs: 'vo_box_humidity_warning', when: (c) => c.box && c.objects.includes('vo_box_humidity'), doc: 'qidi-box.md#box-humidity' },
  { name: 'vo_box_runout', group: 'box', kind: 'choice', default: 'pause', options: [...BOX_RUNOUT_MODES], bare: true, inUse: ['vo_box_runout_continue', 'mode'], when: (c) => c.box && c.objects.includes('vo_box_runout_continue'), doc: 'qidi-box.md#when-a-spool-runs-out' },
  { name: 'vo_box_fan_threshold', group: 'box', kind: 'number', default: 35, min: 35, max: 45, step: 1, digits: 0, unit: '°C', when: usbBox, doc: 'qidi-box.md#box-fans-on-a-warm-printer' },
  { name: 'vo_box_fan_hysteresis', group: 'box', kind: 'number', default: 0.5, min: 0, max: 2, step: 0.1, digits: 1, unit: '°C', when: usbBox, doc: 'qidi-box.md#box-fans-on-a-warm-printer' },
  { name: 'vo_box_heater_pwm_cycle_time', group: 'box', kind: 'number', default: 0.1, min: 0.01, max: 0.1, step: 0.01, digits: 2, unit: 's', restart: true, when: usbBox, doc: 'qidi-box.md#box-heater-switching-speed' },

  { name: 'vo_load_alert_tune', group: 'alerts', kind: 'choice', default: 'fanfare', options: LOAD_ALERT_TUNES, test: 'VO_LOAD_ALERT_TEST', when: has('vo_load_alert'), doc: 'qidi-box.md#load-alert' },
  { name: 'vo_load_alert_light', group: 'alerts', kind: 'switch', default: true, when: (c) => c.objects.includes('vo_load_alert') && c.objects.includes('neopixel RGB'), doc: 'qidi-box.md#load-alert' },
  { name: 'vo_finish_light', group: 'alerts', kind: 'switch', default: true, when: (c) => c.objects.includes('vo_finish_light') && c.objects.includes('neopixel RGB'), doc: 'print-start.md#finished-print-light' },

  { name: 'vo_quiet_hours', group: 'quiet', kind: 'switch', default: false, bare: true, when: quiet(), doc: 'settings.md#quiet-hours' },
  { name: 'vo_quiet_hours_start', group: 'quiet', kind: 'window', default: 22, end: { name: 'vo_quiet_hours_end', default: 8 }, bare: true, needs: 'vo_quiet_hours', when: quiet(), doc: 'settings.md#quiet-hours' },
  { name: 'vo_quiet_hours_speed', group: 'quiet', kind: 'number', default: 75, min: 50, max: 100, step: 5, digits: 0, unit: '%', needs: 'vo_quiet_hours', when: quiet(), doc: 'settings.md#quiet-hours' },
  { name: 'vo_quiet_hours_exhaust', group: 'quiet', kind: 'number', default: 50, min: 0, max: 100, step: 10, digits: 0, unit: '%', bare: true, needs: 'vo_quiet_hours', when: quiet('fan_generic chamber_circulation_fan'), doc: 'settings.md#quiet-hours' },
  { name: 'vo_quiet_hours_lights', group: 'quiet', kind: 'switch', default: true, needs: 'vo_quiet_hours', when: quiet('output_pin caselight', 'neopixel RGB'), doc: 'settings.md#quiet-hours' },
  { name: 'vo_quiet_hours_beeper', group: 'quiet', kind: 'switch', default: true, bare: true, needs: 'vo_quiet_hours', when: quiet('vo_beeper'), doc: 'settings.md#quiet-hours' },

  { name: 'vo_resonance_sweep', group: 'calibration', kind: 'switch', default: true, when: has('vo_resonance_sweep'), doc: 'tools.md#input-shaper-calibration' },

  { name: 'vo_box_link_monitor', group: 'diagnostics', kind: 'switch', default: false, when: (c) => c.box && c.objects.includes('vo_box_link_monitor'), doc: 'troubleshooting.md#box-link-monitor' },
]

export const VO_SETTING_GROUPS: VoSettingGroup[] = ['print', 'motion', 'fans', 'box', 'alerts', 'quiet', 'calibration', 'diagnostics']

const TRUE_WORDS = ['1', 'true', 'yes', 'on', 'enable', 'enabled']

/** The setting's value from save_variables. While it isn't saved, the value in use (`inUse`) where that is one of its
 * values, else its default. Read as Valve Oil's modules read it. */
export function voSettingValue(setting: VoValueSetting, variables: Record<string, unknown>, status: Status = {}): boolean | number | string {
  const raw = variables[setting.name]
  if (raw === undefined || raw === null) return voSettingInUse(setting, variables, status) ?? setting.default
  return read(setting, raw) ?? setting.default
}

/** The value in use while the setting isn't saved, where that differs from its default. */
function voSettingInUse(setting: VoValueSetting, variables: Record<string, unknown>, status: Status): boolean | number | string | undefined {
  if (!setting.inUse || (variables[setting.name] !== undefined && variables[setting.name] !== null)) return undefined
  const [object, field] = setting.inUse
  const raw = status[object]?.[field]
  if (raw === undefined || raw === null) return undefined
  const value = read(setting, raw)
  return value === undefined || value === setting.default ? undefined : value
}

type Status = Record<string, Record<string, unknown> | undefined>

function read(setting: VoValueSetting, raw: unknown): boolean | number | string | undefined {
  if (setting.kind === 'switch') return typeof raw === 'string' ? TRUE_WORDS.includes(raw.trim().toLowerCase()) : Number(raw) !== 0
  if (setting.kind === 'number') {
    const n = Number(raw)
    return Number.isFinite(n) ? Math.min(setting.max, Math.max(setting.min, n)) : undefined
  }
  if (setting.kind === 'choice') {
    const option = setting.numeric && raw !== '' && Number.isFinite(Number(raw)) ? String(Number(raw)) : String(raw).trim().toLowerCase()
    return setting.options.includes(option) ? option : undefined
  }
  return String(raw)
}

/** The command that saves `value`. A bed mesh profile and a choice are saved quoted, as docs/settings.md asks. */
export function voSettingCommand(setting: VoValueSetting, value: boolean | number | string) {
  if (setting.kind === 'switch') return gcode`SAVE_VARIABLE VARIABLE=${setting.name} VALUE=${value ? 1 : 0}`
  if (setting.kind === 'number' || (setting.kind === 'choice' && setting.numeric)) return gcode`SAVE_VARIABLE VARIABLE=${setting.name} VALUE=${Number(value)}`
  const name = String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
  return `SAVE_VARIABLE VARIABLE=${setting.name} VALUE='"${name}"'`
}

/** The commands that save `value`. Turning on a setting that `forces` its `needs` turns that on first. */
export function voSettingSave(setting: VoValueSetting, value: boolean | number | string) {
  const needs = setting.forces && value === true ? VO_SETTINGS.find((s) => s.name === setting.needs) : undefined
  const own = voSettingCommand(setting, value)
  return needs && needs.kind !== 'grid' && needs.kind !== 'window' ? `${voSettingCommand(needs, true)}\n${own}` : own
}

/** A window's start and end hours, each a whole hour 0–23 or else its default, as vo_quiet_hours reads them. */
export function voWindowValue(setting: VoHourWindow, variables: Record<string, unknown>): Pair {
  const hour = (raw: unknown, fallback: number) => {
    const n = typeof raw === 'number' || (typeof raw === 'string' && raw.trim() !== '') ? Number(raw) : NaN
    return Number.isInteger(n) && n >= 0 && n <= 23 ? n : fallback
  }
  return [hour(variables[setting.name], setting.default), hour(variables[setting.end.name], setting.end.default)]
}

/** Equal start and end hours make no window, so they aren't saved. */
export const voWindowValid = ([start, end]: Pair) => start !== end

/** The commands that save a window's start and end hours. */
export const voWindowCommand = (setting: VoHourWindow, [start, end]: Pair) => gcode`SAVE_VARIABLE VARIABLE=${setting.name} VALUE=${start}\nSAVE_VARIABLE VARIABLE=${setting.end.name} VALUE=${end}`

export const voDocUrl = (doc: string) => `https://github.com/thelegendtubaguy/Valve-Oil/blob/main/docs/${doc}`

export type MeshGridOption = 'mesh_min' | 'mesh_max' | 'probe_count'
export type Pair = [number, number]
export type MeshGrid = Record<MeshGridOption, Pair>
/** vo_bed_mesh_grid's status: printer.cfg's own [bed_mesh] values, the probe counts Klipper takes for its algorithm,
 * and the area's smallest side. */
export type MeshGridStatus = MeshGrid & { probe_count_limits: Pair; min_span: number }

const MESH_GRID_VARIABLES: Record<MeshGridOption, string> = { mesh_min: 'vo_bed_mesh_min', mesh_max: 'vo_bed_mesh_max', probe_count: 'vo_bed_mesh_probe_count' }

function pair(raw: unknown, whole = false): Pair | null {
  if (!Array.isArray(raw) || raw.length !== 2) return null
  const [x, y] = raw
  const ok = (v: unknown) => typeof v === 'number' && Number.isFinite(v) && (!whole || Number.isInteger(v))
  return ok(x) && ok(y) ? [x, y] : null
}

/** vo_bed_mesh_grid's status, or null while it can't set the mesh. */
export function meshGridStatus(raw: Record<string, unknown> | undefined): MeshGridStatus | null {
  const mesh_min = pair(raw?.mesh_min)
  const mesh_max = pair(raw?.mesh_max)
  const probe_count = pair(raw?.probe_count, true)
  const probe_count_limits = pair(raw?.probe_count_limits, true)
  const min_span = Number(raw?.min_span)
  if (!mesh_min || !mesh_max || !probe_count || !probe_count_limits || !Number.isFinite(min_span)) return null
  return { mesh_min, mesh_max, probe_count, probe_count_limits, min_span }
}

/** The mesh Klipper builds at its next start: each saved value vo_bed_mesh_grid takes, else printer.cfg's. It
 * takes a count within the limits, and an area inside printer.cfg's at least min_span a side. */
export function meshGridValues(variables: Record<string, unknown>, status: MeshGridStatus): MeshGrid {
  const [low, high] = status.probe_count_limits
  const saved = (option: MeshGridOption) => pair(variables[MESH_GRID_VARIABLES[option]], option === 'probe_count')
  const count = saved('probe_count')
  const out: MeshGrid = {
    mesh_min: saved('mesh_min') ?? status.mesh_min,
    mesh_max: saved('mesh_max') ?? status.mesh_max,
    probe_count: count && count.every((n) => n >= low && n <= high) ? count : status.probe_count,
  }
  const inside = [0, 1].every((i) => out.mesh_min[i] >= status.mesh_min[i] && out.mesh_max[i] <= status.mesh_max[i] && out.mesh_max[i] - out.mesh_min[i] >= status.min_span)
  if (!inside) Object.assign(out, { mesh_min: status.mesh_min, mesh_max: status.mesh_max })
  return out
}

/** What the X (0) or Y (1) of `option` can be set to, given the others. */
export function meshGridRange(option: MeshGridOption, axis: 0 | 1, values: MeshGrid, status: MeshGridStatus): Pair {
  if (option === 'probe_count') return status.probe_count_limits
  // Whole mm, rounded inward, as the VO screen's keypad takes them.
  const [low, high] = option === 'mesh_min' ? [status.mesh_min[axis], values.mesh_max[axis] - status.min_span] : [values.mesh_min[axis] + status.min_span, status.mesh_max[axis]]
  return [Math.ceil(low), Math.floor(high)]
}

/** The command that saves `value` for `option`, or with null goes back to printer.cfg's. */
export function meshGridCommand(option: MeshGridOption, value: Pair | null) {
  const name = MESH_GRID_VARIABLES[option]
  return value ? gcode`SAVE_VARIABLE VARIABLE=${name} VALUE=[${value[0]},${value[1]}]` : `SAVE_VARIABLE VARIABLE=${name} VALUE=None`
}
