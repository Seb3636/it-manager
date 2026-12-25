<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from '../api'
import { can, customerName, on, store, toast } from '../store'
import { ago, duration, level } from '../../src/utils'
import Menu from '../components/Menu.vue'
import Modal from '../components/Modal.vue'

const router = useRouter()
const hosts = ref([])
const credentials = ref([])
const loading = ref(true)
const q = ref('')
const filter = ref(useRoute().query.filter === 'updates' ? 'updates' : 'all')
const selected = ref(new Set())
const showAdd = ref(false)
const showCmd = ref(false)
const form = ref({})
const cmd = ref({ command: '', sudo: false })
const saving = ref(false)
let off

async function load() {
  try {
    hosts.value = await get('/hosts')
    if (can('operator')) credentials.value = await get('/credentials', { silent: true }).catch(() => [])
  } finally { loading.value = false }
}
onMounted(() => {
  load()
  off = on('host', d => {
    const i = hosts.value.findIndex(h => h.id === d.id)
    if (i >= 0) hosts.value[i] = { ...hosts.value[i], ...d }
    else hosts.value.push(d)
  })
})
onUnmounted(() => off && off())

const counts = computed(() => ({
  all: hosts.value.length,
  online: hosts.value.filter(h => h.status === 'online').length,
  offline: hosts.value.filter(h => h.status === 'offline').length,
  updates: hosts.value.filter(h => h.updates || h.reboot_required).length,
}))
const shown = computed(() => hosts.value.filter(h => {
  if (filter.value === 'online' && h.status !== 'online') return false
  if (filter.value === 'offline' && h.status !== 'offline') return false
  if (filter.value === 'updates' && !h.updates && !h.reboot_required) return false
  const t = q.value.trim().toLowerCase()
  return !t || `${h.name} ${h.subtitle || ''} ${h.address || ''} ${(h.tags || []).join(' ')}`.toLowerCase().includes(t)
}).sort((a, b) => a.name.localeCompare(b.name, 'de', { numeric: true })))

const OS = { windows: 'Windows', linux: 'Linux', darwin: 'macOS' }
const groups = computed(() => [['server', 'Server'], ['client', 'Clients']]
  .map(([k, label]) => ({ k, label, rows: shown.value.filter(h => (h.kind === 'client' ? 'client' : 'server') === k) }))
  .filter(g => g.rows.length))
const multiCustomer = computed(() => store.customers.length > 1 && !store.customer)
const cols = computed(() => [can('operator') && '16px', '10px', 'minmax(180px, 1.6fr)', multiCustomer.value && 'minmax(110px, 1fr)', 'repeat(3, 84px)', 'minmax(150px, 1.1fr)'].filter(Boolean).join(' '))
const colsSm = computed(() => (can('operator') ? '16px ' : '') + '10px minmax(0, 1fr) auto')
const sub = h => h.subtitle || h.os || (h.proxmox ? 'Proxmox' : OS[h.platform]) || h.address
const info = h => [h.os, h.address, h.uptime ? `läuft seit ${duration(h.uptime)}` : ''].filter(Boolean).join(' · ')
const METERS = [['cpu', 'CPU'], ['mem', 'RAM'], ['disk', 'Platte']]

// ---- selection + bulk (operator) ----
function toggleSel(id) { const s = new Set(selected.value); s.has(id) ? s.delete(id) : s.add(id); selected.value = s }
function clearSel() { selected.value = new Set() }
async function bulk(action) {
  const labels = { refresh: 'Paketlisten aktualisieren', upgrade: 'System-Updates installieren', security: 'Sicherheitsupdates installieren', reboot: 'NEU STARTEN' }
  if (!confirm(`${labels[action]} auf ${selected.value.size} Host(s)?`)) return
  try { const r = await post(`/hosts/actions/${action}`, { host_ids: [...selected.value] }); clearSel(); router.push('/runs/' + r.run_id) } catch {}
}
async function runCmd() {
  if (!cmd.value.command.trim()) return
  try { const r = await post('/commands/run', { command: cmd.value.command, sudo: cmd.value.sudo, host_ids: [...selected.value] }); showCmd.value = false; clearSel(); router.push('/runs/' + r.run_id) } catch {}
}

// ---- add host (admin) ----
function openAdd() {
  form.value = { name: '', address: '', port: 22, credential_id: credentials.value[0]?.id ?? null, tags: [], description: '', subtitle: '',
    monitor_mode: 'ssh', install_agent: false, platform: 'auto', customer_id: null }
  showAdd.value = true
}
async function save() {
  if (!form.value.name?.trim() || !form.value.address?.trim()) { toast('Name und Adresse nötig', 'error'); return }
  saving.value = true
  try {
    const { install_agent, ...data } = form.value
    const h = await post('/hosts', data)
    showAdd.value = false
    toast(`Host ${h.name} angelegt`, 'success')
    if (install_agent) { toast('Installiere Agent …'); try { await post(`/hosts/${h.id}/agent/install`) } catch {} }
    router.push(`/hosts/${h.id}`)
  } catch {} finally { saving.value = false }
}
function addTag(e) { const v = e.target.value.trim(); if (v && !form.value.tags.includes(v)) form.value.tags.push(v); e.target.value = '' }
</script>

<template>
  <div class="toolbar">
    <div class="search"><input v-model="q" placeholder="Hosts durchsuchen …" /></div>
    <div class="pill-picker">
      <button :class="{ active: filter === 'all' }" @click="filter = 'all'">Alle {{ counts.all }}</button>
      <button :class="{ active: filter === 'offline' }" @click="filter = 'offline'">Offline {{ counts.offline }}</button>
      <button :class="{ active: filter === 'updates' }" @click="filter = 'updates'">Updates {{ counts.updates }}</button>
    </div>
    <div v-if="can('admin')" class="right row" style="gap:6px">
      <Menu>
        <router-link to="/hosts/enroll">Agent-Registrierung</router-link>
        <router-link to="/discovery">Netzwerk scannen</router-link>
      </Menu>
      <button class="btn sm primary" @click="openAdd">+ Host</button>
    </div>
  </div>

  <div v-if="selected.size && can('operator')" class="card row wrap" style="margin-bottom:14px;gap:8px;align-items:center">
    <strong>{{ selected.size }} gewählt</strong>
    <button class="btn sm ghost" @click="showCmd = true">Befehl</button>
    <button class="btn sm ghost" @click="bulk('refresh')">apt update</button>
    <button class="btn sm ghost" @click="bulk('upgrade')">Updates</button>
    <button class="btn sm ghost" @click="bulk('security')">Security-Updates</button>
    <button v-if="can('admin')" class="btn sm ghost" style="color:var(--crit)" @click="bulk('reboot')">Neustart</button>
    <button class="btn sm ghost right" @click="clearSel">Auswahl aufheben</button>
  </div>

  <div v-if="loading" class="skeleton" style="height:320px"></div>
  <div v-else-if="!shown.length" class="empty">Keine Hosts gefunden</div>

  <template v-for="g in groups" v-else :key="g.k">
    <h2 class="rows-title">{{ g.label }} <span class="muted">{{ g.rows.length }}</span></h2>
    <div class="rows" :style="{ '--cols': cols, '--cols-sm': colsSm }">
      <div class="trow thead"><span v-if="can('operator')"></span><span></span><span>Name</span><span v-if="multiCustomer">Kunde</span><span>CPU</span><span>RAM</span><span>Platte</span><span></span></div>
      <div v-for="h in g.rows" :key="h.id" class="trow link" :class="{ sel: selected.has(h.id) }" :title="info(h)" @click="router.push(`/hosts/${h.id}`)">
        <label v-if="can('operator')" class="selbox" @click.stop><input type="checkbox" :checked="selected.has(h.id)" :aria-label="`${h.name} auswählen`" @change="toggleSel(h.id)" /></label>
        <span class="dot" role="img" :aria-label="h.status === 'online' ? 'Online' : h.status === 'offline' ? 'Offline' : 'Unbekannt'"
          :class="h.status === 'online' ? 'ok' : h.status === 'offline' && h.alert_offline !== false ? 'crit' : ''"></span>
        <div>
          <router-link :to="`/hosts/${h.id}`" class="t ellipsis" style="display:block" @click.stop>{{ h.name }}</router-link>
          <div class="s ellipsis">{{ sub(h) }}</div>
        </div>
        <span v-if="multiCustomer" class="dim ellipsis opt">{{ customerName(h.customer_id) || '' }}</span>
        <template v-if="h.status === 'online'">
          <div v-for="[k] in METERS" :key="k" class="m opt">
            <template v-if="h[k] != null">
              <span class="num" :class="level(h[k]) && `is-${level(h[k])}`">{{ Math.round(h[k]) }} %</span>
              <div class="meter" :class="level(h[k])"><span :style="{ width: Math.min(100, h[k]) + '%' }"></span></div>
            </template>
          </div>
        </template>
        <span v-else class="s opt ellipsis" style="grid-column:span 3" :title="h.last_error || ''">{{ h.last_seen ? `zuletzt ${ago(h.last_seen)}` : 'noch nie gesehen' }}</span>
        <div class="end">
          <span v-if="h.status === 'offline'" class="badge" :class="{ crit: h.alert_offline !== false }">Offline</span>
          <span v-if="h.failed_units" class="badge crit">{{ h.failed_units }} {{ h.failed_units === 1 ? 'Dienst' : 'Dienste' }} gestört</span>
          <span v-if="h.reboot_required" class="badge warn">Neustart nötig</span>
          <span v-if="h.updates" class="badge">{{ h.updates }} {{ h.updates === 1 ? 'Update' : 'Updates' }}</span>
        </div>
      </div>
    </div>
  </template>

  <Modal v-if="showAdd" title="Host hinzufügen" size="wide" @close="showAdd = false">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="form.name" /></label>
      <label class="field"><span>Adresse (IP/DNS)</span><input v-model="form.address" /></label>
      <label class="field"><span>Betriebssystem</span><select v-model="form.platform"><option value="auto">automatisch erkennen</option><option value="linux">Linux</option><option value="windows">Windows</option></select></label>
      <label class="field"><span>SSH-Port</span><input v-model.number="form.port" type="number" /></label>
    </div>
    <div v-if="form.platform === 'windows'" class="card" style="background:var(--surface-2);padding:10px 12px">
      <strong class="small">Windows vorbereiten (einmalig, PowerShell als Administrator):</strong>
      <pre class="code-block small" style="margin:6px 0;white-space:pre-wrap">Add-WindowsCapability -Online -Name OpenSSH.Server~~~~0.0.1.0
Set-Service sshd -StartupType Automatic; Start-Service sshd
New-NetFirewallRule -Name sshd -DisplayName 'OpenSSH Server' -Protocol TCP -LocalPort 22 -Action Allow</pre>
      <span class="muted small">Zugang mit einem Administrator-Konto (z. B. <code>FIRMA\itm-admin</code>).</span>
    </div>
    <div class="fg2">
      <label class="field"><span>SSH-Zugang</span>
        <select v-model="form.credential_id"><option :value="null">– keiner –</option><option v-for="c in credentials" :key="c.id" :value="c.id">{{ c.name }} ({{ c.username }})</option></select></label>
      <label v-if="store.customers.length" class="field"><span>Kunde</span>
        <select v-model="form.customer_id"><option :value="null">— nicht zugeordnet —</option><option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
    </div>
    <label class="field"><span>Untertitel</span><input v-model="form.subtitle" maxlength="200" placeholder="z. B. Empfang – Frau Müller" /></label>
    <label class="field"><span>Tags</span>
      <div class="row wrap" style="gap:5px">
        <span v-for="(t, i) in form.tags" :key="t" class="badge">#{{ t }} <span class="link" style="margin-left:3px" @click="form.tags.splice(i, 1)">✕</span></span>
        <input placeholder="+ Tag, Enter" style="width:120px" @keydown.enter.prevent="addTag" @keydown.,.prevent="addTag" />
      </div></label>
    <label class="field"><span>Beschreibung</span><input v-model="form.description" /></label>
    <label class="field"><span>Monitoring</span><select v-model="form.monitor_mode"><option value="ssh">Agentless (SSH-Polling alle 30 s)</option><option value="none">Kein Monitoring</option></select></label>
    <label class="row" style="gap:8px"><input v-model="form.install_agent" type="checkbox" style="width:auto" /> Agent direkt installieren (Live-Metriken, benötigt sudo/Administrator)</label>
    <p v-if="!credentials.length" class="muted small">Tipp: zuerst unter <router-link to="/integrations/ssh">SSH-Zugänge</router-link> einen Schlüssel anlegen.</p>
    <template #foot><button class="btn ghost" @click="showAdd = false">Abbrechen</button><button class="btn" :disabled="saving" @click="save"><span v-if="saving" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Speichern</span></button></template>
  </Modal>

  <Modal v-if="showCmd" :title="`Befehl auf ${selected.size} Host(s)`" @close="showCmd = false">
    <label class="field"><span>Befehl</span><textarea v-model="cmd.command" class="code-block" style="width:100%;min-height:100px;white-space:pre" placeholder="df -h"></textarea></label>
    <label class="row" style="gap:8px"><input v-model="cmd.sudo" type="checkbox" style="width:auto" /> mit sudo ausführen</label>
    <template #foot><button class="btn ghost" @click="showCmd = false">Abbrechen</button><button class="btn" :disabled="!cmd.command" @click="runCmd">Ausführen</button></template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
.rows { margin-bottom: 26px; }
.trow.sel { background: color-mix(in srgb, var(--accent) 12%, transparent); }
.m .num { font-size: 13px; }
.m .meter { height: 4px; margin-top: 4px; }
.m .meter > span { background: var(--text-dim); }
.m .meter.warn > span { background: var(--warn); }
.m .meter.crit > span { background: var(--crit); }
.selbox { display: grid; place-items: center; }
.selbox input { width: auto; }
</style>
