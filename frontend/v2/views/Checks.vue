<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago } from '../../src/utils'

const checks = ref([])
const problems = ref([])
const loading = ref(true)
const running = ref({})
let off

async function runCheck(c) {
  running.value = { ...running.value, [c.id]: true }
  try { await post(`/checks/${c.id}/run`); toast(`„${c.name}“ wird geprüft`, 'success'); setTimeout(load, 1500) }
  catch {} finally { running.value = { ...running.value, [c.id]: false } }
}

async function load() {
  try { [checks.value, problems.value] = await Promise.all([get('/checks'), get('/checks/problems')]) }
  finally { loading.value = false }
}
onMounted(() => { load(); off = on('check', () => load()) })
onUnmounted(() => off && off())

const stats = computed(() => ({
  total: checks.value.length,
  problems: problems.value.length,
  hosts: new Set(problems.value.map(p => p.host_id)).size,
}))
function agg(c) {
  const n = c.counts || {}
  if (n.crit) return ['crit', `${n.crit} kritisch`]
  if (n.warn) return ['warn', `${n.warn} Warnung`]
  if (n.ok) return ['ok', 'OK']
  return ['', 'keine Daten']
}
</script>

<template>
  <div class="grid tiles" style="margin-bottom:18px">
    <div class="tile" :style="{ '--tint': 'var(--info)' }"><div class="tile-top"><div class="ico">✓</div></div><div class="value">{{ stats.total }}</div><div class="label">Checks</div></div>
    <div class="tile" :style="{ '--tint': stats.problems ? 'var(--crit)' : 'var(--ok)' }"><div class="tile-top"><div class="ico">⚠</div></div><div class="value">{{ stats.problems }}</div><div class="label">aktuelle Probleme</div></div>
    <div class="tile" :style="{ '--tint': stats.hosts ? 'var(--warn)' : 'var(--ok)' }"><div class="tile-top"><div class="ico">▤</div></div><div class="value">{{ stats.hosts }}</div><div class="label">betroffene Hosts</div></div>
  </div>

  <template v-if="problems.length">
    <div class="section-title">Aktuelle Probleme</div>
    <div class="card" style="margin-bottom:20px">
      <div class="list">
        <div v-for="p in problems" :key="p.check_id + '-' + p.host_id" class="list-row">
          <span class="dot" :class="p.status === 'crit' ? 'crit' : 'warn'"></span>
          <div class="grow">
            <div class="ellipsis"><strong>{{ p.check }}</strong> <span class="muted">· {{ p.host }}</span></div>
            <div class="meta muted ellipsis">{{ p.output || '' }}</div>
          </div>
          <span class="muted small nowrap">seit {{ ago(p.since) }}</span>
        </div>
      </div>
    </div>
  </template>

  <div class="section-title">Alle Checks</div>
  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:110px"></div></div>
  <div v-else-if="!checks.length" class="empty"><div class="big">✓</div>Keine Checks konfiguriert</div>
  <div v-else class="grid cards">
    <div v-for="c in checks" :key="c.id" class="ecard" :style="{ opacity: c.enabled ? 1 : .55 }">
      <div class="head">
        <div class="avatar">{{ c.pinned ? '★' : '✓' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis">{{ c.type_label }} · {{ c.host_count }} Host{{ c.host_count === 1 ? '' : 's' }}</div>
        </div>
        <span class="badge" :class="agg(c)[0]">{{ agg(c)[1] }}</span>
      </div>
      <div v-if="c.description" class="meta muted ellipsis">{{ c.description }}</div>
      <div class="row wrap" style="gap:6px">
        <span v-if="c.counts?.ok" class="badge ok">{{ c.counts.ok }} OK</span>
        <span v-if="c.counts?.warn" class="badge warn">{{ c.counts.warn }} Warnung</span>
        <span v-if="c.counts?.crit" class="badge crit">{{ c.counts.crit }} kritisch</span>
        <span v-if="!c.enabled" class="badge">deaktiviert</span>
        <button v-if="can('operator') && c.enabled" class="btn sm ghost right" :disabled="running[c.id]" @click="runCheck(c)">
          <span v-if="running[c.id]" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Jetzt prüfen</span>
        </button>
      </div>
    </div>
  </div>
</template>
