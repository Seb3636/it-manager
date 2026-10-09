<script setup>
import CustomerSelect from '../components/CustomerSelect.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import TagInput from '../components/TagInput.vue'
import { toast } from '../store'
import { byIp, DEVICE_ICONS } from '../utils'

const targets = ref('')
const snmpCreds = ref([])
const sshCreds = ref([])
const kinds = ref({})
const snmpIds = ref([])
const tryPublic = ref(false)
const scan = ref(null)
const rows = ref([]) // results + import decisions
const busy = ref(false)
const showExisting = ref(false)
const commonTags = ref([])
const importCustomer = ref(null)
const result = ref(null)
let timer

const AS = { skip: 'nicht importieren', host: 'Host (SSH-Monitoring)', ping: 'Ping-Gerät', snmp: 'SNMP-Gerät' }

onMounted(async () => {
  ;[snmpCreds.value, sshCreds.value, kinds.value] = await Promise.all([
    get('/network/credentials'), get('/credentials'), get('/network/meta').then(m => m.kinds)])
  snmpIds.value = snmpCreds.value.map(c => c.id)
  const last = await get('/discovery/scan/latest', { silent: true }).catch(() => null)
  if (last) { targets.value = last.targets; apply(last); if (last.status === 'running') poll() }
})
onBeforeUnmount(() => clearTimeout(timer))

function apply(s) {
  scan.value = s
  const known = Object.fromEntries(rows.value.map(r => [r.ip, r]))
  rows.value = s.results.map(r => known[r.ip] || {
    ...r, sel: !r.existing && r.suggest.as !== 'skip', as: r.existing ? 'skip' : r.suggest.as, kind: r.suggest.kind,
    credential_id: r.suggest.as === 'snmp' ? r.snmp?.credential_id ?? null : sshCreds.value[0]?.id ?? null, name: r.name,
  })
}
async function poll() {
  clearTimeout(timer)
  const s = await get(`/discovery/scan/${scan.value.id}`, { silent: true }).catch(() => null)
  if (!s) return
  apply(s)
  if (s.status === 'running') timer = setTimeout(poll, 1000)
  else toast(`Scan ${s.status === 'done' ? 'fertig' : 'abgebrochen'}: ${s.found} Geräte gefunden`, 'success')
}
async function start() {
  busy.value = true
  result.value = null
  rows.value = []
  try {
    scan.value = await post('/discovery/scan', { targets: targets.value, snmp_credential_ids: snmpIds.value, try_public: tryPublic.value })
    poll()
  } finally { busy.value = false }
}
async function cancel() { await post(`/discovery/scan/${scan.value.id}/cancel`) }

const visible = computed(() => rows.value.filter(r => showExisting.value || !r.existing).sort(byIp('ip')))
const selected = computed(() => visible.value.filter(r => r.sel && r.as !== 'skip'))
const allSel = computed({ get: () => visible.value.length && visible.value.every(r => r.sel), set: v => visible.value.forEach(r => (r.sel = v)) })
const pct = computed(() => scan.value ? Math.round(scan.value.done / scan.value.total * 100) : 0)

// bulk edit for the selection
const bulk = ref({ as: '', kind: '', credential: '' })
function applyBulk() {
  for (const r of visible.value.filter(x => x.sel)) {
    if (bulk.value.as) r.as = bulk.value.as
    if (bulk.value.kind) r.kind = bulk.value.kind
    if (bulk.value.credential !== '') r.credential_id = bulk.value.credential === 'none' ? null : Number(bulk.value.credential)
  }
  bulk.value = { as: '', kind: '', credential: '' }
}
function credsFor(r) { return r.as === 'snmp' ? snmpCreds.value : sshCreds.value }
function onAs(r) {
  if (r.as === 'snmp') r.credential_id = r.snmp?.credential_id ?? snmpCreds.value[0]?.id ?? null
  else if (r.as === 'host') r.credential_id = sshCreds.value[0]?.id ?? null
}

async function doImport() {
  const items = selected.value.map(r => ({ ip: r.ip, name: r.name, as: r.as, kind: r.kind, credential_id: r.credential_id, platform: r.suggest.platform,
    description: [r.snmp?.descr, r.web?.title].filter(Boolean).join(' · ').slice(0, 300) || null }))
  if (!items.length) return
  if (!confirm(`${items.length} Einträge importieren?`)) return
  busy.value = true
  try {
    result.value = await post('/discovery/import', { items, tags: commonTags.value, customer_id: importCustomer.value })
    const done = new Set(result.value.created.map(c => c.name))
    for (const r of rows.value) if (done.has(r.name) && r.sel) { r.existing = { type: r.as === 'host' ? 'host' : 'device', name: r.name }; r.sel = false; r.as = 'skip' }
    toast(`${result.value.created.length} importiert`, 'success')
  } finally { busy.value = false }
}
const portTitle = r => r.ports.map((p, i) => `${p} ${r.port_names[i]}`).join('\n')
</script>

<template>
  <div class="page-head"><h1>Netzwerk-Scan &amp; Import</h1></div>
  <p class="muted">Durchsucht IP-Bereiche nach erreichbaren Geräten (Ping, gängige Ports, SSH-Banner, Webseiten-Titel, SNMP)
    und schlägt vor, als was sie übernommen werden. Du entscheidest pro Gerät – oder für mehrere auf einmal.</p>

  <div class="card mb">
    <div class="form two">
      <label class="field"><span>Netzwerke / Bereiche</span>
        <textarea v-model="targets" class="mono" style="min-height:62px" placeholder="192.168.1.0/24&#10;10.0.0.10-60&#10;192.168.5.20"></textarea>
        <span class="hint">CIDR, Bereiche (a.b.c.10-50) oder einzelne IPs – Komma, Leerzeichen oder Zeilen getrennt, max. 4096 Adressen.</span></label>
      <div class="field"><span>SNMP abfragen mit</span>
        <div class="row"><label v-for="c in snmpCreds" :key="c.id" class="check badge"><input v-model="snmpIds" type="checkbox" :value="c.id" /> {{ c.name }}</label>
          <label class="check badge"><input v-model="tryPublic" type="checkbox" /> Community „public“</label></div>
        <span class="hint">Geräte, die auf ein Profil antworten, werden als SNMP-Gerät mit diesem Profil vorgeschlagen.</span></div>
    </div>
    <div class="row mt">
      <button class="primary" :disabled="busy || !targets.trim() || scan?.status === 'running'" @click="start">
        <span v-if="busy" class="spin"></span>Scan starten</button>
      <template v-if="scan">
        <div style="flex:1;max-width:420px;height:8px;background:var(--bg3);border-radius:4px;overflow:hidden">
          <div :style="{ width: pct + '%', height: '100%', background: 'var(--accent)', transition: 'width .3s' }"></div></div>
        <span class="small">{{ scan.done }} / {{ scan.total }} geprüft · <strong>{{ scan.found }}</strong> gefunden</span>
        <span v-if="scan.status === 'running'" class="spin"></span>
        <button v-if="scan.status === 'running'" class="sm" @click="cancel">Abbrechen</button>
        <span v-else class="badge" :class="scan.status === 'done' ? 'ok' : 'warn'">{{ { done: 'fertig', cancelled: 'abgebrochen', error: 'Fehler' }[scan.status] }}</span>
      </template>
    </div>
  </div>

  <template v-if="rows.length">
    <div class="card mb row" style="gap:10px;flex-wrap:wrap">
      <strong class="small">Auswahl ({{ visible.filter(r => r.sel).length }}):</strong>
      <select v-model="bulk.as" style="width:auto"><option value="">Import als …</option><option v-for="(l, k) in AS" :key="k" :value="k">{{ l }}</option></select>
      <select v-model="bulk.kind" style="width:auto"><option value="">Gerätetyp …</option><option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option></select>
      <select v-model="bulk.credential" style="width:auto"><option value="">Zugang …</option><option value="none">– ohne –</option>
        <optgroup label="SSH"><option v-for="c in sshCreds" :key="'s' + c.id" :value="c.id">{{ c.name }}</option></optgroup>
        <optgroup label="SNMP"><option v-for="c in snmpCreds" :key="'n' + c.id" :value="c.id">{{ c.name }}</option></optgroup></select>
      <button class="sm" :disabled="!bulk.as && !bulk.kind && bulk.credential === ''" @click="applyBulk">Übernehmen</button>
      <div class="spacer"></div>
      <label class="check small"><input v-model="showExisting" type="checkbox" /> bereits vorhandene zeigen ({{ rows.filter(r => r.existing).length }})</label>
    </div>

    <div class="card table-wrap"><table>
      <thead><tr><th><input v-model="allSel" type="checkbox" /></th><th>IP</th><th>Name</th><th>Erkannt</th>
        <th>Import als</th><th>Typ</th><th>Zugang</th></tr></thead>
      <tr v-for="r in visible" :key="r.ip" :style="{ opacity: r.existing ? .55 : 1 }">
        <td><input v-model="r.sel" type="checkbox" :disabled="!!r.existing" /></td>
        <td class="mono small nowrap">{{ r.ip }}<div class="muted">{{ r.ping ? (r.rtt != null ? `${r.rtt} ms` : 'Ping ok') : 'kein Ping' }}</div></td>
        <td style="min-width:160px"><input v-model="r.name" :disabled="!!r.existing" />
          <div v-if="r.rdns && r.rdns !== r.name" class="muted small mono">{{ r.rdns }}</div></td>
        <td class="small" style="max-width:420px">
          <span v-if="r.existing" class="badge warn">vorhanden: {{ r.existing.type === 'host' ? 'Host' : 'Gerät' }} {{ r.existing.name }}</span>
          <span v-if="r.suggest.os" class="badge">{{ r.suggest.os }}</span>
          <span v-if="r.snmp" class="badge ok" :title="r.snmp.descr">SNMP: {{ r.snmp.credential }}</span>
          <span v-for="(n, i) in r.port_names.slice(0, 6)" :key="i" class="tag" :title="portTitle(r)">{{ n }}</span>
          <span v-if="r.ports.length > 6" class="muted" :title="portTitle(r)">+{{ r.ports.length - 6 }}</span>
          <div v-if="r.snmp?.descr" class="muted" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis" :title="r.snmp.descr">{{ r.snmp.descr }}</div>
          <div v-else-if="r.web?.title" class="muted">Web: „{{ r.web.title }}“ <span class="mono">:{{ r.web.port }}</span></div>
          <div v-if="r.ssh" class="muted mono" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{{ r.ssh }}</div>
          <div v-for="h in r.suggest.hints" :key="h" style="color:var(--info)">ℹ {{ h }}</div>
        </td>
        <td><select v-model="r.as" :disabled="!!r.existing" style="width:auto" @change="onAs(r)">
          <option v-for="(l, k) in AS" :key="k" :value="k">{{ l }}</option></select></td>
        <td><select v-if="r.as === 'ping' || r.as === 'snmp'" v-model="r.kind" style="width:auto">
          <option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option></select>
          <span v-else class="muted">–</span></td>
        <td><select v-if="r.as === 'host' || r.as === 'snmp'" v-model="r.credential_id" style="width:auto">
          <option :value="null">– ohne –</option><option v-for="c in credsFor(r)" :key="c.id" :value="c.id">{{ c.name }}</option></select>
          <span v-else class="muted">–</span></td>
      </tr>
      <tr v-if="!visible.length"><td colspan="7" class="empty">Nur bereits vorhandene Geräte gefunden.</td></tr>
    </table></div>

    <div class="card mt row" style="gap:12px;flex-wrap:wrap">
      <div style="min-width:200px"><CustomerSelect v-model="importCustomer" label="Kunde der importierten" is-new /></div>
      <div class="field" style="min-width:280px"><span>Tags für alle importierten</span><TagInput v-model="commonTags" /></div>
      <div class="spacer"></div>
      <span class="small muted">Hosts ohne SSH-Zugang werden ohne Monitoring angelegt (später unter Einstellungen ergänzen).</span>
      <button class="primary" :disabled="busy || !selected.length" @click="doImport"><span v-if="busy" class="spin"></span>{{ selected.length }} importieren</button>
    </div>
    <div v-if="result" class="card mt">
      <strong>{{ result.created.length }} importiert</strong>
      <span v-if="result.skipped.length"> · {{ result.skipped.length }} übersprungen</span>
      <span v-if="result.errors.length" style="color:var(--crit)"> · {{ result.errors.length }} Fehler</span>
      <ul v-if="result.skipped.length || result.errors.length" class="small">
        <li v-for="s in result.skipped" :key="s" class="muted">{{ s }}</li><li v-for="e in result.errors" :key="e" style="color:var(--crit)">{{ e }}</li></ul>
      <div class="row mt"><router-link to="/hosts" class="btn">Zu den Hosts</router-link><router-link to="/network" class="btn">Zu den Netzwerkgeräten</router-link></div>
    </div>
  </template>
  <p v-else-if="scan?.status === 'done'" class="card empty">Keine erreichbaren Geräte gefunden.</p>
</template>
