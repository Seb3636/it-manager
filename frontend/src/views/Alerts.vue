<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import ScopeSelect from '../components/ScopeSelect.vue'
import Modal from '../components/Modal.vue'
import { can } from '../store'
import { ago, dt } from '../utils'

const tab = ref('events')
const events = ref([])
const openOnly = ref(true)
const rules = ref([])
const kinds = ref({})
const hosts = ref([])
const rule = ref(null)

async function loadEvents() { events.value = await get(`/events?open_only=${openOnly.value}`) }
async function load() {
  loadEvents()
  ;[rules.value, kinds.value, hosts.value, devices.value] = await Promise.all([get('/rules'), get('/alert-kinds'), get('/hosts'), get('/network/devices')])
}
onMounted(load)

const devices = ref([])
const THRESH = { cpu: '%', mem: '%', disk: '%', load: '', updates: 'Anzahl', cert_expiry: 'Tage', port_errors: 'Fehler pro Abfrage', ping_latency: 'ms', packet_loss: '%', fw_license: 'Tage vorher', fw_cert: 'Tage vorher', ups_load: '%', ups_runtime: 'Minuten', hv_checkpoint: 'Tage', veeam_overdue: 'Std. Karenz nach geplantem Lauf', fw_resource: '%', px_storage: '%', px_updates: 'Anzahl', flapping: 'Neustarts / 6 h', offline: 'Min. Karenz (0 = 5)' }
const DEVICE_KINDS = ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss', 'fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'fw_cert', 'fw_backup', 'px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates', 'ui_device', 'ui_firmware', 'fb_wan', 'fb_update', 'ups_power', 'ups_battery', 'ups_load', 'ups_runtime']
const NO_SCOPE = ['cert_expiry', 'cert_error', 'job_failed', 'backup_failed', 'web_vuln', 'breach_found', 'rss_keyword']
const ruleName = id => rules.value.find(r => r.id === id)?.name

function openRule(r) { rule.value = r ? { ...r, device_ids: r.device_ids || [] } : { name: '', kind: 'cpu', threshold: 90, host_ids: [], device_ids: [], tags: [], enabled: true } }
async function saveRule() {
  const r = rule.value
  r.id ? await put(`/rules/${r.id}`, r) : await post('/rules', r)
  rule.value = null
  rules.value = await get('/rules')
}
async function delRule(r) { if (confirm(`Regel ${r.name} löschen?`)) { await del(`/rules/${r.id}`); rules.value = await get('/rules') } }
async function toggleRule(r) { await put(`/rules/${r.id}`, { ...r, enabled: !r.enabled }); rules.value = await get('/rules') }

async function ack(e) { await post(`/events/${e.id}/ack`); loadEvents() }
async function removeEvent(e) { if (confirm(`Alarm „${e.message}“ endgültig aus der Liste löschen?`)) { await del(`/events/${e.id}`); loadEvents() } }
const scope = r => [...r.tags.map(t => `#${t}`), ...r.host_ids.map(id => hosts.value.find(h => h.id === id)?.name),
  ...(r.device_ids || []).map(id => devices.value.find(d => d.id === id)?.name)].filter(Boolean).join(', ') || 'alle'
const scopeKind = computed(() => rule.value && !NO_SCOPE.includes(rule.value.kind))
const deviceKind = computed(() => rule.value && DEVICE_KINDS.includes(rule.value.kind))
</script>

<template>
  <div class="page-head"><h1>Alarme</h1><div class="spacer"></div>
    <router-link to="/notifications" class="btn">Wer wird benachrichtigt? →</router-link></div>
  <div class="tabs">
    <button :class="{ active: tab === 'events' }" @click="tab = 'events'">Ereignisse</button>
    <button :class="{ active: tab === 'rules' }" @click="tab = 'rules'">Regeln ({{ rules.length }})</button>
  </div>

  <template v-if="tab === 'events'">
    <label class="check mb"><input v-model="openOnly" type="checkbox" @change="loadEvents" /> nur offene</label>
    <div class="card table-wrap"><table>
      <thead><tr><th>Schwere</th><th>Meldung</th><th>Betrifft</th><th>Regel</th><th>Beginn</th><th>Behoben</th><th></th></tr></thead>
      <tr v-for="e in events" :key="e.id" :style="{ opacity: e.resolved || e.acknowledged ? .6 : 1 }">
        <td><span class="badge" :class="e.resolved ? 'ok' : e.severity">{{ e.resolved ? 'behoben' : e.severity }}</span></td>
        <td>{{ e.message }}</td>
        <td class="small nowrap"><router-link v-if="e.target?.link" :to="e.target.link">{{ e.target.type }}: {{ e.target.name }}</router-link>
          <span v-else-if="e.target?.name" class="muted">{{ e.target.name }}</span></td>
        <td class="small muted">{{ ruleName(e.rule_id) }}</td>
        <td class="small nowrap" :title="dt(e.started)">{{ ago(e.started) }}</td>
        <td class="small nowrap">{{ dt(e.resolved) }}</td>
        <td class="right nowrap"><button v-if="!e.resolved && !e.acknowledged && can('operator')" class="sm" @click="ack(e)">Bestätigen</button>
          <button v-if="can('operator')" class="sm danger" title="Alarm löschen" @click="removeEvent(e)">✕</button></td>
      </tr>
      <tr v-if="!events.length"><td colspan="7" class="empty">Keine Ereignisse 🎉</td></tr>
    </table></div>
  </template>

  <template v-if="tab === 'rules'">
    <div class="row mb"><button v-if="can('admin')" class="primary" @click="openRule()">+ Regel</button></div>
    <p class="muted mb">Alarmregeln legen fest, <em>was</em> erkannt wird. Wer per E-Mail oder Push benachrichtigt wird, steht unter <router-link to="/notifications">Benachrichtigungen</router-link>.</p>
    <div class="card table-wrap"><table>
      <thead><tr><th>Name</th><th>Typ</th><th>Schwelle</th><th>Gilt für</th><th></th></tr></thead>
      <tr v-for="r in rules" :key="r.id" :style="{ opacity: r.enabled ? 1 : .5 }">
        <td><strong>{{ r.name }}</strong></td><td>{{ r.kind_label }}</td>
        <td>{{ THRESH[r.kind] !== undefined ? `${r.threshold} ${THRESH[r.kind]}` : '–' }}</td>
        <td class="small">{{ scope(r) }}</td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="toggleRule(r)">{{ r.enabled ? 'Aus' : 'An' }}</button>
          <button class="sm" @click="openRule(r)">Bearbeiten</button> <button class="sm danger" @click="delRule(r)">✕</button></td>
      </tr>
    </table></div>
  </template>

  <Modal v-if="rule" :title="rule.id ? 'Regel bearbeiten' : 'Neue Regel'" size="wide" @close="rule = null">
    <form class="form two" @submit.prevent="saveRule">
      <label class="field"><span>Name</span><input v-model="rule.name" required /></label>
      <label class="field"><span>Typ</span><select v-model="rule.kind"><option v-for="(l, k) in kinds" :key="k" :value="k">{{ l }}</option></select></label>
      <label v-if="rule.kind === 'check'" class="field"><span>Alarm bei</span>
        <select v-model.number="rule.threshold"><option :value="0">Warnung und Kritisch</option><option :value="1">nur Kritisch</option></select></label>
      <label v-if="THRESH[rule.kind] !== undefined" class="field"><span>Schwelle ({{ THRESH[rule.kind] || 'Wert' }})</span><input v-model.number="rule.threshold" type="number" step="any" /></label>
      <div v-if="scopeKind" class="full"><div class="hint">Einschränken auf (leer = alle {{ deviceKind ? 'Netzwerkgeräte' : 'Hosts' }}):</div>
        <ScopeSelect v-model:host-ids="rule.host_ids" v-model:device-ids="rule.device_ids" v-model:tags="rule.tags"
          :hosts="hosts" :devices="devices" :show-hosts="!deviceKind" :show-devices="deviceKind" /></div>
      <label class="check"><input v-model="rule.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="rule = null">Abbrechen</button><button class="primary" @click="saveRule">Speichern</button></template>
  </Modal>

</template>
