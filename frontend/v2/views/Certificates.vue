<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { customerName, on, store } from '../store'
import { dt } from '../../src/utils'

const router = useRouter()

const certs = ref([])
const loading = ref(true)
const q = ref('')
let off

async function load() {
  try { certs.value = await get('/certificates') } finally { loading.value = false }
}
onMounted(() => {
  load()
  off = on('cert', d => {
    const i = certs.value.findIndex(c => c.id === d.id)
    if (i >= 0) certs.value[i] = d; else certs.value.push(d)
  })
})
onUnmounted(() => off && off())

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return certs.value.filter(c => !t || `${c.name} ${(c.domains || []).join(' ')}`.toLowerCase().includes(t))
})
function expiry(c) {
  if (c.status === 'error') return { cls: 'crit', text: 'Fehler' }
  if (c.status === 'running') return { cls: 'info', text: 'läuft …' }
  if (c.days_left == null) return { cls: '', text: c.status }
  if (c.days_left < 0) return { cls: 'crit', text: 'abgelaufen' }
  if (c.days_left < 14) return { cls: 'crit', text: `${c.days_left} Tage` }
  if (c.days_left < 30) return { cls: 'warn', text: `${c.days_left} Tage` }
  return { cls: 'ok', text: `${c.days_left} Tage` }
}
const multiCustomer = computed(() => store.customers.length > 1 && !store.customer)
const cols = computed(() => ['minmax(200px, 1.8fr)', multiCustomer.value && 'minmax(110px, 1fr)', 'minmax(130px, .8fr)', 'minmax(140px, .9fr)'].filter(Boolean).join(' '))
const failed = c => (c.deployments || []).filter(d => d.last_status === 'error')
</script>

<template>
  <div class="toolbar">
    <div class="search"><input v-model="q" placeholder="Zertifikate durchsuchen …" /></div>
  </div>

  <div v-if="loading" class="skeleton" style="height:320px"></div>
  <div v-else-if="!shown.length" class="empty">Keine Zertifikate</div>

  <div v-else class="rows" :style="{ '--cols': cols, '--cols-sm': 'minmax(0, 1fr) auto' }">
    <div v-for="c in shown" :key="c.id" class="trow link" :title="c.issuer || ''" @click="router.push(`/certificates/${c.id}`)">
      <div>
        <router-link :to="`/certificates/${c.id}`" class="t ellipsis" style="display:block" @click.stop>{{ c.name }}</router-link>
        <div class="s ellipsis">{{ (c.domains || []).join(', ') }}</div>
      </div>
      <span v-if="multiCustomer" class="dim ellipsis opt">{{ customerName(c.customer_id) || '' }}</span>
      <span class="dim opt">{{ c.deployments?.length ? `${c.deployments.length} ${c.deployments.length === 1 ? 'Verteilziel' : 'Verteilziele'}` : '' }}</span>
      <div class="end">
        <span v-if="failed(c).length" class="badge crit" :title="failed(c).map(d => d.target_name).join(', ')">Verteilung fehlgeschlagen</span>
        <span v-else-if="c.last_error && c.status !== 'error'" class="badge crit" :title="c.last_error">Erneuerung fehlgeschlagen</span>
        <span v-if="!c.auto_renew" class="badge">manuell</span>
        <span class="badge" :class="expiry(c).cls === 'ok' ? '' : expiry(c).cls" :title="c.not_after ? 'gültig bis ' + dt(c.not_after) : ''">{{ c.days_left > 0 && expiry(c).text.endsWith('Tage') ? 'noch ' : '' }}{{ expiry(c).text }}</span>
      </div>
    </div>
  </div>
</template>
