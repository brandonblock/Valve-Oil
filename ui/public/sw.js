// Valve Oil UI has no service worker. Fluidd, served at the site's root before Valve Oil UI took its place, registered
// one there from /sw.js, and browsers that opened Fluidd over HTTPS keep it. It would go on answering the root with
// Fluidd's cached page. Browsers fetch this file when they check that worker for an update: it takes over, removes
// itself, and reloads the pages it controlled, which then come from the printer.
self.addEventListener('install', () => {
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    self.registration.unregister()
      .then(() => self.clients.matchAll({ type: 'window' }))
      .then((clients) => clients.forEach((client) => client.navigate(client.url).catch(() => undefined))),
  )
})
