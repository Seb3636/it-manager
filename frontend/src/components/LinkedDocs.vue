<script setup>
// Documents linked to a host or network device (optional link, set in the document editor)
import { onMounted, ref } from 'vue'
import { get } from '../api'
import { can } from '../store'
import { ago } from '../utils'

const props = defineProps({ hostId: Number, deviceId: Number })
const docs = ref(null)
onMounted(async () => {
  docs.value = await get(`/documents?${props.hostId ? `host_id=${props.hostId}` : `device_id=${props.deviceId}`}`, { silent: true }).catch(() => [])
})
const newLink = () => `/documents/neu?${props.hostId ? `host=${props.hostId}` : `device=${props.deviceId}`}`
</script>

<template>
  <div v-if="docs && (docs.length || can('operator'))" class="card">
    <div class="row"><h2 style="margin:0">Dokumente</h2><span v-if="docs.length" class="muted small">{{ docs.length }}</span><div class="spacer"></div>
      <router-link v-if="can('operator')" :to="newLink()" class="small">+ Dokument</router-link></div>
    <div v-for="d in docs" :key="d.id" class="row doc">
      <router-link :to="`/documents/${d.id}`"><strong>{{ d.title }}</strong></router-link>
      <span v-if="d.folder" class="muted small">{{ d.folder }}</span><div class="spacer"></div>
      <span class="muted small">{{ ago(d.updated) }}</span>
    </div>
    <p v-if="!docs.length" class="muted small" style="margin:6px 0 0">Keine verknüpften Dokumente – im Dokument unter „Verknüpft mit“ zuordnen.</p>
  </div>
</template>

<style scoped>
.doc { padding: 6px 0; border-top: 1px solid var(--border); }
.doc:first-of-type { margin-top: 8px; }
</style>
