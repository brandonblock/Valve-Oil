// The SSH console's service, vo-ssh-console (rust/vo-services/src/ssh_console/), at /vo-ssh-console/ws, with a made-up
// shell in place of bash: it echoes, edits a line, runs a handful of commands with canned output, follows a log with
// `tail -f` until Ctrl+C, draws a full-screen `top` until `q`, asks for the password on `sudo`, and marks its prompt
// with OSC 133 as Valve Oil's bash integration does. The protocol is in openspec/changes/add-ssh-console/design.md.
//
// Sign-in takes the fake's `qidi` password (network.mjs, `qiditech` until changed in Settings). Three wrong ones in a
// row make sign-in wait 30 seconds. A shell ends 10 minutes after its last page leaves, and locks after 30 minutes
// without typing; `--ssh-lock-seconds <n>` and `--ssh-detach-seconds <n>` shorten them. `--ssh <state>` or
// `VO_SSH NAME=<state>` picks:
//   normal   the service answers (the default)
//   full     four shells already run, so signing in gets `full`
//   absent   no service: connections close before any message, as on a printer without it
// `VO_SSH_LOCK` locks every shell now, and `VO_SSH_RESTART` ends every shell, as an update restarting the service does.

const MAX_SESSIONS = 4
const REPLAY = 256 * 1024
const WAIT_SECONDS = 30

const OSC = (s) => `\x1b]133;${s}\x07`
const green = (s) => `\x1b[1;32m${s}\x1b[0m`
const blue = (s) => `\x1b[1;34m${s}\x1b[0m`
const cyan = (s) => `\x1b[1;36m${s}\x1b[0m`
const red = (s) => `\x1b[1;31m${s}\x1b[0m`
const dim = (s) => `\x1b[2m${s}\x1b[0m`
const nl = (text) => text.replace(/\n/g, '\r\n')

const HISTORY = ['ls -l printer_data/config', 'sudo systemctl restart nginx', 'df -h', 'journalctl -u vo-status -n 50 --no-pager']

const CONFIG_LS = `total 212
drwxr-xr-x 2 qidi qidi  4096 Dec  7 22:10 ${blue('backups')}
-rw-r--r-- 1 qidi qidi 14211 Dec  7 22:10 box.cfg
-rw-r--r-- 1 qidi qidi  9877 Dec  7 22:10 gcode_macro.cfg
-rw-r--r-- 1 qidi qidi  3120 Dec  7 22:10 moonraker.conf
-rw-r--r-- 1 qidi qidi 22964 Dec  8 00:12 printer.cfg
-rw-r--r-- 1 qidi qidi   311 Dec  7 22:10 saved_variables.cfg`

const statsLine = (n) => `Stats ${(2878.1 + n).toFixed(1)}: gcodein=0  mcu: mcu_awake=0.004 mcu_task_avg=0.000012 bytes_retransmit=0`

const OUTPUT = [
  [/^help$/, () => 'Commands this fake shell knows: ls, cd, pwd, whoami, df -h, free -h, uptime, ip -brief address, lsusb,\nsystemctl status|--failed, journalctl -u <unit>, tail [-f] <log>, top, less, echo, clear, history, sudo, exit'],
  [/^whoami$/, () => 'qidi'],
  [/^uptime$/, () => ' 01:12:44 up  1:00,  1 user,  load average: 0.41, 0.37, 0.35'],
  [/^df( -h)?( \/home)?$/, () => 'Filesystem      Size  Used Avail Use% Mounted on\n/dev/mmcblk0p8   25G  6.1G   18G  26% /home\ntmpfs           979M  4.0K  979M   1% /dev/shm'],
  [/^free( -h)?$/, () => '               total        used        free      shared  buff/cache   available\nMem:           1.9Gi       612Mi       398Mi        12Mi       955Mi       1.2Gi\nSwap:          1.0Gi          0B       1.0Gi'],
  [/^ip (-brief|-br) a(ddress)?$/, () => `lo               UNKNOWN        127.0.0.1/8\neth0             DOWN\nwlan0            ${green('UP')}             192.168.1.166/24`],
  [/^lsusb$/, () => 'Bus 002 Device 002: ID 1d50:614e OpenMoko, Inc. stm32f402xx\nBus 002 Device 003: ID 1a86:7523 QinHeng Electronics CH340 serial converter\nBus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub'],
  [/^ls -l \/dev\/serial\/by-id\/?$/, () => `lrwxrwxrwx 1 root root 13 Dec  8 00:11 ${cyan('usb-Klipper_stm32f402xx_REDACTED-if00')} -> ../../ttyACM0`],
  [/^systemctl --failed/, () => '  UNIT LOAD ACTIVE SUB DESCRIPTION\n0 loaded units listed.'],
  [/^systemctl status (klipper|moonraker)/, (m) => `${green('●')} ${m[1]}.service - ${m[1] === 'klipper' ? 'Klipper 3D printer firmware' : 'API Server for Klipper'}\n     Loaded: loaded (/etc/systemd/system/${m[1]}.service; ${green('enabled')})\n     Active: ${green('active (running)')} since Mon 2026-12-08 00:12:03 CST; 47min ago\n   Main PID: 1184 (python3)\n     Memory: 61.4M`],
  [/^journalctl -u (\S+)/, (m) => [0, 1, 2, 3].map((i) => `Dec 08 00:1${i}:0${i} max4 ${m[1]}[${812 + i}]: ${['Started.', 'listening on 127.0.0.1', 'checked for updates: none', 'ready'][i]}`).join('\n')],
  [/^tail( -n \d+)? .*klippy\.log/, () => [0, 1, 2].map(statsLine).join('\n')],
  [/^tail( -n \d+)? .*moonraker\.log/, () => '2026-12-08 00:12:04,551 [server.py:start_server()] - Starting Moonraker on (0.0.0.0, 7125)\n2026-12-08 00:12:05,112 [klippy_connection.py:_init_klippy_connection()] - Klippy Connection Established'],
  [/^ls -lh .*logs\/?$/, () => 'total 9.6M\n-rw-r--r-- 1 qidi qidi 7.9M Dec  8 01:12 klippy.log\n-rw-r--r-- 1 qidi qidi 1.7M Dec  8 01:12 moonraker.log'],
  [/^(cd ~\/printer_data\/config && )?ls -l( (~\/)?printer_data\/config)?$/, () => CONFIG_LS],
  [/^ls$/, (_m, sh) => (sh.cwd === '~/printer_data/config' ? 'backups  box.cfg  gcode_macro.cfg  moonraker.conf  printer.cfg  saved_variables.cfg' : `${blue('printer_data')}  ${blue('valve-oil')}`)],
  [/^pwd$/, (_m, sh) => sh.cwd.replace('~', '/home/qidi')],
  [/^top -b/, () => 'top - 01:12:44 up  1:00,  1 user,  load average: 0.41, 0.37, 0.35\nTasks: 142 total,   1 running, 141 sleeping\n    PID USER      PR  NI    VIRT    RES  %CPU  %MEM COMMAND\n   1184 qidi      20   0  210048  61432  14.3   3.1 python3\n   1201 qidi      25   5  402112  88120   6.7   4.5 qidiclient\n    977 qidi      15  -5  187904  52148   4.1   2.7 python3'],
  [/^less (.+)/, (m) => `# ${m[1]}\n[printer]\nkinematics: corexy\nmax_velocity: 600\nmax_accel: 20000`],
  [/^echo ?(.*)$/, (m) => m[1]],
  [/^history$/, (_m, sh) => sh.history.map((h, i) => `  ${String(i + 1).padStart(3)}  ${h}`).join('\n')],
  [/^ping -c \d+ (\S+)/, (m) => `PING ${m[1]} 56(84) bytes of data.\n64 bytes from ${m[1]}: icmp_seq=1 ttl=57 time=14.2 ms\n64 bytes from ${m[1]}: icmp_seq=2 ttl=57 time=13.8 ms\n\n--- ${m[1]} ping statistics ---\n2 packets transmitted, 2 received, 0% packet loss`],
  [/^dmesg/, () => 'dmesg: read kernel buffer failed: Operation not permitted'],
]

export function install(fake) {
  const lockSeconds = Number(fake.args['ssh-lock-seconds'] ?? 1800)
  const detachSeconds = Number(fake.args['ssh-detach-seconds'] ?? 600)
  let mode = ['full', 'absent'].includes(fake.args.ssh) ? fake.args.ssh : 'normal'
  const sessions = new Map()
  let wrong = 0
  let waitUntil = 0
  const waitLeft = () => Math.max(0, Math.ceil((waitUntil - Date.now()) / 1000))
  const password = () => (fake.qidiPassword ? fake.qidiPassword() : 'qiditech')
  const json = (ws, m) => ws?.readyState === 1 && ws.send(JSON.stringify(m))

  function out(sh, text) {
    sh.out += text
    if (sh.out.length > REPLAY) {
      const cut = sh.out.indexOf('\n', sh.out.length - REPLAY)
      sh.out = sh.out.slice(cut + 1)
    }
    if (sh.ws?.readyState === 1 && !sh.locked) sh.ws.send(Buffer.from(text, 'utf8'))
  }
  // bash 5.1 turns bracketed paste on at each prompt and off while a command runs.
  const prompt = (sh) => out(sh, `${OSC('A')}${green('qidi@max4')}:${blue(sh.cwd)}$ ${OSC('B')}\x1b[?2004h`)
  const done = (sh, status = 0) => {
    out(sh, OSC(`D;${status}`))
    prompt(sh)
  }

  function newSession(size) {
    const key = [...crypto.getRandomValues(new Uint8Array(32))].map((b) => b.toString(16).padStart(2, '0')).join('')
    const sh = { key, ws: null, out: '', line: '', cwd: '~', history: [...HISTORY], hist: -1, locked: false, lastInput: Date.now(), detachedAt: 0, program: null, paste: false, sudo: null, ticket: 0, size, phantom: false }
    sessions.set(key, sh)
    out(sh, nl(`${dim('Linux max4 5.10.160 #1 SMP aarch64 · the fake Moonraker\'s shell; type help')}\n${dim('Last login: Mon Dec  8 00:41:12 2026 from 192.168.1.24')}\n\n`))
    prompt(sh)
    return sh
  }

  function end(sh, reason, status) {
    stopProgram(sh)
    sessions.delete(sh.key)
    if (sh.ws) {
      json(sh.ws, { type: 'ended', reason, ...(status === undefined ? {} : { status }) })
      sh.ws.close()
    }
  }

  function attach(ws, sh) {
    if (sh.ws && sh.ws !== ws) {
      json(sh.ws, { type: 'elsewhere' })
      sh.ws.close()
    }
    sh.ws = ws
    ws.session = sh
    sh.detachedAt = 0
    if (sh.locked) return json(ws, { type: 'locked' })
    json(ws, { type: 'attached', session: sh.key, history: sh.history })
    if (sh.out) ws.send(Buffer.from(sh.out, 'utf8'))
  }

  function stopProgram(sh) {
    if (sh.program?.timer) clearInterval(sh.program.timer)
    sh.program = null
  }

  function drawTop(sh) {
    const n = sh.program.frames++
    const cpu = (v) => (v + (n % 5) * 0.7).toFixed(1).padStart(5)
    out(sh, nl(`\x1b[H\x1b[2Jtop - 01:12:${String(44 + n * 2).padStart(2, '0').slice(-2)} up  1:00,  1 user,  load average: 0.41, 0.37, 0.35
Tasks: 142 total,   1 running, 141 sleeping,   0 stopped,   0 zombie
%Cpu(s):  9.1 us,  3.0 sy,  1.2 ni, 86.4 id
MiB Mem :   1958.4 total,    398.0 free,    612.2 used,    955.1 buff/cache

\x1b[7m    PID USER      PR  NI    VIRT    RES  %CPU  %MEM COMMAND                                  \x1b[0m
   1184 qidi      20   0  210048  61432 ${cpu(14.3)}   3.1 python3
   1201 qidi      25   5  402112  88120 ${cpu(6.7)}   4.5 qidiclient
    977 qidi      15  -5  187904  52148 ${cpu(4.1)}   2.7 python3
   1310 qidi      30  10   18220   6012 ${cpu(0.7)}   0.3 vo-services
   1402 root      20   0   12804   5520 ${cpu(0.3)}   0.3 nginx

${dim('q quits')}`))
  }

  function run(sh, cmd) {
    const command = cmd.trim()
    if (command) sh.history.push(command)
    sh.hist = -1
    if (!command) return prompt(sh)
    out(sh, `\x1b[?2004l${OSC('C')}`)
    if (command === 'exit' || command === 'logout') return end(sh, 'exit', 0)
    if (command === 'clear') {
      out(sh, '\x1b[H\x1b[2J')
      return done(sh)
    }
    const cd = command.match(/^cd ?(.*)$/)
    if (cd) {
      const to = cd[1].split('&&')[0].trim()
      sh.cwd = !to || to === '~' ? '~' : to.includes('config') ? '~/printer_data/config' : to.includes('printer_data') ? '~/printer_data' : sh.cwd
      if (!cd[1].includes('&&')) return done(sh)
    }
    const sudo = command.match(/^sudo (-\S+ )*(.+)$/)
    if (sudo && Date.now() > sh.ticket) {
      sh.sudo = { command: sudo[2], tries: 0 }
      return out(sh, '[sudo] password for qidi: ')
    }
    return runAs(sh, sudo ? sudo[2] : command)
  }

  function runAs(sh, command) {
    if (/^-v$/.test(command)) return done(sh)
    if (/^tail -f .*klippy\.log/.test(command)) {
      let n = 3
      out(sh, nl([0, 1, 2].map(statsLine).join('\n') + '\n'))
      sh.program = { kind: 'follow', timer: setInterval(() => out(sh, nl(statsLine(n++) + '\n')), 1000) }
      return
    }
    if (/^top$/.test(command)) {
      out(sh, '\x1b[?1049h\x1b[?25l')
      sh.program = { kind: 'top', frames: 0, timer: setInterval(() => drawTop(sh), 2000) }
      return drawTop(sh)
    }
    if (/^sleep (\d+)/.test(command)) {
      sh.program = { kind: 'sleep', timer: setTimeout(() => (stopProgram(sh), done(sh)), Number(command.match(/\d+/)[0]) * 1000) }
      return
    }
    if (/^systemctl (restart|stop) klipper/.test(command)) fake.restartKlipper(4)
    if (/^(reboot|poweroff|shutdown)/.test(command)) {
      out(sh, nl('The fake printer stays up.\n'))
      return done(sh)
    }
    if (/^systemctl (restart|stop|start) /.test(command)) return done(sh)
    for (const [re, fn] of OUTPUT) {
      const m = command.replace(/\s*\|\s*(head|tail|grep)\b.*$/, '').match(re)
      if (m) {
        const text = fn(m, sh)
        if (text) out(sh, nl(text + '\n'))
        return done(sh)
      }
    }
    out(sh, nl(`bash: ${command.split(/\s+/)[0]}: command not found\n`))
    done(sh, 127)
  }

  function setLine(sh, line) {
    // Erase what's typed and write the new line, as readline does on a history move.
    out(sh, `${sh.line.length ? `\x1b[${sh.line.length}D` : ''}\x1b[K${line}`)
    sh.line = line
  }

  function input(sh, text) {
    sh.lastInput = Date.now()
    let i = 0
    while (i < text.length) {
      const rest = text.slice(i)
      if (sh.sudo) {
        const enter = rest.search(/[\r\n]/)
        if (rest[0] === '\x03') {
          sh.sudo = null
          out(sh, '^C\r\n')
          done(sh, 1)
          i++
          continue
        }
        if (enter < 0) {
          sh.sudo.typed = (sh.sudo.typed ?? '') + rest
          return
        }
        const typed = (sh.sudo.typed ?? '') + rest.slice(0, enter)
        i += enter + 1
        out(sh, '\r\n')
        if (typed === password()) {
          const { command } = sh.sudo
          sh.sudo = null
          sh.ticket = Date.now() + 5 * 60 * 1000
          runAs(sh, command)
        } else if (++sh.sudo.tries >= 3) {
          sh.sudo = null
          out(sh, nl('sudo: 3 incorrect password attempts\n'))
          done(sh, 1)
        } else {
          sh.sudo.typed = ''
          out(sh, 'Sorry, try again.\r\n[sudo] password for qidi: ')
        }
        continue
      }
      if (sh.program) {
        if (rest[0] === '\x03' && sh.program.kind !== 'top') {
          stopProgram(sh)
          out(sh, '^C\r\n')
          done(sh, 130)
        } else if ((rest[0] === 'q' || rest[0] === '\x03') && sh.program.kind === 'top') {
          stopProgram(sh)
          out(sh, '\x1b[?25h\x1b[?1049l')
          done(sh)
        }
        i++
        continue
      }
      if (rest.startsWith('\x1b[200~')) {
        sh.paste = true
        i += 6
        continue
      }
      if (rest.startsWith('\x1b[201~')) {
        sh.paste = false
        i += 6
        continue
      }
      const arrow = rest.match(/^\x1b[[O]([ABCD])/)
      if (arrow) {
        i += 3
        if (arrow[1] === 'A' || arrow[1] === 'B') {
          const h = sh.history
          if (!h.length) continue
          sh.hist = arrow[1] === 'A' ? (sh.hist < 0 ? h.length - 1 : Math.max(0, sh.hist - 1)) : sh.hist < 0 ? -1 : sh.hist + 1
          if (sh.hist >= h.length) sh.hist = -1
          setLine(sh, sh.hist < 0 ? '' : h[sh.hist])
        }
        continue
      }
      if (rest[0] === '\x1b') {
        const seq = rest.match(/^\x1b(\[[0-9;?]*[ -/]*[@-~]|.)?/)
        i += seq ? seq[0].length : 1
        continue
      }
      const c = rest[0]
      i++
      if (!sh.paste && (c === '\r' || c === '\n')) {
        const line = sh.line
        sh.line = ''
        out(sh, '\r\n')
        // Lines pasted together run one after another.
        const lines = line.split('\n')
        const next = () => {
          const l = lines.shift()
          if (l === undefined) return
          run(sh, l)
          if (lines.length) setTimeout(next, 50)
        }
        next()
      } else if (c === '\n' || c === '\r') {
        // Inside a bracketed paste a line break goes on the command line, as bash 5.1 holds it until Enter.
        sh.line += '\n'
        out(sh, '\r\n')
      } else if (c === '\x7f' || c === '\b') {
        if (sh.line && !sh.line.endsWith('\n')) {
          sh.line = sh.line.slice(0, -1)
          out(sh, '\b \b')
        }
      } else if (c === '\x03') {
        sh.line = ''
        out(sh, '^C\r\n')
        done(sh, 130)
      } else if (c === '\x15') {
        setLine(sh, '')
      } else if (c === '\x0c') {
        out(sh, '\x1b[H\x1b[2J')
        prompt(sh)
        out(sh, sh.line)
      } else if (c === '\x04') {
        if (!sh.line) end(sh, 'exit', 0)
      } else if (c === '\t') {
        out(sh, '\x07')
      } else if (c >= ' ') {
        sh.line += c
        out(sh, c)
      }
    }
  }

  fake.websocket('/vo-ssh-console/ws', (ws) => {
    if (mode === 'absent') return ws.close(1011)
    json(ws, { type: 'ready', wait: waitLeft() })
    ws.on('message', (raw, binary) => {
      if (binary) {
        const sh = ws.session
        if (sh && sh.ws === ws && !sh.locked) input(sh, raw.toString('utf8'))
        return
      }
      let m
      try {
        m = JSON.parse(raw.toString())
      } catch {
        return
      }
      const size = { cols: Number(m.cols) || 80, rows: Number(m.rows) || 24 }
      if (m.type === 'sign_in') {
        if (waitLeft()) return json(ws, { type: 'wrong_password', wait: waitLeft() })
        if (m.password !== password()) {
          if (++wrong >= 3) {
            wrong = 0
            waitUntil = Date.now() + WAIT_SECONDS * 1000
          }
          return setTimeout(() => json(ws, { type: 'wrong_password', wait: waitLeft() }), 400)
        }
        wrong = 0
        const known = m.session && sessions.get(m.session)
        if (known) {
          known.locked = false
          known.lastInput = Date.now()
          return attach(ws, known)
        }
        if (sessions.size >= MAX_SESSIONS) return json(ws, { type: 'full' })
        return setTimeout(() => attach(ws, newSession(size)), 300)
      }
      if (m.type === 'attach') {
        const sh = sessions.get(String(m.session))
        if (!sh) return json(ws, { type: 'unknown_session' })
        sh.size = size
        return attach(ws, sh)
      }
      if (m.type === 'resize' && ws.session) ws.session.size = size
      if (m.type === 'end' && ws.session?.ws === ws) end(ws.session, 'end')
    })
    ws.on('close', () => {
      const sh = ws.session
      if (sh?.ws === ws) {
        sh.ws = null
        sh.detachedAt = Date.now()
      }
    })
  })

  setInterval(() => {
    const now = Date.now()
    for (const sh of sessions.values()) {
      if (sh.phantom) continue
      if (!sh.ws && sh.detachedAt && now - sh.detachedAt > detachSeconds * 1000) end(sh, 'detached')
      else if (sh.ws && !sh.locked && now - sh.lastInput > lockSeconds * 1000) {
        sh.locked = true
        json(sh.ws, { type: 'locked' })
      }
    }
  }, 1000).unref()

  function apply(name) {
    mode = ['full', 'absent'].includes(name) ? name : 'normal'
    for (const sh of sessions.values()) if (sh.phantom) sessions.delete(sh.key)
    if (mode === 'full') for (let i = 0; sessions.size < MAX_SESSIONS; i++) sessions.set(`phantom${i}`, { key: `phantom${i}`, phantom: true })
  }
  apply(mode)

  fake.gcode((C, p) => {
    if (C === 'VO_SSH') {
      apply((p.NAME ?? 'normal').toLowerCase())
      fake.pushConsole(`// SSH console: ${mode}`)
      return true
    }
    if (C === 'VO_SSH_LOCK') {
      for (const sh of sessions.values()) {
        if (sh.phantom) continue
        sh.locked = true
        json(sh.ws, { type: 'locked' })
      }
      fake.pushConsole('// SSH console: every shell locked')
      return true
    }
    if (C === 'VO_SSH_RESTART') {
      for (const sh of [...sessions.values()]) {
        sessions.delete(sh.key)
        stopProgram(sh)
        sh.ws?.close(1012)
      }
      apply(mode)
      fake.pushConsole('// SSH console: the service restarted; every shell ended')
      return true
    }
    return false
  })
  fake.commands({ VO_SSH: 'Fake: the SSH console service (NAME=normal|full|absent)', VO_SSH_LOCK: 'Fake: lock every SSH console shell', VO_SSH_RESTART: 'Fake: restart the SSH console service, ending every shell' })
}
