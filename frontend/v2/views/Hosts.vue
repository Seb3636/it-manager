<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import { can, on, store, toast } from '../store'
import { ago, duration, level } from '../../src/utils'
import Modal from '../components/Modal.vue'

const router = useRouter()
const hosts = ref([])
const credentials = ref([])
const loading = ref(true)
const q = ref('')
const filter = ref('all')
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
}))
const shown = computed(() => hosts.value.filter(h => {
  if (filter.value === 'online' && h.status !== 'online') return false
  if (filter.value === 'offline' && h.status !== 'offline') return false
  const t = q.value.trim().toLowerCase()
  return !t || `${h.name} ${h.subtitle || ''} ${h.address || ''} ${(h.tags || []).join(' ')}`.toLowerCase().includes(t)
}))

const PLAT = { windows: '🪟', linux: '🐧', darwin: '', proxmox: '▦' }
const platIcon = h => h.proxmox ? '▦' : (PLAT[h.platform] || '▤')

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
  <div class="row wrap" style="margin-bottom:18px;gap:10px">
    <div class="pill-picker">
      <button :class="{ active: filter === 'all' }" @click="filter = 'all'">Alle {{ counts.all }}</button>
      <button :class="{ active: filter === 'online' }" @click="filter = 'online'">Online {{ counts.online }}</button>
      <button :class="{ active: filter === 'offline' }" @click="filter = 'offline'">Offline {{ counts.offline }}</button>
    </div>
    <div class="search"><input v-model="q" placeholder="Hosts durchsuchen …" /></div>
    <div class="right row wrap" style="gap:6px">
      <router-link v-if="can('admin')" to="/hosts/enroll" class="btn sm ghost">⇣ Agent-Registrierung</router-link>
      <router-link v-if="can('admin')" to="/discovery" class="btn sm ghost">⌕ Netzwerk scannen</router-link>
      <button v-if="can('admin')" class="btn sm" @click="openAdd">+ Host</button>
    </div>
  </div>

  <div v-if="selected.size && can('operator')" class="card row wrap" style="margin-bottom:14px;gap:8px;align-items:center">
    <strong>{{ selected.size }} gewählt</strong>
    <button class="btn sm ghost" @click="showCmd = true">❯_ Befehl</button>
    <button class="btn sm ghost" @click="bulk('refresh')">apt update</button>
    <button class="btn sm ghost" @click="bulk('upgrade')">Updates</button>
    <button class="btn sm ghost" @click="bulk('security')">Security-Updates</button>
    <button v-if="can('admin')" class="btn sm ghost" style="color:var(--crit)" @click="bulk('reboot')">Neustart</button>
    <button class="btn sm ghost right" @click="clearSel">Auswahl aufheben</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 6" :key="i" class="skeleton" style="height:200px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">▤</div>Keine Hosts gefunden</div>

  <div v-else class="grid cards">
    <div v-for="h in shown" :key="h.id" class="ecard link" :class="{ sel: selected.has(h.id) }" @click="router.push(`/hosts/${h.id}`)">
      <div class="head">
        <label v-if="can('operator')" class="selbox" @click.stop><input type="checkbox" :checked="selected.has(h.id)" @change="toggleSel(h.id)" /></label>
        <div class="avatar">{{ platIcon(h) }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ h.name }}</div>
          <div class="meta ellipsis">{{ h.subtitle || h.os || h.address }}</div>
        </div>
        <span class="badge" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''">
          <span class="dot" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''"></span>
          {{ h.status === 'online' ? 'Online' : h.status === 'offline' ? 'Offline' : 'Unbekannt' }}
        </span>
      </div>

      <div v-if="h.status === 'online' && (h.cpu != null || h.mem != null || h.disk != null)" class="metrics">
        <div v-if="h.cpu != null" class="metric-row">
          <span>CPU</span><div class="meter" :class="level(h.cpu)"><span :style="{ width: Math.min(100, h.cpu) + '%' }"></span></div><b>{{ Math.round(h.cpu) }}%</b>
        </div>
        <div v-if="h.mem != null" class="metric-row">
          <span>RAM</span><div class="meter" :class="level(h.mem)"><span :style="{ width: Math.min(100, h.mem) + '%' }"></span></div><b>{{ Math.round(h.mem) }}%</b>
        </div>
        <div v-if="h.disk != null" class="metric-row">
          <span>Disk</span><div class="meter" :class="level(h.disk)"><span :style="{ width: Math.min(100, h.disk) + '%' }"></span></div><b>{{ Math.round(h.disk) }}%</b>
        </div>
      </div>
      <div v-else-if="h.status === 'offline'" class="meta muted">Zuletzt gesehen {{ ago(h.last_seen) }}<template v-if="h.last_error"> · {{ h.last_error }}</template></div>

      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span class="badge" :title="h.kind === 'client' ? 'Client / Arbeitsplatz' : 'Server'">{{ h.kind === 'client' ? '🖥 Client' : '▤ Server' }}</span>
        <span v-if="h.uptime" class="badge">⏱ {{ duration(h.uptime) }}</span>
        <span v-if="h.containers_total" class="badge">◱ {{ h.containers_running }}/{{ h.containers_total }}</span>
        <span v-if="h.updates" class="badge warn">⟳ {{ h.updates }} Updates</span>
        <span v-if="h.reboot_required" class="badge warn">Neustart nötig</span>
        <span v-if="h.failed_units" class="badge crit">{{ h.failed_units }} Dienste</span>
      </div>
    </div>
  </div>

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
.ecard.sel { outline: 2px solid var(--accent); }
.selbox { display: grid; place-items: center; }
.selbox input { width: auto; }
</style>
