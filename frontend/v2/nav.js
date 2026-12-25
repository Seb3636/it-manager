// Aufbau der Oberfläche: wenige Bereiche in der Seitenleiste, die Seiten eines Bereichs als Reiter darunter.
// Neue Seite = hier als Reiter eintragen (Route in router.js), nicht als eigenen Punkt in der Seitenleiste.
import { branding } from '../src/branding'
import { can } from './store'

const AREAS = [
  { key: 'home', ico: 'grid', label: 'Übersicht', tabs: [{ to: '/', label: 'Übersicht' }] },
  { key: 'devices', ico: 'monitor', label: 'Geräte', tabs: [
    { to: '/hosts', label: 'Hosts', also: ['/discovery'] },
    { to: '/network', label: 'Netzwerk' },
    { to: '/docker', label: 'Docker', role: 'operator', deep: true },
    { to: '/webproxy', label: 'Virtueller Browser', role: 'operator', module: 'network' },
  ] },
  { key: 'alerts', ico: 'alert', label: 'Alarme', badge: 'alerts', tabs: [
    { to: '/alerts', label: 'Alarme' },
    { to: '/checks', label: 'Checks' },
    { to: '/notifications', label: 'Benachrichtigungen' },
  ] },
  { key: 'tickets', ico: 'ticket', label: 'Tickets', badge: 'tickets', tabs: [
    { to: '/tickets', label: 'Tickets', role: 'operator' },
    { to: '/messages', label: 'Mitteilungen', role: 'operator' },
  ] },
  { key: 'security', ico: 'shield', label: 'Sicherheit', tabs: [
    { to: '/certificates', label: 'Zertifikate' },
    { to: '/webscan', label: 'Web-Sicherheit', role: 'operator' },
    { to: '/breachwatch', label: 'Datenlecks', role: 'operator' },
    { to: '/rss', label: 'RSS-Feeds' },
  ] },
  { key: 'automation', ico: 'code', label: 'Automatisierung', tabs: [
    { to: '/scripts', label: 'Skripte' },
    { to: '/jobs', label: 'Zeitpläne' },
    { to: '/runs', label: 'Ausführungen' },
  ] },
  { key: 'backups', ico: 'database', label: 'Backups', tabs: [{ to: '/backups', label: 'Backups', role: 'operator' }] },
  { key: 'customers', ico: 'building', label: 'Kunden', tabs: [
    { to: '/customers', label: 'Kunden' },
    { to: '/documents', label: 'Dokumente', deep: true },
  ] },
  { key: 'settings', ico: 'gear', label: 'Einstellungen', tabs: [
    { to: '/settings', label: 'Einstellungen', role: 'admin', also: ['/integrations', '/certificates/dns', '/certificates/targets', '/docs'] },
    { to: '/users', label: 'Benutzer', role: 'admin' },
    { to: '/audit', label: 'Audit-Log', role: 'admin' },
  ] },
]

const under = (path, base) => path === base || path.startsWith(base + '/')

/** Bereiche mit den Reitern, die dieser Benutzer sehen darf. */
export function visibleAreas() {
  const hidden = branding.hidden_modules || []
  return AREAS
    .map(a => ({ ...a, tabs: a.tabs.filter(t => (!t.role || can(t.role)) && (!t.module || !hidden.includes(t.module))) }))
    .filter(a => a.tabs.length)
}

/** Wo gehört ein Pfad hin? Der längste passende Eintrag gewinnt (/certificates/dns liegt in den Einstellungen). */
export function locate(areas, path) {
  let hit = null
  for (const area of areas) for (const tab of area.tabs) {
    for (const base of [tab.to, ...(tab.also || [])]) {
      if (!(base === '/' ? path === '/' : under(path, base))) continue
      if (!hit || base.length > hit.len) hit = { area, tab, len: base.length, exact: path === tab.to || !!tab.deep }
    }
  }
  return hit
}
