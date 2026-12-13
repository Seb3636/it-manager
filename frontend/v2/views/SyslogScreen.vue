<script setup>
// Eigenständiges, großes Log-Fenster (route meta.bare, per window.open geöffnet):
// strukturierte Ansicht des gespeicherten Syslogs eines Geräts, filterbar nach Log-Typ/Schwere/Text.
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
const logType = ref('')        // '' = alle
const maxSev = ref('')         // '' = alle, sonst 4/3/2
const q = ref('')
const expanded = ref(new Set())
const pane = ref(null)
let ws = null
const MAX = 6000

const SEV = { emerg: 0, alert: 1, crit: 2, err: 3, warning: 4, notice: 5, info: 6, debug: 7 }
const sevClass = s => s == null ? 'dim' : s <= 3 ? 'crit' : s === 4 ? 'warn' : s <= 6 ? 'info' : 'dim'

const BOILER = new Set(['device_name', 'timestamp', 'device_model', 'device_serial_id', 'log_id', 'log_version',
  'log_type', 'log_subtype', 'log_component', 'severity', 'fw_rule_section'])
function parseKV(msg) {
  const out = {}; const re = /(\w+)=(?:"([^"]*)"|(\S+))/g; let m
  while ((m = re.exec(msg || ''))) out[m[1]] = m[2] !== undefined ? m[2] : m[3]
  return out
}
function fieldsOf(l) { if (!l._f) l._f = parseKV(l.msg); return l._f }
function kind(l) { const f = fieldsOf(l); return [l.log_type, f.log_component, l.subtype].filter(Boolean).join(' · ') }
function summary(l) {
  const f = fieldsOf(l)
  const keys = Object.keys(f).filter(k => !BOILER.has(k))
  if (keys.length) return keys.map(k => `${k}=${f[k]}`).join('  ')
  return l.msg
}
function timeOf(l) {
  const f = fieldsOf(l)
  const t = f.timestamp || l.ts
  const d = new Date(t)
  return isNaN(d) ? (t || '') : d.toLocaleTimeString('de-DE')
}
function toggle(lid) { const s = new Set(expanded.value); s.has(lid) ? s.delete(lid) : s.add(lid); expanded.value = s }

const shown = computed(() => lines.value)   // Filter laufen serverseitig; Live-Zeilen werden beim Eintreffen gefiltert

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
    if (m.type === 'line') {
      if (!matchLive(m.line)) return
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
})
onUnmounted(() => { if (ws) try { ws.close() } catch {} })
</script>

<template>
  <div class="slog">
    <header class="slog-head">
      <strong>{{ info.device || 'Syslog' }}</strong>
      <span class="dot" :class="connected ? 'ok' : ''" :title="connected ? 'Live verbunden' : 'getrennt'"></span>
      <span class="muted small">Empfang auf Port {{ info.port }}</span>
      <div class="grow"></div>
      <label class="small muted">Quelle
        <select :value="source || ''" class="mono" @change="pickSource($event.target.value)">
          <option v-for="s in info.sources" :key="s.ip" :value="s.ip">{{ s.ip }} · {{ s.lines }}</option>
        </select>
      </label>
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
      <input v-model="q" class="search grow" placeholder="Volltext filtern (z. B. IP, Benutzer, Regel) …" @input="onSearch" />
      <button class="btn sm" :class="{ primary: paused }" @click="paused = !paused">{{ paused ? '▶ Weiter' : '⏸ Pause' }}</button>
      <button class="btn sm ghost" @click="lines = []">Ansicht leeren</button>
    </div>

    <div ref="pane" class="slog-body" @scroll="onScroll">
      <div v-if="!shown.length" class="empty" style="padding:40px">Keine Log-Einträge für die aktuelle Auswahl.</div>
      <table v-else class="slog-table">
        <tbody>
          <template v-for="l in shown" :key="l.id">
            <tr class="row" :class="{ open: expanded.has(l.id) }" @click="toggle(l.id)">
              <td class="t-time mono">{{ timeOf(l) }}</td>
              <td class="t-sev"><span class="sev" :class="sevClass(l.sev)">{{ l.sev_label || '·' }}</span></td>
              <td class="t-type"><span v-if="kind(l)" class="badge">{{ kind(l) }}</span></td>
              <td class="t-msg mono">{{ summary(l) }}</td>
            </tr>
            <tr v-if="expanded.has(l.id)" class="detail">
              <td colspan="4">
                <div class="fields">
                  <template v-for="(v, k) in fieldsOf(l)" :key="k"><span class="fk">{{ k }}</span><span class="fv mono">{{ v }}</span></template>
                  <template v-if="!Object.keys(fieldsOf(l)).length"><span class="fk">msg</span><span class="fv mono">{{ l.msg }}</span></template>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <footer class="slog-foot muted small">{{ shown.length }} Einträge angezeigt · dauerhaft gespeichert (Aufbewahrung ~30 Tage) · Zeile anklicken für alle Felder</footer>
  </div>
</template>

<style scoped>
.slog { position: fixed; inset: 0; display: flex; flex-direction: column; background: var(--bg); color: var(--text); }
.slog-head, .slog-filters, .slog-foot { display: flex; align-items: center; gap: 10px; padding: 10px 14px; border-bottom: 1px solid var(--border); }
.slog-filters { flex-wrap: wrap; }
.slog-foot { border-top: 1px solid var(--border); border-bottom: 0; }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
.chip select, .slog-head select { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 4px 6px; }
.slog-body { flex: 1; overflow: auto; }
.slog-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.slog-table .row { cursor: pointer; border-bottom: 1px solid color-mix(in srgb, var(--border) 50%, transparent); }
.slog-table .row:hover { background: var(--surface-hover); }
.slog-table .row.open { background: var(--surface-2); }
.slog-table td { padding: 5px 8px; vertical-align: top; }
.t-time { white-space: nowrap; color: var(--text-dim); width: 1%; }
.t-sev { white-space: nowrap; width: 1%; }
.t-type { white-space: nowrap; width: 1%; }
.t-msg { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; white-space: pre-wrap; word-break: break-word; color: var(--text); }
.sev { font-weight: 600; }
.sev.crit { color: var(--crit); } .sev.warn { color: var(--warn); } .sev.info { color: var(--info); } .sev.dim { color: var(--text-dim); }
.detail td { background: var(--surface); padding: 8px 10px 12px; }
.fields { display: grid; grid-template-columns: max-content 1fr; gap: 2px 14px; }
.fk { color: var(--muted); }
.fv { word-break: break-all; }
</style>
