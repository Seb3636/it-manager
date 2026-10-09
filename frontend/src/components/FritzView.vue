<script setup>
import RefreshButton from './RefreshButton.vue'
import Tag from './Tag.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, byIp, bytes, duration, ms, rate } from '../utils'
import MetricChart from './MetricChart.vue'
import AddPingDevice from './AddPingDevice.vue'

const props = defineProps({ dev: Object, links: Object })
const emit = defineEmits(['changed', 'edit', 'remove', 'link'])

const fb = computed(() => props.dev.snapshot?.fritzbox || {})
const api = computed(() => fb.value.api || {})
const wan = computed(() => api.value.wan || {})
const dsl = computed(() => api.value.dsl)
const upd = computed(() => api.value.update || {})
const tab = ref('hosts')
// control (reboot, WLAN, WPS, WOL, switches) – only when enabled in the device settings
const control = computed(() => !!props.dev.integration_config?.control)
const lan = computed(() => api.value.lan || null)
const storage = computed(() => api.value.storage || null)
const busyAct = ref('')
async function act(action, params = {}, confirmText = null) {
  if (confirmText && !confirm(confirmText)) return
  busyAct.value = `${action}:${params.wlan || params.mac || params.ain || ''}`
  try {
    const r = await post(`/network/devices/${props.dev.id}/fritzbox/action`, { action, ...params })
    toast(r.message, 'success')
    emit('changed')
  } finally { busyAct.value = '' }
}
const isBusy = (action, key = '') => busyAct.value === `${action}:${key}`
const portRate = kbit => kbit ? (kbit >= 1e6 ? `${(kbit / 1e6).toLocaleString('de-DE')} Gbit/s` : `${Math.round(kbit / 1e3)} Mbit/s`) : '–'
const WPS_STATUS = { off: 'aus', inprogress: 'läuft', success: 'erfolgreich', err_common: '–', err_timeout: 'Zeit abgelaufen', err_reconfig: 'Neukonfiguration', err_internal: 'Fehler', err_abort: 'abgebrochen' }
const hours = ref(24)
const history = ref([])
const events = ref([])
const hostFilter = ref('')
const onlyActive = ref(true)

async function loadExtras() {
  history.value = await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)
  events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`)
}
onMounted(loadExtras)
watch(hours, loadExtras)
const off = on('alert', loadExtras)
onBeforeUnmount(off)
async function refresh() { await post(`/network/devices/${props.dev.id}/poll`); emit('changed'); await loadExtras() }

// line usage in % of the synchronised/booked rate
const pct = (r, maxBits) => (r != null && maxBits) ? Math.min(100, Math.round(r * 8 / maxBits * 100)) : null
const downPct = computed(() => pct(wan.value.rate_down, wan.value.max_down))
const upPct = computed(() => pct(wan.value.rate_up, wan.value.max_up))
const mbit = b => b ? (b >= 1e9 ? `${(b / 1e9).toFixed(1).replace('.', ',')} Gbit/s` : `${Math.round(b / 1e6)} Mbit/s`) : '–'

const hosts = computed(() => (api.value.hosts || [])
  .filter(h => !onlyActive.value || h.active)
  .filter(h => !hostFilter.value || `${h.name} ${h.ip} ${h.mac}`.toLowerCase().includes(hostFilter.value.toLowerCase())).sort(byIp('ip')))
const activeHosts = computed(() => (api.value.hosts || []).filter(h => h.active))
const byIface = computed(() => {
  const c = { LAN: 0, WLAN: 0, other: 0 }
  for (const h of activeHosts.value) c[/802\.11|wlan/i.test(h.iface) ? 'WLAN' : /ethernet|lan/i.test(h.iface) ? 'LAN' : 'other']++
  return c
})
const ifaceLabel = i => /802\.11|wlan/i.test(i) ? 'WLAN' : /ethernet/i.test(i) ? 'LAN' : i || '–'
const wlans = computed(() => api.value.wlans || [])
const wlanClients = computed(() => wlans.value.reduce((a, w) => a + (w.clients || 0), 0))
const smarthome = computed(() => api.value.smarthome || [])
const logLines = computed(() => (api.value.log || []).map(l => {
  const m = l.match(/^(\d\d\.\d\d\.\d\d \d\d:\d\d:\d\d) (.*)$/)
  return m ? { ts: m[1], text: m[2] } : { ts: '', text: l }
}))
const logClass = t => /fehl|getrennt|abbruch|nicht|error|verloren|unterbrochen/i.test(t) ? 'crit' : /anmeld|login|zugriff/i.test(t) ? 'warn' : ''
const trafficHist = computed(() => history.value.filter(m => m.in_rate != null))
const pingHist = computed(() => history.value.filter(m => m.rtt != null || m.loss != null))
</script>

<template>
  <!-- HERO -->
  <div class="card hero mb">
    <div class="hero-main">
      <div class="hero-icon" :class="dev.status">⇆</div>
      <div style="min-width:0">
        <div class="row" style="gap:10px">
          <h1 style="margin:0">{{ dev.name }}</h1>
          <span class="badge" :class="dev.status === 'online' ? 'ok' : 'crit'">{{ dev.status === 'online' ? 'online' : 'nicht erreichbar' }}</span>
          <Tag v-for="t in dev.tags" :key="t" :name="t" />
        </div>
        <div class="muted small" style="margin-top:4px">
          <strong>{{ api.model || 'FRITZ!Box' }}</strong>
          <template v-if="api.firmware"> · FRITZ!OS {{ api.firmware }}</template>
          · <span class="mono">{{ dev.address }}</span>
          <template v-if="api.uptime"> · läuft seit {{ duration(api.uptime) }}</template>
        </div>
        <div class="row small" style="margin-top:6px">
          <span class="badge" :class="dev.fritzbox?.api_ok ? 'ok' : 'crit'" :title="fb.api_error">TR-064 {{ dev.fritzbox?.api_ok ? '✓' : '✕' }}</span>
          <span class="muted">Ping {{ ms(dev.rtt) }} · aktualisiert {{ ago(dev.last_seen) }}</span>
        </div>
      </div>
    </div>
    <div class="row">
      <a class="btn" :href="`http://${dev.address}`" target="_blank" rel="noopener">Oberfläche ↗</a>
      <RefreshButton :action="refresh" label="Aktualisieren" />
      <button v-if="can('admin')" class="primary" @click="emit('edit')">✎ Bearbeiten</button>
    </div>
  </div>

  <div v-if="dev.status === 'offline'" class="card mb" style="border-color:var(--crit)"><strong style="color:var(--crit)">Nicht erreichbar:</strong> {{ dev.last_error }}</div>
  <div v-if="fb.api_error" class="card mb" style="border-color:var(--crit)"><strong>TR-064:</strong> {{ fb.api_error }}
    <span v-if="!api.model && can('admin')"> – <a href="#" @click.prevent="emit('edit')">Zugangsdaten eintragen</a></span></div>
  <div v-if="!fb.api && !fb.api_error" class="card mb" style="border-color:var(--info)">Noch keine Daten – Benutzer/Passwort unter
    <a href="#" @click.prevent="emit('edit')">Bearbeiten</a> eintragen.</div>

  <div v-if="upd.available" class="card mb banner">
    <div style="font-size:26px">⬆</div>
    <div style="flex:1"><strong>FRITZ!OS-Update verfügbar{{ upd.version ? `: ${upd.version}` : '' }}</strong>
      <div class="small muted">Installiert: {{ api.firmware }} · Installation in der FRITZ!Box unter <em>System → Update</em></div></div>
    <a v-if="upd.info_url" class="btn" :href="upd.info_url" target="_blank" rel="noopener">Infos ↗</a>
  </div>

  <!-- KPI -->
  <div class="grid kpis mb">
    <div class="card stat"><div class="label">Internet</div>
      <div class="value" :style="{ color: wan.connected ? 'var(--ok)' : 'var(--crit)', fontSize: '20px' }">{{ api.model ? (wan.connected ? 'verbunden' : 'getrennt') : '–' }}</div>
      <div class="sub">{{ wan.access_type || '' }}{{ wan.uptime ? ` · seit ${duration(wan.uptime)}` : '' }}</div></div>
    <div class="card stat"><div class="label">Öffentliche IP</div>
      <div class="value mono" style="font-size:16px">{{ wan.ipv4 || '–' }}</div>
      <div class="sub mono" style="overflow:hidden;text-overflow:ellipsis" :title="wan.ipv6">{{ wan.ipv6_prefix || wan.ipv6 || 'kein IPv6' }}</div></div>
    <div class="card stat"><div class="label">Download</div>
      <div class="value" style="font-size:20px">{{ rate(wan.rate_down) }}</div>
      <div class="bar"><div :style="{ width: (downPct || 0) + '%' }"></div></div>
      <div class="sub">von {{ mbit(wan.max_down) }}{{ downPct != null ? ` · ${downPct} %` : '' }}</div></div>
    <div class="card stat"><div class="label">Upload</div>
      <div class="value" style="font-size:20px">{{ rate(wan.rate_up) }}</div>
      <div class="bar"><div :style="{ width: (upPct || 0) + '%' }"></div></div>
      <div class="sub">von {{ mbit(wan.max_up) }}{{ upPct != null ? ` · ${upPct} %` : '' }}</div></div>
    <div class="card stat"><div class="label">Geräte im Netz</div>
      <div class="value">{{ activeHosts.length }}<span class="muted" style="font-size:16px"> / {{ (api.hosts || []).length }}</span></div>
      <div class="sub">LAN {{ byIface.LAN }} · WLAN {{ byIface.WLAN }}{{ byIface.other ? ` · sonst. ${byIface.other}` : '' }}</div></div>
  </div>

  <div v-if="events.length" class="card mb" style="border-color: color-mix(in srgb, var(--crit) 50%, transparent)">
    <h2>Offene Alarme ({{ events.length }})</h2>
    <div v-for="e in events" :key="e.id" class="row" style="padding:3px 0"><span class="badge" :class="e.severity">{{ e.severity }}</span> {{ e.message }} <span class="muted small">{{ ago(e.started) }}</span></div>
  </div>

  <!-- MAIN -->
  <div class="grid main-grid mb">
    <div class="card">
      <div class="tabs" style="margin-bottom:10px">
        <button :class="{ active: tab === 'hosts' }" @click="tab = 'hosts'">Geräte ({{ activeHosts.length }})</button>
        <button v-if="lan" :class="{ active: tab === 'lan' }" @click="tab = 'lan'">LAN-Ports ({{ lan.ports.filter(p => p.connected).length }}/{{ lan.ports.length }})</button>
        <button :class="{ active: tab === 'ports' }" @click="tab = 'ports'">Portfreigaben ({{ (api.port_forwards || []).length }})</button>
        <button v-if="smarthome.length" :class="{ active: tab === 'smart' }" @click="tab = 'smart'">Smart Home ({{ smarthome.length }})</button>
        <button :class="{ active: tab === 'log' }" @click="tab = 'log'">Ereignisse</button>
      </div>

      <template v-if="tab === 'hosts'">
        <div class="row mb"><input v-model="hostFilter" placeholder="Name, IP oder MAC" style="max-width:240px" />
          <label class="check"><input v-model="onlyActive" type="checkbox" /> nur aktive</label></div>
        <div class="table-wrap" style="max-height:520px;overflow:auto"><table>
          <thead><tr><th></th><th>Name</th><th>IP</th><th>MAC</th><th>Verbindung</th><th></th><th>Ping-Gerät</th><th v-if="control"></th></tr></thead>
          <tr v-for="h in hosts" :key="h.mac || h.ip" :style="{ opacity: h.active ? 1 : .5 }">
            <td><span class="dot" :class="h.active ? 'ok' : ''"></span></td>
            <td><strong>{{ h.name || '–' }}</strong></td>
            <td class="mono small">{{ h.ip || '–' }}</td>
            <td class="mono small muted">{{ h.mac }}</td>
            <td class="small nowrap">{{ ifaceLabel(h.iface) }}<span v-if="h.speed" class="muted"> · {{ h.speed }} Mbit/s</span></td>
            <td class="small nowrap"><span v-if="h.guest" class="badge small">Gast</span><span v-if="h.vpn" class="badge small">VPN</span>
              <span v-if="h.disallow || h.wan_access === 'denied'" class="badge warn small" title="Internetzugang gesperrt">gesperrt</span></td>
            <td><AddPingDevice :name="h.name" :ip="h.ip" :probe-host-id="dev.probe_host_id" :customer-id="dev.customer_id" :source="`FRITZ!Box ${dev.name}`" /></td>
            <td v-if="control" class="right"><button v-if="!h.active && h.mac" class="sm" :disabled="isBusy('wol', h.mac)" title="Wake-on-LAN"
              @click="act('wol', { mac: h.mac })">⏻ Wecken</button></td>
          </tr>
          <tr v-if="!hosts.length"><td colspan="8" class="empty">Keine Geräte</td></tr>
        </table></div>
      </template>

      <template v-if="tab === 'lan' && lan">
        <div class="table-wrap"><table>
          <thead><tr><th>Port</th><th>Status</th><th>Geschwindigkeit</th><th>Gegenstelle</th><th>Geräte dahinter</th></tr></thead>
          <tr v-for="p in lan.ports" :key="p.port" :style="{ opacity: p.connected ? 1 : .5 }">
            <td><strong>LAN {{ p.port }}</strong></td>
            <td><span class="badge" :class="p.connected ? 'ok' : ''">{{ p.connected ? 'verbunden' : 'frei' }}</span></td>
            <td class="small">{{ portRate(p.rate) }}<span v-if="p.max_rate && p.max_rate !== p.rate" class="muted"> (max. {{ portRate(p.max_rate) }})</span>
              <span v-if="p.rate && p.rate < 1e6" class="badge warn small" title="unter 1 Gbit/s – Kabel oder Gegenstelle prüfen">langsam</span></td>
            <td>{{ p.peer || p.devices[0] || '–' }}</td>
            <td class="small">{{ p.devices.length ? p.devices.join(', ') : '–' }}</td>
          </tr>
        </table></div>
        <h3 class="mt">LAN gesamt <span class="muted small">(seit Neustart, Status {{ lan.status }})</span></h3>
        <table class="small">
          <tr><td class="muted">Gesendet</td><td>{{ bytes(lan.bytes_sent) }}</td><td class="muted">{{ (lan.packets_sent || 0).toLocaleString('de-DE') }} Pakete</td></tr>
          <tr><td class="muted">Empfangen</td><td>{{ bytes(lan.bytes_received) }}</td><td class="muted">{{ (lan.packets_received || 0).toLocaleString('de-DE') }} Pakete</td></tr>
        </table>
        <p class="hint">Status und Geschwindigkeit pro Port stammen aus der Mesh-Übersicht der FRITZ!Box. Byte-Zähler liefert TR-064 nur für das LAN gesamt, nicht pro Port.</p>
      </template>

      <template v-if="tab === 'ports'">
        <table v-if="(api.port_forwards || []).length">
          <thead><tr><th>Freigabe</th><th>Protokoll</th><th>Extern</th><th>Ziel</th><th>Status</th></tr></thead>
          <tr v-for="(p, i) in api.port_forwards" :key="i" :style="{ opacity: p.enabled ? 1 : .5 }">
            <td>{{ p.name || '–' }}</td><td>{{ p.protocol }}</td><td class="mono">{{ p.external }}</td>
            <td class="mono small">{{ p.target }}:{{ p.internal_port }}</td>
            <td><span class="badge" :class="p.enabled ? 'warn' : ''">{{ p.enabled ? 'offen' : 'aus' }}</span></td>
          </tr>
        </table>
        <p v-else class="empty">Keine Portfreigaben (per UPnP/IGD oder unter Internet → Freigaben angelegt).</p>
        <p class="hint">Freigaben über „MyFRITZ!/Freigaben für Geräte“ (IPv6, Benutzer-spezifisch) zeigt die FRITZ!Box über TR-064 nicht vollständig an.</p>
      </template>

      <template v-if="tab === 'smart'">
        <table>
          <thead><tr><th>Gerät</th><th>Typ</th><th>Status</th><th>Leistung</th><th>Temperatur</th><th v-if="control"></th></tr></thead>
          <tr v-for="(s, i) in smarthome" :key="i" :style="{ opacity: s.present ? 1 : .5 }">
            <td><strong>{{ s.name }}</strong></td><td class="small muted">{{ s.product }}</td>
            <td><span v-if="!s.present" class="badge">nicht verbunden</span>
              <span v-else-if="s.switch" class="badge" :class="s.switch === 'ON' ? 'ok' : ''">{{ s.switch === 'ON' ? 'an' : 'aus' }}</span>
              <span v-else class="badge ok">verbunden</span></td>
            <td class="small">{{ s.power != null ? `${s.power.toFixed(1).replace('.', ',')} W` : '–' }}</td>
            <td class="small">{{ s.temp != null ? `${s.temp.toFixed(1).replace('.', ',')} °C` : '–' }}<span v-if="s.target" class="muted"> → {{ s.target }} °C</span></td>
            <td v-if="control" class="right nowrap"><template v-if="s.switch && s.ain && s.present">
              <button class="sm" :disabled="isBusy('switch', s.ain)" @click="act('switch', { ain: s.ain, state: s.switch === 'ON' ? 'OFF' : 'ON' }, s.switch === 'ON' ? `${s.name} ausschalten?` : null)">
                {{ s.switch === 'ON' ? 'Ausschalten' : 'Einschalten' }}</button></template></td>
          </tr>
        </table>
      </template>

      <template v-if="tab === 'log'">
        <div style="max-height:520px;overflow:auto">
          <div v-for="(l, i) in logLines" :key="i" class="small" style="padding:3px 0;border-bottom:1px solid var(--border)">
            <span class="mono muted">{{ l.ts }}</span> <span :class="logClass(l.text) ? `badge ${logClass(l.text)} small` : ''" style="white-space:normal">{{ l.text }}</span></div>
          <p v-if="!logLines.length" class="empty">Keine Einträge</p>
        </div>
      </template>
    </div>

    <!-- RIGHT -->
    <div class="col" style="gap:16px">
      <div v-if="control && api.model" class="card">
        <h2>Steuerung</h2>
        <div class="row" style="flex-wrap:wrap">
          <button :disabled="isBusy('reconnect')" @click="act('reconnect', {}, 'Internetverbindung neu aufbauen? Die Verbindung ist kurz unterbrochen, die öffentliche IP kann sich ändern.')">↻ Internet neu verbinden</button>
          <button v-if="can('admin')" class="danger" :disabled="isBusy('reboot')" @click="act('reboot', {}, `${dev.name} jetzt neu starten? Internet, WLAN und Telefonie sind 2–3 Minuten weg.`)">⏻ Neustart</button>
          <button v-if="can('admin') && upd.available" class="primary" :disabled="isBusy('update')"
            @click="act('update', {}, `FRITZ!OS ${upd.version} jetzt installieren? Die Box startet dabei neu (mehrere Minuten offline).`)">⬆ FRITZ!OS {{ upd.version }} installieren</button>
        </div>
        <p class="hint">WLAN und WPS schaltest du in der WLAN-Karte, Wake-on-LAN bei den Geräten. Alle Aktionen landen im Audit-Log.</p>
      </div>
      <div class="card">
        <h2>Internetverbindung</h2>
        <table class="small">
          <tr><td class="muted">Zugang</td><td>{{ wan.access_type || '–' }} <span class="badge small" :class="wan.linked ? 'ok' : 'crit'">{{ wan.linked ? 'Leitung synchron' : 'kein Link' }}</span></td></tr>
          <tr><td class="muted">Verbunden seit</td><td>{{ wan.uptime ? duration(wan.uptime) : '–' }}</td></tr>
          <tr><td class="muted">IPv4</td><td class="mono">{{ wan.ipv4 || '–' }}</td></tr>
          <tr><td class="muted">IPv6</td><td class="mono" style="word-break:break-all">{{ wan.ipv6 || '–' }}</td></tr>
          <tr v-if="wan.ipv6_prefix"><td class="muted">IPv6-Präfix</td><td class="mono" style="word-break:break-all">{{ wan.ipv6_prefix }}</td></tr>
          <tr><td class="muted">Leitung</td><td>↓ {{ mbit(wan.max_down) }} · ↑ {{ mbit(wan.max_up) }}</td></tr>
          <tr><td class="muted">Übertragen</td><td>↓ {{ bytes(wan.bytes_received) }} · ↑ {{ bytes(wan.bytes_sent) }}</td></tr>
        </table>
      </div>
      <div v-if="dsl" class="card">
        <h2>DSL-Leitung</h2>
        <table class="small">
          <tr><td></td><td class="muted">Empfang</td><td class="muted">Senden</td></tr>
          <tr><td class="muted">Sync</td><td>{{ mbit(dsl.down * 1000) }}</td><td>{{ mbit(dsl.up * 1000) }}</td></tr>
          <tr><td class="muted">Max. möglich</td><td>{{ mbit(dsl.down_max * 1000) }}</td><td>{{ mbit(dsl.up_max * 1000) }}</td></tr>
          <tr><td class="muted">Störabstand</td><td>{{ dsl.snr_down }} dB</td><td>{{ dsl.snr_up }} dB</td></tr>
          <tr><td class="muted">Dämpfung</td><td>{{ dsl.att_down }} dB</td><td>{{ dsl.att_up }} dB</td></tr>
        </table>
      </div>
      <div class="card">
        <h2>WLAN <span class="muted small">({{ wlanClients }} Clients)</span></h2>
        <table class="small">
          <tr v-for="w in wlans" :key="w.id" :style="{ opacity: w.enabled ? 1 : .5 }">
            <td><strong>{{ w.ssid || '–' }}</strong> <span v-if="w.guest" class="badge small">Gast</span>
              <div class="muted">{{ w.band }} · Kanal {{ w.channel || '–' }}{{ w.standard ? ` · 802.11${w.standard}` : '' }}</div></td>
            <td class="right nowrap"><span class="badge" :class="w.enabled ? 'ok' : ''">{{ w.enabled ? `${w.clients ?? 0} Clients` : 'aus' }}</span>
              <div v-if="control" class="row" style="justify-content:flex-end;gap:4px;margin-top:4px">
                <button v-if="w.enabled && !w.guest && w.wps" class="sm" :disabled="isBusy('wps', w.id)" :title="`WPS-Status: ${WPS_STATUS[w.wps.status] || w.wps.status}`"
                  @click="act('wps', { wlan: w.id, enable: w.wps.mode !== 'pbc' })">{{ w.wps.mode === 'pbc' ? 'WPS stoppen' : 'WPS' }}</button>
                <button class="sm" :disabled="isBusy('wlan', w.id)" @click="act('wlan', { wlan: w.id, enable: !w.enabled },
                  w.enabled ? `WLAN „${w.ssid}“ (${w.band}) ausschalten? Verbundene Geräte verlieren die Verbindung.` : null)">{{ w.enabled ? 'Ausschalten' : 'Einschalten' }}</button>
              </div></td>
          </tr>
          <tr v-if="!wlans.length"><td class="muted">Kein WLAN</td></tr>
        </table>
      </div>
      <div v-if="storage" class="card">
        <h2>Speicher (FRITZ!NAS)</h2>
        <table class="small">
          <tr><td class="muted">SMB (Heimnetz)</td><td><span class="badge" :class="storage.smb ? 'ok' : ''">{{ storage.smb ? 'an' : 'aus' }}</span></td></tr>
          <tr><td class="muted">FTP (Heimnetz)</td><td><span class="badge" :class="storage.ftp ? 'ok' : ''">{{ storage.ftp ? 'an' : 'aus' }}</span> <span class="muted">{{ storage.ftp_status }}</span></td></tr>
          <tr><td class="muted">FTP aus dem Internet</td><td><span class="badge" :class="storage.ftp_wan ? 'warn' : ''">{{ storage.ftp_wan ? `an (Port ${storage.ftp_wan_port}${storage.ftp_wan_ssl_only ? ', nur TLS' : ''})` : 'aus' }}</span></td></tr>
          <tr v-if="storage.nas_user != null"><td class="muted">FRITZ!NAS-Zugang</td><td>{{ storage.nas_user ? 'aktiv' : 'aus' }}</td></tr>
          <tr v-if="storage.media_server != null"><td class="muted">Mediaserver</td><td>{{ storage.media_server ? 'an' : 'aus' }}</td></tr>
        </table>
        <p class="hint">Belegung/Kapazität des USB-Speichers liefert TR-064 nicht.</p>
      </div>
      <div class="card">
        <h2>System</h2>
        <table class="small">
          <tr><td class="muted">Modell</td><td>{{ api.model || '–' }}</td></tr>
          <tr><td class="muted">FRITZ!OS</td><td>{{ api.firmware || '–' }}
            <span v-if="upd.available" class="badge warn">Update {{ upd.version }}</span><span v-else-if="api.model" class="badge ok">aktuell</span></td></tr>
          <tr><td class="muted">Seriennummer</td><td class="mono">{{ api.serial || '–' }}</td></tr>
          <tr><td class="muted">Laufzeit</td><td>{{ api.uptime ? duration(api.uptime) : '–' }}</td></tr>
        </table>
      </div>
    </div>
  </div>

  <!-- CHARTS -->
  <div class="card mb">
    <div class="row between mb"><h2 style="margin:0">Verlauf</h2>
      <select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
    <div class="grid g2">
      <div><h3>Internet-Traffic</h3><MetricChart v-if="trafficHist.length" :data="trafficHist" :format="rate"
        :series="[{ key: 'in_rate', label: '↓ Download', color: '#22c55e' }, { key: 'out_rate', label: '↑ Upload', color: '#38bdf8' }]" />
        <p v-else class="empty small">Noch keine Messwerte</p></div>
      <div><h3>Antwortzeit</h3><MetricChart v-if="pingHist.length" :data="pingHist" :format="ms"
        :series="[{ key: 'rtt', label: 'Ping', color: '#a855f7' }]" /><p v-else class="empty small">Noch keine Messwerte</p></div>
    </div>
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
.kpis { grid-template-columns: repeat(5, minmax(150px, 1fr)); }
.main-grid { grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr); align-items: start; }
.bar { height: 5px; background: var(--bg3); border-radius: 3px; overflow: hidden; margin: 6px 0 2px; }
.bar div { height: 100%; background: var(--accent); transition: width .5s; }
@media (max-width: 1200px) { .kpis { grid-template-columns: 1fr 1fr; } .main-grid { grid-template-columns: 1fr; } }
</style>
