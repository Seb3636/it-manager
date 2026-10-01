// IT-Manager service worker: shows Web-Push notifications and opens the related page on click.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()))

self.addEventListener('push', event => {
  let d = {}
  try { d = event.data ? event.data.json() : {} } catch { d = { title: 'IT-Manager', body: event.data?.text() } }
  const icon = { critical: '🔴', warning: '🟠', resolved: '🟢' }[d.severity] || ''
  event.waitUntil(self.registration.showNotification(`${icon ? icon + ' ' : ''}${d.title || 'IT-Manager'}`, {
    body: d.body || '', tag: d.tag || undefined, renotify: !!d.tag, data: { url: d.url || '/' },
    requireInteraction: d.severity === 'critical', icon: '/api/branding/file/favicon', badge: '/api/branding/file/favicon',
  }))
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  const url = new URL(event.notification.data?.url || '/', self.location.origin).href
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    for (const w of wins) if (w.url.startsWith(self.location.origin)) { await w.focus(); return w.navigate(url) }
    return self.clients.openWindow(url)
  })())
})
