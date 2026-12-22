// The notifications service (vo-services notify) at /vo-notify/api, as Settings → Notifications uses it: GET destinations
// and services, and POST save, delete, and test, each with `X-Valve-Oil: notify`. Nothing is sent anywhere. An address
// Apprise wouldn't take is one without `://` or with an unknown scheme, and a test to a name with "fail" in it fails.
//
// Pick its state with `--notify <state>`, or switch at runtime with `VO_NOTIFY NAME=<state>`:
// - `set` (the default): two services, one whose last message failed
// - `empty`: none
// - `absent`: 502, as while the service isn't running

// A dozen of Apprise 2.4.0's services, as installer/system/vo_notify.py lists them.
export const SERVICES = [
  { id: 'discord', plain: null, name: 'Discord', guide: 'https://appriseit.com/services/discord/', photo: true, fields: [{ id: 'botname', name: 'Bot Name', required: false, list: false }, { id: 'webhook_id', name: 'Webhook ID', required: true, list: false }, { id: 'webhook_token', name: 'Webhook Token', required: true, list: false }], formats: ['{schema}://{webhook_id}/{webhook_token}', '{schema}://{botname}@{webhook_id}/{webhook_token}'], link: true },
  { id: 'mailtos', plain: 'mailto', name: 'E-Mail', guide: 'https://appriseit.com/services/email/', photo: true, fields: [{ id: 'user', name: 'User Name', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Domain', required: true, list: false }, { id: 'targets', name: 'Target Email', required: false, list: true }], formats: ['{schema}://{host}', '{schema}://{host}/{targets}', '{schema}://{user}@{host}', '{schema}://{user}@{host}/{targets}', '{schema}://{user}:{password}@{host}', '{schema}://{user}:{password}@{host}/{targets}'], link: false },
  { id: 'gotifys', plain: 'gotify', name: 'Gotify', guide: 'https://appriseit.com/services/gotify/', photo: false, fields: [{ id: 'host', name: 'Hostname', required: true, list: false }, { id: 'token', name: 'Token', required: true, list: false }], formats: ['{schema}://{host}/{token}'], link: false },
  { id: 'hassios', plain: 'hassio', name: 'HomeAssistant', guide: 'https://appriseit.com/services/homeassistant/', photo: false, fields: [{ id: 'user', name: 'Username', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Hostname', required: true, list: false }, { id: 'accesstoken', name: 'Long-Lived Access Token', required: true, list: false }, { id: 'targets', name: 'Target Device', required: false, list: true }], formats: ['{schema}://{host}/{accesstoken}', '{schema}://{host}/{accesstoken}/{targets}', '{schema}://{user}@{host}/{accesstoken}', '{schema}://{user}@{host}/{accesstoken}/{targets}', '{schema}://{user}:{password}@{host}/{accesstoken}', '{schema}://{user}:{password}@{host}/{accesstoken}/{targets}'], link: false },
  { id: 'jsons', plain: 'json', name: 'JSON', guide: 'https://appriseit.com/services/json/', photo: true, fields: [{ id: 'user', name: 'Username', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Hostname', required: true, list: false }], formats: ['{schema}://{host}', '{schema}://{user}@{host}', '{schema}://{user}:{password}@{host}'], link: false },
  { id: 'matrixs', plain: 'matrix', name: 'Matrix', guide: 'https://appriseit.com/services/matrix/', photo: true, fields: [{ id: 'user', name: 'Username', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Hostname', required: false, list: false }, { id: 'targets', name: 'Targets', required: false, list: true }, { id: 'token', name: 'Access Token', required: false, list: false }], formats: ['{schema}://{token}', '{schema}://{user}@{token}', '{schema}://{user}:{password}@{host}/{targets}', '{schema}://{token}@{host}/{targets}', '{schema}://{user}:{token}@{host}/{targets}'], link: true },
  { id: 'ntfys', plain: 'ntfy', name: 'ntfy', guide: 'https://appriseit.com/services/ntfy/', photo: true, fields: [{ id: 'user', name: 'Username', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Hostname', required: false, list: false }, { id: 'targets', name: 'Topic', required: true, list: true }, { id: 'token', name: 'Token', required: false, list: false }], formats: ['{schema}://{targets}', '{schema}://{host}/{targets}', '{schema}://{user}@{host}/{targets}', '{schema}://{user}:{password}@{host}/{targets}', '{schema}://{token}@{host}/{targets}'], link: true },
  { id: 'pover', plain: null, name: 'Pushover', guide: 'https://appriseit.com/services/pushover/', photo: true, fields: [{ id: 'user_key', name: 'User Key', required: true, list: false }, { id: 'token', name: 'Access Token', required: true, list: false }, { id: 'targets', name: 'Targets', required: false, list: true }], formats: ['{schema}://{user_key}@{token}', '{schema}://{user_key}@{token}/{targets}'], link: false },
  { id: 'signals', plain: 'signal', name: 'Signal API', guide: 'https://appriseit.com/services/signal/', photo: true, fields: [{ id: 'user', name: 'Username', required: false, list: false }, { id: 'password', name: 'Password', required: false, list: false }, { id: 'host', name: 'Hostname', required: true, list: false }, { id: 'from_phone', name: 'From Phone No', required: true, list: false }, { id: 'targets', name: 'Targets', required: false, list: true }], formats: ['{schema}://{host}/{from_phone}', '{schema}://{user}@{host}/{from_phone}', '{schema}://{user}:{password}@{host}/{from_phone}', '{schema}://{host}/{from_phone}/{targets}', '{schema}://{user}@{host}/{from_phone}/{targets}', '{schema}://{user}:{password}@{host}/{from_phone}/{targets}'], link: false },
  { id: 'slack', plain: null, name: 'Slack', guide: 'https://appriseit.com/services/slack/', photo: true, fields: [{ id: 'botname', name: 'Bot Name', required: false, list: false }, { id: 'token_a', name: 'Token A', required: false, list: false }, { id: 'token_b', name: 'Token B', required: false, list: false }, { id: 'token_c', name: 'Token C', required: false, list: false }, { id: 'targets', name: 'Targets', required: false, list: true }, { id: 'access_token', name: 'OAuth Access Token', required: false, list: false }, { id: 'workflow_path', name: 'Workflow Path', required: false, list: false }], formats: ['{schema}://{token_a}/{token_b}/{token_c}', '{schema}://{botname}@{token_a}/{token_b}/{token_c}', '{schema}://{token_a}/{token_b}/{token_c}/{targets}', '{schema}://{botname}@{token_a}/{token_b}/{token_c}/{targets}', '{schema}://{access_token}/', '{schema}://{access_token}/{targets}', '{schema}://{botname}@{access_token}/', '{schema}://{botname}@{access_token}/{targets}', '{schema}://{workflow_path}/'], link: true },
  { id: 'tgram', plain: null, name: 'Telegram', guide: 'https://appriseit.com/services/telegram/', photo: true, fields: [{ id: 'bot_token', name: 'Bot Token', required: true, list: false }, { id: 'targets', name: 'Target Chat ID', required: false, list: true }], formats: ['{schema}://{bot_token}', '{schema}://{bot_token}/{targets}'], link: false },
  { id: 'whatsapp', plain: null, name: 'WhatsApp', guide: 'https://appriseit.com/services/whatsapp/', photo: false, fields: [{ id: 'template', name: 'Template Name', required: false, list: false }, { id: 'token', name: 'Access Token', required: true, list: false }, { id: 'from_phone_id', name: 'From Phone ID', required: true, list: false }, { id: 'targets', name: 'Targets', required: true, list: true }], formats: ['{schema}://{token}@{from_phone_id}/{targets}', '{schema}://{template}:{token}@{from_phone_id}/{targets}'], link: false },
]

const MAX = 10

export function install(fake) {
  const send = fake.json
  let destinations = []
  let absent = false

  function apply(name) {
    absent = name === 'absent'
    destinations =
      name === 'set'
        ? [
            { id: 1, name: 'My phone', service: 'ntfy', takes_photo: true, address: 'ntfys://g...x/', events: ['attention', 'finished', 'failed'], photo: true, last: { at: '2026-12-20T18:04:11Z', error: null } },
            { id: 2, name: 'Workshop chat', service: 'Discord', takes_photo: true, address: 'discord://1...9/a...Q/', events: ['finished', 'started'], photo: false, last: { at: '2026-12-20T18:04:12Z', error: 'Failed to send to Discord: Unauthorized - Invalid Token.' } },
          ]
        : []
    return `Notifications: ${name}`
  }

  fake.http(async (req, res, path) => {
    if (!path.startsWith('/vo-notify/api/')) return false
    if (absent) return send(res, 502, { error: 'Bad Gateway' })
    const route = path.slice('/vo-notify/api/'.length)
    if (req.method === 'GET') {
      if (route === 'destinations') return send(res, 200, { destinations, max: MAX })
      if (route === 'services') return send(res, 200, { services: SERVICES })
      return send(res, 404, { error: 'Not found.' })
    }
    if (req.headers['x-valve-oil'] !== 'notify') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    const body = JSON.parse(raw || '{}')
    const known = destinations.find((d) => d.id === body.id)
    if (body.id != null && !known) return send(res, 404, { error: 'This notification service was removed.' })
    if (route === 'save') {
      const service = body.url && SERVICES.find((s) => [s.id, s.plain].includes(body.url.split('://')[0]) || body.url.includes(`${s.name.toLowerCase()}.com/`))
      if (body.url && !service) return send(res, 400, { error: "Apprise doesn't recognize this address." })
      const d = known ?? { id: Math.max(0, ...destinations.map((x) => x.id)) + 1 }
      if (service) Object.assign(d, { service: service.name, takes_photo: service.photo, address: `${service.id}://…`, last: null })
      Object.assign(d, { name: body.name, events: body.events, photo: body.photo && d.takes_photo })
      if (!known) destinations.push(d)
      return send(res, 200, { id: d.id })
    }
    if (route === 'delete') {
      destinations = destinations.filter((d) => d !== known)
      return send(res, 200, { id: body.id })
    }
    if (route === 'test') {
      await new Promise((r) => setTimeout(r, 1200))
      const error = known.name.toLowerCase().includes('fail') ? 'Failed to reach the service: No route to host' : null
      known.last = { at: new Date().toISOString(), error }
      return error ? send(res, 502, { error }) : send(res, 200, { id: known.id })
    }
    return send(res, 404, { error: 'Not found.' })
  })

  apply((fake.args.notify ?? 'set').toLowerCase())
  fake.scenarioCommand('VO_NOTIFY', 'Fake: switch the notifications service to a scenario (NAME=set|empty|absent)', 'set', apply)
}
