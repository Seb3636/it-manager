<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get } from '../api'
import { can } from '../store'
import { ago } from '../../src/utils'
import DeviceForm from '../components/DeviceForm.vue'

const route = useRoute()
const router = useRouter()
const integration = computed(() => route.meta.integration)
const devices = ref([])
const loading = ref(true)
const adding = ref(false)

const INFO = {
  sophos: { ico: '⛨', title: 'Sophos Firewall', text: 'XML-API + SFOS-MIB: Interfaces, Dienste, Lizenzen, VPN, Firmware-Update-Check.' },
  proxmox: { ico: '▦', title: 'Proxmox VE', text: 'API-Token: Nodes, VMs & Container (inkl. Start/Stopp), Storages, Backups, SMART, Updates.' },
  unifi: { ico: '📶', title: 'UniFi Network', text: 'Integration-API (API-Key): Geräte einer Site, Firmware, Clients, Uplink-Traffic.' },
  fritzbox: { ico: '⇆', title: 'AVM FRITZ!Box', text: 'TR-064: Internet & öffentliche IP, Traffic, DSL, WLAN, Geräte im Netz, Smart Home, FRITZ!OS-Updates.' },
}
const info = computed(() => INFO[integration.value] || {})

async function load() {
  try { devices.value = (await get('/network/devices')).filter(d => d.integration === integration.value) }
  finally { loading.value = false }
}
onMounted(load)

function line(d) {
  const s = d[integration.value] || {}
  if (s.api_error) return `API-Fehler: ${s.api_error}`
  if (integration.value === 'sophos') return `SFOS ${s.firmware || '?'} · ${s.links_up}/${s.links_total} Links · ${s.services_down?.length ? s.services_down.length + ' Dienst(e) aus' : 'Dienste ok'}`
  if (integration.value === 'fritzbox') return `FRITZ!OS ${s.firmware || '?'} · Internet ${s.connected ? 'verbunden' : 'getrennt'} · ${s.hosts_active ?? 0} Geräte aktiv`
  if (integration.value === 'proxmox') return `PVE ${s.version || '?'} · ${s.nodes_online}/${s.nodes_total} Nodes · ${s.guests_running}/${s.guests_total} Gäste`
  return `Site ${s.site || '?'} · ${s.devices_online}/${s.devices_total} Geräte · ${s.clients ?? 0} Clients`
}
function onSaved(d) { adding.value = false; if (d?.id) router.push(`/network/${d.id}`) }
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">{{ info.ico }} {{ info.title }}</h2>
      <div class="muted small" style="margin-top:2px;max-width:80ch">{{ info.text }} Jede Verbindung erscheint als Netzwerkgerät mit eigener Übersicht, Alarmen und Widget-Daten.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="adding = true">+ Verbinden</button>
  </div>

  <DeviceForm v-if="adding" :preset="integration" @close="adding = false" @saved="onSaved" />

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 2" :key="i" class="skeleton" style="height:90px"></div></div>
  <div v-else-if="!devices.length" class="empty" style="margin-top:20px"><div class="big">{{ info.ico }}</div>Noch nicht verbunden.</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="d in devices" :key="d.id" class="list-row link" style="padding:10px 2px" @click="router.push(`/network/${d.id}`)">
        <span class="dot" :class="d[integration]?.api_ok && d.status === 'online' ? 'ok' : 'crit'"></span>
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ d.name }}</strong> <span class="muted mono small">{{ d.address }}</span></div>
          <div class="meta muted ellipsis">{{ line(d) }}</div>
        </div>
        <span class="muted small nowrap">{{ ago(d.last_seen) }} ›</span>
      </div>
    </div>
  </div>
</template>
