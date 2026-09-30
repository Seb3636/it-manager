<script setup>
import { computed } from 'vue'

const props = defineProps({ hosts: Array, hostIds: Array, tags: Array, showTags: { type: Boolean, default: true } })
const emit = defineEmits(['update:hostIds', 'update:tags'])

const allTags = computed(() => [...new Set(props.hosts.flatMap(h => h.tags || []))].sort())

function toggle(list, value, event) {
  const s = new Set(list || [])
  s.has(value) ? s.delete(value) : s.add(value)
  emit(event, [...s])
}
</script>

<template>
  <div class="col">
    <div v-if="showTags && allTags.length">
      <div class="hint mb" style="margin-bottom:4px">Nach Tag (alle Hosts mit diesem Tag, auch künftige):</div>
      <div class="row">
        <label v-for="t in allTags" :key="t" class="check badge">
          <input type="checkbox" :checked="tags?.includes(t)" @change="toggle(tags, t, 'update:tags')" /> {{ t }}
        </label>
      </div>
    </div>
    <div>
      <div class="hint" style="margin-bottom:4px">Einzelne Hosts:</div>
      <div class="row">
        <label v-for="h in hosts" :key="h.id" class="check badge">
          <input type="checkbox" :checked="hostIds?.includes(h.id)" @change="toggle(hostIds, h.id, 'update:hostIds')" />
          <span class="dot" :class="h.status"></span> {{ h.name }}
        </label>
        <span v-if="!hosts.length" class="muted">Keine Hosts vorhanden</span>
      </div>
    </div>
  </div>
</template>
