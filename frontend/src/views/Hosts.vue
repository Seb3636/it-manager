<script setup>
import Tag from '../components/Tag.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import Activity from '../components/Activity.vue'
import Bar from '../components/Bar.vue'
import Modal from '../components/Modal.vue'
import TagInput from '../components/TagInput.vue'
import CustomerBadge from '../components/CustomerBadge.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import { can, showRun, store, toast } from '../store'
import { ago, byIp, dt } from '../utils'

const router = useRouter()
const credentials = ref([])
const filter = ref('')
const tagFilter = ref('')
const selected = ref(new Set())
const showAdd = ref(false)
const showCmd = ref(false)
const form = ref({})
const cmd = ref({ command: '', sudo: false })

async function load() {
  const hosts = await get('/hosts')
  store.hosts = Object.fromEntries(hosts.map(h => [h.id, h]))
  if (can('operator')) credentials.value = await get('/credentials')
}
onMounted(load)
let checkTimer
watch(() => store.checkTick, () => {
  clearTimeout(checkTimer)
  checkTimer = setTimeout(async () => {
    for (const h of await get('/hosts', { silent: true })) if (store.hosts[h.id]) store.hosts[h.id].checks = h.checks
  }, 2000)
})

const allTags = computed(() => [...new Set(Object.values(store.hosts).flatMap(h => h.tags))].sort())
const hosts = computed(() => Object.values(store.hosts)
  .filter(h => !tagFilter.value || h.tags.includes(tagFilter.value))
  .filter(h => !filter.value || `${h.name} ${h.subtitle || ''} ${h.address} ${h.os}`.toLowerCase().includes(filter.value.toLowerCase()))
  .sort(byIp()))

function openAdd() {
  form.value = { name: '', address: '', port: 22, credential_id: credentials.value[0]?.id ?? null, tags: [], description: '', subtitle: '',
    monitor_mode: 'ssh', install_agent: false, platform: 'auto', customer_id: null }
  showAdd.value = true
}
async function save() {
  const { install_agent, ...data } = form.value
  const h = await post('/hosts', data)
  showAdd.value = false
  toast(`Host ${h.name} angelegt`, 'success')
  if (install_agent) {
    toast('Installiere Agent…')
    try { await post(`/hosts/${h.id}/agent/install`); toast('Agent installiert', 'success') } catch {}
  }
  router.push(`/hosts/${h.id}`)
}
function toggleAll(e) { selected.value = new Set(e.target.checked ? hosts.value.map(h => h.id) : []) }
function toggle(id) { selected.value.has(id) ? selected.value.delete(id) : selected.value.add(id) }

async function bulk(action) {
  const labels = { refresh: 'Paketlisten aktualisieren', upgrade: 'System-Updates installieren', security: 'Sicherheitsupdates installieren', reboot: 'NEU STARTEN' }
  if (!confirm(`${labels[action]} auf ${selected.value.size} Host(s)?`)) return
  const r = await post(`/hosts/actions/${action}`, { host_ids: [...selected.value] })
  showRun(r.run_id)
}
async function runCmd() {
  const r = await post('/commands/run', { ...cmd.value, host_ids: [...selected.value] })
  showCmd.value = false
  showRun(r.run_id)
}
</script>

<template>
  <div class="page-head">
    <h1>Hosts</h1>
    <input v-model="filter" placeholder="Suchen…" style="max-width:220px" />
    <select v-model="tagFilter" style="max-width:160px"><option value="">Alle Tags</option><option v-for="t in allTags" :key="t">{{ t }}</option></select>
    <div class="spacer"></div>
    <template v-if="selected.size && can('operator')">
      <span class="muted">{{ selected.size }} gewählt:</span>
      <button @click="showCmd = true">❯_ Befehl</button>
      <button @click="bulk('refresh')">apt update</button>
      <button @click="bulk('upgrade')">Updates</button>
      <button @click="bulk('security')">Security-Updates</button>
      <button v-if="can('admin')" class="danger" @click="bulk('reboot')">Neustart</button>
    </template>
    <router-link v-if="can('admin')" to="/hosts/enroll" class="btn">⇣ Agent-Registrierung</router-link>
    <router-link v-if="can('admin')" to="/discovery" class="btn">⌕ Netzwerk scannen</router-link>
    <button v-if="can('admin')" class="primary" @click="openAdd">+ Host</button>
  </div>

  <div class="card table-wrap">
    <table>
      <thead><tr>
        <th v-if="can('operator')" style="width:30px"><input type="checkbox" @change="toggleAll" /></th>
        <th></th><th>Name</th><th>Adresse</th><th>Tags</th><th>Modus</th><th style="width:120px">CPU</th><th style="width:120px">RAM</th><th style="width:120px">Disk</th><th>Updates</th><th>Checks</th><th>Zuletzt</th>
      </tr></thead>
      <tbody>
        <tr v-for="h in hosts" :key="h.id" class="click" @click="$router.push(`/hosts/${h.id}`)">
          <td v-if="can('operator')" @click.stop><input type="checkbox" :checked="selected.has(h.id)" @change="toggle(h.id)" /></td>
          <td><span class="dot" :class="h.status"></span></td>
          <td><strong>{{ h.name }}</strong> <CustomerBadge :id="h.customer_id" /> <Activity :host-id="h.id" /><div v-if="h.subtitle" class="small">{{ h.subtitle }}</div><div class="muted small">{{ h.os }}</div>
            <div v-if="h.users?.length" class="small" :title="`Angemeldet: ${h.users.join(', ')}`">👤 {{ h.users.join(', ') }}</div>
            <div v-else-if="h.last_user" class="muted small" :title="h.last_user.ts ? `Zuletzt angemeldet: ${dt(h.last_user.ts * 1000)}` : ''">
              zuletzt: {{ h.last_user.name }}{{ h.last_user.ts ? ` (${ago(h.last_user.ts * 1000)})` : '' }}</div></td>
          <td class="mono small">{{ h.address }}</td>
          <td><Tag v-for="t in h.tags" :key="t" :name="t" /></td>
          <td class="nowrap"><span v-if="h.transport === 'agent'" class="badge" :class="h.agent_connected ? 'ok' : 'crit'"
              :title="h.agent_connected ? 'Agent-Kanal verbunden' : 'Agent-Kanal getrennt'">⇄ Agent</span>
            <span v-else class="badge">{{ h.monitor_mode }}</span>
            <span v-if="h.platform === 'windows'" class="badge" title="Windows">⊞ Win</span>
            <span v-if="h.proxmox" class="badge" :class="h.proxmox.api_ok ? '' : 'crit'"
              :title="`Proxmox: ${h.proxmox.guests_running}/${h.proxmox.guests_total} Gäste laufen`">▦ PVE</span>
            <span v-if="!h.approved" class="badge warn">wartet auf Freigabe</span>
            <span v-if="h.monitor_only" class="badge" title="Nur-Monitoring">👁</span></td>
          <td><Bar :value="h.cpu" /></td>
          <td><Bar :value="h.mem" /></td>
          <td><Bar :value="h.disk" :warn="80" /></td>
          <td><span v-if="h.updates" class="badge warn">{{ h.updates }}</span><span v-else class="muted">–</span></td>
          <td class="nowrap" @click.stop="$router.push(`/hosts/${h.id}?tab=checks`)">
            <template v-if="h.checks">
              <span v-if="h.checks.crit" class="badge crit" title="kritisch">{{ h.checks.crit }}</span>
              <span v-if="h.checks.warn" class="badge warn" title="Warnung">{{ h.checks.warn }}</span>
              <span v-if="h.checks.unknown" class="badge" title="unbekannt">{{ h.checks.unknown }}</span>
              <span v-if="h.checks.ok" class="badge ok" title="OK">{{ h.checks.ok }}</span>
            </template><span v-else class="muted">–</span></td>
          <td class="small muted nowrap" :title="h.last_error">{{ h.status === 'offline' ? 'offline' : ago(h.last_seen) }}</td>
        </tr>
        <tr v-if="!hosts.length"><td colspan="12" class="empty">Keine Hosts</td></tr>
      </tbody>
    </table>
  </div>

  <Modal v-if="showAdd" title="Host hinzufügen" @close="showAdd = false">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="form.name" required /></label>
      <label class="field"><span>Adresse (IP/DNS)</span><input v-model="form.address" required /></label>
      <label class="field"><span>Betriebssystem</span><select v-model="form.platform">
        <option value="auto">automatisch erkennen</option><option value="linux">Linux</option><option value="windows">Windows</option></select></label>
      <label class="field"><span>SSH-Port</span><input v-model.number="form.port" type="number" /></label>
      <div v-if="form.platform === 'windows'" class="full card" style="background:var(--bg);padding:10px 12px">
        <strong class="small">Windows vorbereiten (einmalig, PowerShell als Administrator):</strong>
        <pre class="small" style="margin:6px 0">Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service sshd -StartupType Automatic; Start-Service sshd
New-NetFirewallRule -Name sshd -DisplayName 'OpenSSH Server' -Protocol TCP -LocalPort 22 -Action Allow</pre>
        <span class="hint">Zugang mit einem Administrator-Konto (lokal oder Domäne, z.B. <code>FIRMA\itm-admin</code>). Schlüssel lassen sich danach unter
          Einstellungen → „Schlüssel per Passwort hinterlegen“ eintragen. Updates, Dienste und der Agent laufen als SYSTEM über geplante Aufgaben.</span>
      </div>
      <label class="field"><span>SSH-Zugang</span>
        <select v-model="form.credential_id"><option :value="null">– keiner –</option>
          <option v-for="c in credentials" :key="c.id" :value="c.id">{{ c.name }} ({{ c.username }})</option></select>
      </label>
      <CustomerSelect v-model="form.customer_id" is-new />
      <label class="field full"><span>Untertitel</span><input v-model="form.subtitle" maxlength="200" placeholder="z.B. Empfang – Frau Müller" /></label>
      <label class="field full"><span>Tags</span><TagInput v-model="form.tags" /></label>
      <label class="field full"><span>Beschreibung</span><input v-model="form.description" /></label>
      <label class="field full"><span>Monitoring</span>
        <select v-model="form.monitor_mode"><option value="ssh">Agentless (SSH-Polling alle 30s)</option><option value="none">Kein Monitoring</option></select>
      </label>
      <label class="check full"><input v-model="form.install_agent" type="checkbox" /> Agent direkt installieren (Live-Metriken alle 10s, benötigt sudo bzw. Administrator)</label>
      <p v-if="!credentials.length" class="hint full">Tipp: Lege zuerst unter <router-link to="/integrations/ssh">SSH-Zugänge</router-link> einen Schlüssel an.</p>
    </form>
    <template #foot><button @click="showAdd = false">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>

  <Modal v-if="showCmd" :title="`Befehl auf ${selected.size} Host(s)`" @close="showCmd = false">
    <div class="form">
      <label class="field"><span>Befehl</span><textarea v-model="cmd.command" class="code" style="min-height:100px" placeholder="df -h"></textarea></label>
      <label class="check"><input v-model="cmd.sudo" type="checkbox" /> mit sudo ausführen</label>
    </div>
    <template #foot><button @click="showCmd = false">Abbrechen</button><button class="primary" :disabled="!cmd.command" @click="runCmd">Ausführen</button></template>
  </Modal>
</template>
