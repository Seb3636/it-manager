// RSS-Meldungen: Liste und Filter bleiben beim Wechsel in eine Meldung und zurück erhalten, Gelesen-Status liegt am Konto.
import { reactive } from 'vue'
import { get, post } from '../v2/api'

const PAGE = 50
const EMPTY = { feeds: [], keywords: null, items: null, marker: '', hit: null, feed: '', q: '', more: false, loading: false, failed: false, loadedAt: 0, readAt: null }
export const feeds = reactive({ ...EMPTY, unread: { all: 0, hits: 0 } })

let seq = 0
export function resetFeeds() { seq++; Object.assign(feeds, EMPTY, { unread: { all: 0, hits: 0 } }) }

export async function loadUnread() {
  const n = seq
  try { const u = await get('/rss/unread', { silent: true }); if (n === seq) feeds.unread = u; return u } catch {}
}

export async function loadItems(reset = true) {
  const n = ++seq
  feeds.loading = true
  const p = new URLSearchParams({ limit: PAGE, offset: reset ? 0 : feeds.items.length })
  if (feeds.marker) p.set('marker', feeds.marker)
  if (feeds.hit === 'hits') p.set('hits', 'true')
  else if (feeds.hit) p.set('keyword_id', feeds.hit)
  if (feeds.feed) p.set('feed_id', feeds.feed)
  if (feeds.q.trim()) p.set('q', feeds.q.trim())
  try {
    // Zeitpunkt vor der Liste holen: „Alles gelesen“ erfasst dann nichts, was erst danach eintrifft
    const u = reset ? await get('/rss/unread', { silent: true }) : null
    const rows = await get(`/rss/items?${p}`, { silent: true })
    if (n !== seq) return
    if (u) Object.assign(feeds, { unread: u, readAt: u.at, loadedAt: Date.now() })
    const known = new Set(reset ? [] : feeds.items.map(i => i.id))
    feeds.items = [...(reset ? [] : feeds.items), ...rows.filter(i => !known.has(i.id))]
    Object.assign(feeds, { more: rows.length === PAGE, failed: false })
  } catch { if (n === seq && reset) Object.assign(feeds, { items: null, failed: true }) } finally { if (n === seq) feeds.loading = false }
}

export async function openFeeds() {
  if (feeds.items && Date.now() - feeds.loadedAt < 5 * 60e3) return
  const [f, k] = await Promise.all([get('/rss/feeds', { silent: true }).catch(() => []), get('/rss/keywords', { silent: true }).catch(() => [])])
  Object.assign(feeds, { feeds: f, keywords: k })
  // hit: '' = alle Meldungen, 'hits' = nur Treffer, sonst ID eines Begriffs; null = noch nicht gewählt
  if (feeds.hit === null) feeds.hit = k.length ? 'hits' : ''
  else if (typeof feeds.hit === 'number' && !k.some(x => x.id === feeds.hit)) feeds.hit = 'hits'
  await loadItems()
}

export async function loadItem(id) {
  return feeds.items?.find(i => i.id === id) || get(`/rss/items/${id}`, { silent: true })
}
export async function markRead(item) {
  if (item.read) return
  try { await post(`/rss/items/${item.id}/read`, {}, { silent: true }) } catch { return }
  item.read = true
  loadUnread()
}
export async function markAll() {
  await post('/rss/read-all', { until: feeds.readAt })
  feeds.items?.forEach(i => { i.read = true })
  await loadUnread()
}

// CERT-Bund stellt Art und Einstufung in Klammern voran: „[NEU] [hoch] Titel“
const LEVELS = { kritisch: 'high', hoch: 'high', mittel: 'mid', niedrig: 'low' }
export function parts(item) {
  let text = (item.title || '').trim(), level = ''
  for (let m; (m = /^\[(neu|update|kritisch|hoch|mittel|niedrig)\]\s*/i.exec(text)); text = text.slice(m[0].length)) {
    if (LEVELS[m[1].toLowerCase()]) level = m[1].toLowerCase()
  }
  return { text: text || '(ohne Titel)', level, tone: LEVELS[level] || '', kind: { new: 'Neu', update: 'Update' }[item.marker] || '' }
}
export const when = item => new Date(item.published || item.fetched_at)
