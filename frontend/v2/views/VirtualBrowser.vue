<script setup>
// Virtueller Browser: ein echtes Chromium im Netz des gewählten Clients, gestreamt über guacd/Guacamole.
import Guacamole from 'guacamole-common-js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { del, get, post } from '../api'
import { store, toast } from '../store'

const customerId = ref(store.customer || null)
watch(() => store.customer, v => { if (v) customerId.value = v })
const customers = computed(() => store.customers || [])

const clients = ref([])
const clientId = ref(null)
const available = ref(true)
const address = ref('')
const sid = ref(null)
const state = ref('idle') // idle | connecting | connected | error
const error = ref('')
const scaleFit = ref(true)
const clip = ref({ open: false, remote: '', local: '' })
const wrap = ref(null)
const screen = ref(null)
let client = null
let keyboard = null
let resizeObs = null
let resizeTimer = null

const STATES = { 0: 'idle', 1: 'connecting', 2: 'connecting', 3: 'connected', 4: 'idle', 5: 'idle' }
const onlineClients = computed(() => clients.value.filter(c => c.online))

async function loadClients() {
  clients.value = []; clientId.value = null
  if (!customerId.value) return
  const r = await get(`/vbrowser/clients?customer_id=${customerId.value}`, { silent: true }).catch(() => null)
  if (!r) return
  clients.value = r.clients
  available.value = r.available !== false
  clientId.value = r.default || r.clients.find(c => c.online)?.id || null
}
onMounted(loadClients)
watch(customerId, () => { disconnect(); loadClients() })

function area() {
  const r = wrap.value?.getBoundingClientRect() || { width: 1360, height: 900 }
  return {
    w: Math.max(640, Math.floor(r.width)),
    h: Math.max(400, Math.floor(document.fullscreenElement ? r.height : Math.min(r.height, window.innerHeight - 170)))
  }
}
function fit() {
  if (!client) return
  const d = client.getDisplay()
  if (!d.getWidth()) return
  const a = area()
  const s = scaleFit.value ? Math.min(a.w / d.getWidth(), a.h / d.getHeight(), 1) : 1
  d.scale(s)
}

async function open() {
  error.value = ''
  if (!customerId.value) { error.value = 'Bitte einen Kunden wählen.'; return }
  if (!clientId.value) { error.value = 'Bitte einen Client (Netz-Standpunkt) wählen.'; return }
  if (!address.value.trim()) { error.value = 'Bitte eine Adresse eingeben (z. B. 192.168.1.1).'; return }
  state.value = 'connecting'
  let r
  try {
    r = await post('/vbrowser', { customer_id: customerId.value, host_id: clientId.value, url: address.value })
  } catch (e) { error.value = e.message; state.value = 'error'; return }
  sid.value = r.sid
  clients.value = r.clients || clients.value
  clientId.value = r.host_id
  if (r.fell_back) toast(`Über „${r.client_name}“ geöffnet – der gewählte Client konnte das Ziel nicht erreichen.`, 'info', 7000)
  await nextTick()
  connect(r.token)
}

function connect(token) {
  const el = screen.value
  el.innerHTML = ''
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  const tunnel = new Guacamole.WebSocketTunnel(`${proto}://${location.host}/api/vbrowser/ws`)
  client = new Guacamole.Client(tunnel)
  el.appendChild(client.getDisplay().getElement())

  client.onstatechange = s => { state.value = STATES[s] || state.value; if (s === 3) { fit(); el.focus() } }
  client.onerror = st => { error.value = st.message || 'Verbindung fehlgeschlagen'; state.value = 'error'; cleanup() }
  tunnel.onerror = st => { if (!error.value) error.value = st.message || 'Verbindung unterbrochen'; state.value = 'error' }
  client.onclipboard = (stream, mimetype) => {
    if (!/^text\//.test(mimetype)) return
    const reader = new Guacamole.StringReader(stream)
    let data = ''
    reader.ontext = t => { data += t }
    reader.onend = () => { clip.value.remote = data }
  }
  client.getDisplay().onresize = () => fit()

  const mouse = new Guacamole.Mouse(client.getDisplay().getElement())
  mouse.onEach(['mousedown', 'mouseup', 'mousemove'], e => client.sendMouseState(e.state, true))
  keyboard = new Guacamole.Keyboard(el)
  keyboard.onkeydown = k => { client.sendKeyEvent(1, k); return false }
  keyboard.onkeyup = k => client.sendKeyEvent(0, k)

  const { w, h } = area()
  client.connect(`token=${encodeURIComponent(token)}&sid=${encodeURIComponent(sid.value)}&width=${w}&height=${h}&dpi=${Math.round(96 * (window.devicePixelRatio || 1))}`)
  resizeObs = new ResizeObserver(() => {
    clearTimeout(resizeTimer)
    resizeTimer = setTimeout(() => { if (state.value === 'connected') { const a = area(); client.sendSize(a.w, a.h); fit() } }, 400)
  })
  resizeObs.observe(wrap.value)
}

function cleanup() {
  if (keyboard) { keyboard.onkeydown = keyboard.onkeyup = null; keyboard.reset() }
  resizeObs?.disconnect()
  client = keyboard = resizeObs = null
}
async function disconnect() {
  try { client?.disconnect() } catch { /* already gone */ }
  cleanup()
  if (sid.value) { const s = sid.value; sid.value = null; await del(`/vbrowser/${s}`).catch(() => {}) }
  state.value = 'idle'
}

function fullscreen() {
  if (document.fullscreenElement) document.exitFullscreen()
  else wrap.value?.requestFullscreen?.().then(() => setTimeout(() => { const a = area(); client?.sendSize(a.w, a.h); fit() }, 300))
}
function sendClipboard() {
  if (!client || !clip.value.local) return
  const w = new Guacamole.StringWriter(client.createClipboardStream('text/plain'))
  w.sendText(clip.value.local); w.sendEnd()
  toast('Text in die Zwischenablage des Browsers übertragen – dort mit Strg+V einfügen', 'success')
}
async function copyRemote() {
  try { await navigator.clipboard.writeText(clip.value.remote); toast('Kopiert', 'success') } catch { toast('Bitte manuell kopieren', 'error') }
}

onBeforeUnmount(disconnect)
</script>

<template>
  <div class="vb">
    <div style="margin-bottom:14px">
      <h2 style="margin:0;font-size:20px">Virtueller Browser</h2>
      <div class="muted small" style="margin-top:2px">Ein echter Browser im Netz deines Kunden – gestreamt über den Agent eines Clients. Du navigierst direkt in der Adressleiste des Browsers, als säßest du an diesem Client.</div>
    </div>

    <div class="card" style="display:flex;flex-direction:column;gap:12px;margin-bottom:14px">
      <template v-if="state === 'idle' || state === 'error'">
        <div class="controls">
          <label v-if="customers.length > 1 || !customerId" class="field">
            <span>Kunde</span>
            <select v-model.number="customerId">
              <option :value="null" disabled>– wählen –</option>
              <option v-for="c in customers" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </label>
          <label class="field">
            <span>Über Client</span>
            <select v-model.number="clientId">
              <option :value="null" disabled>– wählen –</option>
              <option v-for="c in clients" :key="c.id" :value="c.id" :disabled="!c.online">
                {{ c.name }}{{ c.online ? '' : ' (offline)' }}{{ c.default ? ' ★' : '' }}
              </option>
            </select>
          </label>
          <span v-if="customerId && !onlineClients.length" class="muted small note">Kein Client dieses Kunden ist online.</span>
        </div>
        <div class="addr">
          <input v-model="address" class="mono" placeholder="z. B. 192.168.1.1 oder https://dockge.kunde.local" @keyup.enter="open" />
          <button class="btn primary" :disabled="state === 'connecting' || !available" @click="open">
            {{ state === 'connecting' ? 'Starte …' : 'Öffnen' }}
          </button>
        </div>
        <div v-if="!available" class="err">Browser-Komponenten sind im Container nicht installiert (Image neu bauen).</div>
        <div v-if="error" class="err">{{ error }}</div>
      </template>
      <template v-else>
        <div class="row wrap" style="gap:8px">
          <span class="badge" :class="state === 'connected' ? 'ok' : 'warn'">{{ state === 'connected' ? 'verbunden' : 'verbinde …' }}</span>
          <button class="btn sm" style="color:var(--crit)" @click="disconnect">Schließen</button>
          <button class="btn sm ghost" :disabled="state !== 'connected'" @click="fullscreen">⛶ Vollbild</button>
          <button class="btn sm ghost" :disabled="state !== 'connected'" @click="clip.open = !clip.open">Zwischenablage</button>
          <label class="row small" style="gap:6px"><input v-model="scaleFit" type="checkbox" style="width:auto" @change="fit" /> an Fenster anpassen</label>
          <span class="grow"></span>
          <span class="muted small">Navigation direkt in der Adressleiste des Browsers im Bild</span>
        </div>
        <div v-if="error" class="err">{{ error }}</div>
      </template>
    </div>

    <div v-if="clip.open" class="card grid" style="grid-template-columns:1fr 1fr;gap:16px;margin-bottom:14px">
      <div><h3 style="margin:0 0 6px;font-size:14px">An den Browser senden</h3>
        <textarea v-model="clip.local" rows="3" class="mono" style="width:100%" placeholder="Text hier einfügen …"></textarea>
        <button class="btn sm" style="margin-top:6px" @click="sendClipboard">In Zwischenablage</button></div>
      <div><h3 style="margin:0 0 6px;font-size:14px">Zwischenablage des Browsers</h3>
        <textarea :value="clip.remote" rows="3" class="mono" style="width:100%" readonly placeholder="Im Browser kopierter Text erscheint hier"></textarea>
        <button class="btn sm" style="margin-top:6px" :disabled="!clip.remote" @click="copyRemote">Kopieren</button></div>
    </div>

    <div v-if="sid || state === 'connecting'" ref="wrap" class="vb-wrap live">
      <div ref="screen" class="vb-screen" tabindex="0"></div>
      <p v-if="state === 'connecting'" class="vb-empty"><span class="spin"></span> Browser wird im Kundennetz gestartet …</p>
    </div>
    <div v-else class="card vb-empty" style="padding:30px">
      <p>Wähle einen Client und gib die Adresse eines Geräts ein (Switch, Firewall, Drucker …), dann „Öffnen".</p>
      <p class="muted small">Es öffnet sich ein echter Browser im Netz des gewählten Clients. Du bedienst ihn wie einen normalen Browser – inkl. Adressleiste, Login und Downloads.</p>
    </div>
  </div>
</template>

<style scoped>
.vb { display: flex; flex-direction: column; min-height: 0; }
.controls { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 14px; }
.controls .field { min-width: 200px; }
.controls .field select { min-width: 200px; }
.controls .note { align-self: center; }
.addr { display: flex; align-items: stretch; gap: 6px; }
.addr input { flex: 1 1 auto; min-width: 0; }
.addr .btn { flex: none; }
.err { color: var(--crit); font-size: 13px; }
.vb-wrap { background: #000; border-radius: var(--radius); overflow: hidden; display: flex; justify-content: center; align-items: flex-start; }
.vb-wrap.live { height: calc(100vh - 230px); min-height: 400px; }
.vb-wrap:fullscreen { height: 100vh; border-radius: 0; }
.vb-screen { outline: none; }
.vb-screen:focus { box-shadow: 0 0 0 2px var(--accent); }
.vb-empty { text-align: center; color: var(--muted); }
</style>
