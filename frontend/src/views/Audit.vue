<script setup>
import { computed, onMounted, ref } from 'vue'
import { get } from '../api'
import { dt } from '../utils'

const rows = ref([])
const q = ref('')
onMounted(async () => { rows.value = await get('/audit?limit=1000') })
const filtered = computed(() => rows.value.filter(r => !q.value || JSON.stringify(r).toLowerCase().includes(q.value.toLowerCase())))
</script>

<template>
  <div class="page-head"><h1>Audit-Log</h1><input v-model="q" placeholder="Filtern…" style="max-width:260px" /></div>
  <div class="card table-wrap"><table>
    <thead><tr><th>Zeit</th><th>Benutzer</th><th>Aktion</th><th>Objekt</th><th>Details</th><th>IP</th></tr></thead>
    <tr v-for="r in filtered" :key="r.id">
      <td class="small nowrap">{{ dt(r.ts) }}</td><td>{{ r.username }}</td>
      <td><span class="badge" :class="r.action.includes('fail') ? 'crit' : ''">{{ r.action }}</span></td>
      <td class="small">{{ r.target }}</td><td class="small mono" style="max-width:420px;word-break:break-all">{{ r.detail }}</td>
      <td class="small muted">{{ r.ip }}</td>
    </tr>
  </table></div>
</template>
