import { reactive } from 'vue'

export const store = reactive({
  user: null,
  theme: 'dark',
  runOverlay: null,
  activity: {}, // host_id -> { run_id, title, progress }
  authChecked: false,
  hosts: {},
  netdevs: {},
  certs: {},
  toasts: [],
  wsConnected: false,
  listeners: {},
  checkTick: 0, // bumped on every check result (debounced reloads in views)
  checkHosts: new Set(),
  serverDown: false, // server restarting/unreachable – banner instead of error toasts
  reconnectTick: 0, // bumped when the server is back
  customers: [], // customers the user may see
  customer: readCustomer(), // customer selected in the header (null = all)
})

function readCustomer() {
  try { const v = parseInt(localStorage.getItem('itm-customer')); return v > 0 ? v : null } catch { return null }
}
export function setCustomer(id) {
  store.customer = id || null
  try { localStorage.setItem('itm-customer', store.customer || '') } catch {}
  // lists are reloaded for the new customer – drop live data of the previous selection
  store.hosts = {}; store.netdevs = {}; store.certs = {}
}
export async function loadCustomers() {
  try {
    const r = await fetch('/api/customers', { credentials: 'same-origin' })
    if (!r.ok) return
    store.customers = (await r.json()).filter(c => !c.unassigned)
    if (store.customer && !store.customers.some(c => c.id === store.customer)) setCustomer(null)
    else if (!store.customer && store.user?.customers?.length === 1) setCustomer(store.user.customers[0])
  } catch {}
}
export const customerName = id => store.customers.find(c => c.id === id)?.name
/** User limited to certain customers (no global areas). */
export const restricted = () => !!store.user?.customers?.length
/** User confined to specific app areas (e.g. only the web-security checker). Returns the allowed area keys or []. */
export const pageAreas = () => store.user?.pages || []
export const pageLimited = () => (store.user?.pages?.length || 0) > 0
// first landing path for a confined user
export const PAGE_PATHS = { webscan: '/webscan', breachwatch: '/breachwatch' }
export const homePath = () => (pageLimited() ? (PAGE_PATHS[store.user.pages[0]] || '/webscan') : '/')
// live events of other customers are not shown while a customer is selected
const foreign = d => store.customer && d && 'customer_id' in d && d.customer_id !== store.customer

let toastId = 0
export function toast(message, type = 'info', timeout = 5000, action = null) {
  const id = ++toastId
  store.toasts.push({ id, message, type, action })
  if (timeout) setTimeout(() => dismiss(id), timeout)
}
export function dismiss(id) {
  const i = store.toasts.findIndex(t => t.id === id)
  if (i >= 0) store.toasts.splice(i, 1)
}

export function on(event, fn) {
  ;(store.listeners[event] ||= new Set()).add(fn)
  return () => store.listeners[event].delete(fn)
}

export function can(role) {
  const lvl = { viewer: 0, operator: 1, admin: 2 }
  return store.user && lvl[store.user.role] >= lvl[role]
}

const STATUS = { success: 'erfolgreich', failed: 'fehlgeschlagen', partial: 'teilweise fehlgeschlagen' }

export async function loadActivity() {
  try {
    const r = await fetch('/api/runs/active', { credentials: 'same-origin' })
    if (r.ok) store.activity = await r.json()
  } catch {}
}

let ws, retry, heartbeat, attempts = 0, wanted = false, lastMsg = 0
const BACKOFF = [1000, 2000, 4000, 8000, 15000]

function onEvent(event, data) {
  if (['host', 'netdev', 'cert', 'alert'].includes(event) && foreign(data)) return
  if (event === 'host') store.hosts[data.id] = { ...(store.hosts[data.id] || {}), ...data }
  if (event === 'check') { store.checkHosts.add(data.host_id); store.checkTick++ }
  if (event === 'netdev') store.netdevs[data.id] = data
  if (event === 'jobrun_output') store.activity[data.host_id] = { ...(store.activity[data.host_id] || {}), run_id: data.id, progress: data.progress }
  if (event === 'jobrun_host') delete store.activity[data.host_id]
  if (event === 'jobrun' && data.status === 'running') loadActivity()
  if (event === 'cert') store.certs[data.id] = data
  if (event === 'alert') toast(data.state === 'open' ? `⚠ ${data.message}` : `✔ Behoben: ${data.message}`,
    data.state === 'open' ? 'error' : 'success', 8000)
  if (event === 'jobrun' && data.status !== 'running')
    toast(`Lauf „${data.title}“: ${STATUS[data.status] || data.status}${store.runOverlay === data.id ? '' : ' – klicken für Details'}`,
      data.status === 'success' ? 'success' : 'error', 8000, () => showRun(data.id))
  store.listeners[event]?.forEach(fn => fn(data))
}

export function connectWs() {
  wanted = true
  if (ws && ws.readyState <= 1) return
  clearTimeout(retry)
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const sock = ws = new WebSocket(`${proto}://${location.host}/api/ws`)
  sock.onopen = () => {
    attempts = 0
    lastMsg = Date.now()
    store.wsConnected = true
    loadActivity()
    checkServer() // notices a restart that happened while we were away
    clearInterval(heartbeat)
    heartbeat = setInterval(() => {
      // proxies drop idle websockets; a silent connection for >70 s is considered dead
      if (Date.now() - lastMsg > 70000) { sock.close(); return }
      try { sock.send('ping') } catch { /* closing */ }
    }, 25000)
  }
  sock.onclose = () => {
    if (ws !== sock) return
    store.wsConnected = false
    clearInterval(heartbeat)
    if (!wanted || !store.user) return
    // reconnect quietly with backoff; the banner only appears if the server itself does not answer
    retry = setTimeout(connectWs, BACKOFF[Math.min(attempts++, BACKOFF.length - 1)])
    if (attempts >= 2) checkServer()
  }
  sock.onmessage = e => {
    lastMsg = Date.now()
    const { event, data } = JSON.parse(e.data)
    if (event !== 'pong') onEvent(event, data)
  }
}

// back from sleep / network change: reconnect right away instead of waiting for the backoff
if (typeof window !== 'undefined') {
  const wake = () => { if (wanted && store.user && (!ws || ws.readyState > 1)) { attempts = 0; connectWs() } }
  window.addEventListener('online', wake)
  document.addEventListener('visibilitychange', () => { if (!document.hidden) wake() })
}

// server identity: a changed boot id means the server restarted -> views reload their data
let bootId = null, downSince = 0, checking = false
async function health(timeout = 5000) {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), timeout)
  try {
    const r = await fetch('/api/health', { cache: 'no-store', signal: ctl.signal })
    return r.ok ? await r.json() : null
  } catch { return null } finally { clearTimeout(t) }
}
function seenBoot(boot) {
  const restarted = bootId && boot && boot !== bootId
  if (boot) bootId = boot
  return restarted
}
export async function checkServer() {
  if (checking || store.serverDown) return
  checking = true
  try {
    const h = await health()
    if (!h) markServerDown()
    else if (seenBoot(h.boot)) store.reconnectTick++
  } finally { checking = false }
}

// while the server is unreachable: poll /api/health, then let views reload their data
let healthTimer
export function markServerDown() {
  if (store.serverDown) return
  store.serverDown = true
  downSince = Date.now()
  const poll = async () => {
    const h = await health(4000)
    if (h) {
      store.serverDown = false
      // reload page data after a restart or a longer outage (live events were missed)
      if (seenBoot(h.boot) || Date.now() - downSince > 20000) store.reconnectTick++
      if (store.user) { attempts = 0; connectWs() }
      return
    }
    healthTimer = setTimeout(poll, 2000)
  }
  clearTimeout(healthTimer)
  healthTimer = setTimeout(poll, 1000)
}

export function disconnectWs() {
  wanted = false
  clearTimeout(retry)
  clearInterval(heartbeat)
  ws?.close()
}

/** Show a job run as overlay on the current page instead of navigating away. */
export function showRun(id) { store.runOverlay = id }
