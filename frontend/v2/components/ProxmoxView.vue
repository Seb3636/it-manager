<script setup>
// Reiche Proxmox-Ansicht für die v2-Geräteseite: KPI-Kacheln, Node-Karten mit Auslastung,
// Tabs (Gäste/Storage/Backups/Festplatten/Updates), Live-Steuerung der Gäste, Verlaufsdiagramm.
// Body-only: die Kopfzeile (Name/Status/Abfragen/Pausieren/Bearbeiten) liefert DeviceDetail.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, bytes, dt, duration } from '../../src/utils'
import MetricChart from '../../src/components/MetricChart.vue'

const props = defineProps({ dev: Object })
const emit = defineEmits(['changed'])

const px = computed(() => props.dev.snapshot?.proxmox || {})
const api = computed(() => px.value.api || {})
const sum = computed(() => props.dev.proxmox || {})
const watched = computed(() => new Set(props.dev.watched_names || []))
const nodes = computed(() => api.value.nodes || [])

const tab = ref('guests')
const filter = ref('')
const nodeFilter = ref('')
const onlyRunning = ref(false)
const hours = ref(24)
const history = ref([])
const events = ref([])
const busy = ref('')

const PCT = v => v == null ? '–' : Math.round(v) + '%'
const tint = v => `var(--${v == null ? 'muted' : v >= 90 ? 'crit' : v >= 75 ? 'warn' : 'ok'})`

async function loadExtras() {
  try {
    history.value = (await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)).filter(m => m.cpu != null)
    events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`)
  } catch { /* ignore */ }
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
  .filter(g => !filter.value || `${g.vmid} ${g.name} ${(g.tags || []).join(' ')}`.toLowerCase().includes(filter.value.toLowerCase())))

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
</script>

<template>
  <!-- API-Fehler -->
  <div v-if="sum.api_error" class="card err" style="margin-bottom:16px"><strong>Proxmox-API:</strong> {{ sum.api_error }}</div>

  <div v-if="sum.reported_by" class="card small" style="margin-bottom:16px">Meldungen dieses Clusters kommen gesammelt über
    <router-link :to="`/network/${sum.reported_by.id}`" class="link">{{ sum.reported_by.name }}</router-link>.</div>
  <div v-if="sum.failed_nodes?.length && !sum.api_error" class="card small" style="margin-bottom:16px"><strong>Ersatz-Node aktiv:</strong> Daten kommen von <span class="mono">{{ sum.via }}</span>.
    <div v-for="f in sum.failed_nodes" :key="f.url" class="muted"><span class="mono">{{ f.url }}</span>: {{ f.error }}</div></div>

  <!-- Update-Banner -->
  <div v-if="sum.pve_update" class="card banner" style="margin-bottom:16px">
    <div style="font-size:26px">⬆</div>
    <div style="flex:1"><strong>Update verfügbar: pve-manager {{ sum.pve_update }}</strong> (installiert {{ sum.version }}) · insgesamt {{ sum.updates }} Paket-Updates
      <div class="small muted">Installation in Proxmox unter <em>Node → Updates</em> oder per SSH (<code>apt full-upgrade</code>).</div></div>
  </div>

  <!-- KPI-Kacheln -->
  <div class="grid tiles" style="margin-bottom:18px">
    <div class="tile" :style="{ '--tint': tint(sum.cpu) }">
      <div class="tile-top"><div class="ico">◴</div><div class="muted small">Ø aller Nodes</div></div>
      <div class="value">{{ PCT(sum.cpu) }}</div><div class="label">CPU</div>
      <div class="meter" :class="sum.cpu >= 90 ? 'crit' : sum.cpu >= 75 ? 'warn' : ''" style="margin-top:10px"><span :style="{ width: Math.min(100, sum.cpu || 0) + '%' }"></span></div>
    </div>
    <div class="tile" :style="{ '--tint': tint(sum.mem) }">
      <div class="tile-top"><div class="ico">▨</div><div class="muted small">Ø aller Nodes</div></div>
      <div class="value">{{ PCT(sum.mem) }}</div><div class="label">Arbeitsspeicher</div>
      <div class="meter" :class="sum.mem >= 90 ? 'crit' : sum.mem >= 75 ? 'warn' : ''" style="margin-top:10px"><span :style="{ width: Math.min(100, sum.mem || 0) + '%' }"></span></div>
    </div>
    <div class="tile" :style="{ '--tint': tint(sum.storage_max) }">
      <div class="tile-top"><div class="ico">▤</div><div class="muted small">höchste Belegung</div></div>
      <div class="value">{{ PCT(sum.storage_max) }}</div><div class="label">Storage</div>
      <div class="meter" :class="sum.storage_max >= 90 ? 'crit' : sum.storage_max >= 80 ? 'warn' : ''" style="margin-top:10px"><span :style="{ width: Math.min(100, sum.storage_max || 0) + '%' }"></span></div>
    </div>
    <div class="tile" :style="{ '--tint': sum.nodes_online < sum.nodes_total ? 'var(--crit)' : 'var(--ok)' }">
      <div class="tile-top"><div class="ico">▦</div><div class="muted small">{{ sum.quorate === false ? 'Quorum verloren!' : sum.cluster ? 'Quorum ok' : 'Einzelserver' }}</div></div>
      <div class="value" :style="{ color: sum.nodes_online < sum.nodes_total ? 'var(--crit)' : '' }">{{ sum.nodes_online ?? '–' }}<span class="muted" style="font-size:18px"> / {{ sum.nodes_total ?? '–' }}</span></div>
      <div class="label">Nodes online</div>
    </div>
    <div class="tile" style="--tint:var(--accent)">
      <div class="tile-top"><div class="ico">❏</div><div class="muted small">{{ sum.vms ?? 0 }} VMs · {{ sum.containers ?? 0 }} CT</div></div>
      <div class="value">{{ sum.guests_running ?? '–' }}<span class="muted" style="font-size:18px"> / {{ sum.guests_total ?? '–' }}</span></div>
      <div class="label" :style="{ color: sum.watched_down?.length ? 'var(--crit)' : '' }">{{ sum.watched_down?.length ? `${sum.watched_down.length} überwacht gestoppt` : 'Gäste aktiv' }}</div>
    </div>
    <div class="tile" :style="{ '--tint': sum.backups_failed ? 'var(--crit)' : 'var(--ok)' }">
      <div class="tile-top"><div class="ico">⟳</div><div class="muted small">7 Tage</div></div>
      <div class="value" :style="{ color: sum.backups_failed ? 'var(--crit)' : 'var(--ok)' }">{{ sum.backups_ok ?? 0 }}<span class="muted" style="font-size:18px"> ok</span></div>
      <div class="label" :style="{ color: sum.backups_failed ? 'var(--crit)' : '' }">{{ sum.backups_failed ? `${sum.backups_failed} fehlgeschlagen` : 'Backups ok' }}</div>
    </div>
    <div class="tile" :style="{ '--tint': sum.updates ? 'var(--warn)' : 'var(--ok)' }">
      <div class="tile-top"><div class="ico">⬆</div><div class="muted small">{{ sum.disks_bad ? `${sum.disks_bad} Disk-Fehler` : 'SMART ok' }}</div></div>
      <div class="value" :style="{ color: sum.updates ? 'var(--warn)' : '' }">{{ sum.updates ?? '–' }}</div>
      <div class="label">Paket-Updates</div>
    </div>
  </div>

  <!-- offene Alarme -->
  <div v-if="events.length" class="card err" style="margin-bottom:18px">
    <h3 style="margin:0 0 8px;font-size:15px">Offene Alarme ({{ events.length }})</h3>
    <div v-for="e in events" :key="e.id" class="row" style="gap:8px;padding:3px 0">
      <span class="badge" :class="e.severity">{{ e.severity }}</span><span class="grow ellipsis">{{ e.message }}</span><span class="muted small nowrap">{{ ago(e.started) }}</span>
    </div>
  </div>

  <!-- Nodes -->
  <div v-if="nodes.length" class="grid g-nodes" style="margin-bottom:18px">
    <div v-for="n in nodes" :key="n.name" class="card">
      <div class="row" style="justify-content:space-between">
        <h3 style="margin:0;font-size:15px"><span class="dot" :class="n.online ? 'ok' : 'crit'"></span> {{ n.name }}</h3>
        <span class="muted small">{{ n.online ? `seit ${duration(n.uptime)}` : 'offline' }}</span>
      </div>
      <template v-if="n.online">
        <div class="muted small ellipsis" style="margin:6px 0 10px" :title="n.cpu_model">{{ n.cpu_model }} · {{ n.maxcpu }} Threads · Kernel {{ n.kernel }}</div>
        <div class="metric-row"><span>CPU</span><div class="meter" :class="n.cpu >= 90 ? 'crit' : n.cpu >= 75 ? 'warn' : ''"><span :style="{ width: Math.min(100, n.cpu || 0) + '%' }"></span></div><span>{{ PCT(n.cpu) }}</span></div>
        <div class="metric-row"><span>RAM</span><div class="meter" :class="n.mem >= 90 ? 'crit' : n.mem >= 75 ? 'warn' : ''"><span :style="{ width: Math.min(100, n.mem || 0) + '%' }"></span></div><span>{{ PCT(n.mem) }}</span></div>
        <div class="metric-row"><span>Root-FS</span><div class="meter" :class="n.rootfs >= 90 ? 'crit' : n.rootfs >= 80 ? 'warn' : ''"><span :style="{ width: Math.min(100, n.rootfs || 0) + '%' }"></span></div><span>{{ PCT(n.rootfs) }}</span></div>
        <div class="row wrap" style="gap:6px;margin-top:10px">
          <span class="badge" :class="n.subscription?.status === 'active' ? 'ok' : ''">{{ n.subscription?.status === 'active' ? `Sub: ${n.subscription.level}` : 'keine Subscription' }}</span>
          <span v-if="n.updates" class="badge warn">{{ n.updates }} Updates</span>
          <span v-else-if="n.updates === null" class="badge" title="Token ohne Sys.Modify">Updates: keine Rechte</span>
          <span v-if="n.loadavg" class="muted small">Load {{ n.loadavg.join(' / ') }}</span>
        </div>
      </template>
    </div>
  </div>

  <!-- Tabs -->
  <div class="card" style="margin-bottom:18px">
    <div class="ptabs">
      <button :class="{ active: tab === 'guests' }" @click="tab = 'guests'">VMs &amp; Container <span class="cnt">{{ (api.guests || []).length }}</span></button>
      <button :class="{ active: tab === 'storage' }" @click="tab = 'storage'">Storage <span class="cnt">{{ (api.storages || []).length }}</span></button>
      <button :class="{ active: tab === 'backups' }" @click="tab = 'backups'">Backups<span v-if="failedBackups.length" class="cnt crit">⚠ {{ failedBackups.length }}</span></button>
      <button :class="{ active: tab === 'disks' }" @click="tab = 'disks'">Festplatten</button>
      <button :class="{ active: tab === 'updates' }" @click="tab = 'updates'">Updates</button>
    </div>

    <!-- Gäste -->
    <template v-if="tab === 'guests'">
      <div class="row wrap" style="gap:10px;margin:14px 0">
        <input v-model="filter" placeholder="Filter: ID, Name, Tag" style="max-width:240px" />
        <select v-if="nodes.length > 1" v-model="nodeFilter" style="width:auto"><option value="">alle Nodes</option><option v-for="n in nodes" :key="n.name">{{ n.name }}</option></select>
        <label class="row" style="gap:6px"><input v-model="onlyRunning" type="checkbox" style="width:auto" /> nur laufende</label>
        <span class="muted small right">★ = überwachen (Alarm, wenn gestoppt)</span>
      </div>
      <div class="ptable-wrap">
        <table class="ptable">
          <thead><tr><th style="width:30px"></th><th style="width:60px">ID</th><th>Name</th><th>Node</th><th>Status</th><th style="width:130px">CPU</th><th style="width:130px">RAM</th><th>Uptime</th><th></th></tr></thead>
          <tbody>
            <tr v-for="g in guests" :key="g.type + g.vmid" :style="{ opacity: g.running || watched.has(`vm:${g.vmid}`) ? 1 : .55 }">
              <td><button v-if="can('operator')" class="star" :class="{ on: watched.has(`vm:${g.vmid}`) }" @click="toggleWatch(g)">{{ watched.has(`vm:${g.vmid}`) ? '★' : '☆' }}</button></td>
              <td class="mono">{{ g.vmid }}</td>
              <td><strong>{{ g.name }}</strong> <span class="badge sm">{{ g.type === 'qemu' ? 'VM' : 'CT' }}</span>
                <span v-for="t in g.tags" :key="t" class="tag">{{ t }}</span><span v-if="g.lock" class="badge warn sm">🔒 {{ g.lock }}</span></td>
              <td class="small">{{ g.node }}</td>
              <td><span class="badge sm" :class="g.running ? 'ok' : watched.has(`vm:${g.vmid}`) ? 'crit' : ''">{{ g.status }}</span></td>
              <td><template v-if="g.running"><div class="meter" :class="g.cpu >= 90 ? 'crit' : g.cpu >= 75 ? 'warn' : ''"><span :style="{ width: Math.min(100, g.cpu || 0) + '%' }"></span></div></template><span v-else class="muted">–</span></td>
              <td><template v-if="g.running"><div class="meter" :class="g.mem >= 90 ? 'crit' : g.mem >= 75 ? 'warn' : ''"><span :style="{ width: Math.min(100, g.mem || 0) + '%' }"></span></div></template><span v-else class="muted">–</span></td>
              <td class="small nowrap">{{ g.running ? duration(g.uptime) : '–' }}</td>
              <td class="right nowrap">
                <template v-if="can('operator') && dev.status === 'online'">
                  <button v-if="!g.running" class="btn sm ghost" :disabled="!!busy" @click="action(g, 'start')">▶ Start</button>
                  <template v-else>
                    <button class="btn sm ghost" :disabled="!!busy" @click="action(g, 'shutdown')" title="Herunterfahren">⏻</button>
                    <button class="btn sm ghost" :disabled="!!busy" @click="action(g, 'reboot')" title="Neu starten">⟳</button>
                    <button class="btn sm ghost" style="color:var(--crit)" :disabled="!!busy" @click="action(g, 'stop')" title="Hart stoppen">■</button>
                  </template>
                </template>
              </td>
            </tr>
            <tr v-if="!guests.length"><td colspan="9" class="empty" style="padding:24px">Keine VMs/Container</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- Storage -->
    <template v-if="tab === 'storage'">
      <div class="ptable-wrap" style="margin-top:14px">
        <table class="ptable">
          <thead><tr><th>Storage</th><th>Node</th><th>Typ</th><th>Inhalt</th><th style="width:280px">Belegung</th></tr></thead>
          <tbody>
            <tr v-for="st in api.storages" :key="st.node + st.name">
              <td><strong>{{ st.name }}</strong> <span v-if="st.shared" class="tag">shared</span></td>
              <td class="small">{{ st.node }}</td><td class="small">{{ st.type }}</td><td class="small muted ellipsis">{{ st.content }}</td>
              <td><div class="meter" :class="st.percent >= 90 ? 'crit' : st.percent >= 80 ? 'warn' : ''"><span :style="{ width: Math.min(100, st.percent || 0) + '%' }"></span></div>
                <div class="small muted" style="margin-top:3px">{{ bytes(st.used) }} / {{ bytes(st.total) }} ({{ PCT(st.percent) }})</div></td>
            </tr>
            <tr v-if="!(api.storages || []).length"><td colspan="5" class="empty" style="padding:24px">Kein Storage</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- Backups -->
    <template v-if="tab === 'backups'">
      <h4 style="margin:16px 0 8px">Backup-Jobs</h4>
      <div class="ptable-wrap">
        <table class="ptable">
          <tbody>
            <tr v-for="j in api.backup_jobs" :key="j.id"><td><strong>{{ j.id }}</strong></td><td class="small">{{ j.schedule }}</td>
              <td class="small">→ {{ j.storage }}</td><td class="small">VMs: {{ j.vmids }}</td><td class="small">{{ j.mode }}</td>
              <td><span class="badge sm" :class="j.enabled ? 'ok' : ''">{{ j.enabled ? 'aktiv' : 'aus' }}</span></td></tr>
            <tr v-if="!(api.backup_jobs || []).length"><td class="muted" style="padding:14px">Keine Backup-Jobs (oder keine Leserechte)</td></tr>
          </tbody>
        </table>
      </div>
      <h4 style="margin:18px 0 8px">Letzte Backups (7 Tage)</h4>
      <div class="ptable-wrap">
        <table class="ptable">
          <thead><tr><th>Zeit</th><th>Node</th><th>VM/CT</th><th>Status</th></tr></thead>
          <tbody>
            <tr v-for="(b, i) in api.backups" :key="i"><td class="small nowrap">{{ dt(new Date(b.start * 1000)) }}</td><td class="small">{{ b.node }}</td><td class="small">{{ b.vmid || 'Job' }}</td>
              <td><span class="badge sm" :class="b.ok ? 'ok' : b.end ? 'crit' : 'info'">{{ b.ok ? 'OK' : b.end ? b.status : 'läuft' }}</span></td></tr>
            <tr v-if="!(api.backups || []).length"><td colspan="4" class="empty" style="padding:24px">Keine Backups in den letzten 7 Tagen</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- Festplatten -->
    <template v-if="tab === 'disks'">
      <div class="ptable-wrap" style="margin-top:14px">
        <table class="ptable">
          <thead><tr><th>Node</th><th>Gerät</th><th>Modell</th><th>Typ</th><th>Größe</th><th>Verwendung</th><th>SMART</th><th>Verschleiß</th></tr></thead>
          <tbody>
            <template v-for="n in nodes" :key="n.name">
              <tr v-for="dk in n.disks || []" :key="n.name + dk.dev"><td class="small">{{ n.name }}</td><td class="mono small">{{ dk.dev }}</td><td class="small ellipsis">{{ dk.model }}</td>
                <td class="small">{{ dk.type }}</td><td class="small nowrap">{{ bytes(dk.size) }}</td><td class="small">{{ dk.used }}</td>
                <td><span class="badge sm" :class="healthClass(dk.health)">{{ dk.health || '?' }}</span></td>
                <td class="small">{{ dk.wearout != null && dk.wearout !== 'N/A' ? `${dk.wearout}% übrig` : '–' }}</td></tr>
            </template>
            <tr v-if="!nodes.some(n => (n.disks || []).length)"><td colspan="8" class="empty" style="padding:24px">Keine Festplatten-Infos (Token braucht ggf. mehr Rechte)</td></tr>
          </tbody>
        </table>
      </div>
    </template>

    <!-- Updates -->
    <template v-if="tab === 'updates'">
      <div v-for="n in nodes" :key="n.name" style="margin-top:16px">
        <h4 style="margin:0 0 6px">{{ n.name }} <span v-if="n.updates" class="badge warn sm">{{ n.updates }}</span></h4>
        <div v-if="n.update_packages?.length" class="mono small pkglist">
          <div v-for="u in n.update_packages" :key="u">{{ u }}</div></div>
        <p v-else-if="n.updates === null" class="muted small">Keine Berechtigung (Token braucht Sys.Modify für die Update-Liste).</p>
        <p v-else class="muted small">Keine ausstehenden Updates.</p>
      </div>
    </template>
  </div>

  <!-- Verlauf -->
  <div v-if="history.length" class="card" style="margin-bottom:18px">
    <div class="row" style="justify-content:space-between;margin-bottom:10px">
      <h3 style="margin:0;font-size:15px">Verlauf (Ø Nodes)</h3>
      <select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select>
    </div>
    <MetricChart :data="history" :max="100" :format="v => v == null ? '–' : Math.round(v) + '%'"
      :series="[{ key: 'cpu', label: 'CPU', color: '#60a5fa' }, { key: 'mem', label: 'RAM', color: '#a855f7' }]" />
  </div>
</template>

<style scoped>
.err { border-color: color-mix(in srgb, var(--crit) 50%, var(--border)); }
.banner { display: flex; align-items: center; gap: 14px; border-color: color-mix(in srgb, var(--warn) 55%, transparent);
  background: color-mix(in srgb, var(--warn) 9%, var(--surface)); }
.grid.g-nodes { grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 16px; }
.metric-row { display: grid; grid-template-columns: 62px 1fr 44px; align-items: center; gap: 10px; font-size: 12.5px; color: var(--text-dim); margin: 5px 0; }
.metric-row > span:last-child { text-align: right; }

.ptabs { display: flex; gap: 4px; border-bottom: 1px solid var(--border); overflow-x: auto; }
.ptabs button { background: transparent; border: 0; border-bottom: 2px solid transparent; color: var(--muted);
  padding: 8px 14px 10px; cursor: pointer; white-space: nowrap; font-size: 14px; font-weight: 500; }
.ptabs button:hover { color: var(--text); }
.ptabs button.active { color: var(--text); border-bottom-color: var(--accent); font-weight: 700; }
.ptabs .cnt { font-size: 11px; color: var(--text-dim); margin-left: 5px; background: var(--surface-2); padding: 1px 7px; border-radius: 999px; }
.ptabs .cnt.crit { color: var(--crit); background: color-mix(in srgb, var(--crit) 16%, transparent); }

.ptable-wrap { overflow-x: auto; }
.ptable { width: 100%; border-collapse: collapse; font-size: 13px; }
.ptable thead th { text-align: left; font-weight: 600; color: var(--muted); font-size: 11.5px; text-transform: uppercase; letter-spacing: .03em;
  padding: 6px 10px; border-bottom: 1px solid var(--border); white-space: nowrap; }
.ptable tbody td { padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: middle; }
.ptable tbody tr:hover td { background: var(--surface-2); }
.ptable tbody tr:last-child td { border-bottom: 0; }
.ptable .ellipsis { max-width: 220px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ptable .meter { min-width: 80px; }

.badge.sm, .tag { font-size: 11px; padding: 1px 7px; }
.tag { display: inline-block; border-radius: 6px; background: var(--surface-2); color: var(--muted); margin-left: 4px; border: 1px solid var(--border); }
.star { background: none; border: 0; cursor: pointer; font-size: 16px; color: var(--text-dim); padding: 0; line-height: 1; }
.star.on { color: var(--warn); }
.pkglist { max-height: 220px; overflow: auto; background: var(--surface-2); border-radius: 10px; padding: 10px 12px; }
</style>
