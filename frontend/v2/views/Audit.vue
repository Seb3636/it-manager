<script setup>
import { computed, onMounted, ref } from 'vue'
import { get } from '../api'
import { dt } from '../../src/utils'

const items = ref([])
const loading = ref(true)
const q = ref('')

async function load() {
  try { items.value = await get('/audit?limit=400') } finally { loading.value = false }
}
onMounted(load)

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return items.value.filter(a => !t || `${a.username} ${a.action} ${a.target || ''} ${a.detail || ''} ${a.ip || ''}`.toLowerCase().includes(t))
})
const danger = /delete|deleted|removed|failed|disable/i
const nice = a => a.action.replace(/_/g, ' ')
const initials = u => (u || '?').slice(0, 2).toUpperCase()
</script>

<template>
  <div class="row wrap" style="margin-bottom:16px">
    <div class="search"><input v-model="q" placeholder="Audit-Log durchsuchen …" /></div>
  </div>

  <div class="card">
    <div v-if="loading" class="list"><div v-for="i in 8" :key="i" class="skeleton" style="height:44px;margin:5px 0"></div></div>
    <div v-else-if="!shown.length" class="empty"><div class="big">✎</div>Keine Einträge</div>
    <div v-else class="list">
      <div v-for="a in shown" :key="a.id" class="list-row">
        <div class="avatar" style="width:34px;height:34px;font-size:13px;border-radius:10px;background:var(--surface-2);display:grid;place-items:center">{{ initials(a.username) }}</div>
        <div class="grow">
          <div class="ellipsis">
            <strong>{{ a.username }}</strong>
            <span class="badge" :class="danger.test(a.action) ? 'crit' : ''" style="margin:0 6px">{{ nice(a) }}</span>
            <span class="dim">{{ a.target || '' }}</span>
          </div>
          <div class="meta muted">{{ dt(a.ts) }}<template v-if="a.detail"> · {{ a.detail }}</template><template v-if="a.ip"> · {{ a.ip }}</template></div>
        </div>
      </div>
    </div>
  </div>
</template>
