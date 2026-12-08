import { Loader2, Play, X } from 'lucide-react'
import { t } from '../../i18n'

/**
 * On a print start paused because the toolhead holds the external spool's filament with the Box hub empty and the file
 * uses several filaments: print every filament from the external spool (RESUME, as from any client), or cancel the
 * print with the print card's confirmed cancel.
 */
export function StartSpoolChoice({ resuming, onResume, onCancel }: { resuming: boolean; onResume: () => void; onCancel: () => void }) {
  return (
    <div className="tone-warn grid gap-2 rounded-lg px-3 py-2 text-ink">
      <div>
        <div className="font-semibold">{t('home.spool_choice.title')}</div>
        <div className="text-[12.5px] text-ink-2">{t('home.spool_choice.body')}</div>
      </div>
      <div className="grid gap-1.5 @min-[400px]:grid-cols-2">
        <button className="btn btn-primary h-auto min-h-9 py-1.5" disabled={resuming} onClick={onResume}>
          {resuming ? <Loader2 size={14} className="spin flex-none" /> : <Play size={14} className="flex-none" />} {t('home.spool_choice.external')}
        </button>
        <button className="btn h-auto min-h-9 py-1.5" disabled={resuming} onClick={onCancel}>
          <X size={14} className="flex-none" /> {t('home.spool_choice.cancel')}
        </button>
      </div>
    </div>
  )
}
