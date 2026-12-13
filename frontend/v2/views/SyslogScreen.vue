<script setup>
// Eigenständiges, großes Log-Fenster (route meta.bare, per window.open geöffnet):
// strukturierte Ansicht des gespeicherten Syslogs eines Geräts, filterbar nach Log-Typ/Schwere/Text.
// Eine Zeile pro Eintrag (einzeilig, Klick = alle Felder aufklappen) – dadurch keine überlappenden Zeilen.
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get } from '../api'

const route = useRoute()
const id = Number(route.params.id)

const info = ref({ port: 514, source: null, configured: null, sources: [], types: [], device: '' })
const lines = ref([])
const connected = ref(false)
const paused = ref(false)
const autoscroll = ref(true)
const source = ref(null)
const logType = ref('')
const maxSev = ref('')
const q = ref('')
const expanded = ref(new Set())
const pane = ref(null)
const now = ref(Date.now())
let ws = null, clock = null
const MAX = 6000

const sevClass = s => s == null ? 'dim' : s <= 3 ? 'crit' : s === 4 ? 'warn' : s <= 6 ? 'info' : 'dim'
const BOILER = new Set(['device_name', 'timestamp', 'device_model', 'device_serial_id', 'log_id', 'log_version',
  'log_type', 'log_subtype', 'log_component', 'severity', 'fw_rule_section'])

function parseKV(msg) {
  const out = {}; const re = /(\w+)=(?:"([^"]*)"|(\S+))/g; let m
  while ((m = re.exec(msg || ''))) out[m[1]] = m[2] !== undefined ? m[2] : m[3]
  return out
}
function fieldsOf(l) { if (!l._f) l._f = parseKV(l.msg); return l._f }
function kind(l) { const f = fieldsOf(l); return [l.log_type, f.log_component].filter(Boolean).join(' · ') }
function summary(l) {
  const f = fieldsOf(l)
  const keys = Object.keys(f).filter(k => !BOILER.has(k))
  return keys.length ? keys.map(k => `${k}=${f[k]}`).join('  ') : l.msg
}
function timeOf(l) {
  const f = fieldsOf(l)
  const d = new Date(f.timestamp || l.ts)
  return isNaN(d) ? '' : d.toLocaleTimeString('de-DE')
}
function toggle(lid) { const s = new Set(expanded.value); s.has(lid) ? s.delete(lid) : s.add(lid); expanded.value = s }

const lastTs = computed(() => lines.value.length ? new Date(lines.value[lines.value.length - 1].ts).getTime() : 0)
// nur werten, wenn der Zeitstempel plausibel ist (> 2020) – schützt vor fehlerhaften ts-Werten
const staleSec = computed(() => lastTs.value > 1.6e12 ? Math.round((now.value - lastTs.value) / 1000) : null)

function matchLive(l) {
  if (logType.value && (l.log_type || '') !== logType.value) return false
  if (maxSev.value !== '' && !(l.sev != null && l.sev <= Number(maxSev.value))) return false
  if (q.value && !(l.msg || '').toLowerCase().includes(q.value.toLowerCase())) return false
  return true
}

async function scrollDown() { await nextTick(); if (autoscroll.value && pane.value) pane.value.scrollTop = pane.value.scrollHeight }
function onScroll() { if (pane.value) autoscroll.value = pane.value.scrollHeight - pane.value.scrollTop - pane.value.clientHeight < 40 }

function wsConnect() {
  if (ws) { try { ws.close() } catch {} ws = null }
  if (!source.value) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/api/network/devices/${id}/syslog/ws?source=${encodeURIComponent(source.value)}`)
  ws.onopen = () => { connected.value = true }
  ws.onclose = () => { connected.value = false }
  ws.onmessage = e => {
    if (paused.value) return
    const m = JSON.parse(e.data)
    if (m.type === 'line' && matchLive(m.line)) {
      lines.value.push(m.line)
      if (lines.value.length > MAX) lines.value.splice(0, lines.value.length - MAX)
      scrollDown()
    }
  }
}

async function reload() {
  const p = new URLSearchParams({ limit: '2000' })
  if (source.value) p.set('source', source.value)
  if (logType.value) p.set('log_type', logType.value)
  if (maxSev.value !== '') p.set('max_sev', maxSev.value)
  if (q.value) p.set('q', q.value)
  const r = await get(`/network/devices/${id}/syslog?${p}`).catch(() => null)
  if (!r) return
  info.value = r
  if (!source.value) source.value = r.source
  lines.value = r.lines || []
  wsConnect()
  scrollDown()
}
function pickSource(ip) { source.value = ip; lines.value = []; reload() }
let searchTimer
function onSearch() { clearTimeout(searchTimer); searchTimer = setTimeout(reload, 350) }

onMounted(async () => {
  document.title = `Log · Gerät ${id}`
  await reload()
  if (info.value.device) document.title = `Log · ${info.value.device}`
  clock = setInterval(() => { now.value = Date.now() }, 1000)
})
onUnmounted(() => { if (ws) try { ws.close() } catch {}; clearInterval(clock) })
</script>

<template>
  <div class="slog">
    <header class="slog-head">
      <strong>{{ info.device || 'Syslog' }}</strong>
      <span class="dot" :class="connected ? 'ok' : ''" :title="connected ? 'Live verbunden' : 'getrennt'"></span>
      <span class="muted small">Port {{ info.port }}</span>
      <div class="grow"></div>
      <label class="chip">Quelle
        <select :value="source || ''" class="mono" @change="pickSource($event.target.value)">
          <option v-if="!info.sources.length" value="">—</option>
          <option v-for="s in info.sources" :key="s.ip" :value="s.ip">{{ s.ip }} · {{ s.lines }}</option>
        </select>
      </label>
      <button class="btn sm ghost" @click="reload">↻ Neu laden</button>
    </header>

    <div class="slog-filters">
      <label class="chip">Typ
        <select v-model="logType" @change="reload">
          <option value="">alle</option>
          <option v-for="t in info.types" :key="t.type" :value="t.type === '—' ? '' : t.type">{{ t.type }} ({{ t.lines }})</option>
        </select>
      </label>
      <label class="chip">Schwere
        <select v-model="maxSev" @change="reload">
          <option value="">alle</option>
          <option value="4">≥ Warnung</option>
          <option value="3">≥ Fehler</option>
          <option value="2">≥ Kritisch</option>
        </select>
      </label>
      <input v-model="q" class="search grow" placeholder="Volltext filtern (IP, Benutzer, Regel …)" @input="onSearch" />
      <button class="btn sm" :class="{ primary: paused }" @click="paused = !paused">{{ paused ? '▶ Weiter' : '⏸ Pause' }}</button>
    </div>

    <div v-if="staleSec !== null && staleSec > 120" class="slog-note">
      Seit {{ Math.floor(staleSec / 60) }} min kein neuer Eintrag – sendet die Firewall noch? (Syslog-Ziel {{ info.port }}/UDP prüfen.)
    </div>

    <div ref="pane" class="slog-body" @scroll="onScroll">
      <div v-if="!lines.length" class="empty" style="padding:40px">Keine Log-Einträge für die aktuelle Auswahl.</div>
      <template v-else v-for="l in lines" :key="l.id">
        <div class="entry" :class="{ open: expanded.has(l.id) }" @click="toggle(l.id)">
          <span class="e-time mono">{{ timeOf(l) }}</span>
          <span class="e-sev" :class="sevClass(l.sev)">{{ l.sev_label || '·' }}</span>
          <span class="e-type">{{ kind(l) || '—' }}</span>
          <span class="e-msg mono">{{ summary(l) }}</span>
        </div>
        <div v-if="expanded.has(l.id)" class="detail">
          <div class="fields">
            <template v-for="(v, k) in fieldsOf(l)" :key="k"><span class="fk">{{ k }}</span><span class="fv mono">{{ v }}</span></template>
            <template v-if="!Object.keys(fieldsOf(l)).length"><span class="fk">msg</span><span class="fv mono">{{ l.msg }}</span></template>
          </div>
        </div>
      </template>
    </div>

    <footer class="slog-foot muted small">{{ lines.length }} Einträge · dauerhaft gespeichert (~30 Tage) · Zeile anklicken für alle Felder</footer>
  </div>
</template>

<style scoped>
.slog { position: fixed; inset: 0; display: flex; flex-direction: column; background: var(--bg); color: var(--text); font-size: 13px; }
.slog-head, .slog-filters, .slog-foot { display: flex; align-items: center; gap: 10px; padding: 9px 14px; border-bottom: 1px solid var(--border); flex: 0 0 auto; }
.slog-filters { flex-wrap: wrap; }
.slog-foot { border-top: 1px solid var(--border); border-bottom: 0; }
.slog-note { flex: 0 0 auto; padding: 7px 14px; background: var(--warn); color: #1a1205; font-size: 12px; }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
.chip select, .slog-head select { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 4px 6px; }

.slog-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; }
.entry { display: flex; align-items: baseline; gap: 12px; padding: 4px 14px; border-bottom: 1px solid var(--border);
  cursor: pointer; line-height: 1.5; }
.entry:hover { background: var(--surface-hover); }
.entry.open { background: var(--surface-2); }
.e-time { flex: 0 0 72px; color: var(--text-dim); white-space: nowrap; }
.e-sev { flex: 0 0 64px; font-weight: 600; white-space: nowrap; }
.e-sev.crit { color: var(--crit); } .e-sev.warn { color: var(--warn); } .e-sev.info { color: var(--info); } .e-sev.dim { color: var(--text-dim); }
.e-type { flex: 0 0 200px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--muted); }
.e-msg { flex: 1 1 auto; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; color: var(--text); }

.detail { padding: 8px 14px 12px 98px; background: var(--surface); border-bottom: 1px solid var(--border); }
.fields { display: grid; grid-template-columns: max-content 1fr; gap: 3px 16px; }
.fk { color: var(--muted); }
.fv { word-break: break-all; }
</style>
