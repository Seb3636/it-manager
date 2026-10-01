<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post } from '../api'
import { branding } from '../branding'
import Modal from '../components/Modal.vue'
import { toast } from '../store'
import { ago, dt } from '../utils'

const tokens = ref([])
const hosts = ref([])
const newName = ref('Homepage')
const created = ref(null)
const baseUrl = ref(location.origin)
const tokenForYaml = ref('')
const kind = ref('summary')
const hostName = ref('')
const display = ref('block')
const sample = ref(null)

const FIELDS = {
  summary: [
    ['hosts', 'Hosts online', ''], ['containers', 'Container', ''], ['updates', 'Updates', 'number'], ['alerts', 'Alarme', 'number'],
    ['alerts_critical', 'Kritisch', 'number'], ['reboot_required', 'Neustart nötig', 'number'], ['certs_expiring', 'Zertifikate < 21 T', 'number'],
    ['cert_min_days', 'Nächstes Zert. (Tage)', 'number'], ['jobs_failed_24h', 'Jobs fehlgeschl. 24h', 'number'], ['jobs_running', 'Aktionen laufen', 'number'],
    ['devices', 'Netzwerkgeräte online', ''], ['devices_offline', 'Geräte offline', 'number'], ['switches', 'Switches online', ''],
    ['switch_watched_down', 'Überwachte Ports down', 'number'], ['backups', 'Backups ok', ''], ['backups_failed', 'Backups fehlgeschlagen', 'number'],
    ['backup_age_hours', 'Letztes Backup (Std.)', 'float'],
  ],
  device: [
    ['status', 'Status', ''], ['ports', 'Ports aktiv', ''], ['watched_down', 'Überwacht down', 'number'], ['in_rate', 'Traffic ↓', 'bytes', '/s'],
    ['out_rate', 'Traffic ↑', 'bytes', '/s'], ['vlans', 'VLANs', 'number'], ['rtt', 'Ping', 'float', ' ms'], ['loss', 'Verlust', 'percent'],
    ['cpu', 'CPU (Firewall)', 'percent'], ['mem', 'RAM (Firewall)', 'percent'], ['disk', 'Disk (Firewall)', 'percent'], ['links', 'Links (Firewall)', ''],
    ['services_down', 'Dienste aus', 'number'], ['license_min_days', 'Lizenz (Tage)', 'number'], ['live_users', 'Live-User', 'number'], ['firmware', 'Firmware', ''],
    ['nodes', 'Nodes (Proxmox)', ''], ['guests', 'Gäste (Proxmox)', ''], ['storage_max', 'Storage max. (Proxmox)', 'percent'], ['backups_failed', 'Backup-Fehler', 'number'],
    ['unifi_devices', 'Geräte (UniFi)', ''], ['clients', 'Clients (UniFi)', 'number'], ['firmware_updates', 'Firmware-Updates (UniFi)', 'number'],
  ],
  host: [
    ['status', 'Status', ''], ['cpu', 'CPU', 'percent'], ['mem', 'RAM', 'percent'], ['disk', 'Disk', 'percent'],
    ['containers', 'Container', ''], ['updates', 'Updates', 'number'], ['load', 'Load', 'float'], ['uptime_days', 'Uptime (Tage)', 'float'],
    ['net_rx', 'Netz ↓', 'bytes', '/s'], ['net_tx', 'Netz ↑', 'bytes', '/s'], ['failed_services', 'Dienste fehlgeschl.', 'number'],
  ],
}
const selected = ref({ summary: ['hosts', 'containers', 'updates', 'alerts'], host: ['cpu', 'mem', 'disk', 'updates'], device: ['status', 'ports', 'in_rate', 'out_rate'] })
const devices = ref([])
const deviceName = ref('')
const listKind = ref('')

async function load() {
  tokens.value = await get('/tokens')
  hosts.value = await get('/hosts')
  if (!hostName.value && hosts.value.length) hostName.value = hosts.value[0].name
  devices.value = await get('/network/devices')
  if (!deviceName.value && devices.value.length) deviceName.value = devices.value[0].name
  try { const s = await get('/settings', { silent: true }); if (s.agent_server_url || s.public_url) baseUrl.value = (s.agent_server_url || s.public_url).replace(/\/$/, '') } catch {}
}
onMounted(load)

async function create() {
  created.value = await post('/tokens', { name: newName.value })
  tokenForYaml.value = created.value.token
  tokens.value = await get('/tokens')
}
async function remove(t) {
  if (!confirm(`Token „${t.name}“ widerrufen? Widgets mit diesem Token funktionieren danach nicht mehr.`)) return
  await del(`/tokens/${t.id}`)
  tokens.value = await get('/tokens')
}
function copy(text) { navigator.clipboard?.writeText(text); toast('Kopiert') }

const endpoint = computed(() => kind.value === 'summary' ? '/api/widget/summary'
  : kind.value === 'host' ? `/api/widget/hosts/${encodeURIComponent(hostName.value)}`
  : kind.value === 'hostlist' ? '/api/widget/hosts'
  : kind.value === 'device' ? `/api/widget/devices/${encodeURIComponent(deviceName.value)}`
  : kind.value === 'devicelist' ? `/api/widget/devices${listKind.value ? `?kind=${listKind.value}` : ''}` : '/api/widget/certificates')

function toggleField(f) {
  const list = selected.value[kind.value]
  const i = list.indexOf(f)
  i >= 0 ? list.splice(i, 1) : list.push(f)
}

const yamlMode = ref('group')
const groupName = ref('Monitoring')

// Homepage services.yaml: "- Gruppe:" → "    - Dienst:" → "        eigenschaft: …" (Leerzeichen, keine Tabs)
const q = v => JSON.stringify(String(v)) // YAML double-quoted scalar, safe for ":", "#", "&" …
const yaml = computed(() => {
  const dev = devices.value.find(d => d.name === deviceName.value)
  const name = { host: hostName.value, certs: 'Zertifikate', hostlist: 'Server', device: deviceName.value, devicelist: 'Netzwerk' }[kind.value] || branding.name
  const desc = { host: 'Server', certs: 'Ablaufdaten', device: dev?.kind_label || 'Netzwerkgerät', devicelist: 'Netzwerkgeräte' }[kind.value] || 'Monitoring & Management'
  const href = kind.value === 'host' ? `${location.origin}/hosts/${hosts.value.find(h => h.name === hostName.value)?.id ?? ''}`
    : kind.value === 'device' ? `${location.origin}/network/${dev?.id ?? ''}` : kind.value === 'devicelist' ? `${location.origin}/network` : location.origin
  const L = []
  const add = (indent, text) => L.push(' '.repeat(indent) + text)
  if (yamlMode.value === 'group') add(0, `- ${q(groupName.value || 'Monitoring')}:`)
  add(4, `- ${q(name)}:`)
  add(8, 'icon: mdi-server-network')
  add(8, `href: ${q(href)}`)
  add(8, `description: ${q(desc)}`)
  add(8, 'widget:')
  add(12, 'type: customapi')
  add(12, `url: ${q(baseUrl.value + endpoint.value)}`)
  add(12, 'refreshInterval: 30000')
  add(12, 'method: GET')
  add(12, 'headers:')
  add(16, `X-API-Key: ${q(tokenForYaml.value || '<DEIN_TOKEN>')}`)
  if (['certs', 'hostlist', 'devicelist'].includes(kind.value)) {
    add(12, 'display: dynamic-list')
    add(12, 'mappings:')
    add(16, 'items: items')
    add(16, 'name: name')
    add(16, 'label: summary')
    add(16, 'limit: 10')
  } else {
    if (display.value === 'list') add(12, 'display: list')
    add(12, 'mappings:')
    FIELDS[kind.value].filter(([f]) => selected.value[kind.value].includes(f)).forEach(([f, l, fmt, suffix]) => {
      add(16, `- field: ${f}`)
      add(18, `label: ${q(l)}`)
      if (fmt) add(18, `format: ${fmt}`)
      if (suffix) add(18, `suffix: ${q(suffix)}`)
    })
  }
  return L.join('\n') + '\n'
})

async function tryIt() {
  sample.value = null
  if (!tokenForYaml.value) return toast('Erst einen Token erzeugen oder einfügen', 'error')
  const r = await fetch(endpoint.value, { headers: { 'X-API-Key': tokenForYaml.value } })
  sample.value = r.ok ? JSON.stringify(await r.json(), null, 2) : `HTTP ${r.status}: ${await r.text()}`
}
const tooMany = computed(() => display.value === 'block' && FIELDS[kind.value] && selected.value[kind.value].length > 4)
</script>

<template>
  <div class="page-head"><h1>API &amp; Widgets</h1></div>
  <p class="muted">Lesender Zugriff für Dashboards wie <a href="https://gethomepage.dev/widgets/services/customapi/" target="_blank" rel="noopener">Homepage (customapi)</a>, Home Assistant (REST-Sensor), Grafana (JSON) o.ä. Die Tokens erlauben nur das Lesen der Widget-Daten, keine Aktionen.</p>

  <div class="grid g2">
    <div class="card">
      <h2>API-Tokens</h2>
      <div class="row mb" style="flex-wrap:nowrap">
        <input v-model="newName" placeholder="Name, z.B. Homepage" />
        <button class="primary" :disabled="!newName" @click="create">Token erzeugen</button>
      </div>
      <table>
        <tr v-for="t in tokens" :key="t.id">
          <td><strong>{{ t.name }}</strong><div class="muted small mono">{{ t.prefix }}…</div></td>
          <td class="small muted">erstellt {{ dt(t.created) }} von {{ t.created_by }}</td>
          <td class="small" :title="t.last_ip">{{ t.last_used ? `zuletzt ${ago(t.last_used)}` : 'nie benutzt' }}</td>
          <td class="right"><button class="sm danger" @click="remove(t)">Widerrufen</button></td>
        </tr>
        <tr v-if="!tokens.length"><td class="empty">Noch keine Tokens</td></tr>
      </table>
    </div>

    <div class="card">
      <h2>Endpunkte</h2>
      <table class="small">
        <tr><td class="mono">GET /api/widget/summary</td><td>Gesamtübersicht (Hosts, Container, Updates, Alarme, Zertifikate)</td></tr>
        <tr><td class="mono">GET /api/widget/hosts</td><td>alle Hosts</td></tr>
        <tr><td class="mono">GET /api/widget/hosts/&lt;name|id&gt;</td><td>ein Host</td></tr>
        <tr><td class="mono">GET /api/widget/certificates</td><td>Zertifikate, sortiert nach Ablauf</td></tr>
        <tr><td class="mono">GET /api/widget/devices</td><td>Netzwerkgeräte (optional <code>?kind=switch</code>, <code>?method=ping</code>, <code>?tag=…</code>)</td></tr>
        <tr><td class="mono">GET /api/widget/devices/&lt;name|id&gt;</td><td>ein Netzwerkgerät</td></tr>
        <tr><td class="mono">GET /api/widget/alerts</td><td>offene Alarme</td></tr>
      </table>
      <p class="hint">Authentifizierung per Header <code>X-API-Key: &lt;token&gt;</code> (alternativ <code>Authorization: Bearer</code> oder <code>?key=</code>).</p>
    </div>
  </div>

  <div class="card mt">
    <h2>Homepage-Widget erstellen</h2>
    <div class="grid" style="grid-template-columns: minmax(0, 1fr) minmax(0, 1fr)">
      <div class="form">
        <label class="field"><span>Widget</span>
          <select v-model="kind"><option value="summary">Gesamtübersicht</option><option value="host">Einzelner Host</option><option value="hostlist">Alle Hosts (Liste)</option>
            <option value="device">Einzelnes Netzwerkgerät</option><option value="devicelist">Netzwerkgeräte (Liste)</option><option value="certs">Zertifikate (Liste)</option></select></label>
        <label v-if="kind === 'device'" class="field"><span>Gerät</span>
          <select v-model="deviceName"><option v-for="d in devices" :key="d.id">{{ d.name }}</option></select></label>
        <label v-if="kind === 'devicelist'" class="field"><span>Nur Typ (optional)</span>
          <select v-model="listKind"><option value="">alle</option><option v-for="k in [...new Set(devices.map(d => d.kind))]" :key="k" :value="k">{{ devices.find(d => d.kind === k)?.kind_label }}</option></select></label>
        <label v-if="kind === 'host'" class="field"><span>Host</span>
          <select v-model="hostName"><option v-for="h in hosts" :key="h.id">{{ h.name }}</option></select></label>
        <p v-if="['certs', 'hostlist', 'devicelist'].includes(kind)" class="hint">Nutzt die Anzeige <code>dynamic-list</code> (Homepage ≥ v1.0).</p>
        <div v-if="FIELDS[kind]" class="field"><span>Angezeigte Werte</span>
          <div class="row"><label v-for="[f, l] in FIELDS[kind]" :key="f" class="check badge">
            <input type="checkbox" :checked="selected[kind].includes(f)" @change="toggleField(f)" /> {{ l }}</label></div>
          <label class="check" style="margin-top:6px"><input type="checkbox" :checked="display === 'list'" @change="display = display === 'list' ? 'block' : 'list'" /> Als Liste anzeigen (für mehr als 4 Werte)</label>
          <span v-if="tooMany" class="hint" style="color:var(--warn)">Homepage zeigt im Block-Modus max. 4 Werte – Liste aktivieren.</span>
        </div>
        <label class="field"><span>URL, unter der Homepage diesen Server erreicht</span><input v-model="baseUrl" class="mono" />
          <span class="hint">Homepage ruft die API serverseitig ab – bei Docker meist die interne IP, z.B. http://192.168.250.30:8095</span></label>
        <label class="field"><span>Token für das Beispiel</span><input v-model="tokenForYaml" class="mono" placeholder="itm_…" type="password" />
          <span class="hint">Wird nicht gespeichert, nur zum Einsetzen in das YAML und für „Ausprobieren“.</span></label>
        <div class="row"><button @click="tryIt">Ausprobieren</button></div>
        <pre v-if="sample" style="max-height:240px">{{ sample }}</pre>
      </div>
      <div class="col">
        <div class="row">
          <label class="check"><input v-model="yamlMode" type="radio" value="group" /> Als neue Gruppe</label>
          <input v-if="yamlMode === 'group'" v-model="groupName" style="max-width:180px" placeholder="Gruppenname" />
          <label class="check"><input v-model="yamlMode" type="radio" value="service" /> In bestehende Gruppe einfügen</label>
        </div>
        <div class="row between"><span class="hint">{{ yamlMode === 'group'
          ? 'Ans Ende der services.yaml anhängen (ganz links beginnend).'
          : 'Direkt unter die Zeile „- Gruppenname:“ einfügen – die Einrückung (4 Leerzeichen) ist bereits enthalten.' }}</span>
          <button class="sm" @click="copy(yaml)">Kopieren</button></div>
        <pre style="max-height:520px">{{ yaml }}</pre>
      </div>
    </div>
  </div>

  <Modal v-if="created" title="Token erstellt" @close="created = null">
    <p>Der Token wird <strong>nur jetzt</strong> angezeigt. Bitte sicher ablegen:</p>
    <div class="row" style="flex-wrap:nowrap"><input :value="created.token" readonly class="mono" @focus="$event.target.select()" />
      <button class="primary" @click="copy(created.token)">Kopieren</button></div>
    <p class="hint mt">Er wurde unten im Widget-Generator bereits eingesetzt.</p>
    <template #foot><button class="primary" @click="created = null">Fertig</button></template>
  </Modal>
</template>
