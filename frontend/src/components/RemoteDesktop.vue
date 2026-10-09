<script setup>
// Remote desktop (RDP/VNC) in the browser via Guacamole; the server relays to guacd and through the agent channel
import Guacamole from 'guacamole-common-js'
import { nextTick, onBeforeUnmount, ref } from 'vue'
import { post } from '../api'
import { toast } from '../store'

const props = defineProps({ host: Object, cfg: Object })
const emit = defineEmits(['settings'])
const wrap = ref(null)
const screen = ref(null)
const state = ref('idle') // idle | connecting | connected | error
const error = ref('')
const askCreds = ref(false)
const creds = ref({ username: props.cfg?.username || '', password: '', domain: props.cfg?.domain || '' })
const scaleFit = ref(true)
const mode = ref('remote') // remote (RDP/VNC settings) | assist (UltraVNC, the user confirms)
const awaiting = ref(false) // assist: waiting for the user's consent
const clip = ref({ open: false, remote: '', local: '' })
let client = null
let keyboard = null
let resizeObs = null
let resizeTimer = null

const STATES = { 0: 'idle', 1: 'connecting', 2: 'connecting', 3: 'connected', 4: 'idle', 5: 'idle' }

function startAssist() {
  mode.value = 'assist'
  connect({ mode: 'assist' })
}
function start() {
  mode.value = 'remote'
  if (!props.cfg?.has_password || props.cfg?.protocol === 'rdp' && !props.cfg?.username) { askCreds.value = true; return }
  connect({})
}

async function connect(given) {
  askCreds.value = false
  error.value = ''
  state.value = 'connecting'
  awaiting.value = mode.value === 'assist'
  let token
  try {
    token = (await post(`/hosts/${props.host.id}/desktop/session`, given)).token
  } catch { state.value = 'idle'; return }
  await nextTick()
  const el = screen.value
  el.innerHTML = ''
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const tunnel = new Guacamole.WebSocketTunnel(`${proto}://${location.host}/api/hosts/${props.host.id}/desktop/ws`)
  client = new Guacamole.Client(tunnel)
  const display = client.getDisplay()
  el.appendChild(display.getElement())

  client.onstatechange = s => { state.value = STATES[s] || state.value; if (s === 3) { fit(); el.focus() } }
  client.onerror = st => {
    const blocked = /Assistenz nicht gestartet/.test(st.message || '')  // safety check on the PC failed – show the real reason
    error.value = awaiting.value && !blocked ? 'Der Benutzer hat nicht zugestimmt oder nicht rechtzeitig reagiert (oder UltraVNC ist nicht erreichbar).'
      : st.message || 'Verbindung fehlgeschlagen'
    state.value = 'error'; awaiting.value = false
  }
  tunnel.onerror = st => { if (!error.value) error.value = st.message || 'Verbindung unterbrochen'; state.value = 'error' }
  client.onclipboard = (stream, mimetype) => {
    if (!/^text\//.test(mimetype)) return
    const reader = new Guacamole.StringReader(stream)
    let data = ''
    reader.ontext = t => { data += t }
    reader.onend = () => { clip.value.remote = data }
  }
  display.onresize = () => { awaiting.value = false; fit() }

  const mouse = new Guacamole.Mouse(display.getElement())
  mouse.onEach(['mousedown', 'mouseup', 'mousemove'], e => client.sendMouseState(e.state, true))
  keyboard = new Guacamole.Keyboard(el)
  keyboard.onkeydown = k => { client.sendKeyEvent(1, k); return false }
  keyboard.onkeyup = k => client.sendKeyEvent(0, k)

  const { w, h } = area()
  client.connect(`token=${encodeURIComponent(token)}&width=${w}&height=${h}&dpi=${Math.round(96 * (window.devicePixelRatio || 1))}`)
  resizeObs = new ResizeObserver(() => {
    clearTimeout(resizeTimer)
    resizeTimer = setTimeout(() => { if (state.value === 'connected') { const a = area(); client.sendSize(a.w, a.h); fit() } }, 400)
  })
  resizeObs.observe(wrap.value)
}

function area() {
  const r = wrap.value?.getBoundingClientRect() || { width: 1280, height: 800 }
  return { w: Math.max(640, Math.floor(r.width)), h: Math.max(400, Math.floor(document.fullscreenElement ? r.height : Math.min(r.height, window.innerHeight - 160))) }
}

function fit() {
  if (!client) return
  const d = client.getDisplay()
  if (!d.getWidth()) return
  const a = area()
  d.scale(scaleFit.value ? Math.min(a.w / d.getWidth(), a.h / d.getHeight(), 1) : 1)
}

function disconnect() {
  try { client?.disconnect() } catch { /* already gone */ }
  if (keyboard) { keyboard.onkeydown = keyboard.onkeyup = null; keyboard.reset() }
  resizeObs?.disconnect()
  client = keyboard = resizeObs = null
  state.value = 'idle'
}

function ctrlAltDel() {
  for (const k of [0xFFE3, 0xFFE9, 0xFFFF]) client?.sendKeyEvent(1, k)
  for (const k of [0xFFFF, 0xFFE9, 0xFFE3]) client?.sendKeyEvent(0, k)
}
function sendClipboard() {
  if (!client || !clip.value.local) return
  const w = new Guacamole.StringWriter(client.createClipboardStream('text/plain'))
  w.sendText(clip.value.local)
  w.sendEnd()
  toast('Text in die Zwischenablage des Hosts übertragen – dort mit Strg+V einfügen', 'success')
}
async function copyRemote() {
  try { await navigator.clipboard.writeText(clip.value.remote); toast('Kopiert', 'success') } catch { toast('Bitte manuell kopieren', 'error') }
}
function fullscreen() {
  if (document.fullscreenElement) document.exitFullscreen()
  else wrap.value?.requestFullscreen?.().then(() => setTimeout(() => { const a = area(); client?.sendSize(a.w, a.h); fit() }, 300))
}

onBeforeUnmount(disconnect)
</script>

<template>
  <div class="row mb" style="flex-wrap:wrap">
    <template v-if="state === 'idle' || state === 'error'">
      <button v-if="cfg.assist?.installed" class="primary" title="Bildschirm des angemeldeten Benutzers – er muss am PC zustimmen" @click="startAssist">🤝 Assistenz starten</button>
      <button v-if="cfg.enabled" :class="cfg.assist?.installed ? '' : 'primary'" @click="start">▶ Fernsteuerung ({{ cfg.protocol.toUpperCase() }})</button>
      <span v-if="cfg.enabled" class="muted small">{{ cfg.via_agent ? 'über den Agent-Kanal' : 'direkt' }} → {{ cfg.effective_target }}:{{ cfg.port }}</span>
    </template>
    <template v-else>
      <span class="badge" :class="state === 'connected' ? 'ok' : 'warn'">{{ state === 'connected' ? 'verbunden' : 'verbinde …' }}</span>
      <button class="danger" @click="disconnect">Trennen</button>
      <button :disabled="state !== 'connected'" title="Strg+Alt+Entf an den Host senden" @click="ctrlAltDel">Strg+Alt+Entf</button>
      <button :disabled="state !== 'connected'" @click="clip.open = !clip.open">Zwischenablage</button>
      <button :disabled="state !== 'connected'" @click="fullscreen">⛶ Vollbild</button>
      <label class="check small"><input v-model="scaleFit" type="checkbox" @change="fit" /> an Fenster anpassen</label>
    </template>
    <div class="spacer"></div>
    <button class="sm" @click="emit('settings')">⚙ Einstellungen</button>
  </div>

  <div v-if="askCreds" class="card mb" style="max-width:520px">
    <h3>Anmeldung an {{ host.name }}</h3>
    <form class="form" @submit.prevent="connect(creds)">
      <div class="form two">
        <label class="field"><span>Benutzer</span><input v-model="creds.username" autocomplete="off" :placeholder="cfg.protocol === 'vnc' ? 'meist leer' : 'Administrator'" /></label>
        <label v-if="cfg.protocol === 'rdp'" class="field"><span>Domäne (optional)</span><input v-model="creds.domain" autocomplete="off" /></label>
      </div>
      <label class="field"><span>Passwort</span><input v-model="creds.password" type="password" autocomplete="new-password" /></label>
      <p class="hint">Das Passwort wird nur für diese Sitzung verwendet und nicht gespeichert (Speichern ist in den Einstellungen möglich).</p>
      <div class="row"><button class="primary" type="submit">Verbinden</button><button type="button" @click="askCreds = false">Abbrechen</button></div>
    </form>
  </div>

  <div v-if="awaiting" class="card mb" style="border-color:var(--info)">
    <span class="spin"></span> <strong>Warte auf Bestätigung …</strong> Auf dem PC von {{ host.name }} erscheint jetzt ein Dialog. Der Benutzer muss
    innerhalb von 30 Sekunden „Zulassen“ klicken – sonst wird die Verbindung abgelehnt.
  </div>
  <div v-if="error" class="card mb" style="border-color: color-mix(in srgb, var(--crit) 50%, transparent)">
    <strong>Verbindung fehlgeschlagen:</strong> {{ error }}
    <p v-if="mode === 'remote'" class="hint">Prüfen: Fernzugriff auf dem Host aktiv ({{ cfg.protocol === 'rdp' ? 'RDP' : 'VNC-Server' }}), Port {{ cfg.port }}, Zugangsdaten,
      „Verbindung prüfen“ in den Einstellungen.</p>
  </div>

  <div v-if="clip.open" class="card mb grid g2">
    <div><h3>An den Host senden</h3><textarea v-model="clip.local" rows="4" placeholder="Text hier einfügen …"></textarea>
      <button class="sm mt" @click="sendClipboard">In Zwischenablage des Hosts</button></div>
    <div><h3>Zwischenablage des Hosts</h3><textarea :value="clip.remote" rows="4" readonly placeholder="Auf dem Host kopierter Text erscheint hier"></textarea>
      <button class="sm mt" :disabled="!clip.remote" @click="copyRemote">Kopieren</button></div>
  </div>

  <div ref="wrap" class="desk-wrap" :class="{ live: state !== 'idle' && state !== 'error' }">
    <div ref="screen" class="desk-screen" tabindex="0"></div>
    <p v-if="state === 'idle' && !error" class="empty">Nicht verbunden. Tastatur und Maus wirken erst, wenn der Bildschirm angeklickt ist.</p>
  </div>
</template>

<style scoped>
.desk-wrap { background: #000; border-radius: var(--radius); min-height: 200px; display: flex; justify-content: center; align-items: flex-start; overflow: hidden; }
.desk-wrap.live { height: calc(100vh - 230px); min-height: 400px; }
.desk-wrap:fullscreen { height: 100vh; border-radius: 0; }
.desk-screen { outline: none; cursor: default; }
.desk-screen:focus { box-shadow: 0 0 0 2px var(--accent); }
textarea { width: 100%; font-family: var(--mono); }
</style>
