// QIDI Box state and the commands the Box card sends, derived with the logic ported from the Fluidd fork
// (src/qidi/). Nothing here touches Moonraker or the browser, so tests import it directly; box.ts adds the stores and
// hooks and re-exports everything here.
import type { PrinterState } from './printer'
import { gcode } from '../components/control/gcode'
import { locale, t, type MessageKey } from '../i18n'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxReloadGroups, qidiBoxSlotLabel, qidiBoxSlotNumber, qidiBoxSlots, qidiBoxToolButtons, type QidiBoxReloadGroups, type QidiBoxToolButton, type QidiBoxSlot, type QidiFilament, type QidiFilamentList } from '../qidi/qidi-box'
import { qidiBoxExternalAtToolhead, qidiBoxHubSensor, qidiBoxHubSlot, qidiBoxLastError, qidiBoxLoadedSlot, qidiBoxStrandedRecovery, qidiBoxTask, qidiBoxTaskText, qidiBoxWarnings, QIDI_BOX_STEP_UNKNOWN, type QidiBoxStepText, type QidiBoxTask } from '../qidi/qidi-box-task'

/** QIDI's filament lists as read from the printer (box.ts's filamentLists store). */
export type Lists = { legacy: QidiFilamentList | null; database: QidiFilament[] | null; databaseError: boolean }

// ---- derived state ----
/**
 * A Box's climate. endsAt is when Valve Oil's timed heat (vo_box_heat) turns the heater off, in the printer's epoch
 * seconds, or null when the heat holds until it's turned off.
 */
export type BoxClimate = { box: number; humidity: number | null; temperature: number | null; target: number | null; heater: string | null; endsAt: number | null }

/** Valve Oil's spool turning while a Box heats (vo_box_spool_roll): the slot it's turning now. */
export type SpoolRoll = { rolling: string | null }

export type BoxState = {
  boxCount: number
  hasController: boolean
  /** Detection on insertion goes through QIDI's SET_ENABLE_RFID_READ, which also sends it to online RS-485 Boxes. */
  rfidViaController: boolean
  enabled: boolean
  autoReload: boolean
  slots: QidiBoxSlot[]
  reloadGroups: QidiBoxReloadGroups
  toolMap: Record<number, number>
  loadedSlot: number | null
  lastLoadSlot: number | null
  hubSensor: number | null
  /** Slot whose filament is at the hub, as drawn on the path. */
  hubSlot: number | null
  /** Slot whose filament reaches the toolhead. */
  toolheadSlot: number | null
  toolheadFilament: boolean | null
  /** Filament at the toolhead with the Box hub clear, outside a print: the external spool's. */
  externalAtToolhead: boolean
  task: QidiBoxTask | null
  taskText: string | null
  warnings: string[]
  busy: boolean
  mappingLocked: boolean
  strandedRecovery: boolean
  strandedSlot: number | null
  climates: BoxClimate[]
  printState: string
  canCold: boolean
  /** Valve Oil's timed heat (vo_box_heat), which turns a Box heater off after a number of hours (BOX_START_DRYING). */
  canTimeHeat: boolean
  canJog: boolean
  /** Valve Oil's slot jog runs: no print printing and no Box task moving; a paused print or a failed Box step waits. */
  jogFree: boolean
  canCut: boolean
  /** Valve Oil can write spool tags (VO_BOX_RFID_WRITE), with the firmware filament database whose IDs tags carry. */
  canWriteTag: boolean
  /** Slots whose filament the Box set from the spool's RFID tag. */
  fromTag: Record<number, boolean>
  /** Tool names (T0…) mapped to each slot. */
  toolsBySlot: Record<number, string[]>
  /** QIDI defines T0–T15 whatever Boxes are connected, so tool buttons follow the Box instead. */
  managesTools: boolean
  /** The tools T_MANAGER can load, with the active one; empty while the Box is off. */
  toolButtons: QidiBoxToolButton[]
  /** The slot's filament can be edited: the firmware database on 01.01.07.01, QIDI's list before it. */
  canEditFilament: boolean
  /** 01.01.07.01's filament database was read but lists no filaments. */
  filamentDatabaseInvalid: boolean
  flowPaused: boolean
  /**
   * An external-spool load waits for the operator to push filament into the toolhead. QIDI's grip and load steps fail
   * until the toolhead sensor detects filament and retry by themselves, so this isn't a failure.
   */
  waitingForFilament: boolean
  /** The failed step's console error, then QIDI's Box warnings. */
  problems: string[]
  spoolRoll: SpoolRoll | null
}

const num = (v: unknown) => (typeof v === 'number' && isFinite(v) ? v : null)

export function deriveBox(s: PrinterState, lists: Lists): BoxState {
  const st = s.status
  const variables = st.save_variables?.variables ?? {}
  const boxCount = Math.max(0, Math.min(4, Number(variables.box_count ?? 0) || 0))
  const hasController = st.multi_color_controller != null
  const slots = qidiBoxSlots(st, lists.legacy)
  const printState = (st.print_stats?.state ?? 'standby') as string
  const task = qidiBoxTask(st)
  const ready = s.klippy === 'ready'
  const busy = !ready || printState === 'printing' || !!st.box_extras?.box_button_state || task != null
  const toolheadFilament = st['filament_switch_sensor filament_switch_sensor']?.filament_detected ?? null
  // With no Box, whatever is at the toolhead came from the external spool.
  const loadedSlot = boxCount === 0 ? (toolheadFilament === true ? QIDI_BOX_EXTERNAL_SLOT : null) : qidiBoxLoadedSlot(st, slots)
  const hubSensor = qidiBoxHubSensor(st)
  const hubPick = qidiBoxHubSlot(st, slots)
  const hubSlot = hubSensor !== 0 ? null : loadedSlot != null && loadedSlot !== QIDI_BOX_EXTERNAL_SLOT ? loadedSlot : hubPick
  // Filament stopped between the hub and the toolhead needs a Box's hub; with none, a hub reading means nothing.
  const strandedRecovery = ready && hasController && boxCount > 0 && qidiBoxStrandedRecovery(st)

  const toolMap: Record<number, number> = {}
  for (let t = 0; t < 16; t++) {
    const slot = qidiBoxSlotNumber(variables[`value_t${t}`])
    if (slot != null) toolMap[t] = slot
  }

  const climates: BoxClimate[] = []
  for (let b = 1; b <= boxCount; b++) {
    const aht = st[`aht20_f heater_box${b}`]
    const heaterName = `heater_generic heater_box${b}`
    const heater = st[heaterName]
    const end = st.vo_box_heat?.end_times?.[b - 1]
    climates.push({
      box: b,
      humidity: num(aht?.humidity) != null ? Math.round(aht.humidity) : null,
      temperature: num(aht?.temperature) ?? num(heater?.temperature),
      target: num(heater?.target),
      heater: heater ? heaterName : null,
      endsAt: num(end),
    })
  }

  const text: QidiBoxStepText | null = qidiBoxTaskText(st)
  const commands = s.commands
  const flowPaused = task?.paused === true
  const lastError = flowPaused ? qidiBoxLastError(s.console.filter((l) => l.kind !== 'command').map((l) => l.text)) : null
  const warnings = qidiBoxWarnings(st.multi_color_controller?.box_warning_info)
  const toolsBySlot: Record<number, string[]> = {}
  for (const [tool, slot] of Object.entries(toolMap)) (toolsBySlot[slot] ??= []).push(`T${tool}`)
  const enabled = Number(variables.enable_box ?? 0) === 1
  const currentTool = Number(variables.extrude_state)
  const roll = st.vo_box_spool_roll
  const fromTag: Record<number, boolean> = {}
  for (const slot of slots) {
    const infos = slot.index === QIDI_BOX_EXTERNAL_SLOT ? [st.multi_color_controller?.extra?.filament_info] : st.box_extras?.boxes?.[Math.floor(slot.index / 4)]?.filament_info
    const info = Array.isArray(infos) ? (infos.find((i) => i?.index === slot.index % 4) ?? infos[slot.index % 4]) : undefined
    if (slot.present && Number(info?.info_from_rfid) === 1) fromTag[slot.index] = true
  }
  return {
    boxCount,
    hasController,
    // QIDI's SET_ENABLE_RFID_READ saves auto_read_rfid and, without a USB Box, also sends it to the RS-485 Boxes online
    // through box485. Without a [box485] section that path stops Klipper with an internal error, so it needs box485.
    rfidViaController: hasController && commands.includes('SET_ENABLE_RFID_READ') && s.objects.includes('box485'),
    enabled,
    autoReload: Number(variables.auto_reload_detect ?? 0) === 1,
    slots,
    reloadGroups: Number(variables.auto_reload_detect ?? 0) === 1 ? qidiBoxReloadGroups(slots) : {},
    toolMap,
    loadedSlot,
    lastLoadSlot: qidiBoxSlotNumber(variables.last_load_slot),
    hubSensor,
    hubSlot,
    toolheadSlot: toolheadFilament ? loadedSlot : null,
    toolheadFilament,
    externalAtToolhead: qidiBoxExternalAtToolhead(st),
    task,
    taskText: text ? stepText(text, task?.paused ?? false) : null,
    warnings,
    busy,
    mappingLocked: busy || printState === 'paused',
    strandedRecovery,
    strandedSlot: strandedRecovery ? hubPick : null,
    climates,
    printState,
    canCold: commands.includes('VO_CUT_FILAMENT'),
    canTimeHeat: s.objects.includes('vo_box_heat') && commands.includes('BOX_START_DRYING'),
    canJog: commands.includes('VO_BOX_SLOT_JOG'),
    jogFree: ready && printState !== 'printing' && !st.box_extras?.box_button_state && (task == null || task.paused),
    canCut: commands.includes('VO_CUT_FILAMENT'),
    canWriteTag: commands.includes('VO_BOX_RFID_WRITE') && hasController && !!lists.database?.length,
    fromTag,
    toolsBySlot,
    managesTools: variables.box_count != null || hasController,
    // T_MANAGER does nothing while the Box is off.
    toolButtons: enabled ? qidiBoxToolButtons(toolMap, slots, loadedSlot, Number.isInteger(currentTool) ? currentTool : null) : [],
    canEditFilament: hasController ? !!lists.database?.length : lists.legacy != null,
    filamentDatabaseInvalid: hasController && lists.databaseError,
    flowPaused,
    waitingForFilament: (task?.step === 'EXT_BITE' || task?.step === 'EXT_LOAD') && toolheadFilament === false,
    problems: [...new Set([...(lastError ? [lastError.code ? `${lastError.message} (${lastError.code})` : lastError.message] : []), ...warnings])],
    spoolRoll: roll ? { rolling: typeof roll.rolling === 'string' ? roll.rolling : null } : null,
  }
}

// Every step key qidiBoxStepText gives, each with a whole message for the running and the failed step.
const STEP_KEYS = new Set(['heat', 'heat_slot', 'heat_external', 'heat_temp', 'heat_temp_slot', 'heat_temp_external', 'cut', 'purge', 'wipe', 'bite', 'load', 'load_slot', 'load_external', 'unload', 'unload_slot', 'unload_external', 'eject', 'eject_slot', 'working'])

function stepText(s: QidiBoxStepText, failed: boolean): string {
  const key = STEP_KEYS.has(s.key) ? s.key : 'working'
  const vars = { slot: String(s.params.slot ?? ''), temp: String(s.params.temp ?? '') }
  if (!failed) return t(`box.step.${key}` as MessageKey, vars)
  return s.key === QIDI_BOX_STEP_UNKNOWN ? t('box.step.unknown_failed') : t(`box.step.${key}_failed` as MessageKey, vars)
}

// ---- actions: the commands the Fluidd fork sends ----

export type SlotActions = { load: boolean; unload: boolean; eject: boolean; rfid: boolean; edit: boolean; writeTag: boolean; jog: boolean; cut: boolean; hint: string | null }

/**
 * With no Box connected, the external spool loads and unloads through QIDI's controller, as from the touchscreen:
 * LOAD_FILAMENT_CONTROL and UNLOAD_FILAMENT_CONTROL with slot 16.
 */
export const externalSpoolLoads = (box: BoxState) => box.boxCount === 0 && box.hasController

/**
 * With a Box connected, the external spool has Load into an empty toolhead while the Box hub is clear. QIDI then runs
 * its external-spool load whatever slot it last loaded: it heats, waits for the filament to be pushed into the
 * toolhead, and purges it at the chute.
 */
export const externalSpoolLoadsWithBox = (box: BoxState) =>
  box.boxCount > 0 && box.hasController && box.toolheadFilament === false && box.hubSensor != null && box.hubSensor !== 0

/**
 * With a Box connected, the external spool has Unload, offered for filament at the toolhead while the Box hub is clear
 * (externalAtToolhead), which can't be the Box's. QIDI refuses that unload when it still records a Box slot as loaded;
 * Valve Oil's vo_box_flow_recovery records the external spool first.
 */
export const externalSpoolUnloadsWithBox = (box: BoxState) => box.boxCount > 0 && box.hasController

/**
 * The external spool's filament isn't at the toolhead, as far as the printer can tell. No sensor sees a spool on the
 * external holder, so its saved filament is only what it will be once loaded, and it's shown as not loaded.
 */
export const externalIdle = (box: BoxState, slot: QidiBoxSlot) =>
  slot.index === QIDI_BOX_EXTERNAL_SLOT && box.loadedSlot !== slot.index && box.toolheadFilament != null

/** Which actions the selected slot allows right now, matching the Fluidd fork's QIDI Box card. */
export function slotActions(box: BoxState, slot: QidiBoxSlot): SlotActions {
  const isBox = slot.index !== QIDI_BOX_EXTERNAL_SLOT
  const base = !box.busy && isBox && slot.present
  const atHubLoaded = box.hubSensor === 0 && box.lastLoadSlot === slot.index
  // The external spool loads into an empty toolhead and unloads what the toolhead sensor detects.
  const external = !isBox && !box.busy && externalSpoolLoads(box)
  const externalWithBox = !isBox && !box.mappingLocked && externalSpoolUnloadsWithBox(box) && box.externalAtToolhead
  const externalLoadWithBox = !isBox && !box.mappingLocked && externalSpoolLoadsWithBox(box)
  let unload = (base && atHubLoaded) || (external && box.toolheadFilament === true) || externalWithBox
  let eject = base
  // Filament stranded between the hub and the toolhead can be unloaded or ejected even while a failed flow is paused,
  // from the slot at the hub when that's known, as Valve Oil refuses any other.
  if (box.strandedRecovery && isBox && slot.present) {
    const ok = box.strandedSlot == null || box.strandedSlot === slot.index
    unload = ok
    eject = ok
  }
  return {
    load: (base && box.enabled && !atHubLoaded) || (external && box.toolheadFilament === false) || externalLoadWithBox,
    unload,
    eject,
    rfid: base,
    edit: !box.busy && slot.present && box.canEditFilament,
    // A spool on an empty slot's rollers can be tagged before its filament is fed.
    writeTag: box.canWriteTag && isBox && !box.busy,
    jog: box.canJog && isBox && box.jogFree,
    cut: box.canCut && !box.mappingLocked,
    hint: box.strandedRecovery ? strandedHint(box, slot) : null,
  }
}

export type ShownButtons = { load: boolean; unload: boolean; eject: boolean; cut: boolean }

/**
 * Which of Load, Unload, Eject, and Cut a slot shows: only those that fit where its filament is. Unload and Eject once
 * it's at the toolhead, Load and Eject while it's at its slot (Eject alone with Use QIDI Box off), and Cut only for
 * the filament at the toolhead. An empty
 * slot has none of them. With no Box, the external spool shows Load or Unload as the toolhead sensor says, and both
 * when it says nothing. The VO screen's `shown_buttons` is the same.
 */
export function shownButtons(box: BoxState, slot: QidiBoxSlot): ShownButtons {
  const a = slotActions(box, slot)
  if (slot.index === QIDI_BOX_EXTERNAL_SLOT) {
    const cut = box.canCut && box.loadedSlot === slot.index
    if (externalSpoolLoads(box)) return { load: box.toolheadFilament !== true, unload: box.toolheadFilament !== false, eject: false, cut }
    return { load: externalSpoolLoadsWithBox(box), unload: box.toolheadFilament !== false && externalSpoolUnloadsWithBox(box), eject: false, cut }
  }
  if (!slot.present) return { load: false, unload: false, eject: false, cut: false }
  // At the toolhead: the hub sensor has it from this slot, stranded filament from it, or QIDI's loaded slot.
  const atToolhead = a.unload || (!a.load && box.loadedSlot === slot.index)
  // With Use QIDI Box off the Box loads nothing (vo_box_flow_recovery refuses it), so Load is hidden. Unload and
  // Eject stay, for a slot loaded before the switch was turned off.
  return { load: !atToolhead && box.enabled, unload: atToolhead, eject: true, cut: box.canCut && atToolhead }
}

function strandedHint(box: BoxState, slot: QidiBoxSlot) {
  const at = box.strandedSlot
  if (at == null) return t('box.slot.stranded')
  const label = qidiBoxSlotLabel(at)
  return at === slot.index ? t('box.slot.stranded_here', { slot: label }) : t('box.slot.stranded_elsewhere', { slot: label })
}

/** What a slot holds, as the Box card's overline: the slot, its tools, and whether it's loaded. */
export function slotOverline(box: BoxState, slot: QidiBoxSlot) {
  // With no Box, the external spool has a card of its own, and prints use it whatever the tool map says.
  if (box.boxCount === 0) return box.loadedSlot === slot.index ? t('box.slot.at_toolhead') : t('box.slot.not_at_toolhead')
  const tools = box.toolsBySlot[slot.index] ?? []
  const where = slot.index === QIDI_BOX_EXTERNAL_SLOT ? [t('box.external_spool')] : [t('box.box_n', { n: Math.floor(slot.index / 4) + 1 }), slot.label]
  const state = box.loadedSlot === slot.index ? t('box.slot.loaded') : externalIdle(box, slot) ? t('box.slot.not_loaded') : null
  return [...where, ...tools, state].filter(Boolean).join(' · ')
}

/** Automatic reload for a slot, as the fork's card says it. */
export function reloadText(box: BoxState, slot: QidiBoxSlot) {
  if (!box.autoReload) return t('box.slot.reload_off')
  const group = box.reloadGroups[slot.index]
  if (!group) return t('box.slot.reload_none')
  return t('box.slot.reload_with', { slots: group.members.filter((m) => m !== slot.index).map(qidiBoxSlotLabel).join(', ') })
}

/** A slot tile's state: loaded to the toolhead, parked at the hub, ready at its inlet, or empty. */
export function slotStatus(box: BoxState, slot: QidiBoxSlot): 'loaded' | 'hub' | 'ready' | 'empty' | 'reading' {
  if (slot.reading) return 'reading'
  if (box.loadedSlot === slot.index) return 'loaded'
  if (box.hubSensor === 0 && box.hubSlot === slot.index) return 'hub'
  return slot.present ? 'ready' : 'empty'
}

/**
 * The Box card's Use QIDI Box switch (enable_box), which sets every later print's filament source: shown with a Box
 * attached, and fixed, showing what the print uses, while Klipper isn't ready or a print is running or paused.
 */
export function boxSwitch(box: Pick<BoxState, 'boxCount' | 'printState'>, klippyReady: boolean): { shown: boolean; locked: boolean } {
  return { shown: box.boxCount > 0, locked: !klippyReady || box.printState === 'printing' || box.printState === 'paused' }
}

// QIDI's Box settings are saved variables its Box modules read.
export type BoxSetting = 'auto_read_rfid' | 'auto_init_detect' | 'auto_reload_detect' | 'enable_box'

// Unloads and ejects run cold between prints, the external spool's too, wherever Valve Oil can cut cold.
const cold = (box: BoxState) => (box.canCold && box.printState !== 'paused' ? ' COLD=1' : '')

const heaterCommand = (heater: string, target: number) => gcode`SET_HEATER_TEMPERATURE HEATER=${heater.replace(/^heater_generic /, '')} TARGET=${target}`

export const boxCommands = {
  load: (box: BoxState, slot: number) => (box.hasController ? gcode`LOAD_FILAMENT_CONTROL SLOT=${slot}` : gcode`E_LOAD slot=${slot}`),
  unload: (box: BoxState, slot: number) => (box.hasController ? gcode`UNLOAD_FILAMENT_CONTROL SLOT=${slot}${cold(box)}` : gcode`E_UNLOAD slot=${slot}`),
  eject: (box: BoxState, slot: number) => (box.hasController ? gcode`EJECT_FILAMENT_CONTROL SLOT=${slot}${cold(box)}` : gcode`E_BOX slot=${slot}`),
  rfid: (box: BoxState, slot: number) => (box.hasController ? gcode`READ_RFID SLOT=${slot}` : gcode`RFID_READ SLOT=slot${slot}`),
  writeTag: (slot: number, filamentId: string, colors: string[]) => gcode`VO_BOX_RFID_WRITE SLOT=${slot} FILAMENT=${filamentId} COLORS=${colors.map((c) => c.replace('#', '').toUpperCase()).join(',')}`,
  cut: () => 'VO_CUT_FILAMENT',
  jog: (slot: number, mm: number) => gcode`VO_BOX_SLOT_JOG SLOT=${slot} DISTANCE=${mm}`,
  retry: () => 'FLOW_RETRY',
  stop: () => 'FLOW_STOP',
  mapTool: (tool: number, slot: number) => gcode`SAVE_VARIABLE VARIABLE=value_t${tool} VALUE="'slot${slot}'"`,
  // QIDI's SET_ENABLE_AUTO_RELOAD and SET_ENABLE_INIT_READ_RFID only save their variable, so those stay direct saves.
  setting: (name: BoxSetting, on: boolean, box?: Pick<BoxState, 'rfidViaController'>) => (name === 'auto_read_rfid' && box?.rfidViaController ? gcode`SET_ENABLE_RFID_READ ENABLE=${on ? 1 : 0}` : gcode`SAVE_VARIABLE VARIABLE=${name} VALUE=${on ? 1 : 0}`),
  tool: (tool: number) => gcode`T${tool}`,
  heater: heaterCommand,
  // Valve Oil's timed heat takes over QIDI's drying commands. TIME is whole hours, and starting again on a Box that
  // already heats replaces its target and its end.
  heatFor: (boxNumber: number, temp: number, hours: number) => gcode`BOX_START_DRYING BOX=${boxNumber} TEMP=${temp} TIME=${hours}`,
  // Ending the timer turns the heater off, so the target goes straight back on in the same script, with nothing between.
  clearTime: (boxNumber: number, heater: string, target: number) => `${gcode`BOX_STOP_DRYING BOX=${boxNumber}`}\n${heaterCommand(heater, target)}`,
}

/** Names as one list in the language shown: "1A, 1B, and 1C". */
export function listAnd(items: string[]): string {
  return new Intl.ListFormat(locale(), { type: 'conjunction' }).format(items)
}

/**
 * Seconds left in a Box's timed heat, or null while it holds until turned off. It counts down from the end the printer
 * reports, by this browser's clock, up to the whole minute like a kitchen timer, so a heat for 8 hours shows 8 hours
 * the moment it starts.
 */
export function heatLeft(c: BoxClimate | undefined, now: number): number | null {
  if (!c?.target || c.endsAt == null) return null
  return Math.max(0, Math.ceil((c.endsAt - now) / 60) * 60)
}

/** Highest Box heater target: the lowest Box limit among loaded filaments, capped by the heater's config. */
export function boxHeaterMax(box: BoxState, boxNumber: number, configMax: number | undefined): number {
  const limits = box.slots
    .filter((sl) => sl.index !== QIDI_BOX_EXTERNAL_SLOT && Math.floor(sl.index / 4) === boxNumber - 1 && sl.present)
    .map((sl) => sl.boxMaxTemp)
    .filter((x): x is number => x != null)
  const limit = limits.length ? Math.min(...limits) : null
  const cfg = configMax ?? 65
  return limit == null ? cfg : Math.min(limit, cfg)
}

/** The present slots of a Box whose filament sets its heater limit, the lowest Box limit among them. */
export function boxHeatLimiters(box: BoxState, boxNumber: number): QidiBoxSlot[] {
  const inBox = box.slots.filter((sl) => sl.index !== QIDI_BOX_EXTERNAL_SLOT && Math.floor(sl.index / 4) === boxNumber - 1 && sl.present && sl.boxMaxTemp != null)
  const low = Math.min(...inBox.map((sl) => sl.boxMaxTemp!))
  return inBox.filter((sl) => sl.boxMaxTemp === low)
}

export function slotByIndex(box: BoxState, index: number | null | undefined) {
  return index == null ? undefined : box.slots.find((s) => s.index === index)
}

// ---- continuing a print paused by a Box slot runout (VO_RUNOUT_CONTINUE) ----
export interface RunoutChoices {
  ranOut: QidiBoxSlot | null
  /** A loaded slot holding the same filament as the one that ran out. */
  suggested: QidiBoxSlot | null
  /** Every other loaded slot, the refilled one that ran out among them, in slot order. */
  others: QidiBoxSlot[]
}

// The filament QIDI's automatic reload matches on: color, filament, and vendor (as qidiBoxReloadGroups).
const sameFilament = (a: QidiBoxSlot, b: QidiBoxSlot) => !!a.color && !!a.name && a.color === b.color && a.name === b.name && a.vendor === b.vendor

export function runoutChoices(slots: QidiBoxSlot[], runoutSlot: number): RunoutChoices {
  const ranOut = slots.find((s) => s.index === runoutSlot) ?? null
  const loaded = slots.filter((s) => s.index !== QIDI_BOX_EXTERNAL_SLOT && s.present)
  const suggested = (ranOut && loaded.find((s) => s.index !== runoutSlot && sameFilament(ranOut, s))) ?? null
  return { ranOut, suggested, others: loaded.filter((s) => s !== suggested) }
}
