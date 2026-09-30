<script setup>
import { computed, ref, watch } from 'vue'
import { get, put } from '../api'
import { can, toast } from '../store'
import { ago, daysUntil, duration, speed } from '../utils'
import Bar from './Bar.vue'
import MetricChart from './MetricChart.vue'

const props = defineProps({ dev: Object })
const emit = defineEmits(['changed'])
const so = computed(() => props.dev.snapshot?.sophos || {})
const api = computed(() => so.value.api || {})
const fw = computed(() => so.value.snmp || {})
const sum = computed(() => props.dev.sophos || {})
const watched = computed(() => new Set(props.dev.watched_names || []))
const tab = ref('overview')
const hours = ref(24)
const history = ref([])
const ifFilter = ref('all')

async function loadHistory() {
  history.value = (await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)).filter(m => m.cpu != null || m.mem != null)
}
watch(() => [props.dev.id, hours.value], loadHistory, { immediate: true })

const SVC_LABEL = { AntiSpam: 'Anti-Spam', AntiVirus: 'Anti-Virus', Authentication: 'Authentifizierung', DHCPServer: 'DHCP-Server',
  DNSServer: 'DNS-Server', IPS: 'IPS', WebProxy: 'Web-Proxy', WAF: 'Web Application Firewall', DHCPv6Server: 'DHCPv6-Server',
  RouterAdvertisementService: 'Router Advertisement' }
const services = computed(() => {
  const list = (api.value.services || []).map(s => ({ name: SVC_LABEL[s.name] || s.name, state: s.status, source: 'API',
    ok: s.status === 'RUNNING', inactive: s.status === 'UNREGISTERED' }))
  for (const s of fw.value.services || []) {
    if (['untouched', 'unregistered'].includes(s.state)) continue
    list.push({ name: s.name, state: s.state, source: 'SNMP', ok: s.state === 'running', inactive: s.state === 'stopped' })
  }
  return list
})
const interfaces = computed(() => (api.value.interfaces || []).filter(i =>
  ifFilter.value === 'all' || (ifFilter.value === 'up' ? i.connected : !i.connected)))
const licenses = computed(() => (fw.value.licenses || []).map(l => ({ ...l, days: daysUntil(l.expires) }))
  .sort((a, b) => (a.days ?? 99999) - (b.days ?? 99999)))

function licClass(l) {
  if (l.status === 'abgelaufen' || (l.days != null && l.days < 0)) return 'crit'
  if (l.status !== 'abonniert' && l.status !== 'Evaluierung') return ''
  if (l.days != null && l.days < 30) return 'crit'
  if (l.days != null && l.days < 90) return 'warn'
  return 'ok'
}
async function toggleWatch(name) {
  const s = new Set(props.dev.watched_names || [])
  s.has(name) ? s.delete(name) : s.add(name)
  await put(`/network/devices/${props.dev.id}/watch-names`, { names: [...s] })
  toast(s.has(name) ? `${name} wird überwacht – Alarm bei Link-Verlust` : `${name} nicht mehr überwacht`, 'success')
  emit('changed')
}
const uptime = computed(() => props.dev.snapshot?.system?.uptime)
</script>

<template>
  <div class="card mb" style="border-color: color-mix(in srgb, var(--accent) 40%, var(--border))">
    <div class="row between mb">
      <h2 style="margin:0">Sophos Firewall <span class="muted small">{{ api.hostname || sum.hostname }}</span></h2>
      <div class="row small">
        <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">XML-API {{ sum.api_ok ? 'ok' : 'Fehler' }}</span>
        <span class="badge" :class="sum.snmp_ok ? 'ok' : ''" :title="sum.snmp_error">SNMP {{ sum.snmp_ok ? 'ok' : dev.method === 'snmp' ? 'Fehler' : 'nicht aktiv' }}</span>
        <span v-if="api.ts" class="muted">API-Daten {{ ago(new Date(api.ts * 1000)) }}</span>
      </div>
    </div>
    <div v-if="sum.api_error" class="badge crit mb" style="white-space:normal">XML-API: {{ sum.api_error }}</div>
    <div v-if="dev.method === 'snmp' && sum.snmp_error" class="badge warn mb" style="white-space:normal">SNMP (Sophos-MIB): {{ sum.snmp_error }}</div>
    <p v-if="dev.method !== 'snmp'" class="hint mb">CPU/RAM/Disk, Firmware, Lizenzen, HA und Traffic erscheinen, sobald SNMP auf der Sophos aktiviert und hier als Methode „SNMP“ eingestellt ist.
      <template v-if="api.snmp_agent === false"> (Der SNMP-Agent der Sophos ist derzeit <strong>deaktiviert</strong>.)</template></p>

    <!-- key figures -->
    <div class="grid g4 mb">
      <div class="card stat" style="background:var(--bg)"><div class="label">Firmware</div>
        <div class="value" style="font-size:16px">{{ fw.firmware || '–' }}</div>
        <div class="sub">{{ fw.device_type || '' }} {{ fw.appkey ? `· ${fw.appkey}` : '' }}</div></div>
      <div class="card stat" style="background:var(--bg)"><div class="label">Auslastung</div>
        <div class="col" style="gap:4px;margin-top:6px">
          <div class="row small" style="flex-wrap:nowrap"><span style="width:38px">CPU</span><div style="flex:1"><Bar :value="fw.cpu_percent" /></div></div>
          <div class="row small" style="flex-wrap:nowrap"><span style="width:38px">RAM</span><div style="flex:1"><Bar :value="fw.mem_percent" /></div></div>
          <div class="row small" style="flex-wrap:nowrap"><span style="width:38px">Disk</span><div style="flex:1"><Bar :value="fw.disk_percent" :warn="80" /></div></div>
        </div></div>
      <div class="card stat" style="background:var(--bg)"><div class="label">Links</div>
        <div class="value">{{ sum.links_up }}<span class="muted" style="font-size:16px"> / {{ sum.links_total }}</span></div>
        <div class="sub" :style="{ color: sum.watched_down?.length ? 'var(--crit)' : '' }">{{ sum.watched_down?.length ? `${sum.watched_down.length} überwacht ohne Link` : 'Interfaces & VLANs verbunden' }}</div></div>
      <div class="card stat" style="background:var(--bg)"><div class="label">Status</div>
        <div class="value" style="font-size:16px" :style="{ color: sum.services_down?.length ? 'var(--crit)' : 'var(--ok)' }">
          {{ sum.services_down?.length ? `${sum.services_down.length} Dienst(e) aus` : 'Dienste ok' }}</div>
        <div class="sub">{{ uptime ? `Uptime ${duration(uptime)}` : '' }}{{ fw.live_users != null ? ` · ${fw.live_users} Live-User` : '' }}{{ fw.ha_enabled === 1 ? ` · HA ${fw.ha_state_txt}` : '' }}</div></div>
    </div>

    <div class="tabs">
      <button :class="{ active: tab === 'overview' }" @click="tab = 'overview'">Dienste &amp; Lizenzen</button>
      <button :class="{ active: tab === 'if' }" @click="tab = 'if'">Interfaces ({{ (api.interfaces || []).length }})</button>
      <button :class="{ active: tab === 'vpn' }" @click="tab = 'vpn'">VPN ({{ sum.vpn_total || 0 }})</button>
      <button :class="{ active: tab === 'net' }" @click="tab = 'net'">Routing &amp; DHCP</button>
      <button :class="{ active: tab === 'cfg' }" @click="tab = 'cfg'">Konfiguration</button>
      <button v-if="history.length" :class="{ active: tab === 'hist' }" @click="tab = 'hist'">Verlauf</button>
    </div>

    <template v-if="tab === 'overview'">
      <div class="grid g2">
        <div>
          <h3>Dienste</h3>
          <div class="row">
            <span v-for="s in services" :key="s.source + s.name" class="badge" :class="s.ok ? 'ok' : s.inactive ? '' : 'crit'" :title="`${s.state} (${s.source})`">{{ s.name }}</span>
          </div>
          <p v-if="!services.length" class="muted small">Keine Dienstdaten</p>
        </div>
        <div>
          <h3>Lizenzen &amp; Abos</h3>
          <table v-if="licenses.length" class="small">
            <tr v-for="l in licenses" :key="l.name">
              <td>{{ l.name }}</td><td><span class="badge" :class="licClass(l)">{{ l.status }}</span></td>
              <td class="nowrap">{{ l.unlimited ? 'unbegrenzt' : (l.expires_raw || '–') }}</td>
              <td class="nowrap" :style="{ color: licClass(l) === 'crit' ? 'var(--crit)' : licClass(l) === 'warn' ? 'var(--warn)' : '' }">{{ l.days != null ? (l.days < 0 ? 'abgelaufen' : `${l.days} Tage`) : '' }}</td>
            </tr>
          </table>
          <p v-else class="muted small">Lizenzdaten kommen per SNMP (Sophos-MIB).</p>
        </div>
      </div>
    </template>

    <template v-if="tab === 'if'">
      <div class="row mb"><select v-model="ifFilter" style="width:auto"><option value="all">alle</option><option value="up">verbunden</option><option value="down">ohne Link</option></select>
        <span class="hint">★ = überwachen: Alarm „Überwachter Port down“, wenn der Link wegfällt (z.B. WAN).</span></div>
      <div class="table-wrap"><table>
        <thead><tr><th></th><th>Name</th><th>Hardware</th><th>Typ</th><th>Zone</th><th>IP-Adresse</th><th>Link</th></tr></thead>
        <tr v-for="i in interfaces" :key="i.name">
          <td><button v-if="can('operator')" class="ghost sm" @click="toggleWatch(i.name)">{{ watched.has(i.name) ? '★' : '☆' }}</button></td>
          <td><strong>{{ i.name }}</strong></td><td class="mono small">{{ i.hardware }}</td>
          <td class="small">{{ i.type }}{{ i.vlan ? ` ${i.vlan}` : '' }}</td><td><span v-if="i.zone" class="tag">{{ i.zone }}</span></td>
          <td class="mono small">{{ i.ip }}{{ i.netmask ? ` / ${i.netmask}` : '' }}</td>
          <td><span class="badge" :class="i.connected ? 'ok' : watched.has(i.name) ? 'crit' : ''">{{ i.connected ? `${speed(i.speed)} ${i.duplex || ''}` : 'kein Link' }}</span></td>
        </tr>
      </table></div>
    </template>

    <template v-if="tab === 'vpn'">
      <table v-if="(fw.ipsec || []).length">
        <thead><tr><th>IPsec-Verbindung</th><th>Status</th><th>Aktive Tunnel</th></tr></thead>
        <tr v-for="t in fw.ipsec" :key="t.name"><td>{{ t.name }}</td><td><span class="badge" :class="t.status === 'aktiv' ? 'ok' : t.status === 'inaktiv' ? 'crit' : 'warn'">{{ t.status }}</span></td><td>{{ t.active_tunnels ?? '–' }}</td></tr>
      </table>
      <table v-else-if="(api.vpn || []).length">
        <thead><tr><th>IPsec-Verbindung</th><th>Typ</th><th>Gegenstelle</th><th>Status</th></tr></thead>
        <tr v-for="t in api.vpn" :key="t.name"><td>{{ t.name }}</td><td>{{ t.type }}</td><td>{{ t.gateway }}</td><td>{{ t.status }}</td></tr>
      </table>
      <p v-else class="muted">Keine IPsec-Verbindungen konfiguriert.</p>
    </template>

    <template v-if="tab === 'net'">
      <div class="grid g2">
        <div><h3>Gateways</h3>
          <table class="small"><tr v-for="g in api.gateways" :key="g.name"><td>{{ g.name }}</td><td class="mono">{{ g.ip }}</td><td>{{ g.type }}</td><td>Gewicht {{ g.weight }}</td></tr></table>
          <h3 class="mt">SD-WAN-Profile</h3>
          <table class="small"><tr v-for="p in api.sdwan" :key="p.name"><td>{{ p.name }}</td><td>{{ p.strategy }}</td><td>{{ p.gateways.join(', ') }}</td></tr></table>
        </div>
        <div><h3>DHCP-Server</h3>
          <table class="small"><tr v-for="x in api.dhcp" :key="x.name"><td>{{ x.name }}</td><td class="mono">{{ x.range }}</td>
            <td><span class="badge" :class="x.enabled ? 'ok' : ''">{{ x.enabled ? 'aktiv' : 'aus' }}</span></td></tr></table>
        </div>
      </div>
    </template>

    <template v-if="tab === 'cfg'">
      <div class="grid g4">
        <div v-for="(label, key) in { firewall_rules: 'Firewall-Regeln', nat_rules: 'NAT-Regeln', zones: 'Zonen', ip_hosts: 'IP-Hosts',
          web_policies: 'Web-Richtlinien', ips_policies: 'IPS-Richtlinien', users: 'Benutzer', access_points: 'Access Points' }" :key="key" class="card stat" style="background:var(--bg)">
          <div class="label">{{ label }}</div><div class="value" style="font-size:20px">{{ api.counts?.[key] ?? '–' }}</div>
          <div v-if="key === 'firewall_rules'" class="sub">{{ api.counts?.firewall_rules_enabled }} aktiv</div></div>
      </div>
      <table class="small mt">
        <tr><td class="muted">Advanced Threat Protection</td><td><span class="badge" :class="api.atp?.enabled ? 'ok' : 'crit'">{{ api.atp?.enabled ? 'aktiv' : 'aus' }}</span> {{ api.atp?.policy }}</td></tr>
        <tr><td class="muted">Webadmin-Zertifikat</td><td>{{ api.webadmin_cert }} (Port {{ api.webadmin_port }})</td></tr>
        <tr><td class="muted">SNMP-Agent</td><td>{{ api.snmp_agent ? 'aktiv' : 'deaktiviert' }}</td></tr>
        <tr v-if="fw.ips_version"><td class="muted">IPS-/Webcat-Signaturen</td><td>{{ fw.ips_version }} / {{ fw.webcat_version }}</td></tr>
        <tr><td class="muted">API-Version</td><td>{{ api.api_version }}</td></tr>
      </table>
    </template>

    <template v-if="tab === 'hist'">
      <div class="row mb"><select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
      <MetricChart :data="history" :max="100" :format="v => v == null ? '–' : Math.round(v) + '%'"
        :series="[{ key: 'cpu', label: 'CPU', color: '#3b82f6' }, { key: 'mem', label: 'RAM', color: '#a855f7' }]" />
    </template>
  </div>
</template>
