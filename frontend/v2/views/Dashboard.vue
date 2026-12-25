<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import { can, emit, on } from '../store'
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
const activity = computed(() => [...runs.value].sort((a, b) => {
  if (isActive(a) !== isActive(b)) return isActive(a) ? -1 : 1
  return new Date(b.started || 0) - new Date(a.started || 0)
}).slice(0, 6))
function dur(r) {
  const end = r.finished ? new Date(r.finished) : new Date()
  const s = r.started ? Math.round((end - new Date(r.started)) / 1000) : null
  if (s == null) return ''
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`
}

// Server/Client getrennt zählen – offline Clients (Betriebszeit) sollen nicht wie ein Ausfall wirken
const devices = computed(() => data.value?.devices || [])
const kindStat = k => { const h = hosts.value.filter(x => (x.kind || 'server') === k); return { online: h.filter(x => x.status === 'online').length, total: h.length } }
const openAlerts = computed(() => alerts.value.filter(a => !a.acknowledged))
const acked = computed(() => alerts.value.length - openAlerts.value.length)

// oben nur vier Zahlen: was läuft, und ob etwas offen ist. Farbe nur, wenn etwas nicht stimmt.
const kpis = computed(() => {
  const srv = kindStat('server'), cl = kindStat('client'), x = s.value
  const out = []
  if (srv.total || !cl.total) out.push({ label: 'Server', value: srv.online, of: srv.total, cls: srv.online < srv.total ? 'is-crit' : '', to: '/hosts' })
  if (cl.total) out.push({ label: 'Clients', value: cl.online, of: cl.total, cls: '', to: '/hosts' })
  out.push({ label: 'Netzwerkgeräte', value: x.devices_online ?? 0, of: x.devices_total ?? 0, cls: x.devices_online < x.devices_total ? 'is-warn' : '', to: '/network' })
  out.push({ label: openAlerts.value.length === 1 ? 'offener Alarm' : 'offene Alarme', value: openAlerts.value.length,
    cls: openAlerts.value.some(a => a.severity === 'critical') ? 'is-crit' : openAlerts.value.length ? 'is-warn' : '', to: '/alerts' })
  return out
})

// Zu erledigen: offene Alarme, dazu ausgelastete oder ausgefallene Hosts, für die es noch keinen Alarm gibt
const sevRank = { critical: 0, warning: 1, info: 2 }
const todo = computed(() => {
  const covered = new Set(alerts.value.map(a => a.target?.link).filter(Boolean))
  const rows = openAlerts.value.map(a => ({ key: 'a' + a.id, alert: a, text: a.message, link: a.target?.link, sev: a.severity,
    sub: [a.target?.name && !a.message.includes(a.target.name) ? a.target.name : '', ago(a.started)].filter(Boolean).join(' · ') }))
  for (const h of hosts.value) {
    const link = `/hosts/${h.id}`
    if (covered.has(link)) continue
    const load = [['CPU', h.cpu], ['RAM', h.mem], ['Platte', h.disk]].filter(([, v]) => (v ?? 0) >= 90).map(([l, v]) => `${l} ${Math.round(v)} %`)
    if (h.status === 'offline' && h.alert_offline !== false) rows.push({ key: 'h' + h.id, text: `${h.name} ist offline`, sub: ago(h.last_seen), link, sev: 'critical' })
    else if (h.status === 'online' && load.length) rows.push({ key: 'h' + h.id, text: `${h.name} ist stark ausgelastet`, sub: load.join(' · '), link, sev: 'warning' })
  }
  return rows.sort((a, b) => (sevRank[a.sev] ?? 3) - (sevRank[b.sev] ?? 3))
})
const TODO_MAX = 8

// Betrieb: je Thema ein Satz
const areas = computed(() => {
  const x = s.value, out = []
  const n = (v, one, many) => `${v} ${v === 1 ? one : many}`
  if (x.certs_total) out.push({ label: 'Zertifikate', to: '/certificates', bad: x.certs_expiring, text: x.certs_expiring ? n(x.certs_expiring, 'läuft bald ab', 'laufen bald ab') : 'alle gültig' })
  if (x.backup_jobs) out.push({ label: 'Backups', to: '/backups', role: 'operator', bad: x.backup_failed, crit: true, text: x.backup_failed ? `${x.backup_failed} fehlgeschlagen` : 'alle in Ordnung' })
  if (x.updates != null) out.push({ label: 'Updates', to: '/hosts?filter=updates', text: x.updates ? `${x.updates} verfügbar` : 'alles aktuell' })
  if (x.containers) out.push({ label: 'Container', to: '/docker', role: 'operator', bad: x.containers - x.containers_running, text: x.containers - x.containers_running ? `${x.containers - x.containers_running} gestoppt` : `${x.containers} laufen` })
  return out.filter(a => !a.role || can(a.role))
})

async function ack(a) { try { await post(`/events/${a.id}/ack`); a.acknowledged = true; emit('ack') } catch {} }
</script>

<template>
  <div v-if="loading && !data" class="skeleton" style="height:96px"></div>

  <template v-else>
    <div class="kpis">
      <router-link v-for="k in kpis" :key="k.label" :to="k.to" class="kpi">
        <span class="v num" :class="k.cls">{{ k.value }}<span v-if="k.of != null" class="of"> / {{ k.of }}</span></span>
        <span class="l">{{ k.label }}<template v-if="k.of != null"> online</template></span>
      </router-link>
    </div>

    <div class="cols">
      <section>
        <h2 class="rows-title">Zu erledigen <span v-if="todo.length" class="muted">{{ todo.length }}</span>
          <router-link to="/alerts" class="more">Alle Alarme</router-link></h2>
        <div class="rows">
          <p v-if="!todo.length" class="calm"><span class="dot ok"></span> Alles in Ordnung, nichts zu tun.</p>
          <div v-for="t in todo.slice(0, TODO_MAX)" :key="t.key" class="trow todo" :class="{ link: t.link }" @click="t.link && router.push(t.link)">
            <span class="dot" :class="t.sev === 'critical' ? 'crit' : t.sev === 'warning' ? 'warn' : ''"></span>
            <div>
              <router-link v-if="t.link" :to="t.link" class="t" @click.stop>{{ t.text }}</router-link>
              <div v-else class="t">{{ t.text }}</div>
              <div class="s">{{ t.sub }}</div>
            </div>
            <button v-if="t.alert" class="btn sm ghost" title="Als gesehen markieren, der Alarm bleibt bis zur Behebung offen" @click.stop="ack(t.alert)">Bestätigen</button>
          </div>
        </div>
        <p v-if="todo.length > TODO_MAX || acked" class="s note">
          <template v-if="todo.length > TODO_MAX">{{ todo.length - TODO_MAX }} weitere. </template><template v-if="acked">{{ acked === 1 ? '1 bestätigter Alarm ist' : `${acked} bestätigte Alarme sind` }} noch nicht behoben.</template>
        </p>
      </section>

      <div>
        <section v-if="areas.length">
          <h2 class="rows-title">Betrieb</h2>
          <div class="rows">
            <router-link v-for="a in areas" :key="a.label" :to="a.to" class="trow link pair">
              <span>{{ a.label }}</span>
              <span :class="a.bad ? (a.crit ? 'is-crit' : 'is-warn') : 'dim'">{{ a.text }}</span>
            </router-link>
          </div>
        </section>

        <section>
          <h2 class="rows-title">Letzte Ausführungen <router-link to="/runs" class="more">Alle</router-link></h2>
          <div class="rows">
            <p v-if="!activity.length" class="calm dim">Noch keine Ausführungen</p>
            <router-link v-for="r in activity" :key="r.id" :to="'/runs/' + r.id" class="trow link pair" :title="`${dt(r.started)}${dur(r) ? ' · ' + dur(r) : ''}`">
              <span class="ellipsis">{{ r.title }}</span>
              <span class="nowrap" :class="r.status === 'failed' ? 'is-crit' : r.status === 'partial' ? 'is-warn' : 'dim'">
                {{ r.status === 'success' ? ago(r.started) : (RUN_STATUS[r.status] || ['', r.status])[1] }}<template v-if="isActive(r) && r.progress != null"> {{ r.progress }} %</template>
              </span>
            </router-link>
          </div>
        </section>
      </div>
    </div>
  </template>
</template>

<style scoped>
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
.kpi { display: flex; flex-direction: column; padding: 18px 22px; border-right: 1px solid var(--border); transition: background .12s ease; }
.kpi:last-child { border-right: 0; }
.kpi:hover { background: var(--surface-2); }
.kpi .v { font-size: 28px; font-weight: 700; letter-spacing: -.02em; line-height: 1.15; }
.kpi .of { font-size: 17px; font-weight: 500; color: var(--text-dim); letter-spacing: 0; }
.kpi .l { color: var(--text-dim); font-size: 13.5px; margin-top: 3px; }
.cols { display: grid; grid-template-columns: minmax(0, 1.7fr) minmax(280px, 1fr); gap: 28px; margin-top: 28px; align-items: start; }
.cols section + section { margin-top: 26px; }
.more { margin-left: auto; font-size: 13px; font-weight: 500; color: var(--text-dim); }
.more:hover { color: var(--text); }
.todo { --cols: 10px minmax(0, 1fr) auto; --cols-sm: 10px minmax(0, 1fr) auto; }
.pair { --cols: minmax(0, 1fr) auto; --cols-sm: minmax(0, 1fr) auto; min-height: 44px; padding-top: 6px; padding-bottom: 6px; }
.calm { display: flex; align-items: center; gap: 14px; margin: 0; padding: 18px; }
.note { margin: 10px 4px 0; color: var(--text-dim); font-size: 13px; }
@media (max-width: 1000px) { .cols { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 820px) {
  .kpis { grid-template-columns: 1fr 1fr; }
  .kpi { padding: 14px 16px; border-bottom: 1px solid var(--border); }
  .kpi:nth-child(2n) { border-right: 0; }
  .kpi:nth-last-child(-n+2):nth-child(odd), .kpi:last-child { border-bottom: 0; }
}
</style>
