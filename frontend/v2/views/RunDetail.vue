<script setup>
// Drill-down into a single run: per-host status, live stdout streaming, progress.
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get } from '../api'
import { on } from '../store'
import { dt } from '../../src/utils'

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const run = ref(null)
const loading = ref(true)
const open = ref({})
const follow = ref({})
const now = ref(Date.now())
const pres = {}

const STATUS = { success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'], running: ['info', 'Läuft'], queued: ['', 'Wartet'] }

async function load() {
  try {
    run.value = await get(`/runs/${id}`, { silent: true })
    const ids = Object.keys(run.value.results || {})
    if (ids.length <= 3) ids.forEach(h => { if (open.value[h] === undefined) open.value[h] = true })
    ids.forEach(h => { if (follow.value[h] === undefined) follow.value[h] = true })
    scrollAll()
  } finally { loading.value = false }
}
function scrollAll() { nextTick(() => Object.entries(pres).forEach(([h, el]) => { if (el && follow.value[h]) el.scrollTop = el.scrollHeight })) }
function onScroll(h, e) { const el = e.target; follow.value[h] = el.scrollHeight - el.scrollTop - el.clientHeight < 40 }

const offs = [
  on('jobrun_output', d => {
    if (d.id != id || !run.value) return
    const r = run.value.results[d.host_id]; if (!r) return
    r.stdout = ((r.stdout || '') + d.data).slice(-200000)
    r.progress = d.progress
    scrollAll()
  }),
  on('jobrun_host', d => d.id == id && load()),
  on('jobrun', d => d.id == id && load()),
]
const timer = setInterval(() => (now.value = Date.now()), 1000)
onMounted(load)
onBeforeUnmount(() => { offs.forEach(f => f()); clearInterval(timer) })

function fmt(sec) {
  if (sec == null || sec < 0) return '–'
  sec = Math.round(sec)
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60
  return h ? `${h} h ${m} min` : m ? `${m} min ${String(s).padStart(2, '0')} s` : `${s} s`
}
function elapsed(r) {
  if (r.duration != null && r.status !== 'running') return r.duration
  const start = r.started || run.value?.started
  return start ? (now.value - new Date(start).getTime()) / 1000 : null
}
function lastLine(r) { const lines = (r.stdout || '').trimEnd().split('\n'); return r.progress?.current || lines[lines.length - 1] || '' }

const results = computed(() => Object.entries(run.value?.results || {}))
const summary = computed(() => {
  const all = Object.values(run.value?.results || {})
  return { total: all.length, running: all.filter(r => r.status === 'running').length, ok: all.filter(r => r.status === 'success').length, failed: all.filter(r => r.status === 'failed').length }
})
</script>

<template>
  <div v-if="loading && !run" class="card"><div class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div></div>

  <template v-else-if="run">
    <div class="row wrap" style="gap:14px;margin-bottom:18px">
      <button class="icon-btn" title="Zurück" @click="router.push('/runs')">←</button>
      <div style="min-width:0">
        <h2 style="margin:0;font-size:21px;letter-spacing:-.01em" class="ellipsis">{{ run.title }}</h2>
        <div class="muted" style="font-size:13px">#{{ run.id }} · {{ run.triggered_by || 'System' }} · <span :title="dt(run.started)">{{ dt(run.started) }}</span></div>
      </div>
      <span class="badge" :class="(STATUS[run.status] || [''])[0]" style="margin-left:4px">{{ (STATUS[run.status] || ['', run.status])[1] }}</span>
      <div v-if="summary.total > 1" class="right muted small">
        {{ summary.running }} laufen · {{ summary.ok }} erfolgreich · {{ summary.failed }} fehlgeschlagen
      </div>
    </div>

    <div v-for="[hid, r] in results" :key="hid" class="card" style="margin-bottom:12px;padding:12px 14px">
      <div class="row" style="cursor:pointer" @click="open[hid] = !open[hid]">
        <span class="dot" :class="(STATUS[r.status] || [''])[0]"></span>
        <strong>{{ r.host }}</strong>
        <span v-if="r.status !== 'running' && r.exit != null" class="muted small">Exit {{ r.exit }}</span>
        <div class="right row small muted" style="gap:8px">
          <span title="Laufzeit">⏱ {{ fmt(elapsed(r)) }}</span>
          <span v-if="r.status === 'running' && r.progress?.eta != null" title="geschätzte Restzeit">· noch ca. {{ fmt(r.progress.eta) }}</span>
          <span>{{ open[hid] ? '▾' : '▸' }}</span>
        </div>
      </div>

      <div v-if="r.status === 'running' || r.progress?.pct != null" style="margin-top:10px">
        <div class="row small" style="margin-bottom:4px">
          <span><strong>{{ r.progress?.phase || 'Läuft' }}</strong><span v-if="r.progress?.total" class="muted"> · {{ r.progress.configured }}/{{ r.progress.total }} Pakete</span></span>
          <span v-if="r.progress?.pct != null" class="mono right">{{ r.progress.pct }}%</span>
        </div>
        <div class="meter" :class="r.status === 'failed' ? 'crit' : ''"><span :style="{ width: (r.progress?.pct ?? 100) + '%' }" :class="{ pulse: r.progress?.pct == null }"></span></div>
        <div v-if="r.status === 'running'" class="small muted mono ellipsis" style="margin-top:4px">{{ lastLine(r) }}</div>
      </div>

      <div v-if="open[hid]" style="margin-top:10px">
        <pre v-if="r.stdout" :ref="el => (pres[hid] = el)" class="code-block" style="max-height:360px;white-space:pre-wrap" @scroll="onScroll(hid, $event)">{{ r.stdout }}</pre>
        <pre v-if="r.stderr" class="code-block" style="white-space:pre-wrap;color:var(--crit)">{{ r.stderr }}</pre>
        <span v-if="!r.stdout && !r.stderr" class="muted small">{{ r.status === 'running' ? 'Warte auf Ausgabe …' : 'Keine Ausgabe' }}</span>
        <div v-if="r.status === 'running' && r.stdout && !follow[hid]" class="meta muted" style="margin-top:4px">Auto-Scroll pausiert – nach unten scrollen zum Fortsetzen.</div>
      </div>
    </div>
  </template>

  <div v-else class="empty"><div class="big">☰</div>Ausführung nicht gefunden</div>
</template>

<style scoped>
.meter span.pulse { width: 100% !important; opacity: .5; animation: pulse 1.2s ease-in-out infinite; }
@keyframes pulse { 0%, 100% { opacity: .25; } 50% { opacity: .6; } }
</style>
