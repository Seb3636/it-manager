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
export const DEVICE_ICONS = { switch: '⇄', router: '⇆', firewall: '⛨', ap: '📶', printer: '🖶', camera: '◉', ups: '⚡', iot: '⌂', server: '▤', hypervisor: '▦', controller: '📶', other: '●' }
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
