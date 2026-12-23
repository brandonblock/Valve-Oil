import { useBox } from '../../state/box'
import { useKlippyReady } from '../../state/printer'
import type { PauseReason as Reason } from '../../state/pause-reason'
import { t, type MessageKey } from '../../i18n'
import { PlayIcon, PrintAlert } from './PrintAlert'

/**
 * On a print that paused without the operator asking: why, what to do, and the print card's Resume. A failed Box step
 * names the step and shows the Box's last error. The printer refuses a resume while the external spool's load waits for
 * filament, so there's no Resume then.
 */
export function PauseReason({ pause, resuming, onResume }: { pause: Reason; resuming: boolean; onResume: () => void }) {
  const box = useBox()
  const ready = useKlippyReady()
  const step = box.taskText ?? (pause.step ? t('home.pause_reason.box_step.raw', { step: pause.step }) : t('box.step.unknown_failed'))
  return (
    <PrintAlert
      title={t(`home.pause_reason.${pause.reason}.title` as MessageKey)}
      body={t(`home.pause_reason.${pause.reason}.body` as MessageKey, { step })}
      error={pause.reason === 'box_step' ? box.problems[0] : undefined}
    >
      {!box.waitingForFilament && (
        <button className="btn btn-primary h-auto min-h-9 py-1.5" disabled={resuming || !ready} onClick={onResume}>
          <PlayIcon busy={resuming} /> {t('home.job.resume')}
        </button>
      )}
    </PrintAlert>
  )
}
