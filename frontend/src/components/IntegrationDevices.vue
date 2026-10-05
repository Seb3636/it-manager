<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { can } from '../store'
import { ago } from '../utils'
import DeviceForm from './DeviceForm.vue'

// devices connected through one vendor integration (sophos | proxmox | unifi)
const props = defineProps({ integration: String })
const router = useRouter()
const devices = ref([])
const adding = ref(false)
const INFO = {
  sophos: { title: 'Sophos Firewall', text: 'XML-API + SFOS-MIB: Interfaces, Dienste, Lizenzen, VPN, Firmware-Update-Check.' },
  proxmox: { title: 'Proxmox VE', text: 'API-Token: Nodes, VMs & Container (inkl. Start/Stopp), Storages, Backups, SMART, Updates. Empfohlen: den Proxmox-Server als Host anlegen und unter Einstellungen → „Proxmox-API einrichten“ – dann gibt es dort den Reiter „Proxmox“.' },
  unifi: { title: 'UniFi Network', text: 'Integration-API (API-Key): Geräte einer Site, Firmware, Clients, Uplink-Traffic.' },
  fritzbox: { title: 'AVM FRITZ!Box', text: 'TR-064: Internet & öffentliche IP, Traffic, DSL-Werte, WLAN, Geräte im Netz, Portfreigaben, Smart Home, Ereignisse, FRITZ!OS-Updates.' },
}
async function load() { devices.value = (await get('/network/devices')).filter(d => d.integration === props.integration) }
onMounted(load)
const info = computed(() => INFO[props.integration])
function line(d) {
  const s = d[props.integration] || {}
  if (s.api_error) return `API-Fehler: ${s.api_error}`
  if (props.integration === 'sophos') return `SFOS ${s.firmware || '?'} · ${s.links_up}/${s.links_total} Links · ${s.services_down.length ? s.services_down.length + ' Dienst(e) aus' : 'Dienste ok'}`
  if (props.integration === 'fritzbox') return `FRITZ!OS ${s.firmware || '?'} · Internet ${s.connected ? 'verbunden' : 'getrennt'} · ${s.hosts_active ?? 0} Geräte aktiv`
  if (props.integration === 'proxmox') return `PVE ${s.version || '?'} · ${s.nodes_online}/${s.nodes_total} Nodes · ${s.guests_running}/${s.guests_total} Gäste`
  return `Site ${s.site || '?'} · ${s.devices_online}/${s.devices_total} Geräte · ${s.clients ?? 0} Clients`
}
function saved(d) { adding.value = false; router.push(`/network/${d.id}`) }
</script>

<template>
  <div class="page-head"><h1>{{ info.title }}</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="adding = true">+ Verbinden</button></div>
  <p class="muted">{{ info.text }} Jede Verbindung erscheint als Netzwerkgerät mit eigener Übersicht, Alarmen, E-Mail-Regeln und Widget-Daten.</p>
  <div class="card table-wrap">
    <table>
      <tr v-for="d in devices" :key="d.id" class="click" @click="router.push(`/network/${d.id}`)">
        <td style="width:20px"><span class="dot" :class="d[integration]?.api_ok && d.status === 'online' ? 'ok' : 'crit'"></span></td>
        <td><strong>{{ d.name }}</strong><div class="muted small mono">{{ d.address }}</div></td>
        <td class="small">{{ line(d) }}</td>
        <td class="small muted nowrap">{{ ago(d.last_seen) }}</td>
        <td class="right">›</td>
      </tr>
      <tr v-if="!devices.length"><td class="empty">Noch nicht verbunden.</td></tr>
    </table>
  </div>
  <DeviceForm v-if="adding" :preset="integration" @close="adding = false" @saved="saved" />
</template>
