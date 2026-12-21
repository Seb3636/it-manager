<script setup>
// Zustand immer als Form UND Farbe: Quadrat = Störung, Dreieck = Warnung, Punkt = in Ordnung, Ring = aus
defineProps({ level: String })
const L = { crit: 'Störung', warn: 'Warnung', ok: 'In Ordnung', off: 'Aus', info: 'Hinweis' }
</script>
<template>
  <svg class="sev" width="20" height="20" viewBox="0 0 20 20" role="img" :aria-label="L[level]">
    <template v-if="level === 'crit'"><rect x="2" y="2" width="16" height="16" rx="4" fill="var(--crit)" /><path d="M10 6v5M10 14h.01" class="on" /></template>
    <template v-else-if="level === 'warn'"><path d="M10 2.2 18.6 17H1.4Z" fill="var(--warn)" stroke="var(--warn)" stroke-width="1.6" stroke-linejoin="round" /><path d="M10 7.5v4M10 14.2h.01" class="on" /></template>
    <circle v-else-if="level === 'off'" cx="10" cy="10" r="4.5" fill="none" stroke="var(--muted)" stroke-width="1.8" />
    <circle v-else cx="10" cy="10" r="5" :fill="level === 'info' ? 'var(--link)' : 'var(--ok)'" />
  </svg>
</template>
<style scoped>
.sev { flex: none; }
.on { stroke: var(--on); stroke-width: 2.1; stroke-linecap: round; fill: none; }
</style>
