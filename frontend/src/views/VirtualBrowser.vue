<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { del, get, post } from '../api'
import { store, toast } from '../store'

// customer: use the one selected in the header, or let the user pick here
const customerId = ref(store.customer || null)
watch(() => store.customer, v => { if (v) customerId.value = v })
const customers = computed(() => store.customers || [])

const clients = ref([])
const clientId = ref(null)
const url = ref('')
const sid = ref(null)
const entry = ref('')
const origin = ref('')
const address = ref('')
const busy = ref(false)
const err = ref('')
const frame = ref(null)

async function loadClients() {
  clients.value = []; clientId.value = null
  if (!customerId.value) return
  const r = await get(`/webproxy/clients?customer_id=${customerId.value}`).catch(() => null)
  if (!r) return
  clients.value = r.clients
  clientId.value = r.default || r.clients.find(c => c.online)?.id || null
}
onMounted(loadClients)
watch(customerId, () => { closeSession(); loadClients() })

async function openSession() {
  err.value = ''
  if (!customerId.value) { err.value = 'Bitte einen Kunden wählen.'; return }
  if (!clientId.value) { err.value = 'Bitte einen Client (Netz-Standpunkt) wählen.'; return }
  if (!url.value.trim()) { err.value = 'Bitte eine Adresse eingeben (z. B. 192.168.1.1).'; return }
  busy.value = true
  try {
    const r = await post('/webproxy', { customer_id: customerId.value, host_id: clientId.value, url: url.value })
    sid.value = r.sid; entry.value = r.entry; origin.value = r.origin
    clients.value = r.clients; clientId.value = r.host_id
    address.value = url.value
    if (r.fell_back) toast(`Über „${r.client_name}" geöffnet – der gewählte Client konnte das Ziel nicht erreichen.`, 'info', 7000)
  } catch (e) { err.value = e.message } finally { busy.value = false }
}

async function switchClient() {
  if (!sid.value) { return }
  try {
    await post(`/webproxy/${sid.value}/switch`, { host_id: clientId.value })
    toast('Netz-Standpunkt gewechselt', 'success')
    reload()
  } catch (e) { err.value = e.message }
}

function reload() { if (frame.value) { try { frame.value.contentWindow.location.reload() } catch { frame.value.src = entry.value } } }
function goHome() { if (frame.value) frame.value.src = entry.value }

function onFrameLoad() {
  try {
    const p = frame.value.contentWindow.location.pathname
    const marker = `/api/webproxy/go/${sid.value}/`
    if (p.startsWith(marker)) address.value = origin.value + '/' + p.slice(marker.length)
  } catch { /* cross-origin navigation – keep last address */ }
}

async function closeSession() {
  if (sid.value) { const s = sid.value; sid.value = null; entry.value = ''; await del(`/webproxy/${s}`).catch(() => {}) }
}
onUnmounted(closeSession)

const onlineClients = computed(() => clients.value.filter(c => c.online))
</script>

<template>
  <div class="page vb">
    <header class="page-head">
      <h1>Virtueller Browser</h1>
      <p class="hint">Öffnet Weboberflächen von Geräten im Kundennetz – getunnelt über den Agent eines Clients, als
        würdest du direkt an diesem Client sitzen.</p>
    </header>

    <div class="card vbbar">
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
          <select v-model.number="clientId" @change="switchClient">
            <option :value="null" disabled>– wählen –</option>
            <option v-for="c in clients" :key="c.id" :value="c.id" :disabled="!c.online">
              {{ c.name }}{{ c.online ? '' : ' (offline)' }}{{ c.default ? ' ★' : '' }}
            </option>
          </select>
        </label>
        <span v-if="customerId && !onlineClients.length" class="muted small note">Kein Client dieses Kunden ist online.</span>
      </div>
      <div class="addr">
        <button class="ghost navbtn" :disabled="!sid" title="Zur Startseite" @click="goHome">⌂</button>
        <button class="ghost navbtn" :disabled="!sid" title="Neu laden" @click="reload">⟳</button>
        <input v-model="address" placeholder="z. B. 192.168.1.1 oder https://192.168.1.1:4443"
               @keyup.enter="url = address; openSession()" />
        <button class="primary" :disabled="busy" @click="url = address; openSession()">Öffnen</button>
        <button v-if="sid" class="ghost navbtn" title="Sitzung schließen" @click="closeSession">✕</button>
      </div>
      <div v-if="err" class="err">{{ err }}</div>
    </div>

    <div v-if="sid" class="card frame-wrap">
      <iframe ref="frame" :src="entry" class="vframe"
              sandbox="allow-same-origin allow-scripts allow-forms allow-popups allow-modals allow-downloads"
              @load="onFrameLoad"></iframe>
    </div>
    <div v-else class="card empty">
      <p>Wähle einen Client und gib die Adresse eines Geräts ein (Switch, Firewall, Drucker …), dann „Öffnen".</p>
      <p class="muted small">Die Seite läuft in einer abgeschotteten Ansicht. Hinweis: Der Datenverkehr kommt aus dem
        Netz des gewählten Clients.</p>
    </div>
  </div>
</template>

<style scoped>
.vb { display: flex; flex-direction: column; min-height: 0; }
.vbbar { display: flex; flex-direction: column; gap: 12px; }
.controls { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 14px; }
.field { display: flex; flex-direction: column; gap: 4px; font-weight: 600; font-size: 13px; }
.field select { font: inherit; padding: 7px 10px; min-width: 200px; max-width: 100%; }
.controls .note { align-self: center; }
.addr { display: flex; align-items: stretch; gap: 6px; }
.addr input { flex: 1 1 auto; min-width: 0; font: inherit; font-family: var(--mono, monospace); padding: 8px 10px; }
.addr button { flex: none; }
.addr button.navbtn { font-size: 16px; line-height: 1; padding: 0 12px; }
.err { color: var(--crit); font-size: 13px; }
.frame-wrap { flex: 1; padding: 0; overflow: hidden; min-height: 70vh; }
.vframe { width: 100%; height: 100%; min-height: 70vh; border: 0; background: #fff; display: block; }
.empty { text-align: center; color: var(--muted); }
</style>
