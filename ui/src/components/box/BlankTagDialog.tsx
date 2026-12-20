// Asks which filament a QIDI Box spool with a blank tag holds (vo_box_rfid's blank_tags). The answer
// (VO_BOX_RFID_BLANK_TAG) sets the slot at once, and Klipper writes the tag the next time it comes past the reader.
// Not now puts the question off for this browser session, and Don't ask for this spool has Klipper never ask about that
// tag again. Klipper drops the question once it's answered, which closes this.
import { useState } from 'react'
import { Dialog, Spinner } from '../ui'
import { Spool } from '../Spool'
import { blankTagKey, blankTagNotNow, boxCommands, slotByIndex, useBox, type BlankTagQuestion } from '../../state/box'
import { usePrinter } from '../../state/printer'
import { useNozzleFilaments } from '../../state/filament-library'
import { FilamentPicker } from './FilamentPicker'
import { TagColors } from './TagColors'
import { colorLabel, inUseColors, libraryFilament, savedTagColors } from './filament-choices'
import { send } from '../control/common'
import { t } from '../../i18n'
import { record } from '../../lib/json'

export function BlankTagDialog({ question }: { question: BlankTagQuestion }) {
  const box = useBox()
  // Answers offer only what this printer's nozzle can print.
  const database = useNozzleFilaments()
  const savedColor = usePrinter((s) => record(s.status.save_variables?.variables)[`color_slot${question.slot}`])
  const slot = slotByIndex(box, question.slot)

  // Until one is picked, the slot's own filament and colors. The library may arrive after the question does.
  const [pickedId, setId] = useState<string | null>(null)
  const [pickedColors, setColors] = useState<string[] | null>(null)
  const id = pickedId ?? libraryFilament(database, slot?.filamentId)?.id ?? null
  const filament = database.find((f) => f.id === id)
  const saved = savedTagColors(savedColor, slot?.color ?? null)
  const colors = pickedColors ?? (saved.length ? saved.slice(0, 4) : ['#FFFFFF'])

  const [running, setRunning] = useState<'set' | 'ignore' | null>(null)
  const run = async (action: 'set' | 'ignore', gcode: string) => {
    setRunning(action)
    await send(gcode)
    setRunning(null)
  }
  const notNow = () => blankTagNotNow(blankTagKey(question))
  const busy = running != null

  return (
    <Dialog
      open
      onClose={notNow}
      title={t('box.blank_tag.title', { slot: question.label })}
      footer={
        <>
          <button className="btn mr-auto" disabled={busy} onClick={() => run('ignore', boxCommands.ignoreBlankTag(question.slot))}>
            {running === 'ignore' && <Spinner size={14} />}
            {t('box.blank_tag.ignore')}
          </button>
          <button className="btn" onClick={notNow}>
            {t('box.blank_tag.not_now')}
          </button>
          <button className="btn btn-primary" disabled={busy || !filament} onClick={() => filament && run('set', boxCommands.blankTag(question.slot, filament.id, colors))}>
            {running === 'set' && <Spinner size={14} />}
            {t('box.blank_tag.set')}
          </button>
        </>
      }
    >
      <div className="grid gap-3.5">
        <div className="flex items-center gap-3">
          <Spool slot={{ label: question.label, present: true, color: colors[0] ?? null, reading: false }} size={44} />
          <div className="min-w-0">
            <div className="text-[15px] font-semibold">{filament?.name ?? t('box.filament_dialog.choose')}</div>
            <div className="text-ink-3">{colors.map((c) => colorLabel(c)).join(' · ')}</div>
          </div>
        </div>
        <div className="text-ink-2">{t('box.blank_tag.intro')}</div>
        <FilamentPicker database={database} value={id} onChange={setId} disabled={busy} />
        <TagColors colors={colors} onChange={setColors} inUse={inUseColors(box.slots, question.slot)} disabled={busy} />
      </div>
    </Dialog>
  )
}
