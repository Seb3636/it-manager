<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import ScopeSelect from '../components/ScopeSelect.vue'
import Modal from '../components/Modal.vue'
import { can, toast } from '../store'
import { ago, dt } from '../utils'

// embed="channels": only the notification channels (used inside Integrationen)
const props = defineProps({ embed: String })
const tab = ref(props.embed || 'events')
const events = ref([])
const openOnly = ref(true)
const rules = ref([])
const channels = ref([])
const kinds = ref({})
const hosts = ref([])
const rule = ref(null)
const chan = ref(null)

async function loadEvents() { events.value = await get(`/events?open_only=${openOnly.value}`) }
async function load() {
  loadEvents()
  ;[rules.value, channels.value, kinds.value, hosts.value, devices.value] = await Promise.all([get('/rules'), get('/channels'), get('/alert-kinds'), get('/hosts'), get('/network/devices')])
}
onMounted(load)

const devices = ref([])
const THRESH = { cpu: '%', mem: '%', disk: '%', load: '', updates: 'Anzahl', cert_expiry: 'Tage', port_errors: 'Fehler pro Abfrage', ping_latency: 'ms', packet_loss: '%', fw_license: 'Tage vorher', fw_resource: '%', px_storage: '%', px_updates: 'Anzahl' }
const DEVICE_KINDS = ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss', 'fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates', 'ui_device', 'ui_firmware']
const NO_SCOPE = ['cert_expiry', 'cert_error', 'job_failed', 'backup_failed']
const ruleName = id => rules.value.find(r => r.id === id)?.name

function openRule(r) { rule.value = r ? { ...r, device_ids: r.device_ids || [] } : { name: '', kind: 'cpu', threshold: 90, host_ids: [], device_ids: [], tags: [], channel_ids: channels.value.map(c => c.id), enabled: true } }
async function saveRule() {
  const r = rule.value
  r.id ? await put(`/rules/${r.id}`, r) : await post('/rules', r)
  rule.value = null
  rules.value = await get('/rules')
}
async function delRule(r) { if (confirm(`Regel ${r.name} löschen?`)) { await del(`/rules/${r.id}`); rules.value = await get('/rules') } }
async function toggleRule(r) { await put(`/rules/${r.id}`, { ...r, enabled: !r.enabled }); rules.value = await get('/rules') }

const CHAN_TYPES = { smtp: 'E-Mail', ntfy: 'ntfy', gotify: 'Gotify', telegram: 'Telegram', webhook: 'Webhook (JSON)' }
const centralSmtp = ref('')
function openChan(c) {
  chan.value = c ? { ...c, config: { ...c.config }, secrets: {} } : { name: '', type: 'smtp', config: { to: '' }, secrets: {}, enabled: true }
  if (chan.value.type === 'smtp' && chan.value.config.own_server === undefined) chan.value.config.own_server = !!chan.value.config.server
  get('/mail/smtp', { silent: true }).then(s => (centralSmtp.value = s.server ? `${s.server}:${s.port}` : '')).catch(() => {})
}
async function saveChan() {
  const c = chan.value
  if (c.type === 'smtp' && !c.config.own_server) c.config = { to: c.config.to, own_server: false }
  c.id ? await put(`/channels/${c.id}`, c) : await post('/channels', c)
  chan.value = null
  channels.value = await get('/channels')
}
async function delChan(c) { if (confirm(`Kanal ${c.name} löschen?`)) { await del(`/channels/${c.id}`); channels.value = await get('/channels') } }
async function testChan(c) { await post(`/channels/${c.id}/test`); toast('Testnachricht gesendet', 'success') }
async function ack(e) { await post(`/events/${e.id}/ack`); loadEvents() }
const chanNames = ids => ids.map(i => channels.value.find(c => c.id === i)?.name).filter(Boolean).join(', ') || '– keine –'
const scope = r => [...r.tags.map(t => `#${t}`), ...r.host_ids.map(id => hosts.value.find(h => h.id === id)?.name),
  ...(r.device_ids || []).map(id => devices.value.find(d => d.id === id)?.name)].filter(Boolean).join(', ') || 'alle'
const scopeKind = computed(() => rule.value && !NO_SCOPE.includes(rule.value.kind))
const deviceKind = computed(() => rule.value && DEVICE_KINDS.includes(rule.value.kind))
</script>

<template>
  <template v-if="!embed">
  <div class="page-head"><h1>Alarme</h1><div class="spacer"></div>
    <router-link v-if="can('admin')" to="/integrations/channels" class="btn">⚙ Kanäle ({{ channels.length }})</router-link>
    <router-link to="/notifications" class="btn">✉ E-Mail-Empfänger festlegen</router-link></div>
  <div class="tabs">
    <button :class="{ active: tab === 'events' }" @click="tab = 'events'">Ereignisse</button>
    <button :class="{ active: tab === 'rules' }" @click="tab = 'rules'">Regeln ({{ rules.length }})</button>
  </div>
  </template>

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
        <td class="right"><button v-if="!e.resolved && !e.acknowledged && can('operator')" class="sm" @click="ack(e)">Bestätigen</button></td>
      </tr>
      <tr v-if="!events.length"><td colspan="7" class="empty">Keine Ereignisse 🎉</td></tr>
    </table></div>
  </template>

  <template v-if="tab === 'rules'">
    <div class="row mb"><button v-if="can('admin')" class="primary" @click="openRule()">+ Regel</button></div>
    <p v-if="!channels.length" class="card mb">Noch keine Benachrichtigungskanäle – Alarme werden nur hier angezeigt. <router-link to="/integrations/channels">Kanal unter Integrationen anlegen →</router-link> (für E-Mails reichen die <router-link to="/notifications">E-Mail-Empfängerregeln</router-link>)</p>
    <div class="card table-wrap"><table>
      <thead><tr><th>Name</th><th>Typ</th><th>Schwelle</th><th>Gilt für</th><th>Kanäle</th><th></th></tr></thead>
      <tr v-for="r in rules" :key="r.id" :style="{ opacity: r.enabled ? 1 : .5 }">
        <td><strong>{{ r.name }}</strong></td><td>{{ r.kind_label }}</td>
        <td>{{ THRESH[r.kind] !== undefined ? `${r.threshold} ${THRESH[r.kind]}` : '–' }}</td>
        <td class="small">{{ scope(r) }}</td><td class="small">{{ chanNames(r.channel_ids) }}</td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="toggleRule(r)">{{ r.enabled ? 'Aus' : 'An' }}</button>
          <button class="sm" @click="openRule(r)">Bearbeiten</button> <button class="sm danger" @click="delRule(r)">✕</button></td>
      </tr>
    </table></div>
  </template>

  <template v-if="tab === 'channels'">
    <div class="row mb"><button v-if="can('admin')" class="primary" @click="openChan()">+ Kanal</button></div>
    <div class="card table-wrap"><table>
      <thead><tr><th>Name</th><th>Typ</th><th>Ziel</th><th></th></tr></thead>
      <tr v-for="c in channels" :key="c.id" :style="{ opacity: c.enabled ? 1 : .5 }">
        <td><strong>{{ c.name }}</strong></td><td>{{ CHAN_TYPES[c.type] }}</td>
        <td class="small mono">{{ c.config.topic || c.config.url || c.config.to || c.config.chat_id || c.config.server }}
          <span v-if="c.type === 'smtp'" class="tag">{{ c.config.own_server ? 'eigener Server' : 'zentraler Server' }}</span></td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="testChan(c)">Test</button>
          <button class="sm" @click="openChan(c)">Bearbeiten</button> <button class="sm danger" @click="delChan(c)">✕</button></td>
      </tr>
      <tr v-if="!channels.length"><td colspan="4" class="empty">Keine Kanäle</td></tr>
    </table></div>
  </template>

  <Modal v-if="rule" :title="rule.id ? 'Regel bearbeiten' : 'Neue Regel'" size="wide" @close="rule = null">
    <form class="form two" @submit.prevent="saveRule">
      <label class="field"><span>Name</span><input v-model="rule.name" required /></label>
      <label class="field"><span>Typ</span><select v-model="rule.kind"><option v-for="(l, k) in kinds" :key="k" :value="k">{{ l }}</option></select></label>
      <label v-if="THRESH[rule.kind] !== undefined" class="field"><span>Schwelle ({{ THRESH[rule.kind] || 'Wert' }})</span><input v-model.number="rule.threshold" type="number" step="any" /></label>
      <div class="field full"><span>Benachrichtigen über</span>
        <div class="row"><label v-for="c in channels" :key="c.id" class="check badge"><input v-model="rule.channel_ids" type="checkbox" :value="c.id" /> {{ c.name }}</label></div></div>
      <div v-if="scopeKind" class="full"><div class="hint">Einschränken auf (leer = alle {{ deviceKind ? 'Netzwerkgeräte' : 'Hosts' }}):</div>
        <ScopeSelect v-model:host-ids="rule.host_ids" v-model:device-ids="rule.device_ids" v-model:tags="rule.tags"
          :hosts="hosts" :devices="devices" :show-hosts="!deviceKind" :show-devices="deviceKind" /></div>
      <label class="check"><input v-model="rule.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="rule = null">Abbrechen</button><button class="primary" @click="saveRule">Speichern</button></template>
  </Modal>

  <Modal v-if="chan" :title="chan.id ? 'Kanal bearbeiten' : 'Neuer Kanal'" @close="chan = null">
    <form class="form" @submit.prevent="saveChan">
      <label class="field"><span>Name</span><input v-model="chan.name" required /></label>
      <label class="field"><span>Typ</span><select v-model="chan.type"><option v-for="(l, k) in CHAN_TYPES" :key="k" :value="k">{{ l }}</option></select></label>
      <template v-if="chan.type === 'ntfy'">
        <label class="field"><span>Server</span><input v-model="chan.config.server" placeholder="https://ntfy.sh" /></label>
        <label class="field"><span>Topic</span><input v-model="chan.config.topic" /></label>
        <label class="field"><span>Access-Token (optional)</span><input v-model="chan.secrets.token" type="password" :placeholder="chan.secret_keys?.includes('token') ? 'gesetzt' : ''" /></label>
      </template>
      <template v-if="chan.type === 'gotify'">
        <label class="field"><span>Server</span><input v-model="chan.config.server" /></label>
        <label class="field"><span>App-Token</span><input v-model="chan.secrets.token" type="password" :placeholder="chan.secret_keys?.includes('token') ? 'gesetzt' : ''" /></label>
      </template>
      <template v-if="chan.type === 'telegram'">
        <label class="field"><span>Bot-Token</span><input v-model="chan.secrets.token" type="password" :placeholder="chan.secret_keys?.includes('token') ? 'gesetzt' : ''" /></label>
        <label class="field"><span>Chat-ID</span><input v-model="chan.config.chat_id" /></label>
      </template>
      <template v-if="chan.type === 'webhook'">
        <label class="field"><span>URL</span><input v-model="chan.config.url" /></label>
        <label class="field"><span>Authorization-Header (optional)</span><input v-model="chan.secrets.auth_header" type="password" /></label>
        <span class="hint">Sendet JSON {title, message, severity, text} – kompatibel mit vielen Chat-Webhooks (z.B. Mattermost, Rocket.Chat).</span>
      </template>
      <template v-if="chan.type === 'smtp'">
        <label class="field"><span>Empfänger (mehrere mit Komma trennen)</span><input v-model="chan.config.to" placeholder="admin@firma.de, technik@firma.de" /></label>
        <label class="check"><input v-model="chan.config.own_server" type="checkbox" /> Eigenen SMTP-Server verwenden statt des zentralen</label>
        <p v-if="!chan.config.own_server" class="hint">
          Versand über den zentralen Mailserver
          <template v-if="centralSmtp">(<span class="mono">{{ centralSmtp }}</span>)</template>
          <span v-else style="color:var(--warn)"> – noch nicht eingerichtet</span> ·
          <router-link to="/integrations/smtp">einrichten/ändern</router-link>.
          Für feinere Zuordnung (welche Meldung an welche Adresse) siehe <router-link to="/notifications">E-Mail-Benachrichtigungen</router-link>.
        </p>
      </template>
      <template v-if="chan.type === 'smtp' && chan.config.own_server">
        <label class="field"><span>SMTP-Server</span><input v-model="chan.config.server" /></label>
        <div class="form two">
          <label class="field"><span>Port</span><input v-model.number="chan.config.port" type="number" placeholder="587" /></label>
          <label class="field"><span>Sicherheit</span><select v-model="chan.config.security"><option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option><option value="none">keine</option></select></label>
        </div>
        <label class="field"><span>Benutzer</span><input v-model="chan.config.username" /></label>
        <label class="field"><span>Passwort</span><input v-model="chan.secrets.password" type="password" :placeholder="chan.secret_keys?.includes('password') ? 'gesetzt' : ''" /></label>
        <label class="field"><span>Absender</span><input v-model="chan.config.from" /></label>
      </template>
      <label class="check"><input v-model="chan.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="chan = null">Abbrechen</button><button class="primary" @click="saveChan">Speichern</button></template>
  </Modal>
</template>
