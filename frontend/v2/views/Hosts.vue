<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { on } from '../store'
import { ago, duration, level } from '../../src/utils'

const router = useRouter()

const hosts = ref([])
const loading = ref(true)
const q = ref('')
const filter = ref('all')
let off

async function load() {
  try { hosts.value = await get('/hosts') } finally { loading.value = false }
}
onMounted(() => {
  load()
  off = on('host', d => {
    const i = hosts.value.findIndex(h => h.id === d.id)
    if (i >= 0) hosts.value[i] = { ...hosts.value[i], ...d }
    else hosts.value.push(d)
  })
})
onUnmounted(() => off && off())

const counts = computed(() => ({
  all: hosts.value.length,
  online: hosts.value.filter(h => h.status === 'online').length,
  offline: hosts.value.filter(h => h.status === 'offline').length,
}))
const shown = computed(() => hosts.value.filter(h => {
  if (filter.value === 'online' && h.status !== 'online') return false
  if (filter.value === 'offline' && h.status !== 'offline') return false
  const t = q.value.trim().toLowerCase()
  return !t || `${h.name} ${h.subtitle || ''} ${h.address || ''} ${(h.tags || []).join(' ')}`.toLowerCase().includes(t)
}))

const PLAT = { windows: '🪟', linux: '🐧', darwin: '', proxmox: '▦' }
const platIcon = h => h.proxmox ? '▦' : (PLAT[h.platform] || '▤')
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="pill-picker">
      <button :class="{ active: filter === 'all' }" @click="filter = 'all'">Alle {{ counts.all }}</button>
      <button :class="{ active: filter === 'online' }" @click="filter = 'online'">Online {{ counts.online }}</button>
      <button :class="{ active: filter === 'offline' }" @click="filter = 'offline'">Offline {{ counts.offline }}</button>
    </div>
    <div class="search right"><input v-model="q" placeholder="Hosts durchsuchen …" /></div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 6" :key="i" class="skeleton" style="height:200px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">▤</div>Keine Hosts gefunden</div>

  <div v-else class="grid cards">
    <div v-for="h in shown" :key="h.id" class="ecard link" @click="router.push(`/hosts/${h.id}`)">
      <div class="head">
        <div class="avatar">{{ platIcon(h) }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ h.name }}</div>
          <div class="meta ellipsis">{{ h.subtitle || h.os || h.address }}</div>
        </div>
        <span class="badge" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''">
          <span class="dot" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''"></span>
          {{ h.status === 'online' ? 'Online' : h.status === 'offline' ? 'Offline' : 'Unbekannt' }}
        </span>
      </div>

      <div v-if="h.status === 'online' && (h.cpu != null || h.mem != null || h.disk != null)" class="metrics">
        <div v-if="h.cpu != null" class="metric-row">
          <span>CPU</span><div class="meter" :class="level(h.cpu)"><span :style="{ width: Math.min(100, h.cpu) + '%' }"></span></div><b>{{ Math.round(h.cpu) }}%</b>
        </div>
        <div v-if="h.mem != null" class="metric-row">
          <span>RAM</span><div class="meter" :class="level(h.mem)"><span :style="{ width: Math.min(100, h.mem) + '%' }"></span></div><b>{{ Math.round(h.mem) }}%</b>
        </div>
        <div v-if="h.disk != null" class="metric-row">
          <span>Disk</span><div class="meter" :class="level(h.disk)"><span :style="{ width: Math.min(100, h.disk) + '%' }"></span></div><b>{{ Math.round(h.disk) }}%</b>
        </div>
      </div>
      <div v-else-if="h.status === 'offline'" class="meta muted">Zuletzt gesehen {{ ago(h.last_seen) }}<template v-if="h.last_error"> · {{ h.last_error }}</template></div>

      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span v-if="h.uptime" class="badge">⏱ {{ duration(h.uptime) }}</span>
        <span v-if="h.containers_total" class="badge">◱ {{ h.containers_running }}/{{ h.containers_total }}</span>
        <span v-if="h.updates" class="badge warn">⟳ {{ h.updates }} Updates</span>
        <span v-if="h.reboot_required" class="badge warn">Neustart nötig</span>
        <span v-if="h.failed_units" class="badge crit">{{ h.failed_units }} Dienste</span>
      </div>
    </div>
  </div>
</template>
