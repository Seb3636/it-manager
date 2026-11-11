<script setup>
// Standalone terminal page – opened in its own browser window via "Ausdocken".
// Renders the terminal full-window (no app chrome, route meta.bare).
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get } from '../api'
import Terminal from '../components/Terminal.vue'

const route = useRoute()
const id = Number(route.params.id)
const name = ref('')

onMounted(async () => {
  document.title = `Terminal · Host ${id}`
  try { const h = await get(`/hosts/${id}`, { silent: true }); name.value = h?.name || ''; if (h?.name) document.title = `Terminal · ${h.name}` } catch {}
})

function close() {
  // works when opened via window.open; otherwise just blanks the page
  window.close()
}
</script>

<template>
  <Terminal :host-id="id" :host-name="name" :floating="false" @close="close" />
</template>
