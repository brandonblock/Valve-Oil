// Valve Oil UI's translations. The browser chooses the language: the one picked in Settings → General, saved in this
// browser, or else the browser's own. The printer only ever sends English, and text that comes from it is shown as it
// arrives.
//
// Messages live in locales/<language>/<area>.json, nested objects of strings in i18next's JSON format: `{{name}}` for a
// value, `<tag>…</tag>` for markup (see rich.tsx), and `_one`/`_few`/`_many`/`_other` suffixes for plural forms, chosen
// with Intl.PluralRules from the `count` value. English is bundled; other languages load when chosen. A message missing
// from a language falls back to English.
import { createStore } from '../lib/store'
import { en } from './en'
import { CLOCK_KEY, resolveLanguage, savedChoice, savedClock, STORAGE_KEY, type ClockChoice, type Lang, type LangChoice } from './preference'
export { LANGUAGES, browserLanguage, type ClockChoice, type Lang, type LangChoice } from './preference'

export type Messages = typeof en

type PluralSuffix = 'zero' | 'one' | 'two' | 'few' | 'many' | 'other'
type Base<K extends string> = K extends `${infer B}_${PluralSuffix}` ? B : K
type Leaves<T, P extends string = ''> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${Base<K>}` : Leaves<T[K], `${P}${K}.`>
}[keyof T & string]

/** Every message's key, such as `settings.general.title`, with a plural message's suffixes left off. */
export type MessageKey = Leaves<Messages>
export type Vars = Record<string, string | number | null | undefined>

type Table = Map<string, string>

function flatten(obj: unknown, prefix = '', into: Table = new Map()): Table {
  if (obj && typeof obj === 'object') {
    for (const [k, v] of Object.entries(obj as Record<string, unknown>)) {
      if (typeof v === 'string') into.set(prefix + k, v)
      else flatten(v, `${prefix}${k}.`, into)
    }
  }
  return into
}

const english = flatten(en)
const tables: Partial<Record<Lang, Table>> = { en: english }
const pluralRules = new Map<Lang, Intl.PluralRules>()
const rules = (lang: Lang) => {
  let r = pluralRules.get(lang)
  if (!r) pluralRules.set(lang, (r = new Intl.PluralRules(lang)))
  return r
}

// Every other language's area files, loaded on demand as their own chunks.
const loaders = import.meta.glob<{ default: unknown }>(['./locales/*/*.json', '!./locales/en/*.json'])

async function loadTable(lang: Lang): Promise<Table> {
  const have = tables[lang]
  if (have) return have
  const files = Object.entries(loaders).filter(([path]) => path.startsWith(`./locales/${lang}/`))
  const table: Table = new Map()
  await Promise.all(
    files.map(async ([path, load]) => {
      const area = path.slice(path.lastIndexOf('/') + 1, -'.json'.length)
      flatten((await load()).default, `${area}.`, table)
    }),
  )
  return (tables[lang] = table)
}

/** The language shown, and the choice it came from. The app remounts when `lang` changes. */
export const languageStore = createStore<{ lang: Lang; choice: LangChoice }>({ lang: 'en', choice: 'auto' })
let current: Table = english
let ready = false
let latestApply = 0

async function apply(choice: LangChoice) {
  const request = ++latestApply
  const lang = resolveLanguage(choice)
  let table = english
  try {
    table = await loadTable(lang)
  } catch {
    // A chunk that can't load (a build replaced underneath an open tab) leaves the UI in English.
  }
  if (request !== latestApply) return
  current = table
  ready = true
  if (typeof document !== 'undefined') document.documentElement.lang = table === english ? 'en' : lang
  languageStore.set({ lang: table === english ? 'en' : lang, choice })
}

/** Loads the saved or browser language. Call before the first render. */
export const initLanguage = () => apply(savedChoice())

/** Switches language and remembers the choice in this browser. */
export async function setLanguage(choice: LangChoice) {
  try {
    if (choice === 'auto') localStorage.removeItem(STORAGE_KEY)
    else localStorage.setItem(STORAGE_KEY, choice)
  } catch {
    // Private browsing without storage: the choice lasts until the page reloads.
  }
  await apply(choice)
}

/** The clock picked in Settings → General, kept in this browser. The app remounts when it changes. */
export const clockStore = createStore<ClockChoice>(savedClock())

/** Switches between the browser's clock and a 12- or 24-hour one, and remembers the choice in this browser. */
export function setClock(choice: ClockChoice) {
  try {
    if (choice === 'auto') localStorage.removeItem(CLOCK_KEY)
    else localStorage.setItem(CLOCK_KEY, choice)
  } catch {
    // Private browsing without storage: the choice lasts until the page reloads.
  }
  clockStore.set(choice)
}

/**
 * The locale for dates, times, and lists: the browser's own when it's in the language shown, so an en-GB browser keeps
 * its date order. Otherwise the language shown, with the browser's region and clock, so a de-DE browser reading English
 * gets 9 Dec, 15:04 and not Dec 9, 3:04 PM. A clock picked in Settings replaces the browser's.
 */
export function locale(clock: ClockChoice = clockStore.get()): string {
  const lang = languageStore.get().lang
  const own = typeof navigator === 'undefined' ? '' : navigator.language
  const ownLanguage = own && own.toLowerCase().split('-')[0] === lang
  try {
    const region = own && !ownLanguage ? new Intl.Locale(own).maximize().region : undefined
    const hourCycle = clock === '24' ? 'h23' : clock === '12' ? 'h12' : own && !ownLanguage ? new Intl.DateTimeFormat(own, { hour: 'numeric' }).resolvedOptions().hourCycle : undefined
    const base = ownLanguage ? own : lang
    return region || hourCycle ? new Intl.Locale(base, { region, hourCycle }).toString() : base
  } catch {
    return lang
  }
}

function pick(table: Table, lang: Lang, key: string, count: unknown): string | undefined {
  if (typeof count === 'number') {
    const form = table.get(`${key}_${rules(lang).select(count)}`) ?? table.get(`${key}_other`)
    if (form != null) return form
  }
  return table.get(key)
}

const VAR = /\{\{\s*(\w+)\s*\}\}/g

export function interpolate(text: string, vars?: Vars): string {
  if (!vars) return text
  return text.replace(VAR, (whole, name: string) => {
    const v = vars[name]
    return v == null ? whole : String(v)
  })
}

/** The raw message for a key in the language shown, falling back to English, before values are filled in. */
export function message(key: MessageKey, count?: number): string {
  if (!ready && import.meta.env.DEV && import.meta.env.MODE !== 'test') {
    console.warn(`t('${key}') was called before the language loaded; call it while rendering, not at module level.`)
  }
  const lang = languageStore.get().lang
  return pick(current, lang, key, count) ?? pick(english, 'en', key, count) ?? key
}

/** A message in the language shown, with `{{name}}` filled from `vars`. `count` picks the plural form. */
export function t(key: MessageKey, vars?: Vars): string {
  return interpolate(message(key, typeof vars?.count === 'number' ? vars.count : undefined), vars)
}
