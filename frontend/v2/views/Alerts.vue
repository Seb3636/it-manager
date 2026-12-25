<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post } from '../api'
import { can, emit, on } from '../store'
import { ago, dt } from '../../src/utils'

const events = ref([])
const loading = ref(true)
const openOnly = ref(true)
let off

async function load() {
  loading.value = true
  try { events.value = await get(`/events?open_only=${openOnly.value}`) } finally { loading.value = false }
}
onMounted(() => { load(); off = on('alert', () => load()) })
onUnmounted(() => off && off())

async function ack(e) { try { await post(`/events/${e.id}/ack`); e.acknowledged = true; emit('ack') } catch {} }
async function remove(e) {
  if (!confirm(`Alarm „${e.message}“ endgültig aus der Liste löschen?`)) return
  try { await del(`/events/${e.id}`); events.value = events.value.filter(x => x.id !== e.id); emit('ack') } catch {}
}

const sevRank = { critical: 0, warning: 1, info: 2 }
const SEV = { critical: 'Kritisch', warning: 'Warnung', info: 'Info' }
const sorted = computed(() => [...events.value].sort((a, b) =>
  (a.resolved ? 1 : 0) - (b.resolved ? 1 : 0) || (sevRank[a.severity] ?? 3) - (sevRank[b.severity] ?? 3) || b.id - a.id))
const open = computed(() => events.value.filter(e => !e.resolved))
const crit = computed(() => open.value.filter(e => e.severity === 'critical').length)
const warn = computed(() => open.value.filter(e => e.severity === 'warning').length)
</script>

<template>
  <div class="toolbar">
    <div class="pill-picker">
      <button :class="{ active: openOnly }" @click="openOnly = true; load()">Offen</button>
      <button :class="{ active: !openOnly }" @click="openOnly = false; load()">Alle</button>
    </div>
    <span v-if="!loading && open.length" class="dim">{{ [crit && `${crit} kritisch`, warn && `${warn} ${warn === 1 ? 'Warnung' : 'Warnungen'}`].filter(Boolean).join(', ') }}</span>
  </div>

  <div v-if="loading" class="skeleton" style="height:280px"></div>
  <div v-else-if="!events.length" class="empty">{{ openOnly ? 'Keine offenen Alarme' : 'Keine Ereignisse' }}</div>
  <div v-else class="rows">
    <div v-for="e in sorted" :key="e.id" class="trow al" :class="{ off: e.resolved || e.acknowledged }">
      <span class="dot" role="img" :aria-label="e.resolved ? 'behoben' : SEV[e.severity] || e.severity" :title="e.resolved ? 'behoben' : SEV[e.severity] || e.severity"
        :class="e.resolved ? 'ok' : e.severity === 'critical' ? 'crit' : e.severity === 'warning' ? 'warn' : ''"></span>
      <div>
        <router-link v-if="e.target?.link" :to="e.target.link" class="t">{{ e.message }}</router-link>
        <div v-else class="t">{{ e.message }}</div>
        <div class="s">
          <template v-if="e.target?.name && !e.message.includes(e.target.name)">{{ e.target.name }} · </template>
          <span :title="dt(e.started)">{{ ago(e.started) }}</span>
          <template v-if="e.resolved"> · behoben {{ ago(e.resolved) }}</template>
          <template v-else-if="e.acknowledged"> · bestätigt</template>
        </div>
      </div>
      <div class="end">
        <button v-if="!e.resolved && !e.acknowledged" class="btn sm ghost" @click="ack(e)">Bestätigen</button>
        <button v-if="can('operator')" class="icon-btn sm" title="Alarm löschen" aria-label="Alarm löschen" @click="remove(e)">✕</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.al { --cols: 10px minmax(0, 1fr) auto; --cols-sm: 10px minmax(0, 1fr) auto; }
.al .t { overflow-wrap: anywhere; }
.al a.t:hover { color: var(--accent); }
</style>
