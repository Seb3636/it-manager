<script setup>
// Remote desktop (RDP/VNC/Assist) in the browser via Guacamole – v2 full-screen overlay.
// Logic ported from the classic RemoteDesktop component; the server relays to guacd through the agent channel.
import Guacamole from 'guacamole-common-js'
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { toast } from '../store'

const props = defineProps({
  host: Object,
  cfg: Object,
  floating: { type: Boolean, default: true },   // false = fills its window (undocked popup)
})
const emit = defineEmits(['close'])

const wrap = ref(null)
const screen = ref(null)
const state = ref('idle')          // idle | connecting | connected | error
const error = ref('')
const askCreds = ref(false)
const creds = ref({ username: props.cfg?.username || '', password: '', domain: props.cfg?.domain || '' })
const scaleFit = ref(true)
const mode = ref('remote')         // remote (RDP/VNC) | assist (UltraVNC, user confirms)
const awaiting = ref(false)        // assist: waiting for the user's consent
const clip = ref({ open: false, remote: '', local: '' })
const monitors = ref([])
const mon = ref(null)
const whole = ref(false)
const monKey = `itm-desk-monitor-${props.host.id}`
let client = null
let keyboard = null
let resizeObs = null
let resizeTimer = null

const STATES = { 0: 'idle', 1: 'connecting', 2: 'connecting', 3: 'connected', 4: 'idle', 5: 'idle' }

function startAssist() { mode.value = 'assist'; connect({ mode: 'assist' }) }
function start() {
  mode.value = 'remote'
  if (!props.cfg?.has_password || (props.cfg?.protocol === 'rdp' && !props.cfg?.username)) { askCreds.value = true; return }
  connect({})
}

async function connect(given) {
  askCreds.value = false
  error.value = ''
  state.value = 'connecting'
  awaiting.value = mode.value === 'assist'
  let token
  try { token = (await post(`/hosts/${props.host.id}/desktop/session`, given)).token }
  catch { state.value = 'idle'; return }
  await nextTick()
  const el = screen.value
  el.innerHTML = ''
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const tunnel = new Guacamole.WebSocketTunnel(`${proto}://${location.host}/api/hosts/${props.host.id}/desktop/ws`)
  client = new Guacamole.Client(tunnel)
  const display = client.getDisplay()
  const viewport = document.createElement('div')
  viewport.style.position = 'relative'
  viewport.style.overflow = 'hidden'
  viewport.appendChild(display.getElement())
  el.appendChild(viewport)
  monitors.value = []
  mon.value = null

  client.onstatechange = s => { state.value = STATES[s] || state.value; if (s === 3) { fit(); el.focus(); loadMonitors() } }
  client.onerror = st => {
    const blocked = /Assistenz nicht gestartet/.test(st.message || '')
    error.value = awaiting.value && !blocked
      ? 'Der Benutzer hat nicht zugestimmt oder nicht rechtzeitig reagiert (oder UltraVNC ist nicht erreichbar).'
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
  return { w: Math.max(640, Math.floor(r.width)), h: Math.max(400, Math.floor(r.height)) }
}

async function loadMonitors() {
  let list = []
  try { list = await get(`/hosts/${props.host.id}/desktop/monitors?mode=${mode.value}`, { silent: true }) } catch {}
  if (!client) return
  monitors.value = list.length > 1 ? list : []
  let saved = 0
  try { saved = +localStorage.getItem(monKey) || 0 } catch {}
  const m = monitors.value
  mon.value = (m.find(x => x.index === saved) || m.find(x => x.primary) || m[0])?.index ?? null
  fit()
}
function showMonitor(i) {
  mon.value = i
  try { localStorage.setItem(monKey, String(i)) } catch {}
  fit()
  screen.value?.focus()
}

function wholeDesktop(W, H) {
  const m = monitors.value[0]
  if (!m) return false
  const ratio = (m.width / m.w) / (m.height / m.h)
  return Math.abs(W / H - ratio) / ratio < 0.03
}
function region(d) {
  const W = d.getWidth(), H = d.getHeight()
  const m = monitors.value.find(x => x.index === mon.value)
  whole.value = wholeDesktop(W, H)
  if (!m || !whole.value) return { x: 0, y: 0, w: W, h: H }
  const x = Math.round(m.x * W), y = Math.round(m.y * H)
  return { x, y, w: Math.min(W - x, Math.round(m.w * W)), h: Math.min(H - y, Math.round(m.h * H)) }
}
function fit() {
  if (!client) return
  const d = client.getDisplay()
  if (!d.getWidth()) return
  const a = area()
  const r = region(d)
  const s = scaleFit.value ? Math.min(a.w / r.w, a.h / r.h, 1) : 1
  d.scale(s)
  const el = d.getElement()
  el.style.marginLeft = `${-r.x * s}px`
  el.style.marginTop = `${-r.y * s}px`
  const vp = el.parentElement
  vp.style.width = `${r.w * s}px`
  vp.style.height = `${r.h * s}px`
}

function disconnect() {
  try { client?.disconnect() } catch {}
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

function requestClose() {
  if ((state.value === 'connected' || state.value === 'connecting') &&
      !confirm('Bildschirmsitzung wirklich trennen und schließen?')) return
  disconnect()
  emit('close')
}

// open the screen in its own browser window and close the docked overlay (current session is dropped)
function undock() {
  disconnect()
  window.open(`/screen/${props.host.id}`, `itm-screen-${props.host.id}`,
    'width=1280,height=820,menubar=no,toolbar=no,location=no,status=no')
  emit('close')
}

onMounted(() => {
  // auto-start when only one route is possible keeps it one click; otherwise the user picks
  if (props.cfg?.enabled && !props.cfg?.assist?.installed) start()
})
onBeforeUnmount(disconnect)
</script>

<template>
  <div :class="floating ? 'rd-overlay' : 'rd-full'">
    <div class="rd-card">
      <div class="rd-head">
        <span class="dot" :class="state === 'connected' ? 'ok' : state === 'error' ? 'crit' : ''"></span>
        <strong class="grow ellipsis">Bildschirm · {{ host.name }}</strong>

        <!-- idle / error: connect choices -->
        <template v-if="state === 'idle' || state === 'error'">
          <button v-if="cfg.assist?.installed" class="btn sm" title="Bildschirm des angemeldeten Benutzers – er muss am PC zustimmen" @click="startAssist">🤝 Assistenz</button>
          <button v-if="cfg.enabled" class="btn sm" :class="{ ghost: cfg.assist?.installed }" @click="start">▶ Fernsteuerung ({{ cfg.protocol?.toUpperCase() }})</button>
        </template>

        <!-- connected / connecting: controls -->
        <template v-else>
          <span class="badge" :class="state === 'connected' ? 'ok' : 'warn'">{{ state === 'connected' ? 'verbunden' : 'verbinde …' }}</span>
          <button class="btn sm ghost" :disabled="state !== 'connected'" title="Strg+Alt+Entf an den Host senden" @click="ctrlAltDel">Strg+Alt+Entf</button>
          <button class="btn sm ghost" :disabled="state !== 'connected'" @click="clip.open = !clip.open">Zwischenablage</button>
          <button class="btn sm ghost" :disabled="state !== 'connected'" @click="fullscreen">⛶ Vollbild</button>
          <label class="rd-check"><input v-model="scaleFit" type="checkbox" @change="fit" /> anpassen</label>
          <div v-if="monitors.length && whole" class="rd-seg" title="Es wird immer ein Monitor angezeigt">
            <span class="muted small">Monitor</span>
            <button v-for="m in monitors" :key="m.index" class="btn sm" :class="{ ghost: mon !== m.index }"
              :title="`${m.name} · ${m.width}×${m.height}${m.primary ? ' · Hauptmonitor' : ''}`" @click="showMonitor(m.index)">{{ m.index }}{{ m.primary ? ' ★' : '' }}</button>
          </div>
          <button class="btn sm ghost rd-danger" @click="disconnect">Trennen</button>
        </template>

        <a :href="`/classic/hosts/${host.id}`" class="btn sm ghost" title="Einstellungen in der klassischen Ansicht">⚙</a>
        <button v-if="floating" class="btn sm ghost" title="In eigenem Fenster öffnen" @click="undock">⤢ Ausdocken</button>
        <button class="icon-btn" title="Schließen" @click="requestClose">✕</button>
      </div>

      <div class="rd-body">
        <div v-if="askCreds" class="rd-panel">
          <h3 style="margin:0 0 10px">Anmeldung an {{ host.name }}</h3>
          <form @submit.prevent="connect(creds)">
            <div class="row wrap" style="gap:10px">
              <label class="rd-field"><span>Benutzer</span><input v-model="creds.username" autocomplete="off" :placeholder="cfg.protocol === 'vnc' ? 'meist leer' : 'Administrator'" /></label>
              <label v-if="cfg.protocol === 'rdp'" class="rd-field"><span>Domäne (optional)</span><input v-model="creds.domain" autocomplete="off" /></label>
            </div>
            <label class="rd-field" style="margin-top:10px"><span>Passwort</span><input v-model="creds.password" type="password" autocomplete="new-password" /></label>
            <p class="muted small" style="margin:8px 0 12px">Das Passwort wird nur für diese Sitzung verwendet und nicht gespeichert.</p>
            <div class="row" style="gap:10px"><button class="btn" type="submit">Verbinden</button><button class="btn ghost" type="button" @click="askCreds = false">Abbrechen</button></div>
          </form>
        </div>

        <div v-if="awaiting" class="rd-panel" style="border-color:color-mix(in srgb, var(--accent) 50%, transparent)">
          <span class="spin"></span> <strong>Warte auf Bestätigung …</strong> Auf dem PC von {{ host.name }} erscheint jetzt ein Dialog.
          Der Benutzer muss innerhalb von 30 Sekunden „Zulassen" klicken – sonst wird die Verbindung abgelehnt.
        </div>
        <div v-if="error" class="rd-panel" style="border-color:color-mix(in srgb, var(--crit) 50%, transparent)">
          <strong>Verbindung fehlgeschlagen:</strong> {{ error }}
          <p v-if="mode === 'remote'" class="muted small" style="margin:6px 0 0">Prüfen: Fernzugriff auf dem Host aktiv ({{ cfg.protocol === 'rdp' ? 'RDP' : 'VNC-Server' }}),
            Port {{ cfg.port }}, Zugangsdaten. Einstellungen in der klassischen Ansicht.</p>
        </div>

        <div v-if="clip.open" class="rd-panel rd-clip">
          <div><h4 style="margin:0 0 6px">An den Host senden</h4><textarea v-model="clip.local" rows="3" placeholder="Text hier einfügen …"></textarea>
            <button class="btn sm ghost" style="margin-top:6px" @click="sendClipboard">In Zwischenablage des Hosts</button></div>
          <div><h4 style="margin:0 0 6px">Zwischenablage des Hosts</h4><textarea :value="clip.remote" rows="3" readonly placeholder="Auf dem Host kopierter Text erscheint hier"></textarea>
            <button class="btn sm ghost" style="margin-top:6px" :disabled="!clip.remote" @click="copyRemote">Kopieren</button></div>
        </div>

        <div ref="wrap" class="rd-wrap">
          <div ref="screen" class="rd-screen" tabindex="0"></div>
          <p v-if="state === 'idle' && !error && !askCreds" class="muted" style="margin:auto;text-align:center">
            Nicht verbunden. Wähle oben eine Verbindungsart.<br>Tastatur und Maus wirken erst, wenn der Bildschirm angeklickt ist.
          </p>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rd-overlay { position: fixed; inset: 0; z-index: 95; display: grid; place-items: center; padding: 14px;
  background: rgba(3, 6, 12, .66); backdrop-filter: blur(4px); animation: fade .15s ease; }
@keyframes fade { from { opacity: 0; } }
.rd-full { position: fixed; inset: 0; }
.rd-card { width: min(1400px, 97vw); height: 94vh; display: flex; flex-direction: column;
  background: var(--surface-solid); border: 1px solid var(--border-strong); border-radius: var(--radius); box-shadow: var(--shadow-lg); overflow: hidden; }
.rd-full .rd-card { width: 100%; height: 100%; max-width: none; border-radius: 0; border: 0; }
.rd-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 10px 14px; border-bottom: 1px solid var(--border); }
.rd-body { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 12px; padding: 12px; }
.rd-panel { background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 14px 16px; }
.rd-clip { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.rd-clip textarea, .rd-field input { width: 100%; }
.rd-field { display: flex; flex-direction: column; gap: 4px; flex: 1; min-width: 180px; font-size: 13px; }
.rd-field span { color: var(--muted); }
.rd-wrap { flex: 1; min-height: 0; background: #000; border-radius: var(--radius-sm);
  display: flex; justify-content: center; align-items: flex-start; overflow: hidden; }
.rd-wrap:fullscreen { border-radius: 0; align-items: center; }
.rd-screen { outline: none; }
.rd-screen:focus { box-shadow: 0 0 0 2px var(--accent); }
.rd-check { display: inline-flex; align-items: center; gap: 5px; font-size: 13px; color: var(--muted); }
.rd-seg { display: inline-flex; align-items: center; gap: 4px; }
.rd-danger { color: var(--crit); }
textarea { font-family: var(--mono, ui-monospace, monospace); font-size: 12.5px; }
@media (max-width: 640px) { .rd-clip { grid-template-columns: 1fr; } .rd-card { width: 100vw; height: 100vh; border-radius: 0; } }
</style>
