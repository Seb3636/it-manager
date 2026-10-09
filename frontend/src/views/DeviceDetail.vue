<script setup>
import CustomerBadge from '../components/CustomerBadge.vue'
import LinkedDocs from '../components/LinkedDocs.vue'
import Tag from '../components/Tag.vue'
import RefreshButton from '../components/RefreshButton.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import DeviceForm from '../components/DeviceForm.vue'
import ProxmoxView from '../components/ProxmoxView.vue'
import SophosView from '../components/SophosView.vue'
import UnifiView from '../components/UnifiView.vue'
import FritzView from '../components/FritzView.vue'
import UpsView from '../components/UpsView.vue'
import MetricChart from '../components/MetricChart.vue'
import ConnectedTo from '../components/ConnectedTo.vue'
import PortLinkEditor from '../components/PortLinkEditor.vue'
import PortTarget from '../components/PortTarget.vue'
import { can, store, toast } from '../store'
import { ago, DEVICE_ICONS, duration, ms, rate, speed } from '../utils'

const props = defineProps({ id: String })
const route = useRoute()
const router = useRouter()
const dev = ref(null)
const tab = ref(route.query.tab || 'ports')
const filter = ref('')
const onlyUp = ref(false)
const showVirtual = ref(false)
const selected = ref(null)
const editing = ref(false)
const busy = ref('')
const vlanView = ref('list')
const macFilter = ref('')

const hours = ref(6)
const history = ref([])
const portHistory = ref([])
async function loadHistory() {
  history.value = await get(`/network/devices/${props.id}/metrics?hours=${hours.value}`)
  portHistory.value = selected.value != null && dev.value?.watched_ports.includes(selected.value)
    ? await get(`/network/devices/${props.id}/metrics?hours=${hours.value}&port=${selected.value}`) : []
}
async function load() {
  dev.value = await get(`/network/devices/${props.id}`)
  if (dev.value.host_id) return router.replace(`/hosts/${dev.value.host_id}?tab=${dev.value.integration === 'unifi' ? 'unifi' + dev.value.id : dev.value.integration || 'overview'}`)
  if (route.query.port) {
    // ?port= is an interface name (port links) or an ifIndex (MAC search)
    const q = String(route.query.port)
    const p = (dev.value.snapshot?.ports || []).find(x => x.name === q)
    selected.value = p ? p.index : +q
  }
  loadHistory()
}
onMounted(load)

// cabling: what is plugged into which port (both directions)
const links = ref({ ports: {}, connected_to: [] })
async function loadLinks() { links.value = await get(`/network/devices/${props.id}/links`) }
onMounted(loadLinks)
const editLink = ref(null) // { port, current, lldp }
function openLink(p) { editLink.value = { port: p.name, current: links.value.ports[p.name], lldp: p.lldp } }
function linkSaved(r) { links.value = r; editLink.value = null }
watch(hours, loadHistory)
watch(selected, loadHistory)
const isPing = computed(() => dev.value?.method === 'ping')
const isUnifi = computed(() => dev.value?.method === 'unifi')
const ud = computed(() => snap.value.unifi_dev || null)
const pingInfo = computed(() => snap.value.ping || {})
watch(tab, t => router.replace({ query: { tab: t } }))
watch(() => store.netdevs[props.id]?.last_seen, (n, o) => { if (o && n !== o) load() })

const snap = computed(() => dev.value?.snapshot || {})
const sys = computed(() => snap.value.system || {})
const allPorts = computed(() => snap.value.ports || [])
const portsById = computed(() => Object.fromEntries(allPorts.value.map(p => [p.index, p])))
const watched = computed(() => new Set(dev.value?.watched_ports || []))

// physical ethernet ports for the front panel (LAGs separately)
const physical = computed(() => allPorts.value.filter(p => p.physical))
const lags = computed(() => allPorts.value.filter(p => p.lag && p.oper === 'up'))
const lagsIdle = computed(() => allPorts.value.filter(p => p.lag && p.oper !== 'up').length)
// one panel per stack unit, ports in two rows (odd top, even bottom) like on the front plate
const panels = computed(() => {
  const groups = {}
  physical.value.forEach(p => (groups[p.unit ?? 0] ||= []).push(p))
  return Object.entries(groups).map(([unit, list]) => ({
    unit: Object.keys(groups).length > 1 ? unit : null,
    rows: list.length <= 12 ? [list] : [list.filter((_, i) => i % 2 === 0), list.filter((_, i) => i % 2 === 1)],
  }))
})
function portNo(p) {
  const m = (p.name || '').match(/(\d+)\s*$/)
  return m ? m[1] : p.index
}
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
    p.macs ? `${p.macs} MAC(s)` : '', links.value.ports[p.name] ? `Angeschlossen: ${links.value.ports[p.name].target.name}` : ''].filter(Boolean).join('\n')
}

const tablePorts = computed(() => allPorts.value
  .filter(p => showVirtual.value || p.physical)
  .filter(p => !onlyUp.value || p.oper === 'up')
  .filter(p => !filter.value || JSON.stringify([p.name, p.alias, p.descr, p.pvid, p.tagged, p.lldp?.sys_name, p.mac_list])
    .toLowerCase().includes(filter.value.toLowerCase())))
const sel = computed(() => selected.value != null ? portsById.value[selected.value] : null)

function pname(i) { return portsById.value[i]?.name || i }
function portList(ids) {
  if (!ids?.length) return '–'
  const names = ids.map(pname)
  return names.length > 12 ? names.slice(0, 12).join(', ') + ` … (+${names.length - 12})` : names.join(', ')
}
function sinceChange(p) {
  if (p.last_change == null) return '–'
  return duration(Math.max(0, p.last_change))
}

async function toggleWatch(p) {
  const s = new Set(dev.value.watched_ports)
  s.has(p.index) ? s.delete(p.index) : s.add(p.index)
  const r = await put(`/network/devices/${props.id}/watch`, { ports: [...s] })
  dev.value.watched_ports = r.watched_ports
  toast(s.has(p.index) ? `${p.name} wird überwacht – Alarm, wenn der Link ausfällt` : `${p.name} nicht mehr überwacht`, 'success')
}
async function pollNow() {
  busy.value = 'poll'
  try { dev.value = await post(`/network/devices/${props.id}/poll`) } finally { busy.value = '' }
}
async function setPaused(paused) {
  dev.value = { ...dev.value, ...(await put(`/network/devices/${props.id}/pause`, { paused })) }
  toast(paused ? 'Abfrage pausiert – das Gerät wird nicht mehr angesprochen' : 'Abfrage läuft wieder', 'success')
}
async function releaseSnmp() {
  if (!confirm('SNMP-Abfrage wieder freigeben? Sie startet mit dem minimalen Profil (eine Anfrage zur Zeit, höchstens alle 5 Minuten). '
    + 'Nur freigeben, wenn das Gerät wieder läuft und die Ursache geklärt ist.')) return
  await post(`/network/devices/${props.id}/snmp-release`, { profile: 'minimal' })
  toast('SNMP freigegeben (minimal)', 'success')
  load()
}

async function remove() {
  if (!confirm(`Gerät ${dev.value.name} löschen?`)) return
  await del(`/network/devices/${props.id}`)
  router.push('/network')
}

// VLAN matrix
const vlans = computed(() => snap.value.vlans || [])
const diag = computed(() => snap.value.snmp_diag || null)
const matrixPorts = computed(() => allPorts.value.filter(p => p.physical))
function membership(p, v) {
  if (v.untagged.includes(p.index)) return 'U'
  if (v.tagged.includes(p.index)) return 'T'
  return ''
}
const macs = computed(() => (snap.value.macs || []).filter(m => !macFilter.value ||
  `${m.mac} ${pname(m.port)} ${m.vlan}`.toLowerCase().includes(macFilter.value.toLowerCase())))
</script>

<template>
  <div v-if="dev">
    <template v-if="['sophos', 'proxmox', 'unifi', 'fritzbox', 'ups'].includes(dev.integration)">
      <div class="small muted mb"><router-link to="/network" class="muted">Netzwerkgeräte</router-link> / {{ dev.name }}</div>
      <component :is="{ sophos: SophosView, proxmox: ProxmoxView, unifi: UnifiView, fritzbox: FritzView, ups: UpsView }[dev.integration]"
        :dev="dev" :links="links" @changed="load" @edit="editing = true" @remove="remove" @link="openLink" />
      <ConnectedTo :device-id="dev.id" :customer-id="dev.customer_id" class="mt" />
      <LinkedDocs :device-id="dev.id" class="mt" />
    </template>
    <template v-else>
    <div class="page-head">
      <router-link to="/network" class="muted">Netzwerkgeräte /</router-link>
      <h1 class="row"><span class="dot" :class="dev.status"></span>{{ dev.name }} <CustomerBadge :id="dev.customer_id" always /></h1>
      <span class="badge">{{ DEVICE_ICONS[dev.kind] }} {{ dev.kind_label }}</span>
      <span class="muted mono small">{{ dev.address }}</span>
      <Tag v-for="t in dev.tags" :key="t" :name="t" />
      <div class="spacer"></div>
      <span class="muted small">{{ isPing ? 'Ping' : isUnifi ? 'über UniFi-Controller' : 'SNMP' }} · alle {{ dev.interval }} s · {{ ago(dev.last_seen) }}</span>
      <RefreshButton v-if="can('operator')" :action="pollNow" title="Gerät jetzt abfragen" />
      <button v-if="can('admin')" @click="editing = true">✎ Bearbeiten</button>
    </div>
    <div v-if="dev.paused" class="card mb row" style="border-color:var(--warn)"><strong>Abfrage pausiert</strong>
      <span class="muted">– das Gerät wird nicht angesprochen (kein SNMP, kein Ping), Werte sind eingefroren.</span><div class="spacer"></div>
      <button v-if="can('operator')" class="primary" @click="setPaused(false)">Fortsetzen</button></div>
    <div v-if="dev.snmp_blocked" class="card mb" style="border-color:var(--crit)">
      <strong style="color:var(--crit)">SNMP-Notbremse aktiv</strong> – {{ dev.snmp_blocked }}
      <p class="hint">Das Gerät wird bis zur Freigabe nur per Ping überwacht; angezeigte Port-/VLAN-Daten stammen von der letzten erfolgreichen Abfrage.</p>
      <div class="row"><button v-if="can('admin')" @click="releaseSnmp">SNMP wieder freigeben (minimal)</button>
        <button v-if="can('operator') && !dev.paused" @click="setPaused(true)">Ganz pausieren</button></div></div>
    <div v-if="dev.status === 'offline' && !dev.paused" class="card mb" style="border-color:var(--crit)"><strong style="color:var(--crit)">Nicht erreichbar:</strong> {{ dev.last_error }}</div>

    <!-- PING DEVICE -->
    <template v-if="isPing">
      <div class="grid g4 mb">
        <div class="card stat"><div class="label">Status</div><div class="value" :style="{ color: dev.status === 'online' ? 'var(--ok)' : 'var(--crit)' }">{{ dev.status === 'online' ? 'erreichbar' : 'keine Antwort' }}</div>
          <div class="sub mono">{{ pingInfo.address }}</div></div>
        <div class="card stat"><div class="label">Antwortzeit Ø</div><div class="value">{{ ms(pingInfo.rtt_avg) }}</div>
          <div class="sub">min {{ ms(pingInfo.rtt_min) }} · max {{ ms(pingInfo.rtt_max) }}</div></div>
        <div class="card stat"><div class="label">Paketverlust</div><div class="value" :style="{ color: pingInfo.loss ? 'var(--warn)' : '' }">{{ pingInfo.loss ?? '–' }}%</div>
          <div class="sub">{{ pingInfo.received ?? 0 }}/{{ pingInfo.sent ?? 0 }} Antworten</div></div>
        <div class="card stat"><div class="label">Zuletzt erreichbar</div><div class="value" style="font-size:18px">{{ ago(dev.last_seen) }}</div>
          <div class="sub">{{ dev.description }}</div></div>
      </div>
      <ConnectedTo :device-id="dev.id" :customer-id="dev.customer_id" class="mb" />
      <LinkedDocs :device-id="dev.id" class="mb" />
      <div class="card mb">
        <div class="row between mb"><h2 style="margin:0">Verlauf</h2>
          <select v-model.number="hours" style="width:auto"><option :value="1">1 h</option><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
        <div v-if="history.length" class="grid g2">
          <div><h3>Antwortzeit</h3><MetricChart :data="history" :format="ms" :series="[{ key: 'rtt', label: 'Ø Antwortzeit', color: '#3b82f6' }]" /></div>
          <div><h3>Paketverlust</h3><MetricChart :data="history" :max="100" :format="v => v == null ? '–' : v + '%'" :series="[{ key: 'loss', label: 'Verlust', color: '#ef4444' }]" /></div>
        </div>
        <div v-else class="empty">Noch keine Messwerte</div>
      </div>
      <div class="row">
        <button v-if="can('admin')" class="primary" @click="editing = true">Bearbeiten</button>
        <button v-if="can('admin')" class="danger" @click="remove">Löschen</button>
      </div>
    </template>

    <template v-else>
    <div v-if="isUnifi && ud" class="card mb">
      <div class="row"><h2 style="margin:0">UniFi</h2><span class="badge" :class="ud.online ? 'ok' : 'crit'">{{ ud.state }}</span>
        <span class="muted small">verwaltet von <router-link :to="`/network/${ud.controller.id}`">{{ ud.controller.name }}</router-link>{{ ud.site ? ` · Site ${ud.site}` : '' }}
          · Controller-Daten {{ ud.data_age }} s alt</span></div>
      <div class="grid g4 mt">
        <div><div class="muted small">Modell / Firmware</div>{{ ud.model }} · {{ ud.firmware || '–' }}
          <span v-if="ud.firmware_updatable" class="badge warn small">Update</span></div>
        <div><div class="muted small">Clients</div>{{ ud.clients ?? 0 }}</div>
        <div><div class="muted small">CPU / RAM</div>{{ ud.cpu ?? '–' }} % / {{ ud.mem ?? '–' }} %</div>
        <div><div class="muted small">Uplink</div>{{ ud.uplink_name ? `${ud.uplink_name} · ` : '' }}↓ {{ rate(ud.rx_bps != null ? ud.rx_bps / 8 : null) }} ↑ {{ rate(ud.tx_bps != null ? ud.tx_bps / 8 : null) }}</div>
      </div>
      <div v-if="(ud.radios || []).length" class="row small mt"><span v-for="r in ud.radios" :key="r.band" class="badge">{{ r.band }} GHz · Kanal {{ r.channel }} · {{ r.width }} MHz · {{ r.standard }}</span></div>
      <p class="hint">Status und Ports kommen vom UniFi-Controller – das Gerät selbst wird nicht abgefragt.</p>
    </div>
    <div class="grid g4 mb">
      <div class="card stat"><div class="label">Ports aktiv</div><div class="value">{{ dev.ports_up }}<span class="muted" style="font-size:16px"> / {{ dev.ports_total }}</span></div>
        <div class="sub">{{ dev.ports_admin_down }} deaktiviert</div></div>
      <div v-if="isUnifi" class="card stat"><div class="label">Uplink-Traffic</div><div class="value" style="font-size:18px">↓ {{ rate(ud?.rx_bps != null ? ud.rx_bps / 8 : null) }}</div><div class="sub">↑ {{ rate(ud?.tx_bps != null ? ud.tx_bps / 8 : null) }}</div></div>
      <div v-else class="card stat"><div class="label">Traffic gesamt</div><div class="value" style="font-size:18px">↓ {{ rate(dev.in_rate) }}</div><div class="sub">↑ {{ rate(dev.out_rate) }}</div></div>
      <div v-if="isUnifi" class="card stat"><div class="label">Clients</div><div class="value">{{ ud?.clients ?? 0 }}</div><div class="sub">{{ ud?.model }}</div></div>
      <div v-else class="card stat"><div class="label">VLANs</div><div class="value">{{ dev.vlans }}</div><div class="sub">{{ snap.mac_total ?? 0 }} MAC-Adressen gelernt</div></div>
      <div class="card stat"><div class="label">Uptime</div><div class="value" style="font-size:20px">{{ duration(sys.uptime) }}</div>
        <div class="sub" :title="sys.descr">{{ sys.name }}</div></div>
    </div>

    <!-- front panel -->
    <div v-if="physical.length" class="card mb">
      <div class="row between mb"><h2 style="margin:0">Ports</h2>
        <div class="row small muted">
          <span class="legend up10g"></span>10G <span class="legend up1g"></span>1G <span class="legend up100"></span>≤100M
          <span class="legend down"></span>kein Link <span class="legend admin-down"></span>deaktiviert <span class="legend err"></span>Fehler
          <span>★ überwacht</span></div>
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
      <div v-if="lags.length || lagsIdle" class="row small mt"><span class="muted">LAG/Trunks:</span>
        <span v-for="p in lags" :key="p.index" class="badge ok">{{ p.name }} {{ speed(p.speed) }}</span>
        <span v-if="lagsIdle" class="muted">+ {{ lagsIdle }} unbenutzt</span></div>
      <div v-if="snap.absent_units?.length" class="hint mt">Nicht vorhandene Stack-Einheit(en) {{ snap.absent_units.join(', ') }} ausgeblendet.</div>

      <div v-if="sel" class="card mt" style="background:var(--bg)">
        <div class="row between">
          <h3 style="margin:0">{{ sel.name }} <span class="muted">{{ sel.alias }}</span></h3>
          <div class="row">
            <button v-if="can('operator')" class="sm" @click="toggleWatch(sel)">{{ watched.has(sel.index) ? '★ Überwachung aus' : '☆ Link überwachen' }}</button>
            <button class="sm ghost" @click="selected = null">✕</button>
          </div>
        </div>
        <div class="grid g3 mt small">
          <table>
            <tr><td class="muted">Angeschlossen</td><td><PortTarget :t="links.ports[sel.name]?.target" :label="links.ports[sel.name]?.label" />
              <span v-if="!links.ports[sel.name]" class="muted">–</span>
              <button v-if="can('operator')" class="ghost sm" @click="openLink(sel)">{{ links.ports[sel.name] ? '✎' : '＋ zuordnen' }}</button></td></tr>
            <tr><td class="muted">Status</td><td><span class="badge" :class="sel.oper === 'up' ? 'ok' : sel.admin === 'down' ? '' : 'crit'">{{ sel.oper }}</span> admin {{ sel.admin }}</td></tr>
            <tr><td class="muted">Speed/Duplex</td><td>{{ speed(sel.speed) }} {{ sel.duplex || '' }}</td></tr>
            <tr><td class="muted">Seit</td><td>{{ sinceChange(sel) }}</td></tr>
            <tr><td class="muted">Beschreibung</td><td>{{ sel.descr }}</td></tr>
            <tr><td class="muted">MTU / MAC</td><td class="mono">{{ sel.mtu }} / {{ sel.mac || '–' }}</td></tr>
            <tr v-if="sel.poe"><td class="muted">PoE</td><td>{{ sel.poe }}</td></tr>
          </table>
          <table>
            <tr><td class="muted">PVID</td><td>{{ sel.pvid ?? '–' }}</td></tr>
            <tr><td class="muted">Untagged</td><td>{{ sel.untagged.join(', ') || '–' }}</td></tr>
            <tr><td class="muted">Tagged</td><td>{{ sel.tagged.join(', ') || '–' }}</td></tr>
            <tr><td class="muted">Traffic</td><td class="mono">↓ {{ rate(sel.in_rate) }} · ↑ {{ rate(sel.out_rate) }}</td></tr>
            <tr><td class="muted">Fehler</td><td>in {{ sel.in_errors }} · out {{ sel.out_errors }} · discards {{ sel.in_discards }}</td></tr>
          </table>
          <div>
            <div v-if="sel.lldp"><strong>LLDP-Nachbar</strong><div>{{ sel.lldp.sys_name || sel.lldp.chassis }}</div>
              <div class="muted">Port {{ sel.lldp.port_id }} {{ sel.lldp.port_desc }}</div></div>
            <div v-if="sel.mac_list.length" class="mt"><strong>{{ sel.macs }} MAC(s)</strong>
              <div class="mono" style="max-height:120px;overflow:auto">{{ sel.mac_list.join(' ') }}</div></div>
          </div>
        </div>
      </div>
    </div>

    <ConnectedTo :device-id="dev.id" :customer-id="dev.customer_id" class="mb" />
    <LinkedDocs :device-id="dev.id" class="mb" />
    <div class="card mb">
      <div class="row between mb"><h2 style="margin:0">Verlauf{{ sel && portHistory.length ? ` – Port ${sel.name}` : '' }}</h2>
        <div class="row"><span v-if="sel && !watched.has(sel.index)" class="hint">Port-Verlauf wird für überwachte Ports (★) aufgezeichnet.</span>
          <select v-model.number="hours" style="width:auto"><option :value="1">1 h</option><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div></div>
      <div v-if="(portHistory.length ? portHistory : history).length" class="grid g2">
        <div><h3>Traffic</h3><MetricChart :data="portHistory.length ? portHistory : history" :format="rate"
          :series="[{ key: 'in_rate', label: '↓ Eingang', color: '#22c55e' }, { key: 'out_rate', label: '↑ Ausgang', color: '#38bdf8' }]" /></div>
        <div v-if="!portHistory.length"><h3>Aktive Ports</h3><MetricChart :data="history" :format="v => v == null ? '–' : Math.round(v)"
          :series="[{ key: 'ports_up', label: 'Ports aktiv', color: '#a855f7' }]" /></div>
        <div v-else><h3>Link</h3><MetricChart :data="portHistory" :max="1" :format="v => v ? 'up' : 'down'"
          :series="[{ key: 'ports_up', label: 'Link', color: '#a855f7' }]" /></div>
      </div>
      <div v-else class="empty">Noch keine Messwerte (Traffic wird ab der zweiten Abfrage berechnet)</div>
    </div>

    <div class="tabs">
      <button :class="{ active: tab === 'ports' }" @click="tab = 'ports'">Portliste</button>
      <template v-if="!isUnifi">
      <button :class="{ active: tab === 'vlans' }" @click="tab = 'vlans'">VLANs ({{ vlans.length }})</button>
      <button :class="{ active: tab === 'lldp' }" @click="tab = 'lldp'">Nachbarn ({{ (snap.neighbours || []).length }})</button>
      <button :class="{ active: tab === 'macs' }" @click="tab = 'macs'">MAC-Tabelle ({{ snap.mac_total ?? 0 }})</button>
      </template>
      <button :class="{ active: tab === 'info' }" @click="tab = 'info'">System &amp; Diagnose</button>
      <button v-if="can('admin')" :class="{ active: tab === 'settings' }" @click="tab = 'settings'">Einstellungen</button>
    </div>

    <template v-if="tab === 'ports'">
      <div class="row mb">
        <input v-model="filter" placeholder="Filter: Port, Beschreibung, VLAN, Nachbar, MAC" style="max-width:340px" />
        <label class="check"><input v-model="onlyUp" type="checkbox" /> nur aktive</label>
        <label class="check"><input v-model="showVirtual" type="checkbox" /> auch virtuelle Interfaces</label>
      </div>
      <div class="card table-wrap">
        <table>
          <thead><tr><th></th><th>Port</th><th>Beschreibung</th><th>Angeschlossen</th><th>Status</th><th>Speed</th><th>PVID / Untagged</th><th>Tagged</th><th>↓ / ↑</th><th>Fehler</th><th>Nachbar (LLDP)</th><th>MACs</th><th>Seit</th></tr></thead>
          <tr v-for="p in tablePorts" :key="p.index" class="click" :style="{ opacity: p.admin === 'down' ? .5 : 1 }" @click="selected = p.index">
            <td @click.stop><button v-if="can('operator')" class="ghost sm" :title="watched.has(p.index) ? 'Überwachung beenden' : 'Link überwachen'"
              @click="toggleWatch(p)">{{ watched.has(p.index) ? '★' : '☆' }}</button></td>
            <td class="nowrap"><strong>{{ p.name }}</strong> <span v-if="p.poe === 'liefert'" title="PoE aktiv">⚡</span></td>
            <td class="small">{{ p.alias }}</td>
            <td class="small" @click.stop><PortTarget :t="links.ports[p.name]?.target" :label="links.ports[p.name]?.label" />
              <button v-if="can('operator')" class="ghost sm" :title="links.ports[p.name] ? 'Zuordnung ändern' : 'Angeschlossenes Gerät zuordnen'"
                @click="openLink(p)">{{ links.ports[p.name] ? '✎' : '＋' }}</button></td>
            <td><span class="badge" :class="p.oper === 'up' ? 'ok' : p.admin === 'down' ? '' : 'crit'">{{ p.admin === 'down' ? 'deaktiviert' : p.oper }}</span></td>
            <td class="nowrap small">{{ p.oper === 'up' ? `${speed(p.speed)} ${p.duplex === 'half' ? 'HALF' : ''}` : '–' }}</td>
            <td class="small">{{ p.pvid ?? '–' }}<span v-if="p.untagged.length && !(p.untagged.length === 1 && p.untagged[0] === p.pvid)" class="muted"> ({{ p.untagged.join(', ') }})</span></td>
            <td class="small" style="max-width:180px">{{ p.tagged.length ? p.tagged.join(', ') : '–' }}</td>
            <td class="small mono nowrap">{{ rate(p.in_rate) }}<br />{{ rate(p.out_rate) }}</td>
            <td class="small nowrap" :style="{ color: p.err_delta ? 'var(--crit)' : '' }">{{ p.in_errors + p.out_errors || '–' }}<span v-if="p.err_delta"> (+{{ p.err_delta }})</span></td>
            <td class="small">{{ p.lldp ? `${p.lldp.sys_name || p.lldp.chassis} · ${p.lldp.port_id}` : '' }}</td>
            <td class="small">{{ p.macs || '' }}</td>
            <td class="small muted nowrap">{{ sinceChange(p) }}</td>
          </tr>
        </table>
      </div>
    </template>

    <template v-if="tab === 'vlans'">
      <div v-if="!vlans.length" class="card empty">Keine VLAN-Informationen (Q-BRIDGE-MIB) vom Gerät erhalten.</div>
      <template v-else>
        <div class="row mb"><label class="check"><input v-model="vlanView" type="radio" value="list" /> Liste</label>
          <label class="check"><input v-model="vlanView" type="radio" value="matrix" /> Matrix (U = untagged, T = tagged)</label></div>
        <div v-if="vlanView === 'list'" class="card table-wrap"><table>
          <thead><tr><th>VLAN</th><th>Name</th><th>Untagged</th><th>Tagged</th></tr></thead>
          <tr v-for="v in vlans" :key="v.id"><td><strong>{{ v.id }}</strong></td><td>{{ v.name }}</td>
            <td class="small">{{ portList(v.untagged) }}</td><td class="small">{{ portList(v.tagged) }}</td></tr>
        </table></div>
        <div v-else class="card table-wrap"><table class="matrix">
          <thead><tr><th>Port</th><th v-for="v in vlans" :key="v.id" :title="v.name">{{ v.id }}</th></tr></thead>
          <tr v-for="p in matrixPorts" :key="p.index">
            <td class="nowrap"><span class="dot" :class="p.oper === 'up' ? 'ok' : ''"></span> {{ p.name }} <span class="muted small">{{ p.alias }}</span></td>
            <td v-for="v in vlans" :key="v.id" :class="membership(p, v)">{{ membership(p, v) }}</td>
          </tr>
        </table></div>
      </template>
    </template>

    <template v-if="tab === 'lldp'">
      <div class="card table-wrap"><table>
        <thead><tr><th>Lokaler Port</th><th>Nachbar</th><th>Nachbar-Port</th><th>System</th></tr></thead>
        <tr v-for="(n, i) in snap.neighbours" :key="i">
          <td><strong>{{ pname(n.local_port) }}</strong></td><td>{{ n.sys_name || n.chassis }}</td>
          <td>{{ n.port_id }} <span class="muted small">{{ n.port_desc }}</span></td><td class="small muted">{{ n.sys_desc }}</td></tr>
        <tr v-if="!snap.neighbours?.length"><td colspan="4" class="empty">Keine LLDP-Nachbarn (LLDP auf dem Switch aktiviert?)</td></tr>
      </table></div>
    </template>

    <template v-if="tab === 'macs'">
      <input v-model="macFilter" class="mb" placeholder="MAC, Port oder VLAN filtern" style="max-width:300px" />
      <div class="card table-wrap"><table>
        <thead><tr><th>MAC</th><th>VLAN</th><th>Port</th><th>Beschreibung</th></tr></thead>
        <tr v-for="(m, i) in macs.slice(0, 1000)" :key="i" class="click" @click="selected = m.port; tab = 'ports'">
          <td class="mono">{{ m.mac }}</td><td>{{ m.vlan ?? '–' }}</td><td>{{ pname(m.port) }}</td><td class="small muted">{{ portsById[m.port]?.alias }}</td></tr>
        <tr v-if="!macs.length"><td colspan="4" class="empty">Keine Einträge</td></tr>
      </table></div>
    </template>

    <template v-if="tab === 'info'">
      <div class="card"><table>
        <tr><td class="muted">sysName</td><td>{{ sys.name }}</td></tr>
        <tr><td class="muted">Beschreibung</td><td>{{ sys.descr }}</td></tr>
        <tr><td class="muted">Standort</td><td>{{ sys.location || '–' }}</td></tr>
        <tr><td class="muted">Kontakt</td><td>{{ sys.contact || '–' }}</td></tr>
        <tr><td class="muted">sysObjectID</td><td class="mono">{{ sys.object_id }}</td></tr>
        <tr v-if="snap.vendor"><td class="muted">Hersteller</td><td>{{ snap.vendor.name }}</td></tr>
        <tr><td class="muted">Unterstützt</td><td><span v-for="(v, k) in snap.features" :key="k" class="badge" :class="v ? 'ok' : ''" style="margin-right:4px">{{ { vlans: 'VLANs', lldp: 'LLDP', fdb: 'MAC-Tabelle', poe: 'PoE' }[k] }}</span></td></tr>
      </table>
        <div v-if="snap.vendor?.hints?.length" class="mt small"><strong>Hinweise für {{ snap.vendor.name }}</strong>
          <ul style="margin:4px 0 0;padding-left:20px"><li v-for="h in snap.vendor.hints" :key="h">{{ h }}</li></ul></div>
      </div>
      <div v-if="diag" class="card mt">
        <div class="row"><h2 style="margin:0">SNMP-Diagnose</h2>
          <span class="badge" :class="diag.failed ? 'crit' : 'ok'">{{ diag.failed ? 'letzte Abfrage fehlgeschlagen' : 'letzte Abfrage ok' }}</span>
          <span class="badge">{{ { gentle: 'schonende', minimal: 'minimale', fast: 'schnelle' }[diag.profile] || 'schnelle' }} Abfrage{{ diag.auto === false ? ' (fest eingestellt)' : '' }}</span>
          <span class="muted small">{{ (diag.duration_ms / 1000).toFixed(1) }} s · {{ diag.parallel }} parallel · {{ diag.reps }} Werte/Paket · Timeout {{ diag.timeout }} s</span></div>
        <p v-if="diag.switched" class="hint">{{ diag.switched }}</p>
        <div v-if="diag.stage === 'system'" class="mt">
          <p><strong>Das Gerät beantwortet schon die erste, kleinste Anfrage (sysName/sysDescr) nicht</strong>
            <span class="muted">({{ diag.error }}; {{ (diag.retries ?? 1) + 1 }} Versuche à {{ diag.timeout }} s, Absender: {{ diag.source || 'IT-Manager-Server' }})</span>.</p>
          <ul class="small" style="padding-left:20px">
            <li>SNMP auf dem Gerät aktiviert und für die Version ({{ dev.version === '3' ? 'v3' : 'v2c' }}) eingerichtet?</li>
            <li>Community bzw. v3-Benutzer/Passwörter korrekt? (Falsche Communities werden meist stillschweigend verworfen.)</li>
            <li>Absender freigegeben? Viele Switches erlauben SNMP nur von eingetragenen Adressen (Trusted Host/ACL) – hier: {{ diag.source || 'IT-Manager-Server' }}.</li>
            <li>Hängt der SNMP-Dienst? Bei Smart-Switches hilft dann SNMP aus- und wieder einschalten oder ein Neustart.</li>
          </ul>
        </div>
        <div v-if="Object.keys(diag.tables || {}).length" class="table-wrap"><table class="small">
          <thead><tr><th>Tabelle</th><th class="right">Zeilen</th><th class="right">Dauer</th><th>Status</th></tr></thead>
          <tr v-for="(t, k) in diag.tables" :key="k"><td>{{ t.label }}</td><td class="right">{{ t.rows }}</td><td class="right">{{ t.ms }} ms</td>
            <td><span v-if="t.error" class="badge crit" :title="t.error">keine Antwort</span>
              <span v-else-if="t.partial" class="badge warn" :title="t.partial">unvollständig</span>
              <span v-else-if="t.rows" class="badge ok">ok</span><span v-else class="muted">vom Gerät nicht unterstützt</span></td></tr>
        </table></div>
        <p v-if="Object.keys(diag.tables || {}).length" class="hint">„nicht unterstützt“ = das Gerät kennt die Tabelle nicht oder die Funktion ist dort abgeschaltet (z.B. LLDP). „keine Antwort“/„unvollständig“
          = Zeitüberschreitung – in den Geräte-Einstellungen „Schonende Abfrage“ wählen.</p>
      </div>
    </template>

    <template v-if="tab === 'settings'">
      <div class="row"><button class="primary" @click="editing = true">Bearbeiten</button>
        <button @click="setPaused(!dev.paused)">{{ dev.paused ? 'Abfrage fortsetzen' : 'Abfrage pausieren' }}</button>
        <button class="danger" @click="remove">Löschen</button></div>
      <p class="hint">Pausieren: Das Gerät wird gar nicht mehr angesprochen – z.B. bei Wartung oder wenn die Abfrage Probleme macht.</p>
    </template>

    </template>

    </template>
    <DeviceForm v-if="editing" :device="dev" @close="editing = false" @saved="editing = false; load()" />
    <PortLinkEditor v-if="editLink" :customer-id="dev.customer_id" :device-id="dev.id" :port="editLink.port" :current="editLink.current" :lldp="editLink.lldp"
      @close="editLink = null" @saved="linkSaved" />
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>

<style scoped>
.panel { display: inline-flex; flex-direction: column; gap: 6px; padding: 10px; background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius); max-width: 100%; overflow-x: auto; }
.panel-row { display: flex; gap: 5px; }
.port { position: relative; width: 34px; height: 30px; padding: 0; justify-content: center; border-radius: 4px; font-size: 11px; font-family: var(--mono); border: 2px solid transparent; }
.port .star { position: absolute; top: -7px; right: -5px; font-size: 11px; color: var(--warn); }
.port .poe { position: absolute; bottom: -6px; right: -4px; font-size: 10px; }
.port.sel { border-color: var(--text); }
.up10g, .legend.up10g { background: #0ea5e9; color: #fff; }
.up1g, .legend.up1g { background: #22c55e; color: #fff; }
.up100, .legend.up100 { background: #eab308; color: #111; }
.down, .legend.down { background: var(--bg3); color: var(--muted); }
.admin-down, .legend.admin-down { background: repeating-linear-gradient(45deg, var(--bg3), var(--bg3) 4px, var(--bg2) 4px, var(--bg2) 8px); color: var(--muted); }
.err, .legend.err { background: #ef4444; color: #fff; }
.legend { display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-left: 6px; }
.matrix { width: auto; }
.matrix td, .matrix th { text-align: center; padding: 4px 10px; min-width: 38px; }
.matrix td:first-child, .matrix th:first-child { text-align: left; }
.matrix td.U { background: color-mix(in srgb, var(--ok) 25%, transparent); font-weight: 600; }
.matrix td.T { background: color-mix(in srgb, var(--info) 22%, transparent); }
</style>
