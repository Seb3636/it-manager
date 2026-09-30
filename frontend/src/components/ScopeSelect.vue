<script setup>
import { computed } from 'vue'
import { DEVICE_ICONS } from '../utils'

// Selection of hosts, network devices and tags (tags match hosts and devices alike)
const props = defineProps({
  hosts: { type: Array, default: () => [] }, devices: { type: Array, default: () => [] },
  hostIds: Array, deviceIds: Array, tags: Array,
  showHosts: { type: Boolean, default: true }, showDevices: { type: Boolean, default: true },
})
const emit = defineEmits(['update:hostIds', 'update:deviceIds', 'update:tags'])

const allTags = computed(() => [...new Set([
  ...(props.showHosts ? props.hosts.flatMap(h => h.tags || []) : []),
  ...(props.showDevices ? props.devices.flatMap(d => d.tags || []) : []),
])].sort())

function toggle(list, value, event) {
  const s = new Set(list || [])
  s.has(value) ? s.delete(value) : s.add(value)
  emit(event, [...s])
}
</script>

<template>
  <div class="col">
    <div v-if="allTags.length">
      <div class="hint" style="margin-bottom:4px">Nach Tag (gilt für Hosts und Geräte mit diesem Tag, auch künftige):</div>
      <div class="row"><label v-for="t in allTags" :key="t" class="check badge">
        <input type="checkbox" :checked="tags?.includes(t)" @change="toggle(tags, t, 'update:tags')" /> {{ t }}</label></div>
    </div>
    <div v-if="showHosts && hosts.length">
      <div class="hint" style="margin-bottom:4px">Hosts:</div>
      <div class="row"><label v-for="h in hosts" :key="h.id" class="check badge">
        <input type="checkbox" :checked="hostIds?.includes(h.id)" @change="toggle(hostIds, h.id, 'update:hostIds')" />
        <span class="dot" :class="h.status"></span> {{ h.name }}</label></div>
    </div>
    <div v-if="showDevices && devices.length">
      <div class="hint" style="margin-bottom:4px">Netzwerkgeräte:</div>
      <div class="row"><label v-for="d in devices" :key="d.id" class="check badge">
        <input type="checkbox" :checked="deviceIds?.includes(d.id)" @change="toggle(deviceIds, d.id, 'update:deviceIds')" />
        <span class="dot" :class="d.status"></span> {{ DEVICE_ICONS[d.kind] }} {{ d.name }}</label></div>
    </div>
  </div>
</template>
