<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { get } from '../api'
import { on } from '../store'
import { dt } from '../utils'
import Status from './Status.vue'

const props = defineProps({ runId: [Number, String] })
const run = ref(null)
const open = ref({})
const now = ref(Date.now())
const pres = {}
const follow = ref({})

async function load() {
  run.value = await get(`/runs/${props.runId}`)
  const ids = Object.keys(run.value.results)
  if (ids.length <= 3) ids.forEach(id => { if (open.value[id] === undefined) open.value[id] = true })
  ids.forEach(id => { if (follow.value[id] === undefined) follow.value[id] = true })
  scrollAll()
}

function scrollAll() {
  nextTick(() => Object.entries(pres).forEach(([id, el]) => { if (el && follow.value[id]) el.scrollTop = el.scrollHeight }))
}
function onScroll(id, e) {
  const el = e.target
  follow.value[id] = el.scrollHeight - el.scrollTop - el.clientHeight < 40
}

const offs = [
  on('jobrun_output', d => {
    if (d.id != props.runId || !run.value) return
    const r = run.value.results[d.host_id]
    if (!r) return
    r.stdout = ((r.stdout || '') + d.data).slice(-200000)
    r.progress = d.progress
    scrollAll()
  }),
  on('jobrun_host', d => d.id == props.runId && load()),
  on('jobrun', d => d.id == props.runId && load()),
]
const timer = setInterval(() => (now.value = Date.now()), 1000)
onMounted(load)
onBeforeUnmount(() => { offs.forEach(f => f()); clearInterval(timer) })

function fmt(sec) {
  if (sec == null || sec < 0) return '–'
  sec = Math.round(sec)
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60
  return h ? `${h}h ${m}m` : m ? `${m}m ${String(s).padStart(2, '0')}s` : `${s}s`
}
function elapsed(r) {
  if (r.duration != null && r.status !== 'running') return r.duration
  const start = r.started || run.value.started
  return (now.value - new Date(start).getTime()) / 1000
}
function lastLine(r) {
  const lines = (r.stdout || '').trimEnd().split('\n')
  return r.progress?.current || lines[lines.length - 1] || ''
}
const summary = computed(() => {
  if (!run.value) return null
  const all = Object.values(run.value.results)
  return { total: all.length, running: all.filter(r => r.status === 'running').length,
    ok: all.filter(r => r.status === 'success').length, failed: all.filter(r => r.status === 'failed').length }
})
</script>

<template>
  <div v-if="run" class="col">
    <div class="row between">
      <div class="row"><Status :value="run.status" /> <strong>{{ run.title }}</strong></div>
      <span class="muted small">{{ dt(run.started) }} · {{ run.triggered_by }}</span>
    </div>
    <div v-if="summary.total > 1" class="small muted">
      {{ summary.running }} laufen · {{ summary.ok }} erfolgreich · {{ summary.failed }} fehlgeschlagen
    </div>

    <div v-for="(r, hid) in run.results" :key="hid" class="card" style="padding:10px 12px">
      <div class="row between" style="cursor:pointer" @click="open[hid] = !open[hid]">
        <div class="row"><Status :value="r.status" /> <strong>{{ r.host }}</strong>
          <span v-if="r.status !== 'running' && r.exit != null" class="muted small">Exit {{ r.exit }}</span>
        </div>
        <div class="row small muted">
          <span title="Laufzeit">⏱ {{ fmt(elapsed(r)) }}</span>
          <span v-if="r.status === 'running' && r.progress?.eta != null" title="geschätzte Restzeit">· noch ca. {{ fmt(r.progress.eta) }}</span>
          <span>{{ open[hid] ? '▾' : '▸' }}</span>
        </div>
      </div>

      <!-- progress -->
      <div v-if="r.status === 'running' || r.progress?.pct != null" style="margin-top:8px">
        <div class="row between small" style="margin-bottom:4px">
          <span>
            <strong>{{ r.progress?.phase || 'Läuft' }}</strong>
            <span v-if="r.progress?.total" class="muted"> · {{ r.progress.configured }}/{{ r.progress.total }} Pakete konfiguriert</span>
          </span>
          <span v-if="r.progress?.pct != null" class="mono">{{ r.progress.pct }}%</span>
        </div>
        <div class="bar" style="height:8px">
          <div v-if="r.progress?.pct != null" :class="r.status === 'failed' ? 'crit' : ''" :style="{ width: r.progress.pct + '%', background: r.status === 'running' ? 'var(--accent)' : undefined }"></div>
          <div v-else class="indeterminate"></div>
        </div>
        <div v-if="r.status === 'running'" class="small muted mono" style="margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{{ lastLine(r) }}</div>
      </div>

      <div v-if="open[hid]" class="col" style="margin-top:8px">
        <pre v-if="r.stdout" :ref="el => (pres[hid] = el)" style="max-height:360px" @scroll="onScroll(hid, $event)">{{ r.stdout }}</pre>
        <pre v-if="r.stderr" style="color:var(--crit)">{{ r.stderr }}</pre>
        <span v-if="!r.stdout && !r.stderr" class="muted small">{{ r.status === 'running' ? 'Warte auf Ausgabe…' : 'Keine Ausgabe' }}</span>
        <span v-if="r.status === 'running' && r.stdout && !follow[hid]" class="hint">Auto-Scroll pausiert – nach unten scrollen zum Fortsetzen</span>
      </div>
    </div>
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>

<style scoped>
.indeterminate { width: 30% !important; background: var(--accent) !important; animation: slide 1.2s ease-in-out infinite; }
@keyframes slide { 0% { margin-left: -30%; } 100% { margin-left: 100%; } }
</style>
