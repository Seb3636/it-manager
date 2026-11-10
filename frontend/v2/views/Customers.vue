<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { setCustomer } from '../store'

const router = useRouter()
const items = ref([])
const loading = ref(true)
const q = ref('')

async function load() {
  try { items.value = await get('/customers', { allCustomers: true }) } finally { loading.value = false }
}
onMounted(load)

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return items.value.filter(c => !t || `${c.name} ${c.short || ''}`.toLowerCase().includes(t))
})
function pick(c) {
  setCustomer(c.unassigned ? null : c.id)
  router.push('/')
}
const initials = c => (c.short || c.name || '?').slice(0, 2).toUpperCase()
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Kunden durchsuchen …" /></div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:170px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">◫</div>Keine Kunden</div>

  <div v-else class="grid cards">
    <div v-for="c in shown" :key="c.id" class="ecard link" :style="{ '--tint': c.color || 'var(--accent)' }" @click="pick(c)">
      <div class="head">
        <div class="avatar" :style="{ background: c.color ? `color-mix(in srgb, ${c.color} 22%, transparent)` : '', color: c.color || '' }">{{ initials(c) }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis">{{ c.own ? 'Eigene Umgebung' : c.unassigned ? 'nicht zugeordnet' : (c.short || 'Kunde') }}</div>
        </div>
        <span v-if="c.counts?.alerts" class="badge crit">{{ c.counts.alerts }} Alarm{{ c.counts.alerts > 1 ? 'e' : '' }}</span>
      </div>
      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span class="badge" :class="c.counts?.hosts_offline ? 'warn' : ''">▤ {{ c.counts?.hosts || 0 }} Hosts<template v-if="c.counts?.hosts_offline"> · {{ c.counts.hosts_offline }} offline</template></span>
        <span class="badge" :class="c.counts?.devices_offline ? 'warn' : ''">⇄ {{ c.counts?.devices || 0 }}</span>
        <span class="badge">⛨ {{ c.counts?.certs || 0 }}</span>
        <span v-if="c.counts?.docs" class="badge">▦ {{ c.counts.docs }}</span>
      </div>
    </div>
  </div>
</template>
