<script setup>
import RefreshButton from '../components/RefreshButton.vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get } from '../api'
import Status from '../components/Status.vue'
import { on } from '../store'
import { dt } from '../utils'

const route = useRoute()
const runs = ref([])
async function load() { runs.value = await get(`/runs?limit=200${route.query.job ? `&job_id=${route.query.job}` : ''}`) }
onMounted(load)
const off = on('jobrun', load)
onBeforeUnmount(off)
</script>

<template>
  <div class="page-head"><h1>Ausführungen</h1><router-link v-if="route.query.job" to="/runs" class="muted">(Filter entfernen)</router-link>
    <div class="spacer"></div><RefreshButton :action="load" /></div>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>#</th><th>Titel</th><th>Status</th><th>Hosts</th><th>Ausgelöst von</th><th>Start</th><th>Dauer</th></tr></thead>
      <tr v-for="r in runs" :key="r.id" class="click" @click="$router.push(`/runs/${r.id}`)">
        <td class="muted">{{ r.id }}</td>
        <td>{{ r.title }}</td>
        <td><Status :value="r.status" /> <span v-if="r.status === 'running' && r.progress != null" class="small mono">{{ r.progress }}%</span></td>
        <td>{{ r.hosts }}</td>
        <td class="small">{{ r.triggered_by }}</td>
        <td class="small nowrap">{{ dt(r.started) }}</td>
        <td class="small">{{ r.finished ? Math.round((new Date(r.finished) - new Date(r.started)) / 1000) + 's' : '…' }}</td>
      </tr>
      <tr v-if="!runs.length"><td colspan="7" class="empty">Keine Ausführungen</td></tr>
    </table>
  </div>
</template>
