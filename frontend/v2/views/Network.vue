<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { can, customerName, on, store } from '../store'
import { ago, duration, rate } from '../../src/utils'
import DeviceForm from '../components/DeviceForm.vue'

const router = useRouter()

const devices = ref([])
const loading = ref(true)
const q = ref('')
const adding = ref(false)
let off

function onSaved(dev) { adding.value = false; if (dev?.id) router.push(`/network/${dev.id}`) }

async function load() {
  try { devices.value = await get('/network/devices') } finally { loading.value = false }
}
onMounted(() => {
  load()
  off = on('netdev', d => {
    const i = devices.value.findIndex(x => x.id === d.id)
    if (i >= 0) devices.value[i] = d; else devices.value.push(d)
  })
})
onUnmounted(() => off && off())

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return devices.value.filter(d => !t || `${d.name} ${d.address || ''} ${d.model || ''} ${d.kind_label || ''}`.toLowerCase().includes(t))
})
const multiCustomer = computed(() => store.customers.length > 1 && !store.customer)
const cols = computed(() => ['10px', 'minmax(180px, 1.6fr)', multiCustomer.value && 'minmax(110px, 1fr)', 'minmax(120px, .8fr)', 'minmax(150px, 1.1fr)'].filter(Boolean).join(' '))
const metric = d => (d.ports_total ? `${d.ports_up} von ${d.ports_total} Ports`
  : d.ups?.charge != null ? `Akku ${d.ups.charge} %`
  : d.rtt != null ? `${Math.round(d.rtt)} ms` : '')
const info = d => [d.model, d.in_rate != null ? `Eingang ${rate(d.in_rate)}` : '', d.uptime ? `läuft seit ${duration(d.uptime)}` : ''].filter(Boolean).join(' · ')
</script>

<template>
  <div class="toolbar">
    <div class="search"><input v-model="q" placeholder="Netzwerkgeräte durchsuchen …" /></div>
    <button v-if="can('admin')" class="btn sm primary right" @click="adding = true">+ Gerät</button>
  </div>

  <DeviceForm v-if="adding" @close="adding = false" @saved="onSaved" />

  <div v-if="loading" class="skeleton" style="height:320px"></div>
  <div v-else-if="!shown.length" class="empty">Keine Netzwerkgeräte</div>

  <div v-else class="rows" :style="{ '--cols': cols }">
    <div v-for="d in shown" :key="d.id" class="trow link" :class="{ off: d.paused }" :title="info(d)" @click="router.push(`/network/${d.id}`)">
      <span class="dot" role="img" :aria-label="d.status === 'online' ? 'Online' : d.status === 'offline' ? 'Offline' : 'Unbekannt'"
        :class="d.paused ? '' : d.status === 'online' ? 'ok' : d.status === 'offline' ? 'crit' : 'warn'"></span>
      <div>
        <router-link :to="`/network/${d.id}`" class="t ellipsis" style="display:block" @click.stop>{{ d.name }}</router-link>
        <div class="s ellipsis">{{ d.kind_label }}<template v-if="d.address"> · {{ d.address }}</template></div>
      </div>
      <span v-if="multiCustomer" class="dim ellipsis opt">{{ customerName(d.customer_id) || '' }}</span>
      <span class="dim num opt">{{ d.status === 'offline' ? `zuletzt ${ago(d.last_seen)}` : metric(d) }}</span>
      <div class="end">
        <span v-if="d.paused" class="badge">Pausiert</span>
        <span v-else-if="d.status === 'offline'" class="badge crit">Offline</span>
        <span v-if="d.ups?.on_battery" class="badge crit">Batteriebetrieb</span>
        <span v-if="d.watched_down" class="badge crit">{{ d.watched_down }} überwacht, down</span>
        <span v-if="d.ports_errors" class="badge warn">{{ d.ports_errors }} {{ d.ports_errors === 1 ? 'Port' : 'Ports' }} mit Fehlern</span>
        <span v-if="d.loss" class="badge warn">{{ Math.round(d.loss) }} % Verlust</span>
        <span v-if="d.unifi_dev?.firmware_updatable" class="badge">Firmware-Update</span>
      </div>
    </div>
  </div>
</template>
