<script setup>
import Tag from './Tag.vue'
import RefreshButton from './RefreshButton.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, bytes, dt, duration, ms } from '../utils'
import Bar from './Bar.vue'
import Gauge from './Gauge.vue'
import MetricChart from './MetricChart.vue'

const props = defineProps({ dev: Object, embedded: Boolean }) // embedded: tab inside a host (no own header)
const emit = defineEmits(['changed', 'edit', 'remove'])

const px = computed(() => props.dev.snapshot?.proxmox || {})
const api = computed(() => px.value.api || {})
const sum = computed(() => props.dev.proxmox || {})
const watched = computed(() => new Set(props.dev.watched_names || []))
const tab = ref('guests')
const filter = ref('')
const nodeFilter = ref('')
const onlyRunning = ref(false)
const hours = ref(24)
const history = ref([])
const events = ref([])
const busy = ref('')

async function loadExtras() {
  history.value = (await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)).filter(m => m.cpu != null || m.rtt != null)
  events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`)
}
onMounted(loadExtras)
watch(hours, loadExtras)
const off = on('alert', loadExtras)
onBeforeUnmount(off)

async function refresh() {
  busy.value = 'poll'
  try { await post(`/network/devices/${props.dev.id}/poll`); emit('changed'); await loadExtras() } finally { busy.value = '' }
}

const guests = computed(() => (api.value.guests || [])
  .filter(g => !nodeFilter.value || g.node === nodeFilter.value)
  .filter(g => !onlyRunning.value || g.running)
  .filter(g => !filter.value || `${g.vmid} ${g.name} ${g.tags.join(' ')}`.toLowerCase().includes(filter.value.toLowerCase())))
const nodes = computed(() => api.value.nodes || [])

const ACTION_LABEL = { start: 'Starten', shutdown: 'Herunterfahren', reboot: 'Neu starten', stop: 'Hart stoppen' }
async function action(g, act) {
  const kind = g.type === 'qemu' ? 'VM' : 'Container'
  if (act !== 'start' && !confirm(`${kind} ${g.vmid} „${g.name}“: ${ACTION_LABEL[act]}?${act === 'stop' ? '\n\nAchtung: wie Strom ziehen – ungespeicherte Daten gehen verloren.' : ''}`)) return
  busy.value = `${g.vmid}-${act}`
  try {
    await post(`/network/devices/${props.dev.id}/proxmox/action`, { node: g.node, type: g.type, vmid: g.vmid, action: act })
    toast(`${kind} ${g.name}: ${ACTION_LABEL[act]} ausgelöst`, 'success')
    setTimeout(() => emit('changed'), 5000)
  } finally { busy.value = '' }
}
async function toggleWatch(g) {
  const key = `vm:${g.vmid}`
  const s = new Set(props.dev.watched_names || [])
  s.has(key) ? s.delete(key) : s.add(key)
  await put(`/network/devices/${props.dev.id}/watch-names`, { names: [...s] })
  toast(s.has(key) ? `${g.name} wird überwacht – Alarm, wenn sie nicht läuft` : `${g.name} nicht mehr überwacht`, 'success')
  emit('changed')
}
const failedBackups = computed(() => (api.value.backups || []).filter(b => !b.ok && b.end))
function healthClass(h) { return !h || h === 'UNKNOWN' ? '' : (h === 'PASSED' || h === 'OK') ? 'ok' : 'crit' }
const cpuHist = computed(() => history.value.filter(m => m.cpu != null))
</script>

<template>
  <div v-if="embedded" class="row mb">
    <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">Proxmox-API {{ sum.api_ok ? '✓' : '✕' }}</span>
    <span class="muted small">Proxmox VE {{ sum.version || '' }}<template v-if="sum.cluster"> · Cluster {{ sum.cluster }}</template>
      · {{ sum.nodes_total }} Node(s) · {{ dev.integration_config?.url }} · aktualisiert {{ ago(dev.last_seen) }}</span>
    <div class="spacer"></div>
    <RefreshButton :action="refresh" label="Aktualisieren" />
    <button v-if="can('admin')" @click="emit('edit')">✎ API-Zugang</button>
  </div>
  <!-- HERO -->
  <div v-else class="card hero mb">
    <div class="hero-main">
      <div class="hero-icon" :class="sum.api_ok ? 'online' : 'offline'">▦</div>
      <div style="min-width:0">
        <div class="row" style="gap:10px">
          <h1 style="margin:0">{{ dev.name }}</h1>
          <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'">{{ sum.api_ok ? 'verbunden' : 'API-Fehler' }}</span>
          <span v-if="sum.quorate === false" class="badge crit">kein Quorum</span>
          <Tag v-for="t in dev.tags" :key="t" :name="t" />
        </div>
        <div class="muted small" style="margin-top:4px">
          <strong>Proxmox VE {{ sum.version || '' }}</strong>
          <template v-if="sum.cluster"> · Cluster {{ sum.cluster }}</template>
          · {{ sum.nodes_total }} Node(s) · <span class="mono">{{ dev.integration_config?.url || dev.address }}</span>
        </div>
        <div class="row small" style="margin-top:6px">
          <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">API {{ sum.api_ok ? '✓' : '✕' }}</span>
          <span class="badge" :class="dev.status === 'online' ? 'ok' : 'crit'">{{ dev.method === 'ping' ? `Ping ${ms(dev.rtt)}` : 'SNMP' }}</span>
          <span class="muted">aktualisiert {{ ago(dev.last_seen) }}</span>
        </div>
      </div>
    </div>
    <div class="row">
      <RefreshButton :action="refresh" label="Aktualisieren" />
      <button v-if="can('admin')" class="primary" @click="emit('edit')">✎ Bearbeiten</button>
    </div>
  </div>

  <div v-if="sum.api_error" class="card mb" style="border-color:var(--crit)"><strong>Proxmox-API:</strong> {{ sum.api_error }}</div>
  <div v-if="sum.reported_by" class="card small" style="margin-bottom:12px">Meldungen dieses Clusters kommen gesammelt über
    <router-link :to="`/network/${sum.reported_by.id}`" class="link">{{ sum.reported_by.name }}</router-link>.</div>
  <div v-if="sum.failed_nodes?.length && !sum.api_error" class="card small" style="margin-bottom:12px"><strong>Ersatz-Node aktiv:</strong> Daten kommen von <span class="mono">{{ sum.via }}</span>.
    <div v-for="f in sum.failed_nodes" :key="f.url" class="muted"><span class="mono">{{ f.url }}</span>: {{ f.error }}</div></div>
  <div v-if="sum.pve_update" class="card mb banner">
    <div style="font-size:26px">⬆</div>
    <div style="flex:1"><strong>Update verfügbar: pve-manager {{ sum.pve_update }}</strong> (installiert {{ sum.version }}) · insgesamt {{ sum.updates }} Paket-Updates
      <div class="small muted">Installation in Proxmox unter <em>Node → Updates</em> oder per SSH (<code>apt full-upgrade</code>).</div></div>
  </div>

  <!-- KPI -->
  <div class="grid kpis mb">
    <div class="card kpi-gauges">
      <Gauge :value="sum.cpu" label="CPU" :sub="sum.nodes_online > 1 ? 'Ø aller Nodes' : ''" />
      <Gauge :value="sum.mem" label="RAM" :sub="sum.nodes_online > 1 ? 'Ø aller Nodes' : ''" />
      <Gauge :value="sum.storage_max" label="Storage" :warn="80" sub="höchste Belegung" />
    </div>
    <div class="card stat"><div class="label">Nodes</div>
      <div class="value" :style="{ color: sum.nodes_online < sum.nodes_total ? 'var(--crit)' : '' }">{{ sum.nodes_online }}<span class="muted" style="font-size:16px"> / {{ sum.nodes_total }}</span></div>
      <div class="sub">{{ sum.quorate === false ? 'Quorum verloren!' : sum.cluster ? 'Quorum ok' : 'Einzelserver' }}</div></div>
    <div class="card stat"><div class="label">Gäste aktiv</div>
      <div class="value">{{ sum.guests_running }}<span class="muted" style="font-size:16px"> / {{ sum.guests_total }}</span></div>
      <div class="sub" :style="{ color: sum.watched_down?.length ? 'var(--crit)' : '' }">{{ sum.watched_down?.length ? `${sum.watched_down.length} überwacht gestoppt` : `${sum.vms} VMs · ${sum.containers} Container` }}</div></div>
    <div class="card stat"><div class="label">Backups (7 Tage)</div>
      <div class="value" :style="{ color: sum.backups_failed ? 'var(--crit)' : 'var(--ok)' }">{{ sum.backups_ok }}<span class="muted" style="font-size:16px"> ok</span></div>
      <div class="sub" :style="{ color: sum.backups_failed ? 'var(--crit)' : '' }">{{ sum.backups_failed ? `${sum.backups_failed} fehlgeschlagen` : 'keine Fehler' }}</div></div>
    <div class="card stat"><div class="label">Updates / Disks</div>
      <div class="value" style="font-size:20px" :style="{ color: sum.updates ? 'var(--warn)' : '' }">{{ sum.updates ?? '–' }} <span class="muted" style="font-size:13px">Updates</span></div>
      <div class="sub" :style="{ color: sum.disks_bad ? 'var(--crit)' : '' }">{{ sum.disks_bad ? `${sum.disks_bad} Disk(s) mit SMART-Fehler` : 'SMART ok' }}</div></div>
  </div>

  <div v-if="events.length" class="card mb" style="border-color: color-mix(in srgb, var(--crit) 50%, transparent)">
    <h2>Offene Alarme ({{ events.length }})</h2>
    <div v-for="e in events" :key="e.id" class="row" style="padding:3px 0"><span class="badge" :class="e.severity">{{ e.severity }}</span> {{ e.message }} <span class="muted small">{{ ago(e.started) }}</span></div>
  </div>

  <!-- NODES -->
  <div class="grid g3 mb">
    <div v-for="n in nodes" :key="n.name" class="card">
      <div class="row between"><h3 style="margin:0"><span class="dot" :class="n.online ? 'ok' : 'crit'"></span> {{ n.name }}</h3>
        <span class="small muted">{{ n.online ? `seit ${duration(n.uptime)}` : 'offline' }}</span></div>
      <template v-if="n.online">
        <div class="small muted" style="margin:4px 0 8px">{{ n.cpu_model }} · {{ n.maxcpu }} Threads · Kernel {{ n.kernel }}</div>
        <div class="col" style="gap:4px">
          <div class="row small" style="flex-wrap:nowrap"><span style="width:56px">CPU</span><div style="flex:1"><Bar :value="n.cpu" /></div></div>
          <div class="row small" style="flex-wrap:nowrap"><span style="width:56px">RAM</span><div style="flex:1"><Bar :value="n.mem" /></div></div>
          <div class="row small" style="flex-wrap:nowrap"><span style="width:56px">Root-FS</span><div style="flex:1"><Bar :value="n.rootfs" :warn="80" /></div></div>
        </div>
        <div class="row small mt">
          <span class="badge" :class="n.subscription?.status === 'active' ? 'ok' : ''">Subscription: {{ n.subscription?.status === 'active' ? `aktiv (${n.subscription.level})` : 'keine' }}</span>
          <span v-if="n.updates" class="badge warn">{{ n.updates }} Updates</span>
          <span v-else-if="n.updates === null" class="badge" title="Token ohne Sys.Modify">Updates: keine Rechte</span>
          <span v-if="n.loadavg" class="muted">Load {{ n.loadavg.join(' / ') }}</span>
        </div>
      </template>
    </div>
  </div>

  <!-- TABS -->
  <div class="card mb">
    <div class="tabs" style="margin-bottom:10px">
      <button :class="{ active: tab === 'guests' }" @click="tab = 'guests'">VMs &amp; Container ({{ (api.guests || []).length }})</button>
      <button :class="{ active: tab === 'storage' }" @click="tab = 'storage'">Storage ({{ (api.storages || []).length }})</button>
      <button :class="{ active: tab === 'backups' }" @click="tab = 'backups'">Backups{{ failedBackups.length ? ` ⚠ ${failedBackups.length}` : '' }}</button>
      <button :class="{ active: tab === 'disks' }" @click="tab = 'disks'">Festplatten</button>
      <button :class="{ active: tab === 'updates' }" @click="tab = 'updates'">Updates</button>
    </div>

    <template v-if="tab === 'guests'">
      <div class="row mb">
        <input v-model="filter" placeholder="Filter: ID, Name, Tag" style="max-width:240px" />
        <select v-if="nodes.length > 1" v-model="nodeFilter" style="width:auto"><option value="">alle Nodes</option><option v-for="n in nodes" :key="n.name">{{ n.name }}</option></select>
        <label class="check"><input v-model="onlyRunning" type="checkbox" /> nur laufende</label>
        <span class="hint">★ = überwachen: Alarm, wenn die VM nicht läuft</span>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th></th><th>ID</th><th>Name</th><th>Node</th><th>Status</th><th style="width:110px">CPU</th><th style="width:110px">RAM</th><th>Uptime</th><th></th></tr></thead>
        <tr v-for="g in guests" :key="g.type + g.vmid" :style="{ opacity: g.running || watched.has(`vm:${g.vmid}`) ? 1 : .6 }">
          <td><button v-if="can('operator')" class="ghost sm" @click="toggleWatch(g)">{{ watched.has(`vm:${g.vmid}`) ? '★' : '☆' }}</button></td>
          <td class="mono">{{ g.vmid }}</td>
          <td><strong>{{ g.name }}</strong> <span class="badge small">{{ g.type === 'qemu' ? 'VM' : 'CT' }}</span>
            <span v-for="t in g.tags" :key="t" class="tag">{{ t }}</span><span v-if="g.lock" class="badge warn">🔒 {{ g.lock }}</span></td>
          <td class="small">{{ g.node }}</td>
          <td><span class="badge" :class="g.running ? 'ok' : watched.has(`vm:${g.vmid}`) ? 'crit' : ''">{{ g.status }}</span></td>
          <td><Bar v-if="g.running" :value="g.cpu" /><span v-else class="muted">–</span></td>
          <td><Bar v-if="g.running" :value="g.mem" /><span v-else class="muted">–</span></td>
          <td class="small nowrap">{{ g.running ? duration(g.uptime) : '–' }}</td>
          <td class="right nowrap" v-if="can('operator')">
            <button v-if="!g.running" class="sm" :disabled="!!busy" @click="action(g, 'start')">▶ Start</button>
            <template v-else>
              <button class="sm" :disabled="!!busy" @click="action(g, 'shutdown')">Herunterfahren</button>
              <button class="sm" :disabled="!!busy" @click="action(g, 'reboot')">Neustart</button>
              <button class="sm danger" :disabled="!!busy" @click="action(g, 'stop')">Stopp</button>
            </template>
          </td>
        </tr>
        <tr v-if="!guests.length"><td colspan="9" class="empty">Keine VMs/Container</td></tr>
      </table></div>
    </template>

    <template v-if="tab === 'storage'">
      <table>
        <thead><tr><th>Storage</th><th>Node</th><th>Typ</th><th>Inhalt</th><th style="width:240px">Belegung</th></tr></thead>
        <tr v-for="st in api.storages" :key="st.node + st.name">
          <td><strong>{{ st.name }}</strong> <span v-if="st.shared" class="tag">shared</span></td><td class="small">{{ st.node }}</td>
          <td class="small">{{ st.type }}</td><td class="small muted">{{ st.content }}</td>
          <td><Bar :value="st.percent" :warn="80" /><div class="small muted">{{ bytes(st.used) }} / {{ bytes(st.total) }}</div></td>
        </tr>
      </table>
    </template>

    <template v-if="tab === 'backups'">
      <h3>Backup-Jobs</h3>
      <table class="small mb"><tr v-for="j in api.backup_jobs" :key="j.id"><td><strong>{{ j.id }}</strong></td><td>{{ j.schedule }}</td>
        <td>→ {{ j.storage }}</td><td>VMs: {{ j.vmids }}</td><td>{{ j.mode }}</td><td><span class="badge" :class="j.enabled ? 'ok' : ''">{{ j.enabled ? 'aktiv' : 'aus' }}</span></td></tr>
        <tr v-if="!(api.backup_jobs || []).length"><td class="muted">Keine Backup-Jobs (oder keine Leserechte)</td></tr></table>
      <h3>Letzte Backups (7 Tage)</h3>
      <table class="small"><thead><tr><th>Zeit</th><th>Node</th><th>VM/CT</th><th>Status</th></tr></thead>
        <tr v-for="(b, i) in api.backups" :key="i"><td class="nowrap">{{ dt(new Date(b.start * 1000)) }}</td><td>{{ b.node }}</td><td>{{ b.vmid || 'Job' }}</td>
          <td><span class="badge" :class="b.ok ? 'ok' : b.end ? 'crit' : 'running'">{{ b.ok ? 'OK' : b.end ? b.status : 'läuft' }}</span></td></tr>
        <tr v-if="!(api.backups || []).length"><td colspan="4" class="muted">Keine Backups in den letzten 7 Tagen</td></tr></table>
    </template>

    <template v-if="tab === 'disks'">
      <table><thead><tr><th>Node</th><th>Gerät</th><th>Modell</th><th>Typ</th><th>Größe</th><th>Verwendung</th><th>SMART</th><th>Verschleiß</th></tr></thead>
        <template v-for="n in nodes" :key="n.name">
          <tr v-for="dk in n.disks || []" :key="n.name + dk.dev"><td class="small">{{ n.name }}</td><td class="mono small">{{ dk.dev }}</td><td class="small">{{ dk.model }}</td>
            <td class="small">{{ dk.type }}</td><td class="small">{{ bytes(dk.size) }}</td><td class="small">{{ dk.used }}</td>
            <td><span class="badge" :class="healthClass(dk.health)">{{ dk.health || '?' }}</span></td>
            <td class="small">{{ dk.wearout != null && dk.wearout !== 'N/A' ? `${dk.wearout}% übrig` : '–' }}</td></tr>
        </template>
      </table>
    </template>

    <template v-if="tab === 'updates'">
      <div v-for="n in nodes" :key="n.name" class="mb">
        <h3>{{ n.name }} <span v-if="n.updates" class="badge warn">{{ n.updates }}</span></h3>
        <div v-if="n.update_packages?.length" class="mono small" style="max-height:220px;overflow:auto">
          <div v-for="u in n.update_packages" :key="u">{{ u }}</div></div>
        <p v-else-if="n.updates === null" class="muted small">Keine Berechtigung (Token braucht Sys.Modify für die Update-Liste).</p>
        <p v-else class="muted small">Keine ausstehenden Updates.</p>
      </div>
    </template>
  </div>

  <div v-if="cpuHist.length" class="card mb">
    <div class="row between mb"><h2 style="margin:0">Verlauf (Ø Nodes)</h2>
      <select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
    <MetricChart :data="cpuHist" :max="100" :format="v => v == null ? '–' : Math.round(v) + '%'"
      :series="[{ key: 'cpu', label: 'CPU', color: '#3b82f6' }, { key: 'mem', label: 'RAM', color: '#a855f7' }]" />
  </div>

  <div v-if="can('admin')" class="row"><button class="danger" @click="emit('remove')">Verbindung entfernen</button></div>
</template>

<style scoped>
.hero { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(120deg, color-mix(in srgb, var(--accent) 14%, var(--bg2)), var(--bg2) 60%); }
.hero-main { display: flex; gap: 16px; align-items: center; min-width: 0; }
.hero-icon { width: 56px; height: 56px; border-radius: 14px; display: grid; place-items: center; font-size: 30px; color: #fff; background: var(--muted); flex-shrink: 0; }
.hero-icon.online { background: var(--accent); }
.hero-icon.offline { background: var(--crit); }
.banner { display: flex; align-items: center; gap: 14px; border-color: color-mix(in srgb, var(--warn) 60%, transparent);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg2)); }
.kpis { grid-template-columns: minmax(330px, 1.8fr) repeat(4, minmax(140px, 1fr)); }
.kpi-gauges { display: flex; justify-content: space-around; align-items: center; gap: 6px; flex-wrap: nowrap; }
@media (max-width: 1200px) { .kpis { grid-template-columns: 1fr 1fr; } }
</style>
