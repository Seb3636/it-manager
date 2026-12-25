<script setup>
import Tag from '../components/Tag.vue'
import RefreshButton from '../components/RefreshButton.vue'
import { computed, h, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import Activity from '../components/Activity.vue'
import Bar from '../components/Bar.vue'
import MetricChart from '../components/MetricChart.vue'
import Sparkline from '../components/Sparkline.vue'
import Modal from '../components/Modal.vue'
import TagInput from '../components/TagInput.vue'
import Terminal from '../components/Terminal.vue'
import ConnectedTo from '../components/ConnectedTo.vue'
import ProxmoxView from '../components/ProxmoxView.vue'
import PveClusterFields from '../components/PveClusterFields.vue'
import UnifiView from '../components/UnifiView.vue'
import DeviceForm from '../components/DeviceForm.vue'
import RemoteDesktop from '../components/RemoteDesktop.vue'
import HyperVView from '../components/HyperVView.vue'
import UserReports from '../components/UserReports.vue'
import DesktopSettings from '../components/DesktopSettings.vue'
import CustomerBadge from '../components/CustomerBadge.vue'
import LinkedDocs from '../components/LinkedDocs.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import { can, showRun, store, toast } from '../store'
import { ago, bytes, dt, duration, fmtValue, rate, speed } from '../utils'

const props = defineProps({ id: String })
const route = useRoute()
const router = useRouter()
const host = ref(null)
const tab = ref(route.query.tab || 'overview')
const metrics = ref([])
const hours = ref(6)
const credentials = ref([])
const busy = ref('')
const output = ref(null) // { title, text }

async function load() {
  host.value = await get(`/hosts/${props.id}`)
}
// remote desktop (admins only): settings loaded when enabled
const desk = ref(null)
async function loadDesk() { desk.value = can('admin') && (host.value?.desktop?.enabled || host.value?.desktop?.assist) ? await get(`/hosts/${props.id}/desktop`) : null }
watch(() => `${host.value?.desktop?.enabled}|${host.value?.desktop?.assist}`, loadDesk)
async function deskSaved() { await load(); await loadDesk() }
async function loadMetrics() { metrics.value = await get(`/hosts/${props.id}/metrics?hours=${hours.value}`) }
const nics = ref([])
async function loadNics() { nics.value = await get(`/hosts/${props.id}/nics`, { silent: true }).catch(() => []) }
onMounted(async () => {
  await load()
  if (tab.value === 'settings') editForm()
  loadMetrics()
  loadNics()
  if (can('operator')) credentials.value = await get('/credentials')
})
watch(tab, t => router.replace({ query: { tab: t } }))
watch(hours, loadMetrics)
// live updates: refresh full snapshot when summary changes
watch(() => store.hosts[props.id]?.last_seen, (n, o) => { if (o && n !== o) { load(); loadNics() } })

const snap = computed(() => host.value?.snapshot || {})
// dedicated VRAM; integrated GPUs (little dedicated memory) use shared system memory like in the task manager
function gpuMem(g) {
  if (g.mem_total && g.mem_total >= 512 * 1048576) return `Speicher ${bytes(g.mem_used || 0)} / ${bytes(g.mem_total)}`
  if (g.shared_used) return `geteilter Speicher ${bytes(g.shared_used)}`
  return g.mem_used ? `Speicher ${bytes(g.mem_used)}` : ''
}
const users = computed(() => { const u = snap.value.users; return (Array.isArray(u) ? u : u ? [u] : []).filter(x => x?.name) })
const KIND = { wayland: 'Desktop', x11: 'Desktop', console: 'lokal', ssh: 'SSH', remote: 'Remotedesktop' }
const isWin = computed(() => host.value?.platform === 'windows')
// compact overview helpers
const disks = computed(() => snap.value.disks || [])
const diskTotal = computed(() => disks.value.reduce((a, d) => a + (d.total || 0), 0))
const diskFree = computed(() => disks.value.reduce((a, d) => a + (d.free != null ? d.free : (d.total || 0) - (d.used || 0)), 0))
// the PowerShell agent turns a one-element list into an object (and an empty one into "") – normalise to an array
const asArray = v => Array.isArray(v) ? v : (v && typeof v === 'object' ? [v] : [])
const pdisks = computed(() => asArray(snap.value.pdisks))
const netdrives = computed(() => asArray(snap.value.netdrives))
const shares = computed(() => asArray(snap.value.shares))
const licenses = computed(() => (snap.value.licenses && typeof snap.value.licenses === 'object') ? snap.value.licenses : null)
const licenseProducts = computed(() => asArray(licenses.value?.products))
const hasLicenses = computed(() => !!(licenses.value?.oem_key || licenseProducts.value.length))
const MEDIA_LABEL = { SSD: 'SSD', HDD: 'HDD', SCM: 'NVMe/SCM' }
const HEALTH_LABEL = { ok: 'gesund', warn: 'Warnung', crit: 'kritisch' }

// small inline icons (feather/lucide style) for the host-page section and card headings
const ICONS = {
  info: [['circle', { cx: 12, cy: 12, r: 9 }], ['path', { d: 'M12 11v5M12 8h.01' }]],
  system: [['rect', { x: 3, y: 4, width: 18, height: 12, rx: 2 }], ['path', { d: 'M8 20h8M12 16v4' }]],
  hardware: [['rect', { x: 6, y: 6, width: 12, height: 12, rx: 1.5 }], ['rect', { x: 9.5, y: 9.5, width: 5, height: 5, rx: 0.5 }],
    ['path', { d: 'M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3' }]],
  identity: [['circle', { cx: 12, cy: 12, r: 9 }], ['path', { d: 'M3 12h18M12 3a15 15 0 0 1 0 18M12 3a15 15 0 0 0 0 18' }]],
  monitoring: [['path', { d: 'M3 12h4l3 8 4-16 3 8h4' }]],
  filesystem: [['ellipse', { cx: 12, cy: 6, rx: 8, ry: 3 }], ['path', { d: 'M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6' }]],
  disk: [['rect', { x: 2, y: 6, width: 20, height: 12, rx: 2 }], ['circle', { cx: 7, cy: 12, r: 1.3 }], ['path', { d: 'M11 12h7' }]],
  adapter: [['rect', { x: 3, y: 9, width: 18, height: 10, rx: 2 }], ['path', { d: 'M7 9V6M12 9V6M17 9V6M8 14h.01M12 14h.01M16 14h.01' }]],
  netdrive: [['path', { d: 'M9 17H7A5 5 0 0 1 7 7h2M15 7h2a5 5 0 0 1 0 10h-2M8 12h8' }]],
  share: [['circle', { cx: 18, cy: 5, r: 2.5 }], ['circle', { cx: 6, cy: 12, r: 2.5 }], ['circle', { cx: 18, cy: 19, r: 2.5 }],
    ['path', { d: 'M8.1 10.7 15.9 6.3M8.1 13.3 15.9 17.7' }]],
  key: [['circle', { cx: 8, cy: 15, r: 4 }], ['path', { d: 'M10.8 12.2 20 3M16 7l3 3' }]],
}
const Icon = (p) => h('svg', { viewBox: '0 0 24 24', width: 16, height: 16, fill: 'none', stroke: 'currentColor',
  'stroke-width': 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', class: 'hicon' },
  (ICONS[p.name] || []).map(([t, a]) => h(t, a)))
const bootDate = computed(() => snap.value.uptime ? Date.now() - snap.value.uptime * 1000 : null)
const cpuShort = computed(() => (snap.value.cpu_model || '').replace(/\((R|TM)\)/g, '').replace(/\s+CPU/i, '').replace(/\s+/g, ' ').trim())
const agentKind = computed(() => snap.value.agent === 'service' ? 'Dienst' : host.value?.transport === 'agent' ? 'Skript' : null)
const usersLine = computed(() => {
  if (users.value.length) return users.value.map(u => `${u.name} (${KIND[u.kind] || u.kind})`).join(', ')
  const lu = snap.value.last_user
  return lu ? `niemand · zuletzt ${lu.name}${lu.ts ? ` (${dt(lu.ts * 1000)})` : ''}` : 'niemand angemeldet'
})
const containers = computed(() => snap.value.docker?.containers || [])
// Docker tab only where Docker is installed: the Linux agent reports docker=null without a Docker socket;
// Windows agents always send an empty list, so there it needs actual containers
const hasDocker = computed(() => !!snap.value.docker && (!isWin.value || containers.value.length > 0))
const projects = computed(() => {
  const g = {}
  containers.value.forEach(c => (g[c.project || '— ohne Compose —'] ||= []).push(c))
  return Object.entries(g).sort()
})

async function act(label, fn) {
  busy.value = label
  try { return await fn() } finally { busy.value = '' }
}
function show(title, r) { output.value = { title, text: (r.stdout || '') + (r.stderr ? '\n' + r.stderr : '') || '(keine Ausgabe)' } }

async function docker(c, action) {
  if (['stop', 'rm'].includes(action) && !confirm(`Container ${c.name}: ${action}?`)) return
  const r = await act(`${c.name}-${action}`, () => post(`/hosts/${props.id}/docker/${c.name}/${action}`))
  r.exit === 0 ? toast(`${c.name}: ${action} OK`, 'success') : show(`${c.name} ${action}`, r)
  setTimeout(load, 1500)
}
async function logs(c) {
  const r = await act(`${c.name}-logs`, () => get(`/hosts/${props.id}/docker/${c.name}/logs?tail=500`))
  show(`Logs: ${c.name}`, r)
}
async function compose(p, action) {
  if (!confirm(`Compose-Projekt ${p}: ${action}?`)) return
  const r = await post(`/hosts/${props.id}/docker/compose/${p}/${action}`)
  showRun(r.run_id)
}

// services
const services = ref([])
const svcFilter = ref('')
const svcFailedOnly = ref(false)
// installed software (read on demand)
const software = ref(null)
const swFilter = ref('')
const swManual = ref(true)
const swUpdOnly = ref(false)
async function loadSoftware() { software.value = await act('software', () => get(`/hosts/${props.id}/software`)) }
const swHasManual = computed(() => (software.value?.items || []).some(i => i.manual !== null))
const swUpdates = computed(() => (software.value?.items || []).filter(i => i.update))
const swItems = computed(() => {
  const q = swFilter.value.trim().toLowerCase()
  // „nur mit Update“ also shows automatically installed packages (libraries) that have an update
  return (software.value?.items || []).filter(i => swUpdOnly.value ? i.update : !(swHasManual.value && swManual.value && i.manual === false))
    .filter(i => !q || `${i.name} ${i.publisher} ${i.description} ${i.version}`.toLowerCase().includes(q))
})
async function updateSoftware(list) {
  const names = list.map(i => i.name)
  const what = list.length === 1 ? `„${names[0]}“ auf ${list[0].update.version}` : `${list.length} Programme`
  if (!confirm(`${what} auf ${host.value.name} aktualisieren?\n\nDas Update läuft im Hintergrund als Lauf mit Protokoll. Laufende Programme werden dabei unter Umständen beendet.`)) return
  const r = await act('sw-update', () => post(`/hosts/${props.id}/software/update`,
    { items: list.map(i => ({ via: i.update.via, id: i.update.id, name: i.name })) }))
  showRun(r.run_id)
}
function swDate(d) { return d ? new Date(d + 'T00:00:00').toLocaleDateString('de-DE') : '–' }
watch(tab, t => { if (t === 'software' && !software.value && busy.value !== 'software') loadSoftware().catch(() => {}) }, { immediate: true })
async function loadServices() { services.value = await act('services', () => get(`/hosts/${props.id}/services`)) }
const filteredServices = computed(() => services.value
  .filter(s => !svcFailedOnly.value || s.active === 'failed')
  .filter(s => !svcFilter.value || s.unit.includes(svcFilter.value)))
async function svc(s, action) {
  if (action !== 'status' && !confirm(`${s.unit}: ${action}?`)) return
  const r = await act(`${s.unit}-${action}`, () => post(`/hosts/${props.id}/services/${s.unit}/${action}`))
  if (action === 'status' || r.exit !== 0) show(`${s.unit} ${action}`, r)
  else { toast(`${s.unit}: ${action} OK`, 'success'); loadServices() }
}

// journal
const journal = ref({ unit: '', lines: 200, priority: '' })
const journalOut = ref('')
async function loadJournal() {
  const q = new URLSearchParams(journal.value).toString()
  const r = await act('journal', () => get(`/hosts/${props.id}/journal?${q}`))
  journalOut.value = r.stdout + r.stderr
}

// updates
const UPD_LABELS = { refresh: 'Paketlisten aktualisieren', upgrade: 'Alle Updates installieren', security: 'Sicherheitsupdates installieren',
  reboot: 'Neustart in 1 Minute' }
async function updates(action) {
  if (!confirm(`${UPD_LABELS[action] || action} auf ${host.value.name}?`)) return
  const r = await post(`/hosts/actions/${action}`, { host_ids: [host.value.id] })
  showRun(r.run_id)
}

const updQuery = ref('')
const updSort = ref({ key: 'name', dir: 1 })
const updItems = computed(() => {
  const q = updQuery.value.toLowerCase()
  const { key, dir } = updSort.value
  return (snap.value?.updates?.items || [])
    .filter(i => !q || `${i.name} ${i.repo}`.toLowerCase().includes(q))
    .sort((a, b) => key === 'name' ? dir * a.name.localeCompare(b.name)
      : key === 'security' ? dir * ((b.security - a.security) || a.name.localeCompare(b.name))
        : dir * ((a[key] || 0) - (b[key] || 0)) || a.name.localeCompare(b.name))
})
function sortBy(key) { updSort.value = { key, dir: updSort.value.key === key ? -updSort.value.dir : (key === 'name' ? 1 : -1) } }
const sortMark = key => updSort.value.key === key ? (updSort.value.dir > 0 ? ' ▲' : ' ▼') : ''
const day = ts => ts ? new Date(ts * 1000).toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' }) : '–'
const dayTitle = ts => ts ? new Date(ts * 1000).toLocaleString('de-DE') : ''

// exec
const execCmd = ref({ command: '', sudo: false })
const execOut = ref(null)
async function exec() {
  execOut.value = await act('exec', () => post(`/hosts/${props.id}/exec`, execCmd.value))
}

// settings
const form = ref(null)
watch(tab, t => { if (t === 'settings') editForm() })
function editForm() {
  const h = host.value
  form.value = { name: h.name, address: h.address, port: h.port, credential_id: h.credential_id, tags: [...h.tags],
    description: h.description, subtitle: h.subtitle || '', monitor_mode: h.monitor_mode, platform: h.platform || 'linux', customer_id: h.customer_id }
}
// subtitle: edited in place under the heading
const subEdit = ref(null)
const vFocus = { mounted: el => el.focus() }
async function saveSubtitle() {
  if (subEdit.value === null) return
  const v = subEdit.value.trim()
  subEdit.value = null
  if (v === (host.value.subtitle || '')) return
  const r = await put(`/hosts/${props.id}/subtitle`, { subtitle: v })
  host.value.subtitle = r.subtitle
}
async function saveHost() { await put(`/hosts/${props.id}`, form.value); toast('Gespeichert', 'success'); load() }
async function test() {
  const r = await act('test', () => post(`/hosts/${props.id}/test`))
  output.value = { title: 'Verbindungstest', text: `${r.output}\n\n${r.platform === 'windows' ? 'Administrator' : 'sudo'}: ${r.sudo ? 'OK' : 'NICHT möglich – ' + (r.sudo_error || '')}` }
  load()
}
async function installAgent() {
  const r = await act('agent', () => post(`/hosts/${props.id}/agent/install`))
  toast(`Agent installiert, meldet an ${r.url}`, 'success')
  load()
}
async function toService(dry) {
  if (!dry && !confirm(`${host.value.name} auf den kompilierten Dienst-Agent umstellen?\n\nDer Dienst wird installiert und übernimmt; der PowerShell-Agent wird danach abgeschaltet. Läuft der Dienst nicht an, bleibt der PowerShell-Agent aktiv.`)) return
  try {
    const r = await act('svc', () => post(`/hosts/${props.id}/agent/service`, { dry_run: dry }))
    output.value = { title: dry ? 'Dienst-Agent – Test' : 'Auf Dienst umgestellt', text: r.output }
    if (!dry) setTimeout(load, 8000)
  } catch (e) { output.value = { title: 'Dienst-Agent', text: String(e?.response?.data?.detail || e) } }
}
async function uninstallAgent() {
  if (!confirm('Agent deinstallieren? Monitoring fällt auf SSH-Polling zurück.')) return
  await act('agent', () => post(`/hosts/${props.id}/agent/uninstall`))
  toast('Agent entfernt', 'success')
  load()
}
async function resetKey() {
  if (!confirm('Gespeicherten Host-Key verwerfen? Beim nächsten Verbinden wird der neue Key vertraut.')) return
  await post(`/hosts/${props.id}/reset-hostkey`)
  load()
}
const boot = ref(null)
async function bootstrap() {
  await act('boot', () => post(`/hosts/${props.id}/bootstrap-key`, boot.value))
  boot.value = null
  toast('Schlüssel hinterlegt', 'success')
}
async function remove() {
  if (!confirm(`Host ${host.value.name} löschen?`)) return
  await del(`/hosts/${props.id}`)
  router.push('/hosts')
}
async function approve() { await post(`/hosts/${props.id}/approve`); toast('Freigegeben', 'success'); load() }
async function setAccess(body) { await put(`/hosts/${props.id}/access`, body); toast('Gespeichert', 'success'); load() }
async function pollNow() {
  await post(`/hosts/${props.id}/poll`)
  await Promise.all([load(), loadMetrics(), loadChecks()])
}

// Proxmox VE API of this host (tab „Proxmox“)
const pve = ref(null) // full device object behind the tab
const pveForm = ref(null)
const pveTargets = ref([])
const pveHosts = ref([]) // choices for the fallback nodes of a cluster
async function loadPve() {
  const r = await get(`/hosts/${props.id}/proxmox`, { silent: true }).catch(() => null)
  pve.value = r ? await get(`/network/devices/${r.device_id}`) : null
}
onMounted(loadPve)
watch(() => store.netdevs?.[pve.value?.id]?.last_seen, (n, o) => { if (o && n !== o) loadPve() })
function openPve() {
  const c = pve.value?.integration_config || {}
  pveForm.value = { pve_url: c.url || `https://${host.value.address}:8006`, pve_token_id: c.token_id || 'monitoring@pve!itm',
    pve_token_secret: '', pve_verify_tls: !!c.verify_tls, pve_from_target: null, has_secret: !!pve.value,
    pve_cluster: !!c.cluster, pve_nodes: (c.cluster_nodes || []).map(n => ({ ...n })) }
  get('/hosts', { silent: true }).then(h => (pveHosts.value = h.filter(x => x.id !== host.value.id))).catch(() => {})
  if (can('admin')) get('/network/proxmox-targets', { silent: true }).then(t => (pveTargets.value = t)).catch(() => {})
}
async function savePve() {
  await act('pve', () => put(`/hosts/${props.id}/proxmox`, pveForm.value))
  pveForm.value = null
  toast('Proxmox-API gespeichert – Daten kommen in wenigen Sekunden', 'success')
  setTimeout(async () => { await loadPve(); if (pve.value) tab.value = 'proxmox' }, 4000)
}
// UniFi sites whose Network application runs on this host (tab per site)
const unifis = ref([]) // full device objects
const unifiForm = ref(null) // { device } | { preset }
async function loadUnifi() {
  const linked = (host.value?.linked || []).filter(l => l.integration === 'unifi')
  unifis.value = await Promise.all(linked.map(l => get(`/network/devices/${l.device_id}`)))
}
watch(() => (host.value?.linked || []).map(l => l.device_id).join(','), loadUnifi)
watch(() => unifis.value.map(u => store.netdevs?.[u.id]?.last_seen).join(','), (n, o) => { if (o && n !== o) loadUnifi() })
async function unifiSaved() {
  unifiForm.value = null
  await load()
  await loadUnifi()
  const last = unifis.value[unifis.value.length - 1]
  if (last) tab.value = `unifi${last.id}`
}
async function removeUnifi(u) {
  if (!confirm(`UniFi-Site „${u.unifi?.site || u.name}“ von diesem Host entfernen?`)) return
  await del(`/network/devices/${u.id}`)
  await load()
  if (tab.value === `unifi${u.id}`) tab.value = 'overview'
}

async function removePve() {
  if (!confirm('Proxmox-API von diesem Host entfernen? Die Proxmox-Übersicht und ihre Alarme entfallen.')) return
  await del(`/hosts/${props.id}/proxmox`)
  pve.value = null
  if (tab.value === 'proxmox') tab.value = 'overview'
}

// custom checks
const checkRows = ref([])
const checkOpen = ref(null) // check_id with expanded history
const checkHist = ref([])
const checkEvents = ref([]) // firings of an expanded trigger check
const checkHours = ref(24)
async function loadChecks() { checkRows.value = await get(`/hosts/${props.id}/checks`, { silent: true }).catch(() => []) }
onMounted(loadChecks)
let checkTimer
function reloadOpen() {
  const r = checkRows.value.find(x => x.check_id === checkOpen.value)
  if (r?.type === 'trigger') loadEvents(); else loadHist()
}
watch(() => store.checkTick, () => {
  if (!store.checkHosts.has(Number(props.id))) return
  clearTimeout(checkTimer)
  checkTimer = setTimeout(() => { store.checkHosts.delete(Number(props.id)); loadChecks(); if (checkOpen.value) reloadOpen() }, 1500)
})
async function runChecks() { checkRows.value = await act('checks', () => post(`/hosts/${props.id}/checks/run`)) }
async function loadHist() { checkHist.value = await get(`/hosts/${props.id}/checks/${checkOpen.value}/history?hours=${checkHours.value}`) }
async function loadEvents() { checkEvents.value = await get(`/hosts/${props.id}/checks/${checkOpen.value}/events`).catch(() => []) }
function toggleHist(r) { checkOpen.value = checkOpen.value === r.check_id ? null : r.check_id; if (checkOpen.value) reloadOpen() }
watch(checkHours, () => checkOpen.value && loadHist())
const pinnedChecks = computed(() => checkRows.value.filter(r => r.pinned))
const checkCounts = computed(() => checkRows.value.reduce((a, r) => ({ ...a, [r.status]: (a[r.status] || 0) + 1 }), {}))
const CHECK_STATUS = { ok: 'OK', warn: 'Warnung', crit: 'Kritisch', unknown: 'Unbekannt', pending: 'ausstehend' }
const fmtVal = fmtValue
const histUptime = computed(() => checkHist.value.length ? Math.round(checkHist.value.filter(h => h.status === 'ok').length / checkHist.value.length * 1000) / 10 : null)

const tabs = computed(() => [
  ['overview', 'Übersicht'], ...(pve.value ? [['proxmox', 'Proxmox']] : []),
  ...(host.value?.hyperv?.installed ? [['hyperv', `Hyper-V (${host.value.hyperv.running}/${host.value.hyperv.vms})`]] : []),
  ...unifis.value.map(u => [`unifi${u.id}`, unifis.value.length > 1 ? `UniFi · ${u.unifi?.site || u.name}` : 'UniFi']), ['checks', `Checks${checkRows.value.length ? ` (${checkRows.value.length})` : ''}`],
  ...(hasDocker.value ? [['docker', `Docker (${containers.value.length})`]] : []),
  ...(can('operator') ? [['software', 'Programme'], ['services', 'Dienste'], ['logs', isWin.value ? 'Ereignisanzeige' : 'Logs'], ['updates', 'Updates'],
    ['exec', isWin.value ? 'PowerShell' : 'Befehl'], ['terminal', 'Terminal']] : []),
  ...(desk.value?.enabled || desk.value?.assist?.installed ? [['desktop', 'Bildschirm']] : []),
  ...(can('admin') ? [['settings', 'Einstellungen']] : []),
])
</script>

<template>
  <div v-if="host">
    <div class="page-head">
      <router-link to="/hosts" class="muted">Hosts /</router-link>
      <h1 class="row"><span class="dot" :class="host.status"></span>{{ host.name }} <CustomerBadge :id="host.customer_id" always /></h1>
      <span class="muted mono small">{{ host.address }}</span>
      <Tag v-for="t in host.tags" :key="t" :name="t" />
      <Activity :host-id="host.id" />
      <div class="spacer"></div>
      <span class="muted small">{{ host.monitor_mode === 'agent' ? 'Agent' : host.monitor_mode === 'ssh' ? 'SSH-Polling' : 'kein Monitoring' }} · {{ ago(host.last_seen) }}</span>
      <RefreshButton v-if="can('operator') && host.monitor_mode !== 'none'" :action="pollNow" title="Host jetzt abfragen" />
      <div v-if="subEdit !== null" class="host-sub">
        <input v-model="subEdit" maxlength="200" placeholder="Untertitel – Enter speichert, Esc bricht ab" style="width:min(520px,100%)"
          @keydown.enter.prevent="saveSubtitle" @keydown.esc="subEdit = null" @blur="saveSubtitle" v-focus /></div>
      <div v-else-if="host.subtitle || can('admin')" class="host-sub" :class="{ editable: can('admin') }"
        :title="can('admin') ? 'Untertitel bearbeiten' : null" @click="can('admin') && (subEdit = host.subtitle || '')">
        <span v-if="host.subtitle">{{ host.subtitle }}</span><span v-else class="muted small">+ Untertitel</span>
        <span v-if="can('admin') && host.subtitle" class="pen muted small">✎</span></div>
    </div>
    <div v-if="!host.approved" class="card mb row between" style="border-color:var(--warn)">
      <span><strong>Wartet auf Freigabe:</strong> per Agent registriert. Messwerte kommen bereits an, Befehle sind erst nach der Freigabe möglich.</span>
      <button v-if="can('admin')" class="primary" @click="approve">Freigeben</button></div>
    <div v-if="host.transport === 'agent' && !host.agent_connected && host.approved" class="card mb" style="border-color:var(--warn)">
      <strong>Agent-Kanal getrennt.</strong> Befehle, Updates und Terminal sind erst wieder möglich, wenn sich der Agent verbindet.</div>
    <div v-if="host.status === 'offline' && host.last_error" class="card mb" style="border-color:var(--crit)">
      <strong style="color:var(--crit)">Offline:</strong> {{ host.last_error }}
    </div>

    <div class="tabs"><button v-for="[k, l] in tabs" :key="k" :class="{ active: tab === k }" @click="tab = k">{{ l }}</button></div>

    <!-- OVERVIEW -->
    <template v-if="tab === 'overview'">
      <UserReports :host-id="host.id" />

      <!-- live metrics with sparklines -->
      <div class="grid g4 mb">
        <div class="card stat ov-metric"><div class="label">CPU · {{ snap.cpu_count || '?' }} Kerne</div>
          <div class="value">{{ snap.cpu ?? '–' }}%</div>
          <Sparkline class="ov-spark" :data="metrics" field="cpu" :max="100" color="#3b82f6" />
          <div class="sub">Load {{ snap.load?.join(' / ') || '–' }}</div></div>
        <div class="card stat ov-metric"><div class="label">RAM</div>
          <div class="value">{{ snap.mem?.percent ?? '–' }}%</div>
          <Sparkline class="ov-spark" :data="metrics" field="mem" :max="100" color="#a855f7" />
          <div class="sub">{{ bytes(snap.mem?.used) }} / {{ bytes(snap.mem?.total) }}{{ snap.mem?.swap_used ? ` · Swap ${bytes(snap.mem.swap_used)}` : '' }}</div></div>
        <div class="card stat ov-metric"><div class="label">Netzwerk</div>
          <div class="value" style="font-size:18px">↓ {{ rate(snap.net?.rx) }} <span class="muted" style="font-size:14px">↑ {{ rate(snap.net?.tx) }}</span></div>
          <Sparkline class="ov-spark" :data="metrics" field="rx" field2="tx" color="#22c55e" color2="#38bdf8" />
          <div class="sub">Disk {{ snap.disk != null ? snap.disk + '% belegt' : '–' }}</div></div>
        <div class="card stat ov-metric"><div class="label">Betriebszeit</div>
          <div class="value" style="font-size:20px">{{ duration(snap.uptime) }}</div>
          <div class="sub" style="margin-top:auto">{{ bootDate ? `seit ${dt(bootDate)}` : '' }}{{ snap.temp ? ` · ${snap.temp.toFixed(0)} °C` : '' }}</div></div>
      </div>

      <!-- hardware / identity tiles -->
      <div class="grid ov-tiles mb">
        <div class="card ov-tile"><div class="t-label">Betriebssystem</div><div class="t-value" :title="snap.os">{{ snap.os || '–' }}</div><div class="t-sub">{{ snap.arch }}{{ snap.kernel ? ` · ${snap.kernel}` : '' }}</div></div>
        <div class="card ov-tile"><div class="t-label">Prozessor</div><div class="t-value" :title="snap.cpu_model">{{ cpuShort || '–' }}</div><div class="t-sub">{{ snap.cpu_count ? `${snap.cpu_count} Kerne` : '' }}</div></div>
        <div class="card ov-tile"><div class="t-label">Arbeitsspeicher</div><div class="t-value">{{ bytes(snap.mem?.total) || '–' }}</div><div class="t-sub">{{ snap.mem?.swap_total ? `Swap ${bytes(snap.mem.swap_total)}` : '' }}</div></div>
        <div class="card ov-tile"><div class="t-label">Laufwerke</div><div class="t-value">{{ disks.length }} · {{ bytes(diskTotal) }}</div><div class="t-sub">{{ bytes(diskFree) }} frei</div></div>
        <div v-if="snap.domain" class="card ov-tile"><div class="t-label">{{ isWin ? 'Domäne / Gruppe' : 'Domäne' }}</div><div class="t-value" :title="snap.domain">{{ snap.domain }}</div><div class="t-sub">{{ snap.hostname }}</div></div>
        <div v-if="snap.manufacturer || snap.model" class="card ov-tile"><div class="t-label">Gerät</div><div class="t-value" :title="`${snap.manufacturer || ''} ${snap.model || ''}`">{{ snap.model || snap.manufacturer }}</div><div class="t-sub">{{ snap.model ? snap.manufacturer : '' }}</div></div>
        <div v-if="snap.serial" class="card ov-tile"><div class="t-label">Seriennummer</div><div class="t-value mono" :title="snap.serial">{{ snap.serial }}</div><div class="t-sub">{{ snap.board || '' }}</div></div>
        <div v-if="snap.bios" class="card ov-tile"><div class="t-label">BIOS</div><div class="t-value" :title="snap.bios">{{ snap.bios }}</div><div class="t-sub">{{ snap.tz || '' }}</div></div>
      </div>

      <div v-if="snap.gpus?.length" class="card mb">
        <h2>{{ snap.gpus.length > 1 ? 'Grafikkarten' : 'Grafikkarte' }}</h2>
        <table>
          <tr v-for="(g, i) in snap.gpus" :key="i">
            <td><strong>{{ g.name }}</strong></td>
            <td style="width:180px"><Bar v-if="g.util != null" :value="g.util" /><span v-else class="muted small">Auslastung nicht messbar</span></td>
            <td class="small nowrap">{{ gpuMem(g) }}</td>
            <td class="small nowrap">{{ g.temp != null ? `${Math.round(g.temp)} °C` : '' }}</td>
          </tr>
        </table>
      </div>

      <div class="card mb">
        <h2><Icon name="info" />Geräteinformationen</h2>
        <div class="info-sections">
          <section>
            <h3><Icon name="system" />System</h3>
            <div class="info-grid">
              <div class="kv"><span class="k">Status</span><span class="v"><span class="badge" :class="host.status">{{ host.status }}</span></span></div>
              <div class="kv"><span class="k">Betriebssystem</span><span class="v">{{ snap.os || '–' }}</span></div>
              <div class="kv"><span class="k">{{ isWin ? 'Build' : 'Kernel' }}</span><span class="v">{{ snap.kernel }} ({{ snap.arch }})</span></div>
              <div v-if="bootDate" class="kv"><span class="k">Systemstart</span><span class="v">{{ dt(bootDate) }}</span></div>
              <div v-if="snap.tz" class="kv"><span class="k">Zeitzone</span><span class="v">{{ snap.tz }}</span></div>
              <div class="kv"><span class="k">Zuletzt gesehen</span><span class="v">{{ ago(host.last_seen) }}</span></div>
            </div>
          </section>
          <section>
            <h3><Icon name="hardware" />Hardware</h3>
            <div class="info-grid">
              <div v-if="snap.manufacturer || snap.model" class="kv"><span class="k">Gerät</span><span class="v">{{ [snap.manufacturer, snap.model].filter(Boolean).join(' · ') }}</span></div>
              <div class="kv"><span class="k">CPU</span><span class="v" :title="snap.cpu_model">{{ cpuShort || '–' }}</span></div>
              <div v-if="snap.serial" class="kv"><span class="k">Seriennummer</span><span class="v mono">{{ snap.serial }}</span></div>
              <div v-if="snap.bios" class="kv"><span class="k">BIOS</span><span class="v">{{ snap.bios }}</span></div>
            </div>
          </section>
          <section>
            <h3><Icon name="identity" />Netzwerk &amp; Identität</h3>
            <div class="info-grid">
              <div class="kv"><span class="k">IP-Adresse</span><span class="v mono">{{ host.address }}</span></div>
              <div class="kv"><span class="k">Hostname</span><span class="v">{{ snap.hostname || '–' }}</span></div>
              <div v-if="snap.domain" class="kv"><span class="k">{{ isWin ? 'Domäne / Gruppe' : 'Domäne' }}</span><span class="v">{{ snap.domain }}</span></div>
              <div class="kv"><span class="k">Angemeldete Benutzer</span><span class="v" :title="usersLine">{{ usersLine }}</span></div>
            </div>
          </section>
          <section>
            <h3><Icon name="monitoring" />Monitoring &amp; Wartung</h3>
            <div class="info-grid">
              <div class="kv"><span class="k">Monitoring</span><span class="v">{{ host.monitor_mode === 'agent' ? 'Agent' : host.monitor_mode === 'ssh' ? 'SSH-Polling' : 'kein Monitoring' }}{{ agentKind ? ` (${agentKind})` : '' }}</span></div>
              <div v-if="host.agent_version" class="kv"><span class="k">Agent-Version</span><span class="v mono">{{ host.agent_version }}</span></div>
              <div v-if="host.created" class="kv"><span class="k">Registriert am</span><span class="v">{{ dt(host.created) }}</span></div>
              <div class="kv"><span class="k">Updates</span><span class="v">
                <template v-if="snap.updates?.count"><span class="badge warn">{{ snap.updates.count }} ausstehend</span>
                  <span v-if="snap.updates?.security" class="badge crit">{{ snap.updates.security }} Security</span>
                  <span v-if="snap.updates?.reboot_required" class="badge crit">Neustart</span></template>
                <span v-else class="muted">keine</span></span></div>
              <div class="kv"><span class="k">{{ isWin ? 'Gestoppte Dienste' : 'Fehlgeschl. Dienste' }}</span><span class="v">
                <template v-if="snap.failed_units?.length"><span v-for="u in snap.failed_units" :key="u" class="badge crit">{{ u }}</span></template>
                <span v-else class="muted">keine</span></span></div>
              <div v-if="host.description" class="kv wide"><span class="k">Beschreibung</span><span class="v">{{ host.description }}</span></div>
            </div>
          </section>
        </div>
        </div>
      <div class="card mb">
        <h2><Icon name="filesystem" />Dateisysteme</h2>
        <table>
          <tr v-for="d in snap.disks" :key="d.mount">
            <td><span class="mono">{{ d.mount }}</span><span v-if="d.label" class="muted"> {{ d.label }}</span>
              <div class="muted small">{{ d.fs }} · {{ bytes(d.used) }} / {{ bytes(d.total) }}</div></td>
            <td style="width:45%"><Bar :value="d.percent" :warn="80" /></td>
          </tr>
        </table>
      </div>
      <div v-if="pdisks.length" class="card mb">
        <h2><Icon name="disk" />Physische Datenträger</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Datenträger</th><th>Typ</th><th>Größe</th><th>Zustand</th><th>Laufwerke</th></tr></thead>
          <tr v-for="(p, i) in pdisks" :key="i">
            <td><strong>{{ p.model || p.name || 'Datenträger ' + i }}</strong>
              <div v-if="p.serial" class="muted small mono">S/N {{ p.serial }}</div></td>
            <td class="nowrap">{{ MEDIA_LABEL[p.media] || p.media || '–' }}<span v-if="p.bus" class="muted small"> · {{ p.bus }}</span></td>
            <td class="nowrap">{{ bytes(p.size) || '–' }}<span v-if="p.partitions" class="muted small"> · {{ p.partitions }} Part.</span></td>
            <td class="nowrap">
              <span v-if="p.health" class="badge" :class="p.health">{{ HEALTH_LABEL[p.health] || p.health }}</span>
              <span v-else-if="p.status" class="badge" :class="p.status === 'OK' ? 'ok' : 'crit'">{{ p.status === 'OK' ? 'gesund' : p.status }}</span>
              <span v-else class="muted">–</span>
            </td>
            <td class="small"><span v-for="m in p.mounts" :key="m" class="mono" style="margin-right:6px">{{ m }}</span>
              <span v-if="!p.mounts?.length" class="muted">–</span></td>
          </tr>
        </table></div>
      </div>
      <div v-if="nics.length" class="card mb">
        <div class="row between mb"><h2 style="margin:0"><Icon name="adapter" />Netzwerkadapter</h2>
          <span class="muted small">Switch-Port automatisch über die MAC-Tabelle der überwachten Switches</span></div>
        <div class="table-wrap"><table>
          <thead><tr><th>Adapter</th><th>Status</th><th>IP-Adressen</th><th>Switch-Port</th></tr></thead>
          <tr v-for="(n, i) in nics" :key="i">
            <td><strong>{{ n.name }}</strong><div v-if="n.desc && n.desc !== n.name" class="muted small">{{ n.desc }}</div>
              <div class="muted small mono">{{ n.mac }}</div></td>
            <td class="nowrap"><span class="badge" :class="n.up ? 'ok' : ''">{{ n.up ? 'Verbunden' : 'getrennt' }}</span>
              <div v-if="n.speed" class="muted small">{{ speed(Math.round(n.speed / 1e6)) }}</div></td>
            <td class="small"><div v-for="ip in n.ips" :key="ip" class="mono">{{ ip }}</div>
              <span v-if="!n.ips.length" class="muted">–</span>
              <div v-if="n.gateway" class="muted small">GW {{ n.gateway }}{{ n.dhcp ? ' · DHCP' : '' }}</div></td>
            <td class="small">
              <template v-if="n.switch">
                <span class="dot" :class="n.switch.status"></span>
                <router-link :to="`${n.switch.device_link}?port=${encodeURIComponent(n.switch.port)}`">{{ n.switch.device_name }}</router-link>
                <span class="muted"> · Port</span> <strong>{{ n.switch.port }}</strong>
                <span class="muted small" :title="n.switch.via === 'mac' ? `erkannt über die MAC-Tabelle (${n.switch.mac_count} MAC(s) an diesem Port)` : 'dokumentierte Verkabelung'"> · {{ n.switch.via === 'mac' ? 'auto' : 'dokumentiert' }}</span>
                <div v-if="n.switch.port_info">
                  <span class="badge" :class="n.switch.port_info.oper === 'up' ? 'ok' : n.switch.port_info.admin === 'down' ? '' : 'crit'">{{ n.switch.port_info.oper === 'up' ? 'Link' : 'kein Link' }}</span>
                  <span v-if="n.switch.port_info.speed && n.switch.port_info.oper === 'up'"> {{ speed(n.switch.port_info.speed) }}</span>
                  <span v-if="n.switch.port_info.pvid"> · VLAN {{ n.switch.port_info.pvid }}</span>
                  <span v-if="n.switch.port_info.tagged?.length" class="muted"> + {{ n.switch.port_info.tagged.join(', ') }}</span>
                  <span v-if="n.switch.port_info.poe === 'liefert'"> · ⚡ PoE</span>
                </div>
              </template>
              <span v-else class="muted">nicht zugeordnet</span>
            </td>
          </tr>
        </table></div>
      </div>
      <div v-if="netdrives.length" class="card mb">
        <h2><Icon name="netdrive" />Netzwerklaufwerke</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Laufwerk</th><th>Verbunden mit</th><th>Typ</th><th v-if="isWin">Benutzer</th></tr></thead>
          <tr v-for="(d, i) in netdrives" :key="i">
            <td class="mono">{{ d.mount }}</td>
            <td class="mono">{{ d.remote }}</td>
            <td class="nowrap">{{ d.fs || '–' }}</td>
            <td v-if="isWin" class="small">{{ d.user || '–' }}</td>
          </tr>
        </table></div>
      </div>
      <div v-if="shares.length" class="card mb">
        <h2><Icon name="share" />Netzwerkfreigaben</h2>
        <div class="table-wrap"><table>
          <thead><tr><th>Freigabe</th><th>Pfad</th><th>Beschreibung</th></tr></thead>
          <tr v-for="(s, i) in shares" :key="i">
            <td><span class="mono">{{ s.name }}</span><span v-if="s.admin" class="badge" style="margin-left:6px">administrativ</span></td>
            <td class="mono small">{{ s.path || '–' }}</td>
            <td class="small">{{ s.desc || '–' }}</td>
          </tr>
        </table></div>
      </div>
      <div v-if="hasLicenses" class="card mb">
        <h2><Icon name="key" />Lizenzschlüssel</h2>
        <div v-if="licenses.oem_key" class="kv" style="margin-bottom:8px">
          <span class="k">Windows OEM-Schlüssel (BIOS)</span>
          <span class="v mono">{{ licenses.oem_key }}</span>
        </div>
        <div class="table-wrap" v-if="licenseProducts.length"><table>
          <thead><tr><th>Produkt</th><th>Schlüssel</th><th>Kanal</th><th>Status</th></tr></thead>
          <tr v-for="(l, i) in licenseProducts" :key="i">
            <td>{{ l.name }}<span class="muted small"> · {{ l.kind === 'office' ? 'Office' : 'Windows' }}</span></td>
            <td class="mono">{{ l.partial ? '•••••-•••••-•••••-•••••-' + l.partial : '–' }}</td>
            <td>{{ l.channel || '–' }}</td>
            <td><span class="badge" :class="l.status === 'aktiviert' ? 'ok' : l.status === 'nicht lizenziert' ? 'crit' : ''">{{ l.status || '–' }}</span></td>
          </tr>
        </table></div>
        <p class="muted small" style="margin:6px 0 0">Windows gibt für installierte Produkte nur die letzten 5 Zeichen des Schlüssels preis; der volle OEM-Schlüssel stammt aus dem BIOS.</p>
      </div>
      <ConnectedTo :host-id="host.id" :customer-id="host.customer_id" class="mb" />
      <LinkedDocs :host-id="host.id" class="mb" />
      <div v-if="pinnedChecks.length" class="card mb">
        <div class="row between mb"><h2 style="margin:0">Checks</h2>
          <a href="#" class="small" @click.prevent="tab = 'checks'">alle anzeigen →</a></div>
        <div class="grid g4">
          <div v-for="r in pinnedChecks" :key="r.check_id" class="card stat click" style="padding:10px 12px;border-left:3px solid"
            :style="{ borderLeftColor: { ok: 'var(--ok)', warn: 'var(--warn)', crit: 'var(--crit)' }[r.status] || 'var(--border)' }"
            :title="r.output" @click="tab = 'checks'; toggleHist(r)">
            <div class="label">{{ r.name }}</div>
            <div class="value" style="font-size:18px">{{ r.value != null ? fmtVal(r.value, r.unit) : CHECK_STATUS[r.status] }}</div>
            <div class="sub" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{{ r.output || '–' }}</div>
          </div>
        </div>
      </div>
      <div class="card">
        <div class="row between mb"><h2 style="margin:0">Verlauf</h2>
          <select v-model.number="hours" style="width:auto"><option :value="1">1 h</option><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select>
        </div>
        <div v-if="metrics.length" class="grid g2">
          <div><h3>CPU / RAM / Disk %</h3><MetricChart :data="metrics" :max="100" :format="v => v == null ? '–' : v.toFixed(0) + '%'"
            :series="[{ key: 'cpu', label: 'CPU', color: '#3b82f6' }, { key: 'mem', label: 'RAM', color: '#a855f7' }, { key: 'disk', label: 'Disk', color: '#f59e0b' }]" /></div>
          <div><h3>Netzwerk</h3><MetricChart :data="metrics" :format="rate"
            :series="[{ key: 'rx', label: '↓ Empfangen', color: '#22c55e' }, { key: 'tx', label: '↑ Gesendet', color: '#38bdf8' }]" /></div>
        </div>
        <div v-else class="empty">Noch keine Messwerte</div>
      </div>
    </template>

    <!-- PROXMOX -->
    <template v-if="tab === 'proxmox' && pve">
      <ProxmoxView :dev="pve" embedded @changed="loadPve" @edit="tab = 'settings'; openPve()" />
    </template>

    <template v-for="u in unifis" :key="u.id">
      <UnifiView v-if="tab === `unifi${u.id}`" :dev="u" embedded @changed="loadUnifi" @edit="unifiForm = { device: u }" />
    </template>

    <!-- CHECKS -->
    <template v-if="tab === 'checks'">
      <div class="row mb">
        <span v-for="s in ['crit', 'warn', 'unknown', 'pending', 'ok']" :key="s"><span v-if="checkCounts[s]" class="badge" :class="['ok', 'warn', 'crit'].includes(s) ? s : ''">{{ checkCounts[s] }} {{ CHECK_STATUS[s] }}</span> </span>
        <div class="spacer"></div>
        <router-link to="/checks" class="btn">Checks verwalten</router-link>
        <button v-if="can('operator') && checkRows.length" :disabled="busy === 'checks'" @click="runChecks"><span v-if="busy === 'checks'" class="spin"></span>Alle jetzt prüfen</button>
      </div>
      <div class="card table-wrap"><table>
        <thead><tr><th>Status</th><th>Check</th><th>Wert</th><th>Ausgabe</th><th>Geprüft</th><th>Status seit</th></tr></thead>
        <template v-for="r in checkRows" :key="r.check_id">
          <tr class="click" @click="toggleHist(r)">
            <td><span class="badge" :class="['ok', 'warn', 'crit'].includes(r.status) ? r.status : ''">{{ CHECK_STATUS[r.status] }}</span></td>
            <td><strong>{{ r.name }}</strong><div v-if="r.description" class="muted small">{{ r.description }}</div></td>
            <td class="nowrap"><strong>{{ fmtVal(r.value, r.unit) || '–' }}</strong>
              <div v-if="r.warn != null || r.crit != null" class="muted small">{{ r.compare === 'lt' ? '<' : '>' }} {{ r.warn ?? '–' }} / {{ r.crit ?? '–' }}</div></td>
            <td class="small" style="max-width:420px"><div style="white-space:pre-wrap;max-height:4.5em;overflow:hidden">{{ r.output || '' }}</div></td>
            <td class="small muted nowrap">{{ r.ts ? ago(r.ts) : '–' }}</td>
            <td class="small muted nowrap">{{ r.since ? ago(r.since) : '–' }}</td>
          </tr>
          <tr v-if="checkOpen === r.check_id"><td colspan="6" style="background:var(--bg)">
            <template v-if="r.type === 'trigger'">
              <strong class="small">Zuletzt ausgelöst</strong>
              <table class="mt"><tbody>
                <tr v-for="e in checkEvents" :key="e.id">
                  <td class="small muted nowrap" style="vertical-align:top">{{ dt(e.ts) }}</td>
                  <td><span class="badge" :class="e.severity === 'crit' ? 'crit' : 'warn'">{{ e.severity === 'crit' ? 'Kritisch' : 'Warnung' }}</span></td>
                  <td class="small" style="width:100%"><strong>{{ e.title }}</strong>
                    <div v-if="e.detail" class="muted" style="white-space:pre-wrap;max-height:8em;overflow:auto">{{ e.detail }}</div></td>
                </tr>
                <tr v-if="!checkEvents.length"><td colspan="3" class="empty small">Noch nicht ausgelöst.</td></tr>
              </tbody></table>
            </template>
            <template v-else>
              <div class="row mb"><strong class="small">Verlauf</strong>
                <select v-model.number="checkHours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select>
                <span v-if="histUptime != null" class="muted small">{{ histUptime }} % der Prüfungen OK ({{ checkHist.length }})</span></div>
              <MetricChart v-if="checkHist.some(h => h.value != null)" :data="checkHist" :format="v => fmtVal(v, r.unit) || '–'"
                :series="[{ key: 'value', label: r.name, color: '#3b82f6' }]" style="height:180px" />
              <div class="row" style="gap:1px;height:14px;flex-wrap:nowrap;overflow:hidden" title="Statusverlauf">
                <span v-for="(h, i) in checkHist" :key="i" style="flex:1;min-width:1px;height:100%"
                  :style="{ background: { ok: 'var(--ok)', warn: 'var(--warn)', crit: 'var(--crit)' }[h.status] || 'var(--muted)' }"></span>
              </div>
              <pre v-if="r.output" class="mt" style="max-height:220px">{{ r.output }}</pre>
            </template>
          </td></tr>
        </template>
        <tr v-if="!checkRows.length"><td colspan="6" class="empty">Für diesen Host gibt es keine Checks.
          <router-link v-if="can('admin')" to="/checks">Check anlegen →</router-link></td></tr>
      </table></div>
    </template>

    <!-- DOCKER -->
    <template v-if="tab === 'docker'">
      <div v-if="snap.docker?.error" class="card mb" style="border-color:var(--warn)">Docker-API: {{ snap.docker.error }} – Benutzer benötigt Zugriff auf /var/run/docker.sock (root oder Gruppe docker).</div>
      <div v-if="!snap.docker" class="card empty">Docker nicht gefunden</div>
      <div v-for="[p, list] in projects" :key="p" class="card">
        <div class="row between mb">
          <h2 style="margin:0">{{ p }}</h2>
          <div v-if="can('operator') && !p.startsWith('—')" class="row">
            <button class="sm" @click="compose(p, 'update')" title="docker compose pull && up -d">⭳ Update</button>
            <button class="sm" @click="compose(p, 'restart')">Neustart</button>
            <button class="sm" @click="compose(p, 'up')">Up</button>
            <button class="sm danger" @click="compose(p, 'down')">Down</button>
          </div>
        </div>
        <div class="table-wrap"><table>
          <tr v-for="c in list" :key="c.id">
            <td style="width:20px"><span class="dot" :class="c.state === 'running' ? (c.health === 'unhealthy' ? 'warn' : 'ok') : 'crit'"></span></td>
            <td><strong>{{ c.name }}</strong><div class="muted small mono">{{ c.image }}</div></td>
            <td class="small">{{ c.status }}</td>
            <td v-if="can('operator')" class="right nowrap">
              <button class="sm" :disabled="!!busy" @click="logs(c)">Logs</button>
              <button v-if="c.state !== 'running'" class="sm" :disabled="!!busy" @click="docker(c, 'start')">Start</button>
              <button v-if="c.state === 'running'" class="sm" :disabled="!!busy" @click="docker(c, 'restart')">Restart</button>
              <button v-if="c.state === 'running'" class="sm danger" :disabled="!!busy" @click="docker(c, 'stop')">Stop</button>
            </td>
          </tr>
        </table></div>
      </div>
    </template>

    <!-- SERVICES -->
    <template v-if="tab === 'software'">
      <div class="row mb">
        <button :disabled="busy === 'software'" @click="loadSoftware"><span v-if="busy === 'software'" class="spin"></span>{{ software ? 'Neu laden' : 'Programme laden' }}</button>
        <input v-model="swFilter" placeholder="Filter (Name, Hersteller, Version)" style="max-width:280px" />
        <label v-if="swHasManual" class="check" title="Pakete, die von Hand installiert wurden (ohne automatisch mitinstallierte Abhängigkeiten)">
          <input v-model="swManual" type="checkbox" /> nur von Hand installierte</label>
        <label v-if="swUpdates.length" class="check"><input v-model="swUpdOnly" type="checkbox" /> nur mit Update</label>
        <span v-if="software" class="muted small">{{ swItems.length }} von {{ software.items.length }} · Stand {{ new Date(software.ts).toLocaleTimeString('de-DE') }}</span>
        <div class="spacer"></div>
        <template v-if="swUpdates.length">
          <span class="badge warn">{{ swUpdates.length }} {{ swUpdates.length === 1 ? 'Update' : 'Updates' }} verfügbar</span>
          <button :disabled="busy === 'sw-update'" @click="updateSoftware(swUpdates)">Alle aktualisieren</button>
        </template>
        <span v-else-if="software" class="badge ok">alles aktuell</span>
      </div>
      <div v-if="software" class="card table-wrap"><table>
        <thead><tr><th>Name</th><th>Version</th><th>Update</th><th>Hersteller</th><th>Installiert</th><th class="right">Größe</th><th>{{ isWin ? 'Bereich' : 'Quelle' }}</th></tr></thead>
        <tr v-for="i in swItems" :key="`${i.source}|${i.name}|${i.version}`">
          <td><strong>{{ i.name }}</strong><div v-if="i.description" class="muted small">{{ i.description }}</div></td>
          <td class="mono small">{{ i.version || '–' }}</td>
          <td class="nowrap"><template v-if="i.update">
            <span class="badge" :class="i.update.security ? 'crit' : 'warn'" :title="i.update.security ? 'Sicherheitsupdate' : `über ${i.update.via}`">{{ i.update.version || 'neu' }}</span>
            <button class="sm" :disabled="busy === 'sw-update'" @click="updateSoftware([i])">Aktualisieren</button></template>
            <span v-else class="muted small">–</span></td>
          <td class="small">{{ i.publisher || '–' }}</td>
          <td class="small nowrap">{{ swDate(i.installed) }}</td>
          <td class="small nowrap right">{{ i.size ? bytes(i.size) : '–' }}</td>
          <td class="small muted">{{ i.source }}</td>
        </tr>
        <tr v-if="!swItems.length"><td colspan="7" class="empty">Keine Programme gefunden</td></tr>
      </table></div>
      <p v-if="software && isWin" class="muted small">Programme wie in „Programme und Features“. Für Benutzer installierte Programme erscheinen nur bei angemeldeten Benutzern.
        Updates kommen aus winget und werden als SYSTEM installiert; Programme, die winget nicht kennt, zeigen kein Update.</p>
      <p v-else-if="software" class="muted small">Paket-Updates (apt/dnf) aus der stündlichen Prüfung des Agents, Snap und Flatpak live abgefragt.</p>
    </template>

    <template v-if="tab === 'services'">
      <div class="row mb">
        <button :disabled="busy === 'services'" @click="loadServices"><span v-if="busy === 'services'" class="spin"></span>Dienste laden</button>
        <input v-model="svcFilter" placeholder="Filter" style="max-width:220px" />
        <label class="check"><input v-model="svcFailedOnly" type="checkbox" /> nur fehlgeschlagene</label>
      </div>
      <div v-if="services.length" class="card table-wrap"><table>
        <thead><tr><th>{{ isWin ? 'Dienst' : 'Unit' }}</th><th>Status</th><th>{{ isWin ? 'Anzeigename' : 'Beschreibung' }}</th><th></th></tr></thead>
        <tr v-for="s in filteredServices" :key="s.unit">
          <td class="mono small">{{ s.unit }}</td>
          <td><span class="badge" :class="s.active === 'active' ? 'ok' : s.active === 'failed' ? 'crit' : ''">{{ isWin ? s.sub : `${s.active} / ${s.sub}` }}</span>
            <span v-if="isWin" class="muted small"> {{ s.load }}</span></td>
          <td class="small muted">{{ s.description }}</td>
          <td class="right nowrap">
            <button class="sm" @click="svc(s, 'status')">Status</button>
            <button class="sm" @click="svc(s, 'restart')">Restart</button>
            <button v-if="s.active === 'active'" class="sm danger" @click="svc(s, 'stop')">Stop</button>
            <button v-else class="sm" @click="svc(s, 'start')">Start</button>
          </td>
        </tr>
      </table></div>
    </template>

    <!-- LOGS -->
    <template v-if="tab === 'logs'">
      <div class="row mb">
        <select v-if="isWin" v-model="journal.unit" style="width:auto"><option value="">System + Anwendung</option><option>System</option>
          <option>Application</option><option>Security</option><option>Setup</option><option>Microsoft-Windows-PowerShell/Operational</option></select>
        <input v-else v-model="journal.unit" placeholder="Unit (optional, z.B. nginx)" style="max-width:240px" />
        <select v-model="journal.priority" style="width:auto"><option value="">Alle Prioritäten</option><option value="3">Fehler+</option><option value="4">Warnungen+</option></select>
        <select v-model.number="journal.lines" style="width:auto"><option :value="100">100</option><option :value="200">200</option><option :value="1000">1000</option></select>
        <button class="primary" :disabled="busy === 'journal'" @click="loadJournal"><span v-if="busy === 'journal'" class="spin"></span>Laden</button>
      </div>
      <pre v-if="journalOut" style="max-height:70vh">{{ journalOut }}</pre>
    </template>

    <!-- UPDATES -->
    <template v-if="tab === 'updates'">
      <div class="row mb">
        <button @click="updates('refresh')">{{ isWin ? 'Nach Updates suchen' : 'Paketlisten aktualisieren' }}</button>
        <button class="primary" @click="updates('upgrade')">Alle Updates installieren</button>
        <button @click="updates('security')">Nur Sicherheitsupdates</button>
        <button v-if="can('admin')" class="danger" @click="updates('reboot')">Neustart (in 1 min)</button>
      </div>
      <div v-if="host.is_self" class="card mb" style="border-color:var(--info)">
        <strong>Auf diesem Host läuft der IT-Manager selbst.</strong> Bei Läufen von hier werden Dienste nach Bibliotheks-Updates nicht automatisch
        neu gestartet (needrestart ausgesetzt) – das hatte z.B. die Netzwerkkonfiguration neu geladen. Wird Docker mit aktualisiert, sind die
        Container kurz weg; der Lauf wird danach weiter verfolgt.
      </div>
      <div class="card">
        <h2>{{ snap.updates?.count ?? '?' }} ausstehende Pakete <span v-if="snap.updates?.reboot_required" class="badge crit">Neustart erforderlich</span></h2>
        <p v-if="isWin" class="hint">Windows Update wird alle 2 Stunden im Hintergrund durchsucht (geplante Aufgabe als SYSTEM)<template v-if="snap.updates?.scanned">,
          zuletzt {{ dayTitle(snap.updates.scanned) }}</template>. Installation läuft ebenfalls als SYSTEM – auch wenn die SSH-Verbindung abreißt.
          <span v-if="snap.updates?.scan_error" style="color:var(--crit)"> Letzte Suche fehlgeschlagen: {{ snap.updates.scan_error }}</span></p>
        <p v-else class="hint">Der Agent prüft stündlich und nach jeder Paketänderung. Nach „Paketlisten aktualisieren“ erscheinen neue Updates mit der nächsten Prüfung.
          Release-Daten stammen aus dem Changelog des Pakets und werden nach und nach im Hintergrund ermittelt (nicht jede Paketquelle stellt einen bereit).</p>
        <template v-if="snap.updates?.items">
          <input v-if="snap.updates.items.length > 8" v-model="updQuery" placeholder="Paket oder Quelle suchen…" style="max-width:260px" class="mb" />
          <div class="table-wrap"><table>
            <thead><tr>
              <th class="click" @click="sortBy('name')">{{ isWin ? 'Update' : 'Paket' }}{{ sortMark('name') }}</th>
              <th v-if="!isWin">Installierte Version</th><th>{{ isWin ? 'KB' : 'Neue Version' }}</th>
              <th v-if="isWin" class="click nowrap" @click="sortBy('size')">Größe{{ sortMark('size') }}</th>
              <th v-else class="click nowrap" @click="sortBy('installed')">Installiert am{{ sortMark('installed') }}</th>
              <th class="click nowrap" @click="sortBy('released')">Release neue Version{{ sortMark('released') }}</th>
              <th class="click nowrap" @click="sortBy('seen')" title="Seit wann das Update auf diesem Host angeboten wird">Verfügbar seit{{ sortMark('seen') }}</th>
              <th class="click" @click="sortBy('security')">Quelle{{ sortMark('security') }}</th>
            </tr></thead>
            <tr v-for="i in updItems" :key="i.name + i.arch">
              <td><strong :class="{ mono: !isWin }">{{ i.name }}</strong></td>
              <td v-if="!isWin" class="mono small">{{ i.current || '–' }}</td>
              <td class="mono small" style="color:var(--ok)">{{ i.new || '–' }}</td>
              <td v-if="isWin" class="small nowrap">{{ i.size ? bytes(i.size) : '–' }}</td>
              <td v-else class="small nowrap" :title="dayTitle(i.installed)">{{ day(i.installed) }}</td>
              <td class="small nowrap" :title="dayTitle(i.released)">
                <template v-if="i.released">{{ day(i.released) }}</template>
                <span v-else-if="!('released' in i)" class="muted" title="wird ermittelt">…</span>
                <span v-else class="muted" title="Paketquelle liefert keinen Changelog">–</span></td>
              <td class="small nowrap muted" :title="dayTitle(i.seen)">{{ day(i.seen) }}</td>
              <td class="small nowrap"><span v-if="i.security" class="badge crit small">Sicherheit</span> <span class="muted">{{ i.repo }}</span></td>
            </tr>
            <tr v-if="!updItems.length"><td colspan="7" class="empty">{{ updQuery ? 'Keine Treffer' : 'Keine ausstehenden Updates 🎉' }}</td></tr>
          </table></div>
          <p v-if="snap.updates.count > snap.updates.items.length" class="hint">Angezeigt: {{ snap.updates.items.length }} von {{ snap.updates.count }}.</p>
        </template>
        <template v-else>
          <p class="hint">Details (Versionen, Daten) liefert der Agent ab Version 1.3 – er aktualisiert sich automatisch.</p>
          <div class="row"><span v-for="p in snap.updates?.packages" :key="p" class="tag mono">{{ p }}</span></div>
        </template>
      </div>
    </template>

    <!-- EXEC -->
    <template v-if="tab === 'exec'">
      <div class="card">
        <div class="form">
          <textarea v-model="execCmd.command" class="code" style="min-height:100px"
            :placeholder="isWin ? 'z.B. Get-Volume; Get-Service | Where-Object Status -eq Stopped' : 'z.B. df -h; free -m'" @keydown.ctrl.enter="exec"></textarea>
          <div class="row"><label v-if="!isWin" class="check"><input v-model="execCmd.sudo" type="checkbox" /> sudo</label>
            <button class="primary" :disabled="busy === 'exec' || !execCmd.command" @click="exec"><span v-if="busy === 'exec'" class="spin"></span>Ausführen (Strg+Enter)</button></div>
        </div>
        <div v-if="execOut" class="col mt">
          <span class="badge" :class="execOut.exit === 0 ? 'ok' : 'crit'">Exit {{ execOut.exit }}</span>
          <pre v-if="execOut.stdout">{{ execOut.stdout }}</pre>
          <pre v-if="execOut.stderr" style="color:var(--crit)">{{ execOut.stderr }}</pre>
        </div>
      </div>
    </template>

    <!-- TERMINAL -->
    <template v-if="tab === 'terminal'"><Terminal :host-id="id" /></template>
    <HyperVView v-if="tab === 'hyperv'" :host="host" />
    <RemoteDesktop v-if="tab === 'desktop' && desk" :key="JSON.stringify(desk)" :host="host" :cfg="desk" @settings="tab = 'settings'" />

    <!-- SETTINGS -->
    <template v-if="tab === 'settings' && form">
      <div class="grid g2">
        <div class="card">
          <h2>Host</h2>
          <form class="form two" @submit.prevent="saveHost">
            <label class="field"><span>Name</span><input v-model="form.name" /></label>
            <label class="field"><span>Adresse</span><input v-model="form.address" />
              <span v-if="host.transport === 'agent'" class="hint">Nur zur Anzeige und für Port-Zuordnung/Fernsteuerung – die Verbindung baut der Agent
                selbst zum IT-Manager auf. Nach einer IP-Änderung muss der Host die Server-URL weiterhin erreichen (Gateway, DNS, Firewall).</span></label>
            <label class="field"><span>Port</span><input v-model.number="form.port" type="number" /></label>
            <label class="field"><span>Betriebssystem</span><select v-model="form.platform"><option value="auto">automatisch erkennen</option>
              <option value="linux">Linux</option><option value="windows">Windows</option></select></label>
            <label class="field"><span>SSH-Zugang</span><select v-model="form.credential_id"><option :value="null">–</option>
              <option v-for="c in credentials" :key="c.id" :value="c.id">{{ c.name }} ({{ c.username }})</option></select></label>
            <CustomerSelect v-model="form.customer_id" />
            <label class="field full"><span>Untertitel</span><input v-model="form.subtitle" maxlength="200" placeholder="z.B. Empfang – Frau Müller" /></label>
            <label class="field full"><span>Tags</span><TagInput v-model="form.tags" /></label>
            <label class="field full"><span>Beschreibung</span><input v-model="form.description" /></label>
            <label class="field full"><span>Monitoring</span><select v-model="form.monitor_mode">
              <option v-if="host.agent_installed" value="agent">Agent</option><option value="ssh">SSH-Polling</option><option value="none">Keins</option></select></label>
            <div class="full row"><button class="primary">Speichern</button><button type="button" :disabled="busy === 'test'" @click="test"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button></div>
          </form>
        </div>
        <div class="col" style="gap:16px">
          <div v-if="host.transport === 'agent' && !host.credential_id" class="card">
            <h2>Monitoring-Agent</h2>
            <p class="small">Per Registrierungs-Token installiert · Version {{ host.agent_version || '?' }}. Der Agent aktualisiert sich selbst.
              Entfernen auf dem Host: <code>systemctl disable --now itm-agent</code></p>
          </div>
          <div v-if="isWin && host.transport === 'agent'" class="card">
            <h2>Agent-Typ</h2>
            <p v-if="snap.agent === 'service'" class="small">Läuft als Windows-Dienst <code>ITManagerAgent</code> (kompiliert, kein PowerShell-Skript) · Version {{ host.agent_version }}.</p>
            <template v-else>
              <p class="muted small">Läuft derzeit als PowerShell-Skript (geplante Aufgabe). Der Dienst ist ein kompiliertes Programm –
                einfacher im Virenschutz freizugeben und robuster. Die Umstellung nutzt die vorhandene Registrierung; der PowerShell-Agent läuft weiter, bis der Dienst meldet.</p>
              <div class="row">
                <button :disabled="busy === 'svc'" @click="toService(true)"><span v-if="busy === 'svc'" class="spin"></span>Testen (nichts ändern)</button>
                <button class="primary" :disabled="busy === 'svc'" @click="toService(false)">Auf Dienst umstellen</button>
              </div>
            </template>
          </div>
          <div v-else class="card">
            <h2>Monitoring-Agent</h2>
            <p v-if="isWin" class="muted small">Der Windows-Agent (PowerShell, ohne Zusatzsoftware) liefert alle 10 s Live-Metriken, Dienst- und Updatestatus.
              Installation per SSH als geplante Aufgabe <code>\ITManager\Agent</code> (läuft als SYSTEM, startet mit Windows, aktualisiert sich selbst).</p>
            <p v-else class="muted small">Der Agent (Python, ohne Abhängigkeiten) liefert alle 10 s Live-Metriken, Docker- und Dienststatus. Installation per SSH als systemd-Dienst.</p>
            <p v-if="host.agent_installed" class="small">Installiert · Version {{ host.agent_version || '?' }}</p>
            <div class="row">
              <button class="primary" :disabled="busy === 'agent'" @click="installAgent"><span v-if="busy === 'agent'" class="spin"></span>{{ host.agent_installed ? 'Neu installieren / aktualisieren' : 'Agent installieren' }}</button>
              <button v-if="host.agent_installed" class="danger" :disabled="busy === 'agent'" @click="uninstallAgent">Deinstallieren</button>
            </div>
          </div>
          <div class="card">
            <h2>Verbindung für Befehle</h2>
            <div class="row mb">
              <label class="check"><input type="radio" :checked="host.transport !== 'agent'" @change="setAccess({ transport: 'ssh' })" /> SSH (Server → Host)</label>
              <label class="check" :style="{ opacity: host.agent_installed ? 1 : .5 }"><input type="radio" :checked="host.transport === 'agent'"
                :disabled="!host.agent_installed" @change="setAccess({ transport: 'agent' })" /> Agent-Kanal (Host → Server)</label>
            </div>
            <p class="small">Agent-Kanal: <span class="badge" :class="host.agent_connected ? 'ok' : ''">{{ host.agent_connected ? 'verbunden' : 'nicht verbunden' }}</span>
              <span v-if="host.agent_version" class="muted"> · Agent {{ host.agent_version }}</span></p>
            <label class="check"><input type="checkbox" :checked="host.monitor_only" @change="setAccess({ monitor_only: $event.target.checked })" />
              Nur-Monitoring – keine Befehle an diesen Host senden</label>
            <p class="hint">Über den Agent-Kanal laufen Updates, Skripte, Dienste, Logs, Docker, Checks, Backups, Zertifikate und das Terminal –
              ohne offenen SSH-Port. Der Agent führt Befehle als root aus.</p>
          </div>
          <div class="card">
            <h2>Proxmox VE</h2>
            <p class="muted small">Ist dieser Host ein Proxmox-Server, zeigt der Reiter „Proxmox“ Nodes, VMs & Container (mit Start/Stopp), Storages,
              Backups, SMART und Updates über die Proxmox-API.{{ host.transport === 'agent' ? ' Die API wird über den Agent-Kanal angesprochen.' : '' }}</p>
            <div class="row">
              <button :class="pve ? '' : 'primary'" @click="openPve">{{ pve ? 'API-Zugang ändern' : 'Proxmox-API einrichten' }}</button>
              <button v-if="pve" class="danger" @click="removePve">Entfernen</button>
              <span v-if="pve" class="badge" :class="pve.proxmox?.api_ok ? 'ok' : 'crit'" :title="pve.proxmox?.api_error">{{ pve.proxmox?.api_ok ? 'verbunden' : 'API-Fehler' }}</span>
            </div>
          </div>
          <DesktopSettings :host="host" @saved="deskSaved" />
          <div class="card">
            <h2>UniFi Network</h2>
            <p class="muted small">Läuft auf diesem Host die UniFi-Network-Anwendung (z.B. Docker/Linux), erscheint jede verbundene Site als eigener Reiter.</p>
            <div v-for="u in unifis" :key="u.id" class="row small mb">
              <span class="badge" :class="u.unifi?.api_ok ? 'ok' : 'crit'" :title="u.unifi?.api_error">{{ u.unifi?.site || u.name }}</span>
              <button class="sm" @click="unifiForm = { device: u }">Bearbeiten</button>
              <button class="sm danger" @click="removeUnifi(u)">✕</button>
            </div>
            <button :class="unifis.length ? '' : 'primary'" @click="unifiForm = { preset: true }">{{ unifis.length ? '+ weitere Site' : 'UniFi-Site verbinden' }}</button>
          </div>
          <div v-if="host.transport !== 'agent'" class="card">
            <h2>SSH</h2>
            <p class="small">Host-Key: <span class="mono">{{ host.host_key || 'noch nicht bekannt' }}</span></p>
            <div class="row">
              <button @click="resetKey">Host-Key zurücksetzen</button>
              <button @click="boot = { username: 'root', password: '' }">Schlüssel per Passwort hinterlegen</button>
            </div>
          </div>
          <div class="card"><h2>Gefahrenzone</h2><button class="danger" @click="remove">Host löschen</button></div>
        </div>
      </div>
    </template>

    <DeviceForm v-if="unifiForm" :device="unifiForm.device" :preset="unifiForm.preset ? 'unifi' : undefined"
      :preset-host="unifiForm.preset ? host : undefined" @close="unifiForm = null" @saved="unifiSaved" />
    <Modal v-if="pveForm" title="Proxmox-API" @close="pveForm = null">
      <form class="form" @submit.prevent="savePve">
        <label v-if="pveTargets.length" class="field"><span>Aus Zertifikats-Verteilziel übernehmen (optional)</span>
          <select v-model="pveForm.pve_from_target"><option :value="null">– nein, manuell –</option>
            <option v-for="t in pveTargets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.url }}, {{ t.token_id }})</option></select></label>
        <template v-if="!pveForm.pve_from_target">
          <label class="field"><span>URL</span><input v-model="pveForm.pve_url" class="mono" /></label>
          <label class="field"><span>API-Token-ID</span><input v-model="pveForm.pve_token_id" class="mono" placeholder="monitoring@pve!itm" /></label>
          <label class="field"><span>Token-Secret{{ pveForm.has_secret ? ' (leer = unverändert)' : '' }}</span>
            <input v-model="pveForm.pve_token_secret" type="password" autocomplete="new-password" /></label>
          <label class="check"><input v-model="pveForm.pve_verify_tls" type="checkbox" /> TLS-Zertifikat prüfen</label>
        </template>
        <PveClusterFields :form="pveForm" :hosts="pveHosts" />
        <p class="hint">In Proxmox: <em>Rechenzentrum → Berechtigungen → API-Token</em>. Lesend genügt die Rolle <strong>PVEAuditor</strong> auf „/“;
          für VM-Aktionen zusätzlich <strong>VM.PowerMgmt</strong>, für die Update-Liste <strong>Sys.Modify</strong>.</p>
      </form>
      <template #foot><button @click="pveForm = null">Abbrechen</button>
        <button class="primary" :disabled="busy === 'pve'" @click="savePve"><span v-if="busy === 'pve'" class="spin"></span>Speichern</button></template>
    </Modal>
    <Modal v-if="output" :title="output.title" size="xwide" @close="output = null"><pre style="max-height:70vh">{{ output.text }}</pre></Modal>
    <Modal v-if="boot" title="Öffentlichen Schlüssel hinterlegen" @close="boot = null">
      <p class="muted small">Einmaliger Login mit Passwort, um den Schlüssel des zugewiesenen SSH-Zugangs in <code>authorized_keys</code> einzutragen
        (Windows-Administratoren: <code>C:\ProgramData\ssh\administrators_authorized_keys</code>, inkl. passender Rechte). Das Passwort wird nicht gespeichert.</p>
      <div class="form">
        <label class="field"><span>Benutzer</span><input v-model="boot.username" /></label>
        <label class="field"><span>Passwort</span><input v-model="boot.password" type="password" /></label>
      </div>
      <template #foot><button @click="boot = null">Abbrechen</button><button class="primary" :disabled="busy === 'boot'" @click="bootstrap">Hinterlegen</button></template>
    </Modal>
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>

<style scoped>
.host-sub { flex-basis: 100%; margin-top: -8px; }
.host-sub.editable { cursor: pointer; }
.host-sub .pen { visibility: hidden; margin-left: 6px; }
.host-sub.editable:hover .pen { visibility: visible; }

/* compact overview */
.ov-metric { display: flex; flex-direction: column; }
.ov-metric .value { margin-top: 0; }
.ov-spark { margin: 4px 0 2px; }
.ov-tiles { grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; }
.ov-tile { padding: 11px 14px; }
.ov-tile .t-label { font-size: 11px; letter-spacing: .03em; text-transform: uppercase; color: var(--muted); }
.ov-tile .t-value { font-size: 15px; font-weight: 600; margin-top: 3px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ov-tile .t-sub { font-size: 12px; color: var(--muted); margin-top: 1px; min-height: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hicon { color: var(--accent); margin-right: 7px; vertical-align: -3px; flex: none; }
h3 .hicon { vertical-align: -2px; opacity: .9; }
.info-sections { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 18px 32px; }
.info-sections section h3 { margin: 0 0 8px; font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); border-bottom: 1px solid var(--border); padding-bottom: 5px; }
.info-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 10px 20px; }
.info-grid .kv { display: flex; flex-direction: column; gap: 2px; font-size: 13px; min-width: 0; }
.info-grid .kv.wide { grid-column: 1 / -1; }
.info-grid .kv .k { color: var(--muted); font-size: 11px; white-space: nowrap; }
.info-grid .kv .v { font-weight: 500; overflow-wrap: anywhere; display: flex; gap: 4px; flex-wrap: wrap; }
</style>
