<script setup>
// Standalone remote-desktop page – opened in its own browser window via "Ausdocken".
// Renders the screen full-window (no app chrome, route meta.bare). Admin only (backend-enforced).
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get } from '../api'
import RemoteDesktop from '../components/RemoteDesktop.vue'

const route = useRoute()
const id = Number(route.params.id)
const host = ref(null)
const cfg = ref(null)
const err = ref('')

onMounted(async () => {
  document.title = `Bildschirm · Host ${id}`
  try {
    host.value = await get(`/hosts/${id}`, { silent: true })
    cfg.value = await get(`/hosts/${id}/desktop`, { silent: true })
    if (host.value?.name) document.title = `Bildschirm · ${host.value.name}`
  } catch (e) {
    err.value = 'Bildschirmzugriff konnte nicht geladen werden (nur für Administratoren verfügbar).'
  }
})

function close() { window.close() }
</script>

<template>
  <RemoteDesktop v-if="host && cfg" :host="host" :cfg="cfg" :floating="false" @close="close" />
  <div v-else-if="err" style="display:grid;place-items:center;height:100vh;padding:24px;text-align:center;color:var(--muted)">{{ err }}</div>
  <div v-else style="display:grid;place-items:center;height:100vh"><span class="spin"></span></div>
</template>
