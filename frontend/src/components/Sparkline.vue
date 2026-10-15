<script setup>
import { computed } from 'vue'

const props = defineProps({
  data: Array,
  field: String,
  field2: String,
  color: { type: String, default: 'var(--accent)' },
  color2: { type: String, default: '#38bdf8' },
  max: Number, // fixed upper bound (e.g. 100 for %); otherwise auto-scaled
  height: { type: Number, default: 32 },
})

function line(field) {
  const vals = (props.data || []).map(d => d[field])
  const idx = vals.map((v, i) => [i, v]).filter(([, v]) => v != null && !isNaN(v))
  if (idx.length < 2) return null
  const nums = idx.map(([, v]) => Number(v))
  const hi = props.max != null ? props.max : Math.max(...nums, 1e-9)
  const span = hi || 1
  const n = (props.data || []).length - 1 || 1
  return idx.map(([i, v]) => {
    const x = (i / n) * 100
    const y = 100 - Math.max(0, Math.min(1, Number(v) / span)) * 100
    return `${x.toFixed(2)},${y.toFixed(2)}`
  }).join(' ')
}

const p1 = computed(() => line(props.field))
const p2 = computed(() => (props.field2 ? line(props.field2) : null))
</script>

<template>
  <svg v-if="p1 || p2" class="spark" viewBox="0 0 100 100" preserveAspectRatio="none" :style="{ height: height + 'px' }">
    <polyline v-if="p2" :points="p2" fill="none" :stroke="color2" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
    <polyline v-if="p1" :points="p1" fill="none" :stroke="color" stroke-width="1.5" vector-effect="non-scaling-stroke" stroke-linejoin="round" />
  </svg>
  <div v-else class="spark" :style="{ height: height + 'px' }"></div>
</template>

<style scoped>
.spark { width: 100%; display: block; opacity: .9; }
</style>
