// What the Box slot filament and spool tag dialogs offer, from Valve Oil's filament library and the Box's slots:
// material families with their types under them, brands Generic first, filaments named by what sets them apart, the named
// palette, Same as, and In use, and the filament a slot given a Spoolman spool holds. The VO screen keeps the same rules
// in `rust/crates/vo-screen/src/data/filaments.rs`.
import { QIDI_BOX_EXTERNAL_SLOT, type QidiBoxSlot, type QidiFilament } from '../../qidi/qidi-box'
import { t, type MessageKey } from '../../i18n'
import { FILAMENT_PALETTE } from './filament-palette'
import { slotByIndex, type BoxState } from '../../state/box-model'
import type { Spool } from '../spoolman/spoolman'

// ---- materials ----

// Families in the order people reach for them. A family QIDI adds later goes after these, A to Z.
const FAMILY_ORDER = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC', 'PET', 'PPS', 'PPA', 'PEBA', 'PVA']

const isSupport = (type: string) => type.endsWith('-S')

/** The family a type belongs to, from the text before its first `-`: PLA-CF is PLA, PAHT-S and PA6-CF are PA. */
export function familyOf(type: string) {
  const base = type.split('-')[0]
  return /^(PA\d+|PAHT|UltraPA)$/.test(base) ? 'PA' : base
}

/** Every family in the database, in FAMILY_ORDER and then A to Z. */
export function familiesOf(database: readonly QidiFilament[]) {
  const all = [...new Set(database.map((f) => familyOf(f.type)).filter(Boolean))]
  const known = FAMILY_ORDER.filter((f) => all.includes(f))
  return [...known, ...all.filter((f) => !known.includes(f)).sort((a, b) => a.localeCompare(b))]
}

/** A family's types: the plain type first, then by how many filaments have it, and supports last. */
export function typesOf(database: readonly QidiFilament[], family: string) {
  const count = new Map<string, number>()
  for (const f of database) if (f.type && familyOf(f.type) === family) count.set(f.type, (count.get(f.type) ?? 0) + 1)
  const rank = (type: string) => (type === family ? 0 : isSupport(type) ? 2 : 1)
  return [...count.keys()].sort((a, b) => rank(a) - rank(b) || count.get(b)! - count.get(a)! || a.localeCompare(b))
}

/**
 * A type's name within its family: PLA-AERO reads PLA Aero and a support type reads Support. When the family has
 * several supports, each keeps the material it supports unless that's the family itself (Support, PAHT Support).
 */
export function typeLabel(type: string, familyTypes: readonly string[]) {
  if (!isSupport(type)) return type.replace(/-AERO$/, ' Aero')
  const prefix = type.slice(0, -2)
  const several = familyTypes.filter(isSupport).length > 1
  return several && prefix !== familyOf(type) ? t('box.picker.support_for', { type: prefix }) : t('box.picker.support')
}

// ---- brands and filaments ----

/** The brands making a type: Generic first, then the rest A to Z whatever their case. */
export function brandsOf(database: readonly QidiFilament[], type: string) {
  const all = [...new Set(database.filter((f) => f.type === type).map((f) => f.vendor))]
  const rest = all.filter((v) => v !== 'Generic').sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }))
  return all.includes('Generic') ? ['Generic', ...rest] : rest
}

/** The library's filament with this ID, or none for an ID it lacks, such as an earlier firmware's numeric one. */
export const libraryFilament = <T extends QidiFilament>(database: readonly T[], id: string | null | undefined): T | undefined => (id ? database.find((f) => f.id === id) : undefined)

/** Every filament a brand makes of a type, in the database's order. */
export const productsOf = (database: readonly QidiFilament[], type: string, vendor: string | null) => database.filter((f) => f.type === type && f.vendor === vendor)

/**
 * The filament for a newly picked type: the current brand's when it makes the type, or else Generic's, then QIDI's,
 * then the first brand's.
 */
export function filamentForType(database: readonly QidiFilament[], type: string, vendor: string | null): QidiFilament | undefined {
  const brands = brandsOf(database, type)
  const brand = [vendor, 'Generic', 'QIDI'].find((v) => v != null && brands.includes(v)) ?? brands[0]
  return productsOf(database, type, brand ?? null)[0]
}

/** A filament named without the brand and the type already chosen: QIDI PLA Matte Basic is Matte Basic, Bambu PLA stays PLA. */
export function productLabel(f: QidiFilament) {
  const drop = (name: string, prefix: string) => (prefix && name.startsWith(`${prefix} `) && name.length > prefix.length + 1 ? name.slice(prefix.length + 1) : name)
  return drop(drop(f.name, f.vendor), f.type)
}

// ---- colors ----

export type PaletteColor = (typeof FILAMENT_PALETTE)[number]

/** The palette color with this hex code, whatever its case. */
export const paletteColor = (hex: string | null | undefined): PaletteColor | undefined => (hex ? FILAMENT_PALETTE.find((c) => c.hex === hex.toUpperCase()) : undefined)

export const sameColor = (a: string | null | undefined, b: string | null | undefined) => a != null && b != null && a.toUpperCase() === b.toUpperCase()

/** A palette color's name. */
export const paletteName = (c: PaletteColor) => t(`box.colors.${c.key}` as MessageKey)

/** A color's name: the palette's name, or Custom and its hex code. */
export function colorLabel(hex: string | null | undefined) {
  if (!hex) return t('box.filament_dialog.no_color')
  const named = paletteColor(hex)
  return named ? paletteName(named) : t('box.picker.custom_hex', { hex: hex.toUpperCase() })
}

/**
 * The colors a spool tag starts on for a slot, as #RRGGBB: its saved color_slot variable (a list on a multicolor spool),
 * or else the slot's color. Empty when neither is a color.
 */
export function savedTagColors(saved: unknown, color: string | null): string[] {
  return (Array.isArray(saved) ? saved : [saved, color])
    .map((c) => String(c ?? '').replace(/^#/, '').toUpperCase())
    .filter((c) => /^[0-9A-F]{6}$/.test(c))
    .map((c) => `#${c}`)
}

// ---- Same as and In use ----

/** A slot holds filament: a Box slot with filament at its inlet, or the external spool with a saved filament. */
export const holdsFilament = (slot: QidiBoxSlot) => (slot.index === QIDI_BOX_EXTERNAL_SLOT ? slot.filamentId != null : slot.present && slot.filamentId != null)

/** The slots Same as offers: every other slot holding filament, in slot order. */
export const sameAsSlots = (slots: readonly QidiBoxSlot[], edited: number) => slots.filter((s) => s.index !== edited && holdsFilament(s)).sort((a, b) => a.index - b.index)

export type InUseColor = { hex: string; slots: string[] }

/** The colors in the slots holding filament and in the edited slot, each once with the slots holding it, in slot order. */
export function inUseColors(slots: readonly QidiBoxSlot[], edited: number): InUseColor[] {
  const out = new Map<string, InUseColor>()
  for (const s of [...slots].sort((a, b) => a.index - b.index)) {
    if (!s.color || (s.index !== edited && !holdsFilament(s))) continue
    const hex = s.color.toUpperCase()
    const group = out.get(hex) ?? { hex, slots: [] }
    group.slots.push(s.label)
    out.set(hex, group)
  }
  return [...out.values()]
}

// ---- saving ----

export type SlotChoice = { filament: string | null; color: string | null }

/** The SAVE_VARIABLE lines that save a slot's choice, only for what changed: its QF filament ID and a one-element RGB list. */
export function slotSaveLines(index: number, choice: SlotChoice, saved: SlotChoice) {
  const { filament, color } = choice
  const lines: string[] = []
  if (filament == null) return lines
  if (filament !== saved.filament) lines.push(`SAVE_VARIABLE VARIABLE=filament_slot${index} VALUE='"${filament}"'`)
  if (color != null && !sameColor(color, saved.color)) lines.push(`SAVE_VARIABLE VARIABLE=color_slot${index} VALUE="['${color.slice(1).toUpperCase()}']"`)
  return lines
}

// ---- a Spoolman spool's filament ----

const sameText = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

/**
 * What a slot given a Spoolman spool holds, from the filaments `database` offers: a filament of the spool's material,
 * and the spool's color. The filament is the one the spool's vendor and name make, else the slot's own when it's that
 * material from that vendor, else the vendor's first of that material, else the material's as a type choice lands on
 * it. Null when the spool has no material or none in the database is it, so the slot keeps what it has. Names compare
 * whatever their case. The VO screen's `spool_filament` does the same.
 */
export function spoolFilament(database: readonly QidiFilament[], slot: Pick<QidiBoxSlot, 'filamentId'>, spool: Spool): SlotChoice | null {
  const f = spool.filament
  const material = f.material?.trim()
  const vendor = f.vendor?.name?.trim() || null
  const name = f.name?.trim() || null
  if (!material) return null
  const ofMaterial = database.filter((d) => sameText(d.type, material))
  if (!ofMaterial.length) return null
  const byVendor = (d: QidiFilament) => vendor != null && sameText(d.vendor, vendor)
  const shortName = (d: QidiFilament) => (d.vendor && d.name.startsWith(`${d.vendor} `) ? d.name.slice(d.vendor.length + 1) : d.name)
  const named = name != null ? ofMaterial.find((d) => byVendor(d) && [d.name, shortName(d), productLabel(d)].some((n) => sameText(n, name))) : undefined
  const own = ofMaterial.find((d) => (vendor == null || byVendor(d)) && d.id === slot.filamentId)
  const filament = named ?? own ?? ofMaterial.find(byVendor) ?? filamentForType(database, ofMaterial[0].type, null)
  if (!filament) return null
  const color = f.colors?.[0]
  return { filament: filament.id, color: color && /^#[0-9a-f]{6}/i.test(color) ? color.slice(0, 7).toUpperCase() : null }
}

/**
 * The lines that set slot `index`'s filament from `spool`, as its Save would, or none when the slot can't be edited now,
 * the library has none of the spool's material, or nothing changes.
 */
export function spoolSlotLines(box: BoxState, database: readonly QidiFilament[], index: number | null, spool: Spool | null): string[] {
  const slot = slotByIndex(box, index)
  if (!slot || !spool || !box.canEditFilament || (box.busy && !box.spareSlots.includes(slot.index))) return []
  const choice = spoolFilament(database, slot, spool)
  return choice ? slotSaveLines(slot.index, choice, { filament: slot.filamentId, color: slot.color }) : []
}
