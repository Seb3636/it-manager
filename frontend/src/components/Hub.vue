<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { can } from '../store'

// Page with tabs whose content are existing views (their own h1 is hidden, their buttons stay).
// tabs: [{ key, label, comp, role? }] – the active tab lives in ?tab= so links can point to it.
const props = defineProps({ title: String, tabs: Array, intro: String })
const route = useRoute()
const router = useRouter()
const visible = computed(() => props.tabs.filter(t => !t.role || can(t.role)))
const current = computed(() => visible.value.find(t => t.key === route.query.tab) || visible.value[0])
function open(k) { router.replace({ query: { ...route.query, tab: k } }) }
</script>

<template>
  <div class="page-head"><h1>{{ title }}</h1></div>
  <div v-if="visible.length > 1" class="tabs">
    <button v-for="t in visible" :key="t.key" :class="{ active: current?.key === t.key }" @click="open(t.key)">{{ t.label }}</button>
  </div>
  <p v-if="intro" class="muted">{{ intro }}</p>
  <div class="hub-body"><component :is="current.comp" v-if="current" :key="current.key" v-bind="current.props || {}" /></div>
</template>

<style scoped>
.hub-body :deep(.page-head h1) { display: none; }
.hub-body :deep(.page-head) { min-height: 0; }
</style>
