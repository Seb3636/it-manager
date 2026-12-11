<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, on, store, toast } from '../store'
import { ago, bytes, dt, duration, fmtValue, level, rate, speed } from '../../src/utils'
import MetricChart from '../../src/components/MetricChart.vue'
import Modal from '../components/Modal.vue'
import Terminal from '../components/Terminal.vue'
import RemoteDesktop from '../components/RemoteDesktop.vue'
import HostReports from '../components/HostReports.vue'
import ConnectedTo from '../components/ConnectedTo.vue'

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const host = ref(null)
const metrics = ref([])
const nics = ref([])
const hours = ref(6)
// Auslastungs-Serien: GPU nur zeigen, wenn der Host dafür Messwerte hat
const loadSeries = computed(() => {
  const s = [{ key: 'cpu', label: 'CPU', color: '#60a5fa' }, { key: 'mem', label: 'RAM', color: '#34d399' },
             { key: 'disk', label: 'Disk', color: '#fbbf24' }]
  if (metrics.value.some(m => m.gpu != null)) s.push({ key: 'gpu', label: 'GPU', color: '#f472b6' })
  return s
})
const loading = ref(true)
let timer, off

async function loadHost() {
  try { host.value = await get(`/hosts/${id}`) } finally { loading.value = false }
}
async function loadNics() { nics.value = await get(`/hosts/${id}/nics`, { silent: true }).catch(() => []) }
async function loadMetrics() {
  try { metrics.value = await get(`/hosts/${id}/metrics?hours=${hours.value}`) } catch { metrics.value = [] }
}
function setRange(h) { hours.value = h; loadMetrics() }

onMounted(() => {
  loadHost(); loadMetrics(); loadChecks(); loadNics()
  timer = setInterval(() => { loadHost(); loadMetrics(); loadNics() }, 60000)
  off = on('host', d => { if (d.id === id) { host.value = { ...host.value, ...d }; loadNics() } })
  offCheck = on('check', () => { loadChecks(); if (checkOpen.value) reloadOpen() })
})
onUnmounted(() => { clearInterval(timer); clearTimeout(runTimer); off && off(); offCheck && offCheck() })

// ---- custom checks ----
const checkRows = ref([])
const checkOpen = ref(null)
const checkHist = ref([])
const checkEvents = ref([])
const checkHours = ref(24)
let offCheck
const CHECK_STATUS = { ok: 'OK', warn: 'Warnung', crit: 'Kritisch', unknown: 'Unbekannt', pending: 'ausstehend' }
async function loadChecks() { checkRows.value = await get(`/hosts/${id}/checks`, { silent: true }).catch(() => []) }
async function runChecks() {
  setBusy('checks', true)
  try { checkRows.value = await post(`/hosts/${id}/checks/run`) } catch {} finally { setBusy('checks', false) }
}
async function loadHist() { checkHist.value = await get(`/hosts/${id}/checks/${checkOpen.value}/history?hours=${checkHours.value}`).catch(() => []) }
async function loadEvents() { checkEvents.value = await get(`/hosts/${id}/checks/${checkOpen.value}/events`).catch(() => []) }
function reloadOpen() { const r = checkRows.value.find(x => x.check_id === checkOpen.value); r?.type === 'trigger' ? loadEvents() : loadHist() }
function toggleHist(r) { checkOpen.value = checkOpen.value === r.check_id ? null : r.check_id; if (checkOpen.value) reloadOpen() }
function setCheckHours(h) { checkHours.value = h; if (checkOpen.value) loadHist() }
const checkCounts = computed(() => checkRows.value.reduce((a, r) => ({ ...a, [r.status]: (a[r.status] || 0) + 1 }), {}))
const histUptime = computed(() => checkHist.value.length ? Math.round(checkHist.value.filter(h => h.status === 'ok').length / checkHist.value.length * 1000) / 10 : null)
const checkDot = s => (['ok', 'warn', 'crit'].includes(s) ? s : '')

const snap = computed(() => host.value?.snapshot || {})
const disks = computed(() => (snap.value.disks || []).filter(d => d.percent != null))
const containers = computed(() => (snap.value.docker?.containers || []))
const updates = computed(() => (snap.value.updates?.items || []))
const failed = computed(() => (snap.value.failed_units || []))
const mem = computed(() => snap.value.mem || {})
const uptimeSec = computed(() => host.value?.uptime ?? snap.value.uptime ?? null)
const bootDate = computed(() => uptimeSec.value ? Date.now() - uptimeSec.value * 1000 : null)
const users = computed(() => { const u = snap.value.users; return (Array.isArray(u) ? u : u ? [u] : []).filter(x => x?.name) })
const KIND = { wayland: 'Desktop', x11: 'Desktop', console: 'lokal', ssh: 'SSH', remote: 'Remotedesktop' }
const sinceDur = ts => ts ? duration(Date.now() / 1000 - ts) : ''

const PCT = v => (v == null ? '–' : Math.round(v) + '%')
const RATE = v => rate(v)
const platIcon = h => h?.proxmox ? '▦' : h?.platform === 'windows' ? '🪟' : h?.platform === 'linux' ? '🐧' : '▤'

// ---- live actions (operator) ----
const busy = ref({})
const setBusy = (k, v) => { busy.value = { ...busy.value, [k]: v } }
const logsModal = ref(null)   // { name, loading, text }

async function containerAction(c, action) {
  const past = { start: 'gestartet', stop: 'gestoppt', restart: 'neu gestartet' }[action]
  const inf = { start: 'starten', stop: 'stoppen', restart: 'neu starten' }[action]
  if ((action === 'stop' || action === 'restart') && !confirm(`Container „${c.name}“ wirklich ${inf}?`)) return
  const k = 'c:' + c.name
  setBusy(k, true)
  try {
    const r = await post(`/hosts/${id}/docker/${encodeURIComponent(c.name)}/${action}`)
    if (r.exit === 0 || r.exit == null) { toast(`Container „${c.name}“ ${past}`, 'success'); loadHost() }
    else toast(r.stderr || r.stdout || `Aktion fehlgeschlagen (Exit ${r.exit})`, 'error')
  } catch {} finally { setBusy(k, false) }
}
async function showLogs(c) {
  logsModal.value = { name: c.name, loading: true, text: '' }
  try {
    const r = await get(`/hosts/${id}/docker/${encodeURIComponent(c.name)}/logs?tail=300`)
    logsModal.value = { name: c.name, loading: false, text: (r.stdout || r.stderr || '(keine Ausgabe)') }
  } catch { logsModal.value = null }
}
const SVC_VERB = { start: ['starten', 'gestartet'], stop: ['stoppen', 'gestoppt'], restart: ['neu starten', 'neu gestartet'], reload: ['neu laden', 'neu geladen'] }
async function serviceAction(unit, action) {
  const name = unit.unit || unit.name || unit
  const [inf, past] = SVC_VERB[action] || [action, action]
  if ((action === 'stop' || action === 'restart') && !confirm(`Dienst „${name}“ wirklich ${inf}?`)) return
  const k = 's:' + name
  setBusy(k, true)
  try {
    const r = await post(`/hosts/${id}/services/${encodeURIComponent(name)}/${action}`)
    if (r.exit === 0 || r.exit == null) { toast(`Dienst „${name}“ ${past}`, 'success'); loadHost(); if (svc.value?.open) loadServices() }
    else toast(r.stderr || r.stdout || `Fehlgeschlagen (Exit ${r.exit})`, 'error')
  } catch {} finally { setBusy(k, false) }
}

// ---- compose projects (operator) ----
const NO_PROJECT = '— ohne Compose —'
const projects = computed(() => {
  const g = {}
  for (const c of containers.value) (g[c.project || NO_PROJECT] ||= []).push(c)
  // real compose projects first (alphabetical), the loose group always last
  return Object.entries(g).sort(([a], [b]) =>
    a === NO_PROJECT ? 1 : b === NO_PROJECT ? -1 : a.localeCompare(b))
})
// Container-Karten: nicht-grüne (gestoppt=0, ungesund=1) nach oben; je Karte erst 6 zeigen, Rest aufklappen
const C_LIMIT = 6
const cRank = c => c.state === 'running' ? (c.health === 'unhealthy' ? 1 : 2) : 0
const cSorted = list => [...list].sort((a, b) => cRank(a) - cRank(b))
const cExpand = ref(new Set())
function toggleCExpand(p) { const s = new Set(cExpand.value); s.has(p) ? s.delete(p) : s.add(p); cExpand.value = s }
const cShown = (p, list) => { const s = cSorted(list); return cExpand.value.has(p) ? s : s.slice(0, C_LIMIT) }
// Checks-Karte: Probleme (crit, warn, unknown, pending) nach oben; erst 6 zeigen, Rest aufklappen
const CHECK_RANK = { crit: 0, warn: 1, unknown: 2, pending: 3, ok: 4 }
const checkRowsSorted = computed(() => [...checkRows.value].sort((a, b) => (CHECK_RANK[a.status] ?? 9) - (CHECK_RANK[b.status] ?? 9)))
const checksExpanded = ref(false)
const checkShown = computed(() => checksExpanded.value ? checkRowsSorted.value : checkRowsSorted.value.slice(0, C_LIMIT))
const CMP_VERB = { restart: ['neu starten', 'Neustart läuft'], up: ['hochfahren (up -d)', 'Starte'], down: ['herunterfahren (down)', 'Fahre herunter'] }
const runModal = ref(null)   // { id, title, loading, status, result }
async function composeAction(project, action) {
  const [inf] = CMP_VERB[action] || [action]
  if (!confirm(`Compose-Projekt „${project}“ wirklich ${inf}?`)) return
  const k = 'p:' + project
  setBusy(k, true)
  try {
    const r = await post(`/hosts/${id}/docker/compose/${encodeURIComponent(project)}/${action}`)
    runModal.value = { id: r.run_id, title: `${project} · ${action}`, kind: 'Compose', loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {} finally { setBusy(k, false) }
}
let runTimer
async function pollRun(rid) {
  if (!runModal.value || runModal.value.id !== rid) return
  try {
    const r = await get(`/runs/${rid}`, { silent: true })
    if (!runModal.value || runModal.value.id !== rid) return
    const res = Object.values(r.results || {})[0] || null
    runModal.value = { ...runModal.value, loading: false, status: r.status, result: res }
    if (r.status === 'running' || r.status === 'queued') {
      runTimer = setTimeout(() => pollRun(rid), 1500)
    } else {
      loadHost()   // container states changed
      if (r.status === 'success') toast(`Compose „${runModal.value.title}“ fertig`, 'success')
    }
  } catch { runTimer = setTimeout(() => pollRun(rid), 2500) }
}
function closeRun() { clearTimeout(runTimer); runModal.value = null }

// ---- quick action: run a saved script on this host (operator) ----
const scriptPicker = ref(null)   // { loading, list, q }
async function openScripts() {
  scriptPicker.value = { loading: true, list: [], q: '', mode: 'script', command: '', sudo: false }
  try { const list = await get('/scripts'); scriptPicker.value = { ...scriptPicker.value, loading: false, list } }
  catch { scriptPicker.value = null }
}
const scriptsFiltered = computed(() => {
  if (!scriptPicker.value) return []
  const t = (scriptPicker.value.q || '').toLowerCase().trim()
  return t ? scriptPicker.value.list.filter(s => `${s.name} ${s.description || ''}`.toLowerCase().includes(t)) : scriptPicker.value.list
})
async function runScript(s) {
  if (!confirm(`Skript „${s.name}“ auf „${host.value.name}“ ausführen?${s.sudo ? '\n\nLäuft mit erhöhten Rechten (sudo).' : ''}`)) return
  setBusy('script', true)
  try {
    const r = await post(`/scripts/${s.id}/run`, { host_ids: [id] })
    scriptPicker.value = null
    runModal.value = { id: r.run_id, title: `${s.name} @ ${host.value.name}`, kind: 'Skript', loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {} finally { setBusy('script', false) }
}
async function runCommand() {
  const cmd = (scriptPicker.value?.command || '').trim()
  if (!cmd) return
  if (!confirm(`Befehl auf „${host.value.name}“ ausführen?\n\n${cmd}${scriptPicker.value.sudo ? '\n\n(mit erhöhten Rechten / sudo)' : ''}`)) return
  setBusy('script', true)
  try {
    const r = await post('/commands/run', { host_ids: [id], command: cmd, sudo: scriptPicker.value.sudo })
    scriptPicker.value = null
    runModal.value = { id: r.run_id, title: `$ ${cmd.slice(0, 60)} @ ${host.value.name}`, kind: 'Befehl', loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {} finally { setBusy('script', false) }
}

// ---- web terminal (operator) ----
const termOpen = ref(false)

// ---- remote desktop / screen access (admin) ----
const deskOpen = ref(false)
const deskCfg = ref(null)
async function openDesktop() {
  try { deskCfg.value = await get(`/hosts/${id}/desktop`); deskOpen.value = true }
  catch {}
}

// ---- full services browser (operator) ----
const svc = ref(null)   // { open, loading, list, q }
async function openServices() { svc.value = { open: true, loading: true, list: [], q: '' }; loadServices() }
async function loadServices() {
  try { const list = await get(`/hosts/${id}/services`); svc.value = { ...svc.value, loading: false, list } }
  catch { svc.value = { ...svc.value, loading: false, list: [] } }
}
const svcFiltered = computed(() => {
  if (!svc.value) return []
  const t = (svc.value.q || '').toLowerCase().trim()
  return t ? svc.value.list.filter(s => `${s.unit} ${s.description || ''}`.toLowerCase().includes(t)) : svc.value.list
})
const svcDot = s => s.active === 'active' ? 'ok' : s.active === 'failed' ? 'crit' : ''

const isWin = computed(() => host.value?.platform === 'windows')
const cpuShort = computed(() => (snap.value.cpu_model || '').replace(/\((R|TM)\)/g, '').replace(/\s+CPU/i, '').replace(/\s+/g, ' ').trim())
const agentKind = computed(() => snap.value.agent === 'service' ? 'Dienst' : host.value?.transport === 'agent' ? 'Skript' : null)
const monMode = computed(() => { const m = host.value?.monitor_mode; return m === 'agent' ? 'Agent' : m === 'ssh' ? 'SSH-Polling' : 'kein Monitoring' })
// hardware details (the PowerShell agent turns a one-element list into an object – normalise to an array)
const asArray = v => Array.isArray(v) ? v : (v && typeof v === 'object' ? [v] : [])
const pdisks = computed(() => asArray(snap.value.pdisks))
const gpus = computed(() => asArray(snap.value.gpus))
const MEDIA_LABEL = { SSD: 'SSD', HDD: 'HDD', SCM: 'NVMe/SCM' }
const HEALTH_LABEL = { ok: 'gesund', warn: 'Warnung', crit: 'kritisch' }
function gpuMem(g) {
  if (g.mem_total && g.mem_total >= 512 * 1048576) return `${bytes(g.mem_used || 0)} / ${bytes(g.mem_total)}`
  if (g.shared_used) return `geteilt ${bytes(g.shared_used)}`
  return g.mem_used ? bytes(g.mem_used) : ''
}

// ---- Veeam backup (read-only) ----
const veeam = computed(() => host.value?.veeam || {})
const veeamJobs = computed(() => veeam.value.data?.jobs || [])
const veeamShow = computed(() => !!veeam.value.installed || veeamJobs.value.length)
const VEEAM_DOT = { success: 'ok', warning: 'warn', failed: 'crit', none: '', running: '' }
const VEEAM_LABEL = { success: 'Erfolgreich', warning: 'Warnung', failed: 'Fehler', none: '—', running: 'läuft' }
const veeamDot = r => VEEAM_DOT[(r || '').toLowerCase()] ?? ''
const veeamLabel = r => VEEAM_LABEL[(r || '').toLowerCase()] || r || '—'
const veeamProduct = computed(() => veeam.value.product === 'vbr' ? 'Backup & Replication' : veeam.value.product === 'agent' ? 'Agent for Windows' : '')
const veeamModal = ref(false)
function veeamDur(j) {
  if (!j.last_start || !j.last_end) return null
  const s = (new Date(j.last_end) - new Date(j.last_start)) / 1000
  return s >= 0 && s < 86400 * 30 ? duration(Math.round(s)) : null
}
function veeamSchedule(j) {
  return j.schedule || (j.continuous ? 'kontinuierlich' : j.after_job ? 'nach anderem Job' : j.enabled === false ? 'Zeitplan deaktiviert' : 'kein Zeitplan')
}
async function refreshVeeam() {
  setBusy('veeam', true)
  try { const v = await post(`/hosts/${id}/veeam/refresh`); if (host.value) host.value = { ...host.value, veeam: v }; toast('Veeam aktualisiert', 'success') }
  catch {} finally { setBusy('veeam', false) }
}

// ---- host-wide update / reboot actions (operator/admin) ----
const UPD_LABELS = { refresh: 'Paketlisten aktualisieren', upgrade: 'Alle Updates installieren', security: 'Sicherheitsupdates installieren', reboot: 'Neustart in 1 Minute' }
async function hostAction(action) {
  if (!confirm(`${UPD_LABELS[action] || action} auf „${host.value.name}“?`)) return
  setBusy('upd', true)
  try {
    const r = await post(`/hosts/actions/${action}`, { host_ids: [id] })
    runModal.value = { id: r.run_id, title: `${UPD_LABELS[action]} @ ${host.value.name}`, kind: 'Aktion', loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {} finally { setBusy('upd', false) }
}

// ---- installed software / programs (operator) ----
const swModal = ref(null)   // { loading }
const software = ref(null)
const swFilter = ref('')
const swManual = ref(true)
const swUpdOnly = ref(false)
const swHasManual = computed(() => (software.value?.items || []).some(i => i.manual !== null))
const swUpdates = computed(() => (software.value?.items || []).filter(i => i.update))
const swItems = computed(() => {
  const q = swFilter.value.trim().toLowerCase()
  return (software.value?.items || []).filter(i => swUpdOnly.value ? i.update : !(swHasManual.value && swManual.value && i.manual === false))
    .filter(i => !q || `${i.name} ${i.publisher || ''} ${i.description || ''} ${i.version || ''}`.toLowerCase().includes(q))
})
async function openSoftware() { swModal.value = { loading: !software.value }; if (!software.value) loadSoftware() }
async function loadSoftware() {
  swModal.value = { loading: true }
  try { software.value = await get(`/hosts/${id}/software`) } catch {} finally { swModal.value = { loading: false } }
}
async function updateSoftware(list) {
  const names = list.map(i => i.name)
  const what = list.length === 1 ? `„${names[0]}“ auf ${list[0].update.version}` : `${list.length} Programme`
  if (!confirm(`${what} auf ${host.value.name} aktualisieren?\n\nLäuft im Hintergrund als Lauf mit Protokoll. Laufende Programme werden dabei ggf. beendet.`)) return
  try {
    const r = await post(`/hosts/${id}/software/update`, { items: list.map(i => ({ via: i.update.via, id: i.update.id, name: i.name })) })
    swModal.value = null
    runModal.value = { id: r.run_id, title: `Update @ ${host.value.name}`, kind: 'Update', loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {}
}
function swDate(d) { return d ? new Date(d + 'T00:00:00').toLocaleDateString('de-DE') : '–' }

// ---- logs / event viewer (operator) ----
const logView = ref(null)   // { unit, lines, priority, out, loading }
function openLogs() { logView.value = { unit: '', lines: 200, priority: '', out: '', loading: false } }
async function loadJournal() {
  logView.value.loading = true
  try {
    const q = new URLSearchParams({ unit: logView.value.unit, lines: logView.value.lines, priority: logView.value.priority }).toString()
    const r = await get(`/hosts/${id}/journal?${q}`)
    logView.value = { ...logView.value, loading: false, out: (r.stdout || '') + (r.stderr || '') || '(keine Ausgabe)' }
  } catch { logView.value = { ...logView.value, loading: false } }
}

// ---- host settings (admin) ----
const settings = ref(null)   // the editable form
const creds = ref([])
async function openSettings() {
  const h = host.value
  settings.value = { name: h.name, address: h.address, port: h.port, credential_id: h.credential_id, tags: [...(h.tags || [])],
    description: h.description || '', subtitle: h.subtitle || '', monitor_mode: h.monitor_mode, platform: h.platform || 'linux', customer_id: h.customer_id }
  try { if (can('operator')) creds.value = await get('/credentials', { silent: true }) } catch {}
}
const tagDraft = ref('')
function addTag() { const t = tagDraft.value.trim(); if (t && !settings.value.tags.includes(t)) settings.value.tags.push(t); tagDraft.value = '' }
function rmTag(t) { settings.value.tags = settings.value.tags.filter(x => x !== t) }
async function saveHost() {
  try { await put(`/hosts/${id}`, settings.value); toast('Gespeichert', 'success'); settings.value = null; loadHost() } catch {}
}
async function setAccess(body) { try { await put(`/hosts/${id}/access`, body); toast('Gespeichert', 'success'); loadHost() } catch {} }
async function removeHost() {
  if (!confirm(`Host „${host.value.name}“ wirklich löschen? Verlauf, Checks, Backups-Zuordnung und offene Alarme werden entfernt.`)) return
  try { await del(`/hosts/${id}`); toast('Host gelöscht', 'success'); router.push('/hosts') } catch {}
}
</script>

<template>
  <div v-if="loading && !host" class="grid tiles"><div v-for="i in 4" :key="i" class="skeleton" style="height:120px"></div></div>

  <template v-else-if="host">
    <!-- header -->
    <div class="row wrap" style="gap:14px;margin-bottom:20px">
      <button class="icon-btn" title="Zurück" @click="router.push('/hosts')">←</button>
      <div class="avatar" style="width:46px;height:46px;border-radius:14px;font-size:22px;background:var(--surface-2);display:grid;place-items:center">{{ platIcon(host) }}</div>
      <div>
        <h2 style="margin:0;font-size:22px;letter-spacing:-.01em">{{ host.name }}</h2>
        <div class="muted" style="font-size:13.5px">{{ host.subtitle || host.os }}<template v-if="host.address"> · {{ host.address }}</template></div>
      </div>
      <span class="badge" :class="host.status === 'online' ? 'ok' : host.status === 'offline' ? 'crit' : ''" style="margin-left:6px">
        <span class="dot" :class="host.status === 'online' ? 'ok' : host.status === 'offline' ? 'crit' : ''"></span>
        {{ host.status === 'online' ? 'Online' : host.status === 'offline' ? 'Offline' : 'Unbekannt' }}
      </span>
      <span class="badge" :title="host.kind === 'client' ? 'Arbeitsplatz/Client' : 'Server'">{{ host.kind === 'client' ? '🖥 Client' : '▤ Server' }}</span>
      <div class="right row wrap" style="gap:6px">
        <span v-if="host.uptime" class="badge">⏱ {{ duration(host.uptime) }}</span>
        <span v-if="host.agent_connected" class="badge ok">Agent</span>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openScripts">▷ Skript</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openServices">⚙ Dienste</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openSoftware">▦ Programme</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openLogs">☰ {{ isWin ? 'Ereignisse' : 'Logs' }}</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="termOpen = true">▸_ Terminal</button>
        <button v-if="can('admin') && host.status === 'online' && (host.desktop?.enabled || host.desktop?.assist)" class="btn sm ghost" @click="openDesktop">🖥 Bildschirm</button>
        <button v-if="can('admin')" class="btn sm ghost" @click="openSettings">⚙ Einstellungen</button>
        <a :href="`/classic/hosts/${id}`" class="btn sm ghost">klassische Ansicht →</a>
      </div>
    </div>

    <div v-if="host.status === 'offline'" class="card" style="margin-bottom:18px">
      <div class="row"><span class="dot crit"></span><strong>Offline</strong><span class="muted">· zuletzt gesehen {{ ago(host.last_seen) }}</span></div>
      <div v-if="host.last_error" class="meta muted" style="margin-top:6px">{{ host.last_error }}</div>
    </div>

    <!-- current KPIs -->
    <div class="grid tiles" style="margin-bottom:20px">
      <div class="tile" :style="{ '--tint': level(host.cpu) === 'crit' ? 'var(--crit)' : level(host.cpu) === 'warn' ? 'var(--warn)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">◴</div><div class="muted small">{{ snap.cpu_count || '' }}<template v-if="snap.cpu_count"> Kerne</template></div></div>
        <div class="value">{{ PCT(host.cpu) }}</div><div class="label">CPU</div>
      </div>
      <div class="tile" :style="{ '--tint': level(host.mem) === 'crit' ? 'var(--crit)' : level(host.mem) === 'warn' ? 'var(--warn)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">▨</div><div class="muted small">{{ mem.total ? bytes(mem.total) : '' }}</div></div>
        <div class="value">{{ PCT(host.mem) }}</div><div class="label">Arbeitsspeicher</div>
      </div>
      <div class="tile" :style="{ '--tint': level(host.disk) === 'crit' ? 'var(--crit)' : level(host.disk) === 'warn' ? 'var(--warn)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">⛁</div></div>
        <div class="value">{{ PCT(host.disk) }}</div><div class="label">Festplatte (max)</div>
      </div>
      <div class="tile" :style="{ '--tint': 'var(--info)' }">
        <div class="tile-top"><div class="ico">⇅</div></div>
        <div class="value" style="font-size:22px;margin-top:20px">↓ {{ RATE(snap.net?.rx) }}<br>↑ {{ RATE(snap.net?.tx) }}</div>
        <div class="label">Netzwerk</div>
      </div>
      <div class="tile" :style="{ '--tint': 'var(--info)' }">
        <div class="tile-top"><div class="ico">⏱</div>
          <div v-if="snap.temp != null" class="muted small nowrap">🌡 {{ Math.round(snap.temp) }} °C</div></div>
        <div class="value" style="font-size:28px">{{ duration(uptimeSec) }}</div>
        <div class="label">Betriebszeit</div>
        <div v-if="bootDate" class="foot">seit {{ dt(bootDate) }}</div>
      </div>
    </div>

    <!-- logged-in users -->
    <div class="card" style="margin-bottom:18px">
      <div class="row wrap" style="gap:8px 18px;align-items:center">
        <span class="muted small nowrap" style="letter-spacing:.04em;text-transform:uppercase">Angemeldet</span>
        <template v-if="users.length">
          <div v-for="u in users" :key="u.name" class="row nowrap" style="gap:8px;align-items:center">
            <span class="dot ok"></span>
            <strong>{{ u.name }}</strong>
            <span class="badge">{{ KIND[u.kind] || u.kind }}</span>
            <span v-if="u.from" class="muted small nowrap">von {{ u.from }}</span>
            <span v-if="u.since" class="muted small nowrap">seit {{ sinceDur(u.since) }} · {{ dt(u.since * 1000) }}</span>
          </div>
        </template>
        <template v-else>
          <span class="dot"></span>
          <span class="muted">niemand angemeldet<template v-if="snap.last_user"> · zuletzt {{ snap.last_user.name }}<template v-if="snap.last_user.ts"> ({{ dt(snap.last_user.ts * 1000) }})</template></template></span>
        </template>
      </div>
    </div>

    <!-- charts -->
    <div class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:12px">
        <h3 style="margin:0;font-size:16px">Verlauf</h3>
        <div class="pill-picker right">
          <button v-for="h in [[1,'1 h'],[6,'6 h'],[24,'24 h'],[168,'7 Tage']]" :key="h[0]" :class="{ active: hours === h[0] }" @click="setRange(h[0])">{{ h[1] }}</button>
        </div>
      </div>
      <div v-if="!metrics.length" class="empty">Noch keine Messdaten</div>
      <div v-else class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr))">
        <div>
          <div class="muted small" style="margin-bottom:4px">Auslastung (%)</div>
          <MetricChart :data="metrics" :max="100" :format="v => Math.round(v) + '%'" :series="loadSeries" />
        </div>
        <div>
          <div class="muted small" style="margin-bottom:4px">Netzwerk</div>
          <MetricChart :data="metrics" :format="v => rate(v)"
            :series="[{ key: 'rx', label: 'Empfangen', color: '#60a5fa' }, { key: 'tx', label: 'Gesendet', color: '#a78bfa' }]" />
        </div>
      </div>
    </div>

    <div class="masonry">
      <!-- updates -->
      <div v-if="snap.updates?.count" class="card">
        <div class="row" style="margin-bottom:8px;gap:8px">
          <h3 style="margin:0;font-size:16px">Verfügbare Updates ({{ snap.updates.count }})</h3>
          <div v-if="can('operator') && host.status === 'online'" class="row wrap right" style="gap:5px">
            <button class="btn sm ghost" :disabled="busy.upd" @click="hostAction('refresh')">Prüfen</button>
            <button class="btn sm ghost" :disabled="busy.upd" @click="hostAction('security')">Sicherheit</button>
            <button class="btn sm" :disabled="busy.upd" @click="hostAction('upgrade')">Alle installieren</button>
          </div>
        </div>
        <div v-if="host.reboot_required" class="row" style="margin-bottom:8px;gap:8px">
          <span class="badge warn">Neustart erforderlich</span>
          <button v-if="can('admin') && host.status === 'online'" class="btn sm ghost" style="color:var(--crit)" :disabled="busy.upd" @click="hostAction('reboot')">Neustart (in 1 min)</button>
        </div>
        <div class="list" style="max-height:280px;overflow:auto">
          <div v-for="u in updates.slice(0, 50)" :key="u.name" class="list-row" style="padding:7px 2px">
            <div class="grow ellipsis mono small">{{ u.name }}</div>
            <span class="muted small nowrap">{{ u.new || '' }}</span>
          </div>
        </div>
      </div>

      <!-- failed services -->
      <div v-if="failed.length" class="card">
        <h3 style="margin:0 0 8px;font-size:16px">Fehlgeschlagene Dienste</h3>
        <div class="list">
          <div v-for="u in failed" :key="u.name || u" class="list-row" style="padding:7px 2px">
            <span class="dot crit"></span><div class="grow ellipsis mono small">{{ u.name || u }}</div>
            <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost nowrap" :disabled="busy['s:'+(u.name || u)]" @click="serviceAction(u, 'restart')">Neu starten</button>
          </div>
        </div>
      </div>

      <!-- Veeam backup (read-only) -->
      <div v-if="veeamShow" class="card link" style="cursor:pointer" title="Details anzeigen" @click="veeamModal = true">
        <div class="row" style="margin-bottom:8px;gap:8px;align-items:center;flex-wrap:wrap">
          <h3 style="margin:0;font-size:16px">Veeam-Backup</h3>
          <span v-if="veeamProduct" class="badge info">{{ veeamProduct }}</span>
          <span class="muted small nowrap" style="margin-left:auto">Details →</span>
          <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost nowrap" :disabled="busy.veeam" @click.stop="refreshVeeam">
            <span v-if="busy.veeam" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Aktualisieren</span>
          </button>
        </div>
        <div v-if="veeam.error && !veeamJobs.length" class="meta muted" style="padding:4px 2px">{{ veeam.error }}</div>
        <div v-else-if="!veeamJobs.length" class="empty">Keine Backup-Jobs gefunden</div>
        <div v-else class="list">
          <div v-for="(j, i) in veeamJobs" :key="j.name + i" class="list-row" style="padding:8px 2px;align-items:center;gap:8px">
            <span class="dot" :class="veeamDot(j.last_result)"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ j.name }}</strong><span v-if="j.type" class="muted small"> · {{ j.type }}</span></div>
              <div class="meta muted ellipsis">
                <template v-if="j.schedule">{{ j.schedule }}</template>
                <template v-else-if="j.continuous">kontinuierlich</template>
                <template v-else-if="j.after_job">nach anderem Job</template>
                <template v-else>kein Zeitplan</template>
                <template v-if="j.next_run && j.next_run > '2000'"> · nächster Lauf {{ dt(j.next_run) }}</template>
              </div>
              <div v-if="j.message" class="meta muted ellipsis">{{ j.message }}</div>
            </div>
            <div class="row nowrap" style="gap:8px;align-items:center">
              <span class="badge" :class="veeamDot(j.last_result)">{{ veeamLabel(j.last_result) }}</span>
              <span v-if="j.last_end && j.last_end > '2000'" class="muted small nowrap" :title="dt(j.last_end)">{{ ago(j.last_end) }}</span>
              <span v-else class="muted small nowrap">noch kein Lauf</span>
            </div>
          </div>
        </div>
        <div v-if="veeam.ts" class="meta muted" style="margin-top:6px">Stand: {{ ago(new Date(veeam.ts * 1000).toISOString()) }}</div>
      </div>

      <!-- Veeam detail modal -->
      <Modal v-if="veeamModal" :title="`Veeam-Backup · ${host.name}`" size="wide" @close="veeamModal = false">
        <div class="row wrap" style="gap:8px;margin-bottom:14px;align-items:center">
          <span v-if="veeamProduct" class="badge info">{{ veeamProduct }}</span>
          <span class="badge" :class="veeam.running ? 'ok' : 'warn'">Dienst {{ veeam.running ? 'läuft' : 'gestoppt' }}</span>
          <span v-if="veeam.ts" class="muted small">Stand: {{ ago(new Date(veeam.ts * 1000).toISOString()) }}</span>
          <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost nowrap" style="margin-left:auto" :disabled="busy.veeam" @click="refreshVeeam">
            <span v-if="busy.veeam" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Aktualisieren</span>
          </button>
        </div>
        <div v-if="veeam.error" class="card" style="margin-bottom:14px;border-color:color-mix(in srgb,var(--crit) 40%,transparent)">
          <div class="row"><span class="dot crit"></span><strong>Fehler beim Auslesen</strong></div>
          <div class="meta muted" style="margin-top:4px">{{ veeam.error }}</div>
        </div>
        <div v-if="!veeamJobs.length" class="empty">Keine Backup-Jobs gefunden</div>
        <div v-else class="grid" style="grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap:14px; align-items:start">
          <div v-for="(j, i) in veeamJobs" :key="j.name + i" class="card" style="margin:0">
            <div class="row" style="gap:8px;align-items:center;margin-bottom:10px">
              <span class="dot" :class="veeamDot(j.last_result)"></span>
              <strong class="grow ellipsis">{{ j.name }}</strong>
              <span class="badge" :class="veeamDot(j.last_result)">{{ veeamLabel(j.last_result) }}</span>
            </div>
            <div class="list">
              <div class="list-row" style="padding:5px 2px"><div class="grow dim">Typ</div><span class="small">{{ j.type || '—' }}</span></div>
              <div class="list-row" style="padding:5px 2px"><div class="grow dim">Zeitplan</div><span class="small right ellipsis">{{ veeamSchedule(j) }}</span></div>
              <div class="list-row" style="padding:5px 2px"><div class="grow dim">Zustand</div><span class="small">{{ j.last_state || '—' }}</span></div>
              <div class="list-row" style="padding:5px 2px"><div class="grow dim">Letzter Start</div><span class="small">{{ j.last_start && j.last_start > '2000' ? dt(j.last_start) : '–' }}</span></div>
              <div class="list-row" style="padding:5px 2px"><div class="grow dim">Letztes Ende</div><span class="small">{{ j.last_end && j.last_end > '2000' ? dt(j.last_end) : '–' }}</span></div>
              <div v-if="veeamDur(j)" class="list-row" style="padding:5px 2px"><div class="grow dim">Dauer</div><span class="small">{{ veeamDur(j) }}</span></div>
              <div v-if="j.next_run && j.next_run > '2000'" class="list-row" style="padding:5px 2px"><div class="grow dim">Nächster Lauf</div><span class="small">{{ dt(j.next_run) }}</span></div>
              <div v-if="j.prev_run && j.prev_run > '2000'" class="list-row" style="padding:5px 2px"><div class="grow dim">Zuletzt fällig</div><span class="small">{{ dt(j.prev_run) }}</span></div>
              <div v-if="j.continuous || j.after_job" class="list-row" style="padding:5px 2px"><div class="grow dim">Art</div>
                <span class="badge">{{ j.continuous ? 'kontinuierlich' : 'nach anderem Job' }}</span></div>
            </div>
            <div v-if="j.message" class="meta muted" style="margin-top:8px;white-space:normal">{{ j.message }}</div>
          </div>
        </div>
        <div class="meta muted" style="margin-top:14px">Nur lesend. „Überfällig"-Alarme richten sich nach dem Zeitplan; kontinuierliche und „nach anderem Job" laufende Jobs lösen nur bei Fehler einen Alarm aus.</div>
      </Modal>

      <!-- system info -->
      <!-- system -->
      <div class="card">
        <h3 style="margin:0 0 8px;font-size:16px">System</h3>
        <div class="list">
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Betriebssystem</div><span class="right ellipsis">{{ snap.os || '–' }}</span></div>
          <div v-if="snap.kernel" class="list-row" style="padding:7px 2px"><div class="grow dim">{{ isWin ? 'Build' : 'Kernel' }}</div><span class="mono small">{{ snap.kernel }}<template v-if="snap.arch"> ({{ snap.arch }})</template></span></div>
          <div v-if="snap.tz" class="list-row" style="padding:7px 2px"><div class="grow dim">Zeitzone</div><span class="right ellipsis small">{{ snap.tz }}</span></div>
          <div v-if="!isWin && snap.load" class="list-row" style="padding:7px 2px"><div class="grow dim">Load</div><span class="mono small">{{ (snap.load || []).map(l => l?.toFixed(2)).join('  ') }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Zuletzt gesehen</div><span class="right small">{{ ago(host.last_seen) }}</span></div>
        </div>
      </div>

      <!-- hardware -->
      <div class="card">
        <h3 style="margin:0 0 8px;font-size:16px">Hardware</h3>
        <div class="list">
          <div v-if="snap.manufacturer || snap.model" class="list-row" style="padding:7px 2px"><div class="grow dim">Gerät</div><span class="right ellipsis small">{{ [snap.manufacturer, snap.model].filter(Boolean).join(' · ').replace(/_/g, ' ') }}</span></div>
          <div v-if="snap.cpu_model" class="list-row" style="padding:7px 2px"><div class="grow dim">CPU</div><span class="right ellipsis small" :title="snap.cpu_model">{{ cpuShort }}<template v-if="snap.cpu_count"> · {{ snap.cpu_count }} Kerne</template></span></div>
          <div v-if="snap.serial" class="list-row" style="padding:7px 2px"><div class="grow dim">Seriennr.</div><span class="mono small">{{ snap.serial }}</span></div>
          <div v-if="snap.bios" class="list-row" style="padding:7px 2px"><div class="grow dim">BIOS</div><span class="right ellipsis small">{{ snap.bios }}</span></div>
        </div>
      </div>

      <!-- network & maintenance -->
      <div class="card">
        <h3 style="margin:0 0 8px;font-size:16px">Netzwerk &amp; Wartung</h3>
        <div class="list">
          <div v-if="host.address" class="list-row" style="padding:7px 2px"><div class="grow dim">IP-Adresse</div><span class="mono small">{{ host.address }}</span></div>
          <div v-if="snap.hostname" class="list-row" style="padding:7px 2px"><div class="grow dim">Hostname</div><span class="right ellipsis small">{{ snap.hostname }}</span></div>
          <div v-if="snap.domain" class="list-row" style="padding:7px 2px"><div class="grow dim">{{ isWin ? 'Domäne / Gruppe' : 'Domäne' }}</div><span class="right ellipsis small">{{ snap.domain }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Monitoring</div><span class="right small">{{ monMode }}<template v-if="agentKind"> ({{ agentKind }})</template></span></div>
          <div v-if="host.agent_version" class="list-row" style="padding:7px 2px"><div class="grow dim">Agent</div><span class="mono small">v{{ host.agent_version }}</span></div>
          <div v-if="host.created" class="list-row" style="padding:7px 2px"><div class="grow dim">Registriert</div><span class="right small">{{ dt(host.created) }}</span></div>
          <div v-if="host.description" class="list-row" style="padding:7px 2px;align-items:flex-start"><div class="grow dim">Beschreibung</div><span class="right small" style="max-width:60%">{{ host.description }}</span></div>
        </div>
      </div>

      <!-- custom checks -->
      <div v-if="checkRows.length" class="card">
        <div class="row" style="margin-bottom:8px;gap:8px">
          <h3 style="margin:0;font-size:16px">Checks</h3>
          <div class="row wrap" style="gap:5px">
            <span v-for="s in ['crit', 'warn', 'unknown', 'pending', 'ok']" :key="s">
              <span v-if="checkCounts[s]" class="badge" :class="checkDot(s)">{{ checkCounts[s] }} {{ CHECK_STATUS[s] }}</span></span>
          </div>
          <span class="grow"></span>
          <button v-if="can('operator')" class="btn sm ghost" :disabled="busy.checks" @click="runChecks">
            <span v-if="busy.checks" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Alle prüfen</span></button>
          <router-link to="/checks" class="btn sm ghost">Verwalten →</router-link>
        </div>
        <div class="list">
          <template v-for="r in checkShown" :key="r.check_id">
            <div class="list-row link" style="padding:9px 2px" @click="toggleHist(r)">
              <span class="dot" :class="checkDot(r.status)"></span>
              <div class="grow" style="min-width:0">
                <div class="ellipsis"><strong>{{ r.name }}</strong>
                  <span v-if="r.value != null" class="badge" style="margin-left:6px">{{ fmtValue(r.value, r.unit) }}</span></div>
                <div v-if="r.output" class="meta muted ellipsis">{{ r.output }}</div>
              </div>
              <span class="muted small nowrap">{{ r.ts ? ago(r.ts) : '–' }}</span>
              <span class="dim">{{ checkOpen === r.check_id ? '▾' : '▸' }}</span>
            </div>
            <div v-if="checkOpen === r.check_id" style="padding:6px 2px 12px;border-bottom:1px solid var(--border)">
              <template v-if="r.type === 'trigger'">
                <div class="small dim" style="margin-bottom:6px">Zuletzt ausgelöst</div>
                <div v-for="e in checkEvents" :key="e.id" class="list-row" style="padding:6px 2px;align-items:flex-start">
                  <span class="badge" :class="e.severity === 'crit' ? 'crit' : 'warn'">{{ e.severity === 'crit' ? 'Kritisch' : 'Warnung' }}</span>
                  <div class="grow" style="min-width:0"><strong class="small">{{ e.title }}</strong>
                    <div v-if="e.detail" class="muted small" style="white-space:pre-wrap;max-height:8em;overflow:auto">{{ e.detail }}</div></div>
                  <span class="muted small nowrap">{{ dt(e.ts) }}</span>
                </div>
                <div v-if="!checkEvents.length" class="muted small" style="padding:8px 2px">Noch nicht ausgelöst.</div>
              </template>
              <template v-else>
                <div class="row" style="margin-bottom:8px;gap:8px"><strong class="small">Verlauf</strong>
                  <select :value="checkHours" style="width:auto" @change="setCheckHours(+$event.target.value)">
                    <option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select>
                  <span v-if="histUptime != null" class="muted small">{{ histUptime }} % OK ({{ checkHist.length }})</span></div>
                <MetricChart v-if="checkHist.some(h => h.value != null)" :data="checkHist" :format="v => fmtValue(v, r.unit) || '–'"
                  :series="[{ key: 'value', label: r.name, color: 'var(--accent)' }]" style="height:160px" />
                <div class="row" style="gap:1px;height:12px;flex-wrap:nowrap;overflow:hidden;margin-top:6px" title="Statusverlauf">
                  <span v-for="(h, i) in checkHist" :key="i" style="flex:1;min-width:1px;height:100%"
                    :style="{ background: { ok: 'var(--ok)', warn: 'var(--warn)', crit: 'var(--crit)' }[h.status] || 'var(--muted)' }"></span>
                </div>
                <pre v-if="r.output" class="code-block" style="max-height:200px;margin-top:8px;white-space:pre-wrap">{{ r.output }}</pre>
              </template>
            </div>
          </template>
        </div>
        <button v-if="checkRows.length > C_LIMIT" class="btn sm ghost" style="width:100%;margin-top:8px" @click="checksExpanded = !checksExpanded">
          {{ checksExpanded ? '▴ Weniger' : `▾ Alle ${checkRows.length} anzeigen` }}
        </button>
      </div>

      <!-- user problem reports ("Hilfe" shortcut) -->
      <HostReports :host-id="host.id" />
    </div>

    <!-- containers: eine Karte je Compose-Projekt, über die volle Breite gepackt -->
    <div v-if="containers.length" style="margin-top:20px">
      <h3 style="margin:0 0 12px;font-size:16px">Container ({{ containers.length }})</h3>
      <div class="masonry">
        <div v-for="[p, list] in projects" :key="p" class="card">
          <div class="cmp-head" style="margin:0 2px 8px">
            <span class="cmp-name ellipsis" style="font-size:14px;color:var(--text)">{{ p === NO_PROJECT ? p : '⬡ ' + p }}</span>
            <div v-if="can('operator') && host.status === 'online' && p !== NO_PROJECT" class="row nowrap" style="gap:4px">
              <button class="btn sm ghost" :disabled="busy['p:'+p]" @click="composeAction(p, 'restart')">Neustart</button>
              <button class="btn sm ghost" :disabled="busy['p:'+p]" @click="composeAction(p, 'up')">Up</button>
              <button class="btn sm ghost danger" :disabled="busy['p:'+p]" @click="composeAction(p, 'down')">Down</button>
            </div>
          </div>
          <div class="list">
            <div v-for="c in cShown(p, list)" :key="c.id || c.name" class="list-row" style="padding:9px 2px">
              <span class="dot" :class="c.state === 'running' ? (c.health === 'unhealthy' ? 'warn' : 'ok') : 'crit'"></span>
              <div class="grow" style="min-width:0"><div class="ellipsis">{{ c.name }}</div><div class="meta muted ellipsis mono">{{ c.image }}</div></div>
              <span v-if="!can('operator') || host.status !== 'online'" class="muted small nowrap">{{ c.state }}</span>
              <div v-else class="row nowrap" style="gap:3px">
                <button v-if="c.state !== 'running'" class="icon-btn sm" title="Starten" :disabled="busy['c:'+c.name]" @click="containerAction(c, 'start')">▶</button>
                <button v-if="c.state === 'running'" class="icon-btn sm" title="Neu starten" :disabled="busy['c:'+c.name]" @click="containerAction(c, 'restart')">⟳</button>
                <button v-if="c.state === 'running'" class="icon-btn sm" title="Stoppen" :disabled="busy['c:'+c.name]" @click="containerAction(c, 'stop')">■</button>
                <button class="icon-btn sm" title="Logs anzeigen" @click="showLogs(c)">▤</button>
              </div>
            </div>
          </div>
          <button v-if="list.length > C_LIMIT" class="btn sm ghost" style="width:100%;margin-top:8px" @click="toggleCExpand(p)">
            {{ cExpand.has(p) ? '▴ Weniger' : `▾ Alle ${list.length} anzeigen` }}
          </button>
        </div>
      </div>
    </div>

    <!-- where this host is plugged in (switch/firewall ports) -->
    <ConnectedTo :host-id="id" :customer-id="host.customer_id" style="margin-top:20px" />

    <!-- hardware & network detail widgets -->
    <div v-if="nics.length || pdisks.length || disks.length || gpus.length" class="masonry-wide" style="margin-top:20px">
      <!-- network adapters -->
      <div v-if="nics.length" class="card">
        <h3 style="margin:0 0 10px;font-size:16px">Netzwerkadapter ({{ nics.length }})</h3>
        <div class="hw-items">
          <div v-for="(n, i) in nics" :key="i" class="hw-item">
            <span class="dot" :class="n.up ? 'ok' : ''" style="margin-top:5px"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ n.name }}</strong><span v-if="n.speed" class="muted small"> · {{ speed(Math.round(n.speed / 1e6)) }}</span></div>
              <div v-if="n.desc && n.desc !== n.name" class="meta muted ellipsis">{{ n.desc }}</div>
              <div v-if="n.mac" class="meta muted mono ellipsis">{{ n.mac }}</div>
              <div v-for="ip in n.ips" :key="ip" class="meta mono ellipsis">{{ ip }}</div>
              <div v-if="n.gateway" class="meta muted ellipsis">GW {{ n.gateway }}{{ n.dhcp ? ' · DHCP' : '' }}</div>
              <div v-if="n.switch" class="meta muted ellipsis">⇄ <router-link :to="`${n.switch.device_link}?port=${encodeURIComponent(n.switch.port)}`">{{ n.switch.device_name }}</router-link> · Port {{ n.switch.port }}<template v-if="n.switch.port_info?.pvid"> · VLAN {{ n.switch.port_info.pvid }}</template><span class="small" :title="n.switch.via === 'mac' ? `erkannt über die MAC-Tabelle (${n.switch.mac_count} MAC(s) an diesem Port)` : 'dokumentierte Verkabelung'"> · {{ n.switch.via === 'mac' ? 'auto' : 'dokumentiert' }}</span></div>
            </div>
            <span class="badge" :class="n.up ? 'ok' : ''">{{ n.up ? 'Verbunden' : 'getrennt' }}</span>
          </div>
        </div>
      </div>

      <!-- physical disks -->
      <div v-if="pdisks.length" class="card">
        <h3 style="margin:0 0 10px;font-size:16px">Datenträger ({{ pdisks.length }})</h3>
        <div class="hw-items">
          <div v-for="(p, i) in pdisks" :key="i" class="hw-item">
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ p.model || p.name || 'Datenträger ' + (i + 1) }}</strong></div>
              <div class="meta muted ellipsis">{{ MEDIA_LABEL[p.media] || p.media || '–' }}<template v-if="p.bus"> · {{ p.bus }}</template><template v-if="p.size"> · {{ bytes(p.size) }}</template><template v-if="p.partitions"> · {{ p.partitions }} Part.</template></div>
              <div v-if="p.serial" class="meta muted mono ellipsis">S/N {{ p.serial }}</div>
              <div v-if="p.mounts?.length" class="meta muted mono ellipsis">{{ p.mounts.join('  ') }}</div>
            </div>
            <span v-if="p.health" class="badge" :class="p.health">{{ HEALTH_LABEL[p.health] || p.health }}</span>
            <span v-else-if="p.status" class="badge" :class="p.status === 'OK' ? 'ok' : 'crit'">{{ p.status === 'OK' ? 'gesund' : p.status }}</span>
          </div>
        </div>
      </div>

      <!-- filesystems -->
      <div v-if="disks.length" class="card">
        <h3 style="margin:0 0 12px;font-size:16px">Dateisysteme ({{ disks.length }})</h3>
        <div class="metrics">
          <div v-for="d in disks" :key="d.mount" style="margin-bottom:10px">
            <div class="row" style="font-size:13px;margin-bottom:4px">
              <span class="mono ellipsis">{{ d.mount }}<span v-if="d.label" class="muted"> {{ d.label }}</span></span>
              <span class="muted right nowrap">{{ bytes(d.used) }} / {{ bytes(d.total) }}</span>
            </div>
            <div class="meter" :class="level(d.percent)"><span :style="{ width: Math.min(100, d.percent) + '%' }"></span></div>
            <div v-if="d.fs" class="meta muted" style="margin-top:3px">{{ d.fs }}</div>
          </div>
        </div>
      </div>

      <!-- gpus -->
      <div v-if="gpus.length" class="card">
        <h3 style="margin:0 0 8px;font-size:16px">{{ gpus.length > 1 ? 'Grafikkarten' : 'Grafikkarte' }}</h3>
        <div class="list">
          <div v-for="(g, i) in gpus" :key="i" class="list-row" style="padding:9px 2px;align-items:flex-start">
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ g.name }}</strong></div>
              <div v-if="g.util != null" class="meter" style="margin:6px 0 2px"><span :style="{ width: g.util + '%' }"></span></div>
              <div class="meta muted ellipsis"><template v-if="g.util != null">{{ Math.round(g.util) }} % · </template>{{ gpuMem(g) || 'Speicher n/v' }}</div>
            </div>
            <span v-if="g.temp != null" class="muted small nowrap">{{ Math.round(g.temp) }} °C</span>
          </div>
        </div>
      </div>
    </div>

    <Modal v-if="logsModal" :title="`Logs · ${logsModal.name}`" @close="logsModal = null">
      <div v-if="logsModal.loading" class="row" style="justify-content:center;padding:34px"><span class="spin"></span></div>
      <pre v-else class="code-block" style="max-height:60vh;white-space:pre-wrap">{{ logsModal.text }}</pre>
    </Modal>

    <Modal v-if="svc" title="Dienste" @close="svc = null">
      <div class="search" style="max-width:none"><input v-model="svc.q" placeholder="Dienst suchen …" /></div>
      <div v-if="svc.loading" class="row" style="justify-content:center;padding:34px"><span class="spin"></span></div>
      <template v-else>
        <div class="muted small" style="margin:2px">{{ svcFiltered.length }} von {{ svc.list.length }} Diensten</div>
        <div class="list" style="max-height:52vh;overflow:auto">
          <div v-for="s in svcFiltered" :key="s.unit" class="list-row" style="padding:9px 2px">
            <span class="dot" :class="svcDot(s)"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis mono small">{{ s.unit }}</div>
              <div class="meta muted ellipsis">{{ s.description || s.sub }}<template v-if="s.description"> · {{ s.sub }}</template></div>
            </div>
            <div class="row nowrap" style="gap:3px">
              <button v-if="s.active !== 'active'" class="icon-btn sm" title="Starten" :disabled="busy['s:'+s.unit]" @click="serviceAction(s, 'start')">▶</button>
              <button v-if="s.active === 'active'" class="icon-btn sm" title="Neu starten" :disabled="busy['s:'+s.unit]" @click="serviceAction(s, 'restart')">⟳</button>
              <button v-if="s.active === 'active'" class="icon-btn sm" title="Stoppen" :disabled="busy['s:'+s.unit]" @click="serviceAction(s, 'stop')">■</button>
            </div>
          </div>
          <div v-if="!svcFiltered.length" class="empty" style="padding:30px">Keine Dienste</div>
        </div>
      </template>
    </Modal>

    <Modal v-if="scriptPicker" title="Auf Host ausführen" @close="scriptPicker = null">
      <div class="muted small" style="margin:0 2px 8px">Läuft auf <strong>{{ host.name }}</strong></div>
      <div class="pill-picker" style="margin-bottom:10px">
        <button :class="{ active: scriptPicker.mode === 'script' }" @click="scriptPicker.mode = 'script'">Gespeichertes Skript</button>
        <button :class="{ active: scriptPicker.mode === 'command' }" @click="scriptPicker.mode = 'command'">Befehl</button>
      </div>

      <template v-if="scriptPicker.mode === 'script'">
        <div class="search" style="max-width:none"><input v-model="scriptPicker.q" placeholder="Skript suchen …" /></div>
        <div v-if="scriptPicker.loading" class="row" style="justify-content:center;padding:34px"><span class="spin"></span></div>
        <div v-else class="list" style="max-height:52vh;overflow:auto">
          <div v-for="s in scriptsFiltered" :key="s.id" class="list-row link" style="padding:9px 2px" @click="runScript(s)">
            <span style="font-size:15px">▷</span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ s.name }}</strong>
                <span class="badge" style="margin-left:6px">{{ s.interpreter }}</span>
                <span v-if="s.sudo" class="badge warn" style="margin-left:4px">sudo</span></div>
              <div v-if="s.description" class="meta muted ellipsis">{{ s.description }}</div>
            </div>
            <button class="btn sm ghost nowrap" :disabled="busy.script" @click.stop="runScript(s)">Ausführen</button>
          </div>
          <div v-if="!scriptsFiltered.length" class="empty" style="padding:30px">Keine Skripte{{ scriptPicker.q ? ' gefunden' : ' angelegt' }}</div>
        </div>
      </template>

      <template v-else>
        <textarea v-model="scriptPicker.command" rows="5" spellcheck="false" placeholder="z. B. systemctl status nginx"
          style="width:100%;font-family:var(--mono, monospace);font-size:13px;resize:vertical" @keydown.ctrl.enter="runCommand" @keydown.meta.enter="runCommand"></textarea>
        <div class="row" style="margin-top:10px;gap:10px">
          <label class="row" style="gap:6px;cursor:pointer"><input type="checkbox" v-model="scriptPicker.sudo" /> <span class="small">mit sudo</span></label>
          <span class="muted small">{{ host.platform === 'windows' ? 'PowerShell' : 'Shell' }} · Strg+Enter</span>
          <button class="btn sm right" :class="{ ghost: !scriptPicker.command.trim() }" :disabled="busy.script || !scriptPicker.command.trim()" @click="runCommand">Ausführen</button>
        </div>
        <div class="meta muted" style="margin-top:8px">Der Befehl läuft direkt auf dem Host. Ausgabe erscheint im Ergebnis-Fenster.</div>
      </template>
    </Modal>

    <Terminal v-if="termOpen" :host-id="id" :host-name="host.name" @close="termOpen = false" />

    <RemoteDesktop v-if="deskOpen && deskCfg" :host="host" :cfg="deskCfg" @close="deskOpen = false" />

    <Modal v-if="runModal" :title="`${runModal.kind || 'Lauf'} · ${runModal.title}`" @close="closeRun">
      <div class="row" style="gap:10px">
        <span v-if="runModal.status === 'running' || runModal.status === 'queued'" class="spin"></span>
        <span class="dot" :class="runModal.status === 'success' ? 'ok' : (runModal.status === 'running' || runModal.status === 'queued') ? '' : 'crit'"></span>
        <strong>{{ runModal.status === 'success' ? 'Fertig' : runModal.status === 'running' ? 'Läuft …' : runModal.status === 'queued' ? 'In Warteschlange …' : 'Fehlgeschlagen' }}</strong>
        <span v-if="runModal.result?.progress?.phase" class="muted small">· {{ runModal.result.progress.phase }}</span>
      </div>
      <pre v-if="runModal.result?.stdout" class="code-block" style="max-height:52vh;white-space:pre-wrap">{{ runModal.result.stdout }}</pre>
      <div v-else-if="runModal.loading" class="muted small">Starte Lauf …</div>
    </Modal>

    <!-- installed software -->
    <Modal v-if="swModal" title="Programme" size="wide" @close="swModal = null">
      <div v-if="swModal.loading || !software" class="row" style="justify-content:center;padding:34px"><span class="spin"></span></div>
      <template v-else>
        <div class="row wrap" style="gap:8px;margin-bottom:8px">
          <input v-model="swFilter" placeholder="Filter (Name, Hersteller, Version)" style="max-width:260px" />
          <label v-if="swHasManual" class="row small" style="gap:6px"><input v-model="swManual" type="checkbox" style="width:auto" /> nur von Hand installierte</label>
          <label v-if="swUpdates.length" class="row small" style="gap:6px"><input v-model="swUpdOnly" type="checkbox" style="width:auto" /> nur mit Update</label>
          <span class="grow"></span>
          <template v-if="swUpdates.length">
            <span class="badge warn">{{ swUpdates.length }} {{ swUpdates.length === 1 ? 'Update' : 'Updates' }}</span>
            <button class="btn sm" @click="updateSoftware(swUpdates)">Alle aktualisieren</button>
          </template>
          <span v-else class="badge ok">alles aktuell</span>
          <button class="btn sm ghost" @click="loadSoftware">Neu laden</button>
        </div>
        <div class="muted small" style="margin-bottom:6px">{{ swItems.length }} von {{ software.items.length }} · Stand {{ new Date(software.ts).toLocaleTimeString('de-DE') }}</div>
        <div class="list" style="max-height:56vh;overflow:auto">
          <div v-for="i in swItems" :key="`${i.source}|${i.name}|${i.version}`" class="list-row" style="padding:8px 2px">
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ i.name }}</strong> <span class="muted mono small">{{ i.version || '' }}</span></div>
              <div class="meta muted ellipsis">{{ [i.publisher, i.source, swDate(i.installed), i.size ? bytes(i.size) : ''].filter(Boolean).join(' · ') }}</div>
            </div>
            <template v-if="i.update">
              <span class="badge nowrap" :class="i.update.security ? 'crit' : 'warn'" :title="i.update.security ? 'Sicherheitsupdate' : ('über ' + i.update.via)">{{ i.update.version || 'neu' }}</span>
              <button class="btn sm ghost nowrap" @click="updateSoftware([i])">Aktualisieren</button>
            </template>
          </div>
          <div v-if="!swItems.length" class="empty" style="padding:24px">Keine Programme gefunden</div>
        </div>
        <div class="muted small" style="margin-top:8px">{{ isWin ? 'Programme wie in „Programme und Features“. Updates über winget, installiert als SYSTEM.' : 'Paket-Updates (apt/dnf) aus der stündlichen Agent-Prüfung; Snap/Flatpak live abgefragt.' }}</div>
      </template>
    </Modal>

    <!-- logs / event viewer -->
    <Modal v-if="logView" :title="isWin ? 'Ereignisanzeige' : 'Logs / Journal'" size="wide" @close="logView = null">
      <div class="row wrap" style="gap:8px;margin-bottom:10px">
        <select v-if="isWin" v-model="logView.unit" style="width:auto">
          <option value="">System + Anwendung</option><option>System</option><option>Application</option><option>Security</option><option>Setup</option></select>
        <input v-else v-model="logView.unit" placeholder="Unit (optional, z. B. nginx)" style="max-width:240px" />
        <select v-model="logView.priority" style="width:auto"><option value="">Alle Prioritäten</option><option value="3">Fehler+</option><option value="4">Warnungen+</option></select>
        <select v-model.number="logView.lines" style="width:auto"><option :value="100">100</option><option :value="200">200</option><option :value="1000">1000</option></select>
        <button class="btn sm primary" :disabled="logView.loading" @click="loadJournal"><span v-if="logView.loading" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Laden</span></button>
      </div>
      <pre v-if="logView.out" class="code-block" style="max-height:62vh;white-space:pre-wrap">{{ logView.out }}</pre>
      <div v-else class="empty" style="padding:24px">Filter wählen und „Laden“ drücken.</div>
    </Modal>

    <!-- host settings -->
    <Modal v-if="settings" title="Host-Einstellungen" size="wide" @close="settings = null">
      <div class="fg2">
        <label class="field"><span>Name</span><input v-model="settings.name" /></label>
        <label class="field"><span>Adresse</span><input v-model="settings.address" /></label>
        <label class="field"><span>Port</span><input v-model.number="settings.port" type="number" /></label>
        <label class="field"><span>Betriebssystem</span><select v-model="settings.platform"><option value="auto">automatisch</option><option value="linux">Linux</option><option value="windows">Windows</option></select></label>
        <label class="field"><span>SSH-Zugang</span><select v-model="settings.credential_id"><option :value="null">–</option><option v-for="c in creds" :key="c.id" :value="c.id">{{ c.name }} ({{ c.username }})</option></select></label>
        <label class="field"><span>Kunde</span><select v-model.number="settings.customer_id"><option :value="null">–</option><option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
        <label class="field"><span>Monitoring</span><select v-model="settings.monitor_mode"><option v-if="host.agent_installed" value="agent">Agent</option><option value="ssh">SSH-Polling</option><option value="none">Keins</option></select></label>
      </div>
      <label class="field"><span>Untertitel</span><input v-model="settings.subtitle" maxlength="200" placeholder="z. B. Empfang – Frau Müller" /></label>
      <label class="field"><span>Beschreibung</span><input v-model="settings.description" /></label>
      <div class="field"><span>Tags</span>
        <div v-if="settings.tags.length" class="row wrap" style="gap:5px;margin-bottom:6px"><span v-for="t in settings.tags" :key="t" class="badge">#{{ t }} <span style="cursor:pointer;color:var(--crit)" @click="rmTag(t)">✕</span></span></div>
        <input v-model="tagDraft" placeholder="Tag hinzufügen + Enter" style="max-width:240px" @keydown.enter.prevent="addTag" />
      </div>

      <div class="card" style="padding:12px;margin-top:6px">
        <div class="row wrap" style="gap:14px;margin-bottom:6px">
          <label class="row" style="gap:6px"><input type="radio" :checked="host.transport !== 'agent'" style="width:auto" @change="setAccess({ transport: 'ssh' })" /> SSH (Server → Host)</label>
          <label class="row" style="gap:6px" :style="{ opacity: host.agent_installed ? 1 : .5 }"><input type="radio" :checked="host.transport === 'agent'" :disabled="!host.agent_installed" style="width:auto" @change="setAccess({ transport: 'agent' })" /> Agent-Kanal</label>
          <span v-if="host.transport === 'agent'" class="badge" :class="host.agent_connected ? 'ok' : ''">{{ host.agent_connected ? 'verbunden' : 'nicht verbunden' }}</span>
        </div>
        <label class="row" style="gap:6px"><input type="checkbox" :checked="host.monitor_only" style="width:auto" @change="setAccess({ monitor_only: $event.target.checked })" /> Nur-Monitoring – keine Befehle an diesen Host senden</label>
        <div class="muted small" style="margin-top:8px">Agent installieren/entfernen, Proxmox-API, Bildschirm-Fernzugriff und UniFi-Sites in der <a :href="`/classic/hosts/${id}`" class="link">klassischen Ansicht</a>.</div>
      </div>

      <div class="card" style="padding:12px;margin-top:6px">
        <label class="field" style="max-width:280px"><span>Art</span>
          <select :value="host.kind_override || 'auto'" @change="setAccess({ kind: $event.target.value })">
            <option value="auto">Automatisch ({{ host.kind === 'client' ? 'Client' : 'Server' }})</option>
            <option value="server">Server</option>
            <option value="client">Client / Arbeitsplatz</option>
          </select>
        </label>
        <div class="muted small" style="margin-top:4px">Clients lösen standardmäßig keinen Offline-Alarm aus und werden auf der Startseite getrennt gezählt.</div>
        <label class="row" style="gap:6px;margin-top:12px"><input type="checkbox" :checked="host.alert_offline !== false" style="width:auto" @change="setAccess({ alert_offline: $event.target.checked })" /> Alarm, wenn dieser Host offline ist</label>
        <div class="muted small" style="margin-top:8px">Standard: Server alarmieren, Clients nicht. Hier pro Host übersteuerbar – andere Alarme bleiben aktiv.</div>
      </div>

      <template #foot>
        <button class="btn ghost" style="margin-right:auto;color:var(--crit)" @click="removeHost">Host löschen</button>
        <button class="btn ghost" @click="settings = null">Abbrechen</button>
        <button class="btn primary" @click="saveHost">Speichern</button>
      </template>
    </Modal>
  </template>
</template>

<style scoped>
.cmp-group + .cmp-group { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border); }
.cmp-head { display: flex; align-items: center; gap: 10px; margin: 2px 2px 4px; }
.cmp-name { flex: 1; min-width: 0; font-weight: 600; font-size: 13px; color: var(--muted); letter-spacing: .02em; }
.btn.danger { color: var(--crit); }
/* Karten packen sich dynamisch nach oben (Masonry) statt zeilenweise mit Lücken */
.masonry { columns: 330px; column-gap: 16px; }
.masonry > * { break-inside: avoid; -webkit-column-break-inside: avoid; page-break-inside: avoid; margin-bottom: 16px; }
/* breitere Karten (je ~2 Spalten) für Hardware-Details – Netzwerkadapter, Datenträger, GPU */
.masonry-wide { columns: 680px; column-gap: 16px; }
.masonry-wide > * { break-inside: avoid; -webkit-column-break-inside: avoid; page-break-inside: avoid; margin-bottom: 16px; }
/* Einträge in voller Breite untereinander (Netzwerkadapter, Datenträger) */
.hw-items { display: flex; flex-direction: column; gap: 12px; }
.hw-items .hw-item + .hw-item { border-top: 1px solid var(--border); padding-top: 12px; }
.hw-item { display: flex; align-items: flex-start; gap: 12px; min-width: 0; }
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.fg2 .field, .field { margin-bottom: 10px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
