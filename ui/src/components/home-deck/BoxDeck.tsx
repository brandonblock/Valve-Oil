// The Box card for Home, and the only place the Box is run from: Use QIDI Box, every slot, each Box's air and heater,
// the filament path in one row, the selected slot's details and actions, tool mapping, Box settings, warnings, and a
// link to the filament library.
import { useEffect, useState } from 'react'
import { Box as BoxIcon, CircleAlert, Disc3, Pencil, Settings2 } from 'lucide-react'
import { BoxUnits } from '../box/BoxUnits'
import { BoxSettingsDialog } from '../box/BoxSettingsDialog'
import { HeaterDialog } from '../box/HeaterDialog'
import { SlotPanel } from '../box/SlotPanel'
import { ToolMapDialog } from '../box/ToolMapDialog'
import { FilamentRail } from '../box/FilamentRail'
import { Operation } from '../box/Operation'
import { Toggle } from '../ui'
import { attempt } from '../toast'
import { boxCommands, slotByIndex, useBox, boxSwitch, QIDI_BOX_EXTERNAL_SLOT, type BoxState } from '../../state/box'
import { runGcode, usePrinter } from '../../state/printer'
import { href } from '../../lib/router'
import { t } from '../../i18n'
import { PhoneFoldTitle, usePhoneFold } from './fold'

export function BoxDeck() {
  const box = useBox()
  const [selected, setSelected] = useState<number | null>(null)
  const [mapOpen, setMapOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [heater, setHeater] = useState<number | null>(null)
  useEffect(() => {
    if (box.strandedSlot != null) setSelected(box.strandedSlot)
  }, [box.strandedSlot])
  const fallback = box.loadedSlot ?? box.slots.find((s) => s.present && s.index !== QIDI_BOX_EXTERNAL_SLOT)?.index ?? box.slots[0]?.index ?? null
  const current = slotByIndex(box, selected) ? selected : fallback
  const slot = slotByIndex(box, current)
  const onTool = (_tool: number, s: number) => (box.mappingLocked ? setSelected(s) : setMapOpen(true))
  const fold = usePhoneFold('box')
  return (
    <section className={`card ${fold.open ? '' : 'folded'}`}>
      <h3 className="card-title">
        <PhoneFoldTitle fold={fold}>
          <BoxIcon size={14} />
          QIDI Box
        </PhoneFoldTitle>
        {fold.open && (
          <span className="aside flex items-center gap-0.5">
            <UseBoxSwitch box={box} />
            <button className="iconbtn h-7 w-7" disabled={box.mappingLocked} onClick={() => setMapOpen(true)} title={box.mappingLocked ? t('home.box.tools_locked') : t('box.screen.tool_mapping')} aria-label={t('box.screen.tool_mapping')}>
              <Pencil size={14} />
            </button>
            <button className="iconbtn h-7 w-7" onClick={() => setSettingsOpen(true)} title={t('box.screen.settings')} aria-label={t('box.screen.settings')}>
              <Settings2 size={15} />
            </button>
            <a href={href('filaments')} className="iconbtn h-7 w-7" title={t('home.box.filament_library')} aria-label={t('home.box.filament_library')}>
              <Disc3 size={15} />
            </a>
          </span>
        )}
      </h3>
      {/* Where the filament is first, then the chosen slot's spool, then every slot to choose from. */}
      {fold.open && (
        <>
          <div className="grid gap-3">
            {box.task && <Operation box={box} />}
            <FilamentRail box={box} onSelect={setSelected} />
            {!box.flowPaused &&
              box.warnings.map((w) => (
                <div key={w} className="tone-warn flex items-center gap-2 rounded-lg px-3 py-2">
                  <CircleAlert size={15} /> <span className="text-ink">{w}</span>
                </div>
              ))}
          </div>
          {slot && (
            <div className="deck-sec">
              <SlotPanel box={box} slot={slot} />
            </div>
          )}
          <div className="deck-sec">
            <BoxUnits box={box} selected={current} onSelect={setSelected} onTool={onTool} onHeater={setHeater} />
          </div>
        </>
      )}
      <ToolMapDialog box={box} open={mapOpen} onClose={() => setMapOpen(false)} />
      <BoxSettingsDialog box={box} open={settingsOpen} onClose={() => setSettingsOpen(false)} />
      {heater != null && <HeaterDialog box={box} boxNumber={heater} onClose={() => setHeater(null)} />}
    </section>
  )
}

/**
 * Use QIDI Box (enable_box), for every later print whichever client starts it. Shown with a Box attached, and fixed
 * while Klipper isn't ready or a print is running or paused, showing what the print uses.
 */
function UseBoxSwitch({ box }: { box: BoxState }) {
  const ready = usePrinter((s) => s.klippy === 'ready')
  const { shown, locked } = boxSwitch(box, ready)
  if (!shown) return null
  const label = t('box.settings.enable_box')
  return (
    <label className="mr-1.5 flex items-center gap-2 text-[12.5px] font-semibold text-ink-2" title={locked && ready ? t('home.box.use_box_locked') : undefined}>
      {label}
      <Toggle checked={box.enabled} label={label} disabled={locked} onChange={(v) => attempt(() => runGcode(boxCommands.setting('enable_box', v, box)))} />
    </label>
  )
}
