<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post } from '../api'
import { can, on } from '../store'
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

async function ack(e) { try { await post(`/events/${e.id}/ack`); e.acknowledged = true } catch {} }
async function remove(e) {
  if (!confirm(`Alarm „${e.message}“ endgültig aus der Liste löschen?`)) return
  try { await del(`/events/${e.id}`); events.value = events.value.filter(x => x.id !== e.id) } catch {}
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
  <div class="grid tiles" style="margin-bottom:18px">
    <div class="tile" :style="{ '--tint': 'var(--crit)' }">
      <div class="tile-top"><div class="ico">⚠</div></div>
      <div class="value">{{ crit }}</div><div class="label">Kritisch</div>
    </div>
    <div class="tile" :style="{ '--tint': 'var(--warn)' }">
      <div class="tile-top"><div class="ico">▲</div></div>
      <div class="value">{{ warn }}</div><div class="label">Warnungen</div>
    </div>
    <div class="tile" :style="{ '--tint': 'var(--ok)' }">
      <div class="tile-top"><div class="ico">✓</div></div>
      <div class="value">{{ open.length }}</div><div class="label">offen gesamt</div>
    </div>
  </div>

  <div class="row" style="margin-bottom:14px">
    <div class="pill-picker">
      <button :class="{ active: openOnly }" @click="openOnly = true; load()">Offen</button>
      <button :class="{ active: !openOnly }" @click="openOnly = false; load()">Alle</button>
    </div>
  </div>

  <div class="card">
    <div v-if="loading" class="list"><div v-for="i in 5" :key="i" class="skeleton" style="height:48px;margin:6px 0"></div></div>
    <div v-else-if="!events.length" class="empty"><div class="big">🎉</div>Keine Ereignisse</div>
    <div v-else class="list">
      <div v-for="e in sorted" :key="e.id" class="list-row" :style="{ opacity: e.resolved || e.acknowledged ? .55 : 1 }">
        <span class="dot" :class="e.resolved ? 'ok' : e.severity === 'critical' ? 'crit' : e.severity === 'warning' ? 'warn' : 'info'"></span>
        <div class="grow">
          <div class="ellipsis">{{ e.message }}</div>
          <div class="meta muted">
            <template v-if="e.target?.name">{{ e.target.type }}: {{ e.target.name }} · </template>
            <span :title="dt(e.started)">{{ ago(e.started) }}</span>
            <template v-if="e.resolved"> · behoben {{ ago(e.resolved) }}</template>
          </div>
        </div>
        <div class="acts">
          <span class="badge" :class="e.resolved ? 'ok' : e.severity === 'critical' ? 'crit' : e.severity === 'warning' ? 'warn' : 'info'">
            {{ e.resolved ? 'behoben' : SEV[e.severity] || e.severity }}
          </span>
          <button v-if="!e.resolved && !e.acknowledged" class="btn sm ghost" @click="ack(e)">Bestätigen</button>
          <button v-if="can('operator')" class="icon-btn" title="Alarm löschen" style="color:var(--crit)" @click="remove(e)">✕</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.acts { display: flex; align-items: center; gap: 8px; }
/* Handy: Meldung bekommt die volle Breite, Schwere + Buttons rutschen in eine eigene Zeile
   (sonst wird die Textspalte so schmal, dass sie Zeichen für Zeichen umbricht) */
@media (max-width: 680px) {
  .list-row { flex-wrap: wrap; align-items: flex-start; }
  .list-row .grow { flex: 1 1 auto; }
  .acts { flex: 1 1 100%; margin-top: 6px; }
}
</style>
