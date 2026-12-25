// IT-Manager service worker: shows Web-Push notifications and opens the related page on click.
// Registered twice: /sw.js (scope /, big UIs) and /sw.js?app=1 (scope /app, phone app – opens its own pages).
const APP = new URL(self.location.href).searchParams.has('app')
const appPath = p => p === '/rss' ? '/app/feeds' : /^\/(hosts|network)\/\d+$|^\/tickets$/.test(p) ? '/app' + p : '/app'

self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()))

self.addEventListener('push', event => {
  let d = {}
  try { d = event.data ? event.data.json() : {} } catch { d = { title: 'IT-Manager', body: event.data?.text() } }
  const icon = APP ? '' : { critical: '🔴', warning: '🟠', resolved: '🟢' }[d.severity] || ''
  event.waitUntil(self.registration.showNotification(`${icon ? icon + ' ' : ''}${d.title || 'IT-Manager'}`, {
    body: d.body || '', tag: d.tag || undefined, renotify: !!d.tag, data: { url: d.url || '/' },
    requireInteraction: d.severity === 'critical', icon: APP ? '/app-icon-192.png' : '/api/branding/file/favicon', badge: '/api/branding/file/favicon',
  }))
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  const target = new URL(event.notification.data?.url || '/', self.location.origin)
  const url = APP ? self.location.origin + appPath(target.pathname) : target.href
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    if (APP) {
      const w = wins.find(c => new URL(c.url).pathname.startsWith('/app'))
      if (!w) return self.clients.openWindow(url)
      await w.focus()
      return w.navigate(url).catch(() => self.clients.openWindow(url))
    }
    for (const w of wins) if (w.url.startsWith(self.location.origin)) { await w.focus(); return w.navigate(url) }
    return self.clients.openWindow(url)
  })())
})
