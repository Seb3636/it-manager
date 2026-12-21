import { reactive } from 'vue'
import { get, post } from '../v2/api'
import { setTheme, toast } from '../v2/store'

// ---------------------------------------------------------------- Darstellung
export function applyTheme(t) {
  setTheme(t)
  document.querySelectorAll('meta[name=theme-color]').forEach(m => { m.content = t === 'light' ? '#eef2f8' : '#0a0e17' })
}

// ---------------------------------------------------------------- Rückfrage als Bottom-Sheet (statt window.confirm)
export const ask = reactive({ open: false, title: '', text: '', action: '', danger: false, resolve: null })
export function confirmSheet({ title, text = '', action = 'Ja', danger = false }) {
  ask.resolve?.(false)
  return new Promise(resolve => Object.assign(ask, { open: true, title, text, action, danger, resolve }))
}
export function answer(v) { const r = ask.resolve; Object.assign(ask, { open: false, resolve: null }); r?.(v) }

// ---------------------------------------------------------------- laufende Aktion (Updates, Neustart) mit Live-Ausgabe
export const run = reactive({ id: null, title: '', status: '', out: '', phase: '' })
export const runActive = () => run.status === 'running' || run.status === 'queued'
let runTimer, runDone
export function watchRun(id, title, onDone) {
  clearTimeout(runTimer)
  runDone = onDone
  Object.assign(run, { id, title, status: 'running', out: '', phase: '' })
  poll(id)
}
async function poll(id) {
  let wait = 1500
  try {
    const r = await get(`/runs/${id}`, { silent: true })
    if (run.id !== id) return
    const res = Object.values(r.results || {})[0] || {}
    Object.assign(run, { status: r.status, out: res.stdout || res.stderr || '', phase: res.progress?.phase || '' })
    if (!runActive()) { runDone?.(); return }
  } catch { wait = 3000 }
  if (run.id === id) runTimer = setTimeout(() => poll(id), wait)
}
export function closeRun() { clearTimeout(runTimer); run.id = null }

// ---------------------------------------------------------------- Push (eigener Service-Worker-Bereich /app, öffnet Meldungen in der App)
export const pushSupported = 'serviceWorker' in navigator && 'PushManager' in window && window.isSecureContext
const reg = () => navigator.serviceWorker.getRegistrations().then(l => l.find(r => new URL(r.scope).pathname === '/app'))
export async function pushSub() {
  if (!pushSupported) return null
  return (await (await reg())?.pushManager.getSubscription()) || null
}
function b64ToBytes(s) {
  const raw = atob((s + '='.repeat((4 - s.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, c => c.charCodeAt(0))
}
export async function enablePush() {
  if (await Notification.requestPermission() !== 'granted') {
    toast('Benachrichtigungen sind für diese App blockiert. Bitte in den Handy-Einstellungen erlauben.', 'error', 8000)
    return null
  }
  await navigator.serviceWorker.register('/sw.js?app=1', { scope: '/app' })
  const r = await navigator.serviceWorker.ready
  const { key } = await get('/push/key')
  const sub = await r.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) })
  await post('/push/subscribe', sub.toJSON())
  return sub
}
export async function disablePush() {
  const sub = await pushSub()
  if (!sub) return
  await post('/push/unsubscribe', { endpoint: sub.endpoint }, { silent: true }).catch(() => {})
  await sub.unsubscribe()
}
