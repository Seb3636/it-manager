<script setup>
import CustomerBadge from '../components/CustomerBadge.vue'
import Tag from '../components/Tag.vue'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import DeviceForm from '../components/DeviceForm.vue'
import { can, store } from '../store'
import { ago, DEVICE_ICONS, duration, ms, rate } from '../utils'

const router = useRouter()
const adding = ref(false)
const macQuery = ref('')
const macResults = ref(null)
const kindFilter = ref('')
const tagFilter = ref('')
const search = ref('')
const kinds = ref({})

async function load() {
  const list = await get('/network/devices')
  store.netdevs = Object.fromEntries(list.map(d => [d.id, d]))
  kinds.value = (await get('/network/meta')).kinds
}
onMounted(load)
// devices that belong to a host (e.g. its Proxmox API) are shown at the host
const all = computed(() => Object.values(store.netdevs || {}).filter(d => !d.host_id))
const allTags = computed(() => [...new Set(all.value.flatMap(d => d.tags))].sort())
const usedKinds = computed(() => [...new Set(all.value.map(d => d.kind))])
const devices = computed(() => all.value
  .filter(d => !kindFilter.value || d.kind === kindFilter.value)
  .filter(d => !tagFilter.value || d.tags.includes(tagFilter.value))
  .filter(d => !search.value || `${d.name} ${d.address} ${d.sys_name} ${d.model}`.toLowerCase().includes(search.value.toLowerCase()))
  .sort((a, b) => a.name.localeCompare(b.name)))
const stats = computed(() => ({ total: all.value.length, online: all.value.filter(d => d.status === 'online').length }))

function created(d) { adding.value = false; router.push(`/network/${d.id}`) }
async function findMac() {
  if (macQuery.value.length < 4) return
  macResults.value = await get(`/network/mac/${encodeURIComponent(macQuery.value)}`)
}
</script>

<template>
  <div class="page-head"><h1>Netzwerkgeräte</h1>
    <span class="muted">{{ stats.online }}/{{ stats.total }} online</span>
    <input v-model="search" placeholder="Suchen…" style="max-width:180px" />
    <select v-model="kindFilter" style="max-width:170px"><option value="">Alle Typen</option>
      <option v-for="k in usedKinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ kinds[k] || k }}</option></select>
    <select v-if="allTags.length" v-model="tagFilter" style="max-width:150px"><option value="">Alle Tags</option><option v-for="t in allTags" :key="t">{{ t }}</option></select>
    <div class="spacer"></div>
    <div class="row" style="flex-wrap:nowrap"><input v-model="macQuery" placeholder="MAC suchen" style="max-width:160px" @keydown.enter="findMac" />
      <button @click="findMac">Finden</button></div>
    <router-link v-if="can('admin')" to="/discovery" class="btn">⌕ Netzwerk scannen</router-link>
    <button v-if="can('admin')" class="primary" @click="adding = true">+ Gerät</button></div>

  <div v-if="macResults" class="card mb">
    <div class="row between"><h2 style="margin:0">MAC-Suche: {{ macQuery }}</h2><button class="ghost sm" @click="macResults = null">✕</button></div>
    <table v-if="macResults.length" class="mt">
      <tr v-for="(r, i) in macResults" :key="i" class="click" @click="$router.push(`/network/${r.device_id}?port=${r.port_index}`)">
        <td class="mono">{{ r.mac }}</td><td><strong>{{ r.device }}</strong></td><td>Port <strong>{{ r.port }}</strong> <span class="muted">{{ r.alias }}</span></td>
        <td>VLAN {{ r.vlan ?? '–' }}</td><td class="small muted">{{ r.macs_on_port > 1 ? `${r.macs_on_port} MACs am Port (Uplink/Switch dahinter?)` : 'einziges Gerät am Port' }}</td>
      </tr>
    </table>
    <p v-else class="muted mt">Nicht gefunden. MAC-Tabellen kommen von SNMP-Geräten und werden bei jeder Abfrage aktualisiert.</p>
  </div>

  <div class="card table-wrap">
    <table>
      <thead><tr><th></th><th>Name</th><th>Typ</th><th>Adresse</th><th>Zustand</th><th>Traffic ↓/↑ bzw. Ping</th><th>Uptime</th><th>Zuletzt</th></tr></thead>
      <tr v-for="d in devices" :key="d.id" class="click" @click="$router.push(`/network/${d.id}`)">
        <td><span class="dot" :class="d.status"></span></td>
        <td><strong>{{ d.name }}</strong> <CustomerBadge :id="d.customer_id" /><div class="muted small">{{ d.sys_name || '' }}</div>
          <Tag v-for="t in d.tags" :key="t" :name="t" /></td>
        <td class="nowrap"><span :title="d.kind_label">{{ DEVICE_ICONS[d.kind] }}</span> {{ d.kind_label }}
          <span class="badge small" style="margin-left:4px">{{ { ping: 'Ping', unifi: 'UniFi' }[d.method] || 'SNMP' }}</span>
          <span v-if="d.paused" class="badge warn small">pausiert</span>
          <span v-if="d.snmp_blocked" class="badge crit small" :title="d.snmp_blocked">SNMP gestoppt</span>
          <span v-if="d.probe" class="badge small" :title="`Abfrage über den Agent von ${d.probe}`">⇢ {{ d.probe }}</span>
          <span v-if="d.integration" class="badge small">{{ { sophos: 'Sophos', proxmox: 'Proxmox', unifi: 'UniFi', fritzbox: 'FRITZ!Box' }[d.integration] }}-API</span></td>
        <td class="mono small">{{ d.address }}</td>
        <td class="small">
          <template v-if="d.proxmox">
            <span v-if="d.proxmox.api_error" class="badge crit" :title="d.proxmox.api_error">API-Fehler</span>
            <template v-else>{{ d.proxmox.nodes_online }}/{{ d.proxmox.nodes_total }} Nodes · {{ d.proxmox.guests_running }}/{{ d.proxmox.guests_total }} Gäste
              <span v-if="d.proxmox.cpu != null" class="muted"> · CPU {{ d.proxmox.cpu }}% · RAM {{ d.proxmox.mem }}%</span></template>
            <span v-if="d.proxmox.watched_down.length" class="badge crit">{{ d.proxmox.watched_down.length }} überwacht gestoppt</span>
            <span v-if="d.proxmox.backups_failed" class="badge crit">{{ d.proxmox.backups_failed }} Backup-Fehler</span>
            <span v-if="d.proxmox.updates" class="badge warn">{{ d.proxmox.updates }} Updates</span>
          </template>
          <template v-else-if="d.fritzbox">
            <span v-if="d.fritzbox.api_error" class="badge crit" :title="d.fritzbox.api_error">API-Fehler</span>
            <template v-else>Internet <span class="badge small" :class="d.fritzbox.connected ? 'ok' : 'crit'">{{ d.fritzbox.connected ? 'verbunden' : 'getrennt' }}</span>
              · {{ d.fritzbox.hosts_active }} Geräte</template>
            <span v-if="d.fritzbox.update" class="badge warn">Update {{ d.fritzbox.update }}</span>
          </template>
          <template v-else-if="d.unifi">
            <span v-if="d.unifi.api_error" class="badge crit" :title="d.unifi.api_error">API-Fehler</span>
            <template v-else>Site {{ d.unifi.site }} · {{ d.unifi.devices_online }}/{{ d.unifi.devices_total }} Geräte · {{ d.unifi.clients }} Clients</template>
            <span v-if="d.unifi.devices_offline.length" class="badge crit">{{ d.unifi.devices_offline.length }} offline</span>
            <span v-if="d.unifi.firmware_updates.length" class="badge warn">{{ d.unifi.firmware_updates.length }} Firmware</span>
          </template>
          <template v-else-if="d.sophos">
            <span v-if="d.sophos.cpu != null">CPU {{ d.sophos.cpu }}% · RAM {{ d.sophos.mem }}% · </span>{{ d.sophos.links_up }}/{{ d.sophos.links_total }} Links
            <span v-if="d.sophos.services_down.length" class="badge crit">{{ d.sophos.services_down.length }} Dienst(e) aus</span>
            <span v-if="d.sophos.watched_down.length" class="badge crit">{{ d.sophos.watched_down.length }} überwacht down</span>
            <span v-if="d.sophos.license_min_days != null && d.sophos.license_min_days < 30" class="badge warn">Lizenz {{ d.sophos.license_min_days }} T</span>
          </template>
          <template v-else-if="d.method === 'snmp'">
            {{ d.ports_total ? `${d.ports_up}/${d.ports_total} Ports aktiv` : '–' }}
            <span v-if="d.watched_down" class="badge crit">{{ d.watched_down }} überwacht down</span>
            <span v-if="d.ports_errors" class="badge warn">{{ d.ports_errors }} mit Fehlern</span>
          </template>
          <template v-else>
            <span v-if="d.status === 'online'" class="badge ok">erreichbar</span><span v-else-if="d.status === 'offline'" class="badge crit">keine Antwort</span>
            <span v-if="d.loss && d.loss < 100" class="badge warn">{{ d.loss }}% Verlust</span>
          </template>
        </td>
        <td class="small mono nowrap">
          <template v-if="d.method === 'snmp'">{{ rate(d.in_rate) }}<br />{{ rate(d.out_rate) }}</template>
          <template v-else>{{ ms(d.rtt) }}</template>
        </td>
        <td class="small">{{ d.uptime ? duration(d.uptime) : '–' }}</td>
        <td class="small muted nowrap" :title="d.last_error">{{ d.status === 'offline' ? 'offline' : ago(d.last_seen) }}</td>
      </tr>
      <tr v-if="!devices.length"><td colspan="8" class="empty">Noch keine Netzwerkgeräte. Switches/Router per SNMP, alles andere (Drucker, Kameras, APs, USV …) per Ping.</td></tr>
    </table>
  </div>

  <DeviceForm v-if="adding" @close="adding = false" @saved="created" />
</template>
