<script setup>
import { STATUS_LABELS } from '../utils'
defineProps({ value: String })
</script>

<template>
  <span class="badge" :class="value">
    <span v-if="value === 'running'" class="spin" style="width:9px;height:9px"></span>
    {{ STATUS_LABELS[value] || value || '–' }}
  </span>
</template>
