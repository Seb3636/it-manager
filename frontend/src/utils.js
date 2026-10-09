import { reactive } from 'vue'

export function bytes(n, digits = 1) {
  if (n == null) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']
  let i = 0
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++ }
  return `${n.toFixed(i ? digits : 0)} ${u[i]}`
}
export const rate = n => (n == null ? '–' : bytes(n) + '/s')
export function pct(n) { return n == null ? '–' : `${Math.round(n)}%` }
export function dt(s) {
  if (!s) return '–'
  return new Date(s).toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
}
export function ago(s) {
  if (!s) return 'nie'
  const d = (Date.now() - new Date(s).getTime()) / 1000
  if (d < 60) return `vor ${Math.max(0, Math.round(d))}s`
  if (d < 3600) return `vor ${Math.round(d / 60)} min`
  if (d < 86400) return `vor ${Math.round(d / 3600)} h`
  return `vor ${Math.round(d / 86400)} Tagen`
}
export function duration(sec) {
  if (sec == null) return '–'
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60)
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`
}
export function level(v, warn = 75, crit = 90) {
  if (v == null) return ''
  return v >= crit ? 'crit' : v >= warn ? 'warn' : 'ok'
}
export const STATUS_LABELS = {
  online: 'Online', offline: 'Offline', unknown: 'Unbekannt', valid: 'Gültig', error: 'Fehler', running: 'Läuft',
  new: 'Neu', expired: 'Abgelaufen', success: 'Erfolgreich', failed: 'Fehlgeschlagen', partial: 'Teilweise', ok: 'OK',
}
export function download(url) {
  const a = document.createElement('a')
  a.href = '/api' + url
  a.click()
}
export function speed(mbps) {
  if (!mbps) return '–'
  return mbps >= 1000 ? `${+(mbps / 1000).toFixed(1)}G` : `${mbps}M`
}
// display-only master data (Einstellungen → Listen & Typen); defaults until /catalog/public is loaded
export const DEVICE_ICONS = reactive({ switch: '⇄', router: '⇆', firewall: '⛨', ap: '◎', printer: '⎙', camera: '◉', ups: 'ϟ', iot: '⌂', server: '▤', hypervisor: '▦', controller: '⊞', other: '●' })
export const KIND_LABELS = reactive({})
export const TAG_META = reactive({})
export async function loadCatalog() {
  try {
    const r = await fetch('/api/catalog/public', { credentials: 'same-origin' })
    if (!r.ok) return
    const c = await r.json()
    for (const [k, v] of Object.entries(c.kinds)) { DEVICE_ICONS[k] = v.icon; KIND_LABELS[k] = v.label }
    for (const k of Object.keys(TAG_META)) delete TAG_META[k]
    Object.assign(TAG_META, c.tags)
  } catch { /* keep defaults */ }
}
export const kindIcon = k => DEVICE_ICONS[k] || '●'
export function ms(v) { return v == null ? '–' : `${v < 10 ? v.toFixed(1) : Math.round(v)} ms` }
export function daysUntil(iso) {
  if (!iso) return null
  return Math.round((new Date(iso + 'T00:00:00') - new Date(new Date().toDateString())) / 86400000)
}

// check values: numbers without trailing zeros; ages in minutes become hours/days
export function fmtValue(v, unit) {
  if (v == null) return ''
  const num = x => (Number.isInteger(x) ? String(x) : x.toFixed(x < 10 ? 2 : 1).replace(/\.?0+$/, '')).replace('.', ',')
  if (unit === 'min' && v >= 120) return v >= 2880 ? `${num(v / 1440)} Tage` : `${num(v / 60)} h`
  return `${num(v)}${unit ? ' ' + unit : ''}`
}

// Sort by IP address per octet (10.0.0.9 before 10.0.0.10), then IPv6, then DNS names, then entries without address
function ipKey(addr) {
  const s = String(addr || '').trim()
  const m = s.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})/)
  if (m) return [0, +m[1], +m[2], +m[3], +m[4]]
  if (s.includes(':')) return [1, s.toLowerCase()]
  return s ? [2, s.toLowerCase()] : [3]
}
export function compareIp(a, b) {
  const x = ipKey(a), y = ipKey(b)
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if (x[i] === y[i]) continue
    if (x[i] === undefined) return -1
    if (y[i] === undefined) return 1
    return typeof x[i] === 'number' && typeof y[i] === 'number' ? x[i] - y[i] : String(x[i]).localeCompare(String(y[i]), undefined, { numeric: true })
  }
  return 0
}
/** Comparator for objects with an address field (default "address"), name as tie-breaker. */
export const byIp = (field = 'address') => (a, b) => compareIp(a?.[field], b?.[field]) || String(a?.name || '').localeCompare(String(b?.name || ''))
