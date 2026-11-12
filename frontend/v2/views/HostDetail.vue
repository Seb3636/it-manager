<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, bytes, dt, duration, fmtValue, level, rate } from '../../src/utils'
import MetricChart from '../../src/components/MetricChart.vue'
import Modal from '../components/Modal.vue'
import Terminal from '../components/Terminal.vue'
import RemoteDesktop from '../components/RemoteDesktop.vue'

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const host = ref(null)
const metrics = ref([])
const hours = ref(6)
const loading = ref(true)
let timer, off

async function loadHost() {
  try { host.value = await get(`/hosts/${id}`) } finally { loading.value = false }
}
async function loadMetrics() {
  try { metrics.value = await get(`/hosts/${id}/metrics?hours=${hours.value}`) } catch { metrics.value = [] }
}
function setRange(h) { hours.value = h; loadMetrics() }

onMounted(() => {
  loadHost(); loadMetrics(); loadChecks()
  timer = setInterval(() => { loadHost(); loadMetrics() }, 60000)
  off = on('host', d => { if (d.id === id) host.value = { ...host.value, ...d } })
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
      <div class="right row wrap" style="gap:6px">
        <span v-if="host.uptime" class="badge">⏱ {{ duration(host.uptime) }}</span>
        <span v-if="host.agent_connected" class="badge ok">Agent</span>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openScripts">▷ Skript</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="openServices">⚙ Dienste</button>
        <button v-if="can('operator') && host.status === 'online'" class="btn sm ghost" @click="termOpen = true">▸_ Terminal</button>
        <button v-if="can('admin') && host.status === 'online' && (host.desktop?.enabled || host.desktop?.assist)" class="btn sm ghost" @click="openDesktop">🖥 Bildschirm</button>
        <a :href="`/hosts/${id}`" class="btn sm ghost">klassische Ansicht →</a>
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
          <MetricChart :data="metrics" :max="100" :format="v => Math.round(v) + '%'"
            :series="[{ key: 'cpu', label: 'CPU', color: '#60a5fa' }, { key: 'mem', label: 'RAM', color: '#34d399' }, { key: 'disk', label: 'Disk', color: '#fbbf24' }]" />
        </div>
        <div>
          <div class="muted small" style="margin-bottom:4px">Netzwerk</div>
          <MetricChart :data="metrics" :format="v => rate(v)"
            :series="[{ key: 'rx', label: 'Empfangen', color: '#60a5fa' }, { key: 'tx', label: 'Gesendet', color: '#a78bfa' }]" />
        </div>
      </div>
    </div>

    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); align-items: start">
      <!-- disks -->
      <div v-if="disks.length" class="card">
        <h3 style="margin:0 0 12px;font-size:16px">Festplatten</h3>
        <div class="metrics">
          <div v-for="d in disks" :key="d.mount" style="margin-bottom:6px">
            <div class="row" style="font-size:13px;margin-bottom:4px"><span class="mono">{{ d.mount }}</span><span class="muted right">{{ bytes(d.used) }} / {{ bytes(d.total) }}</span></div>
            <div class="meter" :class="level(d.percent)"><span :style="{ width: Math.min(100, d.percent) + '%' }"></span></div>
          </div>
        </div>
      </div>

      <!-- containers, grouped by compose project -->
      <div v-if="containers.length" class="card">
        <h3 style="margin:0 0 8px;font-size:16px">Container ({{ containers.length }})</h3>
        <div v-for="[p, list] in projects" :key="p" class="cmp-group">
          <div class="cmp-head">
            <span class="cmp-name ellipsis">{{ p === NO_PROJECT ? p : '⬡ ' + p }}</span>
            <div v-if="can('operator') && host.status === 'online' && p !== NO_PROJECT" class="row nowrap" style="gap:4px">
              <button class="btn sm ghost" :disabled="busy['p:'+p]" @click="composeAction(p, 'restart')">Neustart</button>
              <button class="btn sm ghost" :disabled="busy['p:'+p]" @click="composeAction(p, 'up')">Up</button>
              <button class="btn sm ghost danger" :disabled="busy['p:'+p]" @click="composeAction(p, 'down')">Down</button>
            </div>
          </div>
          <div class="list">
            <div v-for="c in list" :key="c.id || c.name" class="list-row" style="padding:9px 2px">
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
        </div>
      </div>

      <!-- updates -->
      <div v-if="snap.updates?.count" class="card">
        <h3 style="margin:0 0 8px;font-size:16px">Verfügbare Updates ({{ snap.updates.count }})</h3>
        <div v-if="host.reboot_required" class="badge warn" style="margin-bottom:8px">Neustart erforderlich</div>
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

      <!-- system info -->
      <div class="card">
        <h3 style="margin:0 0 8px;font-size:16px">System</h3>
        <div class="list">
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Betriebssystem</div><span class="right ellipsis">{{ snap.os || '–' }}</span></div>
          <div v-if="snap.kernel" class="list-row" style="padding:7px 2px"><div class="grow dim">Kernel</div><span class="mono small">{{ snap.kernel }}</span></div>
          <div v-if="snap.cpu_model" class="list-row" style="padding:7px 2px"><div class="grow dim">CPU</div><span class="right ellipsis small">{{ snap.cpu_model }}</span></div>
          <div v-if="snap.model || snap.manufacturer" class="list-row" style="padding:7px 2px"><div class="grow dim">Modell</div><span class="right ellipsis small">{{ [snap.manufacturer, snap.model].filter(Boolean).join(' ') }}</span></div>
          <div v-if="snap.serial" class="list-row" style="padding:7px 2px"><div class="grow dim">Seriennr.</div><span class="mono small">{{ snap.serial }}</span></div>
          <div v-if="host.agent_version" class="list-row" style="padding:7px 2px"><div class="grow dim">Agent</div><span class="mono small">v{{ host.agent_version }}</span></div>
          <div v-if="snap.load" class="list-row" style="padding:7px 2px"><div class="grow dim">Load</div><span class="mono small">{{ (snap.load || []).map(l => l?.toFixed(2)).join('  ') }}</span></div>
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
          <template v-for="r in checkRows" :key="r.check_id">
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
      <div v-else-if="runModal.loading" class="muted small">Starte Compose-Befehl …</div>
    </Modal>
  </template>
</template>

<style scoped>
.cmp-group + .cmp-group { margin-top: 14px; padding-top: 12px; border-top: 1px solid var(--border); }
.cmp-head { display: flex; align-items: center; gap: 10px; margin: 2px 2px 4px; }
.cmp-name { flex: 1; min-width: 0; font-weight: 600; font-size: 13px; color: var(--muted); letter-spacing: .02em; }
.btn.danger { color: var(--crit); }
</style>
