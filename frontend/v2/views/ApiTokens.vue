<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post } from '../api'
import { toast, store, customerName } from '../store'
import { branding } from '../../src/branding'
import { ago, dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const tokens = ref([])
const hosts = ref([])
const devices = ref([])
const loading = ref(true)
const newName = ref('Homepage')
const created = ref(null)
const baseUrl = ref(location.origin)
const tokenForYaml = ref('')
const kind = ref('summary')
const hostName = ref('')
const deviceName = ref('')
const listKind = ref('')
const display = ref('block')
const sample = ref(null)
const yamlMode = ref('group')
const groupName = ref('Monitoring')

// Website-Ticket-APIs (schreibend: Websites legen damit Tickets an)
const webapis = ref([])
const newApiName = ref('')
const newApiCustomer = ref('')
const createdApi = ref(null)
const ticketUrl = computed(() => baseUrl.value + '/api/webtickets')

const FIELDS = {
  summary: [['hosts', 'Hosts online', ''], ['containers', 'Container', ''], ['updates', 'Updates', 'number'], ['alerts', 'Alarme', 'number'],
    ['alerts_critical', 'Kritisch', 'number'], ['certs_expiring', 'Zertifikate < 21 T', 'number'], ['cert_min_days', 'Nächstes Zert. (Tage)', 'number'],
    ['devices', 'Netzwerkgeräte online', ''], ['devices_offline', 'Geräte offline', 'number'], ['backups', 'Backups ok', ''], ['backups_failed', 'Backups fehlgeschlagen', 'number']],
  host: [['status', 'Status', ''], ['cpu', 'CPU', 'percent'], ['mem', 'RAM', 'percent'], ['disk', 'Disk', 'percent'],
    ['containers', 'Container', ''], ['updates', 'Updates', 'number'], ['load', 'Load', 'float'], ['uptime_days', 'Uptime (Tage)', 'float'],
    ['net_rx', 'Netz ↓', 'bytes', '/s'], ['net_tx', 'Netz ↑', 'bytes', '/s'], ['failed_services', 'Dienste fehlgeschl.', 'number']],
  device: [['status', 'Status', ''], ['ports', 'Ports aktiv', ''], ['watched_down', 'Überwacht down', 'number'], ['in_rate', 'Traffic ↓', 'bytes', '/s'],
    ['out_rate', 'Traffic ↑', 'bytes', '/s'], ['rtt', 'Ping', 'float', ' ms'], ['loss', 'Verlust', 'percent'], ['cpu', 'CPU', 'percent'],
    ['mem', 'RAM', 'percent'], ['services_down', 'Dienste aus', 'number'], ['license_min_days', 'Lizenz (Tage)', 'number'], ['firmware', 'Firmware', '']],
}
const selected = ref({ summary: ['hosts', 'containers', 'updates', 'alerts'], host: ['cpu', 'mem', 'disk', 'updates'], device: ['status', 'ports', 'in_rate', 'out_rate'] })

async function load() {
  try {
    tokens.value = await get('/tokens')
    webapis.value = await get('/webticket-apis', { silent: true }).catch(() => [])
    hosts.value = await get('/hosts', { silent: true }).catch(() => [])
    if (!hostName.value && hosts.value.length) hostName.value = hosts.value[0].name
    devices.value = await get('/network/devices', { silent: true }).catch(() => [])
    if (!deviceName.value && devices.value.length) deviceName.value = devices.value[0].name
    const s = await get('/settings', { silent: true }).catch(() => null)
    if (s && (s.agent_server_url || s.public_url)) baseUrl.value = (s.agent_server_url || s.public_url).replace(/\/$/, '')
  } finally { loading.value = false }
}
onMounted(load)

async function create() {
  if (!newName.value.trim()) return
  try { created.value = await post('/tokens', { name: newName.value }); tokenForYaml.value = created.value.token; tokens.value = await get('/tokens') } catch {}
}
async function remove(t) {
  if (!confirm(`Token „${t.name}“ widerrufen? Widgets mit diesem Token funktionieren danach nicht mehr.`)) return
  try { await del(`/tokens/${t.id}`); tokens.value = await get('/tokens') } catch {}
}
function copy(text) { navigator.clipboard?.writeText(text); toast('Kopiert') }

async function createApi() {
  if (!newApiName.value.trim()) return
  try {
    createdApi.value = await post('/webticket-apis', { name: newApiName.value.trim(), customer_id: newApiCustomer.value ? Number(newApiCustomer.value) : null })
    newApiName.value = ''
    webapis.value = await get('/webticket-apis')
  } catch {}
}
async function removeApi(a) {
  if (!confirm(`Website-API „${a.name}“ löschen? Die Website kann danach keine Tickets mehr anlegen.`)) return
  try { await del(`/webticket-apis/${a.id}`); webapis.value = await get('/webticket-apis') } catch {}
}
function curlExample(token) {
  return `curl -X POST ${ticketUrl.value} \\\n`
    + `  -H "X-API-Key: ${token || '<DEIN_KEY>'}" -H "Content-Type: application/json" \\\n`
    + `  -d '{"short":"Drucker im Büro geht nicht","details":"…","wichtigkeit":"hoch","ansprechpartner":"Max Mustermann","email":"max@kunde.de"}'`
}

const endpoint = computed(() => kind.value === 'summary' ? '/api/widget/summary'
  : kind.value === 'host' ? `/api/widget/hosts/${encodeURIComponent(hostName.value)}`
  : kind.value === 'hostlist' ? '/api/widget/hosts'
  : kind.value === 'device' ? `/api/widget/devices/${encodeURIComponent(deviceName.value)}`
  : kind.value === 'devicelist' ? `/api/widget/devices${listKind.value ? `?kind=${listKind.value}` : ''}` : '/api/widget/certificates')

function toggleField(f) { const list = selected.value[kind.value]; const i = list.indexOf(f); i >= 0 ? list.splice(i, 1) : list.push(f) }

const q = v => JSON.stringify(String(v))
const yaml = computed(() => {
  const dev = devices.value.find(d => d.name === deviceName.value)
  const name = { host: hostName.value, certs: 'Zertifikate', hostlist: 'Server', device: deviceName.value, devicelist: 'Netzwerk' }[kind.value] || branding.name
  const desc = { host: 'Server', certs: 'Ablaufdaten', device: dev?.kind_label || 'Netzwerkgerät', devicelist: 'Netzwerkgeräte' }[kind.value] || 'Monitoring & Management'
  const href = kind.value === 'host' ? `${location.origin}/hosts/${hosts.value.find(h => h.name === hostName.value)?.id ?? ''}`
    : kind.value === 'device' ? `${location.origin}/network/${dev?.id ?? ''}` : kind.value === 'devicelist' ? `${location.origin}/network` : location.origin
  const L = []; const add = (i, t) => L.push(' '.repeat(i) + t)
  if (yamlMode.value === 'group') add(0, `- ${q(groupName.value || 'Monitoring')}:`)
  add(4, `- ${q(name)}:`); add(8, 'icon: mdi-server-network'); add(8, `href: ${q(href)}`); add(8, `description: ${q(desc)}`)
  add(8, 'widget:'); add(12, 'type: customapi'); add(12, `url: ${q(baseUrl.value + endpoint.value)}`); add(12, 'refreshInterval: 30000'); add(12, 'method: GET')
  add(12, 'headers:'); add(16, `X-API-Key: ${q(tokenForYaml.value || '<DEIN_TOKEN>')}`)
  if (['certs', 'hostlist', 'devicelist'].includes(kind.value)) {
    add(12, 'display: dynamic-list'); add(12, 'mappings:'); add(16, 'items: items'); add(16, 'name: name'); add(16, 'label: summary'); add(16, 'limit: 10')
  } else {
    if (display.value === 'list') add(12, 'display: list')
    add(12, 'mappings:')
    FIELDS[kind.value].filter(([f]) => selected.value[kind.value].includes(f)).forEach(([f, l, fmt, suffix]) => {
      add(16, `- field: ${f}`); add(18, `label: ${q(l)}`); if (fmt) add(18, `format: ${fmt}`); if (suffix) add(18, `suffix: ${q(suffix)}`)
    })
  }
  return L.join('\n') + '\n'
})
async function tryIt() {
  sample.value = null
  if (!tokenForYaml.value) return toast('Erst einen Token erzeugen oder einfügen', 'error')
  try {
    const r = await fetch(endpoint.value, { headers: { 'X-API-Key': tokenForYaml.value } })
    sample.value = r.ok ? JSON.stringify(await r.json(), null, 2) : `HTTP ${r.status}: ${await r.text()}`
  } catch (e) { sample.value = String(e) }
}
const tooMany = computed(() => display.value === 'block' && FIELDS[kind.value] && selected.value[kind.value].length > 4)
const deviceKinds = computed(() => [...new Set(devices.value.map(d => d.kind))])
const monitorUrl = computed(() => `${baseUrl.value}/dashboard?key=${tokenForYaml.value || '<DEIN_TOKEN>'}`)
</script>

<template>
  <div style="margin-bottom:16px">
    <h2 style="margin:0;font-size:20px">API &amp; Widgets</h2>
    <div class="muted small" style="margin-top:2px;max-width:80ch">Lesender Zugriff für Dashboards (Homepage customapi, Home Assistant, Grafana …). Tokens erlauben nur das Lesen der Widget-Daten, keine Aktionen.</div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 2" :key="i" class="skeleton" style="height:160px"></div></div>

  <template v-else>
    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); align-items:start; gap:18px">
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:16px">API-Tokens</h3>
        <div class="row" style="gap:8px;margin-bottom:10px;flex-wrap:nowrap">
          <input v-model="newName" placeholder="Name, z. B. Homepage" style="flex:1" />
          <button class="btn" :disabled="!newName" @click="create">Erzeugen</button>
        </div>
        <div class="list">
          <div v-for="t in tokens" :key="t.id" class="list-row" style="padding:9px 2px">
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ t.name }}</strong> <span class="muted mono small">{{ t.prefix }}…</span></div>
              <div class="meta muted ellipsis">erstellt {{ dt(t.created) }} · {{ t.last_used ? `zuletzt ${ago(t.last_used)}` : 'nie benutzt' }}</div>
            </div>
            <button class="btn sm ghost" style="color:var(--crit)" @click="remove(t)">Widerrufen</button>
          </div>
          <div v-if="!tokens.length" class="empty" style="padding:24px">Noch keine Tokens</div>
        </div>
      </div>

      <div class="card">
        <h3 style="margin:0 0 10px;font-size:16px">Endpunkte</h3>
        <div class="list">
          <div class="list-row" style="padding:6px 2px"><span class="mono small grow">GET /api/widget/summary</span><span class="muted small right">Gesamtübersicht</span></div>
          <div class="list-row" style="padding:6px 2px"><span class="mono small grow">GET /api/widget/hosts[/&lt;name&gt;]</span><span class="muted small right">Hosts</span></div>
          <div class="list-row" style="padding:6px 2px"><span class="mono small grow">GET /api/widget/devices[/&lt;name&gt;]</span><span class="muted small right">Netzwerkgeräte</span></div>
          <div class="list-row" style="padding:6px 2px"><span class="mono small grow">GET /api/widget/certificates</span><span class="muted small right">Zertifikate</span></div>
          <div class="list-row" style="padding:6px 2px"><span class="mono small grow">GET /api/widget/alerts</span><span class="muted small right">offene Alarme</span></div>
        </div>
        <div class="meta muted" style="margin-top:8px">Auth per Header <code>X-API-Key: &lt;token&gt;</code> (alternativ <code>Authorization: Bearer</code> oder <code>?key=</code>).</div>
      </div>
    </div>

    <div class="card" style="margin-top:18px">
      <h3 style="margin:0 0 6px;font-size:16px">Website-Ticket-APIs</h3>
      <div class="muted small" style="margin-bottom:12px;max-width:90ch">
        Schreibender Zugriff: Eine Website (z. B. ein Support-Button) legt per API-Key Tickets im Posteingang an.
        Der <strong>Name</strong> der API erscheint am Ticket als Herkunft und als „Betrifft". Tickets werden dem
        zugeordneten <strong>Kunden</strong> zugewiesen. Felder: Kurzbeschreibung, Details, Wichtigkeit,
        Ansprechpartner, Kontakt-E-Mail.
      </div>
      <div class="row" style="gap:8px;margin-bottom:10px;flex-wrap:wrap">
        <input v-model="newApiName" placeholder="Name, z. B. Website XYZ" style="flex:1;min-width:200px" />
        <select v-model="newApiCustomer" style="min-width:160px">
          <option value="">Kunde (optional)</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
        <button class="btn" :disabled="!newApiName.trim()" @click="createApi">Erzeugen</button>
      </div>
      <div class="list">
        <div v-for="a in webapis" :key="a.id" class="list-row" style="padding:9px 2px">
          <div class="grow" style="min-width:0">
            <div class="ellipsis"><strong>{{ a.name }}</strong> <span class="muted mono small">{{ a.prefix }}…</span>
              <span v-if="a.customer_id" class="badge info" style="margin-left:6px">{{ customerName(a.customer_id) }}</span></div>
            <div class="meta muted ellipsis">erstellt {{ dt(a.created) }} · {{ a.last_used ? `zuletzt ${ago(a.last_used)}` : 'nie benutzt' }}</div>
          </div>
          <button class="btn sm ghost" style="color:var(--crit)" @click="removeApi(a)">Löschen</button>
        </div>
        <div v-if="!webapis.length" class="empty" style="padding:24px">Noch keine Website-APIs</div>
      </div>
      <div class="meta muted" style="margin-top:10px">Endpunkt: <code class="mono">POST {{ ticketUrl }}</code> · Auth per Header <code>X-API-Key</code>.</div>
      <pre class="code-block" style="white-space:pre-wrap;margin-top:8px">{{ curlExample('') }}</pre>
      <div class="meta muted" style="margin-top:8px">Optional lässt sich ein Screenshot als Base64 mitschicken – Feld <code>screenshot</code> (ein Bild, mit oder ohne <code>data:</code>-Präfix) oder <code>screenshots</code> (Liste). Unterstützt: PNG, JPEG, GIF, WebP, je max. 12 MB.</div>
    </div>

    <div class="card" style="margin-top:18px">
      <h3 style="margin:0 0 6px;font-size:16px">Monitoring-Display</h3>
      <div class="muted small" style="margin-bottom:12px;max-width:90ch">
        Reiner Statusschirm unter <code>/dashboard</code> für Wand-/TV-Displays – ohne Anmeldung, per Token.
        Oben einen Token erzeugen (oder unten einfügen), diese URL am Monitor-Client im Vollbild öffnen.
        Der Schlüssel wird dort lokal gespeichert und aus der Adresszeile entfernt; jederzeit oben widerrufbar.
      </div>
      <label class="field"><span>Token</span><input v-model="tokenForYaml" class="mono" placeholder="itm_… (oben erzeugen)" type="password" /></label>
      <div class="row" style="gap:8px;flex-wrap:nowrap;margin-top:6px">
        <input :value="monitorUrl" readonly class="mono" style="flex:1" @focus="$event.target.select()" />
        <button class="btn" :disabled="!tokenForYaml" @click="copy(monitorUrl)">URL kopieren</button>
      </div>
      <div class="meta muted" style="margin-top:8px">Zeigt bewusst alle Kunden. Nur lesend – keine Aktionen möglich. Am besten über HTTPS betreiben.</div>
    </div>

    <div class="card" style="margin-top:18px">
      <h3 style="margin:0 0 12px;font-size:16px">Homepage-Widget erstellen</h3>
      <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:18px">
        <div>
          <label class="field"><span>Widget</span>
            <select v-model="kind"><option value="summary">Gesamtübersicht</option><option value="host">Einzelner Host</option><option value="hostlist">Alle Hosts (Liste)</option>
              <option value="device">Einzelnes Netzwerkgerät</option><option value="devicelist">Netzwerkgeräte (Liste)</option><option value="certs">Zertifikate (Liste)</option></select></label>
          <label v-if="kind === 'host'" class="field"><span>Host</span><select v-model="hostName"><option v-for="h in hosts" :key="h.id">{{ h.name }}</option></select></label>
          <label v-if="kind === 'device'" class="field"><span>Gerät</span><select v-model="deviceName"><option v-for="d in devices" :key="d.id">{{ d.name }}</option></select></label>
          <label v-if="kind === 'devicelist'" class="field"><span>Nur Typ (optional)</span>
            <select v-model="listKind"><option value="">alle</option><option v-for="k in deviceKinds" :key="k" :value="k">{{ devices.find(d => d.kind === k)?.kind_label }}</option></select></label>
          <div v-if="FIELDS[kind]" class="field"><span>Angezeigte Werte</span>
            <div class="row wrap" style="gap:5px">
              <label v-for="[f, l] in FIELDS[kind]" :key="f" class="badge link" :class="{ ok: selected[kind].includes(f) }" style="cursor:pointer">
                <input type="checkbox" :checked="selected[kind].includes(f)" style="display:none" @change="toggleField(f)" /> {{ l }}</label>
            </div>
            <label class="row" style="gap:6px;margin-top:8px"><input type="checkbox" :checked="display === 'list'" style="width:auto" @change="display = display === 'list' ? 'block' : 'list'" /> <span class="small">Als Liste (mehr als 4 Werte)</span></label>
            <div v-if="tooMany" class="meta" style="color:var(--warn);margin-top:4px">Homepage zeigt im Block-Modus max. 4 Werte – Liste aktivieren.</div>
          </div>
          <label class="field"><span>URL, unter der Homepage den Server erreicht</span><input v-model="baseUrl" class="mono" /></label>
          <label class="field"><span>Token für das Beispiel</span><input v-model="tokenForYaml" class="mono" placeholder="itm_…" type="password" /></label>
          <div class="row"><button class="btn ghost" @click="tryIt">Ausprobieren</button></div>
          <pre v-if="sample" class="code-block" style="max-height:240px;white-space:pre-wrap;margin-top:10px">{{ sample }}</pre>
        </div>
        <div>
          <div class="row wrap" style="gap:10px;margin-bottom:6px">
            <label class="row" style="gap:5px"><input v-model="yamlMode" type="radio" value="group" style="width:auto" /> <span class="small">neue Gruppe</span></label>
            <input v-if="yamlMode === 'group'" v-model="groupName" style="max-width:160px" placeholder="Gruppenname" />
            <label class="row" style="gap:5px"><input v-model="yamlMode" type="radio" value="service" style="width:auto" /> <span class="small">in Gruppe einfügen</span></label>
            <button class="btn sm ghost right" @click="copy(yaml)">Kopieren</button>
          </div>
          <pre class="code-block" style="max-height:520px;white-space:pre;overflow:auto">{{ yaml }}</pre>
        </div>
      </div>
    </div>
  </template>

  <Modal v-if="created" title="Token erstellt" @close="created = null">
    <p style="margin:0">Der Token wird <strong>nur jetzt</strong> angezeigt. Bitte sicher ablegen:</p>
    <div class="row" style="gap:8px;flex-wrap:nowrap"><input :value="created.token" readonly class="mono" style="flex:1" @focus="$event.target.select()" />
      <button class="btn" @click="copy(created.token)">Kopieren</button></div>
    <p class="muted small" style="margin:0">Er wurde im Widget-Generator bereits eingesetzt.</p>
    <template #foot><button class="btn" @click="created = null">Fertig</button></template>
  </Modal>

  <Modal v-if="createdApi" :title="`API „${createdApi.name}“ erstellt`" @close="createdApi = null">
    <p style="margin:0">Der API-Key wird <strong>nur jetzt</strong> angezeigt. Bitte sicher ablegen und in der Website hinterlegen:</p>
    <div class="row" style="gap:8px;flex-wrap:nowrap"><input :value="createdApi.token" readonly class="mono" style="flex:1" @focus="$event.target.select()" />
      <button class="btn" @click="copy(createdApi.token)">Kopieren</button></div>
    <p class="muted small" style="margin:8px 0 4px">Beispiel-Aufruf:</p>
    <pre class="code-block" style="white-space:pre-wrap;margin:0">{{ curlExample(createdApi.token) }}</pre>
    <template #foot><button class="btn" @click="createdApi = null">Fertig</button></template>
  </Modal>
</template>
