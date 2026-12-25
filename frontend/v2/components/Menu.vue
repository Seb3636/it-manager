<script setup>
// Kleines Aufklappmenü für selten gebrauchte Aktionen, damit neben der Suche nur die Hauptaktion steht.
import { onMounted, onUnmounted, ref } from 'vue'

defineProps({ label: { type: String, default: 'Mehr' } })
const el = ref(null)
const close = () => { if (el.value) el.value.open = false }
const outside = e => { if (el.value?.open && !el.value.contains(e.target)) close() }
const esc = e => { if (e.key === 'Escape' && el.value?.open) { close(); el.value.querySelector('summary').focus() } }
onMounted(() => { document.addEventListener('click', outside); document.addEventListener('keydown', esc) })
onUnmounted(() => { document.removeEventListener('click', outside); document.removeEventListener('keydown', esc) })
</script>

<template>
  <details ref="el" class="menu">
    <summary class="btn sm ghost">{{ label }}</summary>
    <div class="menu-pop" @click="close"><slot /></div>
  </details>
</template>

<style scoped>
.menu { position: relative; }
.menu summary { list-style: none; }
.menu summary::-webkit-details-marker { display: none; }
.menu[open] summary { background: var(--surface-2); }
.menu-pop { position: absolute; right: 0; top: calc(100% + 6px); z-index: 30; min-width: 220px; padding: 6px; display: flex; flex-direction: column;
  background: var(--surface-solid); border: 1px solid var(--border-strong); border-radius: 12px; box-shadow: var(--shadow-lg); }
.menu-pop :slotted(*) { display: block; width: 100%; text-align: left; padding: 9px 12px; border: 0; border-radius: 8px; background: none;
  color: var(--text); font: inherit; font-size: 14px; cursor: pointer; }
.menu-pop :slotted(*:hover) { background: var(--surface-2); }
</style>
