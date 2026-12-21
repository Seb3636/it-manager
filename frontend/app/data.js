// Gemeinsamer Datenstand der App: ein Abruf (/dashboard) versorgt Lage und Geräteliste, der Live-Kanal hält ihn aktuell.
import { computed, reactive } from 'vue'
import { get } from '../v2/api'
import { can, on } from '../v2/store'

export const data = reactive({ loaded: false, hosts: [], devices: [], alerts: [], openTickets: 0, at: null })

let seq = 0
export async function loadAll() {
  const n = ++seq
  try {
    const d = await get('/dashboard', { silent: true })
    if (n !== seq) return            // Kunde wurde inzwischen gewechselt
    Object.assign(data, { hosts: d.hosts, devices: d.devices, alerts: d.alerts, loaded: true, at: new Date() })
  } catch { /* Banner zeigt den Verbindungsstatus */ }
}
export async function loadTickets() {
  if (!can('operator')) { data.openTickets = 0; return }
  try { data.openTickets = (await get('/reports?status=open', { silent: true })).length } catch {}
}
export function reset() { seq++; Object.assign(data, { loaded: false, hosts: [], devices: [], alerts: [], openTickets: 0, at: null }) }

let soon
const reloadSoon = () => { clearTimeout(soon); soon = setTimeout(loadAll, 400) }
const patch = list => d => {
  const i = data[list].findIndex(x => x.id === d.id)
  if (i >= 0) data[list][i] = { ...data[list][i], ...d }
  else if (data.loaded) reloadSoon()
}
on('host', patch('hosts'))
on('netdev', patch('devices'))
on('alert', reloadSoon)
on('report', loadTickets)

// ---------------------------------------------------------------- Bewertung: crit | warn | ok | off (aus, aber kein Problem)
const RANK = { critical: 2, warning: 1 }
const worst = computed(() => {
  const m = {}
  for (const a of data.alerts) {
    const l = a.target?.link
    if (l) m[l] = Math.max(m[l] || 0, RANK[a.severity] || 0)
  }
  return m
})
export const isClient = h => h.kind === 'client'
export function hostLevel(h) {
  const a = worst.value[`/hosts/${h.id}`]
  if (h.status === 'offline') return h.alert_offline === false ? 'off' : 'crit'
  if (a === 2) return 'crit'
  if (a === 1 || [h.cpu, h.mem, h.disk].some(v => v >= 90)) return 'warn'
  return h.status === 'online' ? 'ok' : 'off'
}
export function devLevel(d) {
  if (d.paused) return 'off'
  const a = worst.value[`/network/${d.id}`]
  if (d.status === 'offline' || a === 2) return 'crit'
  if (a === 1 || d.watched_down) return 'warn'
  return d.status === 'online' ? 'ok' : 'off'
}
const ORDER = { crit: 0, warn: 1, ok: 2, off: 3 }
const lane = (list, level) => list.map(x => ({ x, level: level(x) }))
  .sort((a, b) => ORDER[a.level] - ORDER[b.level] || a.x.name.localeCompare(b.x.name, 'de', { numeric: true }))
export const lanes = computed(() => [
  { key: 'server', label: 'Server', items: lane(data.hosts.filter(h => !isClient(h)), hostLevel) },
  { key: 'client', label: 'Clients', items: lane(data.hosts.filter(isClient), hostLevel) },
  { key: 'network', label: 'Netzwerk', items: lane(data.devices, devLevel) },
])
