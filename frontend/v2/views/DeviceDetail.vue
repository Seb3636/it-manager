<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post, put, del } from '../api'
import { can, on, toast } from '../store'
import { ago, duration, kindIcon, rate, speed } from '../../src/utils'
import MetricChart from '../../src/components/MetricChart.vue'
import DeviceForm from '../components/DeviceForm.vue'
import ConnectedTo from '../components/ConnectedTo.vue'
import PortLinkEditor from '../components/PortLinkEditor.vue'
import PortTarget from '../components/PortTarget.vue'

const editing = ref(false)
function onSaved() { editing.value = false; loadDev() }
async function removeDevice() {
  if (!confirm(`Netzwerkgerät „${dev.value.name}“ wirklich löschen? Verlauf und Zuordnungen gehen verloren.`)) return
  try { await del(`/network/devices/${id}`); toast('Gerät gelöscht', 'success'); router.push('/network') } catch {}
}

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const dev = ref(null)
const metrics = ref([])
const hours = ref(6)
const loading = ref(true)
const portQ = ref('')
let timer, off

async function loadDev() { try { dev.value = await get(`/network/devices/${id}`) } finally { loading.value = false } }
async function loadMetrics() { try { metrics.value = await get(`/network/devices/${id}/metrics?hours=${hours.value}`) } catch { metrics.value = [] } }
function setRange(h) { hours.value = h; loadMetrics() }

// ---- live actions (operator) ----
const busy = ref({})
async function pollNow() {
  busy.value = { ...busy.value, poll: true }
  try {
    const d = await post(`/network/devices/${id}/poll`)   // single on-demand poll; returns the fresh device
    if (d?.id) dev.value = d
    loadMetrics()
    toast('Gerät abgefragt', 'success')
  } catch {} finally { busy.value = { ...busy.value, poll: false } }
}
async function togglePause() {
  const next = !dev.value.paused
  if (next && !confirm(`Überwachung von „${dev.value.name}“ pausieren? Es werden keine Abfragen mehr durchgeführt, bis du fortsetzt.`)) return
  busy.value = { ...busy.value, pause: true }
  try {
    await put(`/network/devices/${id}/pause`, { paused: next })
    dev.value = { ...dev.value, paused: next }
    toast(next ? 'Überwachung pausiert' : 'Überwachung fortgesetzt', 'success')
  } catch {} finally { busy.value = { ...busy.value, pause: false } }
}

onMounted(() => {
  loadDev(); loadMetrics(); loadLinks()
  timer = setInterval(() => { loadDev(); loadMetrics(); loadLinks() }, 60000)
  off = on('netdev', d => { if (d.id === id) dev.value = { ...dev.value, ...d } })
})
onUnmounted(() => { clearInterval(timer); off && off() })

const snap = computed(() => dev.value?.snapshot || {})
const watched = computed(() => new Set(dev.value?.watched_ports || []))
const ports = computed(() => (snap.value.ports || []).filter(p => p.physical))
const shownPorts = computed(() => {
  const t = portQ.value.trim().toLowerCase()
  return ports.value.filter(p => !t || `${p.name} ${p.alias || ''} ${p.descr || ''}`.toLowerCase().includes(t))
})

// ---- front panel (physical port layout, like on the device) ----
const selected = ref(null)
const portsById = computed(() => Object.fromEntries((snap.value.ports || []).map(p => [p.index, p])))
const lags = computed(() => (snap.value.ports || []).filter(p => p.lag && p.oper === 'up'))
const lagsIdle = computed(() => (snap.value.ports || []).filter(p => p.lag && p.oper !== 'up').length)
// one panel per stack unit, ports in two rows (odd top, even bottom) like on the front plate
const panels = computed(() => {
  const groups = {}
  ports.value.forEach(p => (groups[p.unit ?? 0] ||= []).push(p))
  return Object.entries(groups).map(([unit, list]) => ({
    unit: Object.keys(groups).length > 1 ? unit : null,
    rows: list.length <= 12 ? [list] : [list.filter((_, i) => i % 2 === 0), list.filter((_, i) => i % 2 === 1)],
  }))
})
function portNo(p) { const m = (p.name || '').match(/(\d+)\s*$/); return m ? m[1] : p.index }
function portClass(p) {
  if (p.admin === 'down') return 'admin-down'
  if (p.oper !== 'up') return 'down'
  if (p.err_delta) return 'err'
  if (p.speed >= 10000) return 'up10g'
  if (p.speed >= 1000) return 'up1g'
  return 'up100'
}
function portTitle(p) {
  return [`${p.name}${p.alias ? ' – ' + p.alias : ''}`, `Status: ${p.oper} (admin ${p.admin})`,
    p.oper === 'up' ? `Speed: ${speed(p.speed)} ${p.duplex || ''}` : '', p.pvid ? `PVID: ${p.pvid}` : '',
    p.tagged?.length ? `Tagged: ${p.tagged.join(', ')}` : '', p.lldp ? `Nachbar: ${p.lldp.sys_name} (${p.lldp.port_id})` : '',
    p.macs ? `${p.macs} MAC(s)` : ''].filter(Boolean).join('\n')
}
const selPort = computed(() => selected.value != null ? portsById.value[selected.value] : null)
const sinceChange = p => p?.last_change == null ? '–' : duration(Math.max(0, p.last_change))
async function toggleWatch(p) {
  const s = new Set(dev.value.watched_ports || [])
  s.has(p.index) ? s.delete(p.index) : s.add(p.index)
  try {
    const r = await put(`/network/devices/${id}/watch`, { ports: [...s] })
    dev.value = { ...dev.value, watched_ports: r.watched_ports }
    toast(s.has(p.index) ? `${p.name} wird überwacht – Alarm bei Linkausfall` : `${p.name} nicht mehr überwacht`, 'success')
  } catch {}
}

// ---- port links (what is plugged into each port) ----
const links = ref({ ports: {}, connected_to: [] })
async function loadLinks() { try { links.value = await get(`/network/devices/${id}/links`) } catch {} }
const editLink = ref(null) // { port, current, lldp }
function openLink(p) { editLink.value = { port: p.name, current: links.value.ports[p.name], lldp: p.lldp } }
function linkSaved(r) { links.value = r; editLink.value = null }

// ---- proxmox guests (operator) ----
const guestQ = ref('')
const pxSum = computed(() => dev.value?.proxmox || {})
const pxGuests = computed(() => dev.value?.snapshot?.proxmox?.api?.guests || [])
const shownGuests = computed(() => {
  const t = guestQ.value.trim().toLowerCase()
  return pxGuests.value.filter(g => !t || `${g.vmid} ${g.name} ${(g.tags || []).join(' ')}`.toLowerCase().includes(t))
})
const PX_LABEL = { start: 'Starten', shutdown: 'Herunterfahren', reboot: 'Neu starten', stop: 'Hart stoppen' }
async function guestAction(g, act) {
  const kind = g.type === 'qemu' ? 'VM' : 'Container'
  if (act !== 'start' && !confirm(`${kind} ${g.vmid} „${g.name}": ${PX_LABEL[act]}?${act === 'stop' ? '\n\nAchtung: wie Strom ziehen – ungespeicherte Daten gehen verloren.' : ''}`)) return
  const k = `g:${g.vmid}:${act}`
  busy.value = { ...busy.value, [k]: true }
  try {
    await post(`/network/devices/${id}/proxmox/action`, { node: g.node, type: g.type, vmid: g.vmid, action: act })
    toast(`${kind} ${g.name}: ${PX_LABEL[act]} ausgelöst`, 'success')
    setTimeout(loadDev, 5000)   // guest state settles a few seconds after the task is queued
  } catch {} finally { busy.value = { ...busy.value, [k]: false } }
}

// ---- fritzbox control (operator; requires "Steuerung erlauben" on the device) ----
const fbApi = computed(() => dev.value?.snapshot?.fritzbox?.api || {})
const fbControl = computed(() => !!dev.value?.integration_config?.control)
const wlans = computed(() => fbApi.value.wlans || [])
const smarthome = computed(() => fbApi.value.smarthome || [])
// FRITZ!Box LAN ports (front-panel, like the sockets on the box)
const fbLan = computed(() => fbApi.value.lan || null)
const fbPorts = computed(() => (fbLan.value?.ports || []))
const fbSel = ref(null)
const fbSelPort = computed(() => fbPorts.value.find(p => p.port === fbSel.value) || null)
function fbRate(kbit) { return kbit ? (kbit >= 1e6 ? `${(kbit / 1e6).toLocaleString('de-DE')} Gbit/s` : `${Math.round(kbit / 1e3)} Mbit/s`) : '–' }
function fbPortClass(p) { return !p.connected ? 'down' : p.rate && p.rate < 1e6 ? 'up100' : 'up1g' }
function fbPortTitle(p) {
  return [`LAN ${p.port}`, p.connected ? 'verbunden' : 'frei',
    p.rate ? `Rate: ${fbRate(p.rate)}` : '', p.peer ? `Nachbar: ${p.peer}` : '',
    p.devices?.length ? `Geräte: ${p.devices.join(', ')}` : ''].filter(Boolean).join('\n')
}
async function fritzAction(action, params = {}, confirmText = null) {
  if (confirmText && !confirm(confirmText)) return
  const k = `f:${action}:${params.wlan ?? params.ain ?? ''}`
  busy.value = { ...busy.value, [k]: true }
  try {
    const r = await post(`/network/devices/${id}/fritzbox/action`, { action, ...params })
    toast(r?.message || 'Ausgeführt', 'success')
    setTimeout(loadDev, 3000)
  } catch {} finally { busy.value = { ...busy.value, [k]: false } }
}

// ---- Synology NAS (via SNMP) ----
const syno = computed(() => { const s = snap.value.synology; return s && !s.error ? s : null })
const dsDot = ok => ok === 1 || ok === 2 ? 'ok' : ok == null ? '' : 'crit'

const ups = computed(() => dev.value?.ups)
// ---- UPS detail (read-only, full snapshot) ----
const uSnap = computed(() => dev.value?.snapshot?.ups || null)
const uFmt = (v, unit, d = 0) => v == null ? '–' : `${Number(v).toLocaleString('de-DE', { maximumFractionDigits: d })} ${unit}`
const uRuntime = m => m == null ? '–' : m >= 60 ? `${Math.floor(m / 60)} h ${Math.round(m % 60)} min` : `${Math.round(m)} min`

// ---- Sophos firewall (read-only summary) ----
function openLog() { window.open(`/syslog/${id}`, `itm-syslog-${id}`, 'width=1280,height=860') }
const sSum = computed(() => dev.value?.sophos || {})
const sApi = computed(() => dev.value?.snapshot?.sophos?.api || {})
const sUpd = computed(() => dev.value?.snapshot?.sophos?.updates || null)
const sCounts = computed(() => sApi.value.counts || {})
const sServices = computed(() => sApi.value.services || [])
const sServicesActive = computed(() => sServices.value.filter(s => s.status !== 'UNREGISTERED').length)
const sServicesOk = computed(() => sServices.value.filter(s => s.status === 'RUNNING').length)
const sServicesBad = computed(() => sSum.value.services_down || [])
const sIfaces = computed(() => (sApi.value.interfaces || []).slice()
  .sort((a, b) => (b.connected - a.connected) || String(a.hardware || a.name).localeCompare(String(b.hardware || b.name), undefined, { numeric: true })))
const sCertIssues = computed(() => ((dev.value?.snapshot?.sophos?.certs || {}).results || [])
  .filter(r => r.error || r.days <= 21 || r.domain_ok === false || (r.trusted === false && !r.self_signed)).length)

// ---- UniFi controller (read-only summary) ----
const uiSum = computed(() => dev.value?.unifi || {})
const uiApi = computed(() => dev.value?.snapshot?.unifi?.api || {})
const uiDevices = computed(() => (uiApi.value.devices || []).slice()
  .sort((a, b) => (b.online - a.online) || String(a.name || '').localeCompare(String(b.name || ''))))
const UI_TYPE = { WIRELESS: 'WLAN', WIRED: 'LAN', VPN: 'VPN', TELEPORT: 'Teleport' }
const uiClientsByType = computed(() => Object.entries(uiSum.value.clients_by_type || {}).map(([k, v]) => `${v} ${UI_TYPE[k] || k}`).join(' · '))
function uiRole(d) { const f = d.features || []; return f.includes('gateway') ? '⛨' : f.includes('accessPoint') ? '📶' : f.includes('switching') ? '⇄' : '●' }
function uiBps(v) { if (v == null) return '–'; const u = ['bit/s', 'kbit/s', 'Mbit/s', 'Gbit/s']; let i = 0; while (v >= 1000 && i < u.length - 1) { v /= 1000; i++ } return `${v.toFixed(i ? 1 : 0)} ${u[i]}` }
const hasRtt = computed(() => metrics.value.some(m => m.rtt != null))
const hasThroughput = computed(() => metrics.value.some(m => m.in_rate != null))
const hasCpu = computed(() => metrics.value.some(m => m.cpu != null))
const hasUps = computed(() => metrics.value.some(m => m.ups_charge != null))
</script>

<template>
  <div v-if="loading && !dev" class="grid tiles"><div v-for="i in 4" :key="i" class="skeleton" style="height:120px"></div></div>

  <template v-else-if="dev">
    <div class="row wrap" style="gap:14px;margin-bottom:20px">
      <button class="icon-btn" title="Zurück" @click="router.push('/network')">←</button>
      <div class="avatar" style="width:46px;height:46px;border-radius:14px;font-size:22px;background:var(--surface-2);display:grid;place-items:center">{{ kindIcon(dev.kind) }}</div>
      <div>
        <h2 style="margin:0;font-size:22px;letter-spacing:-.01em">{{ dev.name }}</h2>
        <div class="muted" style="font-size:13.5px">{{ dev.kind_label }}<template v-if="dev.address"> · {{ dev.address }}</template></div>
      </div>
      <span class="badge" :class="dev.paused ? '' : dev.status === 'online' ? 'ok' : dev.status === 'offline' ? 'crit' : 'warn'" style="margin-left:6px">
        <span class="dot" :class="dev.status === 'online' ? 'ok' : dev.status === 'offline' ? 'crit' : 'warn'"></span>
        {{ dev.paused ? 'Pausiert' : dev.status === 'online' ? 'Online' : dev.status === 'offline' ? 'Offline' : 'Unbekannt' }}
      </span>
      <div class="right row wrap" style="gap:6px">
        <span v-if="dev.uptime" class="badge">⏱ {{ duration(dev.uptime) }}</span>
        <button v-if="can('operator')" class="btn sm ghost" :disabled="busy.poll" @click="pollNow">
          <span v-if="busy.poll" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>↻ Jetzt abfragen</span>
        </button>
        <button v-if="can('operator')" class="btn sm ghost" :disabled="busy.pause" @click="togglePause">
          {{ dev.paused ? '▶ Fortsetzen' : '⏸ Pausieren' }}
        </button>
        <button v-if="dev.integration === 'sophos'" class="btn sm" @click="openLog">📋 Protokoll / Log öffnen</button>
        <button v-if="can('admin')" class="btn sm ghost" @click="editing = true">✎ Bearbeiten</button>
        <a :href="`/classic/network/${id}`" class="btn sm ghost">klassische Ansicht →</a>
      </div>
    </div>

    <DeviceForm v-if="editing" :device="dev" @close="editing = false" @saved="onSaved" />
    <PortLinkEditor v-if="editLink" :customer-id="dev.customer_id" :device-id="dev.id" :port="editLink.port" :current="editLink.current" :lldp="editLink.lldp"
      @close="editLink = null" @saved="linkSaved" />

    <div v-if="dev.status === 'offline'" class="card" style="margin-bottom:18px">
      <div class="row"><span class="dot crit"></span><strong>Offline</strong><span class="muted">· zuletzt gesehen {{ ago(dev.last_seen) }}</span></div>
      <div v-if="dev.last_error" class="meta muted" style="margin-top:6px">{{ dev.last_error }}</div>
    </div>

    <!-- Proxmox VMs & Container (live control) -->
    <div v-if="dev.integration === 'proxmox' && pxGuests.length" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:10px">
        <h3 style="margin:0;font-size:16px">VMs &amp; Container</h3>
        <span class="muted small">{{ pxSum.guests_running ?? pxGuests.filter(g => g.running).length }} / {{ pxGuests.length }} aktiv</span>
        <input v-model="guestQ" placeholder="Filter: ID, Name, Tag" class="right" style="max-width:220px" />
      </div>
      <div class="list">
        <div v-for="g in shownGuests" :key="g.type + g.vmid" class="list-row" style="padding:9px 2px" :style="{ opacity: g.running ? 1 : .62 }">
          <span class="dot" :class="g.running ? 'ok' : ''"></span>
          <div class="grow" style="min-width:0">
            <div class="ellipsis"><strong>{{ g.name }}</strong>
              <span class="badge" style="margin-left:6px">{{ g.type === 'qemu' ? 'VM' : 'CT' }} {{ g.vmid }}</span>
              <span v-if="g.lock" class="badge warn" style="margin-left:4px">🔒 {{ g.lock }}</span>
            </div>
            <div class="meta muted ellipsis">{{ g.node }} · {{ g.status }}<template v-if="g.running && g.uptime"> · {{ duration(g.uptime) }}</template></div>
          </div>
          <div v-if="can('operator') && dev.status === 'online'" class="row nowrap" style="gap:4px">
            <button v-if="!g.running" class="btn sm ghost" :disabled="busy['g:'+g.vmid+':start']" @click="guestAction(g, 'start')">▶ Start</button>
            <template v-else>
              <button class="btn sm ghost" :disabled="busy['g:'+g.vmid+':shutdown']" @click="guestAction(g, 'shutdown')" title="Herunterfahren">⏻</button>
              <button class="btn sm ghost" :disabled="busy['g:'+g.vmid+':reboot']" @click="guestAction(g, 'reboot')" title="Neu starten">⟳</button>
              <button class="btn sm ghost" style="color:var(--crit)" :disabled="busy['g:'+g.vmid+':stop']" @click="guestAction(g, 'stop')" title="Hart stoppen">■</button>
            </template>
          </div>
          <span v-else class="muted small nowrap">{{ g.status }}</span>
        </div>
        <div v-if="!shownGuests.length" class="empty" style="padding:24px">Keine Treffer</div>
      </div>
    </div>

    <!-- FRITZ!Box LAN ports (front panel, like the sockets on the box) -->
    <div v-if="dev.integration === 'fritzbox' && fbPorts.length" class="card" style="margin-bottom:18px">
      <div class="row wrap" style="margin-bottom:12px;align-items:center;gap:10px">
        <h3 style="margin:0;font-size:16px">LAN-Ports ({{ fbPorts.filter(p => p.connected).length }}/{{ fbPorts.length }})</h3>
        <div class="grow"></div>
        <div class="row wrap small muted" style="gap:6px;align-items:center">
          <span class="legend up1g"></span>verbunden <span class="legend down"></span>frei
        </div>
      </div>
      <div class="panel-wrap">
        <div class="panel">
          <div class="panel-row">
            <button v-for="p in fbPorts" :key="p.port" class="port" :class="[fbPortClass(p), { sel: fbSel === p.port }]"
              :title="fbPortTitle(p)" @click="fbSel = fbSel === p.port ? null : p.port">
              <span class="no">{{ p.port }}</span>
            </button>
          </div>
        </div>
      </div>
      <div v-if="fbSelPort" class="card" style="margin-top:12px;background:var(--surface-2)">
        <div class="row" style="align-items:center;gap:8px">
          <strong class="grow">LAN {{ fbSelPort.port }}</strong>
          <span class="badge" :class="fbSelPort.connected ? 'ok' : ''">{{ fbSelPort.connected ? 'verbunden' : 'frei' }}</span>
          <button class="icon-btn sm" @click="fbSel = null">✕</button>
        </div>
        <div class="list" style="margin-top:6px">
          <div v-if="fbSelPort.rate" class="list-row" style="padding:6px 2px"><div class="grow dim">Rate</div><span class="mono small">{{ fbRate(fbSelPort.rate) }}<template v-if="fbSelPort.max_rate"> / {{ fbRate(fbSelPort.max_rate) }}</template></span></div>
          <div v-if="fbSelPort.peer" class="list-row" style="padding:6px 2px"><div class="grow dim">Nachbar</div><span class="ellipsis">{{ fbSelPort.peer }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Geräte dahinter</div><span class="small ellipsis">{{ fbSelPort.devices?.length ? fbSelPort.devices.join(', ') : '–' }}</span></div>
        </div>
      </div>
    </div>

    <!-- FRITZ!Box control (WLAN, Smart Home, Internet) -->
    <div v-if="dev.integration === 'fritzbox' && (wlans.length || smarthome.length)" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:10px">
        <h3 style="margin:0;font-size:16px">FRITZ!Box-Steuerung</h3>
        <button v-if="fbControl && can('operator') && dev.status === 'online'" class="btn sm ghost right" :disabled="busy['f:reconnect:']"
          @click="fritzAction('reconnect', {}, 'Internetverbindung neu aufbauen? Die Verbindung ist kurz unterbrochen, die öffentliche IP kann sich ändern.')">↻ Internet neu verbinden</button>
      </div>

      <div v-if="!fbControl" class="meta muted" style="margin-bottom:10px">
        Steuerung ist für diese FRITZ!Box nicht freigegeben – nur Anzeige. Freigeben in der
        <a :href="`/classic/network/${id}`">klassischen Ansicht</a> (Gerät bearbeiten → „Steuerung erlauben").
      </div>

      <!-- WLAN -->
      <template v-if="wlans.length">
        <div class="section-title" style="margin:4px 2px 6px">WLAN</div>
        <div class="list">
          <div v-for="w in wlans" :key="w.id" class="list-row" style="padding:9px 2px" :style="{ opacity: w.enabled ? 1 : .6 }">
            <span class="dot" :class="w.enabled ? 'ok' : ''"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ w.ssid || '–' }}</strong><span v-if="w.guest" class="badge" style="margin-left:6px">Gast</span></div>
              <div class="meta muted ellipsis">{{ w.band }}<template v-if="w.channel"> · Kanal {{ w.channel }}</template><template v-if="w.enabled"> · {{ w.clients ?? 0 }} Clients</template></div>
            </div>
            <button v-if="fbControl && can('operator') && dev.status === 'online'" class="btn sm ghost" :disabled="busy['f:wlan:'+w.id]"
              @click="fritzAction('wlan', { wlan: w.id, enable: !w.enabled }, w.enabled ? `WLAN ${w.ssid} (${w.band}) ausschalten? Verbundene Geräte verlieren die Verbindung.` : null)">
              {{ w.enabled ? 'Ausschalten' : 'Einschalten' }}
            </button>
            <span v-else class="badge" :class="w.enabled ? 'ok' : ''">{{ w.enabled ? 'an' : 'aus' }}</span>
          </div>
        </div>
      </template>

      <!-- Smart Home -->
      <template v-if="smarthome.length">
        <div class="section-title" style="margin:14px 2px 6px">Smart Home</div>
        <div class="list">
          <div v-for="(s, i) in smarthome" :key="i" class="list-row" style="padding:9px 2px" :style="{ opacity: s.present ? 1 : .55 }">
            <span class="dot" :class="s.switch === 'ON' ? 'ok' : ''"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ s.name }}</strong></div>
              <div class="meta muted ellipsis">{{ s.product }}<template v-if="s.power != null"> · {{ s.power.toFixed(1).replace('.', ',') }} W</template><template v-if="s.temp != null"> · {{ s.temp.toFixed(1).replace('.', ',') }} °C</template></div>
            </div>
            <button v-if="fbControl && can('operator') && dev.status === 'online' && s.switch && s.ain && s.present" class="btn sm ghost" :disabled="busy['f:switch:'+s.ain]"
              @click="fritzAction('switch', { ain: s.ain, state: s.switch === 'ON' ? 'OFF' : 'ON' }, s.switch === 'ON' ? `${s.name} ausschalten?` : null)">
              {{ s.switch === 'ON' ? 'Ausschalten' : 'Einschalten' }}
            </button>
            <span v-else class="badge" :class="!s.present ? '' : s.switch === 'ON' ? 'ok' : ''">{{ !s.present ? 'getrennt' : s.switch === 'ON' ? 'an' : s.switch === 'OFF' ? 'aus' : 'verbunden' }}</span>
          </div>
        </div>
      </template>

      <div class="meta muted" style="margin-top:12px">Neustart und FRITZ!OS-Update sind hier bewusst nicht enthalten – bei Bedarf über die klassische Ansicht.</div>
    </div>

    <!-- Sophos: Firmware-/Hauptversions-Hinweis (read-only) -->
    <div v-if="dev.integration === 'sophos' && sUpd && (sUpd.update_available || sUpd.new_major)" class="card" style="margin-bottom:18px"
      :style="{ borderColor: sUpd.update_available ? 'var(--warn)' : 'var(--border)' }">
      <div class="row">
        <span class="dot" :class="sUpd.update_available ? 'warn' : 'info'"></span>
        <strong>{{ sUpd.update_available ? 'Firmware-Update verfügbar' : 'Neue Hauptversion verfügbar' }}</strong>
        <span class="muted small">· installiert {{ sUpd.installed }}<template v-if="sUpd.newest?.version"> · neueste {{ sUpd.newest.version }}</template><template v-if="sUpd.newest?.released"> ({{ sUpd.newest.released }})</template></span>
        <a v-if="sUpd.newest?.notes" :href="sUpd.newest.notes" target="_blank" rel="noopener" class="btn sm ghost right">Release-Notes →</a>
      </div>
      <div class="meta muted" style="margin-top:6px">Einspielen über die Sophos-Weboberfläche – hier bewusst nur Anzeige.</div>
    </div>

    <!-- Sophos-Firewall-Summary (read-only) -->
    <div v-if="dev.integration === 'sophos'" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:10px">
        <h3 style="margin:0;font-size:16px">Sophos-Firewall</h3>
        <span class="badge right" :class="sSum.api_ok ? 'ok' : 'crit'" :title="sSum.api_error">API {{ sSum.api_ok ? '✓' : '✕' }}</span>
        <span class="badge" :class="sSum.snmp_ok ? 'ok' : 'crit'" :title="sSum.snmp_error">SNMP {{ sSum.snmp_ok ? '✓' : '✕' }}</span>
      </div>

      <div v-if="sServicesBad.length" class="row wrap" style="gap:6px;margin-bottom:12px">
        <span v-for="s in sServicesBad" :key="s" class="badge crit">⚠ {{ s }}</span>
      </div>

      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:18px">
        <div>
          <div class="section-title" style="margin:0 2px 4px">Überblick</div>
          <div class="list">
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Modell / Firmware</div><span class="right ellipsis small">{{ sSum.model || 'Sophos Firewall' }}<template v-if="sSum.firmware"> · SFOS {{ sSum.firmware }}</template></span></div>
            <div v-if="sApi.hostname" class="list-row" style="padding:7px 2px"><div class="grow dim">Hostname</div><span class="right ellipsis small">{{ sApi.hostname }}</span></div>
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Dienste</div><span><span class="badge" :class="sServicesBad.length ? 'warn' : 'ok'">{{ sServicesOk }}/{{ sServicesActive }} aktiv</span></span></div>
            <div v-if="sApi.atp" class="list-row" style="padding:7px 2px"><div class="grow dim">ATP (Threat Protection)</div><span><span class="badge" :class="sApi.atp.enabled ? 'ok' : ''">{{ sApi.atp.enabled ? 'aktiv' : 'aus' }}</span><span v-if="sApi.atp.policy" class="muted small"> · {{ sApi.atp.policy }}</span></span></div>
            <div v-if="sApi.auto_updates" class="list-row" style="padding:7px 2px"><div class="grow dim">Auto-Pattern-Updates</div><span><span class="badge" :class="sApi.auto_updates.pattern_auto ? 'ok' : 'warn'">{{ sApi.auto_updates.pattern_auto ? 'ein' : 'aus' }}</span><span v-if="sApi.auto_updates.pattern_interval" class="muted small"> · {{ sApi.auto_updates.pattern_interval }}</span></span></div>
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">VPN-Tunnel</div><span><template v-if="sSum.vpn_total">{{ sSum.vpn_total - (sSum.vpn_down?.length || 0) }}/{{ sSum.vpn_total }} aktiv</template><template v-else>–</template></span></div>
            <div v-if="(sApi.certificates || []).length || sCertIssues" class="list-row" style="padding:7px 2px"><div class="grow dim">Zertifikate</div><span><span class="badge" :class="sCertIssues ? 'warn' : 'ok'">{{ (sApi.certificates || []).length }}<template v-if="sCertIssues">, {{ sCertIssues }} prüfen</template></span></span></div>
            <div v-if="sSum.license_min_days != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Lizenz läuft (min.)</div><span><span class="badge" :class="sSum.license_min_days < 30 ? 'crit' : sSum.license_min_days < 90 ? 'warn' : 'ok'">{{ sSum.license_min_days }} Tage</span></span></div>
          </div>
        </div>
        <div>
          <div class="section-title" style="margin:0 2px 4px">Konfiguration</div>
          <div class="list">
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Firewall-Regeln</div><span>{{ sCounts.firewall_rules_enabled ?? '–' }} aktiv<template v-if="sCounts.firewall_rules"> / {{ sCounts.firewall_rules }}</template></span></div>
            <div v-if="sCounts.nat_rules != null" class="list-row" style="padding:7px 2px"><div class="grow dim">NAT-Regeln</div><span>{{ sCounts.nat_rules }}</span></div>
            <div v-if="sCounts.zones != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Zonen</div><span>{{ sCounts.zones }}</span></div>
            <div v-if="sCounts.web_policies != null || sCounts.ips_policies != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Web- / IPS-Richtlinien</div><span>{{ sCounts.web_policies ?? 0 }} / {{ sCounts.ips_policies ?? 0 }}</span></div>
            <div v-if="sCounts.users != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Benutzer<template v-if="sSum.live_users != null"> · online</template></div><span>{{ sCounts.users }}<template v-if="sSum.live_users != null"> · {{ sSum.live_users }}</template></span></div>
            <div v-if="sCounts.ip_hosts != null" class="list-row" style="padding:7px 2px"><div class="grow dim">IP-Hosts</div><span>{{ sCounts.ip_hosts }}</span></div>
            <div v-for="g in (sApi.gateways || [])" :key="g.name" class="list-row" style="padding:7px 2px"><div class="grow dim ellipsis">Gateway {{ g.name }}</div><span class="right nowrap"><span class="badge" :class="(g.type || '').toLowerCase() === 'active' ? 'ok' : ''">{{ g.type }}</span><span v-if="g.ip" class="muted small mono"> · {{ g.ip }}</span></span></div>
          </div>
        </div>
      </div>

      <template v-if="sIfaces.length">
        <div class="section-title" style="margin:14px 2px 6px">Schnittstellen</div>
        <div class="list">
          <div v-for="i in sIfaces" :key="i.name" class="list-row" style="padding:8px 2px" :style="{ opacity: i.connected ? 1 : .5 }">
            <span class="dot" :class="i.connected ? 'ok' : ''"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ i.name }}</strong><span v-if="i.zone" class="badge" style="margin-left:6px">{{ i.zone }}</span></div>
              <div class="meta muted ellipsis">{{ i.hardware }}<template v-if="i.ip"> · {{ i.ip }}</template></div>
            </div>
            <span class="small muted nowrap">{{ i.connected ? (((i.speed ? i.speed + ' Mbit/s' : '') + (i.duplex ? ' · ' + i.duplex : '')) || 'verbunden') : 'getrennt' }}</span>
          </div>
        </div>
      </template>

      <div class="meta muted" style="margin-top:12px">Regel-, NAT- und Zertifikatsdetails sowie Verlauf in der klassischen Ansicht.</div>
    </div>

    <!-- Sophos: Live-Log via Syslog -->

    <!-- UniFi: Firmware-Updates-Hinweis (read-only) -->
    <div v-if="dev.integration === 'unifi' && (uiSum.firmware_updates || []).length" class="card" style="margin-bottom:18px" :style="{ borderColor: 'var(--warn)' }">
      <div class="row"><span class="dot warn"></span><strong>Firmware-Updates verfügbar für {{ uiSum.firmware_updates.length }} Gerät(e)</strong>
        <span class="muted small">· {{ uiSum.firmware_updates.join(', ') }}</span></div>
      <div class="meta muted" style="margin-top:6px">Aktualisieren im UniFi-Controller – hier bewusst nur Anzeige.</div>
    </div>

    <!-- UniFi Network summary (read-only) -->
    <div v-if="dev.integration === 'unifi'" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:10px">
        <h3 style="margin:0;font-size:16px">UniFi Network</h3>
        <span class="muted small">{{ uiSum.version ? 'v' + uiSum.version : '' }}<template v-if="uiSum.site"> · Site {{ uiSum.site }}</template></span>
        <span class="badge right" :class="uiSum.api_ok ? 'ok' : 'crit'" :title="uiSum.api_error">API {{ uiSum.api_ok ? '✓' : '✕' }}</span>
      </div>
      <div v-if="uiSum.api_error" class="meta" style="margin-bottom:10px;color:var(--crit)">{{ uiSum.api_error }}</div>

      <div class="grid tiles" style="margin-bottom:6px">
        <div class="tile" :style="{ '--tint': (uiSum.devices_offline || []).length ? 'var(--crit)' : 'var(--ok)' }">
          <div class="tile-top"><div class="ico">⇄</div></div>
          <div class="value">{{ uiSum.devices_online ?? 0 }}/{{ uiSum.devices_total ?? 0 }}</div><div class="label">Geräte online</div>
          <div v-if="(uiSum.devices_offline || []).length" class="foot ellipsis">offline: {{ uiSum.devices_offline.join(', ') }}</div>
        </div>
        <div class="tile" :style="{ '--tint': 'var(--info)' }">
          <div class="tile-top"><div class="ico">◎</div></div>
          <div class="value">{{ uiSum.clients ?? 0 }}</div><div class="label">Clients</div>
          <div v-if="uiClientsByType" class="foot ellipsis">{{ uiClientsByType }}</div>
        </div>
        <div class="tile" :style="{ '--tint': 'var(--accent)' }">
          <div class="tile-top"><div class="ico">📶</div></div>
          <div class="value">{{ uiSum.aps ?? 0 }} / {{ uiSum.switches ?? 0 }}</div><div class="label">APs / Switches</div>
        </div>
        <div class="tile" :style="{ '--tint': (uiSum.firmware_updates || []).length ? 'var(--warn)' : 'var(--ok)' }">
          <div class="tile-top"><div class="ico">⟳</div></div>
          <div class="value" style="font-size:18px;margin-top:22px">{{ (uiSum.firmware_updates || []).length ? uiSum.firmware_updates.length + ' Update(s)' : 'aktuell' }}</div><div class="label">Firmware</div>
        </div>
      </div>

      <template v-if="uiDevices.length">
        <div class="section-title" style="margin:12px 2px 6px">Geräte ({{ uiDevices.length }})</div>
        <div class="list">
          <div v-for="d in uiDevices" :key="d.id || d.mac || d.name" class="list-row" style="padding:9px 2px" :style="{ opacity: d.online ? 1 : .55 }">
            <span class="dot" :class="d.online ? 'ok' : 'crit'"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ uiRole(d) }} {{ d.name }}</strong>
                <span v-if="d.firmware_updatable" class="badge warn" style="margin-left:6px">Update</span>
                <span v-if="d.ports_total" class="badge" style="margin-left:4px">{{ d.ports_up }}/{{ d.ports_total }} Ports</span></div>
              <div class="meta muted ellipsis">{{ d.model }}<template v-if="d.ip"> · {{ d.ip }}</template><template v-if="d.online && d.clients"> · {{ d.clients }} Clients</template></div>
            </div>
            <span class="small muted nowrap" style="text-align:right">
              <template v-if="d.online">↓ {{ uiBps(d.rx_bps) }} · ↑ {{ uiBps(d.tx_bps) }}<br><span style="opacity:.8">{{ duration(d.uptime) }}</span></template>
              <template v-else>{{ (d.state || 'offline').toLowerCase() }}</template>
            </span>
          </div>
        </div>
      </template>
      <div v-else-if="uiSum.api_ok" class="empty" style="padding:24px">Keine UniFi-Geräte gemeldet</div>

      <div class="meta muted" style="margin-top:12px">Client-Liste, Port-Details und Übernahme als Netzwerkgeräte in der klassischen Ansicht.</div>
    </div>

    <!-- USV: Stromausfall / Hinweise -->
    <div v-if="uSnap && (uSnap.on_battery || (uSnap.problems || []).length)" class="card" style="margin-bottom:18px"
      :style="{ borderColor: uSnap.on_battery ? 'var(--crit)' : 'var(--warn)' }">
      <div class="row">
        <span class="dot" :class="uSnap.on_battery ? 'crit' : 'warn'"></span>
        <strong>{{ uSnap.on_battery ? '⚡ Stromausfall – die USV versorgt aus der Batterie' : 'Hinweise zur USV' }}</strong>
        <span v-if="uSnap.on_battery && uSnap.on_battery_min != null" class="muted">· seit {{ uRuntime(uSnap.on_battery_min) }}</span>
      </div>
      <ul v-if="(uSnap.problems || []).length" style="margin:8px 0 0;padding-left:20px">
        <li v-for="p in uSnap.problems" :key="p" class="small">{{ p }}</li>
      </ul>
    </div>

    <!-- USV-Details (read-only) -->
    <div v-if="dev.integration === 'ups' && uSnap" class="card" style="margin-bottom:18px">
      <h3 style="margin:0 0 10px;font-size:16px">USV-Details</h3>
      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:18px">
        <div>
          <div class="section-title" style="margin:0 2px 4px">Batterie &amp; Ausgang</div>
          <div class="list">
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Batteriezustand</div>
              <span class="right row nowrap" style="gap:4px">
                <span class="badge" :class="uSnap.battery_low ? 'crit' : 'ok'">{{ uSnap.battery_state || '–' }}</span>
                <span v-if="uSnap.battery_replace" class="badge crit">Austausch nötig</span>
              </span></div>
            <div v-if="uSnap.battery_v != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Batteriespannung</div><span>{{ uFmt(uSnap.battery_v, 'V', 1) }}</span></div>
            <div v-if="uSnap.battery_temp != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Batterietemperatur</div><span>{{ uFmt(uSnap.battery_temp, '°C') }}</span></div>
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Selbsttest</div>
              <span class="right"><span v-if="uSnap.test_result" class="badge" :class="uSnap.test_failed ? 'crit' : ''">{{ uSnap.test_result }}</span><span v-else>–</span><span v-if="uSnap.test_date" class="muted small"> · {{ uSnap.test_date }}</span></span></div>
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Ausgang</div><span class="right ellipsis small">{{ uSnap.output_state }} · {{ uFmt(uSnap.output_v, 'V') }} · {{ uFmt(uSnap.output_freq, 'Hz', 1) }}<template v-if="uSnap.output_a != null"> · {{ uFmt(uSnap.output_a, 'A', 1) }}</template></span></div>
            <div v-if="uSnap.alarms != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Aktive Alarme</div><span>{{ uSnap.alarms }}</span></div>
            <div v-if="uSnap.input_events != null" class="list-row" style="padding:7px 2px"><div class="grow dim">Netzereignisse</div><span>{{ uSnap.input_events }}</span></div>
          </div>
        </div>
        <div>
          <div class="section-title" style="margin:0 2px 4px">Gerät</div>
          <div class="list">
            <div class="list-row" style="padding:7px 2px"><div class="grow dim">Hersteller / Modell</div><span class="right ellipsis small">{{ [uSnap.manufacturer, uSnap.model].filter(Boolean).join(' ') || '–' }}</span></div>
            <div v-if="uSnap.firmware" class="list-row" style="padding:7px 2px"><div class="grow dim">Firmware</div><span class="mono small">{{ uSnap.firmware }}<template v-if="uSnap.agent"> · Karte {{ uSnap.agent }}</template></span></div>
            <div v-if="uSnap.serial" class="list-row" style="padding:7px 2px"><div class="grow dim">Seriennummer</div><span class="mono small">{{ uSnap.serial }}</span></div>
            <div v-if="uSnap.rated_va" class="list-row" style="padding:7px 2px"><div class="grow dim">Nennleistung</div><span>{{ uFmt(uSnap.rated_va, 'VA') }}<template v-if="uSnap.rated_w"> / {{ uFmt(uSnap.rated_w, 'W') }}</template></span></div>
            <div v-if="uSnap.location" class="list-row" style="padding:7px 2px"><div class="grow dim">Standort</div><span class="right ellipsis small">{{ uSnap.location }}</span></div>
            <div v-if="uSnap.sys_descr" class="list-row" style="padding:7px 2px"><div class="grow dim">Netzwerkkarte</div><span class="right ellipsis small">{{ uSnap.sys_descr }}</span></div>
            <div v-if="uSnap.mib" class="list-row" style="padding:7px 2px"><div class="grow dim">MIB</div><span class="small">{{ uSnap.mib }}</span></div>
          </div>
        </div>
      </div>
      <div class="meta muted" style="margin-top:10px">Nur lesend über SNMP. Steuerung (z. B. Selbsttest auslösen) bleibt der klassischen Ansicht vorbehalten.</div>
    </div>

    <!-- KPI tiles (adaptive) -->
    <div class="grid tiles" style="margin-bottom:20px">
      <div v-if="dev.ports_total" class="tile" :style="{ '--tint': dev.watched_down || dev.ports_errors ? 'var(--warn)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">⛛</div></div>
        <div class="value">{{ dev.ports_up }}/{{ dev.ports_total }}</div><div class="label">Ports aktiv</div>
        <div v-if="dev.ports_errors" class="foot">{{ dev.ports_errors }} mit Fehlern</div>
      </div>
      <div v-if="dev.in_rate != null" class="tile" :style="{ '--tint': 'var(--info)' }">
        <div class="tile-top"><div class="ico">⇅</div></div>
        <div class="value" style="font-size:20px;margin-top:20px">↓ {{ rate(dev.in_rate) }}<br>↑ {{ rate(dev.out_rate) }}</div>
        <div class="label">Durchsatz</div>
      </div>
      <div v-if="dev.rtt != null" class="tile" :style="{ '--tint': dev.loss ? 'var(--warn)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">⟲</div></div>
        <div class="value">{{ Math.round(dev.rtt) }} ms</div><div class="label">Latenz</div>
        <div v-if="dev.loss" class="foot">{{ Math.round(dev.loss) }} % Verlust</div>
      </div>
      <div v-if="ups" class="tile" :style="{ '--tint': ups.on_battery ? 'var(--crit)' : 'var(--ok)' }">
        <div class="tile-top"><div class="ico">🔋</div></div>
        <div class="value">{{ ups.charge != null ? ups.charge + '%' : '–' }}</div><div class="label">USV-Ladung</div>
        <div class="foot">{{ ups.on_battery ? 'Batteriebetrieb' : 'Netzbetrieb' }}<template v-if="ups.runtime_min != null"> · {{ ups.runtime_min }} min</template></div>
      </div>
      <div v-if="dev.vlans" class="tile" :style="{ '--tint': 'var(--accent)' }">
        <div class="tile-top"><div class="ico">⧉</div></div>
        <div class="value">{{ dev.vlans }}</div><div class="label">VLANs</div>
      </div>
    </div>

    <!-- charts -->
    <div v-if="metrics.length" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:12px">
        <h3 style="margin:0;font-size:16px">Verlauf</h3>
        <div class="pill-picker right">
          <button v-for="h in [[1,'1 h'],[6,'6 h'],[24,'24 h'],[168,'7 Tage']]" :key="h[0]" :class="{ active: hours === h[0] }" @click="setRange(h[0])">{{ h[1] }}</button>
        </div>
      </div>
      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr))">
        <div v-if="hasThroughput">
          <div class="muted small" style="margin-bottom:4px">Durchsatz</div>
          <MetricChart :data="metrics" :format="v => rate(v)" :series="[{ key: 'in_rate', label: 'Ein', color: '#60a5fa' }, { key: 'out_rate', label: 'Aus', color: '#a78bfa' }]" />
        </div>
        <div v-if="hasRtt">
          <div class="muted small" style="margin-bottom:4px">Latenz (ms)</div>
          <MetricChart :data="metrics" :format="v => Math.round(v) + ' ms'" :series="[{ key: 'rtt', label: 'RTT', color: '#34d399' }, { key: 'loss', label: 'Verlust %', color: '#f87171' }]" />
        </div>
        <div v-if="hasCpu">
          <div class="muted small" style="margin-bottom:4px">Auslastung (%)</div>
          <MetricChart :data="metrics" :max="100" :format="v => Math.round(v) + '%'" :series="[{ key: 'cpu', label: 'CPU', color: '#60a5fa' }, { key: 'mem', label: 'RAM', color: '#34d399' }]" />
        </div>
        <div v-if="hasUps">
          <div class="muted small" style="margin-bottom:4px">USV</div>
          <MetricChart :data="metrics" :max="100" :format="v => Math.round(v) + '%'" :series="[{ key: 'ups_charge', label: 'Ladung %', color: '#34d399' }, { key: 'ups_load', label: 'Last %', color: '#fbbf24' }]" />
        </div>
      </div>
    </div>

    <!-- Synology NAS (SNMP) -->
    <div v-if="syno" class="card" style="margin-bottom:18px">
      <div class="row wrap" style="margin-bottom:12px;align-items:center;gap:10px">
        <h3 style="margin:0;font-size:16px">Synology</h3>
        <span class="badge" :class="syno.ok ? 'ok' : 'crit'">{{ syno.ok ? 'OK' : 'Achtung' }}</span>
        <span v-if="syno.upgrade_available" class="badge warn">DSM-Update verfügbar</span>
        <div class="grow"></div>
        <span v-if="syno.model" class="muted small">{{ syno.model }}<template v-if="syno.version"> · DSM {{ syno.version }}</template></span>
      </div>

      <div v-if="syno.problems && syno.problems.length" class="meta" style="color:var(--crit);margin-bottom:10px">
        ⚠ {{ syno.problems.join(' · ') }}
      </div>

      <div class="grid tiles" style="margin-bottom:6px">
        <div class="tile" :style="{ '--tint': dsDot(syno.status) === 'crit' ? 'var(--crit)' : 'var(--ok)' }">
          <div class="value">{{ syno.status_label }}</div><div class="label">Systemstatus</div></div>
        <div v-if="syno.temperature != null" class="tile" :style="{ '--tint': syno.temperature >= 60 ? 'var(--warn)' : 'var(--ok)' }">
          <div class="value">{{ syno.temperature }} °C</div><div class="label">Temperatur</div></div>
        <div v-if="syno.disks_total" class="tile" :style="{ '--tint': syno.disks_ok === syno.disks_total ? 'var(--ok)' : 'var(--crit)' }">
          <div class="value">{{ syno.disks_ok }}/{{ syno.disks_total }}</div><div class="label">Festplatten OK</div></div>
        <div v-if="syno.raids_total" class="tile" :style="{ '--tint': syno.raids_ok === syno.raids_total ? 'var(--ok)' : 'var(--crit)' }">
          <div class="value">{{ syno.raids_ok }}/{{ syno.raids_total }}</div><div class="label">Volumes OK</div></div>
        <div v-if="syno.system_fan_label || syno.cpu_fan_label" class="tile" :style="{ '--tint': (syno.system_fan === 2 || syno.cpu_fan === 2) ? 'var(--crit)' : 'var(--ok)' }">
          <div class="value" style="font-size:16px">{{ syno.system_fan_label || '–' }} / {{ syno.cpu_fan_label || '–' }}</div><div class="label">Lüfter Sys/CPU</div></div>
      </div>

      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:18px;margin-top:8px">
        <div v-if="syno.disks && syno.disks.length">
          <div class="section-title" style="margin:0 2px 6px">Festplatten</div>
          <div class="list">
            <div v-for="d in syno.disks" :key="d.id" class="list-row" style="padding:8px 2px">
              <span class="dot" :class="dsDot(d.status)"></span>
              <div class="grow" style="min-width:0">
                <div class="ellipsis"><strong>{{ d.id }}</strong> <span class="muted small">{{ d.type }}</span></div>
                <div class="meta muted ellipsis">{{ d.model }}</div>
              </div>
              <span class="small nowrap" style="text-align:right">
                <template v-if="d.temp != null">{{ d.temp }} °C</template>
                <div class="meta" :style="{ color: dsDot(d.status) === 'crit' ? 'var(--crit)' : 'var(--muted)' }">{{ d.status_label }}</div>
              </span>
            </div>
          </div>
        </div>
        <div v-if="syno.raids && syno.raids.length">
          <div class="section-title" style="margin:0 2px 6px">Volumes / RAID</div>
          <div class="list">
            <div v-for="(r, i) in syno.raids" :key="i" class="list-row" style="padding:8px 2px">
              <span class="dot" :class="r.status === 1 ? 'ok' : [11,12].includes(r.status) ? 'crit' : 'warn'"></span>
              <div class="grow ellipsis"><strong>{{ r.name }}</strong></div>
              <span class="small nowrap" :style="{ color: [11,12].includes(r.status) ? 'var(--crit)' : 'var(--muted)' }">{{ r.status_label }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- front panel (ports as on the device) -->
    <div v-if="ports.length" class="card" style="margin-bottom:18px">
      <div class="row wrap" style="margin-bottom:12px;align-items:center;gap:10px">
        <h3 style="margin:0;font-size:16px">Ports ({{ dev.ports_up }}/{{ ports.length }})</h3>
        <div class="grow"></div>
        <div class="row wrap small muted" style="gap:6px;align-items:center">
          <span class="legend up10g"></span>10G <span class="legend up1g"></span>1G <span class="legend up100"></span>≤100M
          <span class="legend down"></span>kein Link <span class="legend admin-down"></span>aus <span class="legend err"></span>Fehler
          <span>★ überwacht</span>
        </div>
      </div>
      <div v-for="pn in panels" :key="pn.unit ?? 'x'" class="panel-wrap">
        <div v-if="pn.unit" class="small muted" style="margin:6px 0 3px">Stack-Einheit {{ pn.unit }}</div>
        <div class="panel">
          <div v-for="(row, ri) in pn.rows" :key="ri" class="panel-row">
            <button v-for="p in row" :key="p.index" class="port" :class="[portClass(p), { sel: selected === p.index }]"
              :title="portTitle(p)" @click="selected = selected === p.index ? null : p.index">
              <span class="no">{{ portNo(p) }}</span>
              <span v-if="watched.has(p.index)" class="star">★</span>
              <span v-if="p.poe === 'liefert'" class="poe">⚡</span>
            </button>
          </div>
        </div>
      </div>
      <div v-if="lags.length || lagsIdle" class="row wrap small" style="margin-top:10px;gap:6px;align-items:center">
        <span class="muted">LAG/Trunks:</span>
        <span v-for="p in lags" :key="p.index" class="badge ok">{{ p.name }} {{ speed(p.speed) }}</span>
        <span v-if="lagsIdle" class="muted">+ {{ lagsIdle }} unbenutzt</span>
      </div>
      <div v-if="snap.absent_units?.length" class="meta muted" style="margin-top:8px">Nicht vorhandene Stack-Einheit(en) {{ snap.absent_units.join(', ') }} ausgeblendet.</div>

      <!-- selected port detail -->
      <div v-if="selPort" class="card" style="margin-top:12px;background:var(--surface-2)">
        <div class="row" style="align-items:center;gap:8px">
          <strong class="grow ellipsis">{{ selPort.name }} <span class="muted small">{{ selPort.alias }}</span></strong>
          <button v-if="can('operator')" class="btn sm ghost" @click="toggleWatch(selPort)">{{ watched.has(selPort.index) ? '★ Überwachung aus' : '☆ Link überwachen' }}</button>
          <button class="icon-btn sm" @click="selected = null">✕</button>
        </div>
        <div class="list" style="margin-top:6px">
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Status</div>
            <span><span class="badge" :class="selPort.oper === 'up' ? 'ok' : selPort.admin === 'down' ? '' : 'crit'">{{ selPort.oper }}</span> admin {{ selPort.admin }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Angeschlossen</div>
            <span>
              <PortTarget :t="links.ports[selPort.name]?.target" :label="links.ports[selPort.name]?.label" />
              <span v-if="!links.ports[selPort.name]" class="muted">–</span>
              <button v-if="can('operator')" class="btn sm ghost" style="margin-left:6px" @click="openLink(selPort)">{{ links.ports[selPort.name] ? '✎' : '＋ zuordnen' }}</button>
            </span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Speed/Duplex</div><span>{{ speed(selPort.speed) }} {{ selPort.duplex || '' }}</span></div>
          <div v-if="selPort.oper === 'up'" class="list-row" style="padding:6px 2px"><div class="grow dim">Traffic</div><span class="mono small">↓ {{ rate(selPort.in_rate) }} · ↑ {{ rate(selPort.out_rate) }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Seit</div><span>{{ sinceChange(selPort) }}</span></div>
          <div v-if="selPort.pvid != null || selPort.tagged?.length" class="list-row" style="padding:6px 2px"><div class="grow dim">VLAN</div>
            <span class="small">PVID {{ selPort.pvid ?? '–' }}<template v-if="selPort.tagged?.length"> · Tagged {{ selPort.tagged.join(', ') }}</template></span></div>
          <div v-if="selPort.poe" class="list-row" style="padding:6px 2px"><div class="grow dim">PoE</div><span>{{ selPort.poe }}</span></div>
          <div v-if="selPort.err_delta || selPort.in_errors || selPort.out_errors" class="list-row" style="padding:6px 2px"><div class="grow dim">Fehler</div>
            <span class="small">in {{ selPort.in_errors ?? 0 }} · out {{ selPort.out_errors ?? 0 }}<template v-if="selPort.err_delta"> · neu {{ selPort.err_delta }}</template></span></div>
          <div v-if="selPort.lldp" class="list-row" style="padding:6px 2px"><div class="grow dim">Nachbar (LLDP)</div>
            <span class="small ellipsis">{{ selPort.lldp.sys_name || selPort.lldp.chassis }} · {{ selPort.lldp.port_id }}</span></div>
          <div v-if="selPort.mac || selPort.macs" class="list-row" style="padding:6px 2px"><div class="grow dim">MAC</div>
            <span class="mono small">{{ selPort.mac || (selPort.macs + ' MAC(s)') }}</span></div>
        </div>
      </div>
    </div>

    <!-- where this device is plugged in (uplinks / patch panel) -->
    <ConnectedTo :device-id="dev.id" :customer-id="dev.customer_id" />

    <!-- ports table (switches) -->
    <div v-if="ports.length" class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:12px">
        <h3 style="margin:0;font-size:16px">Portliste ({{ dev.ports_up }}/{{ ports.length }})</h3>
        <div class="search right" style="max-width:240px"><input v-model="portQ" placeholder="Port suchen …" /></div>
      </div>
      <div class="list" style="max-height:480px;overflow:auto">
        <div v-for="p in shownPorts" :key="p.index" class="list-row portrow" style="padding:9px 2px">
          <span class="dot" :class="p.oper === 'up' ? 'ok' : p.admin === 'down' ? '' : 'crit'"></span>
          <div class="grow" style="min-width:0">
            <div class="name-line">
              <strong class="pname">{{ p.name }}</strong>
              <span v-if="watched.has(p.index)" class="badge info">überwacht</span>
              <span v-if="p.poe" class="badge">PoE</span>
            </div>
            <div v-if="p.alias || p.descr" class="meta muted ellipsis">{{ p.alias || p.descr }}</div>
            <div v-if="links.ports[p.name]" class="meta ellipsis">⇢ <PortTarget :t="links.ports[p.name].target" :label="links.ports[p.name].label" /></div>
          </div>
          <div class="pacts">
            <div class="small muted nowrap" style="text-align:right">
              <template v-if="p.oper === 'up'">↓ {{ rate(p.in_rate) }} · ↑ {{ rate(p.out_rate) }}</template>
              <template v-else>{{ p.admin === 'down' ? 'deaktiviert' : 'down' }}</template>
            </div>
            <span class="badge nowrap" :class="p.err_delta ? 'warn' : ''" style="min-width:56px;justify-content:center">
              {{ p.err_delta ? p.err_delta + ' Err' : (p.speed ? speed(p.speed) : '–') }}
            </span>
            <button v-if="can('operator')" class="icon-btn sm" :title="links.ports[p.name] ? 'Zuordnung ändern' : 'Angeschlossenes Gerät zuordnen'" @click="openLink(p)">{{ links.ports[p.name] ? '✎' : '＋' }}</button>
          </div>
        </div>
      </div>
    </div>

    <!-- system info -->
    <div class="card">
      <h3 style="margin:0 0 8px;font-size:16px">Gerät</h3>
      <div class="list">
        <div v-if="dev.model" class="list-row" style="padding:7px 2px"><div class="grow dim">Modell</div><span class="right ellipsis small">{{ dev.model }}</span></div>
        <div v-if="dev.sys_name" class="list-row" style="padding:7px 2px"><div class="grow dim">Systemname</div><span class="small">{{ dev.sys_name }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Abfrage</div><span class="badge">{{ dev.method }}</span></div>
        <div v-if="dev.version" class="list-row" style="padding:7px 2px"><div class="grow dim">Firmware</div><span class="mono small">{{ dev.version }}</span></div>
        <div v-if="dev.mac_total || snap.mac_total" class="list-row" style="padding:7px 2px"><div class="grow dim">MAC-Adressen</div><span>{{ snap.mac_total || dev.mac_total }}</span></div>
        <div v-if="dev.last_poll" class="list-row" style="padding:7px 2px"><div class="grow dim">Letzte Abfrage</div><span>{{ ago(dev.last_poll) }}</span></div>
      </div>
      <div v-if="can('admin')" class="row" style="margin-top:12px">
        <button class="btn sm ghost" style="color:var(--crit)" @click="removeDevice">Gerät löschen</button>
      </div>
    </div>
  </template>
</template>

<style scoped>
.panel-wrap { margin-top: 6px; }
.panel { display: inline-flex; flex-direction: column; gap: 6px; padding: 10px; background: var(--surface-2);
  border: 1px solid var(--border); border-radius: var(--radius); max-width: 100%; overflow-x: auto; }
.panel-row { display: flex; gap: 5px; }
.port { position: relative; width: 34px; height: 30px; padding: 0; display: inline-flex; align-items: center;
  justify-content: center; border-radius: 4px; font-size: 11px; cursor: pointer;
  font-family: ui-monospace, Menlo, Consolas, monospace; border: 2px solid transparent; }
.port .star { position: absolute; top: -7px; right: -5px; font-size: 11px; color: var(--warn); }
.port .poe { position: absolute; bottom: -6px; right: -4px; font-size: 10px; }
.port.sel { border-color: var(--text); }
.up10g, .legend.up10g { background: #0ea5e9; color: #fff; }
.up1g, .legend.up1g { background: #22c55e; color: #fff; }
.up100, .legend.up100 { background: #eab308; color: #111; }
.down, .legend.down { background: var(--surface-hover); color: var(--muted); }
.admin-down, .legend.admin-down { background: repeating-linear-gradient(45deg, var(--surface-hover), var(--surface-hover) 4px, var(--surface) 4px, var(--surface) 8px); color: var(--muted); }
.err, .legend.err { background: #ef4444; color: #fff; }
.legend { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-left: 6px; vertical-align: middle; }
.dim { color: var(--text-dim); }

/* Portname als saubere Titelzeile: kürzt bei Bedarf statt zeichenweise umzubrechen, Badges daneben */
.name-line { display: flex; align-items: center; gap: 6px; min-width: 0; }
.pname { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.name-line .badge { flex: none; }
.pacts { display: flex; align-items: center; gap: 8px; }
/* Handy: Portname bekommt die volle Breite, Durchsatz/Speed/Button in eine eigene Zeile */
@media (max-width: 680px) {
  .portrow { flex-wrap: wrap; align-items: flex-start; }
  .portrow .grow { flex: 1 1 auto; }
  .pacts { flex: 1 1 100%; margin-top: 6px; justify-content: flex-start; }
  .pacts .small { text-align: left !important; }
}
</style>
