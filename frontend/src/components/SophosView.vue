<script setup>
import Tag from './Tag.vue'
import RefreshButton from './RefreshButton.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, daysUntil, duration, ms, rate, speed } from '../utils'
import Gauge from './Gauge.vue'
import MetricChart from './MetricChart.vue'
import PortTarget from './PortTarget.vue'
import SophosRules from './SophosRules.vue'

const props = defineProps({ dev: Object, links: Object })
const emit = defineEmits(['changed', 'edit', 'remove', 'link'])
const linkOf = i => props.links?.ports?.[i.hardware || i.name]
const cableable = i => ['Port', 'LAG'].includes(i.type)

const so = computed(() => props.dev.snapshot?.sophos || {})
const api = computed(() => so.value.api || {})
const fw = computed(() => so.value.snmp || {})
const upd = computed(() => so.value.updates || null)
const sum = computed(() => props.dev.sophos || {})
const watched = computed(() => new Set(props.dev.watched_names || []))
const backup = computed(() => api.value.backup || null)
const DAYS = { Monday: 'Mo', Tuesday: 'Di', Wednesday: 'Mi', Thursday: 'Do', Friday: 'Fr', Saturday: 'Sa', Sunday: 'So' }
const FREQ = { Daily: 'täglich', Weekly: 'wöchentlich', Monthly: 'monatlich' }
const backupText = b => [FREQ[b.frequency] || b.frequency, b.frequency === 'Weekly' && b.day ? DAYS[b.day] || b.day : null,
  b.frequency === 'Monthly' && b.date ? `am ${b.date}.` : null, b.time].filter(Boolean).join(' ')
const WIDE = ['rules', 'nat', 'certs']  // wide tables: tab card spans the full width, right column moves below
// same rule as SophosRules: expired/expiring (21 d)/wrong domain/unreachable/untrusted
const certIssues = computed(() => ((so.value.certs || {}).results || []).filter(r => r.error || r.days <= 21 || r.domain_ok === false
  || (r.trusted === false && !r.self_signed)).length)
const BACKUP_MODE = { Mail: 'per E-Mail an', FTP: 'per FTP an', Local: 'lokal' }
const tab = ref('interfaces')
const hours = ref(24)
const history = ref([])
const events = ref([])
const busy = ref('')

async function loadExtras() {
  history.value = await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)
  events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`)
}
onMounted(loadExtras)
watch(hours, loadExtras)
const off = on('alert', loadExtras)
onBeforeUnmount(off)

async function refresh() {
  busy.value = 'poll'
  try { await post(`/network/devices/${props.dev.id}/poll`); emit('changed'); await loadExtras() } finally { busy.value = '' }
}

// interfaces: API link data + live traffic from SNMP (ifName == API hardware name, e.g. Port1.200)
const snmpPorts = computed(() => Object.fromEntries((props.dev.snapshot?.ports || []).map(p => [p.name, p])))
const interfaces = computed(() => (api.value.interfaces || []).map(i => ({ ...i, snmp: snmpPorts.value[i.hardware] }))
  .sort((a, b) => (b.connected - a.connected) || a.hardware.localeCompare(b.hardware, undefined, { numeric: true })))
const wan = computed(() => interfaces.value.find(i => (i.zone || '').toUpperCase() === 'WAN'))

// API and SNMP report partly the same services under different names -> one label each
const SVC_LABEL = { AntiSpam: 'Anti-Spam', AntiVirus: 'Anti-Virus', Authentication: 'Authentifizierung', DHCPServer: 'DHCP-Server',
  DNSServer: 'DNS-Server', DNS: 'DNS-Server', IPS: 'IPS', WebProxy: 'Web-Proxy', HTTP: 'Web-Proxy', WAF: 'Web Application Firewall',
  Apache: 'Web Application Firewall', DHCPv6Server: 'DHCPv6', RouterAdvertisementService: 'Router Advertisement' }
const services = computed(() => {
  const byName = new Map()
  for (const s of api.value.services || []) {
    const name = SVC_LABEL[s.name] || s.name
    byName.set(name, { name, ok: s.status === 'RUNNING', off: s.status === 'UNREGISTERED', state: s.status })
  }
  for (const s of fw.value.services || []) {
    const name = SVC_LABEL[s.name] || s.name
    if (['untouched', 'unregistered'].includes(s.state) || byName.has(name)) continue
    byName.set(name, { name, ok: s.state === 'running', off: s.state === 'stopped', state: s.state })
  }
  const rank = s => (s.ok ? 1 : s.off ? 2 : 0)  // problems first, disabled last
  return [...byName.values()].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
})
const servicesOk = computed(() => services.value.filter(s => s.ok).length)
const servicesActive = computed(() => services.value.filter(s => !s.off).length)

const licenses = computed(() => (fw.value.licenses || []).map(l => ({ ...l, days: daysUntil(l.expires) })))
function licState(l) {
  if (l.status === 'abgelaufen' || (l.days != null && l.days < 0)) return ['crit', 'abgelaufen']
  if (l.status === 'nicht abonniert' || l.status === 'keine') return ['', 'nicht abonniert']
  if (l.unlimited) return ['ok', 'unbegrenzt']
  if (l.days != null) return [l.days < 30 ? 'crit' : l.days < 90 ? 'warn' : 'ok', `${l.days} Tage`]
  return ['ok', l.status]
}

async function toggleWatch(name) {
  const s = new Set(props.dev.watched_names || [])
  s.has(name) ? s.delete(name) : s.add(name)
  await put(`/network/devices/${props.dev.id}/watch-names`, { names: [...s] })
  toast(s.has(name) ? `${name} wird überwacht – Alarm bei Link-Verlust` : `${name} nicht mehr überwacht`, 'success')
  emit('changed')
}
const uptime = computed(() => props.dev.snapshot?.system?.uptime)
const cpuHist = computed(() => history.value.filter(m => m.cpu != null || m.mem != null))
const trafficHist = computed(() => history.value.filter(m => m.in_rate != null))
const pingHist = computed(() => history.value.filter(m => m.rtt != null || m.loss != null))
</script>

<template>
  <!-- HERO -->
  <div class="card hero mb">
    <div class="hero-main">
      <div class="hero-icon" :class="dev.status">⛨</div>
      <div style="min-width:0">
        <div class="row" style="gap:10px">
          <h1 style="margin:0">{{ dev.name }}</h1>
          <span class="badge" :class="dev.status === 'online' ? 'ok' : 'crit'">{{ dev.status === 'online' ? 'online' : 'nicht erreichbar' }}</span>
          <Tag v-for="t in dev.tags" :key="t" :name="t" />
        </div>
        <div class="muted small" style="margin-top:4px">
          <strong>{{ fw.device_type || 'Sophos Firewall' }}</strong>
          <template v-if="fw.firmware"> · SFOS {{ fw.firmware }}</template>
          · {{ api.hostname || dev.address }} · <span class="mono">{{ dev.address }}</span>
          <template v-if="uptime"> · läuft seit {{ duration(uptime) }}</template>
        </div>
        <div class="row small" style="margin-top:6px">
          <span class="badge" :class="sum.api_ok ? 'ok' : 'crit'" :title="sum.api_error">XML-API {{ sum.api_ok ? '✓' : '✕' }}</span>
          <span class="badge" :class="sum.snmp_ok ? 'ok' : dev.method === 'snmp' ? 'crit' : ''" :title="sum.snmp_error">SNMP {{ sum.snmp_ok ? '✓' : dev.method === 'snmp' ? '✕' : 'aus' }}</span>
          <span class="muted">aktualisiert {{ ago(dev.last_seen) }}</span>
        </div>
      </div>
    </div>
    <div class="row">
      <RefreshButton :action="refresh" label="Aktualisieren" />
      <button v-if="can('admin')" class="primary" @click="emit('edit')">✎ Bearbeiten</button>
    </div>
  </div>

  <div v-if="dev.status === 'offline'" class="card mb" style="border-color:var(--crit)"><strong style="color:var(--crit)">Nicht erreichbar:</strong> {{ dev.last_error }}</div>
  <div v-if="sum.api_error" class="card mb" style="border-color:var(--crit)"><strong>XML-API:</strong> {{ sum.api_error }}</div>
  <div v-if="dev.method === 'snmp' && sum.snmp_error" class="card mb" style="border-color:var(--warn)"><strong>SNMP:</strong> {{ sum.snmp_error }}</div>

  <!-- UPDATE BANNER -->
  <div v-if="upd?.update_available" class="card mb banner">
    <div style="font-size:26px">⬆</div>
    <div style="flex:1">
      <strong>Firmware-Update verfügbar: SFOS {{ upd.newest.version }}</strong> (Build {{ upd.newest.build }}, veröffentlicht {{ upd.newest.released ? new Date(upd.newest.released).toLocaleDateString('de-DE') : '?' }})
      <span v-if="upd.new_major" class="badge warn">neue Hauptversion</span>
      <div class="small muted">Installiert: {{ upd.installed }} (Build {{ upd.installed_build }})
        <template v-if="upd.latest_in_line && upd.new_major && upd.latest_in_line.build > upd.installed_build"> · innerhalb {{ upd.installed.split(' ')[0] }}: {{ upd.latest_in_line.version }} (Build {{ upd.latest_in_line.build }})</template>
        · Installation auf der Sophos unter <em>Backup &amp; firmware → Firmware</em></div>
    </div>
    <a class="btn" :href="upd.newest.notes" target="_blank" rel="noopener">Release Notes ↗</a>
  </div>

  <!-- KPI -->
  <div class="grid kpis mb">
    <div class="card kpi-gauges">
      <Gauge :value="fw.cpu_percent" label="CPU" :sub="fw.cpu_cores ? `${fw.cpu_cores} Kerne` : ''" />
      <Gauge :value="fw.mem_percent" label="RAM" :sub="[fw.mem_capacity ? `${(fw.mem_capacity / 1024).toFixed(1)} GB` : '', fw.swap_percent != null ? `Swap ${fw.swap_percent}%` : ''].filter(Boolean).join(' · ')" />
      <Gauge :value="fw.disk_percent" label="Disk" :warn="80" :sub="fw.disk_capacity ? `${(fw.disk_capacity / 1024).toFixed(0)} GB` : ''" />
    </div>
    <div class="card stat"><div class="label">Links</div>
      <div class="value">{{ sum.links_up ?? '–' }}<span class="muted" style="font-size:16px"> / {{ sum.links_total ?? '–' }}</span></div>
      <div class="sub" :style="{ color: sum.watched_down?.length ? 'var(--crit)' : '' }">{{ sum.watched_down?.length ? `${sum.watched_down.join(', ')} ohne Link` : 'Interfaces & VLANs' }}</div></div>
    <div class="card stat"><div class="label">Dienste</div>
      <div class="value" :style="{ color: servicesOk < servicesActive ? 'var(--crit)' : 'var(--ok)' }">{{ servicesOk }}<span class="muted" style="font-size:16px"> / {{ servicesActive }}</span></div>
      <div class="sub">{{ servicesOk < servicesActive ? `${servicesActive - servicesOk} gestört` : 'alle aktiven laufen' }}</div></div>
    <div class="card stat"><div class="label">WAN {{ wan ? `(${wan.name})` : '' }}</div>
      <div class="value" style="font-size:18px">{{ wan?.snmp ? `↓ ${rate(wan.snmp.in_rate)}` : wan ? (wan.connected ? 'verbunden' : 'kein Link') : '–' }}</div>
      <div class="sub">{{ wan?.snmp ? `↑ ${rate(wan.snmp.out_rate)}` : '' }}{{ dev.method === 'ping' ? `Ping ${ms(dev.rtt)}` : '' }}</div></div>
    <div class="card stat"><div class="label">Sitzungen / HA</div>
      <div class="value" style="font-size:20px">{{ fw.live_users ?? '–' }} <span class="muted" style="font-size:13px">Live-User</span></div>
      <div class="sub">HA: {{ fw.ha_enabled === 1 ? `${fw.ha_state_txt} · Peer ${fw.ha_peer_state_txt}` : 'nicht verwendet' }}</div></div>
  </div>

  <div v-if="events.length" class="card mb" style="border-color: color-mix(in srgb, var(--crit) 50%, transparent)">
    <h2>Offene Alarme ({{ events.length }})</h2>
    <div v-for="e in events" :key="e.id" class="row" style="padding:3px 0"><span class="badge" :class="e.severity">{{ e.severity }}</span> {{ e.message }} <span class="muted small">{{ ago(e.started) }}</span></div>
  </div>

  <!-- MAIN GRID -->
  <div class="grid main-grid mb">
    <div class="card" :class="{ wide: WIDE.includes(tab) }">
      <div class="tabs wrap" style="margin-bottom:10px">
        <button :class="{ active: tab === 'interfaces' }" @click="tab = 'interfaces'">Interfaces ({{ interfaces.length }})</button>
        <button :class="{ active: tab === 'vpn' }" @click="tab = 'vpn'">VPN ({{ sum.vpn_total || 0 }})</button>
        <button :class="{ active: tab === 'routing' }" @click="tab = 'routing'">Routing, DHCP &amp; DNS</button>
        <button :class="{ active: tab === 'rules' }" @click="tab = 'rules'">Firewall-Regeln ({{ (api.rules || []).length }})</button>
        <button :class="{ active: tab === 'nat' }" @click="tab = 'nat'">NAT-Regeln ({{ (api.nat || []).length }})</button>
        <button :class="{ active: tab === 'certs' }" @click="tab = 'certs'">Zertifikate ({{ (api.certificates || []).length }})
          <span v-if="certIssues" class="badge warn small">{{ certIssues }}</span></button>
        <button :class="{ active: tab === 'config' }" @click="tab = 'config'">Konfiguration</button>
      </div>

      <SophosRules v-if="WIDE.includes(tab)" :api="api" :certs="so.certs" :view="tab" />

      <div v-if="tab === 'interfaces'" class="table-wrap">
        <table>
          <thead><tr><th></th><th>Interface</th><th>Zone</th><th>IP-Adresse</th><th>Angeschlossen</th><th>Link</th><th class="right">↓ / ↑</th></tr></thead>
          <tr v-for="i in interfaces" :key="i.name" :style="{ opacity: i.connected || watched.has(i.name) ? 1 : .55 }">
            <td style="width:28px"><button v-if="can('operator')" class="ghost sm" :title="watched.has(i.name) ? 'Überwachung beenden' : 'Link überwachen (Alarm bei Ausfall)'"
              @click="toggleWatch(i.name)">{{ watched.has(i.name) ? '★' : '☆' }}</button></td>
            <td><span class="dot" :class="i.connected ? 'ok' : watched.has(i.name) ? 'crit' : ''"></span> <strong>{{ i.name }}</strong>
              <div class="muted small mono">{{ i.hardware }}</div></td>
            <td><span v-if="i.zone" class="tag">{{ i.zone }}</span></td>
            <td class="mono small">{{ i.ip || '–' }}</td>
            <td class="small"><template v-if="cableable(i)"><PortTarget :t="linkOf(i)?.target" :label="linkOf(i)?.label" />
              <button v-if="can('operator')" class="ghost sm" @click="emit('link', { name: i.hardware || i.name, lldp: null })">{{ linkOf(i) ? '✎' : '＋' }}</button></template></td>
            <td class="small nowrap">{{ i.connected ? `${speed(i.speed)} ${i.duplex === 'half' ? 'HALF' : ''}` : 'kein Link' }}</td>
            <td class="mono small right nowrap">{{ i.snmp ? `${rate(i.snmp.in_rate)} / ${rate(i.snmp.out_rate)}` : '–' }}</td>
          </tr>
        </table>
        <p class="hint">★ überwachte Interfaces lösen bei Link-Verlust den Alarm „Überwachter Port down“ aus – z.B. für den WAN-Anschluss.</p>
      </div>

      <div v-if="tab === 'vpn'">
        <table v-if="(fw.ipsec || []).length">
          <thead><tr><th>IPsec-Verbindung</th><th>Status</th><th>Aktive Tunnel</th></tr></thead>
          <tr v-for="t in fw.ipsec" :key="t.name"><td>{{ t.name }}</td><td><span class="badge" :class="t.status === 'aktiv' ? 'ok' : t.status === 'inaktiv' ? 'crit' : 'warn'">{{ t.status }}</span></td><td>{{ t.active_tunnels ?? '–' }}</td></tr>
        </table>
        <table v-else-if="(api.vpn || []).length">
          <thead><tr><th>IPsec-Verbindung</th><th>Typ</th><th>Gegenstelle</th><th>Status</th></tr></thead>
          <tr v-for="t in api.vpn" :key="t.name"><td>{{ t.name }}</td><td>{{ t.type }}</td><td>{{ t.gateway }}</td><td>{{ t.status }}</td></tr>
        </table>
        <p v-else class="empty">Keine IPsec-Verbindungen konfiguriert.</p>
      </div>

      <div v-if="tab === 'routing'" class="grid g2">
        <div><h3>Gateways</h3>
          <table class="small"><tr v-for="g in api.gateways" :key="g.name"><td>{{ g.name }}</td><td class="mono">{{ g.ip }}</td><td>{{ g.type }}</td></tr></table>
          <h3 class="mt">SD-WAN</h3>
          <table class="small"><tr v-for="p in api.sdwan" :key="p.name"><td>{{ p.name }}</td><td>{{ p.strategy }}</td><td>{{ p.gateways.join(', ') }}</td></tr></table></div>
        <div><h3>DHCP-Server</h3>
          <table class="small"><tr v-for="x in api.dhcp" :key="x.name"><td>{{ x.name }}</td><td class="mono">{{ x.range }}</td>
            <td><span class="badge" :class="x.enabled ? 'ok' : ''">{{ x.enabled ? 'aktiv' : 'aus' }}</span></td></tr></table>
          <template v-if="api.dns"><h3 class="mt">DNS-Server</h3>
            <table class="small">
              <tr v-for="f in ['ipv4', 'ipv6']" :key="f"><td class="muted">{{ f === 'ipv4' ? 'IPv4' : 'IPv6' }}</td>
                <td class="mono">{{ api.dns[f].servers.join(', ') || '–' }}</td><td class="muted">{{ api.dns[f].mode === 'Static' ? 'statisch' : api.dns[f].mode }}</td></tr>
              <tr><td class="muted">Abfrage</td><td colspan="2">{{ { ChooseIPv4DNSServerOverIPv6: 'IPv4-Server bevorzugt', ChooseIPv6DNSServerOverIPv4: 'IPv6-Server bevorzugt',
                ChooseIPv4DNSServerOnly: 'nur IPv4-Server', ChooseIPv6DNSServerOnly: 'nur IPv6-Server' }[api.dns.query] || api.dns.query }}</td></tr>
            </table></template></div>
        <div v-if="api.dns?.hosts?.length" style="grid-column: 1 / -1"><h3>DNS-Host-Einträge ({{ api.dns.hosts.length }})</h3>
          <div class="table-wrap"><table class="small">
            <thead><tr><th>Hostname</th><th>Adresse</th><th>TTL</th><th>Optionen</th></tr></thead>
            <tr v-for="h in api.dns.hosts" :key="h.name"><td class="mono">{{ h.name }}</td><td class="mono">{{ h.addresses.join(', ') }}</td><td>{{ h.ttl }}</td>
              <td><span v-if="h.reverse" class="badge small">Reverse-DNS</span> <span v-if="h.wan" class="badge warn small">im WAN veröffentlicht</span></td></tr>
          </table></div></div>
      </div>

      <div v-if="tab === 'config'">
        <div class="grid" style="grid-template-columns: repeat(auto-fill, minmax(130px, 1fr))">
          <div v-for="(label, key) in { firewall_rules: 'Firewall-Regeln', nat_rules: 'NAT-Regeln', zones: 'Zonen', ip_hosts: 'IP-Hosts',
            web_policies: 'Web-Richtlinien', ips_policies: 'IPS-Richtlinien', users: 'Benutzer', access_points: 'Access Points' }" :key="key" class="mini">
            <div class="muted small">{{ label }}</div><div style="font-size:20px;font-weight:600">{{ api.counts?.[key] ?? '–' }}</div>
            <div v-if="key === 'firewall_rules'" class="small muted">{{ api.counts?.firewall_rules_enabled }} aktiv</div></div>
        </div>
        <table class="small mt">
          <tr><td class="muted">Webadmin</td><td>{{ api.webadmin_cert }} · Port {{ api.webadmin_port }}</td></tr>
          <tr><td class="muted">SNMP-Agent</td><td>{{ api.snmp_agent ? 'aktiv' : 'deaktiviert' }}</td></tr>
          <tr><td class="muted">AppKey / Seriennr.</td><td class="mono">{{ fw.appkey || '–' }}</td></tr>
          <tr><td class="muted">API-Version</td><td>{{ api.api_version }}</td></tr>
        </table>
      </div>
    </div>

    <!-- RIGHT COLUMN -->
    <div class="col" style="gap:16px">
      <div class="card">
        <h2>Sicherheit &amp; Updates</h2>
        <table class="small">
          <tr><td class="muted">Firmware</td><td>
            <span v-if="upd?.update_available" class="badge warn">Update: {{ upd.newest.version }}</span>
            <span v-else-if="upd?.source_ok" class="badge ok">aktuell</span>
            <span v-else class="muted">{{ fw.firmware ? 'Prüfung ausstehend' : 'benötigt SNMP' }}</span></td></tr>
          <tr><td class="muted">Hotfixes</td><td><span class="badge" :class="api.auto_updates?.hotfix_auto ? 'ok' : 'warn'">{{ api.auto_updates?.hotfix_auto ? 'automatisch' : 'manuell' }}</span></td></tr>
          <tr><td class="muted">Signaturen</td><td><span class="badge" :class="api.auto_updates?.pattern_auto ? 'ok' : 'warn'">{{ api.auto_updates?.pattern_auto ? `automatisch (${api.auto_updates.pattern_interval})` : 'manuell' }}</span></td></tr>
          <tr v-if="fw.ips_version"><td class="muted">IPS-Signaturen</td><td>{{ fw.ips_version }}</td></tr>
          <tr><td class="muted">Threat Protection</td><td><span class="badge" :class="api.atp?.enabled ? 'ok' : 'crit'">{{ api.atp?.enabled ? 'aktiv' : 'aus' }}</span> <span class="muted">{{ api.atp?.policy }}</span></td></tr>
          <tr v-if="backup"><td class="muted">Konfig-Backup</td><td>
            <template v-if="backup.scheduled"><span class="badge ok">{{ backupText(backup) }}</span>
              <div class="muted">{{ BACKUP_MODE[backup.mode] || backup.mode }} {{ backup.mode === 'Local' ? '' : backup.target }}{{ backup.encrypted ? ' · verschlüsselt' : '' }}</div></template>
            <span v-else class="badge warn">nicht geplant</span></td></tr>
          <tr v-if="upd?.checked"><td class="muted">Geprüft</td><td class="muted">{{ ago(new Date(upd.checked * 1000)) }}</td></tr>
        </table>
      </div>
      <div class="card">
        <h2>Dienste</h2>
        <div class="row">
          <span v-for="s in services" :key="s.name" class="badge" :class="s.ok ? 'ok' : s.off ? '' : 'crit'" :title="s.state">{{ s.name }}</span>
        </div>
      </div>
      <div class="card">
        <h2>Lizenzen</h2>
        <table v-if="licenses.length" class="small">
          <tr v-for="l in licenses" :key="l.name"><td>{{ l.name }}</td>
            <td class="right"><span class="badge" :class="licState(l)[0]">{{ licState(l)[1] }}</span></td></tr>
        </table>
        <p v-else class="muted small">Lizenzdaten kommen per SNMP.</p>
      </div>
    </div>
  </div>

  <!-- CHARTS -->
  <div class="card mb">
    <div class="row between mb"><h2 style="margin:0">Verlauf</h2>
      <select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
    <div class="grid g2">
      <div v-if="cpuHist.length"><h3>CPU / RAM</h3><MetricChart :data="cpuHist" :max="100" :format="v => v == null ? '–' : Math.round(v) + '%'"
        :series="[{ key: 'cpu', label: 'CPU', color: '#3b82f6' }, { key: 'mem', label: 'RAM', color: '#a855f7' }]" /></div>
      <div v-if="trafficHist.length"><h3>Traffic (alle Interfaces)</h3><MetricChart :data="trafficHist" :format="rate"
        :series="[{ key: 'in_rate', label: '↓', color: '#22c55e' }, { key: 'out_rate', label: '↑', color: '#38bdf8' }]" /></div>
      <div v-if="pingHist.length"><h3>Antwortzeit</h3><MetricChart :data="pingHist" :format="ms" :series="[{ key: 'rtt', label: 'Ping', color: '#3b82f6' }]" /></div>
    </div>
    <p v-if="!cpuHist.length && !trafficHist.length && !pingHist.length" class="empty">Noch keine Verlaufsdaten</p>
  </div>

  <div v-if="can('admin')" class="row"><button class="danger" @click="emit('remove')">Gerät löschen</button></div>
</template>

<style scoped>
.hero { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(120deg, color-mix(in srgb, var(--accent) 14%, var(--bg2)), var(--bg2) 60%); }
.hero-main { display: flex; gap: 16px; align-items: center; min-width: 0; }
.hero-icon { width: 56px; height: 56px; border-radius: 14px; display: grid; place-items: center; font-size: 30px; color: #fff; background: var(--muted); flex-shrink: 0; }
.hero-icon.online { background: var(--accent); }
.hero-icon.offline { background: var(--crit); }
.banner { display: flex; align-items: center; gap: 14px; border-color: color-mix(in srgb, var(--warn) 60%, transparent);
  background: color-mix(in srgb, var(--warn) 8%, var(--bg2)); }
.kpis { grid-template-columns: minmax(330px, 1.8fr) repeat(4, minmax(140px, 1fr)); }
.kpi-gauges { flex-wrap: nowrap !important; }
.kpi-gauges { display: flex; justify-content: space-around; align-items: center; gap: 6px; flex-wrap: wrap; }
.main-grid { grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr); align-items: start; }
.main-grid > .wide { grid-column: 1 / -1; }
.tabs.wrap { flex-wrap: wrap; overflow: visible; }
.tabs.wrap button { padding: 8px 10px; white-space: nowrap; }
.main-grid > .wide + .col { grid-column: 1 / -1; display: grid !important; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); align-items: start; }
.mini { border: 1px solid var(--border); border-radius: var(--radius); padding: 8px 10px; background: var(--bg); }
@media (max-width: 1200px) { .kpis { grid-template-columns: 1fr 1fr; } .main-grid { grid-template-columns: 1fr; } }
</style>
