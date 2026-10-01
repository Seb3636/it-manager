<script setup>
import { computed } from 'vue'
import { TAG_META } from '../utils'

// a tag in its colour (Einstellungen → Listen & Typen)
const props = defineProps({ name: String })
const meta = computed(() => TAG_META[props.name] || {})
const style = computed(() => meta.value.color ? {
  background: `color-mix(in srgb, ${meta.value.color} 18%, transparent)`, borderColor: `color-mix(in srgb, ${meta.value.color} 55%, transparent)`,
  color: 'var(--text)' } : {})
</script>

<template><span class="tag" :style="style" :title="meta.description || null"><slot>{{ name }}</slot></span></template>
