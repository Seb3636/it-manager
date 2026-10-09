<script setup>
import Tag from './Tag.vue'
import RefreshButton from './RefreshButton.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, byIp, duration, ms } from '../utils'
import Bar from './Bar.vue'
import AddPingDevice from './AddPingDevice.vue'

const props = defineProps({ dev: Object, embedded: Boolean }) // embedded: tab inside a host
const emit = defineEmits(['changed', 'edit', 'remove'])

const ui = computed(() => props.dev.snapshot?.unifi || {})
const api = computed(() => ui.value.api || {})
const sum = computed(() => props.dev.unifi || {})
const urlNote = computed(() => props.dev.snapshot?.unifi?.api?.url_note)
// UniFi devices as network devices (port mapping, own entry in the network list; data stays from the controller)
const linked = ref({})
async function loadLinked() {
  const ctrl = (await get('/network/unifi-devices', { silent: true }).catch(() => [])).find(c => c.id === props.dev.id)
  linked.value = Object.fromEntries((ctrl?.devices || []).filter(d => d.linked).map(d => [d.mac, d.linked]))
}
onMounted(loadLinked)
const unlinked = computed(() => (api.value.devices || []).filter(d => d.mac && !linked.value[(d.mac || '').toLowerCase()]))
async function importDevices(list) {
  const r = await post('/network/unifi-import', { ctrl_id: props.dev.id, macs: list.map(d => d.mac) })
  toast(`${r.created} Gerät(e) als Netzwerkgerät übernommen`, 'success')
  loadLinked()
}
const tab = ref('devices')
const filter = ref('')
const clientFilter = ref('')
const selected = ref(null)
const events = ref([])
const busy = ref('')

async function loadEvents() { events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`) }
onMounted(loadEvents)
const off = on('alert', loadEvents)
onBeforeUnmount(off)
async function refresh() {
  busy.value = 'poll'
  try { await post(`/network/devices/${props.dev.id}/poll`); emit('changed'); await loadEvents() } finally { busy.value = '' }
}

const devById = computed(() => Object.fromEntries((api.value.devices || []).map(d => [d.id, d])))
const devices = computed(() => (api.value.devices || []).filter(d => !filter.value ||
  `${d.name} ${d.model} ${d.ip} ${d.mac}`.toLowerCase().includes(filter.value.toLowerCase())).sort(byIp('ip')))
const clients = computed(() => (api.value.clients || []).filter(c => !clientFilter.value ||
  `${c.name} ${c.ip} ${c.mac} ${devById.value[c.uplink]?.name || ''}`.toLowerCase().includes(clientFilter.value.toLowerCase())).sort(byIp('ip')))
const sel = computed(() => devById.value[selected.value])
function role(d) {
  const f = d.features || []
  if (f.includes('gateway')) return ['Gateway', '⛨']
  if (f.includes('accessPoint')) return ['Access Point', '📶']
  if (f.includes('switching')) return ['Switch', '⇄']
  return ['Gerät', '●']
}
function bps(v) {
  if (v == null) return '–'
  const u = ['bit/s', 'kbit/s', 'Mbit/s', 'Gbit/s']; let i = 0
  while (v >= 1000 && i < u.length - 1) { v /= 1000; i++ }
  return `${v.toFixed(i ? 1 : 0)} ${u[i]}`
}
const typeLabel = { WIRELESS: 'WLAN', WIRED: 'LAN', VPN: 'VPN', TELEPORT: 'Teleport' }
</script>

<template>
  <!-- HERO -->
  <div v-if="urlNote" class="card mb" style="border-color:var(--warn)">⚠ {{ urlNote }}
    <button v-if="can('admin')" class="sm" style="margin-left:8px" @click="emit('edit')">URL ändern</button></div>
  <div v-if="embedded" class="row mb">
    <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">UniFi-API {{ sum.api_ok ? '✓' : '✕' }}</span>
    <span class="muted small">Network {{ sum.version || '' }} · Site {{ sum.site || '?' }} · {{ dev.integration_config?.url }} · aktualisiert {{ ago(dev.last_seen) }}</span>
    <div class="spacer"></div>
    <RefreshButton :action="refresh" label="Aktualisieren" />
    <button v-if="can('admin')" @click="emit('edit')">✎ API-Zugang</button>
  </div>
  <div v-else class="card hero mb">
    <div class="hero-main">
      <div class="hero-icon" :class="sum.api_ok ? 'online' : 'offline'">📶</div>
      <div style="min-width:0">
        <div class="row" style="gap:10px">
          <h1 style="margin:0">{{ dev.name }}</h1>
          <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'">{{ sum.api_ok ? 'verbunden' : 'API-Fehler' }}</span>
          <Tag v-for="t in dev.tags" :key="t" :name="t" />
        </div>
        <div class="muted small" style="margin-top:4px">
          <strong>UniFi Network {{ sum.version || '' }}</strong> · Site <strong>{{ sum.site || '–' }}</strong>
          · <span class="mono">{{ dev.integration_config?.url || dev.address }}</span>
          <template v-if="(api.sites || []).length > 1"> · {{ api.sites.length }} Sites auf der Konsole</template>
        </div>
        <div class="row small" style="margin-top:6px">
          <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">API {{ sum.api_ok ? '✓' : '✕' }}</span>
          <span class="badge" :class="dev.status === 'online' ? 'ok' : 'crit'">Konsole {{ dev.method === 'ping' ? `Ping ${ms(dev.rtt)}` : 'SNMP' }}</span>
          <span class="muted">aktualisiert {{ ago(dev.last_seen) }}</span>
        </div>
      </div>
    </div>
    <div class="row">
      <RefreshButton :action="refresh" label="Aktualisieren" />
      <button v-if="can('admin')" class="primary" @click="emit('edit')">✎ Bearbeiten</button>
    </div>
  </div>

  <div v-if="sum.api_error" class="card mb" style="border-color:var(--crit)"><strong>UniFi-API:</strong> {{ sum.api_error }}</div>
  <div v-if="sum.firmware_updates?.length" class="card mb banner">
    <div style="font-size:26px">⬆</div>
    <div style="flex:1"><strong>Firmware-Updates verfügbar für {{ sum.firmware_updates.length }} Gerät(e):</strong> {{ sum.firmware_updates.join(', ') }}
      <div class="small muted">Aktualisieren in UniFi Network unter <em>UniFi Devices</em> (einzeln oder per Zeitplan).</div></div>
  </div>

  <div class="grid g4 mb">
    <div class="card stat"><div class="label">Geräte online</div>
      <div class="value" :style="{ color: sum.devices_offline?.length ? 'var(--crit)' : 'var(--ok)' }">{{ sum.devices_online ?? '–' }}<span class="muted" style="font-size:16px"> / {{ sum.devices_total ?? '–' }}</span></div>
      <div class="sub" :style="{ color: sum.devices_offline?.length ? 'var(--crit)' : '' }">{{ sum.devices_offline?.length ? `offline: ${sum.devices_offline.join(', ')}` : 'alle erreichbar' }}</div></div>
    <div class="card stat"><div class="label">Clients</div>
      <div class="value">{{ sum.clients ?? '–' }}</div>
      <div class="sub">{{ Object.entries(sum.clients_by_type || {}).map(([k, v]) => `${v} ${typeLabel[k] || k}`).join(' · ') }}</div></div>
    <div class="card stat"><div class="label">Access Points / Switches</div>
      <div class="value">{{ sum.aps ?? 0 }} <span class="muted" style="font-size:16px">/ {{ sum.switches ?? 0 }}</span></div>
      <div class="sub">nach Funktion</div></div>
    <div class="card stat"><div class="label">Firmware</div>
      <div class="value" style="font-size:20px" :style="{ color: sum.firmware_updates?.length ? 'var(--warn)' : 'var(--ok)' }">{{ sum.firmware_updates?.length ? `${sum.firmware_updates.length} Update(s)` : 'aktuell' }}</div>
      <div class="sub">laut Controller</div></div>
  </div>

  <div v-if="events.length" class="card mb" style="border-color: color-mix(in srgb, var(--crit) 50%, transparent)">
    <h2>Offene Alarme ({{ events.length }})</h2>
    <div v-for="e in events" :key="e.id" class="row" style="padding:3px 0"><span class="badge" :class="e.severity">{{ e.severity }}</span> {{ e.message }} <span class="muted small">{{ ago(e.started) }}</span></div>
  </div>

  <div class="card mb">
    <div class="tabs" style="margin-bottom:10px">
      <button :class="{ active: tab === 'devices' }" @click="tab = 'devices'">Geräte ({{ (api.devices || []).length }})</button>
      <button :class="{ active: tab === 'clients' }" @click="tab = 'clients'">Clients ({{ api.clients_total ?? 0 }})</button>
    </div>

    <template v-if="tab === 'devices'">
      <div class="row mb"><input v-model="filter" placeholder="Filter: Name, Modell, IP, MAC" style="max-width:280px" />
        <div class="spacer"></div>
        <button v-if="can('admin') && unlinked.length" class="sm" title="Als Netzwerkgeräte anlegen: Port-Zuordnung, eigene Einträge in der Liste, Alarme – Daten kommen weiter vom Controller"
          @click="importDevices(unlinked)">Alle als Netzwerkgeräte übernehmen ({{ unlinked.length }})</button></div>
      <div class="table-wrap"><table>
        <thead><tr><th></th><th>Gerät</th><th>Modell</th><th>IP</th><th>Firmware</th><th style="width:100px">CPU</th><th style="width:100px">RAM</th><th>Uplink ↓/↑</th><th>Clients</th><th>Uptime</th><th>Netzwerkgerät</th></tr></thead>
        <tr v-for="d in devices" :key="d.id" class="click" :style="{ opacity: d.online ? 1 : .7 }" @click="selected = selected === d.id ? null : d.id">
          <td><span class="dot" :class="d.online ? 'ok' : 'crit'"></span></td>
          <td><strong>{{ role(d)[1] }} {{ d.name }}</strong><div class="muted small">{{ role(d)[0] }}{{ d.ports_total ? ` · ${d.ports_up}/${d.ports_total} Ports` : '' }}</div></td>
          <td class="small">{{ d.model }}</td>
          <td class="mono small">{{ d.ip }}</td>
          <td class="small nowrap">{{ d.firmware || '–' }} <span v-if="d.firmware_updatable" class="badge warn">Update</span></td>
          <td><Bar v-if="d.cpu != null" :value="d.cpu" /><span v-else class="muted">–</span></td>
          <td><Bar v-if="d.mem != null" :value="d.mem" /><span v-else class="muted">–</span></td>
          <td class="mono small nowrap">{{ d.online ? `${bps(d.rx_bps)} / ${bps(d.tx_bps)}` : '–' }}</td>
          <td>{{ d.clients || '–' }}</td>
          <td class="small nowrap">{{ d.online ? duration(d.uptime) : d.state?.toLowerCase() }}</td>
          <td class="nowrap" @click.stop>
            <router-link v-if="linked[(d.mac || '').toLowerCase()]" :to="`/network/${linked[(d.mac || '').toLowerCase()].id}`" class="small">→ {{ linked[(d.mac || '').toLowerCase()].name }}</router-link>
            <button v-else-if="can('admin') && d.mac" class="sm" @click="importDevices([d])">Übernehmen</button></td>
        </tr>
      </table></div>
      <div v-if="sel" class="card mt" style="background:var(--bg)">
        <div class="row between"><h3 style="margin:0">{{ sel.name }} <span class="muted">{{ sel.model }}</span></h3><button class="ghost sm" @click="selected = null">✕</button></div>
        <div class="small muted mb">MAC {{ sel.mac }} · {{ sel.uplink_device ? `Uplink über ${devById[sel.uplink_device]?.name || sel.uplink_device}` : 'kein Uplink-Gerät (Gateway)' }}</div>
        <div v-if="sel.ports.length" class="ports">
          <span v-for="p in sel.ports" :key="p.idx" class="port" :class="(p.state || '').toUpperCase() === 'UP' ? 'up' : 'down'"
            :title="`Port ${p.idx}: ${p.state} ${p.speed ? p.speed + ' Mbit/s' : ''}${p.poe === 'UP' ? ' · PoE' : ''}`">{{ p.idx }}<i v-if="p.poe === 'UP'">⚡</i></span>
        </div>
        <table v-if="sel.radios.length" class="small"><tr v-for="r in sel.radios" :key="r.band"><td>{{ r.band }} GHz</td><td>{{ r.standard }}</td><td>Kanal {{ r.channel }}</td><td>{{ r.width }} MHz</td></tr></table>
      </div>
    </template>

    <template v-if="tab === 'clients'">
      <input v-model="clientFilter" class="mb" placeholder="Filter: Name, IP, MAC, Gerät" style="max-width:280px" />
      <div class="table-wrap"><table>
        <thead><tr><th>Client</th><th>Typ</th><th>IP</th><th>MAC</th><th>verbunden über</th><th>seit</th><th>Ping-Gerät</th></tr></thead>
        <tr v-for="(c, i) in clients.slice(0, 500)" :key="i">
          <td><strong>{{ c.name }}</strong></td><td><span class="badge">{{ typeLabel[c.type] || c.type }}</span></td>
          <td class="mono small">{{ c.ip || '–' }}</td><td class="mono small">{{ c.mac }}</td>
          <td class="small">{{ devById[c.uplink]?.name || '–' }}</td><td class="small muted">{{ c.since ? ago(c.since) : '–' }}</td>
          <td><AddPingDevice :name="c.name" :ip="c.ip" :probe-host-id="dev.probe_host_id" :customer-id="dev.customer_id" :source="`UniFi ${dev.name}`" /></td>
        </tr>
      </table></div>
    </template>
  </div>

  <div v-if="can('admin') && !embedded" class="row"><button class="danger" @click="emit('remove')">Verbindung entfernen</button></div>
</template>

<style scoped>
.hero { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(120deg, color-mix(in srgb, var(--accent) 14%, var(--bg2)), var(--bg2) 60%); }
.hero-main { display: flex; gap: 16px; align-items: center; min-width: 0; }
.hero-icon { width: 56px; height: 56px; border-radius: 14px; display: grid; place-items: center; font-size: 28px; color: #fff; background: var(--muted); flex-shrink: 0; }
.hero-icon.online { background: var(--accent); }
.hero-icon.offline { background: var(--crit); }
.banner { display: flex; align-items: center; gap: 14px; border-color: color-mix(in srgb, var(--warn) 60%, transparent);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg2)); }
.ports { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 10px; }
.port { position: relative; width: 30px; height: 26px; border-radius: 4px; display: grid; place-items: center; font-size: 11px; font-family: var(--mono); }
.port.up { background: #22c55e; color: #fff; }
.port.down { background: var(--bg3); color: var(--muted); }
.port i { position: absolute; bottom: -6px; right: -4px; font-style: normal; font-size: 10px; }
</style>
