// xterm.js and its addons, loaded in their own chunk the first time the SSH console opens, as the config editor loads
// CodeMirror. Colors come from the app's variables in ssh-console.css, so one terminal serves dark and light.
import { Terminal, type ITheme } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import { SearchAddon } from '@xterm/addon-search'
import { WebLinksAddon } from '@xterm/addon-web-links'
import '@xterm/xterm/css/xterm.css'

export type Xterm = { term: Terminal; fit: FitAddon; search: SearchAddon }

const ANSI = ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'] as const

/** The terminal's colors from the page's CSS variables, read again when the theme changes. */
export function themeFromCss(): ITheme {
  const css = getComputedStyle(document.documentElement)
  const v = (name: string) => css.getPropertyValue(name).trim()
  const theme: ITheme = {
    background: v('--term-bg'),
    foreground: v('--term-fg'),
    cursor: v('--accent'),
    cursorAccent: v('--term-bg'),
    selectionBackground: v('--term-selection'),
    selectionInactiveBackground: v('--term-selection'),
  }
  const record = theme as Record<string, string>
  for (const name of ANSI) {
    record[name] = v(`--term-${name}`)
    record[`bright${name[0].toUpperCase()}${name.slice(1)}`] = v(`--term-bright-${name}`)
  }
  return theme
}

export function createXterm(fontSize: number): Xterm {
  const term = new Terminal({
    fontFamily: getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim() || 'ui-monospace, Menlo, monospace',
    fontSize,
    lineHeight: 1.25,
    cursorBlink: true,
    cursorStyle: 'block',
    cursorInactiveStyle: 'outline',
    scrollback: 5000,
    allowProposedApi: true,
    macOptionIsMeta: true,
    rightClickSelectsWord: false,
    // Programs pick foreground and background colors that clash in this palette, such as `ls`'s blue on green for a
    // world-writable folder; xterm moves a foreground that's too close to its background until it reads (WCAG AA).
    minimumContrastRatio: 4.5,
    theme: themeFromCss(),
  })
  const fit = new FitAddon()
  const search = new SearchAddon()
  term.loadAddon(fit)
  term.loadAddon(search)
  term.loadAddon(new WebLinksAddon((_e, uri) => window.open(uri, '_blank', 'noopener')))
  return { term, fit, search }
}
