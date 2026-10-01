<script setup>
import { ref } from 'vue'

// Refresh with visible feedback: spinning while busy, then "✓ aktualisiert" (or ✕) for a moment.
const props = defineProps({ action: { type: Function, required: true }, label: { type: String, default: '' },
  title: { type: String, default: 'Aktualisieren' }, disabled: Boolean })
const state = ref('idle') // idle | busy | done | error
const stamp = ref('')
let timer

async function run() {
  if (state.value === 'busy') return
  clearTimeout(timer)
  state.value = 'busy'
  const start = Date.now()
  try {
    await props.action()
    // very fast reloads would otherwise not be noticeable at all
    await new Promise(r => setTimeout(r, Math.max(0, 400 - (Date.now() - start))))
    stamp.value = new Date().toLocaleTimeString('de-DE')
    state.value = 'done'
  } catch {
    state.value = 'error'
  }
  timer = setTimeout(() => (state.value = 'idle'), state.value === 'error' ? 4000 : 2500)
}
</script>

<template>
  <button class="refresh-btn" :class="state" :disabled="disabled || state === 'busy'"
    :title="stamp ? `${title} · zuletzt ${stamp}` : title" @click="run">
    <span class="ico" :class="{ spinning: state === 'busy' }">{{ state === 'done' ? '✓' : state === 'error' ? '✕' : '↻' }}</span>
    <span v-if="state === 'done'">aktualisiert {{ stamp }}</span>
    <span v-else-if="state === 'error'">fehlgeschlagen</span>
    <span v-else-if="state === 'busy'">{{ label ? 'Aktualisiere …' : '' }}</span>
    <span v-else-if="label">{{ label }}</span>
  </button>
</template>

<style scoped>
.refresh-btn { display: inline-flex; align-items: center; gap: 6px; transition: border-color .2s, color .2s, background .2s; white-space: nowrap; }
.refresh-btn .ico { display: inline-block; line-height: 1; }
.refresh-btn .spinning { animation: refresh-spin .8s linear infinite; }
.refresh-btn.done { border-color: var(--ok); color: var(--ok); }
.refresh-btn.error { border-color: var(--crit); color: var(--crit); }
@keyframes refresh-spin { to { transform: rotate(360deg); } }
</style>
