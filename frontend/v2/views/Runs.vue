<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get } from '../api'
import { on } from '../store'
import { ago, dt } from '../../src/utils'

const runs = ref([])
const loading = ref(true)
const filter = ref('all')
let off, offh

async function load() {
  try { runs.value = await get('/runs?limit=100') } finally { loading.value = false }
}
onMounted(() => {
  load()
  off = on('jobrun', () => load())
  offh = on('jobrun_output', () => { /* progress ticks – refresh lightly */ })
})
onUnmounted(() => { off && off(); offh && offh() })

const STATUS = { success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'], running: ['info', 'Läuft'] }
const shown = computed(() => runs.value.filter(r => {
  if (filter.value === 'running') return r.status === 'running'
  if (filter.value === 'failed') return r.status === 'failed' || r.status === 'partial'
  return true
}))
const counts = computed(() => ({
  all: runs.value.length,
  running: runs.value.filter(r => r.status === 'running').length,
  failed: runs.value.filter(r => r.status === 'failed' || r.status === 'partial').length,
}))
function dur(r) {
  const end = r.finished ? new Date(r.finished) : new Date()
  const s = r.started ? Math.round((end - new Date(r.started)) / 1000) : null
  if (s == null) return ''
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:16px">
    <div class="pill-picker">
      <button :class="{ active: filter === 'all' }" @click="filter = 'all'">Alle {{ counts.all }}</button>
      <button :class="{ active: filter === 'running' }" @click="filter = 'running'">Läuft {{ counts.running }}</button>
      <button :class="{ active: filter === 'failed' }" @click="filter = 'failed'">Fehler {{ counts.failed }}</button>
    </div>
  </div>

  <div class="card">
    <div v-if="loading" class="list"><div v-for="i in 6" :key="i" class="skeleton" style="height:48px;margin:6px 0"></div></div>
    <div v-else-if="!shown.length" class="empty"><div class="big">☰</div>Keine Ausführungen</div>
    <div v-else class="list">
      <div v-for="r in shown" :key="r.id" class="list-row link" @click="$router.push('/runs/' + r.id)">
        <span class="dot" :class="(STATUS[r.status] || [''])[0]"></span>
        <div class="grow">
          <div class="ellipsis"><strong>{{ r.title }}</strong></div>
          <div class="meta muted">
            {{ r.hosts }} Host{{ r.hosts === 1 ? '' : 's' }} · {{ r.triggered_by || 'System' }} ·
            <span :title="dt(r.started)">{{ ago(r.started) }}</span>
            <template v-if="dur(r)"> · {{ dur(r) }}</template>
          </div>
        </div>
        <div v-if="r.status === 'running' && r.progress != null" style="width:90px">
          <div class="meter"><span :style="{ width: r.progress + '%' }"></span></div>
        </div>
        <span class="badge" :class="(STATUS[r.status] || ['', r.status])[0]">{{ (STATUS[r.status] || ['', r.status])[1] }}</span>
      </div>
    </div>
  </div>
</template>
