import { Loader2, Play } from 'lucide-react'
import { useBox } from '../../state/box'
import type { PauseReason as Reason } from '../../state/pause-reason'
import { t } from '../../i18n'

/**
 * On a print that paused without the operator asking: why, what to do, and the print card's Resume. A failed Box step
 * names the step and shows the Box's last error.
 */
export function PauseReason({ pause, resuming, onResume }: { pause: Reason; resuming: boolean; onResume: () => void }) {
  const box = useBox()
  const step = box.taskText ?? (pause.step ? t('home.pause_reason.box_step.raw', { step: pause.step }) : t('box.step.unknown_failed'))
  const [title, body] = {
    external_runout: [t('home.pause_reason.external_runout.title'), t('home.pause_reason.external_runout.body')],
    reload_failed: [t('home.pause_reason.reload_failed.title'), t('home.pause_reason.reload_failed.body')],
    box_step: [t('home.pause_reason.box_step.title'), t('home.pause_reason.box_step.body', { step })],
    step_loss: [t('home.pause_reason.step_loss.title'), t('home.pause_reason.step_loss.body')],
    paused_by_print: [t('home.pause_reason.paused_by_print.title'), t('home.pause_reason.paused_by_print.body')],
  }[pause.reason]
  const error = pause.reason === 'box_step' ? box.problems[0] : undefined

  return (
    <div className="tone-warn grid gap-2 rounded-lg px-3 py-2 text-ink">
      <div>
        <div className="font-semibold">{title}</div>
        <div className="text-[12.5px] text-ink-2">{body}</div>
      </div>
      {error && <div className="tone-bad rounded-md px-2.5 py-1.5 text-[12.5px]">{error}</div>}
      <button className="btn btn-primary h-auto min-h-9 py-1.5" disabled={resuming} onClick={onResume}>
        {resuming ? <Loader2 size={14} className="spin flex-none" /> : <Play size={14} className="flex-none" />} {t('home.job.resume')}
      </button>
    </div>
  )
}
