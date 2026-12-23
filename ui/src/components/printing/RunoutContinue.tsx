import { useState } from 'react'
import { slotByIndex, useBox } from '../../state/box'
import { resumeSlot, retryOffered, type RunoutStatus } from '../../state/runout'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel } from '../../qidi/qidi-box'
import { t } from '../../i18n'
import { PlayIcon, PrintAlert } from './PrintAlert'
import { send } from '../control/common'
import { useKlippyReady } from '../../state/printer'

/**
 * On a print paused because a Box slot or the external spool ran out: what ran out and the sources the printer offers,
 * each continuing the print from that source with VO_RUNOUT_CONTINUE. The printer picks them by the material family
 * that ran out, with the one the runout setting would pick first, and offers the external spool after a Box slot runout. A
 * new spool in the slot that ran out shows up as a choice too. After the Box couldn't feed a slot (a tangled spool) the
 * external spool isn't offered, and continuing unloads that slot first. The print's Resume carries on from the tool's
 * slot: what ran out, or the slot a Box load during the pause moved the tool to. A tool the file uses that has no slot
 * on the printer gets one here, at print start or when the print gets to it.
 */
export function RunoutContinue({ runout, resuming }: { runout: RunoutStatus; resuming: boolean }) {
  const box = useBox()
  // From the click until Klipper reports the continue, so a second click doesn't wait on the next status.
  const [sent, setSent] = useState<number | null>(null)
  const loading = runout.continuing ?? sent
  const busy = loading != null || resuming
  const ready = useKlippyReady()
  const external = runout.source === 'external'
  const tangled = runout.cause === 'tangled'
  const noSlot = runout.cause === 'no_slot'
  const family = runout.family
  const label = (index: number) => slotByIndex(box, index)?.label ?? qidiBoxSlotLabel(index)
  const slot = label(runout.slot)
  const go = async (index: number) => {
    if (busy) return
    setSent(index)
    try {
      await send(`VO_RUNOUT_CONTINUE SLOT=${index}`)
    } finally {
      setSent(null)
    }
  }
  const choice = (index: number) => {
    const s = slotByIndex(box, index)
    const suggestion = index === runout.suggested
    return (
      <button
        key={index}
        className={`btn h-auto min-h-9 min-w-0 justify-start gap-2 py-1.5 text-left whitespace-normal ${suggestion ? 'btn-primary' : ''} ${index === QIDI_BOX_EXTERNAL_SLOT ? '@min-[400px]:col-span-2' : ''}`}
        disabled={busy || !ready}
        onClick={() => go(index)}
      >
        <PlayIcon busy={loading === index} />
        {index === QIDI_BOX_EXTERNAL_SLOT ? (
          <span className="min-w-0">
            <span className="font-semibold">{t('home.runout.external')}</span>
            <span className="block text-[11.5px] font-medium opacity-80">{t('home.runout.external_sub')}</span>
          </span>
        ) : (
          <>
            {s?.color ? <span className="swatch flex-none" style={{ background: s.color }} /> : null}
            <span className="min-w-0">
              <span className="font-semibold">{label(index)}</span>
              <span className="opacity-80"> · {index === runout.slot ? t('home.runout.refilled') : (s?.name ?? s?.type ?? t('home.runout.unknown_filament'))}</span>
              {suggestion && <span className="block text-[11.5px] font-medium opacity-80">{t('home.runout.suggested')}</span>}
            </span>
          </>
        )}
      </button>
    )
  }
  const from = resumeSlot(runout, box.toolMap)
  const moved = from !== runout.slot
  const resume = !retryOffered(runout, box)
    ? ''
    : moved
      ? t('home.runout.resume_from', { slot: label(from) })
      : external
        ? ''
        : tangled
          ? t('home.runout.retry_tangled', { slot })
          : t('home.runout.retry', { slot })
  const why = noSlot
    ? family
      ? t('home.runout.hint_no_slot', { family, tool: runout.tool })
      : t('home.runout.hint_no_slot_any')
    : tangled
    ? family
      ? t('home.runout.hint_tangled', { family })
      : t('home.runout.hint_any', { slot })
    : family
      ? t('home.runout.hint', { slot, family })
      : t('home.runout.hint_any', { slot })
  const hint =
    loading === QIDI_BOX_EXTERNAL_SLOT
      ? t('home.runout.continuing_external')
      : loading != null
        ? t('home.runout.continuing', { slot: label(loading) })
        : `${external ? (family ? t('home.runout.hint_external', { family }) : t('home.runout.hint_external_any')) : why}${resume ? ` ${resume}` : ''}`
  const none = external
    ? family
      ? t('home.runout.none_external', { family })
      : t('home.runout.none_external_any')
    : family
      ? t('home.runout.none_family', { family })
      : t('home.runout.none_loaded')

  const title = noSlot
    ? t('home.runout.title_no_slot', { tool: runout.tool })
    : external
      ? t('home.runout.title_external')
      : tangled
        ? t('home.runout.title_tangled', { slot })
        : t('home.runout.title', { slot })

  return (
    <PrintAlert
      title={title}
      body={
        noSlot && runout.color ? (
          <>
            <span className="swatch mr-1.5 inline-block align-[-1px]" style={{ background: runout.color }} />
            {hint}
          </>
        ) : (
          hint
        )
      }
      note={external && runout.choices.some((c) => c !== QIDI_BOX_EXTERNAL_SLOT) && t('home.runout.hub_note')}
      error={loading == null && runout.error}
    >
      {runout.choices.length ? (
        <div className="grid gap-1.5 @min-[400px]:grid-cols-2">{runout.choices.map(choice)}</div>
      ) : (
        <div className="text-[12.5px] text-ink-2">{none}</div>
      )}
      {/* After a Box load moved the tool, the tangled slot's filament has already left the toolhead. */}
      {tangled && !moved && runout.choices.length > 0 && <div className="text-[12.5px] text-ink-2">{t('home.runout.tangled_note', { slot })}</div>}
    </PrintAlert>
  )
}
