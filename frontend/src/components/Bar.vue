<script setup>
import { level } from '../utils'
defineProps({ value: Number, warn: { type: Number, default: 75 }, crit: { type: Number, default: 90 } })
</script>

<template>
  <div class="row nowrap" style="gap:8px">
    <div class="bar" style="flex:1"><div :class="level(value, warn, crit)" :style="{ width: (value || 0) + '%' }"></div></div>
    <span class="small mono" style="width:38px;text-align:right">{{ value == null ? '–' : Math.round(value) + '%' }}</span>
  </div>
</template>
