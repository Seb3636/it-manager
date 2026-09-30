<script setup>
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import { onBeforeUnmount, onMounted, ref } from 'vue'

const props = defineProps({ hostId: [String, Number] })
const el = ref()
let term, ws, fit, ro

onMounted(() => {
  term = new Terminal({ cursorBlink: true, fontSize: 13, fontFamily: 'ui-monospace, Menlo, Consolas, monospace',
    theme: { background: '#000000' } })
  fit = new FitAddon()
  term.loadAddon(fit)
  term.open(el.value)
  fit.fit()
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/api/hosts/${props.hostId}/terminal`)
  ws.onopen = () => {
    ws.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))
    term.focus()
  }
  ws.onmessage = e => {
    const m = JSON.parse(e.data)
    if (m.type === 'data') term.write(m.data)
  }
  ws.onclose = () => term.write('\r\n\x1b[33m[Verbindung geschlossen]\x1b[0m\r\n')
  term.onData(d => ws.readyState === 1 && ws.send(JSON.stringify({ type: 'data', data: d })))
  term.onResize(({ cols, rows }) => ws.readyState === 1 && ws.send(JSON.stringify({ type: 'resize', cols, rows })))
  ro = new ResizeObserver(() => fit.fit())
  ro.observe(el.value)
})

onBeforeUnmount(() => {
  ro?.disconnect()
  ws?.close()
  term?.dispose()
})
</script>

<template>
  <div ref="el" class="term"></div>
</template>
