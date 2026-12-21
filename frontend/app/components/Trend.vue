<script setup>
// Verlauf der letzten 6 Stunden als Fläche; Skala fest 0–100 %, damit Hosts vergleichbar bleiben
import { computed } from 'vue'
const props = defineProps({ rows: Array, field: String, label: String })
const W = 360, H = 104
const pts = computed(() => {
  const r = (props.rows || []).filter(m => m[props.field] != null)
  if (r.length < 2) return []
  const end = Date.now(), start = end - 6 * 3600e3
  return r.map(m => [Math.max(0, (new Date(m.ts) - start) / (end - start)) * W, H - 2 - Math.min(100, m[props.field]) / 100 * (H - 8)])
})
const line = computed(() => pts.value.map(p => p.map(n => n.toFixed(1)).join(',')).join(' '))
const area = computed(() => `${pts.value[0][0].toFixed(1)},${H} ${line.value} ${pts.value.at(-1)[0].toFixed(1)},${H}`)
</script>
<template>
  <div class="trend">
    <svg v-if="pts.length" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" role="img" :aria-label="`${label}-Verlauf der letzten 6 Stunden`">
      <line x1="0" :x2="W" :y1="H - 2 - 0.5 * (H - 8)" :y2="H - 2 - 0.5 * (H - 8)" class="half" />
      <polygon :points="area" class="area" /><polyline :points="line" class="line" />
    </svg>
    <p v-else class="sub none">Noch kein Verlauf vorhanden.</p>
    <div class="axis"><span>vor 6 Stunden</span><span>{{ label }}</span><span>jetzt</span></div>
  </div>
</template>
<style scoped>
svg { display: block; width: 100%; height: 104px; }
.area { fill: color-mix(in srgb, var(--accent) 24%, transparent); }
.line { fill: none; stroke: var(--link); stroke-width: 2; vector-effect: non-scaling-stroke; stroke-linejoin: round; }
.half { stroke: var(--line); stroke-width: 1; stroke-dasharray: 3 4; vector-effect: non-scaling-stroke; }
.none { height: 104px; display: grid; place-items: center; margin: 0; }
.axis { display: flex; justify-content: space-between; padding: 8px 16px 12px; font-size: 13px; color: var(--dim); }
</style>
