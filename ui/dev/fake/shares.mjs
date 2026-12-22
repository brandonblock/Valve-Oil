// The network share's service (vo-services shares) at /vo-shares/api, as Files' Share tab and Settings → Network share
// use it: GET state, and POST save, remove, list, copy, and cancel, each with `X-Valve-Oil: shares`. No server is
// contacted. A copy takes about 5 seconds, then the file is among the printer's G-code files in Share/. Saving a server
// with "off" in its name fails as one that doesn't answer, and the password "wrong" as one it refuses.
//
// Pick its state with `--share <state>`, or switch at runtime with `VO_SHARE NAME=<state>`:
// - `set` (the default): an SMB share with a few folders and files, and one folder with hundreds
// - `none`: no share set up
// - `off`: a share whose server doesn't answer
// - `absent`: 502, as while the service isn't running

const MB = 1024 * 1024
const at = (days) => Math.floor(Date.now() / 1000 - days * 86400)
const folder = (name) => ({ name, folder: true, size: 0, modified: at(3) })
const file = (name, mb, days) => ({ name, folder: false, size: Math.round(mb * MB), modified: at(days) })

const TREE = {
  '': [folder('Clients'), folder('Fixtures'), folder('Empty'), file('bracket_v4.gcode', 12.4, 1), file('Boîtier été.gcode.3mf', 48, 2), file('gearbox_lid.gcode', 236, 9)],
  Clients: [folder('Acme'), file('nameplate.gcode', 3.1, 4)],
  'Clients/Acme': [file('enclosure_top.gcode.3mf', 88, 12), file('enclosure_bottom.gcode.3mf', 91, 12)],
  Fixtures: Array.from({ length: 640 }, (_, i) => file(`fixture_${i + 1}.gcode`, 1 + (i % 40), i)),
  Empty: [],
}
const SHARE = { kind: 'smb', server: 'nas', folder: 'prints', user: 'printer', password: true }
const wait = (ms) => new Promise((r) => setTimeout(r, ms))

export function install(fake) {
  const send = fake.json
  let share = null
  let copy = null
  let off = false
  let absent = false
  let copies = 0

  function apply(name) {
    absent = name === 'absent'
    off = name === 'off'
    share = name === 'none' ? null : { ...SHARE }
    copy = null
    return `Network share: ${name}`
  }
  const busy = () => ['printing', 'paused'].includes(fake.state.status.print_stats.state)
  const refuse = (res, status, code, detail = '') => send(res, status, { error: code, code, detail })
  const end = (code) => Object.assign(copy, { state: 'failed', failure: { code, detail: '' } })

  async function run(started, entry) {
    const step = Math.max(1, Math.ceil(entry.size / 20))
    while (started.state === 'copying' && started.copied < started.size) {
      await wait(250)
      if (started.state !== 'copying') return
      if (busy()) return end('printing')
      started.copied = Math.min(started.size, started.copied + step)
    }
    if (started.state !== 'copying') return
    fake.putFile('gcodes', started.file, `; ${entry.name}\nG28\nG1 X100 Y100 E10 F1500\nM104 S0\n`)
    started.state = 'done'
  }

  fake.http(async (req, res, path) => {
    if (!path.startsWith('/vo-shares/api/')) return false
    if (absent) return send(res, 502, { error: 'Bad Gateway' })
    const route = path.slice('/vo-shares/api/'.length)
    if (req.method === 'GET') return route === 'state' ? send(res, 200, { share, copy }) : send(res, 404, { error: 'Not found.' })
    if (req.headers['x-valve-oil'] !== 'shares') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    const body = JSON.parse(raw || '{}')
    if (route === 'cancel') {
      if (copy?.id === body.id && copy.state === 'copying') end('cancelled')
      return send(res, 200, { share, copy })
    }
    if (route === 'remove') {
      share = null
      if (copy?.state === 'copying') end('cancelled')
      return send(res, 200, { share, copy })
    }
    if (busy()) return refuse(res, 409, 'printing')
    if (route === 'save') {
      const moved = !share || share.kind !== body.kind || share.server !== body.server
      if (body.kind !== 'nfs' && moved && body.password == null) return refuse(res, 400, 'password')
      await wait(1200)
      if (body.server.includes('off')) return refuse(res, 502, 'unreachable')
      if (body.password === 'wrong') return refuse(res, 502, 'signin')
      off = false
      share = { kind: body.kind, server: body.server, folder: body.folder, user: body.user ?? '', password: body.kind !== 'nfs' && (body.password == null ? share.password : body.password !== '') }
      return send(res, 200, { share, copy })
    }
    if (!share) return refuse(res, 409, 'none')
    if (copy?.state === 'copying') return refuse(res, 503, 'waiting')
    await wait(400)
    if (off) return refuse(res, 502, 'unreachable')
    if (route === 'list') return TREE[body.path] ? send(res, 200, { entries: TREE[body.path], more: false }) : refuse(res, 502, 'notfound')
    if (route === 'copy') {
      const cut = body.path.lastIndexOf('/')
      const entry = TREE[body.path.slice(0, Math.max(0, cut))]?.find((e) => !e.folder && e.name === body.path.slice(cut + 1))
      if (!entry) return refuse(res, 502, 'notfound')
      copy = { id: ++copies, path: body.path, file: `Share/${body.path}`, size: entry.size, copied: 0, state: 'copying' }
      void run(copy, entry)
      return send(res, 200, { copy })
    }
    return send(res, 404, { error: 'Not found.' })
  })

  apply((fake.args.share ?? 'set').toLowerCase())
  fake.scenarioCommand('VO_SHARE', 'Fake: switch the network share to a scenario (NAME=set|none|off|absent)', 'set', apply)
}
