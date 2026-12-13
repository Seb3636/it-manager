<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { get, put } from '../api'
import { can, toast } from '../store'

// Live syslog tail for a network device (e.g. Sophos Firewall). Read-only; the device must forward its logs here.
const props = defineProps({ deviceId: Number, address: String })

const info = ref({ port: 514, source: null, configured: null, sources: [] })
const lines = ref([])
const connected = ref(false)
const paused = ref(false)
const autoscroll = ref(true)
const filter = ref('')
const source = ref(null)
const pane = ref(null)
let ws = null
const MAX = 4000

const sevClass = s => s == null ? 'dim' : s <= 3 ? 'crit' : s === 4 ? 'warn' : s <= 6 ? 'info' : 'dim'
const shown = computed(() => {
  const q = filter.value.trim().toLowerCase()
  return q ? lines.value.filter(l => (l.msg || '').toLowerCase().includes(q)) : lines.value
})
const host = location.hostname

async function scrollDown() { await nextTick(); if (autoscroll.value && pane.value) pane.value.scrollTop = pane.value.scrollHeight }
function onScroll() {
  if (!pane.value) return
  autoscroll.value = pane.value.scrollHeight - pane.value.scrollTop - pane.value.clientHeight < 40
}

function connect(src) {
  if (ws) { try { ws.close() } catch {} ws = null }
  source.value = src
  if (!src) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/api/network/devices/${props.deviceId}/syslog/ws?source=${encodeURIComponent(src)}`)
  ws.onopen = () => { connected.value = true }
  ws.onclose = () => { connected.value = false }
  ws.onmessage = e => {
    if (paused.value) return
    const m = JSON.parse(e.data)
    if (m.type === 'tail') lines.value = m.lines || []
    else if (m.type === 'line') { lines.value.push(m.line); if (lines.value.length > MAX) lines.value.splice(0, lines.value.length - MAX) }
    scrollDown()
  }
}

async function load() {
  info.value = await get(`/network/devices/${props.deviceId}/syslog`).catch(() => info.value)
  connect(info.value.source || info.value.configured || (props.address || null))
  scrollDown()
}
function pick(src) { lines.value = []; connect(src) }
async function remember() {
  try { await put(`/network/devices/${props.deviceId}/syslog`, { source_ip: source.value }); info.value.configured = source.value; toast('Quelle gemerkt', 'success') } catch {}
}
function clear() { lines.value = [] }
function openWindow() { window.open(`/syslog/${props.deviceId}`, `itm-syslog-${props.deviceId}`, 'width=1200,height=800') }

onMounted(load)
onUnmounted(() => { if (ws) try { ws.close() } catch {} })
</script>

<template>
  <div class="card" style="margin-bottom:18px">
    <div class="row wrap" style="margin-bottom:10px;align-items:center;gap:10px">
      <h3 style="margin:0;font-size:16px">Live-Log (Syslog)</h3>
      <span class="dot" :class="connected ? 'ok' : ''" :title="connected ? 'verbunden' : 'getrennt'"></span>
      <div class="grow"></div>
      <input v-model="filter" class="search" placeholder="filtern …" style="max-width:200px" />
      <button class="btn sm" :class="{ primary: paused }" @click="paused = !paused">{{ paused ? '▶ Weiter' : '⏸ Pause' }}</button>
      <button class="btn sm ghost" @click="clear">Leeren</button>
      <button class="btn sm" title="Großes Log-Fenster öffnen" @click="openWindow">⤢ Großes Fenster</button>
    </div>

    <div class="row wrap" style="margin-bottom:10px;gap:8px;align-items:center">
      <span class="muted small">Quelle</span>
      <select :value="source || ''" class="mono" style="max-width:220px" @change="pick($event.target.value)">
        <option v-if="address" :value="address">{{ address }} (Geräteadresse)</option>
        <option v-for="s in info.sources" :key="s.ip" :value="s.ip">{{ s.ip }} · {{ s.lines }} Zeilen</option>
        <option v-if="source && address !== source && !info.sources.some(s => s.ip === source)" :value="source">{{ source }}</option>
      </select>
      <button v-if="can('operator') && source && source !== info.configured" class="btn sm ghost" @click="remember">als Quelle merken</button>
      <span v-if="info.configured" class="badge ok" :title="'gemerkte Quelle'">⚑ {{ info.configured }}</span>
    </div>

    <div ref="pane" class="syslog-pane" @scroll="onScroll">
      <div v-if="!shown.length" class="empty" style="padding:24px">
        <p style="margin:0 0 6px">Noch keine Logs empfangen.</p>
        <p class="muted small" style="margin:0 0 6px">In der Sophos unter <strong>System services → Log settings</strong> einen Syslog-Server anlegen:
          Ziel <strong class="mono">{{ host }}</strong>, Port <strong class="mono">{{ info.port }}</strong>, und die gewünschten Log-Typen aktivieren.</p>
        <p class="muted small" style="margin:0"><strong>Wichtig:</strong> Transport <strong class="mono">UDP</strong> (Klartext) wählen – <em>nicht</em> „Secure/TLS", sonst kommen nur verschlüsselte Bytes an.</p>
      </div>
      <div v-for="l in shown" :key="l.id" class="syslog-line">
        <span class="syslog-sev" :class="sevClass(l.sev)">{{ l.sev_label || '·' }}</span>
        <span class="syslog-msg">{{ l.msg }}</span>
      </div>
    </div>
    <div class="muted small" style="margin-top:8px">{{ shown.length }} Zeilen<template v-if="filter"> (gefiltert)</template> · dauerhaft gespeichert (Aufbewahrung ~30 Tage); Binär-/TLS-Verkehr wird verworfen.</div>
  </div>
</template>

<style scoped>
.syslog-pane { height: 440px; overflow: auto; background: var(--surface-2); border: 1px solid var(--border);
  border-radius: var(--radius); padding: 8px 10px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 12px; line-height: 1.5; }
.syslog-line { display: flex; gap: 10px; white-space: pre-wrap; word-break: break-word; }
.syslog-sev { flex: 0 0 62px; text-align: right; user-select: none; opacity: .9; }
.syslog-sev.crit { color: var(--crit); font-weight: 600; }
.syslog-sev.warn { color: var(--warn); }
.syslog-sev.info { color: var(--info); }
.syslog-sev.dim { color: var(--text-dim); }
.syslog-msg { color: var(--text); flex: 1; min-width: 0; }
</style>
