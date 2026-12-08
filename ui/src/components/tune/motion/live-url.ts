/** The live socket's address on Moonraker's origin, which is the page's own on the printer, with a one-shot token when Moonraker gives one. */
export function liveSocketUrl(base: string, token: string) {
  const url = new URL('/vo-status/live', base)
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  if (token) url.search = `?token=${encodeURIComponent(token)}`
  return url.toString()
}
