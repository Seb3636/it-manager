<script setup>
import { computed } from 'vue'
import { level } from '../utils'

const props = defineProps({ value: Number, label: String, sub: String, warn: { type: Number, default: 75 }, crit: { type: Number, default: 90 } })
const R = 34
const C = 2 * Math.PI * R
const dash = computed(() => `${(Math.min(100, props.value || 0) / 100) * C} ${C}`)
const color = computed(() => ({ ok: 'var(--ok)', warn: 'var(--warn)', crit: 'var(--crit)' }[level(props.value, props.warn, props.crit)] || 'var(--muted)'))
</script>

<template>
  <div class="gauge">
    <svg viewBox="0 0 84 84" width="72" height="72">
      <circle cx="42" cy="42" :r="R" fill="none" stroke="var(--bg3)" stroke-width="8" />
      <circle cx="42" cy="42" :r="R" fill="none" :stroke="color" stroke-width="8" stroke-linecap="round"
        :stroke-dasharray="dash" transform="rotate(-90 42 42)" style="transition: stroke-dasharray .5s" />
      <text x="42" y="47" text-anchor="middle" font-size="17" font-weight="600" fill="var(--text)">{{ value == null ? '–' : Math.round(value) + '%' }}</text>
    </svg>
    <div class="g-label">{{ label }}</div>
    <div v-if="sub" class="g-sub">{{ sub }}</div>
  </div>
</template>

<style scoped>
.gauge { display: flex; flex-direction: column; align-items: center; gap: 2px; min-width: 80px; }
.g-label { font-size: 12px; font-weight: 600; }
.g-sub { font-size: 11px; color: var(--muted); text-align: center; }
</style>
