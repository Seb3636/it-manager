<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { can, on } from '../store'
import { ago, duration, kindIcon, rate } from '../../src/utils'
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
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Netzwerkgeräte durchsuchen …" /></div>
    <button v-if="can('admin')" class="btn sm right" @click="adding = true">+ Gerät hinzufügen</button>
  </div>

  <DeviceForm v-if="adding" @close="adding = false" @saved="onSaved" />

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:170px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">⇄</div>Keine Netzwerkgeräte</div>

  <div v-else class="grid cards">
    <div v-for="d in shown" :key="d.id" class="ecard link" @click="router.push(`/network/${d.id}`)">
      <div class="head">
        <div class="avatar">{{ kindIcon(d.kind) }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ d.name }}</div>
          <div class="meta ellipsis">{{ d.kind_label }}<template v-if="d.address"> · {{ d.address }}</template></div>
        </div>
        <span class="badge" :class="d.paused ? '' : d.status === 'online' ? 'ok' : d.status === 'offline' ? 'crit' : 'warn'">
          <span class="dot" :class="d.status === 'online' ? 'ok' : d.status === 'offline' ? 'crit' : 'warn'"></span>
          {{ d.paused ? 'Pausiert' : d.status === 'online' ? 'Online' : d.status === 'offline' ? 'Offline' : 'Unbekannt' }}
        </span>
      </div>

      <div v-if="d.model" class="meta ellipsis">{{ d.model }}</div>

      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span v-if="d.ports_total" class="badge" :class="d.watched_down ? 'crit' : ''">⛛ {{ d.ports_up }}/{{ d.ports_total }} Ports</span>
        <span v-if="d.ports_errors" class="badge warn">{{ d.ports_errors }} Fehler</span>
        <span v-if="d.rtt != null" class="badge">⟲ {{ Math.round(d.rtt) }} ms</span>
        <span v-if="d.loss" class="badge warn">{{ Math.round(d.loss) }}% Verlust</span>
        <span v-if="d.ups?.on_battery" class="badge crit">USV: Batterie</span>
        <span v-if="d.ups && d.ups.charge != null" class="badge">🔋 {{ d.ups.charge }}%</span>
        <span v-if="d.unifi_dev?.firmware_updatable" class="badge warn">Firmware</span>
        <span v-if="d.in_rate != null" class="badge">↓ {{ rate(d.in_rate) }}</span>
        <span v-if="d.uptime" class="badge">⏱ {{ duration(d.uptime) }}</span>
      </div>
      <div v-if="d.status === 'offline'" class="meta muted">Zuletzt gesehen {{ ago(d.last_seen) }}</div>
    </div>
  </div>
</template>
