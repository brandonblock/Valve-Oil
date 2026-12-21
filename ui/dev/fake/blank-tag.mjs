// vo_box_rfid's blank spool tag questions (`blank_tags`). `--blank-tag` starts with QIDI's read of 2C having found only
// a blank tag, and `VO_BOX_BLANK_TAG_FOUND SLOT=<n> [TAG=<name>]` from the console has a read of any slot find one.
// VO_BOX_RFID_BLANK_TAG answers as box_rfid.py does: FILAMENT= and COLORS= set the slot at once and leave the answer
// listed until the tag would be written, after QIDI's slot read of about 3 seconds here, and IGNORE=1 drops the question.
const OBJECT = 'vo_box_rfid'
const label = (slot) => `${Math.floor(slot / 4) + 1}${'ABCD'[slot % 4]}`

export function install(fake) {
  const { state, set, pushConsole, rpcError } = fake
  const blankTags = () => state.status[OBJECT]?.blank_tags ?? []
  const publish = (tags) => set(OBJECT, { blank_tags: [...tags].sort((a, b) => a.slot - b.slot) })
  const others = (slot) => blankTags().filter((e) => e.slot !== slot)

  fake.status((st) => {
    st[OBJECT] = { ...st[OBJECT], blank_tags: 'blank-tag' in fake.args ? [{ tag: 'c2e4a915', slot: 6, label: '2C' }] : [] }
  })

  fake.commands({
    VO_BOX_RFID_BLANK_TAG: 'Set a QIDI Box slot whose spool has a blank tag, and write the tag as it next comes past',
    VO_BOX_BLANK_TAG_FOUND: "Fake Moonraker: QIDI's read of a slot found only a blank spool tag",
  })

  fake.gcode(async (C, p) => {
    if (C === 'VO_BOX_BLANK_TAG_FOUND') {
      const slot = Number(p.SLOT ?? 6)
      publish([...others(slot), { tag: (p.TAG ?? `blank${slot}`).toLowerCase(), slot, label: label(slot) }])
      return true
    }
    if (C !== 'VO_BOX_RFID_BLANK_TAG') return false
    const slot = Number(p.SLOT)
    const entry = blankTags().find((e) => e.slot === slot)
    if (!entry) throw rpcError(`Slot ${label(slot)} has no blank spool tag waiting for its filament.`)
    if (p.IGNORE === '1') {
      publish(others(slot))
      pushConsole(`// Slot ${label(slot)}'s blank spool tag won't be asked about again. VO_BOX_RFID_WRITE SLOT=${slot} FILAMENT=<ID> writes it.`)
      return true
    }
    const name = Object.keys(fake.filaments).find((k) => fake.filaments[k].filament_id === p.FILAMENT)
    if (!name) throw rpcError(`${p.FILAMENT} isn't in this printer's filament database.`)
    const colors = String(p.COLORS ?? 'FFFFFF').toUpperCase().split(',')
    set('save_variables', { variables: { ...state.status.save_variables.variables, [`filament_slot${slot}`]: p.FILAMENT, [`color_slot${slot}`]: colors } })
    publish([...others(slot), { ...entry, filament: p.FILAMENT, colors, name }])
    pushConsole(`// Slot ${label(slot)} is set to ${name}. Its spool tag is written the next time it comes past the reader, in a read of the slot QIDI starts now.`)
    // QIDI's read of the slot, in which the tag comes past and is written.
    await fake.sleep(3000)
    if (blankTags().find((e) => e.slot === slot)?.tag === entry.tag) publish(others(slot))
    return true
  })
}
