<script setup>
import { kindIcon } from '../../src/utils'

// What is connected to a port: host / device (with its port) / free text
defineProps({ t: Object, label: String })
</script>

<template>
  <span v-if="t" class="nowrap">
    <template v-if="t.type === 'other'">✎ {{ t.name }}</template>
    <template v-else>
      <span class="dot" :class="t.status" style="margin-right:4px"></span>
      <span>{{ t.type === 'host' ? '▤' : kindIcon(t.kind) }}</span>
      <router-link :to="t.link" @click.stop>{{ t.name }}</router-link>
      <span v-if="t.port" class="muted"> · {{ t.port }}</span>
    </template>
    <span v-if="label && t.type !== 'other'" class="muted small" :title="label"> ({{ label }})</span>
  </span>
</template>
