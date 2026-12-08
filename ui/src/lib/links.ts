/** Fluidd is served under /fluidd/ on the same web server; Valve Oil UI is at its root and under /valve-oil/. */
export function fluiddUrl(path = ''): string {
  return `${location.origin}/fluidd/${path.replace(/^\//, '')}`
}

/** The web server's root page, where uninstalling Valve Oil puts QIDI's Fluidd back. */
export function rootUrl(): string {
  return `${location.origin}/`
}
