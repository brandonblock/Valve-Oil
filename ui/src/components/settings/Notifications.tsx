import { useCallback, useEffect, useState } from 'react'
import { Bell, ChevronRight, ExternalLink, Pencil, Plus, Send, Trash2 } from 'lucide-react'
import { CancelButton, confirm, Dialog, Empty, Field, Loading, Notice, SearchField, Segmented, Spinner } from '../ui'
import { attempt, toast } from '../toast'
import { errorText } from '../../lib/browser'
import { SettingsCard, ToggleRow, WaitingCard } from './common'
import { DEFAULT_EVENTS, findServices, missingFields, NOTIFY_EVENTS, serviceAddress, type Destination, type FieldValues, type NotifyEvent, type NotifyService } from '../../state/notify-model'
import { deleteDestination, readDestinations, readServices, saveDestination, testDestination } from '../../state/notify'
import { t, type MessageKey } from '../../i18n'

const APPRISE_SERVICES = 'https://appriseit.com/services/'

const eventLabel = (event: NotifyEvent) => t(`settings.notifications.event.${event}` as MessageKey)

/** The services that get messages about the printer. */
export function NotificationSettings() {
  const [list, setList] = useState<{ destinations: Destination[]; max: number } | null>(null)
  const [error, setError] = useState('')
  const [editing, setEditing] = useState<Destination | 'new' | null>(null)
  const [testing, setTesting] = useState<number | null>(null)

  const load = useCallback(
    () =>
      readDestinations().then(
        (r) => (setList(r), setError('')),
        (e) => setError(errorText(e)),
      ),
    [],
  )
  useEffect(() => void load(), [load])

  if (!list)
    return (
      <WaitingCard title={t('settings.notifications.title')} icon={<Bell size={14} />} waiting={!error}>
        {error || t('common.loading')}
        {error && (
          <button className="btn btn-sm" onClick={load}>
            {t('common.try_again')}
          </button>
        )}
      </WaitingCard>
    )

  const test = async (d: Destination) => {
    setTesting(d.id)
    const sent = await attempt(() => testDestination(d.id))
    if (sent !== undefined) toast(t('settings.notifications.test_sent', { name: d.name }))
    setTesting(null)
    await load()
  }
  const remove = async (d: Destination) => {
    const ok = await confirm({ title: t('common.remove_named', { name: d.name }), body: t('settings.notifications.remove_confirm', { service: d.service }), confirm: t('common.remove'), danger: true })
    if (ok && (await attempt(() => deleteDestination(d.id))) !== undefined) await load()
  }

  return (
    <SettingsCard
      title={t('settings.notifications.title')}
      icon={<Bell size={14} />}
      aside={
        list.destinations.length < list.max && (
          <button className="btn btn-sm" onClick={() => setEditing('new')}>
            <Plus size={13} /> {t('settings.notifications.add')}
          </button>
        )
      }
    >
      {list.destinations.length === 0 ? (
        <Empty>{t('settings.notifications.empty')}</Empty>
      ) : (
        list.destinations.map((d) => (
          <div key={d.id} className="grid gap-2 py-3 first:pt-0 last:pb-0">
            <div className="flex flex-wrap items-center gap-3">
              <div className="min-w-[160px] flex-1">
                <div className="font-medium [overflow-wrap:anywhere]">{d.name}</div>
                <div className="text-[12.5px] text-ink-3">{[d.service, ...NOTIFY_EVENTS.filter((e) => d.events.includes(e)).map(eventLabel)].join(' · ')}</div>
              </div>
              <div className="ml-auto flex items-center gap-1">
                <button className="btn btn-sm" disabled={testing != null} onClick={() => test(d)}>
                  {testing === d.id ? <Spinner size={13} /> : <Send size={13} />} {t('settings.notifications.test')}
                </button>
                <button className="iconbtn" onClick={() => setEditing(d)} aria-label={t('common.edit_named', { name: d.name })}>
                  <Pencil size={16} />
                </button>
                <button className="iconbtn" onClick={() => remove(d)} aria-label={t('common.remove_named', { name: d.name })}>
                  <Trash2 size={16} />
                </button>
              </div>
            </div>
            {d.last?.error && <Notice tone="warn">{t('settings.notifications.last_failed', { error: d.last.error })}</Notice>}
          </div>
        ))
      )}
      {editing && (
        <DestinationDialog
          destination={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            void load()
          }}
        />
      )}
    </SettingsCard>
  )
}

/** The service a new address is for; `address` is an Apprise address typed whole. */
type Picked = NotifyService | 'address'

function DestinationDialog({ destination, onClose, onSaved }: { destination: Destination | null; onClose: () => void; onSaved: () => void }) {
  const [picking, setPicking] = useState(!destination)
  const [services, setServices] = useState<NotifyService[] | null>(null)
  const [service, setService] = useState<Picked | null>(null)
  const [name, setName] = useState(destination?.name ?? '')
  const [link, setLink] = useState(false)
  const [address, setAddress] = useState('')
  const [values, setValues] = useState<FieldValues>({})
  const [encrypted, setEncrypted] = useState(true)
  const [events, setEvents] = useState<NotifyEvent[]>(destination?.events ?? DEFAULT_EVENTS)
  const [photo, setPhoto] = useState(destination?.photo ?? false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const pick = (s: Picked) => {
    setService(s)
    setPicking(false)
    setAddress('')
    setValues({})
    setEncrypted(true)
    setError('')
    // One field to fill is quicker than a link to copy.
    setLink(s !== 'address' && s.link && !s.formats.some((f) => f.split('{').length === 3))
    if (!destination && s !== 'address') setName(s.name)
  }

  if (picking)
    return (
      <Dialog open onClose={onClose} title={t('settings.notifications.choose')} footer={<CancelButton onClick={service || destination ? () => setPicking(false) : onClose} />}>
        <ServicePicker services={services} onServices={setServices} onPick={pick} />
      </Dialog>
    )

  const whole = service === 'address' || link
  const url = !service ? null : whole ? address.trim() || null : serviceAddress(service as NotifyService, values, encrypted)
  const takesPhoto = service ? service === 'address' || service.photo : destination!.takes_photo
  const missing = service && !whole && !url ? missingFields(service as NotifyService, values) : []
  const hint =
    missing === null
      ? t('settings.notifications.fields_apart')
      : missing.length
        ? t('settings.notifications.fields_missing', { fields: missing.map((f) => f.name).join(', ') })
        : service && !url
          ? t('settings.notifications.address_missing')
          : !name.trim()
            ? t('settings.notifications.name_missing')
            : ''

  const save = async () => {
    setSaving(true)
    setError('')
    try {
      await saveDestination({ id: destination?.id ?? null, name: name.trim(), url, events, photo: photo && takesPhoto })
      onSaved()
    } catch (e) {
      setError(errorText(e))
      setSaving(false)
    }
  }

  return (
    <Dialog
      open
      onClose={onClose}
      title={destination ? t('common.edit_named', { name: destination.name }) : t('settings.notifications.add')}
      footer={
        <>
          {hint && <span className="mr-auto min-w-0 flex-1 text-[12.5px] text-ink-3">{hint}</span>}
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={!!hint || saving} onClick={save}>
            {saving && <Spinner size={13} />}
            {destination ? t('common.save') : t('common.add')}
          </button>
        </>
      }
    >
      <div className="grid gap-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <div className="min-w-0 flex-1">
            <div className="font-semibold">{service === 'address' ? t('settings.notifications.apprise_address') : (service?.name ?? destination!.service)}</div>
            {!service && <div className="code text-[12px] text-ink-3 [overflow-wrap:anywhere]">{destination!.address}</div>}
          </div>
          {service && (
            <a className="inline-flex items-center gap-1 text-accent-ink" href={service === 'address' ? APPRISE_SERVICES : service.guide} target="_blank" rel="noreferrer">
              {t('settings.notifications.guide')} <ExternalLink size={13} />
            </a>
          )}
          <button className="btn btn-sm" onClick={() => setPicking(true)}>
            {t('settings.notifications.change')}
          </button>
        </div>

        {service && service !== 'address' && service.link && (
          <Segmented
            value={link ? 'link' : 'details'}
            onChange={(v) => setLink(v === 'link')}
            label={service.name}
            options={[
              { value: 'link', label: t('settings.notifications.by_link') },
              { value: 'details', label: t('settings.notifications.by_details') },
            ]}
          />
        )}
        {service && whole && (
          <Field label={link ? t('settings.notifications.link_from', { service: (service as NotifyService).name }) : t('settings.notifications.apprise_address')}>
            <input className="field code" value={address} onChange={(e) => setAddress(e.target.value)} spellCheck={false} autoComplete="off" autoFocus />
          </Field>
        )}
        {service && !whole && <ServiceFields service={service as NotifyService} values={values} onChange={setValues} encrypted={encrypted} onEncrypted={setEncrypted} />}

        <Field label={t('common.name')}>
          <input className="field" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
        </Field>

        <div>
          <div className="section-label mb-2">{t('settings.notifications.events')}</div>
          <div className="grid divide-y divide-line">
            {NOTIFY_EVENTS.map((event) => (
              <ToggleRow key={event} title={eventLabel(event)} checked={events.includes(event)} onChange={(on) => setEvents(on ? [...events, event] : events.filter((e) => e !== event))} />
            ))}
            {takesPhoto && <ToggleRow title={t('settings.notifications.photo')} checked={photo} onChange={setPhoto} />}
          </div>
        </div>
        {error && (
          <Notice tone="bad" role="alert">
            {error}
          </Notice>
        )}
      </div>
    </Dialog>
  )
}

/** The fields a service's address is made of. Their names are the service's own words from Apprise. */
function ServiceFields({ service, values, onChange, encrypted, onEncrypted }: { service: NotifyService; values: FieldValues; onChange: (v: FieldValues) => void; encrypted: boolean; onEncrypted: (v: boolean) => void }) {
  const fields = [...service.fields].sort((a, b) => Number(b.required) - Number(a.required))
  const some = fields.some((f) => f.required)
  return (
    <div className="grid gap-3">
      {fields.map((field, i) => (
        <Field key={field.id} label={field.name}>
          <input
            className="field"
            // A token is easier to check when it shows, and browsers offer to save a password field's.
            type="text"
            value={values[field.id] ?? ''}
            placeholder={some && !field.required ? t('settings.notifications.optional') : undefined}
            onChange={(e) => onChange({ ...values, [field.id]: e.target.value })}
            spellCheck={false}
            autoComplete="off"
            autoCapitalize="none"
            autoFocus={i === 0}
          />
        </Field>
      ))}
      {service.plain && values.host?.trim() && <ToggleRow title={t('settings.notifications.encrypted')} checked={encrypted} onChange={onEncrypted} />}
    </div>
  )
}

/** Apprise's services, read when the list first opens. */
function ServicePicker({ services, onServices, onPick }: { services: NotifyService[] | null; onServices: (s: NotifyService[]) => void; onPick: (s: Picked) => void }) {
  const [error, setError] = useState('')
  const [query, setQuery] = useState('')
  useEffect(() => {
    if (!services) readServices().then(onServices, (e) => setError(errorText(e)))
  }, [services, onServices])
  const found = services ? findServices(services, query) : []
  return (
    <div className="grid gap-3">
      <SearchField value={query} onChange={setQuery} placeholder={t('common.search')} aria-label={t('common.search')} autoFocus />
      {error ? (
        <Notice tone="bad">{error}</Notice>
      ) : !services ? (
        <Loading />
      ) : (
        <div className="grid max-h-[min(420px,55vh)] content-start overflow-auto">
          {found.map((s) => (
            <PickRow key={s.id} name={s.name} onClick={() => onPick(s)} />
          ))}
          {/* What a search doesn't find may still be reached by an address. */}
          <PickRow name={t('settings.notifications.apprise_address')} onClick={() => onPick('address')} />
        </div>
      )}
    </div>
  )
}

function PickRow({ name, onClick }: { name: string; onClick: () => void }) {
  return (
    <button type="button" className="flex items-center gap-2 rounded-lg border-0 bg-transparent px-2.5 py-2 text-left hover:bg-hover" onClick={onClick}>
      <span className="min-w-0 flex-1 font-medium">{name}</span>
      <ChevronRight size={15} className="flex-none text-ink-3" />
    </button>
  )
}
