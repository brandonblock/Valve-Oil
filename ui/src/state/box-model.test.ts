import { describe, expect, it } from 'vitest'
import type { PrinterState } from './printer'
import { QIDI_BOX_EXTERNAL_SLOT } from '../qidi/qidi-box'
import { boxCommands, boxHeaterMax, boxSwitch, deriveBox, externalIdle, heatLeft, shownButtons, slotActions, slotByIndex, slotOverline, type BoxState, type Lists, type SlotActions } from './box-model'

type Status = PrinterState['status']

const NO_LISTS: Lists = { legacy: null, database: null, databaseError: false }
// Firmware 01.01.07.01's filament database, read from the printer.
const DATABASE: Lists = { legacy: null, database: [{ id: 'QF001', name: 'PLA Rapido', type: 'PLA', vendor: 'QIDI' }], databaseError: false }

// Valve Oil's own Box commands, as Klipper lists them when Valve Oil is installed.
const VALVE_OIL_COMMANDS = ['VO_CUT_FILAMENT', 'VO_BOX_SLOT_JOG', 'VO_BOX_RFID_WRITE']

// Slots are numbered from 0 across Boxes: 1A is 0, 2A is 4, 2B is 5.
const SLOT_2A = 4
const SLOT_2B = 5

/**
 * The Box as the UI derives it from what Klipper reports: two Boxes, switched on, Klipper ready and idle, unless a
 * test says otherwise. `controller` is firmware 01.01.07.01's multi_color_controller, which earlier firmware lacks.
 */
function box({
  controller = true,
  variables = {},
  status = {},
  commands = [],
  objects = [],
  klippy = 'ready',
  lists = NO_LISTS,
}: { controller?: boolean; variables?: Record<string, unknown>; status?: Status; commands?: string[]; objects?: string[]; klippy?: PrinterState['klippy']; lists?: Lists } = {}): BoxState {
  const printer: PrinterState = {
    conn: 'open',
    connLost: false,
    klippy,
    klippyMessage: '',
    objects,
    status: {
      ...(controller ? { multi_color_controller: {} } : {}),
      save_variables: { variables: { box_count: 2, enable_box: 1, slot_sync: 'slot-1', ...variables } },
      print_stats: { state: 'standby' },
      ...status,
    },
    temps: {},
    console: [],
    commands,
    heaterSettings: {},
    settings: {},
    server: null,
    host: null,
    fileRevs: {},
    historyRev: 0,
  }
  return deriveBox(printer, lists)
}

/** Filament at the inlet of each given slot: its box_stepper's runout_button reads 0. */
const inlets = (...slots: number[]): Status => Object.fromEntries(slots.map((s) => [`box_stepper slot${s}`, { runout_button: 0 }]))

/** The actions a slot's buttons offer, by name. */
const offered = (b: BoxState, slot: number) => {
  const actions = slotActions(b, slotByIndex(b, slot)!)
  return (Object.keys(actions) as (keyof SlotActions)[]).filter((k) => actions[k] === true).sort()
}

describe('Box commands on firmware 01.01.07.01', () => {
  it('loads a slot and reads its tag by slot number', () => {
    const b = box()
    expect(boxCommands.load(b, 0)).toBe('LOAD_FILAMENT_CONTROL SLOT=0')
    expect(boxCommands.load(b, SLOT_2B)).toBe('LOAD_FILAMENT_CONTROL SLOT=5')
    expect(boxCommands.rfid(b, SLOT_2B)).toBe('READ_RFID SLOT=5')
  })

  it('unloads and ejects with QIDI’s heated flow when Valve Oil’s cold cut is not installed', () => {
    const b = box()
    expect(boxCommands.unload(b, SLOT_2B)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=5')
    expect(boxCommands.eject(b, SLOT_2B)).toBe('EJECT_FILAMENT_CONTROL SLOT=5')
  })

  it('unloads and ejects cold when Valve Oil’s cold cut is installed, and never loads cold', () => {
    const b = box({ commands: VALVE_OIL_COMMANDS })
    expect(boxCommands.unload(b, SLOT_2B)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=5 COLD=1')
    expect(boxCommands.eject(b, SLOT_2B)).toBe('EJECT_FILAMENT_CONTROL SLOT=5 COLD=1')
    expect(boxCommands.load(b, SLOT_2B)).toBe('LOAD_FILAMENT_CONTROL SLOT=5')
  })

  it('leaves COLD off while a print is paused, when the printer refuses it', () => {
    const b = box({ commands: VALVE_OIL_COMMANDS, status: { print_stats: { state: 'paused' } } })
    expect(boxCommands.unload(b, SLOT_2B)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=5')
    expect(boxCommands.eject(b, SLOT_2B)).toBe('EJECT_FILAMENT_CONTROL SLOT=5')
  })
})

describe('Box commands on firmware before 01.01.07.01', () => {
  it('sends QIDI’s earlier commands in their own parameter forms', () => {
    const b = box({ controller: false })
    expect(boxCommands.load(b, SLOT_2B)).toBe('E_LOAD slot=5')
    expect(boxCommands.unload(b, SLOT_2B)).toBe('E_UNLOAD slot=5')
    expect(boxCommands.eject(b, SLOT_2B)).toBe('E_BOX slot=5')
    expect(boxCommands.rfid(b, SLOT_2B)).toBe('RFID_READ SLOT=slot5')
  })

  it('never adds COLD, which those commands don’t take', () => {
    const b = box({ controller: false, commands: VALVE_OIL_COMMANDS })
    expect(boxCommands.unload(b, 0)).toBe('E_UNLOAD slot=0')
    expect(boxCommands.eject(b, 0)).toBe('E_BOX slot=0')
  })
})

describe('Box tag, jog, tool, setting, and heater commands', () => {
  it('writes a tag with the slot number, the filament ID, and each color as bare upper-case hex', () => {
    expect(boxCommands.writeTag(3, 'QF001', ['#ff8800'])).toBe('VO_BOX_RFID_WRITE SLOT=3 FILAMENT=QF001 COLORS=FF8800')
    expect(boxCommands.writeTag(SLOT_2A, 'QF012', ['#FFFFFF', '#00aa00', '#0000FF', '#101010'])).toBe('VO_BOX_RFID_WRITE SLOT=4 FILAMENT=QF012 COLORS=FFFFFF,00AA00,0000FF,101010')
  })

  it('jogs a slot toward the toolhead with a positive distance and back with a negative one', () => {
    expect(boxCommands.jog(SLOT_2A, 10)).toBe('VO_BOX_SLOT_JOG SLOT=4 DISTANCE=10')
    expect(boxCommands.jog(SLOT_2A, -10)).toBe('VO_BOX_SLOT_JOG SLOT=4 DISTANCE=-10')
  })

  it('maps a tool to a slot as the quoted slot name QIDI saves', () => {
    expect(boxCommands.mapTool(0, SLOT_2A)).toBe(`SAVE_VARIABLE VARIABLE=value_t0 VALUE="'slot4'"`)
    expect(boxCommands.mapTool(15, QIDI_BOX_EXTERNAL_SLOT)).toBe(`SAVE_VARIABLE VARIABLE=value_t15 VALUE="'slot16'"`)
  })

  it('saves a Box setting as 1 or 0', () => {
    expect(boxCommands.setting('enable_box', true)).toBe('SAVE_VARIABLE VARIABLE=enable_box VALUE=1')
    expect(boxCommands.setting('auto_reload_detect', false)).toBe('SAVE_VARIABLE VARIABLE=auto_reload_detect VALUE=0')
  })

  it("sends detection on insertion through QIDI's command, which also reaches RS-485 Boxes, only where box485 is configured", () => {
    const rs485 = box({ commands: ['SET_ENABLE_RFID_READ'], objects: ['multi_color_controller', 'box485'] })
    expect(boxCommands.setting('auto_read_rfid', true, rs485)).toBe('SET_ENABLE_RFID_READ ENABLE=1')
    expect(boxCommands.setting('auto_read_rfid', false, rs485)).toBe('SET_ENABLE_RFID_READ ENABLE=0')
    // QIDI's commands for the other toggles only save the variable.
    expect(boxCommands.setting('auto_init_detect', true, rs485)).toBe('SAVE_VARIABLE VARIABLE=auto_init_detect VALUE=1')
    expect(boxCommands.setting('auto_reload_detect', false, rs485)).toBe('SAVE_VARIABLE VARIABLE=auto_reload_detect VALUE=0')
    // Without box485, QIDI's command would stop Klipper looking it up; before 01.01.07.01 there is no such command.
    for (const b of [
      box({ commands: ['SET_ENABLE_RFID_READ'], objects: ['multi_color_controller'] }),
      box({ controller: false, objects: ['box485'] }),
    ]) {
      expect(boxCommands.setting('auto_read_rfid', true, b)).toBe('SAVE_VARIABLE VARIABLE=auto_read_rfid VALUE=1')
    }
  })

  it('selects a tool by its number', () => {
    expect(boxCommands.tool(0)).toBe('T0')
    expect(boxCommands.tool(15)).toBe('T15')
  })

  it('sets and turns off a Box heater by the heater’s short name', () => {
    const b = box({ status: { 'heater_generic heater_box2': { temperature: 31, target: 0 } } })
    const heater = b.climates.find((c) => c.box === 2)!.heater!
    expect(boxCommands.heater(heater, 45)).toBe('SET_HEATER_TEMPERATURE HEATER=heater_box2 TARGET=45')
    expect(boxCommands.heater(heater, 0)).toBe('SET_HEATER_TEMPERATURE HEATER=heater_box2 TARGET=0')
  })

  it('heats a Box for a number of hours through QIDI’s drying command, which Valve Oil’s timed heat takes over', () => {
    expect(boxCommands.heatFor(2, 45, 12)).toBe('BOX_START_DRYING BOX=2 TEMP=45 TIME=12')
    expect(boxCommands.heatFor(1, 50, 1)).toBe('BOX_START_DRYING BOX=1 TEMP=50 TIME=1')
  })

  it('clears a timed heat’s time and puts the target straight back, in one script', () => {
    expect(boxCommands.clearTime(2, 'heater_generic heater_box2', 50)).toBe('BOX_STOP_DRYING BOX=2\nSET_HEATER_TEMPERATURE HEATER=heater_box2 TARGET=50')
  })

  it('retries or stops a paused flow with QIDI’s commands, and cuts with Valve Oil’s', () => {
    expect(boxCommands.retry()).toBe('FLOW_RETRY')
    expect(boxCommands.stop()).toBe('FLOW_STOP')
    expect(boxCommands.cut()).toBe('VO_CUT_FILAMENT')
  })
})

describe('deriveBox', () => {
  const commandName = (gcode: string) => gcode.split(' ')[0]

  it('finds Valve Oil’s cut, jog, and tag writing by the commands those actions send', () => {
    const without = box({ lists: DATABASE })
    expect([without.canCut, without.canCold, without.canJog, without.canWriteTag]).toEqual([false, false, false, false])
    const sent = [boxCommands.cut(), commandName(boxCommands.jog(0, 10)), commandName(boxCommands.writeTag(0, 'QF001', ['#FFFFFF']))]
    const installed = box({ lists: DATABASE, commands: sent })
    expect([installed.canCut, installed.canCold, installed.canJog, installed.canWriteTag]).toEqual([true, true, true, true])
  })

  it('writes tags only with the firmware filament database, whose IDs the tags carry', () => {
    expect(box({ commands: VALVE_OIL_COMMANDS, lists: NO_LISTS }).canWriteTag).toBe(false)
    expect(box({ controller: false, commands: VALVE_OIL_COMMANDS, lists: DATABASE }).canWriteTag).toBe(false)
  })

  it('reads the tool map in the form the mapping command saves it, skipping tools with no slot', () => {
    const b = box({ variables: { value_t0: 'slot4', value_t2: 'slot5', value_t3: 'slot5', value_t4: 'slot-1', value_t5: 16 } })
    expect(b.toolMap).toEqual({ 0: 4, 2: 5, 3: 5 })
    expect(b.toolsBySlot).toEqual({ 4: ['T0'], 5: ['T2', 'T3'] })
  })

  it('offers tool buttons for mapped Box slots only while the Box is switched on', () => {
    const variables = { value_t0: 'slot0', value_t1: 'slot5', value_t2: 'slot16' }
    const on = box({ variables })
    expect(on.toolButtons.map((t) => boxCommands.tool(t.tool))).toEqual(['T0', 'T1'])
    expect(box({ variables: { ...variables, enable_box: 0 } }).toolButtons).toEqual([])
  })
})

describe('slotActions', () => {
  it('offers Load, Eject, and Read RFID for filament waiting at a slot’s inlet', () => {
    expect(offered(box({ status: inlets(SLOT_2B) }), SLOT_2B)).toEqual(['eject', 'load', 'rfid'])
  })

  it('offers Unload instead of Load for the last-loaded slot while its filament is at the hub', () => {
    const b = box({ variables: { last_load_slot: 'slot5' }, status: { ...inlets(SLOT_2A, SLOT_2B), box_extras: { b_endstop_state: 0 } } })
    expect(offered(b, SLOT_2B)).toEqual(['eject', 'rfid', 'unload'])
    expect(offered(b, SLOT_2A)).toEqual(['eject', 'load', 'rfid'])
  })

  it('offers an empty slot only what works without filament: jog, cut, and writing the spool’s tag', () => {
    expect(offered(box(), SLOT_2B)).toEqual([])
    expect(offered(box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE }), SLOT_2B)).toEqual(['cut', 'jog', 'writeTag'])
  })

  it('offers the external spool no Box motion or tag actions', () => {
    const b = box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE, status: inlets(SLOT_2B) })
    expect(offered(b, QIDI_BOX_EXTERNAL_SLOT)).toEqual(['cut', 'edit'])
  })

  it.each<[string, Parameters<typeof box>[0]]>([
    ['a print is running', { status: { ...inlets(SLOT_2B), print_stats: { state: 'printing' } } }],
    ['Klipper is not ready', { status: inlets(SLOT_2B), klippy: 'shutdown' }],
    ['a Box flow is running', { status: { ...inlets(SLOT_2B), multi_color_controller: { task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: false } } } }],
    ['the Box’s button is busy', { status: { ...inlets(SLOT_2B), box_extras: { box_button_state: 1 } } }],
  ])('offers nothing while %s', (_, options) => {
    expect(offered(box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE, ...options }), SLOT_2B)).toEqual([])
  })

  it('still loads, ejects, and jogs while a print is paused, but doesn’t cut', () => {
    const b = box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE, status: { ...inlets(SLOT_2B), print_stats: { state: 'paused' } } })
    expect(offered(b, SLOT_2B)).toEqual(['edit', 'eject', 'jog', 'load', 'rfid', 'writeTag'])
  })

  it('jogs, and offers nothing else, while a failed Box step waits for Retry or Stop', () => {
    const failed = { task: { current_queue: ['BOX_UNLOAD'], current_step: 'BOX_UNLOAD', is_paused: true } }
    const b = box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE, status: { ...inlets(SLOT_2B), multi_color_controller: failed } })
    expect(offered(b, SLOT_2B)).toEqual(['jog'])
  })

  describe('with filament stopped between the hub and the toolhead', () => {
    // The hub sensor sees filament, the toolhead sensor doesn't, and the failed flow is paused.
    const stranded: Status = {
      ...inlets(SLOT_2A, SLOT_2B),
      box_extras: { b_endstop_state: 0 },
      'filament_switch_sensor filament_switch_sensor': { filament_detected: false },
      multi_color_controller: { task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: true } },
    }

    it('offers Unload and Eject for the slot at the hub and nothing for the others', () => {
      const b = box({ variables: { vo_box_hub_slot: 'slot5' }, status: stranded })
      expect(offered(b, SLOT_2B)).toEqual(['eject', 'unload'])
      expect(offered(b, SLOT_2A)).toEqual([])
    })

    it('offers Unload and Eject for every loaded slot when the slot at the hub is unknown', () => {
      const b = box({ status: stranded })
      expect(offered(b, SLOT_2A)).toEqual(['eject', 'unload'])
      expect(offered(b, SLOT_2B)).toEqual(['eject', 'unload'])
    })
  })
})

describe('shownButtons', () => {
  const shown = (b: BoxState, slot: number) => shownButtons(b, slotByIndex(b, slot)!)

  it('shows Unload, Eject, and Cut for filament at the toolhead, and Load and Eject for filament at its slot', () => {
    const b = box({ commands: VALVE_OIL_COMMANDS, variables: { last_load_slot: 'slot5' }, status: { ...inlets(SLOT_2A, SLOT_2B), box_extras: { b_endstop_state: 0 } } })
    expect(shown(b, SLOT_2B)).toEqual({ load: false, unload: true, eject: true, cut: true })
    expect(shown(b, SLOT_2A)).toEqual({ load: true, unload: false, eject: true, cut: false })
  })

  it('hides Load with Use QIDI Box off and keeps Unload and Eject for a slot loaded before it went off', () => {
    // A Box slot's Load drives the Box whatever Use QIDI Box says, and with the Box's tube off for the external spool
    // it fed the slot's filament out of the hub (2026-12-09).
    const b = box({ commands: VALVE_OIL_COMMANDS, variables: { enable_box: 0, last_load_slot: 'slot5' }, status: { ...inlets(SLOT_2A, SLOT_2B), box_extras: { b_endstop_state: 0 } } })
    expect(slotActions(b, slotByIndex(b, SLOT_2A)!).load).toBe(false)
    expect(shown(b, SLOT_2A)).toEqual({ load: false, unload: false, eject: true, cut: false })
    expect(slotActions(b, slotByIndex(b, SLOT_2B)!)).toMatchObject({ unload: true, eject: true })
    expect(shown(b, SLOT_2B)).toEqual({ load: false, unload: true, eject: true, cut: true })
  })

  it('shows an empty slot none of them', () => {
    expect(shown(box({ commands: VALVE_OIL_COMMANDS }), SLOT_2B)).toEqual({ load: false, unload: false, eject: false, cut: false })
  })

  it('keeps the button for where the filament is while the Box is busy, for the operator to see', () => {
    const b = box({ variables: { last_load_slot: 'slot5', slot_sync: 'slot5' }, status: { ...inlets(SLOT_2A, SLOT_2B), box_extras: { b_endstop_state: 0 }, print_stats: { state: 'printing' } } })
    expect(shown(b, SLOT_2B).unload).toBe(true)
    expect(shown(b, SLOT_2A).load).toBe(true)
  })

  it('shows the external spool Load or Unload as the toolhead sensor says with no Box, and both when it says nothing', () => {
    const noBox = (detected?: boolean) =>
      box({ variables: { box_count: 0, slot_sync: 'slot16' }, status: detected === undefined ? {} : { 'filament_switch_sensor filament_switch_sensor': { filament_detected: detected } } })
    expect(shown(noBox(false), QIDI_BOX_EXTERNAL_SLOT)).toMatchObject({ load: true, unload: false, eject: false })
    expect(shown(noBox(true), QIDI_BOX_EXTERNAL_SLOT)).toMatchObject({ load: false, unload: true, eject: false })
    expect(shown(noBox(), QIDI_BOX_EXTERNAL_SLOT)).toMatchObject({ load: true, unload: true })
  })
})

describe('externalIdle', () => {
  const sensor = (detected: boolean) => ({ 'filament_switch_sensor filament_switch_sensor': { filament_detected: detected } })
  const ext = (b: BoxState) => slotByIndex(b, QIDI_BOX_EXTERNAL_SLOT)!

  it('shows the external spool as not loaded while a Box slot or nothing is at the toolhead', () => {
    const fromBox = box({ variables: { slot_sync: 'slot5' }, status: { ...inlets(SLOT_2B), ...sensor(true) } })
    expect(externalIdle(fromBox, ext(fromBox))).toBe(true)
    expect(slotOverline(fromBox, ext(fromBox))).toBe('External spool · not loaded')
    const nothing = box({ status: sensor(false) })
    expect(externalIdle(nothing, ext(nothing))).toBe(true)
  })

  it('shows it as it is once loaded, or when the toolhead sensor says nothing', () => {
    const loaded = box({ variables: { slot_sync: 'slot16' }, status: sensor(true) })
    expect(externalIdle(loaded, ext(loaded))).toBe(false)
    expect(slotOverline(loaded, ext(loaded))).toBe('External spool · loaded')
    const unknown = box({})
    expect(externalIdle(unknown, ext(unknown))).toBe(false)
  })
})

describe('the external spool with no Box', () => {
  // Every supported firmware has QIDI's controller, which runs the external spool's flows without a Box.
  const toolhead = (detected: boolean | undefined): Status =>
    detected === undefined ? {} : { 'filament_switch_sensor filament_switch_sensor': { filament_detected: detected } }
  const noBox = (detected: boolean | undefined, options: Parameters<typeof box>[0] = {}) =>
    box({ commands: VALVE_OIL_COMMANDS, lists: DATABASE, ...options, variables: { box_count: 0, slot_sync: 'slot16', ...options.variables }, status: { ...toolhead(detected), ...options.status } })

  it('loads into an empty toolhead and unloads what the toolhead sensor detects', () => {
    expect(offered(noBox(false), QIDI_BOX_EXTERNAL_SLOT)).toEqual(['cut', 'edit', 'load'])
    expect(offered(noBox(true), QIDI_BOX_EXTERNAL_SLOT)).toEqual(['cut', 'edit', 'unload'])
  })

  it('offers neither without a toolhead sensor reading, or without QIDI’s controller', () => {
    expect(offered(noBox(undefined), QIDI_BOX_EXTERNAL_SLOT)).toEqual(['cut', 'edit'])
    expect(offered(noBox(true, { controller: false }), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
  })

  it.each<[string, Parameters<typeof box>[0]]>([
    ['a print is running', { status: { print_stats: { state: 'printing' } } }],
    ['Klipper is not ready', { klippy: 'shutdown' }],
    ['a flow is running', { status: { multi_color_controller: { task: { current_queue: ['EXT_UNLOAD'], current_step: 'EXT_UNLOAD', is_paused: false } } } }],
  ])('offers neither while %s', (_, options) => {
    expect(offered(noBox(true, options), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
    expect(offered(noBox(false, options), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('load')
  })

  it('still unloads and loads while a print is paused, for a spool that ran out', () => {
    expect(offered(noBox(true, { status: { print_stats: { state: 'paused' } } }), QIDI_BOX_EXTERNAL_SLOT)).toContain('unload')
    expect(offered(noBox(false, { status: { print_stats: { state: 'paused' } } }), QIDI_BOX_EXTERNAL_SLOT)).toContain('load')
  })

  it('reads nothing into a hub sensor reading, which needs a Box', () => {
    const b = noBox(false, { status: { box_extras: { b_endstop_state: 0 }, multi_color_controller: { task: { current_queue: ['EXT_UNLOAD'], current_step: 'EXT_UNLOAD', is_paused: true } } } })
    expect(b.strandedRecovery).toBe(false)
    expect(slotActions(b, slotByIndex(b, QIDI_BOX_EXTERNAL_SLOT)!).hint).toBeNull()
  })

  describe('with a Box connected', () => {
    const withBox = (detected: boolean, hub: number | null, options: Parameters<typeof box>[0] = {}) =>
      box({
        commands: VALVE_OIL_COMMANDS,
        lists: DATABASE,
        ...options,
        variables: { last_load_slot: 'slot0', ...options.variables },
        status: { ...toolhead(detected), ...(hub == null ? {} : { box_extras: { b_endstop_state: hub } }), ...options.status },
      })

    it('unloads filament at the toolhead while the Box hub is clear, whatever QIDI last loaded', () => {
      expect(offered(withBox(true, 1), QIDI_BOX_EXTERNAL_SLOT)).toContain('unload')
      expect(boxCommands.unload(withBox(true, 1), QIDI_BOX_EXTERNAL_SLOT)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1')
    })

    it('leaves filament through the Box hub, an unknown hub, or an empty toolhead to the Box’s slots', () => {
      expect(offered(withBox(true, 0), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
      expect(offered(withBox(true, null), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
      expect(offered(withBox(false, 1), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
    })

    it('loads into an empty toolhead while the Box hub is clear, whatever QIDI last loaded, with Use QIDI Box on or off', () => {
      // QIDI runs its external-spool load for slot 16 into an empty toolhead whatever last_load_slot says.
      for (const enable_box of [1, 0]) {
        const b = withBox(false, 1, { variables: { enable_box } })
        expect(offered(b, QIDI_BOX_EXTERNAL_SLOT)).toContain('load')
        expect(boxCommands.load(b, QIDI_BOX_EXTERNAL_SLOT)).toBe('LOAD_FILAMENT_CONTROL SLOT=16')
        expect(shownButtons(b, slotByIndex(b, QIDI_BOX_EXTERNAL_SLOT)!)).toEqual({ load: true, unload: false, eject: false, cut: false })
      }
    })

    it('hides the Load with filament at the toolhead, through the hub, or an unknown hub', () => {
      for (const [detected, hub] of [[true, 1], [false, 0], [false, null]] as const) {
        const b = withBox(detected, hub)
        expect(offered(b, QIDI_BOX_EXTERNAL_SLOT)).not.toContain('load')
        expect(shownButtons(b, slotByIndex(b, QIDI_BOX_EXTERNAL_SLOT)!).load).toBe(false)
      }
      expect(shownButtons(withBox(true, 1), slotByIndex(withBox(true, 1), QIDI_BOX_EXTERNAL_SLOT)!).unload).toBe(true)
    })

    it.each<[string, Parameters<typeof box>[0]]>([
      ['a print is running', { status: { print_stats: { state: 'printing' } } }],
      ['a print is paused', { status: { print_stats: { state: 'paused' } } }],
      ['a flow is running', { status: { multi_color_controller: { task: { current_queue: ['BOX_LOAD'], current_step: 'BOX_LOAD', is_paused: false } } } }],
    ])('doesn’t unload or load it while %s', (_, options) => {
      expect(offered(withBox(true, 1, options), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('unload')
      expect(offered(withBox(false, 1, options), QIDI_BOX_EXTERNAL_SLOT)).not.toContain('load')
    })
  })

  it('sends QIDI’s controller commands for slot 16, and unloads it cold like a Box slot', () => {
    const b = noBox(true)
    expect(boxCommands.load(b, QIDI_BOX_EXTERNAL_SLOT)).toBe('LOAD_FILAMENT_CONTROL SLOT=16')
    expect(boxCommands.unload(b, QIDI_BOX_EXTERNAL_SLOT)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=16 COLD=1')
    expect(boxCommands.unload(noBox(true, { commands: [] }), QIDI_BOX_EXTERNAL_SLOT)).toBe('UNLOAD_FILAMENT_CONTROL SLOT=16')
  })

  it('shows the external spool loaded exactly while the toolhead sensor detects filament', () => {
    expect(noBox(true).loadedSlot).toBe(QIDI_BOX_EXTERNAL_SLOT)
    expect(noBox(false).loadedSlot).toBeNull()
    expect(slotOverline(noBox(true), slotByIndex(noBox(true), QIDI_BOX_EXTERNAL_SLOT)!)).toBe('Loaded to the toolhead')
    expect(slotOverline(noBox(false), slotByIndex(noBox(false), QIDI_BOX_EXTERNAL_SLOT)!)).toBe('Not loaded')
  })

  it('waits, rather than failing, while the load’s grip or load step has no filament at the toolhead', () => {
    const at = (step: string, detected: boolean) =>
      noBox(detected, { status: { multi_color_controller: { task: { current_queue: [step, 'EXT_WIPE'], current_step: step, is_paused: true } } } })
    expect(at('EXT_BITE', false).waitingForFilament).toBe(true)
    expect(at('EXT_LOAD', false).waitingForFilament).toBe(true)
    expect(at('EXT_BITE', true).waitingForFilament).toBe(false)
    expect(at('EXT_WIPE', false).waitingForFilament).toBe(false)
  })
})

describe('boxHeaterMax', () => {
  // Each slot's Box limit as firmware 01.01.07.01 reports it, by slot number; null for a filament with none.
  const limits = (bySlot: Record<number, number | null>, external?: number): Status => ({
    box_extras: {
      boxes: [0, 1].map((b) => ({ filament_info: [0, 1, 2, 3].filter((i) => b * 4 + i in bySlot).map((i) => ({ index: i, box_max_temp: bySlot[b * 4 + i] })) })),
    },
    ...(external != null ? { multi_color_controller: { extra: { filament_info: { box_max_temp: external } } } } : {}),
  })

  it('is the lowest Box limit among the filaments loaded in that Box', () => {
    const b = box({ status: { ...limits({ 0: 55, 1: 45, 4: 60 }), ...inlets(0, 1, 4) } })
    expect(boxHeaterMax(b, 1, 65)).toBe(45)
    expect(boxHeaterMax(b, 2, 65)).toBe(60)
  })

  it('ignores an empty slot’s remembered filament, the other Box, and the external spool', () => {
    const b = box({ status: { ...limits({ 0: 55, 1: 40, 4: 35 }, 30), ...inlets(0, 4) } })
    expect(boxHeaterMax(b, 1, 65)).toBe(55)
  })

  it('forbids heating a Box that holds a filament with a limit of 0', () => {
    const b = box({ status: { ...limits({ 0: 55, 1: 0 }), ...inlets(0, 1) } })
    expect(boxHeaterMax(b, 1, 65)).toBe(0)
  })

  it('never goes above the heater’s configured maximum', () => {
    const b = box({ status: { ...limits({ 0: 60 }), ...inlets(0) } })
    expect(boxHeaterMax(b, 1, 50)).toBe(50)
  })

  it('falls back to the heater’s configured maximum, or 65 °C without one, when no loaded filament has a limit', () => {
    const b = box({ status: { ...limits({ 0: null }), ...inlets(0) } })
    expect(boxHeaterMax(b, 1, 70)).toBe(70)
    expect(boxHeaterMax(b, 1, undefined)).toBe(65)
    expect(boxHeaterMax(box(), 2, undefined)).toBe(65)
  })
})

describe('timed Box heat', () => {
  const heat = (target: number, endTimes?: unknown[], commands = ['BOX_START_DRYING', 'BOX_STOP_DRYING'], objects = ['vo_box_heat']) =>
    box({ commands, objects, status: { 'heater_generic heater_box1': { temperature: 40, target }, 'heater_generic heater_box2': { temperature: 30, target: 0 }, ...(endTimes ? { vo_box_heat: { end_times: endTimes } } : {}) } })

  it('reads each Box’s end from vo_box_heat, Box 1 first, and none where it reports none', () => {
    const b = heat(50, [1_000_000.5, null])
    expect(b.climates.map((c) => c.endsAt)).toEqual([1_000_000.5, null])
    expect(heat(50, [1_000_000]).climates[1].endsAt).toBeNull()
    expect(heat(50).climates.map((c) => c.endsAt)).toEqual([null, null])
  })

  it('offers a time only with Valve Oil’s timed heat and QIDI’s drying command', () => {
    expect(heat(0).canTimeHeat).toBe(true)
    expect(heat(0, undefined, ['BOX_START_DRYING'], []).canTimeHeat).toBe(false)
    expect(heat(0, undefined, [], ['vo_box_heat']).canTimeHeat).toBe(false)
  })

  it('counts down to the whole minute from the printer’s end', () => {
    const [c] = heat(50, [1_000_000 + 8 * 3600]).climates
    expect(heatLeft(c, 1_000_000)).toBe(8 * 3600)
    expect(heatLeft(c, 1_000_001)).toBe(8 * 3600)
    expect(heatLeft(c, 1_000_061)).toBe(8 * 3600 - 60)
    expect(heatLeft(c, 1_000_000 + 8 * 3600 - 1)).toBe(60)
  })

  it('shows no time past the end, and none without a timer or a target', () => {
    expect(heatLeft(heat(50, [1_000_000]).climates[0], 1_000_100)).toBe(0)
    expect(heatLeft(heat(50).climates[0], 1_000_000)).toBeNull()
    expect(heatLeft(heat(0, [1_000_500]).climates[0], 1_000_000)).toBeNull()
    expect(heatLeft(undefined, 1_000_000)).toBeNull()
  })

  it('reads the slot turning its spool', () => {
    expect(box({ status: { vo_box_spool_roll: { rolling: '1D' } } }).spoolRoll).toEqual({ rolling: '1D' })
    expect(box({ status: { vo_box_spool_roll: { rolling: null } } }).spoolRoll).toEqual({ rolling: null })
    expect(box().spoolRoll).toBeNull()
  })
})

describe('Use QIDI Box on the Box card', () => {
  it('is shown with a Box attached and switched while the printer is idle', () => {
    expect(boxSwitch(box(), true)).toEqual({ shown: true, locked: false })
    expect(boxSwitch(box({ variables: { box_count: 0 } }), true).shown).toBe(false)
  })

  it('shows the setting but is fixed while a print runs or is paused, or Klipper is not ready', () => {
    for (const state of ['printing', 'paused']) expect(boxSwitch(box({ status: { print_stats: { state } } }), true)).toEqual({ shown: true, locked: true })
    for (const state of ['complete', 'cancelled', 'error']) expect(boxSwitch(box({ status: { print_stats: { state } } }), true).locked).toBe(false)
    expect(boxSwitch(box({ klippy: 'startup' }), false).locked).toBe(true)
  })

  it('saves enable_box for every later print', () => {
    expect(boxCommands.setting('enable_box', false, box())).toBe('SAVE_VARIABLE VARIABLE=enable_box VALUE=0')
    expect(boxCommands.setting('enable_box', true, box())).toBe('SAVE_VARIABLE VARIABLE=enable_box VALUE=1')
  })
})
