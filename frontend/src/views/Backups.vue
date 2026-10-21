<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, on, toast } from '../store'
import { ago, bytes, dt } from '../utils'

// embed="targets": only the targets tab (used inside Integrationen)
const props = defineProps({ embed: String })
const route = useRoute()
const router = useRouter()
const tab = ref(props.embed || route.query.tab || 'jobs')
const jobs = ref([])
const targets = ref([])
const runs = ref([])
const logs = ref([])
const hosts = ref([])
const editLog = ref(null)
const logView = ref(null)
const logBusy = ref('')
const types = ref({})
const editJob = ref(null)
const editTarget = ref(null)
const busy = ref('')
const testMsg = ref('')
const openLog = ref(null)
const browse = ref({ target_id: null, files: [], loading: false })
const restore = ref(null)
const upload = ref({ file: null, password: '' })

async function load() {
  ;[jobs.value, runs.value, types.value] = await Promise.all([get('/backup/jobs'), get('/backup/runs?limit=200'), get('/backup/meta').then(m => m.types)])
  if (can('operator')) [targets.value, logs.value] = await Promise.all([get('/backup/targets'), get('/backup/logs')])
  if (can('admin')) hosts.value = await get('/hosts')
}
onMounted(load)
const off = on('backup', load)
const offLog = on('backuplog', () => { get('/backup/logs').then(l => { logs.value = l }) })
onBeforeUnmount(() => { off(); offLog() })
function setTab(t) { tab.value = t; if (!props.embed) router.replace({ query: { tab: t } }) }
const highlight = computed(() => +route.query.job || null)

// ---------------------------------------------------------------- jobs
const PRESETS = { 'Täglich 02:00': '0 2 * * *', 'Täglich 22:30': '30 22 * * *', 'Werktags 23:00': '0 23 * * 1-5', 'Sonntags 03:00': '0 3 * * 0', 'Stündlich': '0 * * * *' }
function openJob(j, kind = 'itm') {
  editJob.value = j ? { ...j, pathsText: j.paths.join('\n'), excludesText: j.excludes.join('\n'), password: '' }
    : { name: kind === 'itm' ? 'IT-Manager-Konfiguration' : '', kind, host_id: hosts.value[0]?.id ?? null, pathsText: kind === 'host' ? '/etc\n/opt/stacks' : '',
        excludesText: '', pre_command: '', post_command: '', include_metrics: false, target_id: targets.value[0]?.id ?? null,
        cron: '0 2 * * *', retention_count: 14, retention_days: 0, encrypt: true, password: '', enabled: true }
}
function genPassword() {
  const a = new Uint8Array(18); crypto.getRandomValues(a)
  editJob.value.password = btoa(String.fromCharCode(...a)).replace(/[+/=]/g, '').slice(0, 24)
  editJob.value.showPw = true
}
async function saveJob() {
  const j = editJob.value
  const data = { ...j, paths: j.pathsText.split('\n'), excludes: j.excludesText.split('\n') }
  j.id ? await put(`/backup/jobs/${j.id}`, data) : await post('/backup/jobs', data)
  if (j.password) toast('Gespeichert. Backup-Passwort sicher notieren – ohne es lassen sich die Sicherungen nicht öffnen!', 'success', 9000)
  else toast('Gespeichert', 'success')
  editJob.value = null
  load()
}
async function removeJob(j) {
  if (!confirm(`Backup-Job „${j.name}“ löschen? Bereits gespeicherte Sicherungen bleiben am Ziel erhalten.`)) return
  await del(`/backup/jobs/${j.id}`); load()
}
async function runNow(j) {
  busy.value = `run${j.id}`
  try { await post(`/backup/jobs/${j.id}/run`); toast(`Backup „${j.name}“ gestartet`); setTimeout(load, 800) } finally { busy.value = '' }
}
async function toggleJob(j) {
  await put(`/backup/jobs/${j.id}`, { ...j, password: '', paths: j.paths, excludes: j.excludes }); load()
}
function cronText(c) { return Object.entries(PRESETS).find(([, v]) => v === c)?.[0] || c || 'nur manuell' }

// ---------------------------------------------------------------- targets
const DEFAULTS = {
  local: { path: '/data/backups' }, sftp: { host: '', port: 22, username: '', path: 'backups/it-manager' },
  smb: { server: '', share: '', path: 'it-manager', username: '', encrypt: false },
  webdav: { url: 'https://cloud.example.de/remote.php/dav/files/USER/Backups/IT-Manager', username: '', verify_tls: true },
  s3: { endpoint: 's3.eu-central-003.backblazeb2.com', bucket: '', prefix: 'it-manager', region: '', secure: true },
  email: { recipients: '', max_mb: 20, subject: 'Backup' },
}
const targetType = id => targets.value.find(t => t.id === id)?.type
function openTarget(t) {
  testMsg.value = ''
  editTarget.value = t ? { ...t, config: { ...t.config }, secrets: {}, sftpMode: t.host_id ? 'host' : 'own' }
    : { name: '', type: 'local', config: { ...DEFAULTS.local }, secrets: {}, host_id: null, sftpMode: 'own' }
}
function changeType() { editTarget.value.config = { ...DEFAULTS[editTarget.value.type] }; testMsg.value = '' }
const hasSecret = k => editTarget.value?.secret_keys?.includes(k)
function targetPayload() {
  const t = editTarget.value
  return { name: t.name, type: t.type, config: t.config, secrets: t.secrets, host_id: t.type === 'sftp' && t.sftpMode === 'host' ? t.host_id : null }
}
async function testTarget() {
  busy.value = 'test'; testMsg.value = ''
  try { testMsg.value = '✓ ' + (await post(`/backup/targets/test${editTarget.value.id ? `?target_id=${editTarget.value.id}` : ''}`, targetPayload())).message }
  finally { busy.value = '' }
}
async function saveTarget() {
  const t = editTarget.value
  t.id ? await put(`/backup/targets/${t.id}`, targetPayload()) : await post('/backup/targets', targetPayload())
  editTarget.value = null; toast('Gespeichert', 'success'); load()
}
async function removeTarget(t) {
  if (!confirm(`Backup-Ziel „${t.name}“ entfernen?${t.jobs ? ` ${t.jobs} Job(s) verwenden es.` : ''} Die Dateien am Ziel bleiben erhalten.`)) return
  await del(`/backup/targets/${t.id}`); load()
}
async function browseTarget(id) {
  browse.value = { target_id: id, files: [], loading: true }
  try { browse.value.files = await get(`/backup/targets/${id}/files`) } finally { browse.value.loading = false }
}
function download(f) { location.href = `/api/backup/targets/${browse.value.target_id}/download?name=${encodeURIComponent(f.name)}` }

// ---------------------------------------------------------------- restore
function startRestore(f) { restore.value = { target_id: browse.value.target_id, name: f.name, password: '', confirm: '' } }
async function doRestore() {
  busy.value = 'restore'
  try {
    const r = await post('/backup/restore', { target_id: restore.value.target_id, name: restore.value.name, password: restore.value.password || null })
    restarting(r.manifest)
  } finally { busy.value = '' }
}
async function doUpload() {
  busy.value = 'restore'
  try {
    const fd = new FormData(); fd.append('file', upload.value.file); fd.append('password', upload.value.password)
    const r = await fetch('/api/backup/restore/upload', { method: 'POST', body: fd, credentials: 'same-origin' })
    const data = await r.json()
    if (!r.ok) throw new Error(data.detail)
    restarting(data.manifest)
  } catch (e) { toast(e.message, 'error', 9000) } finally { busy.value = '' }
}
function confirmUpload() {
  if (confirm('Aktuellen Stand durch diese Sicherung ersetzen und den IT-Manager neu starten?')) doUpload()
}
function restarting(m) {
  restore.value = null
  toast(`Sicherung vom ${dt(m.created)} wird eingespielt – der IT-Manager startet neu …`, 'success', 15000)
  setTimeout(() => location.reload(), 9000)
}
const isConfigFile = f => /\.tar\.gz(\.enc)?$/.test(f.name)

// ---------------------------------------------------------------- backup logs (watch external backup log files)
const LOG_BADGE = { ok: 'ok', failed: 'crit', overdue: 'warn', pending: '', unknown: 'warn', error: 'crit' }
function openLogEdit(b) {
  editLog.value = b ? { ...b } : { name: '', host_id: hosts.value[0]?.id ?? null, path: '', lines: 400, sudo: false,
    success_pattern: '', failure_pattern: '', overdue_hours: 26, alert: true, enabled: true }
}
async function saveLog() {
  const b = editLog.value
  b.id ? await put(`/backup/logs/${b.id}`, b) : await post('/backup/logs', b)
  editLog.value = null; toast('Gespeichert', 'success'); load()
}
async function removeLog(b) {
  if (!confirm(`Protokoll-Überwachung „${b.name}“ entfernen? (Das Backup selbst bleibt unberührt.)`)) return
  await del(`/backup/logs/${b.id}`); load()
}
async function checkLog(b) {
  logBusy.value = `chk${b.id}`
  try {
    const r = await post(`/backup/logs/${b.id}/check`)
    const i = logs.value.findIndex(x => x.id === b.id); if (i >= 0) logs.value[i] = r
    if (logView.value?.id === b.id) logView.value = r
  } finally { logBusy.value = '' }
}
async function viewLog(b) {
  if (logView.value?.id === b.id) { logView.value = null; return }
  logView.value = await get(`/backup/logs/${b.id}`)
}
</script>

<template>
  <template v-if="!embed">
    <div class="page-head"><h1>Backups</h1><div class="spacer"></div>
      <template v-if="can('admin') && tab === 'jobs'">
        <button @click="openJob(null, 'host')">+ Server-Verzeichnisse</button>
        <button class="primary" @click="openJob(null, 'itm')">+ IT-Manager-Konfiguration</button>
      </template>
      <button v-if="can('admin') && tab === 'targets'" class="primary" @click="openTarget()">+ Ziel</button>
      <button v-if="can('admin') && tab === 'logs'" class="primary" @click="openLogEdit()">+ Protokoll</button>
      <a v-if="can('admin')" class="btn" href="/api/backup"
        title="Sofortige, unverschlüsselte Kopie der IT-Manager-Konfiguration – enthält Zugangsdaten, sicher aufbewahren!">⭳ Sofort-Export</a>
    </div>
    <div class="tabs">
      <button :class="{ active: tab === 'jobs' }" @click="setTab('jobs')">Jobs ({{ jobs.length }})</button>
      <button v-if="can('operator')" :class="{ active: tab === 'targets' }" @click="setTab('targets')">Ziele ({{ targets.length }})</button>
      <button :class="{ active: tab === 'runs' }" @click="setTab('runs')">Verlauf</button>
      <button :class="{ active: tab === 'logs' }" @click="setTab('logs')">Protokolle ({{ logs.length }})</button>
      <button v-if="can('admin')" :class="{ active: tab === 'restore' }" @click="setTab('restore')">Wiederherstellen</button>
    </div>
  </template>
  <div v-else class="row mb"><div class="spacer" style="flex:1"></div><button v-if="can('admin')" class="primary" @click="openTarget()">+ Ziel</button></div>

  <!-- JOBS -->
  <template v-if="tab === 'jobs'">
    <div v-if="!targets.length && can('admin')" class="card mb" style="border-color:var(--warn)">Zuerst ein <a href="#" @click.prevent="setTab('targets')">Backup-Ziel anlegen</a> (lokaler Ordner, SFTP, SMB, WebDAV/Nextcloud oder S3).</div>
    <div class="grid g2">
      <div v-for="j in jobs" :key="j.id" class="card" :style="{ opacity: j.enabled ? 1 : .6, borderColor: highlight === j.id ? 'var(--accent)' : undefined }">
        <div class="row between">
          <div class="row"><span class="dot" :class="j.running ? 'warn' : j.last_status === 'success' ? 'ok' : j.last_status === 'failed' ? 'crit' : ''"></span>
            <strong>{{ j.name }}</strong><span class="badge">{{ j.kind === 'itm' ? 'IT-Manager' : `Server: ${j.host_name}` }}</span>
            <span v-if="j.encrypt" class="badge ok" title="AES-256-GCM">🔒 verschlüsselt</span></div>
          <span v-if="j.running" class="badge running"><span class="spin" style="width:9px;height:9px"></span> läuft</span>
        </div>
        <table class="small mt">
          <tr v-if="j.kind === 'host'"><td class="muted">Verzeichnisse</td><td class="mono">{{ j.paths.join(', ') }}<span v-if="j.excludes.length" class="muted"> (ohne {{ j.excludes.join(', ') }})</span></td></tr>
          <tr v-else><td class="muted">Inhalt</td><td>Datenbank, Zertifikate, Branding, Schlüssel{{ j.include_metrics ? ', Messwert-Verlauf' : '' }}</td></tr>
          <tr><td class="muted">Ziel</td><td>{{ j.target_name || '– keins –' }}</td></tr>
          <tr><td class="muted">Zeitplan</td><td>{{ cronText(j.cron) }}<span v-if="j.next_run && j.enabled" class="muted"> · nächster Lauf {{ dt(j.next_run) }}</span></td></tr>
          <tr><td class="muted">Aufbewahrung</td><td>{{ j.retention_count ? `${j.retention_count} Sicherungen` : 'alle' }}{{ j.retention_days ? ` · max. ${j.retention_days} Tage` : '' }}</td></tr>
          <tr><td class="muted">Letzter Lauf</td><td><span v-if="j.last_status" class="badge" :class="j.last_status === 'success' ? 'ok' : 'crit'">{{ j.last_status === 'success' ? 'erfolgreich' : 'fehlgeschlagen' }}</span>
            {{ j.last_run ? ago(j.last_run) : 'noch nie' }}{{ j.last_size ? ` · ${bytes(j.last_size)}` : '' }}</td></tr>
        </table>
        <div class="row mt">
          <button v-if="can('operator')" class="sm primary" :disabled="j.running || busy === `run${j.id}`" @click="runNow(j)">▶ Jetzt sichern</button>
          <button class="sm" @click="setTab('runs')">Verlauf</button>
          <template v-if="can('admin')">
            <button class="sm" @click="openJob(j)">Bearbeiten</button>
            <button class="sm" @click="toggleJob(j)">{{ j.enabled ? 'Pausieren' : 'Aktivieren' }}</button>
            <button class="sm danger" @click="removeJob(j)">✕</button>
          </template>
        </div>
      </div>
    </div>
    <div v-if="!jobs.length" class="card empty">Noch keine Backup-Jobs. Empfehlung: täglich die IT-Manager-Konfiguration verschlüsselt auf ein externes Ziel (NAS/Nextcloud/S3).</div>
  </template>

  <!-- TARGETS -->
  <template v-if="tab === 'targets'">
    <div class="card table-wrap">
      <table>
        <thead><tr><th>Name</th><th>Typ</th><th>Ort</th><th>Jobs</th><th></th></tr></thead>
        <tr v-for="t in targets" :key="t.id">
          <td><strong>{{ t.name }}</strong></td><td><span class="badge">{{ t.type_label }}</span></td>
          <td class="mono small">{{ t.where }}</td><td>{{ t.jobs }}</td>
          <td class="right nowrap">
            <button class="sm" @click="browseTarget(t.id)">Dateien</button>
            <template v-if="can('admin')"><button class="sm" @click="openTarget(t)">Bearbeiten</button><button class="sm danger" @click="removeTarget(t)">✕</button></template>
          </td>
        </tr>
        <tr v-if="!targets.length"><td colspan="5" class="empty">Noch keine Backup-Ziele</td></tr>
      </table>
    </div>
    <p class="hint mt">Hinweis: Ein lokaler Ordner unter <code>/data</code> liegt auf demselben Server – für echte Ausfallsicherheit zusätzlich ein externes Ziel verwenden.</p>
  </template>

  <!-- RUNS -->
  <template v-if="tab === 'runs'">
    <div class="card table-wrap"><table>
      <thead><tr><th>Start</th><th>Job</th><th>Ziel</th><th>Status</th><th>Datei</th><th>Größe</th><th>Dauer</th><th>Ausgelöst</th></tr></thead>
      <template v-for="r in runs" :key="r.id">
        <tr class="click" @click="openLog = openLog === r.id ? null : r.id">
          <td class="small nowrap">{{ dt(r.started) }}</td><td>{{ r.job_name }}</td><td class="small">{{ r.target_name }}</td>
          <td><span class="badge" :class="r.status === 'success' ? 'ok' : r.status === 'failed' ? 'crit' : 'running'">{{ { success: 'erfolgreich', failed: 'fehlgeschlagen', running: 'läuft' }[r.status] }}</span></td>
          <td class="small mono">{{ r.filename }} <span v-if="r.encrypted">🔒</span></td><td class="small">{{ r.size ? bytes(r.size) : '–' }}</td>
          <td class="small">{{ r.finished ? Math.max(1, Math.round((new Date(r.finished) - new Date(r.started)) / 1000)) + ' s' : '…' }}</td>
          <td class="small muted">{{ r.triggered_by }}</td>
        </tr>
        <tr v-if="openLog === r.id"><td colspan="8"><pre>{{ r.log || '–' }}</pre></td></tr>
      </template>
      <tr v-if="!runs.length"><td colspan="8" class="empty">Noch keine Läufe</td></tr>
    </table></div>
  </template>

  <!-- LOGS: watch external backup log files -->
  <template v-if="tab === 'logs'">
    <p class="muted">Überwacht Logdateien externer Backups (z. B. mailcow-Backup per Cron). Das Backup selbst läuft weiter wo es ist –
      hier wird sein Protokoll gelesen, der letzte Lauf als OK/Fehler/überfällig bewertet und – wenn gewünscht – bei Problemen ein Alarm ausgelöst.</p>
    <div class="grid g2">
      <div v-for="b in logs" :key="b.id" class="card" :style="{ opacity: b.enabled ? 1 : .6 }">
        <div class="row between">
          <div class="row"><span class="dot" :class="LOG_BADGE[b.last_status] || ''"></span><strong>{{ b.name }}</strong>
            <span v-if="b.host_name" class="badge">{{ b.host_name }}</span></div>
          <span v-if="b.last_status" class="badge" :class="LOG_BADGE[b.last_status] || ''">{{ b.status_label }}</span>
        </div>
        <table class="small mt">
          <tr><td class="muted">Datei</td><td class="mono">{{ b.path }}</td></tr>
          <tr><td class="muted">Letzter Lauf</td><td>{{ b.last_run ? ago(b.last_run) : '–' }}{{ b.last_size ? ` · ${bytes(b.last_size)}` : '' }}</td></tr>
          <tr><td class="muted">Geprüft</td><td>{{ b.last_checked ? ago(b.last_checked) : 'noch nie' }}<span v-if="b.overdue_hours" class="muted"> · erwartet alle {{ b.overdue_hours }} h</span></td></tr>
          <tr v-if="b.last_error"><td class="muted">Hinweis</td><td :style="{ color: b.last_status === 'ok' ? '' : 'var(--crit)' }">{{ b.last_error }}</td></tr>
        </table>
        <div class="row mt">
          <button class="sm" :disabled="logBusy === `chk${b.id}`" @click="checkLog(b)"><span v-if="logBusy === `chk${b.id}`" class="spin" style="width:9px;height:9px"></span> Jetzt prüfen</button>
          <button class="sm primary" @click="viewLog(b)">{{ logView?.id === b.id ? 'Protokoll ausblenden' : 'Protokoll anzeigen' }}</button>
          <template v-if="can('admin')">
            <button class="sm" @click="openLogEdit(b)">Bearbeiten</button>
            <button class="sm danger" @click="removeLog(b)">✕</button>
          </template>
        </div>
        <pre v-if="logView?.id === b.id" class="logbox mt">{{ logView.content || 'Kein Inhalt / Datei noch nicht vorhanden.' }}</pre>
      </div>
    </div>
    <div v-if="!logs.length" class="card empty">Noch keine überwachten Protokolle. Mit „+ Protokoll“ eine Backup-Logdatei (Host + Pfad) hinzufügen.</div>
  </template>

  <!-- RESTORE -->
  <template v-if="tab === 'restore'">
    <div class="card mb" style="border-color:var(--warn)">
      <strong>Wiederherstellung der IT-Manager-Konfiguration</strong>
      <p class="small muted" style="margin:6px 0 0">Ersetzt Datenbank, Zertifikate, Branding und Schlüssel durch den Stand der Sicherung und startet den IT-Manager neu.
        Der aktuelle Stand wird vorher automatisch nach <code>/data/pre-restore-…</code> verschoben. Server-Verzeichnis-Sicherungen lädst du über „Dateien“ herunter und spielst sie auf dem Server selbst zurück.</p>
    </div>
    <div class="grid g2">
      <div class="card">
        <h2>Aus einem Backup-Ziel</h2>
        <div class="row mb"><select v-model="browse.target_id" @change="browseTarget(browse.target_id)"><option :value="null">– Ziel wählen –</option>
          <option v-for="t in targets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.type_label }})</option></select></div>
        <p v-if="browse.loading" class="muted"><span class="spin"></span> lade …</p>
        <table v-else-if="browse.target_id" class="small">
          <tr v-for="f in browse.files.filter(isConfigFile)" :key="f.name"><td class="mono">{{ f.name }}</td><td>{{ bytes(f.size) }}</td>
            <td class="right"><button class="sm primary" @click="startRestore(f)">Wiederherstellen…</button></td></tr>
          <tr v-if="!browse.files.length"><td class="muted">{{ targetType(browse.target_id) === 'email' ? 'E-Mail-Sicherungen: Anhang aus dem Postfach rechts hochladen.' : 'Keine Dateien' }}</td></tr>
        </table>
      </div>
      <div class="card">
        <h2>Datei hochladen</h2>
        <div class="form">
          <input type="file" accept=".gz,.enc" @change="upload.file = $event.target.files[0]" />
          <label class="field"><span>Passwort (bei verschlüsselten Sicherungen)</span><input v-model="upload.password" type="password" autocomplete="off" /></label>
          <div><button class="primary" :disabled="!upload.file || busy === 'restore'" @click="confirmUpload">
            <span v-if="busy === 'restore'" class="spin"></span>Hochladen &amp; wiederherstellen</button></div>
        </div>
      </div>
    </div>
  </template>

  <!-- file browser modal (from targets tab) -->
  <Modal v-if="browse.target_id && tab === 'targets'" title="Dateien im Backup-Ziel" size="wide" @close="browse.target_id = null">
    <p v-if="browse.loading" class="muted"><span class="spin"></span> lade …</p>
    <table v-else class="small">
      <thead><tr><th>Datei</th><th>Größe</th><th>Datum</th><th></th></tr></thead>
      <tr v-for="f in browse.files" :key="f.name"><td class="mono">{{ f.name }}</td><td>{{ bytes(f.size) }}</td><td class="nowrap">{{ f.mtime ? dt(new Date(f.mtime * 1000)) : '–' }}</td>
        <td class="right nowrap"><button v-if="can('admin')" class="sm" @click="download(f)">⭳ Download</button>
          <button v-if="can('admin') && isConfigFile(f)" class="sm" @click="startRestore(f)">Wiederherstellen…</button></td></tr>
      <tr v-if="!browse.files.length"><td colspan="4" class="muted">{{ targetType(browse.target_id) === 'email' ? 'Sicherungen per E-Mail liegen im Postfach der Empfänger.' : 'Keine Dateien' }}</td></tr>
    </table>
  </Modal>

  <Modal v-if="restore" title="Sicherung wiederherstellen" @close="restore = null">
    <p>Datei: <span class="mono">{{ restore.name }}</span></p>
    <p class="small" style="color:var(--warn)">Der aktuelle Stand wird ersetzt (vorher gesichert), danach startet der IT-Manager neu. Nur IT-Manager-Konfigurationssicherungen sind möglich.</p>
    <div class="form">
      <label v-if="restore.name.endsWith('.enc')" class="field"><span>Backup-Passwort</span><input v-model="restore.password" type="password" autocomplete="off" /></label>
      <label class="field"><span>Zur Bestätigung „WIEDERHERSTELLEN“ eingeben</span><input v-model="restore.confirm" /></label>
    </div>
    <template #foot><button @click="restore = null">Abbrechen</button>
      <button class="primary" :disabled="restore.confirm !== 'WIEDERHERSTELLEN' || busy === 'restore'" @click="doRestore"><span v-if="busy === 'restore'" class="spin"></span>Wiederherstellen &amp; neu starten</button></template>
  </Modal>

  <!-- job editor -->
  <Modal v-if="editJob" :title="editJob.id ? 'Backup-Job bearbeiten' : editJob.kind === 'itm' ? 'IT-Manager-Konfiguration sichern' : 'Server-Verzeichnisse sichern'" size="wide" @close="editJob = null">
    <form class="form two" @submit.prevent="saveJob">
      <label class="field"><span>Name</span><input v-model="editJob.name" required /></label>
      <label class="field"><span>Ziel</span><select v-model="editJob.target_id"><option :value="null">– wählen –</option>
        <option v-for="t in targets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.type_label }})</option></select></label>
      <template v-if="editJob.kind === 'host'">
        <label class="field"><span>Host</span><select v-model="editJob.host_id"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
        <span></span>
        <label class="field"><span>Verzeichnisse (eins pro Zeile)</span><textarea v-model="editJob.pathsText" class="mono" style="min-height:80px"></textarea></label>
        <label class="field"><span>Ausschließen (Muster, eins pro Zeile)</span><textarea v-model="editJob.excludesText" class="mono" style="min-height:80px" placeholder="*/cache&#10;*.log&#10;/opt/stacks/*/data/tmp"></textarea></label>
        <label class="field"><span>Vorher-Befehl (optional, als root)</span><input v-model="editJob.pre_command" class="mono" placeholder="docker exec db mysqldump -A > /opt/stacks/db/dump.sql" /></label>
        <label class="field"><span>Nachher-Befehl (optional)</span><input v-model="editJob.post_command" class="mono" placeholder="rm -f /opt/stacks/db/dump.sql" /></label>
        <p class="hint full">Gesichert wird per SSH mit <code>tar</code> (sudo). Für konsistente Datenbanken einen Dump als Vorher-Befehl erzeugen oder die Container kurz stoppen.</p>
      </template>
      <label v-else class="check full"><input v-model="editJob.include_metrics" type="checkbox" /> Messwert-Verlauf, Protokolle und Ausführungs-Historie mitsichern (größer)</label>
      <label class="field"><span>Zeitplan (Cron)</span><input v-model="editJob.cron" class="mono" placeholder="leer = nur manuell" /></label>
      <label class="field"><span>Vorlage</span><select @change="editJob.cron = $event.target.value"><option value="">–</option><option v-for="(c, l) in PRESETS" :key="l" :value="c">{{ l }}</option></select></label>
      <label class="field"><span>Anzahl Sicherungen behalten (0 = alle)</span><input v-model.number="editJob.retention_count" type="number" min="0" /></label>
      <label class="field"><span>Maximales Alter in Tagen (0 = unbegrenzt)</span><input v-model.number="editJob.retention_days" type="number" min="0" /></label>
      <p v-if="targetType(editJob.target_id) === 'email'" class="hint full" style="color:var(--warn)">Ziel E-Mail: Verschlüsselung ist Pflicht, die Aufbewahrungsregel gilt nicht (Postfach wird nicht aufgeräumt).</p>
      <label class="check full"><input v-model="editJob.encrypt" type="checkbox" /> Verschlüsseln (AES-256-GCM) – dringend empfohlen, die Konfiguration enthält Zugangsdaten</label>
      <label v-if="editJob.encrypt" class="field full"><span>Backup-Passwort{{ editJob.password_set ? ' (gesetzt – leer lassen = unverändert)' : ' (mind. 10 Zeichen)' }}</span>
        <div class="row" style="flex-wrap:nowrap"><input v-model="editJob.password" :type="editJob.showPw ? 'text' : 'password'" autocomplete="new-password" class="mono" />
          <button type="button" @click="genPassword">Erzeugen</button></div>
        <span class="hint">Ohne dieses Passwort lassen sich die Sicherungen nicht mehr öffnen – z.B. im Passwort-Manager ablegen.</span></label>
      <label class="check full"><input v-model="editJob.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="editJob = null">Abbrechen</button><button class="primary" @click="saveJob">Speichern</button></template>
  </Modal>

  <!-- target editor -->
  <Modal v-if="editTarget" :title="editTarget.id ? 'Backup-Ziel bearbeiten' : 'Neues Backup-Ziel'" size="wide" @close="editTarget = null">
    <form class="form two" @submit.prevent="saveTarget">
      <label class="field"><span>Name</span><input v-model="editTarget.name" required placeholder="z.B. NAS Keller, Nextcloud" /></label>
      <label class="field"><span>Typ</span><select v-model="editTarget.type" @change="changeType"><option v-for="(l, k) in types" :key="k" :value="k">{{ l }}</option></select></label>
      <template v-if="editTarget.type === 'local'">
        <label class="field full"><span>Ordner im Container</span><input v-model="editTarget.config.path" class="mono" />
          <span class="hint">Standard <code>/data/backups</code> (im Stack-Ordner). Für ein anderes Laufwerk den Ordner in der compose.yaml als Volume einbinden.</span></label>
      </template>
      <template v-if="editTarget.type === 'sftp'">
        <div class="field full"><span>Zugang</span><div class="row">
          <label class="check"><input v-model="editTarget.sftpMode" type="radio" value="own" /> Eigene Zugangsdaten</label>
          <label class="check"><input v-model="editTarget.sftpMode" type="radio" value="host" /> SSH-Zugang eines Hosts verwenden</label></div></div>
        <template v-if="editTarget.sftpMode === 'host'">
          <label class="field"><span>Host</span><select v-model="editTarget.host_id"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select></label>
        </template>
        <template v-else>
          <label class="field"><span>Server</span><input v-model="editTarget.config.host" /></label>
          <label class="field"><span>Port</span><input v-model.number="editTarget.config.port" type="number" /></label>
          <label class="field"><span>Benutzer</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
          <label class="field"><span>Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
          <label class="field full"><span>oder privater Schlüssel{{ hasSecret('private_key') ? ' (gesetzt)' : '' }}</span><textarea v-model="editTarget.secrets.private_key" class="mono" style="min-height:60px"></textarea></label>
        </template>
        <label class="field full"><span>Zielordner (relativ zum Home oder absolut)</span><input v-model="editTarget.config.path" class="mono" /></label>
      </template>
      <template v-if="editTarget.type === 'smb'">
        <label class="field"><span>Server</span><input v-model="editTarget.config.server" placeholder="nas.local oder 192.168.1.5" /></label>
        <label class="field"><span>Freigabe</span><input v-model="editTarget.config.share" placeholder="backup" /></label>
        <label class="field"><span>Unterordner</span><input v-model="editTarget.config.path" class="mono" /></label>
        <label class="field"><span>Benutzer (ggf. DOMÄNE\\benutzer)</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
        <label class="check" style="align-self:end"><input v-model="editTarget.config.encrypt" type="checkbox" /> SMB3-Verschlüsselung erzwingen</label>
      </template>
      <template v-if="editTarget.type === 'webdav'">
        <label class="field full"><span>Ordner-URL</span><input v-model="editTarget.config.url" class="mono" />
          <span class="hint">Nextcloud: <code>https://cloud/remote.php/dav/files/BENUTZER/Ordner</code> – mit App-Passwort (Einstellungen → Sicherheit). Fehlende Ordner werden angelegt.</span></label>
        <label class="field"><span>Benutzer</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort / App-Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
        <label class="check full"><input v-model="editTarget.config.verify_tls" type="checkbox" /> TLS-Zertifikat prüfen</label>
      </template>
      <template v-if="editTarget.type === 's3'">
        <label class="field"><span>Endpoint (ohne https://)</span><input v-model="editTarget.config.endpoint" class="mono" /></label>
        <label class="field"><span>Bucket</span><input v-model="editTarget.config.bucket" /></label>
        <label class="field"><span>Präfix / Ordner</span><input v-model="editTarget.config.prefix" class="mono" /></label>
        <label class="field"><span>Region (optional)</span><input v-model="editTarget.config.region" placeholder="eu-central-1" /></label>
        <label class="field"><span>Access Key{{ hasSecret('access_key') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.access_key" type="password" autocomplete="off" /></label>
        <label class="field"><span>Secret Key{{ hasSecret('secret_key') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.secret_key" type="password" autocomplete="new-password" /></label>
        <label class="check full"><input v-model="editTarget.config.secure" type="checkbox" /> HTTPS</label>
        <p class="hint full">Funktioniert mit AWS S3, Hetzner Object Storage, Backblaze B2, Wasabi, MinIO, Garage, SeaweedFS. Tipp: Bucket mit Objektsperre/Versionierung schützt vor Ransomware.</p>
      </template>
      <template v-if="editTarget.type === 'email'">
        <label class="field full"><span>Empfänger (mehrere mit Komma)</span><input v-model="editTarget.config.recipients" placeholder="backup@firma.de, it@firma.de" /></label>
        <label class="field"><span>Max. Größe pro Mail (MB)</span><input v-model.number="editTarget.config.max_mb" type="number" min="1" /></label>
        <label class="field"><span>Betreff-Präfix</span><input v-model="editTarget.config.subject" /></label>
        <p class="hint full">Versand über den zentralen SMTP-Server (<router-link to="/integrations/smtp">Integrationen → E-Mail</router-link>). Viele Mailserver nehmen nur 10–25 MB an –
          geeignet für die IT-Manager-Konfiguration, für große Server-Sicherungen besser NAS/S3 verwenden. Verschlüsselung ist bei diesem Ziel Pflicht;
          alte Sicherungen werden nicht automatisch gelöscht. Zum Wiederherstellen den Anhang speichern und unter „Wiederherstellen“ hochladen.
          „Verbindung testen“ verschickt eine kleine Test-Mail.</p>
      </template>
      <div class="full row"><button type="button" :disabled="busy === 'test'" @click="testTarget"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button>
        <span v-if="testMsg" class="small" style="color:var(--ok)">{{ testMsg }}</span></div>
    </form>
    <template #foot><button @click="editTarget = null">Abbrechen</button><button class="primary" @click="saveTarget">Speichern</button></template>
  </Modal>

  <!-- backup-log editor -->
  <Modal v-if="editLog" :title="editLog.id ? 'Protokoll-Überwachung bearbeiten' : 'Backup-Protokoll überwachen'" size="wide" @close="editLog = null">
    <form class="form two" @submit.prevent="saveLog">
      <label class="field"><span>Name</span><input v-model="editLog.name" required placeholder="z. B. mailcow-Backup" /></label>
      <label class="field"><span>Host</span><select v-model="editLog.host_id"><option :value="null">– wählen –</option>
        <option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <label class="field full"><span>Pfad der Logdatei (auf dem Host)</span><input v-model="editLog.path" class="mono" placeholder="/var/log/mailcow-backup.log" required /></label>
      <label class="field"><span>Anzuzeigende Zeilen</span><input v-model.number="editLog.lines" type="number" min="20" max="5000" /></label>
      <label class="field"><span>Überfällig nach (Stunden, 0 = aus)</span><input v-model.number="editLog.overdue_hours" type="number" min="0" /></label>
      <label class="field full"><span>Fehler-Muster (Regex, optional)</span><input v-model="editLog.failure_pattern" class="mono" placeholder="leer = Standard (error|failed|…)" /></label>
      <label class="field full"><span>Erfolgs-Muster (Regex, optional)</span><input v-model="editLog.success_pattern" class="mono" placeholder="z. B. Backup finished|completed successfully" /></label>
      <label class="check"><input v-model="editLog.sudo" type="checkbox" /> mit sudo lesen (bei root-only-Logs)</label>
      <label class="check"><input v-model="editLog.alert" type="checkbox" /> Alarm „Backup fehlgeschlagen“ bei Fehler/überfällig</label>
      <label class="check full"><input v-model="editLog.enabled" type="checkbox" /> aktiv (alle 15 Min. automatisch prüfen)</label>
      <p class="hint full">Gelesen wird per <code>tail</code> über den Agent/SSH des Hosts. „Erfolgs-Muster“ setzen, wenn das Log eine klare
        Abschlusszeile schreibt – dann gilt ein Lauf nur als OK, wenn diese vorkommt.</p>
    </form>
    <template #foot><button @click="editLog = null">Abbrechen</button><button class="primary" @click="saveLog">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.logbox { max-height: 50vh; overflow: auto; font-family: var(--mono); font-size: 12px; line-height: 1.45;
  white-space: pre-wrap; word-break: break-word; background: var(--bg-elev, #0d1117); padding: 10px; border-radius: var(--radius); }
</style>
