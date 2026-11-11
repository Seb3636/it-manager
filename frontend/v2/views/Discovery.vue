<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { store, toast } from '../store'
import { byIp, DEVICE_ICONS } from '../../src/utils'

const targets = ref('')
const snmpCreds = ref([])
const sshCreds = ref([])
const kinds = ref({})
const snmpIds = ref([])
const tryPublic = ref(false)
const scan = ref(null)
const rows = ref([])
const busy = ref(false)
const showExisting = ref(false)
const commonTags = ref([])
const importCustomer = ref(null)
const result = ref(null)
let timer

const AS = { skip: 'nicht importieren', host: 'Host (SSH)', ping: 'Ping-Gerät', snmp: 'SNMP-Gerät' }

onMounted(async () => {
  ;[snmpCreds.value, sshCreds.value, kinds.value] = await Promise.all([
    get('/network/credentials', { silent: true }).catch(() => []), get('/credentials', { silent: true }).catch(() => []), get('/network/meta').then(m => m.kinds)])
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
  busy.value = true; result.value = null; rows.value = []
  try { scan.value = await post('/discovery/scan', { targets: targets.value, snmp_credential_ids: snmpIds.value, try_public: tryPublic.value }); poll() }
  catch {} finally { busy.value = false }
}
async function cancel() { await post(`/discovery/scan/${scan.value.id}/cancel`) }

const visible = computed(() => rows.value.filter(r => showExisting.value || !r.existing).sort(byIp('ip')))
const selected = computed(() => visible.value.filter(r => r.sel && r.as !== 'skip'))
const allSel = computed({ get: () => visible.value.length && visible.value.every(r => r.sel), set: v => visible.value.forEach(r => (r.sel = v)) })
const pct = computed(() => scan.value ? Math.round(scan.value.done / scan.value.total * 100) : 0)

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
function onAs(r) { if (r.as === 'snmp') r.credential_id = r.snmp?.credential_id ?? snmpCreds.value[0]?.id ?? null; else if (r.as === 'host') r.credential_id = sshCreds.value[0]?.id ?? null }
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
  } catch {} finally { busy.value = false }
}
function addTag(e) { const v = e.target.value.trim(); if (v && !commonTags.value.includes(v)) commonTags.value.push(v); e.target.value = '' }
</script>

<template>
  <div style="margin-bottom:14px">
    <h2 style="margin:0;font-size:20px">Netzwerk-Scan & Import</h2>
    <div class="muted small" style="margin-top:2px;max-width:90ch">Durchsucht IP-Bereiche nach erreichbaren Geräten (Ping, Ports, SSH-Banner, Webseiten-Titel, SNMP) und schlägt vor, als was sie übernommen werden.</div>
  </div>

  <div class="card" style="margin-bottom:14px">
    <div class="fg2">
      <label class="field"><span>Netzwerke / Bereiche</span>
        <textarea v-model="targets" class="mono" style="width:100%;min-height:62px" placeholder="192.168.1.0/24&#10;10.0.0.10-60&#10;192.168.5.20"></textarea>
        <span class="muted small">CIDR, Bereiche (a.b.c.10-50) oder einzelne IPs – getrennt durch Komma/Leerzeichen/Zeilen, max. 4096.</span></label>
      <div class="field"><span>SNMP abfragen mit</span>
        <div class="row wrap" style="gap:5px">
          <label v-for="c in snmpCreds" :key="c.id" class="badge link" :class="{ ok: snmpIds.includes(c.id) }" style="cursor:pointer"><input v-model="snmpIds" type="checkbox" :value="c.id" style="display:none" /> {{ c.name }}</label>
          <label class="badge link" :class="{ ok: tryPublic }" style="cursor:pointer"><input v-model="tryPublic" type="checkbox" style="display:none" /> „public"</label>
        </div></div>
    </div>
    <div class="row wrap" style="margin-top:12px;gap:10px;align-items:center">
      <button class="btn" :disabled="busy || !targets.trim() || scan?.status === 'running'" @click="start"><span v-if="busy" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Scan starten</span></button>
      <template v-if="scan">
        <div style="flex:1;max-width:420px;height:8px;background:var(--surface-2);border-radius:4px;overflow:hidden"><div :style="{ width: pct + '%', height: '100%', background: 'var(--accent)', transition: 'width .3s' }"></div></div>
        <span class="small">{{ scan.done }} / {{ scan.total }} · <strong>{{ scan.found }}</strong> gefunden</span>
        <button v-if="scan.status === 'running'" class="btn sm ghost" @click="cancel">Abbrechen</button>
        <span v-else class="badge" :class="scan.status === 'done' ? 'ok' : 'warn'">{{ { done: 'fertig', cancelled: 'abgebrochen', error: 'Fehler' }[scan.status] }}</span>
      </template>
    </div>
  </div>

  <template v-if="rows.length">
    <div class="card row wrap" style="margin-bottom:12px;gap:10px;align-items:center">
      <strong class="small">Auswahl ({{ visible.filter(r => r.sel).length }}):</strong>
      <select v-model="bulk.as" style="width:auto"><option value="">Import als …</option><option v-for="(l, k) in AS" :key="k" :value="k">{{ l }}</option></select>
      <select v-model="bulk.kind" style="width:auto"><option value="">Typ …</option><option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option></select>
      <select v-model="bulk.credential" style="width:auto"><option value="">Zugang …</option><option value="none">– ohne –</option>
        <optgroup label="SSH"><option v-for="c in sshCreds" :key="'s' + c.id" :value="c.id">{{ c.name }}</option></optgroup>
        <optgroup label="SNMP"><option v-for="c in snmpCreds" :key="'n' + c.id" :value="c.id">{{ c.name }}</option></optgroup></select>
      <button class="btn sm ghost" :disabled="!bulk.as && !bulk.kind && bulk.credential === ''" @click="applyBulk">Übernehmen</button>
      <label class="row small right" style="gap:5px"><input v-model="showExisting" type="checkbox" style="width:auto" /> vorhandene zeigen ({{ rows.filter(r => r.existing).length }})</label>
    </div>

    <div class="card" style="overflow:auto"><table class="disc">
      <thead><tr><th><input v-model="allSel" type="checkbox" /></th><th>IP</th><th>Name</th><th>Erkannt</th><th>Import als</th><th>Typ</th><th>Zugang</th></tr></thead>
      <tr v-for="r in visible" :key="r.ip" :style="{ opacity: r.existing ? .55 : 1 }">
        <td><input v-model="r.sel" type="checkbox" :disabled="!!r.existing" /></td>
        <td class="mono small nowrap">{{ r.ip }}<div class="muted">{{ r.ping ? (r.rtt != null ? `${r.rtt} ms` : 'Ping ok') : 'kein Ping' }}</div></td>
        <td style="min-width:150px"><input v-model="r.name" :disabled="!!r.existing" style="width:100%" /><div v-if="r.rdns && r.rdns !== r.name" class="muted small mono">{{ r.rdns }}</div></td>
        <td class="small" style="max-width:360px">
          <span v-if="r.existing" class="badge warn">vorhanden: {{ r.existing.name }}</span>
          <span v-if="r.suggest.os" class="badge">{{ r.suggest.os }}</span>
          <span v-if="r.snmp" class="badge ok" :title="r.snmp.descr">SNMP: {{ r.snmp.credential }}</span>
          <span v-for="(n, i) in r.port_names.slice(0, 6)" :key="i" class="badge">{{ n }}</span>
          <div v-if="r.snmp?.descr" class="muted ellipsis" :title="r.snmp.descr">{{ r.snmp.descr }}</div>
          <div v-else-if="r.web?.title" class="muted">Web: „{{ r.web.title }}"</div>
        </td>
        <td><select v-model="r.as" :disabled="!!r.existing" style="width:auto" @change="onAs(r)"><option v-for="(l, k) in AS" :key="k" :value="k">{{ l }}</option></select></td>
        <td><select v-if="r.as === 'ping' || r.as === 'snmp'" v-model="r.kind" style="width:auto"><option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option></select><span v-else class="muted">–</span></td>
        <td><select v-if="r.as === 'host' || r.as === 'snmp'" v-model="r.credential_id" style="width:auto"><option :value="null">– ohne –</option><option v-for="c in credsFor(r)" :key="c.id" :value="c.id">{{ c.name }}</option></select><span v-else class="muted">–</span></td>
      </tr>
      <tr v-if="!visible.length"><td colspan="7" class="muted" style="padding:16px">Nur bereits vorhandene Geräte gefunden.</td></tr>
    </table></div>

    <div class="card row wrap" style="margin-top:12px;gap:12px;align-items:flex-end">
      <label v-if="store.customers.length" class="field" style="min-width:180px;margin:0"><span>Kunde der importierten</span>
        <select v-model="importCustomer"><option :value="null">— nicht zugeordnet —</option><option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
      <div class="field" style="min-width:240px;margin:0"><span>Tags für alle importierten</span>
        <div class="row wrap" style="gap:5px"><span v-for="(t, i) in commonTags" :key="t" class="badge">#{{ t }} <span class="link" @click="commonTags.splice(i, 1)">✕</span></span><input placeholder="+ Tag" style="width:100px" @keydown.enter.prevent="addTag" /></div></div>
      <button class="btn right" :disabled="busy || !selected.length" @click="doImport"><span v-if="busy" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>{{ selected.length }} importieren</span></button>
    </div>
    <div v-if="result" class="card" style="margin-top:12px">
      <strong>{{ result.created.length }} importiert</strong><span v-if="result.skipped.length"> · {{ result.skipped.length }} übersprungen</span><span v-if="result.errors.length" style="color:var(--crit)"> · {{ result.errors.length }} Fehler</span>
      <div class="row" style="margin-top:10px;gap:8px"><router-link to="/hosts" class="btn sm ghost">Zu den Hosts</router-link><router-link to="/network" class="btn sm ghost">Zu den Netzwerkgeräten</router-link></div>
    </div>
  </template>
  <div v-else-if="scan?.status === 'done'" class="empty">Keine erreichbaren Geräte gefunden.</div>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 760px) { .fg2 { grid-template-columns: 1fr; } }
table.disc { width: 100%; border-collapse: collapse; font-size: 13px; }
table.disc th, table.disc td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
table.disc th { color: var(--muted); font-weight: 600; font-size: 12px; }
table.disc .badge { margin: 1px 2px 1px 0; }
</style>
