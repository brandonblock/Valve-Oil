// The notifications service on the printer, vo-services notify at /vo-notify/api (notify-model.ts has its data).
import { serviceRequest, statusLine } from '../lib/service-request'
import { serviceOrigin } from './printer'
import { t } from '../i18n'
import type { Destination, NotifyEvent, NotifyService } from './notify-model'

function request(path: string, body?: Record<string, unknown>): Promise<unknown> {
  return serviceRequest(`${serviceOrigin()}/vo-notify/api`, path, 'notify', {
    unreachable: () => new Error(t('settings.notifications.no_answer')),
    refused: (response, answer) => new Error(typeof answer?.error === 'string' && answer.error ? answer.error : statusLine(response)),
    invalid: () => new Error(t('settings.notifications.no_answer')),
  }, body ? { method: 'POST', body } : {})
}

export const readDestinations = () => request('/destinations') as Promise<{ destinations: Destination[]; max: number }>
export const readServices = async () => ((await request('/services')) as { services: NotifyService[] }).services
/** `id` null adds one, and `url` null keeps the address. */
export const saveDestination = (d: { id: number | null; name: string; url: string | null; events: NotifyEvent[]; photo: boolean }) => request('/save', d) as Promise<{ id: number }>
export const deleteDestination = (id: number) => request('/delete', { id })
/** Answers once the service took the message. */
export const testDestination = (id: number) => request('/test', { id })
