<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from '../../v2/api'
import { can, on, toast } from '../../v2/store'
import { ago, bytes, duration } from '../../src/utils'
import { data, hostLevel } from '../data'
import { confirmSheet, watchRun } from '../ui'
import { layout } from '../layout'
import Ico from '../components/Ico.vue'
import Sev from '../components/Sev.vue'
import Sheet from '../components/Sheet.vue'
import Trend from '../components/Trend.vue'

const id = Number(useRoute().params.id)
const router = useRouter()
const host = ref(null)
const missing = ref(false)
const metrics = ref([])
const metric = ref('cpu')

async function load() {
  try { host.value = await get(`/hosts/${id}`, { silent: true }) } catch { missing.value = !host.value }
}
async function loadMetrics() { metrics.value = await get(`/hosts/${id}/metrics?hours=6`, { silent: true }).catch(() => []) }
let timer, off
onMounted(() => {
  load(); loadMetrics()
  timer = setInterval(() => { load(); loadMetrics() }, 60000)
  off = on('host', d => { if (d.id === id && host.value) host.value = { ...host.value, ...d } })
})
onUnmounted(() => { clearInterval(timer); off?.() })

const snap = computed(() => host.value?.snapshot || {})
const online = computed(() => host.value?.status === 'online')
const alarms = computed(() => data.alerts.filter(a => a.target?.link === `/hosts/${id}`))
const disks = computed(() => (snap.value.disks || []).filter(d => d.percent != null).sort((a, b) => b.percent - a.percent))
const containers = computed(() => snap.value.docker?.containers || [])
const stopped = computed(() => containers.value.filter(c => c.state !== 'running'))
const running = computed(() => containers.value.filter(c => c.state === 'running'))
const failed = computed(() => (snap.value.failed_units || []).map(u => typeof u === 'string' ? u : u.unit || u.name))
const TILES = [['cpu', 'CPU'], ['mem', 'RAM'], ['disk', 'Disk']]
const state = computed(() => {
  const h = host.value
  if (h.status === 'offline') return `Offline, zuletzt gesehen ${ago(h.last_seen)}`
  return online.value ? `Online${h.uptime ? ` seit ${duration(h.uptime)}` : ''}` : 'Zustand unbekannt'
})
// Befehle nur, wenn der Host sie auch annimmt
const canAct = computed(() => can('operator') && online.value && host.value.monitor_mode !== 'none' && !host.value.monitor_only && host.value.approved)

const busy = ref('')
const pick = ref(null)      // Container im Aktions-Sheet
const logs = ref(null)
async function action(url, done) {
  busy.value = url
  try {
    const r = await post(url)
    if (r.exit) toast(r.stderr || r.stdout || `Fehlgeschlagen (Exit ${r.exit})`, 'error')
    else { toast(done, 'success'); load() }
  } catch {} finally { busy.value = '' }
}
const cUrl = (c, a) => `/hosts/${id}/docker/${encodeURIComponent(c.name)}/${a}`
async function container(c, a) {
  pick.value = null
  const [verb, done] = { start: ['starten', 'gestartet'], stop: ['stoppen', 'gestoppt'], restart: ['neu starten', 'neu gestartet'] }[a]
  if (a !== 'start' && !await confirmSheet({ title: `${c.name} ${verb}?`, text: `Container auf ${host.value.name}`, action: verb[0].toUpperCase() + verb.slice(1), danger: a === 'stop' })) return
  action(cUrl(c, a), `${c.name} ${done}`)
}
async function showLogs(c) {
  pick.value = null
  logs.value = { name: c.name, text: null }
  try { const r = await get(`/hosts/${id}/docker/${encodeURIComponent(c.name)}/logs?tail=200`); logs.value = { name: c.name, text: r.stdout || r.stderr || 'Keine Ausgabe' } }
  catch { logs.value = null }
}
async function restartUnit(u) {
  if (await confirmSheet({ title: `${u} neu starten?`, text: `Dienst auf ${host.value.name}`, action: 'Neu starten' })) action(`/hosts/${id}/services/${encodeURIComponent(u)}/restart`, `${u} neu gestartet`)
}
async function hostAction(a) {
  const n = host.value.name
  const Q = {
    upgrade: { title: `Updates auf ${n} installieren?`, text: `${host.value.updates} Updates. Laufende Dienste können dabei kurz neu starten.`, action: 'Installieren' },
    reboot: { title: `${n} neu starten?`, text: host.value.is_self ? 'Auf diesem Host läuft der IT-Manager selbst. Die App ist währenddessen nicht erreichbar.' : 'Der Host startet in einer Minute neu und ist kurz nicht erreichbar.', action: 'Neu starten', danger: true },
  }[a]
  if (!await confirmSheet(Q)) return
  try { const r = await post(`/hosts/actions/${a}`, { host_ids: [id] }); watchRun(r.run_id, a === 'reboot' ? `Neustart ${n}` : `Updates auf ${n}`, load) } catch {}
}
function back() { window.history.state?.back ? router.back() : router.replace('/hosts') }
</script>

<template>
  <main class="page">
    <header v-if="!layout.split" class="top"><button class="icon" aria-label="Zurück" @click="back"><Ico name="back" /></button></header>
    <p v-if="missing" class="empty">Dieser Host ist nicht erreichbar oder wurde gelöscht.</p>
    <div v-else-if="!host" class="wait"><span class="spin"></span></div>
    <template v-else>
      <div class="title">
        <h1>{{ host.name }}</h1>
        <p class="state"><Sev :level="hostLevel(host)" /><span>{{ state }}</span></p>
        <p class="sub">{{ [host.os, host.address, host.users?.length ? `angemeldet: ${host.users.join(', ')}` : ''].filter(Boolean).join(', ') }}</p>
      </div>

      <section v-if="alarms.length" class="rows">
        <div v-for="a in alarms" :key="a.id" class="row"><Sev :level="a.severity === 'critical' ? 'crit' : a.severity === 'warning' ? 'warn' : 'info'" /><span class="mid"><strong>{{ a.message.split('\n')[0] }}</strong><span class="sub">{{ ago(a.started) }}{{ a.acknowledged ? ', bestätigt' : '' }}</span></span></div>
      </section>

      <section class="panel load" aria-label="Auslastung">
        <div class="tiles">
          <button v-for="[k, l] in TILES" :key="k" type="button" :aria-pressed="metric === k" @click="metric = k">
            <span class="sub">{{ l }}</span>
            <span class="val num" :class="{ hot: online && host[k] >= 90 }">{{ online && host[k] != null ? Math.round(host[k]) : '–' }}<small v-if="online && host[k] != null"> %</small></span>
          </button>
        </div>
        <Trend :rows="metrics" :field="metric" :label="TILES.find(t => t[0] === metric)[1]" />
      </section>

      <section v-if="failed.length" class="section">
        <h2>Ausgefallene Dienste</h2>
        <div class="rows"><div v-for="u in failed" :key="u" class="row"><Sev level="crit" /><strong class="mid">{{ u }}</strong><button v-if="canAct" class="btn" :disabled="!!busy" @click="restartUnit(u)">Neu starten</button></div></div>
      </section>

      <section v-if="containers.length" class="section">
        <h2>Container</h2>
        <div class="rows">
          <div v-for="c in stopped" :key="c.name" class="row"><Sev level="crit" /><button class="mid" :disabled="!canAct" @click="pick = c"><strong>{{ c.name }}</strong><span class="sub">gestoppt</span></button><button v-if="canAct" class="btn main" :disabled="!!busy" @click="container(c, 'start')">Starten</button></div>
          <details v-if="running.length">
            <summary class="row">{{ running.length }} laufen<Ico name="down" :size="20" class="go" /></summary>
            <button v-for="c in running" :key="c.name" class="row" :disabled="!canAct" @click="pick = c"><Sev :level="c.health === 'unhealthy' ? 'warn' : 'ok'" /><span class="mid"><strong>{{ c.name }}</strong><span class="sub">{{ c.project || c.image }}</span></span><Ico v-if="canAct" name="next" :size="20" class="go" /></button>
          </details>
        </div>
      </section>

      <section v-if="disks.length" class="section">
        <h2>Speicherplatz</h2>
        <div class="rows">
          <div v-for="d in disks" :key="d.mount" class="disk"><span class="line"><strong>{{ d.mount }}</strong><span class="sub num">{{ d.total ? `${bytes(d.total - d.used)} frei` : '' }}</span></span><span class="bar" role="img" :aria-label="`${Math.round(d.percent)} Prozent belegt`"><i :class="{ hot: d.percent >= 90 }" :style="{ width: Math.min(100, d.percent) + '%' }"></i></span></div>
        </div>
      </section>

      <section v-if="can('operator')" class="section">
        <h2>Aktionen</h2>
        <div class="rows">
          <template v-if="canAct">
            <button v-if="host.updates" class="row" @click="hostAction('upgrade')"><span class="mid"><strong>Updates installieren</strong><span class="sub">{{ host.updates }} verfügbar</span></span><Ico name="next" :size="20" class="go" /></button>
            <button v-if="can('admin')" class="row" @click="hostAction('reboot')"><span class="mid"><strong>Neu starten</strong><span class="sub">{{ host.reboot_required ? 'Neustart nach Updates nötig' : 'mit Rückfrage' }}</span></span><Ico name="next" :size="20" class="go" /></button>
          </template>
          <p v-else class="sub hint">Befehle sind gerade nicht möglich, weil der Host {{ online ? 'nur überwacht wird' : 'nicht erreichbar ist' }}.</p>
          <a class="row" :href="`/hosts/${id}`" target="_blank" rel="noopener"><span class="mid"><strong>In voller Oberfläche öffnen</strong><span class="sub">Terminal, Bildschirm, Logs, Einstellungen</span></span><Ico name="next" :size="20" class="go" /></a>
        </div>
      </section>
    </template>

    <Sheet v-if="pick" :title="pick.name" @close="pick = null">
      <p class="sub">{{ pick.status || pick.state }}</p>
      <button class="btn big" @click="showLogs(pick)">Logs ansehen</button>
      <button v-if="pick.state === 'running'" class="btn big" @click="container(pick, 'restart')">Neu starten</button>
      <button v-if="pick.state === 'running'" class="btn big" @click="container(pick, 'stop')">Stoppen</button>
      <button v-else class="btn big main" @click="container(pick, 'start')">Starten</button>
      <button class="btn big" @click="pick = null">Abbrechen</button>
    </Sheet>
    <Sheet v-if="logs" :title="`Logs ${logs.name}`" @close="logs = null">
      <pre v-if="logs.text != null" class="out">{{ logs.text }}</pre><div v-else class="wait"><span class="spin"></span></div>
      <button class="btn big" @click="logs = null">Schließen</button>
    </Sheet>
  </main>
</template>

<style scoped>
.top { margin: 0 0 -10px -12px; }
.title { display: flex; flex-direction: column; gap: 6px; }
.state { display: flex; align-items: center; gap: 6px; color: var(--dim); }
.load { overflow: hidden; }
.tiles { display: flex; padding: 8px; }
.tiles button { flex: 1; padding: 6px 8px; border-radius: 10px; display: flex; flex-direction: column; }
.tiles button[aria-pressed="true"] { background: var(--s2); }
.val { font-size: 34px; line-height: 1.2; font-weight: 750; letter-spacing: -.02em; }
.val small { font-size: 18px; font-weight: 600; }
.val.hot { color: var(--warn); }
.mid:disabled, .row:disabled { opacity: 1; cursor: default; }
summary { cursor: pointer; list-style: none; justify-content: space-between; font-weight: 600; }
summary::-webkit-details-marker { display: none; }
details .row + .row { border-top: 1px solid var(--line); }
details[open] summary { border-bottom: 1px solid var(--line); }
.disk { padding: 12px 0; display: flex; flex-direction: column; gap: 8px; }
.line { display: flex; justify-content: space-between; gap: 12px; overflow-wrap: anywhere; }
.line strong { font-weight: 600; }
.bar { height: 8px; border-radius: 4px; background: var(--s2); overflow: hidden; }
.bar i { display: block; height: 100%; background: var(--link); }
.bar i.hot { background: var(--warn); }
.hint { padding: 14px 0; }
</style>
