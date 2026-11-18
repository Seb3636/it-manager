<script setup>
import RefreshButton from '../components/RefreshButton.vue'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import ScopeSelect from '../components/ScopeSelect.vue'
import Modal from '../components/Modal.vue'
import { can, customerName, store, toast } from '../store'
import { dt } from '../utils'

// embed="smtp": only the SMTP settings (used inside Integrationen)
const props = defineProps({ embed: String })
const route = useRoute()
const router = useRouter()
const tab = ref(props.embed || (['smtp', 'channels'].includes(route.query.tab) ? 'routes' : route.query.tab) || 'routes')
const routes = ref([])
const channels = ref([])
const kinds = ref({})
const hosts = ref([])
const devices = ref([])
const certs = ref([])
const smtp = ref(null)
const logRows = ref([])
const edit = ref(null)
const testTo = ref('')
const busy = ref('')
const recipientsText = ref('')

const SEV = { info: 'Info und höher', warning: 'Warnung und höher', critical: 'Nur kritisch' }
const HOST_KINDS = ['cpu', 'mem', 'disk', 'load', 'offline', 'service', 'container', 'updates', 'reboot', 'job_failed', 'hv_replication', 'hv_checkpoint', 'veeam_failed', 'veeam_overdue']
const CERT_KINDS = ['cert_expiry', 'cert_error']
const DEVICE_KINDS = ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss', 'fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'fw_cert', 'fw_backup', 'px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates', 'ui_device', 'ui_firmware', 'fb_wan', 'fb_update', 'ups_power', 'ups_battery', 'ups_load', 'ups_runtime']
const GROUPS = [
  ['Hosts & Systeme', ['offline', 'cpu', 'mem', 'disk', 'load', 'service', 'container', 'updates', 'reboot', 'check']],
  ['Netzwerkgeräte', ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss']],
  ['Hyper-V', ['hv_replication', 'hv_checkpoint']],
  ['Veeam', ['veeam_failed', 'veeam_overdue']],
  ['USV', ['ups_power', 'ups_battery', 'ups_load', 'ups_runtime']],
  ['Firewall (Sophos)', ['fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'fw_cert', 'fw_backup']],
  ['Proxmox VE', ['px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates']],
  ['UniFi', ['ui_device', 'ui_firmware']],
  ['FRITZ!Box', ['fb_wan', 'fb_update']],
  ['Zertifikate', ['cert_expiry', 'cert_error']],
  ['Automatisierung & Backups', ['job_failed', 'backup_failed']],
]

async function load() {
  ;[routes.value, kinds.value, hosts.value, certs.value, devices.value] = await Promise.all([
    get('/mail/routes'), get('/alert-kinds'), get('/hosts'), get('/certificates'), get('/network/devices')])
  channels.value = await get('/channels', { silent: true }).catch(() => [])
  if (can('admin')) smtp.value = { ...(await get('/mail/smtp')), password: null }
  if (can('operator')) logRows.value = await get('/mail/log')
}
onMounted(load)
async function reloadLog() { logRows.value = await get('/mail/log') }
function setTab(t) { tab.value = t; router.replace({ query: { tab: t } }) }

// ---------------------------------------------------------------- routes
function open(r) {
  edit.value = r ? JSON.parse(JSON.stringify(r)) : { name: '', recipients: [], kinds: [], host_ids: [], tags: [], cert_ids: [],
    device_ids: [], customer_ids: [], channel_ids: [], min_severity: 'warning', send_resolved: true, repeat_hours: 0, enabled: true }
  if (!edit.value.schedule) edit.value.schedule = { enabled: false, start: '07:00', end: '22:00', bypass_critical: false, digest: true }
  recipientsText.value = edit.value.recipients.join('\n')
}
const allKinds = computed(() => !edit.value?.kinds.length)
const showHostScope = computed(() => allKinds.value || edit.value.kinds.some(k => HOST_KINDS.includes(k)))
const showDeviceScope = computed(() => allKinds.value || edit.value.kinds.some(k => DEVICE_KINDS.includes(k)))
const showCertScope = computed(() => allKinds.value || edit.value.kinds.some(k => CERT_KINDS.includes(k)))
function toggleKind(k) {
  const s = new Set(edit.value.kinds)
  s.has(k) ? s.delete(k) : s.add(k)
  edit.value.kinds = [...s]
}
function toggleCert(id) {
  const s = new Set(edit.value.cert_ids)
  s.has(id) ? s.delete(id) : s.add(id)
  edit.value.cert_ids = [...s]
}
async function save() {
  edit.value.recipients = recipientsText.value.split(/[\s,;]+/).filter(Boolean)
  const r = edit.value
  r.id ? await put(`/mail/routes/${r.id}`, r) : await post('/mail/routes', r)
  edit.value = null
  toast('Regel gespeichert', 'success')
  routes.value = await get('/mail/routes')
}
async function remove(r) {
  if (!confirm(`Regel „${r.name}“ löschen?`)) return
  await del(`/mail/routes/${r.id}`)
  routes.value = await get('/mail/routes')
}
async function toggle(r) {
  await put(`/mail/routes/${r.id}`, { ...r, enabled: !r.enabled })
  routes.value = await get('/mail/routes')
}
async function sendDigest(r) {
  busy.value = `d${r.id}`
  try { await post(`/mail/routes/${r.id}/digest`); toast('Zusammenfassung gesendet (falls etwas offen ist oder behoben wurde)', 'success') }
  finally { busy.value = ''; logRows.value = await get('/mail/log') }
}
async function testRoute(r) {
  busy.value = `t${r.id}`
  try { const res = await post(`/mail/routes/${r.id}/test`); toast(`Test gesendet an ${res.sent.join(' und ')}`, 'success') }
  finally { busy.value = ''; logRows.value = await get('/mail/log') }
}
const kindText = r => (r.kinds.length ? r.kinds.map(k => kinds.value[k] || k).join(', ') : 'Alle Meldungen')
const scopeText = r => {
  const parts = [...r.tags.map(t => `#${t}`), ...r.host_ids.map(id => hosts.value.find(h => h.id === id)?.name),
    ...(r.device_ids || []).map(id => devices.value.find(d => d.id === id)?.name),
    ...r.cert_ids.map(id => certs.value.find(c => c.id === id)?.name)].filter(Boolean)
  const cust = (r.customer_ids || []).map(customerName).filter(Boolean)
  return (cust.length ? `Kunde: ${cust.join(', ')}` : '') + (cust.length && parts.length ? ' · ' : '') + (parts.length ? parts.join(', ') : cust.length ? '' : 'alle')
}
function toggleCustomer(id) {
  const l = edit.value.customer_ids ||= []
  const i = l.indexOf(id)
  i >= 0 ? l.splice(i, 1) : l.push(id)
}

// ---------------------------------------------------------------- smtp
async function saveSmtp() {
  smtp.value = { ...(await put('/mail/smtp', smtp.value)), password: null }
  toast('SMTP gespeichert', 'success')
}
async function testSmtp() {
  busy.value = 'smtp'
  try { await post('/mail/smtp/test', { to: testTo.value }); toast(`Test-Mail an ${testTo.value} gesendet`, 'success') }
  finally { busy.value = ''; logRows.value = await get('/mail/log') }
}
function preset(p) {
  const P = {
    m365: { server: 'smtp.office365.com', port: 587, security: 'starttls' },
    gmail: { server: 'smtp.gmail.com', port: 587, security: 'starttls' },
    ionos: { server: 'smtp.ionos.de', port: 587, security: 'starttls' },
    strato: { server: 'smtp.strato.de', port: 465, security: 'ssl' },
    local: { server: '', port: 25, security: 'none' },
  }
  Object.assign(smtp.value, P[p])
}
</script>

<template>
  <template v-if="!embed">
  <div class="page-head"><h1>Benachrichtigungen</h1><div class="spacer"></div>
    <router-link v-if="can('admin')" to="/integrations/smtp" class="btn">⚙ SMTP-Server{{ smtp && !smtp.server ? ' (fehlt)' : '' }}</router-link>
    <router-link v-if="can('admin')" to="/integrations/channels" class="btn">⚙ Kanäle ({{ channels.length }})</router-link>
    <button v-if="tab === 'routes' && can('admin')" class="primary" @click="open()">+ Regel</button></div>

  <div class="tabs">
    <button :class="{ active: tab === 'routes' }" @click="setTab('routes')">Regeln ({{ routes.length }})</button>
    <button v-if="can('operator')" :class="{ active: tab === 'log' }" @click="setTab('log')">Versandprotokoll</button>
  </div>
  </template>

  <!-- ROUTES -->
  <template v-if="tab === 'routes'">
    <p class="muted">Jede Regel legt fest, <strong>welche Meldungen</strong> (Typ, Hosts, Zertifikate, Schwere) an <strong>wen</strong> gehen – per E-Mail und/oder über Kanäle (ntfy, Gotify, Telegram, Webhook).
      Eine Meldung kann mehrere Regeln treffen. Die Erkennung selbst (Schwellwerte) stellst du unter <router-link to="/alerts">Alarme → Regeln</router-link> ein.</p>
    <div v-if="smtp && !smtp.server" class="card mb" style="border-color:var(--warn)">Noch kein SMTP-Server eingerichtet – <router-link to="/integrations/smtp">unter Integrationen einrichten →</router-link></div>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>Regel</th><th>An</th><th>Meldungen</th><th>Gilt für</th><th>Schwere</th><th>Optionen</th><th></th></tr></thead>
        <tr v-for="r in routes" :key="r.id" :style="{ opacity: r.enabled ? 1 : .5 }">
          <td><strong>{{ r.name }}</strong></td>
          <td class="small"><div v-for="m in r.recipients" :key="m" class="mono nowrap">✉ {{ m }}</div>
            <span v-if="!r.recipients.length && !r.channel_ids.length" class="badge warn">niemand</span>
            <div v-for="cid in r.channel_ids" :key="'c' + cid" class="nowrap">➤ {{ channels.find(c => c.id === cid)?.name || `Kanal #${cid}` }}</div></td>
          <td class="small" style="max-width:280px">{{ kindText(r) }}</td>
          <td class="small">{{ scopeText(r) }}</td>
          <td class="small nowrap">{{ SEV[r.min_severity] }}</td>
          <td class="small">
            <span v-if="r.send_resolved" class="tag">+ Behoben</span>
            <span v-if="r.repeat_hours" class="tag">Erinnerung alle {{ r.repeat_hours }} h</span>
            <span v-if="r.schedule?.enabled" class="tag" :title="r.schedule.bypass_critical ? 'Kritische Meldungen kommen trotzdem sofort' : ''">🕖 {{ r.schedule.start }}–{{ r.schedule.end }}{{ r.schedule.bypass_critical ? ' (Kritisch immer)' : '' }}</span>
            <span v-if="r.schedule?.enabled && r.schedule.digest" class="tag">+ Zusammenfassung {{ r.schedule.start }}</span>
          </td>
          <td class="right nowrap" v-if="can('admin')">
            <button class="sm" :disabled="busy === `t${r.id}`" @click="testRoute(r)"><span v-if="busy === `t${r.id}`" class="spin"></span>Test</button>
            <button v-if="r.schedule?.enabled && r.schedule.digest" class="sm" :disabled="busy === `d${r.id}`" title="Zusammenfassung jetzt senden"
              @click="sendDigest(r)"><span v-if="busy === `d${r.id}`" class="spin"></span>Zusammenfassung</button>
            <button class="sm" @click="toggle(r)">{{ r.enabled ? 'Aus' : 'An' }}</button>
            <button class="sm" @click="open(r)">Bearbeiten</button>
            <button class="sm danger" @click="remove(r)">✕</button>
          </td>
        </tr>
        <tr v-if="!routes.length"><td colspan="7" class="empty">Noch keine Regeln. Beispiel: „Zertifikate → cert@firma.de“, „Server offline → bereitschaft@firma.de“.</td></tr>
      </table>
    </div>
  </template>

  <!-- SMTP -->
  <template v-if="tab === 'smtp' && smtp">
    <div class="grid g2">
      <div class="card">
        <h2>SMTP-Server</h2>
        <div class="row mb small"><span class="muted">Vorlage:</span>
          <button class="sm" @click="preset('m365')">Microsoft 365</button><button class="sm" @click="preset('gmail')">Gmail</button>
          <button class="sm" @click="preset('ionos')">IONOS</button><button class="sm" @click="preset('strato')">Strato</button>
          <button class="sm" @click="preset('local')">Lokales Relay</button></div>
        <form class="form two" @submit.prevent="saveSmtp">
          <label class="field full"><span>Server</span><input v-model="smtp.server" placeholder="smtp.example.com" /></label>
          <label class="field"><span>Port</span><input v-model.number="smtp.port" type="number" /></label>
          <label class="field"><span>Verschlüsselung</span><select v-model="smtp.security">
            <option value="starttls">STARTTLS (587)</option><option value="ssl">SSL/TLS (465)</option><option value="none">keine (25, internes Relay)</option></select></label>
          <label class="field"><span>Benutzer (leer = ohne Anmeldung)</span><input v-model="smtp.username" autocomplete="off" /></label>
          <label class="field"><span>Passwort {{ smtp.password_set ? '(gesetzt)' : '' }}</span>
            <input v-model="smtp.password" type="password" autocomplete="new-password" :placeholder="smtp.password_set ? 'unverändert' : ''" /></label>
          <label class="field"><span>Absenderadresse</span><input v-model="smtp.from_addr" placeholder="monitoring@firma.de" /></label>
          <label class="field"><span>Absendername (leer = Anwendungsname)</span><input v-model="smtp.from_name" /></label>
          <label class="check full"><input v-model="smtp.insecure" type="checkbox" /> TLS-Zertifikat des Servers nicht prüfen (nur für interne Relays)</label>
          <div class="full"><button class="primary">Speichern</button></div>
        </form>
      </div>
      <div class="card">
        <h2>Test-E-Mail</h2>
        <p class="muted small">Erst speichern, dann testen.</p>
        <div class="row" style="flex-wrap:nowrap"><input v-model="testTo" type="email" placeholder="empfaenger@firma.de" />
          <button :disabled="!testTo || busy === 'smtp'" @click="testSmtp"><span v-if="busy === 'smtp'" class="spin"></span>Senden</button></div>
        <p class="hint mt">Microsoft 365: SMTP AUTH muss für das Postfach aktiviert sein. Gmail: App-Passwort verwenden.
          Links in den Mails zeigen auf die unter <router-link to="/settings">Einstellungen → Öffentliche URL</router-link> hinterlegte Adresse.</p>
      </div>
    </div>
  </template>


  <!-- LOG -->
  <template v-if="tab === 'log'">
    <div class="row mb"><RefreshButton :action="reloadLog" label="Aktualisieren" /></div>
    <div class="card table-wrap"><table>
      <thead><tr><th>Zeit</th><th>Regel</th><th>Empfänger</th><th>Betreff</th><th>Status</th></tr></thead>
      <tr v-for="l in logRows" :key="l.id">
        <td class="small nowrap">{{ dt(l.ts) }}</td><td class="small">{{ l.route }}</td>
        <td class="small"><span class="badge small">{{ { email: 'E-Mail', ntfy: 'ntfy', gotify: 'Gotify', telegram: 'Telegram', webhook: 'Webhook' }[l.channel] || l.channel }}</span>
          <span class="mono">{{ l.recipients }}</span></td><td class="small">{{ l.subject }}</td>
        <td><span class="badge" :class="l.status === 'sent' ? 'ok' : l.status === 'held' ? '' : 'crit'" :title="l.error">{{ l.status === 'sent' ? 'gesendet' : l.status === 'held' ? 'zurückgehalten' : 'Fehler' }}</span>
          <div v-if="l.error" class="small" style="color:var(--crit);max-width:360px">{{ l.error }}</div></td>
      </tr>
      <tr v-if="!logRows.length"><td colspan="5" class="empty">Noch nichts versendet</td></tr>
    </table></div>
  </template>

  <Modal v-if="edit" :title="edit.id ? 'Benachrichtigungsregel bearbeiten' : 'Neue Benachrichtigungsregel'" size="wide" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z.B. Zertifikate an Technik" required /></label>
        <span></span>
      </div>
      <div class="field"><span>An wen?</span>
        <div class="form two">
          <label class="field"><span>E-Mail-Adressen (eine pro Zeile)</span>
            <textarea v-model="recipientsText" class="mono" style="min-height:62px" placeholder="technik@firma.de"></textarea></label>
          <div class="field"><span>Kanäle (Push/Chat)</span>
            <div class="row"><label v-for="c in channels" :key="c.id" class="check badge" :style="{ opacity: c.enabled ? 1 : .5 }">
              <input v-model="edit.channel_ids" type="checkbox" :value="c.id" /> {{ c.name }} <span class="muted small">{{ c.type }}</span></label></div>
            <span v-if="!channels.length" class="hint">Noch keine Kanäle – unter <router-link to="/integrations/channels">Integrationen → Kanäle</router-link> anlegen (ntfy, Gotify, Telegram, Webhook).</span>
          </div>
        </div>
      </div>

      <div class="field"><span>Welche Meldungen?</span>
        <label class="check"><input type="checkbox" :checked="allKinds" @change="edit.kinds = []" /> <strong>Alle Meldungen</strong></label>
        <div v-for="[group, list] in GROUPS" :key="group" style="margin-top:6px">
          <div class="hint" style="margin-bottom:3px">{{ group }}</div>
          <div class="row">
            <label v-for="k in list" :key="k" class="check badge"><input type="checkbox" :checked="edit.kinds.includes(k)" @change="toggleKind(k)" /> {{ kinds[k] || k }}</label>
          </div>
        </div>
      </div>

      <div v-if="store.customers.length > 1" class="field"><span>Nur für bestimmte Kunden? (leer = alle)</span>
        <div class="row"><label v-for="c in store.customers" :key="c.id" class="check badge">
          <input type="checkbox" :checked="(edit.customer_ids || []).includes(c.id)" @change="toggleCustomer(c.id)" /> {{ c.name }}</label></div></div>

      <div v-if="showHostScope || showDeviceScope" class="field"><span>Nur für bestimmte Hosts / Geräte? (leer = alle)</span>
        <ScopeSelect v-model:host-ids="edit.host_ids" v-model:device-ids="edit.device_ids" v-model:tags="edit.tags"
          :hosts="hosts" :devices="devices" :show-hosts="showHostScope" :show-devices="showDeviceScope" /></div>

      <div v-if="showCertScope && certs.length" class="field"><span>Nur für bestimmte Zertifikate? (leer = alle)</span>
        <div class="row"><label v-for="c in certs" :key="c.id" class="check badge">
          <input type="checkbox" :checked="edit.cert_ids.includes(c.id)" @change="toggleCert(c.id)" /> {{ c.name }}</label></div></div>

      <div class="form two">
        <label class="field"><span>Mindest-Schwere</span><select v-model="edit.min_severity">
          <option v-for="(l, k) in SEV" :key="k" :value="k">{{ l }}</option></select>
          <span class="hint">Kritisch: Host/Gerät offline, überwachter Port down, Disk, Zertifikate. Warnung: alles andere.</span></label>
        <label class="field"><span>Erinnerung, solange offen (Stunden, 0 = aus)</span><input v-model.number="edit.repeat_hours" type="number" min="0" max="168" />
          <span class="hint">Stoppt, sobald der Alarm bestätigt oder behoben ist.</span></label>
      </div>
      <fieldset class="block">
        <legend>Zeitfenster <span class="muted small">– optional</span></legend>
        <label class="check"><input v-model="edit.schedule.enabled" type="checkbox" /> Nur in einem Zeitfenster benachrichtigen</label>
        <template v-if="edit.schedule.enabled">
          <div class="form two mt">
            <label class="field"><span>von</span><input v-model="edit.schedule.start" type="time" /></label>
            <label class="field"><span>bis</span><input v-model="edit.schedule.end" type="time" /></label>
          </div>
          <label class="check"><input v-model="edit.schedule.bypass_critical" type="checkbox" /> Kritische Meldungen trotzdem sofort senden</label>
          <label class="check"><input v-model="edit.schedule.digest" type="checkbox" /> Um {{ edit.schedule.start }} Zusammenfassung per E-Mail: alles noch Offene,
            über Nacht Behobenes als kleine Notiz am Ende</label>
          <p class="hint">Außerhalb des Fensters wird nichts zugestellt (auch keine Erinnerungen und „Behoben“-Meldungen) – die Alarme selbst
            laufen im IT-Manager normal weiter. Ohne E-Mail-Empfänger geht die Zusammenfassung an die Kanäle der Regel.</p>
        </template>
      </fieldset>
      <label class="check"><input v-model="edit.send_resolved" type="checkbox" /> Auch „Behoben“-Mail senden</label>
      <label class="check"><input v-model="edit.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
