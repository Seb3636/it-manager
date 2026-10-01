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
})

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

let ws, retry
export function connectWs() {
  if (ws && ws.readyState <= 1) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/api/ws`)
  ws.onopen = () => { store.wsConnected = true; loadActivity() }
  ws.onclose = () => {
    store.wsConnected = false
    clearTimeout(retry)
    if (store.user) markServerDown()
    if (store.user) retry = setTimeout(connectWs, 3000)
  }
  ws.onmessage = e => {
    const { event, data } = JSON.parse(e.data)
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
}
// while the server is unreachable: poll /api/health, then let views reload their data
let healthTimer
export function markServerDown() {
  if (store.serverDown) return
  store.serverDown = true
  const poll = async () => {
    try {
      const r = await fetch('/api/health', { cache: 'no-store' })
      if (r.ok) {
        store.serverDown = false
        store.reconnectTick++
        if (store.user) connectWs()
        return
      }
    } catch { /* still down */ }
    healthTimer = setTimeout(poll, 2000)
  }
  clearTimeout(healthTimer)
  healthTimer = setTimeout(poll, 1500)
}

export function disconnectWs() {
  clearTimeout(retry)
  ws?.close()
}

/** Show a job run as overlay on the current page instead of navigating away. */
export function showRun(id) { store.runOverlay = id }
