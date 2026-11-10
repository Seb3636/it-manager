<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { on } from '../store'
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
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Zertifikate durchsuchen …" /></div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:180px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">⛨</div>Keine Zertifikate</div>

  <div v-else class="grid cards">
    <div v-for="c in shown" :key="c.id" class="ecard link" @click="router.push(`/certificates/${c.id}`)">
      <div class="head">
        <div class="avatar">⛨</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis mono">{{ (c.domains || []).join(', ') }}</div>
        </div>
        <span class="badge" :class="expiry(c).cls">{{ expiry(c).text }}</span>
      </div>
      <div class="row wrap" style="gap:6px">
        <span class="badge" :title="c.issuer || ''">{{ c.not_after ? 'bis ' + dt(c.not_after) : c.status }}</span>
        <span v-if="c.auto_renew" class="badge ok">Auto-Erneuerung</span>
        <span v-if="c.deployments?.length" class="badge info">{{ c.deployments.length }} Verteilziel{{ c.deployments.length > 1 ? 'e' : '' }}</span>
        <span v-if="c.last_error" class="badge crit" :title="c.last_error">Fehler</span>
      </div>
      <div v-if="c.deployments?.length" class="list" style="margin-top:2px">
        <div v-for="d in c.deployments" :key="d.id" class="list-row" style="padding:7px 2px">
          <span class="dot" :class="d.last_status === 'ok' ? 'ok' : d.last_status === 'error' ? 'crit' : ''"></span>
          <div class="grow ellipsis small">{{ d.target_name }}</div>
          <span class="meta muted">{{ d.last_status === 'ok' ? 'verteilt' : d.last_status === 'error' ? 'Fehler' : '–' }}</span>
        </div>
      </div>
    </div>
  </div>
</template>
