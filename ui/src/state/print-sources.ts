// Where each filament of a file prints from, chosen in the print dialog for the print it starts: a Box slot, or the
// external spool for every filament, since one spool feeds the whole print. Nothing here touches Moonraker, so tests
// import it directly.
//
// The external spool is saved as each tool's slot16 (value_t<n>). Valve Oil's print start then turns the Box off for
// that print and back on at its end, so the choice lasts one print. The dialog never saves enable_box, the printer-wide
// Use QIDI Box, which is switched on the Box card.
import { QIDI_BOX_EXTERNAL_SLOT, matchQidiBoxSlots, type QidiBoxFileTools, type QidiBoxSlot, type QidiBoxTool } from '../qidi/qidi-box'
import { boxCommands } from './box-model'

/** Each tool's chosen source: a Box slot index, QIDI_BOX_EXTERNAL_SLOT, or null for none yet. */
export type PrintSources = Record<number, number | null>

/** Whether the external spool is the print's source. */
export const externalChosen = (tools: QidiBoxTool[], sources: PrintSources) => tools.some((t) => sources[t.tool] === QIDI_BOX_EXTERNAL_SLOT)

/**
 * The sources after choosing `slot` for `tool`. The external spool is chosen for every filament at once, and choosing
 * it again goes back to the slots the dialog matched. A Box slot chosen while the external spool is the source takes
 * every filament off it, and the others are matched again as the dialog matched them, leaving that slot to `tool`.
 * Otherwise a Box slot is chosen for that filament alone, and choosing it again clears it.
 */
export function chooseSource(tools: QidiBoxTool[], slots: QidiBoxSlot[], sources: PrintSources, tool: number, slot: number): PrintSources {
  const external = externalChosen(tools, sources)
  if (slot === QIDI_BOX_EXTERNAL_SLOT) {
    return external ? matchQidiBoxSlots(tools, slots) : Object.fromEntries(tools.map((t) => [t.tool, QIDI_BOX_EXTERNAL_SLOT]))
  }
  if (external) {
    const others = tools.filter((t) => t.tool !== tool)
    return { ...matchQidiBoxSlots(others, slots.filter((s) => s.index !== slot)), [tool]: slot }
  }
  return { ...sources, [tool]: sources[tool] === slot ? null : slot }
}

/** What the print dialog knows about the Box when Start is pressed. */
export type PrintSourceContext = {
  /** A Box is attached. */
  hasBox: boolean
  /** Use QIDI Box (enable_box) is on. */
  enabled: boolean
  fileTools: QidiBoxFileTools | null
  sources: PrintSources
}

/**
 * Whether Start can be pressed. With the Box on, a file that names its filaments needs a source for each, and one
 * that doesn't needs at least one. The external spool counts as a source.
 */
export function sourcesOk({ hasBox, enabled, fileTools, sources }: PrintSourceContext) {
  if (!hasBox || !enabled || !fileTools) return true
  const missing = fileTools.tools.filter((t) => sources[t.tool] == null)
  return fileTools.named ? missing.length === 0 : missing.length < fileTools.tools.length
}

/**
 * The tool mappings Start saves before the print starts. With the Box off or no Box, none: the print uses the external
 * spool already. With the external spool chosen, every tool in the file maps to it. Otherwise each tool with a slot
 * maps to it, and a tool without one keeps its last mapping.
 */
export function sourceCommands(context: PrintSourceContext): string[] {
  return sourceSlots(context).map(([tool, slot]) => boxCommands.mapTool(tool, slot))
}

/** The [tool, slot] pairs sourceCommands saves, which a scheduled print saves at its start time instead. */
export function sourceSlots({ hasBox, enabled, fileTools, sources }: PrintSourceContext): [number, number][] {
  if (!hasBox || !enabled || !fileTools) return []
  const { tools } = fileTools
  if (externalChosen(tools, sources)) return tools.map((t) => [t.tool, QIDI_BOX_EXTERNAL_SLOT])
  return tools.filter((t) => sources[t.tool] != null).map((t) => [t.tool, sources[t.tool]!])
}
