<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import SwitchForm from '../components/SwitchForm.vue'
import { can, store } from '../store'
import { ago, duration, rate } from '../utils'

const router = useRouter()
const adding = ref(false)
const macQuery = ref('')
const macResults = ref(null)

async function load() {
  const list = await get('/network/devices')
  store.netdevs = Object.fromEntries(list.map(d => [d.id, d]))
}
onMounted(load)
const devices = computed(() => Object.values(store.netdevs || {}).sort((a, b) => a.name.localeCompare(b.name)))

async function created(d) {
  adding.value = false
  router.push(`/switches/${d.id}`)
}
async function findMac() {
  if (macQuery.value.length < 4) return
  macResults.value = await get(`/network/mac/${encodeURIComponent(macQuery.value)}`)
}
</script>

<template>
  <div class="page-head"><h1>Switches</h1>
    <div class="row" style="flex-wrap:nowrap"><input v-model="macQuery" placeholder="MAC suchen, z.B. aa:bb:cc" style="max-width:220px" @keydown.enter="findMac" />
      <button @click="findMac">Finden</button></div>
    <div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="adding = true">+ Switch</button></div>

  <div v-if="macResults" class="card mb">
    <div class="row between"><h2 style="margin:0">MAC-Suche: {{ macQuery }}</h2><button class="ghost sm" @click="macResults = null">✕</button></div>
    <table v-if="macResults.length" class="mt">
      <tr v-for="(r, i) in macResults" :key="i" class="click" @click="$router.push(`/switches/${r.device_id}?port=${r.port_index}`)">
        <td class="mono">{{ r.mac }}</td><td><strong>{{ r.device }}</strong></td><td>Port <strong>{{ r.port }}</strong> <span class="muted">{{ r.alias }}</span></td>
        <td>VLAN {{ r.vlan ?? '–' }}</td><td class="small muted">{{ r.macs_on_port > 1 ? `${r.macs_on_port} MACs am Port (Uplink/Switch dahinter?)` : 'einziges Gerät am Port' }}</td>
      </tr>
    </table>
    <p v-else class="muted mt">Nicht gefunden. Die MAC-Tabellen werden bei jeder Abfrage aktualisiert; Geräte ohne Traffic fallen nach einigen Minuten heraus.</p>
  </div>

  <div class="card table-wrap">
    <table>
      <thead><tr><th></th><th>Name</th><th>Adresse</th><th>Modell</th><th>Ports aktiv</th><th>Überwacht</th><th>VLANs</th><th>Traffic ↓/↑</th><th>Uptime</th><th>Zuletzt</th></tr></thead>
      <tr v-for="d in devices" :key="d.id" class="click" @click="$router.push(`/switches/${d.id}`)">
        <td><span class="dot" :class="d.status"></span></td>
        <td><strong>{{ d.name }}</strong><div class="muted small">{{ d.sys_name }}</div>
          <span v-for="t in d.tags" :key="t" class="tag">{{ t }}</span></td>
        <td class="mono small">{{ d.address }}</td>
        <td class="small muted" style="max-width:280px">{{ d.model }}</td>
        <td>{{ d.ports_total ? `${d.ports_up}/${d.ports_total}` : '–' }}</td>
        <td><span v-if="d.watched_down" class="badge crit">{{ d.watched_down }} down</span><span v-else class="muted">–</span></td>
        <td>{{ d.vlans || '–' }}</td>
        <td class="small mono nowrap">{{ rate(d.in_rate) }}<br />{{ rate(d.out_rate) }}</td>
        <td class="small">{{ duration(d.uptime) }}</td>
        <td class="small muted nowrap" :title="d.last_error">{{ d.status === 'offline' ? 'offline' : ago(d.last_seen) }}</td>
      </tr>
      <tr v-if="!devices.length"><td colspan="10" class="empty">Noch keine Switches. Voraussetzung: SNMP (v2c oder v3) auf dem Switch aktiviert und für die IP dieses Servers freigegeben.</td></tr>
    </table>
  </div>

  <SwitchForm v-if="adding" @close="adding = false" @saved="created" />
</template>
