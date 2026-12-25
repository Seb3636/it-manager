<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, customerName, store, toast } from '../store'
import { dt } from '../../src/utils'
import Menu from '../components/Menu.vue'
import Modal from '../components/Modal.vue'

const routes = ref([])
const kinds = ref({})
const channels = ref([])
const hosts = ref([])
const devices = ref([])
const certs = ref([])
const smtp = ref(null)
const log = ref([])
const loading = ref(true)
const testing = ref({})
const testTo = ref('')
const smtpBusy = ref(false)
const mailTest = ref(false)
const showLog = ref(false)
const logFailed = computed(() => log.value.filter(x => logCls(x.status) === 'crit').length)
const edit = ref(null)
const recipientsText = ref('')

async function load() {
  // each section loads independently – one failing endpoint must never blank the whole page
  const jobs = [
    get('/mail/routes').then(r => { routes.value = r }).catch(() => {}),
    get('/alert-kinds', { silent: true }).then(k => { kinds.value = k }).catch(() => {}),
    get('/channels', { silent: true }).then(c => { channels.value = c || [] }).catch(() => {}),
  ]
  if (can('admin')) {
    jobs.push(get('/mail/smtp', { silent: true }).then(s => { smtp.value = s }).catch(() => {}))
    jobs.push(get('/hosts', { silent: true }).then(h => { hosts.value = h || [] }).catch(() => {}))
    jobs.push(get('/network/devices', { silent: true }).then(d => { devices.value = d || [] }).catch(() => {}))
    jobs.push(get('/certificates', { silent: true }).then(c => { certs.value = c || [] }).catch(() => {}))
  }
  if (can('operator')) jobs.push(get('/mail/log?limit=100', { silent: true }).then(l => { log.value = l || [] }).catch(() => {}))
  await Promise.allSettled(jobs)
  loading.value = false
}
onMounted(load)

// ---- route editor (admin) ----
const HOST_KINDS = ['offline', 'cpu', 'mem', 'disk', 'load', 'service', 'container', 'updates', 'reboot', 'check', 'job_failed', 'backup_failed', 'hv_replication', 'hv_checkpoint', 'veeam_failed', 'veeam_overdue']
const CERT_KINDS = ['cert_expiry', 'cert_error']
const DEVICE_KINDS = ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss', 'fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'fw_cert', 'fw_backup', 'px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates', 'ui_device', 'ui_firmware', 'fb_wan', 'fb_update', 'ups_power', 'ups_battery', 'ups_load', 'ups_runtime']
const GROUPS = [
  ['Hosts & Systeme', ['offline', 'cpu', 'mem', 'disk', 'load', 'service', 'container', 'updates', 'reboot', 'check']],
  ['Netzwerkgeräte', ['switch_offline', 'port_down', 'port_errors', 'ping_latency', 'packet_loss']],
  ['USV', ['ups_power', 'ups_battery', 'ups_load', 'ups_runtime']],
  ['Firewall (Sophos)', ['fw_service', 'fw_license', 'fw_vpn', 'fw_resource', 'fw_ha', 'fw_update', 'fw_cert', 'fw_backup']],
  ['Proxmox VE', ['px_node', 'px_guest', 'px_storage', 'px_backup', 'px_disk', 'px_updates']],
  ['UniFi', ['ui_device', 'ui_firmware']],
  ['FRITZ!Box', ['fb_wan', 'fb_update']],
  ['Zertifikate', ['cert_expiry', 'cert_error']],
  ['Automatisierung & Backups', ['job_failed', 'backup_failed']],
  ['Veeam', ['veeam_failed', 'veeam_overdue']],
  ['RSS-Feeds', ['rss_keyword']],
]
function openEdit(r) {
  edit.value = r ? JSON.parse(JSON.stringify(r)) : { name: '', recipients: [], kinds: [], host_ids: [], tags: [], cert_ids: [],
    device_ids: [], customer_ids: [], channel_ids: [], min_severity: 'warning', send_resolved: true, repeat_hours: 0, enabled: true }
  if (!edit.value.schedule) edit.value.schedule = { enabled: false, start: '07:00', end: '22:00', bypass_critical: false, digest: true }
  recipientsText.value = (edit.value.recipients || []).join('\n')
}
const allKinds = computed(() => !edit.value?.kinds.length)
const showHostScope = computed(() => allKinds.value || edit.value.kinds.some(k => HOST_KINDS.includes(k)))
const showDeviceScope = computed(() => allKinds.value || edit.value.kinds.some(k => DEVICE_KINDS.includes(k)))
const showCertScope = computed(() => allKinds.value || edit.value.kinds.some(k => CERT_KINDS.includes(k)))
const allTags = computed(() => [...new Set([...hosts.value.flatMap(h => h.tags || []), ...devices.value.flatMap(d => d.tags || [])])].sort())
function toggleIn(list, v) { const i = list.indexOf(v); i >= 0 ? list.splice(i, 1) : list.push(v) }
async function saveRoute() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  edit.value.recipients = recipientsText.value.split(/[\s,;]+/).filter(Boolean)
  const r = edit.value
  try { r.id ? await put(`/mail/routes/${r.id}`, r) : await post('/mail/routes', r); edit.value = null; toast('Regel gespeichert', 'success'); routes.value = await get('/mail/routes') } catch {}
}
async function removeRoute() {
  if (!confirm(`Regel „${edit.value.name}“ löschen?`)) return
  try { await del(`/mail/routes/${edit.value.id}`); edit.value = null; routes.value = await get('/mail/routes') } catch {}
}

const SEV = { info: ['info', 'ab Info'], warning: ['warn', 'ab Warnung'], critical: ['crit', 'nur Kritisch'] }
function scope(r) {
  const parts = []
  if (r.host_ids?.length) parts.push(`${r.host_ids.length} Host(s)`)
  if (r.device_ids?.length) parts.push(`${r.device_ids.length} Gerät(e)`)
  if (r.customer_ids?.length) parts.push(`${r.customer_ids.length} Kunde(n)`)
  if (r.tags?.length) parts.push(...r.tags.map(t => '#' + t))
  return parts.join(', ') || 'alle'
}
function kindText(r) {
  if (!r.kinds?.length) return 'alle Alarmtypen'
  const names = r.kinds.map(k => kinds.value[k] || k)
  return names.length > 3 ? `${names.slice(0, 3).join(', ')} +${names.length - 3}` : names.join(', ')
}
async function testRoute(r) {
  testing.value = { ...testing.value, [r.id]: true }
  try { await post(`/mail/routes/${r.id}/test`); toast(`Test an „${r.name}“ gesendet`, 'success') }
  catch {} finally { testing.value = { ...testing.value, [r.id]: false } }
}
async function testSmtp() {
  if (!testTo.value.trim()) return
  smtpBusy.value = true
  try { await post('/mail/smtp/test', { to: testTo.value.trim() }); toast('Test-E-Mail gesendet', 'success'); testTo.value = '' }
  catch {} finally { smtpBusy.value = false }
}
const logCls = s => s === 'sent' || s === 'ok' ? 'ok' : s === 'failed' || s === 'error' ? 'crit' : ''
// recipients can arrive as an array (routes) or a comma-separated string (log) – render both safely
const recips = r => Array.isArray(r) ? r.join(', ') : (r || '')
</script>

<template>
  <div v-if="loading" class="skeleton" style="height:260px"></div>

  <template v-else>
    <div class="toolbar">
      <span class="dim">Regeln legen fest, wer bei welchem Alarm benachrichtigt wird.</span>
      <div v-if="can('admin')" class="right row" style="gap:6px">
        <Menu>
          <router-link to="/integrations/smtp">E-Mail-Versand (SMTP)</router-link>
          <router-link to="/integrations/channels">Kanäle</router-link>
          <button v-if="smtp?.server" @click="mailTest = true">Test-E-Mail senden</button>
        </Menu>
        <button class="btn sm primary" @click="openEdit()">+ Regel</button>
      </div>
    </div>

    <p v-if="can('admin') && smtp && !smtp.server" class="is-warn" style="margin:0 2px 16px;font-size:14px">
      Der E-Mail-Versand ist noch nicht eingerichtet. <router-link to="/integrations/smtp" style="text-decoration:underline">Jetzt einrichten</router-link></p>

    <div v-if="!routes.length" class="empty">Noch keine Regeln</div>
    <div v-else class="rows" style="--cols:minmax(180px, 1.4fr) minmax(130px, 1fr) minmax(130px, 1fr) minmax(150px, auto);--cols-sm:minmax(0, 1fr) auto">
      <div v-for="r in routes" :key="r.id" class="trow" :class="{ link: can('admin'), off: !r.enabled }" @click="can('admin') && openEdit(r)">
        <div>
          <div class="t ellipsis">{{ r.name }}</div>
          <div class="s ellipsis">{{ [recips(r.recipients), r.channel_ids?.length ? `${r.channel_ids.length} ${r.channel_ids.length === 1 ? 'Kanal' : 'Kanäle'}` : ''].filter(Boolean).join(', ') || 'keine Empfänger' }}</div>
        </div>
        <span class="dim ellipsis opt" :title="kindText(r)">{{ kindText(r) }}</span>
        <span class="dim ellipsis opt" :title="scope(r)">{{ scope(r) }}</span>
        <div class="end">
          <span class="badge">{{ r.enabled ? SEV[r.min_severity]?.[1] || r.min_severity : 'deaktiviert' }}</span>
          <button v-if="can('operator')" class="btn sm ghost" :disabled="testing[r.id]" @click.stop="testRoute(r)">
            <span v-if="testing[r.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Test</span>
          </button>
        </div>
      </div>
    </div>

    <Modal v-if="mailTest" title="Test-E-Mail senden" @close="mailTest = false">
      <label class="field"><span>Empfänger</span><input v-model="testTo" type="email" placeholder="test@firma.de" /></label>
      <template #foot>
        <button class="btn ghost" @click="mailTest = false">Schließen</button>
        <button class="btn primary" :disabled="smtpBusy" @click="testSmtp"><span v-if="smtpBusy" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>Senden</span></button>
      </template>
    </Modal>

    <!-- log -->
    <template v-if="can('operator') && log.length">
      <div class="toolbar" style="margin:26px 0 0">
        <button class="btn sm ghost" :aria-expanded="showLog" @click="showLog = !showLog">{{ showLog ? 'Versand-Protokoll ausblenden' : 'Versand-Protokoll anzeigen' }}</button>
        <span v-if="logFailed" class="is-crit small">{{ logFailed }} fehlgeschlagen</span>
      </div>
      <div v-if="showLog" class="rows" style="--cols:10px minmax(0, 1fr) auto;margin-top:10px">
        <div v-for="x in log" :key="x.id" class="trow">
          <span class="dot" :class="logCls(x.status)"></span>
          <div>
            <div class="ellipsis">{{ x.subject }}</div>
            <div class="s ellipsis">{{ x.route || x.channel }} · {{ recips(x.recipients) }}<template v-if="x.error"> · {{ x.error }}</template></div>
          </div>
          <span class="s nowrap">{{ dt(x.ts) }}</span>
        </div>
      </div>
    </template>

    <!-- route editor -->
    <Modal v-if="edit" :title="edit.id ? 'Regel bearbeiten' : 'Neue Benachrichtigungsregel'" size="wide" @close="edit = null">
      <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z. B. Technik – kritische Alarme" /></label>

      <div class="field"><span>Alarmtypen <span class="muted small">(keine Auswahl = alle)</span></span>
        <div v-for="[g, ks] in GROUPS" :key="g" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">{{ g }}</div>
          <div class="row wrap" style="gap:5px">
            <label v-for="k in ks" :key="k" class="badge link" :class="{ ok: edit.kinds.includes(k) }" style="cursor:pointer">
              <input type="checkbox" :checked="edit.kinds.includes(k)" style="display:none" @change="toggleIn(edit.kinds, k)" /> {{ kinds[k] || k }}</label>
          </div>
        </div>
      </div>

      <div class="field"><span>Bereich <span class="muted small">(keine Auswahl = alles)</span></span>
        <div v-if="allTags.length" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">Nach Tag</div>
          <div class="row wrap" style="gap:5px"><label v-for="t in allTags" :key="t" class="badge link" :class="{ ok: edit.tags.includes(t) }" style="cursor:pointer">
            <input type="checkbox" :checked="edit.tags.includes(t)" style="display:none" @change="toggleIn(edit.tags, t)" /> #{{ t }}</label></div>
        </div>
        <div v-if="store.customers.length" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">Nach Kunde</div>
          <div class="row wrap" style="gap:5px"><label v-for="c in store.customers" :key="c.id" class="badge link" :class="{ ok: edit.customer_ids.includes(c.id) }" style="cursor:pointer">
            <input type="checkbox" :checked="edit.customer_ids.includes(c.id)" style="display:none" @change="toggleIn(edit.customer_ids, c.id)" /> {{ c.name }}</label></div>
        </div>
        <div v-if="showHostScope && hosts.length" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">Hosts</div>
          <div class="row wrap" style="gap:5px;max-height:120px;overflow:auto"><label v-for="h in hosts" :key="h.id" class="badge link" :class="{ ok: edit.host_ids.includes(h.id) }" style="cursor:pointer">
            <input type="checkbox" :checked="edit.host_ids.includes(h.id)" style="display:none" @change="toggleIn(edit.host_ids, h.id)" /> {{ h.name }}</label></div>
        </div>
        <div v-if="showDeviceScope && devices.length" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">Netzwerkgeräte</div>
          <div class="row wrap" style="gap:5px;max-height:120px;overflow:auto"><label v-for="d in devices" :key="d.id" class="badge link" :class="{ ok: edit.device_ids.includes(d.id) }" style="cursor:pointer">
            <input type="checkbox" :checked="edit.device_ids.includes(d.id)" style="display:none" @change="toggleIn(edit.device_ids, d.id)" /> {{ d.name }}</label></div>
        </div>
        <div v-if="showCertScope && certs.length" style="margin-bottom:6px">
          <div class="muted small" style="margin:2px">Zertifikate</div>
          <div class="row wrap" style="gap:5px;max-height:120px;overflow:auto"><label v-for="c in certs" :key="c.id" class="badge link" :class="{ ok: edit.cert_ids.includes(c.id) }" style="cursor:pointer">
            <input type="checkbox" :checked="edit.cert_ids.includes(c.id)" style="display:none" @change="toggleIn(edit.cert_ids, c.id)" /> {{ c.name }}</label></div>
        </div>
      </div>

      <label class="field"><span>E-Mail-Empfänger <span class="muted small">(eine pro Zeile)</span></span>
        <textarea v-model="recipientsText" rows="2" style="width:100%" placeholder="team@firma.de"></textarea></label>
      <div v-if="channels.length" class="field"><span>Kanäle</span>
        <div class="row wrap" style="gap:5px"><label v-for="c in channels" :key="c.id" class="badge link" :class="{ ok: edit.channel_ids.includes(c.id) }" style="cursor:pointer">
          <input type="checkbox" :checked="edit.channel_ids.includes(c.id)" style="display:none" @change="toggleIn(edit.channel_ids, c.id)" /> {{ c.name }} <span class="muted">{{ c.type_label }}</span></label></div></div>

      <div class="fg2">
        <label class="field"><span>Ab Schweregrad</span>
          <select v-model="edit.min_severity"><option value="info">Info und höher</option><option value="warning">Warnung und höher</option><option value="critical">nur Kritisch</option></select></label>
        <label class="field"><span>Erinnerung alle (Stunden, 0 = aus)</span><input v-model.number="edit.repeat_hours" type="number" min="0" /></label>
      </div>
      <label class="row" style="gap:8px"><input v-model="edit.send_resolved" type="checkbox" style="width:auto" /> auch „behoben"-Meldungen senden</label>

      <fieldset class="block">
        <legend>Ruhezeiten</legend>
        <label class="row" style="gap:8px"><input v-model="edit.schedule.enabled" type="checkbox" style="width:auto" /> außerhalb der Zeiten nur sammeln</label>
        <div v-if="edit.schedule.enabled" class="fg2" style="margin-top:8px">
          <label class="field"><span>aktiv von</span><input v-model="edit.schedule.start" type="time" /></label>
          <label class="field"><span>bis</span><input v-model="edit.schedule.end" type="time" /></label>
          <label class="row" style="gap:8px;grid-column:1/-1"><input v-model="edit.schedule.bypass_critical" type="checkbox" style="width:auto" /> kritische Alarme trotzdem sofort</label>
          <label class="row" style="gap:8px;grid-column:1/-1"><input v-model="edit.schedule.digest" type="checkbox" style="width:auto" /> Gesammeltes als Zusammenfassung nachsenden</label>
        </div>
      </fieldset>
      <label class="row" style="gap:8px"><input v-model="edit.enabled" type="checkbox" style="width:auto" /> aktiv</label>

      <template #foot>
        <button v-if="edit.id" class="btn ghost" style="margin-right:auto;color:var(--crit)" @click="removeRoute">Löschen</button>
        <button class="btn ghost" @click="edit = null">Abbrechen</button>
        <button class="btn" @click="saveRoute">Speichern</button>
      </template>
    </Modal>
  </template>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
.block { border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; margin: 0; }
.block legend { padding: 0 6px; font-weight: 600; font-size: 13px; }
</style>
