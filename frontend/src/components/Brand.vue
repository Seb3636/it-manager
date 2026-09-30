<script setup>
import { computed } from 'vue'
import { branding, logoFor } from '../branding'

const props = defineProps({ theme: String, b: Object, large: Boolean })
const data = computed(() => props.b || branding)
const logo = computed(() => logoFor(props.theme, data.value))
const height = computed(() => (data.value.logo_height || 28) * (props.large ? 1.4 : 1))
</script>

<template>
  <div class="brand">
    <img v-if="logo" :src="logo" :alt="data.name" :style="{ height: height + 'px' }" />
    <div v-else class="logo" :style="{ height: height + 'px', minWidth: height + 'px' }">{{ data.short_name || data.name.slice(0, 2) }}</div>
    <div v-if="data.show_name !== false || !logo" style="min-width:0">
      <div class="name">{{ data.name }}</div>
      <div v-if="data.tagline" class="tagline">{{ data.tagline }}</div>
    </div>
  </div>
</template>
