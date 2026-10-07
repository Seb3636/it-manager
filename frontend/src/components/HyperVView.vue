<script setup>
// Hyper-V tab of a Windows host: host resources, virtual switches, VMs with state, resources, checkpoints, replication
import { computed, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { can, toast } from '../store'
import { ago, bytes, duration } from '../utils'
import Bar from './Bar.vue'
import RefreshButton from './RefreshButton.vue'

const props = defineProps({ host: Object })
const hv = ref(null)
const busy = ref('')
const filter = ref('')
const open = ref(null)
async function load() { hv.value = await get(`/hosts/${props.host.id}/hyperv`) }
onMounted(load)
async function refresh() { hv.value = await post(`/hosts/${props.host.id}/hyperv/refresh`) }

const data = computed(() => hv.value?.data || null)
const vms = computed(() => (data.value?.vms || []).filter(v => !filter.value || `${v.name} ${(v.ips || []).join(' ')} ${v.notes || ''}`
  .toLowerCase().includes(filter.value.toLowerCase())).sort((a, b) => (a.state !== 'Running') - (b.state !== 'Running') || a.name.localeCompare(b.name)))
const running = computed(() => (data.value?.vms || []).filter(v => v.state === 'Running'))
const assigned = computed(() => running.value.reduce((n, v) => n + (v.mem_assigned || 0), 0))
const vcpus = computed(() => running.value.reduce((n, v) => n + (v.cpus || 0), 0))

const STATE = { Running: ['ok', 'läuft'], Off: ['', 'aus'], Saved: ['warn', 'gespeichert'], Paused: ['warn', 'angehalten'],
  Starting: ['warn', 'startet'], Stopping: ['warn', 'fährt herunter'], Saving: ['warn', 'speichert'], Resuming: ['warn', 'fortsetzen'] }
const st = v => STATE[v.state] || ['', v.state]
const HEARTBEAT = { OkApplicationsHealthy: ['ok', 'OK'], OkApplicationsUnknown: ['ok', 'OK'], LostCommunication: ['crit', 'keine Verbindung'],
  NoContact: ['warn', 'kein Kontakt'], Error: ['crit', 'Fehler'], Paused: ['', 'pausiert'] }
const hb = v => HEARTBEAT[v.heartbeat] || ['', v.heartbeat || '–']
const cpAge = v => v.oldest_checkpoint ? Math.floor((Date.now() - new Date(v.oldest_checkpoint)) / 86400000) : null
const diskSum = v => (v.disks || []).reduce((n, d) => n + (d.file || 0), 0)

const ACTIONS = {
  Running: [['shutdown', 'Herunterfahren'], ['restart', 'Neustart'], ['save', 'Speichern'], ['pause', 'Anhalten'], ['turnoff', 'Ausschalten']],
  Off: [['start', 'Starten']], Saved: [['start', 'Starten']], Paused: [['resume', 'Fortsetzen'], ['turnoff', 'Ausschalten']],
}
const CONFIRM = { shutdown: 'herunterfahren', restart: 'hart neu starten', save: 'speichern (Zustand auf Platte, VM stoppt)',
  pause: 'anhalten', turnoff: 'AUSSCHALTEN (wie Stecker ziehen – ungespeicherte Daten gehen verloren)' }
async function act(v, action) {
  if (CONFIRM[action] && !confirm(`VM „${v.name}“ ${CONFIRM[action]}?`)) return
  busy.value = `${v.id}:${action}`
  try {
    const r = await post(`/hosts/${props.host.id}/hyperv/action`, { vm_id: v.id, action })
    toast(r.message, 'success')
    setTimeout(load, 5000)
  } finally { busy.value = '' }
}
</script>

<template>
  <div class="row mb">
    <span v-if="hv?.ts" class="muted small">Stand {{ ago(new Date(hv.ts * 1000)) }} · per PowerShell (Hyper-V-Modul) über {{ host.transport === 'agent' ? 'den Agent' : 'SSH' }}</span>
    <span v-if="hv?.error" class="badge crit" :title="hv.error">Abfragefehler</span>
    <div class="spacer"></div>
    <RefreshButton v-if="can('operator')" :action="refresh" label="Aktualisieren" />
  </div>
  <div v-if="hv?.error" class="card mb" style="border-color:var(--crit)"><strong style="color:var(--crit)">Hyper-V-Abfrage fehlgeschlagen:</strong> {{ hv.error }}</div>

  <template v-if="data">
    <div class="grid g4 mb">
      <div class="card stat"><div class="label">VMs</div><div class="value">{{ running.length }}<span class="muted" style="font-size:16px"> / {{ data.vms.length }}</span></div>
        <div class="sub">laufen</div></div>
      <div class="card stat"><div class="label">vCPUs (laufende VMs)</div><div class="value">{{ vcpus }}</div>
        <div class="sub">{{ data.host.lp }} logische Prozessoren am Host</div></div>
      <div class="card stat"><div class="label">RAM zugewiesen</div><div class="value" style="font-size:20px">{{ bytes(assigned) }}</div>
        <Bar v-if="data.host.mem" :value="Math.round(assigned / data.host.mem * 100)" /><div class="sub">von {{ bytes(data.host.mem) }} · frei {{ bytes(data.host.mem_free) }}</div></div>
      <div class="card stat"><div class="label">Virtuelle Switches</div><div class="value">{{ data.switches.length }}</div>
        <div class="sub">{{ data.switches.map(s => s.name).join(', ') }}</div></div>
    </div>

    <div class="card mb">
      <div class="row mb"><h2 style="margin:0">Virtuelle Maschinen</h2><div class="spacer"></div>
        <input v-model="filter" placeholder="Filter: Name, IP, Notiz" style="max-width:240px" /></div>
      <div class="table-wrap"><table>
        <thead><tr><th>VM</th><th>Status</th><th style="width:110px">CPU</th><th>RAM</th><th>IP</th><th>Laufzeit</th><th>Prüfpunkte</th><th>Replikation</th><th></th></tr></thead>
        <template v-for="v in vms" :key="v.id">
          <tr class="click" :style="{ opacity: v.state === 'Running' ? 1 : .65 }" @click="open = open === v.id ? null : v.id">
            <td><strong>{{ v.name }}</strong><div class="muted small">Gen {{ v.gen }} · Version {{ v.version }} · {{ v.cpus }} vCPU</div></td>
            <td><span class="badge" :class="st(v)[0]">{{ st(v)[1] }}</span>
              <div v-if="v.state === 'Running'" class="small"><span class="badge small" :class="hb(v)[0]" title="Integrationsdienste: Heartbeat">♥ {{ hb(v)[1] }}</span></div></td>
            <td><Bar v-if="v.state === 'Running'" :value="v.cpu || 0" /><span v-else class="muted">–</span></td>
            <td class="small nowrap">{{ v.state === 'Running' ? bytes(v.mem_assigned) : '–' }}
              <div v-if="v.dynamic && v.state === 'Running'" class="muted">Bedarf {{ bytes(v.mem_demand) }} · dynamisch</div>
              <div v-else-if="v.state !== 'Running'" class="muted">Start {{ bytes(v.mem_startup) }}</div></td>
            <td class="mono small">{{ (v.ips || []).join(', ') || '–' }}</td>
            <td class="small nowrap">{{ v.state === 'Running' ? duration(v.uptime) : '–' }}</td>
            <td class="small nowrap"><span v-if="v.checkpoints" class="badge" :class="cpAge(v) >= 7 ? 'warn' : ''">{{ v.checkpoints }} · {{ cpAge(v) }} Tage</span>
              <span v-else class="muted">–</span></td>
            <td class="small"><span v-if="v.replication" class="badge" :class="v.replication.health === 'Normal' ? 'ok' : 'crit'">{{ v.replication.health }}</span>
              <span v-else class="muted">–</span></td>
            <td class="nowrap right" @click.stop>
              <template v-if="can('operator')">
                <button v-for="[a, l] in (ACTIONS[v.state] || []).slice(0, 2)" :key="a" class="sm" :disabled="!!busy" @click="act(v, a)">{{ l }}</button>
              </template></td>
          </tr>
          <tr v-if="open === v.id" class="detail"><td colspan="9">
            <div class="grid g2">
              <table class="small">
                <tr><td class="muted">Speicher</td><td>Start {{ bytes(v.mem_startup) }}{{ v.dynamic ? ' · dynamisch' : ' · statisch' }}</td></tr>
                <tr><td class="muted">Netzwerk</td><td>{{ (v.switches || []).join(', ') || '–' }}</td></tr>
                <tr><td class="muted">Automatik</td><td>Start: {{ v.autostart }} · Stopp: {{ v.autostop }}</td></tr>
                <tr v-if="v.replication"><td class="muted">Replikation</td><td>{{ v.replication.mode }} → {{ v.replication.partner }} · {{ v.replication.state }}
                  · zuletzt {{ v.replication.last ? ago(v.replication.last) : '–' }}</td></tr>
                <tr v-if="v.notes"><td class="muted">Notiz</td><td>{{ v.notes }}</td></tr>
                <tr><td class="muted">ID</td><td class="mono">{{ v.id }}</td></tr>
              </table>
              <div>
                <table class="small"><tr v-for="d in v.disks" :key="d.path"><td class="mono" style="word-break:break-all">{{ d.path }}</td>
                  <td class="nowrap">{{ d.file != null ? bytes(d.file) : '–' }}{{ d.size ? ` / ${bytes(d.size)}` : '' }}</td></tr></table>
                <p class="muted small">Belegt gesamt {{ bytes(diskSum(v)) }}</p>
                <div v-if="can('operator') && (ACTIONS[v.state] || []).length > 2" class="row">
                  <button v-for="[a, l] in ACTIONS[v.state].slice(2)" :key="a" class="sm" :class="{ danger: a === 'turnoff' }" :disabled="!!busy" @click="act(v, a)">{{ l }}</button></div>
              </div>
            </div>
          </td></tr>
        </template>
        <tr v-if="!vms.length"><td colspan="9" class="empty">Keine VMs</td></tr>
      </table></div>
    </div>

    <div class="card mb">
      <h2>Host</h2>
      <table class="small">
        <tr><td class="muted">VM-Pfad / VHD-Pfad</td><td class="mono">{{ data.host.vm_path }} · {{ data.host.vhd_path }}</td></tr>
        <tr><td class="muted">NUMA-Spanning / Live-Migration</td><td>{{ data.host.numa ? 'an' : 'aus' }} · {{ data.host.migration ? 'aktiviert' : 'deaktiviert' }}</td></tr>
        <tr v-for="s in data.switches" :key="s.name"><td class="muted">Switch {{ s.name }}</td>
          <td>{{ s.type }}{{ s.nic ? ` · ${s.nic}` : '' }}{{ s.mgmt ? ' · mit Host-Zugang' : '' }}</td></tr>
      </table>
    </div>
  </template>
  <div v-else-if="!hv?.error" class="card empty">Noch keine Daten – die erste Abfrage läuft (etwa jede Minute).</div>
</template>

<style scoped>
tr.detail td { background: var(--bg); }
</style>
