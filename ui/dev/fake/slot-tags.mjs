// vo_box_rfid's `slot_tags`: the format of the NFC tag each slot's spool was read from, which the Box card marks with a
// gold chip. 1A starts read from a QIDI tag and 2A from Elegoo data, as the readers' made-up tags hold.
// `VO_BOX_SLOT_TAG SLOT=<n> [FORMAT=<format>]` from the console marks a slot read from a tag in that format (qidi unless
// given), and `FORMAT=none` unmarks it, as a read that accepts no tag does.
const OBJECT = 'vo_box_rfid'

export function install(fake) {
  const { state, set, rpcError } = fake

  fake.status((st) => {
    st[OBJECT] = { ...st[OBJECT], slot_tags: { slot0: 'qidi', slot4: 'elegoo' } }
  })

  fake.commands({ VO_BOX_SLOT_TAG: "Fake Moonraker: mark a QIDI Box slot read from its spool's NFC tag" })

  fake.gcode((C, p) => {
    if (C !== 'VO_BOX_SLOT_TAG') return false
    const slot = Number(p.SLOT)
    if (!Number.isInteger(slot) || slot < 0 || slot > 15) throw rpcError('SLOT must be from 0 to 15.')
    const tags = { ...state.status[OBJECT]?.slot_tags }
    const format = String(p.FORMAT ?? 'qidi').toLowerCase()
    if (format === 'none') delete tags[`slot${slot}`]
    else tags[`slot${slot}`] = format
    set(OBJECT, { slot_tags: Object.fromEntries(Object.entries(tags).sort(([a], [b]) => Number(a.slice(4)) - Number(b.slice(4)))) })
    return true
  })
}
