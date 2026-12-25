import { reactive } from 'vue'

export const store = reactive({
  user: null,
  authChecked: false,
  theme: readTheme(),
  customers: [],
  customer: readCustomer(),
  wsConnected: false,
  serverDown: false,
  toasts: [],
  listeners: {},
})

function readTheme() {
  try { return localStorage.getItem('itm-theme') || 'dark' } catch { return 'dark' }
}
export function setTheme(t) {
  store.theme = t
  try { localStorage.setItem('itm-theme', t) } catch {}
  document.documentElement.dataset.theme = t
}
export function toggleTheme() { setTheme(store.theme === 'dark' ? 'light' : 'dark') }

function readCustomer() {
  try { const v = parseInt(localStorage.getItem('itm-customer')); return v > 0 ? v : null } catch { return null }
}
export function setCustomer(id) {
  store.customer = id || null
  try { localStorage.setItem('itm-customer', store.customer || '') } catch {}
}
// ---- Monitoring-Display: Zugang per API-Token statt Login ----
export function monitorKey() {
  try { return localStorage.getItem('itm-monitor-key') || '' } catch { return '' }
}
/** Nimmt ?key=… aus der URL, legt es lokal ab und entfernt es aus der Adresszeile (gegen Mitlesen). */
export function captureMonitorKey() {
  try {
    const u = new URL(location.href)
    const k = u.searchParams.get('key')
    if (k) {
      localStorage.setItem('itm-monitor-key', k.trim())
      u.searchParams.delete('key')
      history.replaceState(null, '', u.pathname + u.search + u.hash)
    }
  } catch {}
  return monitorKey()
}

export const customerName = id => store.customers.find(c => c.id === id)?.name
export const restricted = () => !!store.user?.customers?.length
// live events of other customers must not leak into the lists while a customer is selected
const foreign = d => store.customer && d && 'customer_id' in d && d.customer_id !== store.customer

export function can(role) {
  const lvl = { viewer: 0, operator: 1, admin: 2 }
  return store.user && lvl[store.user.role] >= lvl[role]
}

let toastId = 0
export function toast(message, type = 'info', timeout = 5000) {
  const id = ++toastId
  store.toasts.push({ id, message, type })
  if (timeout) setTimeout(() => dismiss(id), timeout)
}
export function dismiss(id) {
  const i = store.toasts.findIndex(t => t.id === id)
  if (i >= 0) store.toasts.splice(i, 1)
}

/** subscribe to a live event ('host' | 'netdev' | 'cert' | 'alert' | 'check' | …). Returns an unsubscribe fn. */
export function on(event, fn) {
  ;(store.listeners[event] ||= new Set()).add(fn)
  return () => store.listeners[event]?.delete(fn)
}

/** same channel for changes made in this tab, e.g. 'ack' so the sidebar count follows at once */
export const emit = (event, data) => store.listeners[event]?.forEach(fn => fn(data))

export async function loadCustomers() {
  try {
    const r = await fetch('/api/customers', { credentials: 'same-origin' })
    if (!r.ok) return
    store.customers = (await r.json()).filter(c => !c.unassigned)
    if (store.customer && !store.customers.some(c => c.id === store.customer)) setCustomer(null)
  } catch {}
}

// ---------------------------------------------------------------- websocket live feed
let ws, retry, heartbeat, attempts = 0, wanted = false, lastMsg = 0
const BACKOFF = [1000, 2000, 4000, 8000, 15000]

export function connectWs() {
  wanted = true
  if (ws && ws.readyState <= 1) return
  clearTimeout(retry)
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  // ohne Sitzung (Monitoring-Display) authentifiziert sich der Live-Kanal per API-Token
  const key = store.user ? '' : monitorKey()
  const sock = ws = new WebSocket(`${proto}://${location.host}/api/ws${key ? `?key=${encodeURIComponent(key)}` : ''}`)
  sock.onopen = () => {
    attempts = 0
    lastMsg = Date.now()
    store.wsConnected = true
    clearInterval(heartbeat)
    heartbeat = setInterval(() => {
      if (Date.now() - lastMsg > 70000) { sock.close(); return }
      try { sock.send('ping') } catch { /* closing */ }
    }, 25000)
  }
  sock.onclose = () => {
    if (ws !== sock) return
    store.wsConnected = false
    clearInterval(heartbeat)
    if (!wanted || (!store.user && !monitorKey())) return
    retry = setTimeout(connectWs, BACKOFF[Math.min(attempts++, BACKOFF.length - 1)])
  }
  sock.onmessage = e => {
    lastMsg = Date.now()
    try {
      const { event, data } = JSON.parse(e.data)
      if (event === 'pong') return
      // drop events belonging to a different customer than the one currently selected
      if (['host', 'netdev', 'cert', 'alert'].includes(event) && foreign(data)) return
      store.listeners[event]?.forEach(fn => fn(data))
    } catch { /* ignore */ }
  }
}
export function disconnectWs() {
  wanted = false
  clearTimeout(retry)
  clearInterval(heartbeat)
  ws?.close()
}
