<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import { on, store } from '../store'
import { ago, dt } from '../../src/utils'

const router = useRouter()
const data = ref(null)
const runs = ref([])
const loading = ref(true)
let timer, offs = []

async function load() {
  try { data.value = await get('/dashboard'); } finally { loading.value = false }
}
async function loadRuns() { try { runs.value = await get('/runs?limit=12', { silent: true }) } catch {} }
onMounted(() => {
  load(); loadRuns()
  timer = setInterval(() => { load(); loadRuns() }, 30000)
  // live: refresh on any relevant event (debounced by the 30s poll anyway)
  for (const ev of ['alert', 'host', 'cert', 'netdev']) offs.push(on(ev, () => load()))
  offs.push(on('jobrun', () => loadRuns()))
})
onUnmounted(() => { clearInterval(timer); offs.forEach(f => f()) })

const s = computed(() => data.value?.stats || {})
const alerts = computed(() => data.value?.alerts || [])
const hosts = computed(() => data.value?.hosts || [])

// ---- activity feed: running runs first, then most recent ----
const RUN_STATUS = { success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'], running: ['info', 'Läuft'], queued: ['', 'Wartet'] }
const isActive = r => r.status === 'running' || r.status === 'queued'
const runningCount = computed(() => runs.value.filter(isActive).length)
const activity = computed(() => [...runs.value].sort((a, b) => {
  if (isActive(a) !== isActive(b)) return isActive(a) ? -1 : 1
  return new Date(b.started || 0) - new Date(a.started || 0)
}).slice(0, 7))
function dur(r) {
  const end = r.finished ? new Date(r.finished) : new Date()
  const s = r.started ? Math.round((end - new Date(r.started)) / 1000) : null
  if (s == null) return ''
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`
}

const attention = computed(() => hosts.value
  .filter(h => (h.status === 'offline' && h.alert_offline !== false) || (h.cpu ?? 0) >= 90 || (h.mem ?? 0) >= 90 || (h.disk ?? 0) >= 90)
  .slice(0, 6))

// Server/Client getrennt zählen – offline Clients (Betriebszeit) sollen nicht wie ein Ausfall wirken
const kindStat = k => { const h = hosts.value.filter(x => (x.kind || 'server') === k); return { online: h.filter(x => x.status === 'online').length, total: h.length } }
const serverStat = computed(() => kindStat('server'))
const clientStat = computed(() => kindStat('client'))

const kpis = computed(() => {
  const x = s.value
  const srv = serverStat.value, cl = clientStat.value
  const out = [
    { ico: '▤', label: 'Server online', value: `${srv.online}/${srv.total}`,
      tint: srv.online < srv.total ? 'var(--crit)' : 'var(--ok)', to: '/hosts',
      foot: srv.total ? (srv.total - srv.online ? `${srv.total - srv.online} offline` : 'alle online') : 'keine Server' },
  ]
  if (cl.total) out.push({ ico: '🖥', label: 'Clients online', value: `${cl.online}/${cl.total}`,
    tint: cl.online < cl.total ? 'var(--info)' : 'var(--ok)', to: '/hosts',
    foot: cl.total - cl.online ? `${cl.total - cl.online} offline` : 'alle online' })
  out.push(
    { ico: '⚠', label: 'Offene Alarme', value: alerts.value.length,
      tint: alerts.value.length ? 'var(--crit)' : 'var(--ok)', to: '/alerts',
      foot: alerts.value.length ? 'brauchen Aufmerksamkeit' : 'alles ruhig' },
    { ico: '⛨', label: 'Zertifikate', value: x.certs_total ?? 0,
      tint: x.certs_expiring ? 'var(--warn)' : 'var(--info)', to: '/certificates',
      foot: x.certs_expiring ? `${x.certs_expiring} laufen bald ab` : 'alle gültig' },
    { ico: '⇄', label: 'Netzwerkgeräte', value: `${x.devices_online ?? 0}/${x.devices_total ?? 0}`,
      tint: x.devices_online < x.devices_total ? 'var(--warn)' : 'var(--ok)', to: '/network',
      foot: x.devices_total ? `${x.devices_total - x.devices_online} offline` : 'keine Geräte' },
  )
  if (x.updates != null) out.push({ ico: '⟳', label: 'Verfügbare Updates', value: x.updates,
    tint: x.updates ? 'var(--warn)' : 'var(--ok)', foot: 'auf allen Hosts' })
  if (x.containers != null && x.containers > 0) out.push({ ico: '◱', label: 'Container', value: `${x.containers_running ?? 0}/${x.containers}`,
    tint: 'var(--info)', foot: `${x.containers - x.containers_running} gestoppt` })
  if (x.backup_jobs != null) out.push({ ico: '⛁', label: 'Backups', value: x.backup_ok ?? 0,
    tint: x.backup_failed ? 'var(--crit)' : 'var(--ok)', foot: x.backup_failed ? `${x.backup_failed} fehlgeschlagen` : 'alle ok' })
  if (x.failed_runs_24h != null) out.push({ ico: '☰', label: 'Fehlläufe (24 h)', value: x.failed_runs_24h,
    tint: x.failed_runs_24h ? 'var(--crit)' : 'var(--ok)', foot: 'Skript-Ausführungen' })
  return out
})

async function ack(a) { try { await post(`/events/${a.id}/ack`); a.acknowledged = true } catch {} }
const sevRank = { critical: 0, warning: 1, info: 2 }
const sortedAlerts = computed(() => [...alerts.value].sort((a, b) => (sevRank[a.severity] ?? 3) - (sevRank[b.severity] ?? 3)))
</script>

<template>
  <div v-if="loading && !data" class="grid tiles">
    <div v-for="i in 4" :key="i" class="skeleton" style="height:150px"></div>
  </div>

  <template v-else>
    <div class="grid tiles">
      <div v-for="k in kpis" :key="k.label" class="tile"
        :class="{ link: k.to }" :style="{ '--tint': k.tint }" @click="k.to && router.push(k.to)">
        <div class="tile-top">
          <div class="ico">{{ k.ico }}</div>
        </div>
        <div class="value">{{ k.value }}</div>
        <div class="label">{{ k.label }}</div>
        <div class="foot">{{ k.foot }}</div>
      </div>
    </div>

    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); margin-top: 20px; align-items: start">
      <div class="card">
        <div class="row" style="margin-bottom:8px">
          <h3 style="margin:0;font-size:16px">Aktuelle Alarme</h3>
          <router-link to="/alerts" class="btn sm ghost right">Alle →</router-link>
        </div>
        <div v-if="!alerts.length" class="empty"><div class="big">✓</div>Keine offenen Alarme</div>
        <div v-else class="list">
          <div v-for="a in sortedAlerts.slice(0, 8)" :key="a.id" class="list-row" :style="{ opacity: a.acknowledged ? .55 : 1 }">
            <span class="dot" :class="a.severity === 'critical' ? 'crit' : a.severity === 'warning' ? 'warn' : 'info'"></span>
            <div class="grow">
              <div class="ellipsis">{{ a.message }}</div>
              <div class="meta muted">{{ a.target?.name || '' }} · {{ ago(a.started) }}</div>
            </div>
            <button v-if="!a.acknowledged" class="btn sm ghost" @click="ack(a)">OK</button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="row" style="margin-bottom:8px">
          <h3 style="margin:0;font-size:16px">Braucht Aufmerksamkeit</h3>
          <router-link to="/hosts" class="btn sm ghost right">Hosts →</router-link>
        </div>
        <div v-if="!attention.length" class="empty"><div class="big">✓</div>Alle Hosts im grünen Bereich</div>
        <div v-else class="list">
          <div v-for="h in attention" :key="h.id" class="list-row link" @click="router.push(`/hosts/${h.id}`)">
            <span class="dot" :class="h.status === 'online' ? 'warn' : 'crit'"></span>
            <div class="grow">
              <div class="ellipsis"><strong>{{ h.name }}</strong></div>
              <div class="meta muted">
                {{ h.status === 'offline' ? 'offline · ' + ago(h.last_seen)
                  : [(h.cpu ?? 0) >= 90 ? 'CPU ' + Math.round(h.cpu) + '%' : '', (h.mem ?? 0) >= 90 ? 'RAM ' + Math.round(h.mem) + '%' : '', (h.disk ?? 0) >= 90 ? 'Disk ' + Math.round(h.disk) + '%' : ''].filter(Boolean).join(' · ') }}
              </div>
            </div>
            <span class="badge" :class="h.status === 'online' ? 'warn' : 'crit'">{{ h.status === 'online' ? 'Last' : 'Offline' }}</span>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="row" style="margin-bottom:8px">
          <h3 style="margin:0;font-size:16px">Aktivität</h3>
          <span v-if="runningCount" class="badge info" style="margin-left:6px"><span class="spin" style="width:11px;height:11px;border-width:2px;margin-right:5px"></span>{{ runningCount }} läuft</span>
          <router-link to="/runs" class="btn sm ghost right">Alle →</router-link>
        </div>
        <div v-if="!activity.length" class="empty"><div class="big">☰</div>Noch keine Ausführungen</div>
        <div v-else class="list">
          <div v-for="r in activity" :key="r.id" class="list-row link" @click="router.push('/runs/' + r.id)">
            <span class="dot" :class="(RUN_STATUS[r.status] || [''])[0]"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ r.title }}</strong></div>
              <div class="meta muted ellipsis">
                {{ r.hosts }} Host{{ r.hosts === 1 ? '' : 's' }} · {{ r.triggered_by || 'System' }} ·
                <span :title="dt(r.started)">{{ ago(r.started) }}</span><template v-if="dur(r)"> · {{ dur(r) }}</template>
              </div>
            </div>
            <div v-if="isActive(r) && r.progress != null" style="width:70px">
              <div class="meter"><span :style="{ width: r.progress + '%' }"></span></div>
            </div>
            <span v-else class="badge" :class="(RUN_STATUS[r.status] || ['', r.status])[0]">{{ (RUN_STATUS[r.status] || ['', r.status])[1] }}</span>
          </div>
        </div>
      </div>
    </div>
  </template>
</template>
