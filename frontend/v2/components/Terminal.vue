<script setup>
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({
  hostId: [String, Number],
  hostName: String,
  container: String,   // set = open `docker exec` into this container instead of a host shell
  floating: { type: Boolean, default: true },   // false = fills its window (undocked popup)
})
const emit = defineEmits(['close'])

const el = ref()
const status = ref('connecting')   // connecting | open | closed
let term, ws, fit, ro

// dark terminal theme (conventional, and readable in both app light/dark modes)
const THEME = { background: '#0a0e17', foreground: '#eaf0fb', cursor: '#3b82f6',
  selectionBackground: 'rgba(59,130,246,.35)', black: '#1b2130', brightBlack: '#6b7689' }

function connect() {
  status.value = 'connecting'
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const path = props.container
    ? `/api/hosts/${props.hostId}/docker/${encodeURIComponent(props.container)}/terminal`
    : `/api/hosts/${props.hostId}/terminal`
  ws = new WebSocket(`${proto}://${location.host}${path}`)
  ws.onopen = () => {
    status.value = 'open'
    ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
    term.focus()
  }
  ws.onmessage = e => {
    const m = JSON.parse(e.data)
    if (m.type === 'data') term.write(m.data)
  }
  ws.onclose = () => {
    status.value = 'closed'
    term.write('\r\n\x1b[33m[Verbindung geschlossen]\x1b[0m\r\n')
  }
}

onMounted(() => {
  term = new Terminal({ cursorBlink: true, fontSize: 13, scrollback: 5000,
    fontFamily: 'ui-monospace, Menlo, Consolas, "SFMono-Regular", monospace', theme: THEME })
  fit = new FitAddon()
  term.loadAddon(fit)
  term.open(el.value)
  fit.fit()
  term.onData(d => ws?.readyState === 1 && ws.send(JSON.stringify({ type: 'data', data: d })))
  term.onResize(({ cols, rows }) => ws?.readyState === 1 && ws.send(JSON.stringify({ type: 'resize', cols, rows })))
  ro = new ResizeObserver(() => { try { fit.fit() } catch {} })
  ro.observe(el.value)
  connect()
})

function reconnect() {
  if (status.value === 'open') return
  term.clear()
  connect()
}

// open the terminal in its own browser window and close the docked overlay
function undock() {
  window.open(`/terminal/${props.hostId}`, `itm-term-${props.hostId}`,
    'width=940,height=640,menubar=no,toolbar=no,location=no,status=no')
  emit('close')
}

onBeforeUnmount(() => {
  ro?.disconnect()
  try { ws?.close() } catch {}
  term?.dispose()
})
</script>

<template>
  <div :class="floating ? 'term-overlay' : 'term-full'">
    <div class="term-card">
      <div class="term-head">
        <span class="dot" :class="status === 'open' ? 'ok' : status === 'closed' ? 'crit' : ''"></span>
        <strong class="grow ellipsis">{{ container ? `Bash · ${container}` : `Terminal · ${hostName || 'Host'}` }}</strong>
        <span class="muted small nowrap" style="margin-right:4px">
          {{ status === 'open' ? 'verbunden' : status === 'connecting' ? 'verbinde …' : 'getrennt' }}
        </span>
        <button v-if="status === 'closed'" class="btn sm ghost" @click="reconnect">Neu verbinden</button>
        <button class="btn sm ghost" @click="term.clear()">Leeren</button>
        <button v-if="floating && !container" class="btn sm ghost" title="In eigenem Fenster öffnen" @click="undock">⤢ Ausdocken</button>
        <button class="icon-btn" :title="floating ? 'Schließen' : 'Fenster schließen'" @click="emit('close')">✕</button>
      </div>
      <div ref="el" class="term-body"></div>
    </div>
  </div>
</template>

<style scoped>
.term-overlay { position: fixed; inset: 0; z-index: 95; display: grid; place-items: center; padding: 20px;
  background: rgba(3, 6, 12, .6); backdrop-filter: blur(4px); animation: fade .15s ease; }
@keyframes fade { from { opacity: 0; } }
.term-full { position: fixed; inset: 0; }
.term-card { width: 100%; max-width: 1000px; height: min(76vh, 760px); display: flex; flex-direction: column;
  background: #0a0e17; border: 1px solid var(--border-strong); border-radius: var(--radius); box-shadow: var(--shadow-lg); overflow: hidden; }
.term-full .term-card { max-width: none; height: 100%; border-radius: 0; border: 0; }
.term-head { display: flex; align-items: center; gap: 10px; padding: 11px 14px; border-bottom: 1px solid rgba(255,255,255,.08);
  background: rgba(255,255,255,.03); color: #eaf0fb; }
.term-body { flex: 1; min-height: 0; padding: 8px 6px 4px 10px; }
.term-body :deep(.xterm) { height: 100%; }
@media (max-width: 640px) {
  .term-overlay { padding: 0; }
  .term-overlay .term-card { height: 100%; max-width: none; border-radius: 0; border: 0; }
}
</style>
