<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, bytes, dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const route = useRoute()
const router = useRouter()
const tab = ref(route.query.tab || 'jobs')
const jobs = ref([])
const targets = ref([])
const runs = ref([])
const logs = ref([])
const hosts = ref([])
const types = ref({})
const loading = ref(true)
const editJob = ref(null)
const editTarget = ref(null)
const editLog = ref(null)
const logView = ref(null)
const logBusy = ref('')
const busy = ref('')
const testMsg = ref('')
const openLog = ref(null)
const browse = ref({ target_id: null, files: [], loading: false })
const restore = ref(null)
const upload = ref({ file: null, password: '' })

async function load() {
  try {
    ;[jobs.value, runs.value, types.value] = await Promise.all([get('/backup/jobs'), get('/backup/runs?limit=200'), get('/backup/meta').then(m => m.types)])
    if (can('operator')) [targets.value, logs.value] = await Promise.all([get('/backup/targets'), get('/backup/logs')])
    if (can('admin')) hosts.value = await get('/hosts', { silent: true }).catch(() => [])
  } finally { loading.value = false }
}
onMounted(load)
const off = on('backup', load)
const offLog = on('backuplog', () => get('/backup/logs').then(l => { logs.value = l }).catch(() => {}))
onBeforeUnmount(() => { off(); offLog() })
function setTab(t) { tab.value = t; router.replace({ query: { tab: t } }) }

// ---- jobs ----
const PRESETS = { 'Täglich 02:00': '0 2 * * *', 'Täglich 22:30': '30 22 * * *', 'Werktags 23:00': '0 23 * * 1-5', 'Sonntags 03:00': '0 3 * * 0', 'Stündlich': '0 * * * *' }
function openJob(j, kind = 'itm') {
  editJob.value = j ? { ...j, pathsText: j.paths.join('\n'), excludesText: j.excludes.join('\n'), password: '' }
    : { name: kind === 'itm' ? 'IT-Manager-Konfiguration' : '', kind, host_id: hosts.value[0]?.id ?? null, pathsText: kind === 'host' ? '/etc\n/opt/stacks' : '',
        excludesText: '', pre_command: '', post_command: '', include_metrics: false, target_id: targets.value[0]?.id ?? null,
        cron: '0 2 * * *', retention_count: 14, retention_days: 0, encrypt: true, password: '', enabled: true }
}
function genPassword() {
  const a = new Uint8Array(18); crypto.getRandomValues(a)
  editJob.value.password = btoa(String.fromCharCode(...a)).replace(/[+/=]/g, '').slice(0, 24); editJob.value.showPw = true
}
async function saveJob() {
  const j = editJob.value
  if (!j.name?.trim()) { toast('Name fehlt', 'error'); return }
  const data = { ...j, paths: j.pathsText.split('\n').map(s => s.trim()).filter(Boolean), excludes: j.excludesText.split('\n').map(s => s.trim()).filter(Boolean) }
  try {
    j.id ? await put(`/backup/jobs/${j.id}`, data) : await post('/backup/jobs', data)
    toast(j.password ? 'Gespeichert. Backup-Passwort sicher notieren – ohne es sind die Sicherungen nicht lesbar!' : 'Gespeichert', 'success', j.password ? 9000 : 3000)
    editJob.value = null; load()
  } catch {}
}
async function removeJob(j) {
  if (!confirm(`Backup-Job „${j.name}“ löschen? Gespeicherte Sicherungen bleiben am Ziel erhalten.`)) return
  try { await del(`/backup/jobs/${j.id}`); load() } catch {}
}
async function runNow(j) {
  if (!confirm(`Backup „${j.name}“ jetzt starten?`)) return
  busy.value = `run${j.id}`
  try { await post(`/backup/jobs/${j.id}/run`); toast(`Backup „${j.name}“ gestartet`, 'success'); setTimeout(load, 900) } catch {} finally { busy.value = '' }
}
async function toggleJob(j) { try { await put(`/backup/jobs/${j.id}`, { ...j, password: '', paths: j.paths, excludes: j.excludes }); load() } catch {} }
function cronText(c) { return Object.entries(PRESETS).find(([, v]) => v === c)?.[0] || c || 'nur manuell' }

// ---- targets ----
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
  catch {} finally { busy.value = '' }
}
async function saveTarget() {
  const t = editTarget.value
  if (!t.name?.trim()) { toast('Name fehlt', 'error'); return }
  try { t.id ? await put(`/backup/targets/${t.id}`, targetPayload()) : await post('/backup/targets', targetPayload()); editTarget.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function removeTarget(t) {
  if (!confirm(`Backup-Ziel „${t.name}“ entfernen?${t.jobs ? ` ${t.jobs} Job(s) verwenden es.` : ''} Die Dateien am Ziel bleiben erhalten.`)) return
  try { await del(`/backup/targets/${t.id}`); load() } catch {}
}
async function browseTarget(id) {
  browse.value = { target_id: id, files: [], loading: true }
  try { browse.value.files = await get(`/backup/targets/${id}/files`) } catch {} finally { browse.value.loading = false }
}
function download(f) { location.href = `/api/backup/targets/${browse.value.target_id}/download?name=${encodeURIComponent(f.name)}` }

// ---- restore ----
const isConfigFile = f => /\.tar\.gz(\.enc)?$/.test(f.name)
function startRestore(f) { restore.value = { target_id: browse.value.target_id, name: f.name, password: '', confirm: '' } }
async function doRestore() {
  busy.value = 'restore'
  try { const r = await post('/backup/restore', { target_id: restore.value.target_id, name: restore.value.name, password: restore.value.password || null }); restarting(r.manifest) }
  catch {} finally { busy.value = '' }
}
function confirmUpload() { if (confirm('Aktuellen Stand durch diese Sicherung ersetzen und den IT-Manager neu starten?')) doUpload() }
async function doUpload() {
  busy.value = 'restore'
  try {
    const fd = new FormData(); fd.append('file', upload.value.file); fd.append('password', upload.value.password)
    const r = await fetch('/api/backup/restore/upload', { method: 'POST', body: fd, credentials: 'same-origin' })
    const data = await r.json(); if (!r.ok) throw new Error(data.detail)
    restarting(data.manifest)
  } catch (e) { toast(e.message, 'error', 9000) } finally { busy.value = '' }
}
function restarting(m) {
  restore.value = null
  toast(`Sicherung vom ${dt(m.created)} wird eingespielt – der IT-Manager startet neu …`, 'success', 15000)
  setTimeout(() => location.reload(), 9000)
}

// ---- backup log monitors ----
const LOG_BADGE = { ok: 'ok', failed: 'crit', overdue: 'warn', pending: '', unknown: 'warn', error: 'crit' }
function openLogEdit(b) {
  editLog.value = b ? { ...b } : { name: '', host_id: hosts.value[0]?.id ?? null, path: '', lines: 400, sudo: false,
    success_pattern: '', failure_pattern: '', overdue_hours: 26, alert: true, enabled: true }
}
async function saveLog() {
  const b = editLog.value
  if (!b.name?.trim() || !b.path?.trim()) { toast('Name und Pfad nötig', 'error'); return }
  try { b.id ? await put(`/backup/logs/${b.id}`, b) : await post('/backup/logs', b); editLog.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function removeLog(b) {
  if (!confirm(`Protokoll-Überwachung „${b.name}“ entfernen? (Das Backup selbst bleibt unberührt.)`)) return
  try { await del(`/backup/logs/${b.id}`); load() } catch {}
}
async function checkLog(b) {
  logBusy.value = `chk${b.id}`
  try { const r = await post(`/backup/logs/${b.id}/check`); const i = logs.value.findIndex(x => x.id === b.id); if (i >= 0) logs.value[i] = r; if (logView.value?.id === b.id) logView.value = r }
  catch {} finally { logBusy.value = '' }
}
async function viewLog(b) { if (logView.value?.id === b.id) { logView.value = null; return } logView.value = await get(`/backup/logs/${b.id}`) }

const st = j => j.running ? ['warn', 'läuft'] : j.last_status === 'success' ? ['ok', 'erfolgreich'] : j.last_status === 'failed' ? ['crit', 'fehlgeschlagen'] : ['', 'noch nie']
</script>

<template>
  <div class="row wrap" style="margin-bottom:14px;gap:8px">
    <div class="pill-picker">
      <button :class="{ active: tab === 'jobs' }" @click="setTab('jobs')">Jobs {{ jobs.length }}</button>
      <button v-if="can('operator')" :class="{ active: tab === 'targets' }" @click="setTab('targets')">Ziele {{ targets.length }}</button>
      <button :class="{ active: tab === 'runs' }" @click="setTab('runs')">Verlauf</button>
      <button :class="{ active: tab === 'logs' }" @click="setTab('logs')">Protokolle {{ logs.length }}</button>
      <button v-if="can('admin')" :class="{ active: tab === 'restore' }" @click="setTab('restore')">Wiederherstellen</button>
    </div>
    <div class="right row wrap" style="gap:6px">
      <template v-if="can('admin') && tab === 'jobs'">
        <button class="btn sm ghost" @click="openJob(null, 'host')">+ Server-Verzeichnisse</button>
        <button class="btn sm" @click="openJob(null, 'itm')">+ IT-Manager-Konfiguration</button>
      </template>
      <button v-if="can('admin') && tab === 'targets'" class="btn sm" @click="openTarget()">+ Ziel</button>
      <button v-if="can('admin') && tab === 'logs'" class="btn sm" @click="openLogEdit()">+ Protokoll</button>
      <a v-if="can('admin')" class="btn sm ghost" href="/api/backup" title="Sofortige, unverschlüsselte Kopie der Konfiguration – enthält Zugangsdaten!">⭳ Sofort-Export</a>
    </div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 3" :key="i" class="skeleton" style="height:150px"></div></div>

  <!-- JOBS -->
  <template v-else-if="tab === 'jobs'">
    <div v-if="!targets.length && can('admin')" class="card" style="border-color:var(--warn);margin-bottom:14px">Zuerst ein <a href="#" @click.prevent="setTab('targets')">Backup-Ziel anlegen</a> (lokal, SFTP, SMB, WebDAV/Nextcloud oder S3).</div>
    <div v-if="!jobs.length" class="empty"><div class="big">⛁</div>Noch keine Backup-Jobs</div>
    <div v-else class="grid cards">
      <div v-for="j in jobs" :key="j.id" class="ecard" :style="{ opacity: j.enabled ? 1 : .6 }">
        <div class="head">
          <div class="avatar">{{ j.kind === 'itm' ? '◧' : '⛁' }}</div>
          <div class="grow" style="min-width:0">
            <div class="name ellipsis">{{ j.name }}</div>
            <div class="meta ellipsis">{{ j.kind === 'itm' ? 'IT-Manager' : `Server: ${j.host_name}` }}</div>
          </div>
          <span class="badge" :class="st(j)[0]"><span class="dot" :class="st(j)[0]"></span>{{ st(j)[1] }}</span>
        </div>
        <div class="list" style="margin-top:2px">
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Ziel</div><span class="small right ellipsis">{{ j.target_name || '– keins –' }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Zeitplan</div><span class="small right ellipsis">{{ cronText(j.cron) }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Aufbewahrung</div><span class="small">{{ j.retention_count ? `${j.retention_count}×` : 'alle' }}{{ j.retention_days ? ` · ${j.retention_days} T` : '' }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Letzter Lauf</div><span class="small">{{ j.last_run ? ago(j.last_run) : 'noch nie' }}{{ j.last_size ? ` · ${bytes(j.last_size)}` : '' }}</span></div>
        </div>
        <div class="row wrap" style="gap:6px">
          <span v-if="j.encrypt" class="badge ok">🔒</span>
          <button v-if="can('operator')" class="btn sm" :disabled="j.running || busy === `run${j.id}`" @click="runNow(j)">▶ Jetzt</button>
          <template v-if="can('admin')">
            <button class="btn sm ghost" @click="openJob(j)">Bearbeiten</button>
            <button class="btn sm ghost" @click="toggleJob(j)">{{ j.enabled ? 'Pausieren' : 'Aktivieren' }}</button>
            <button class="icon-btn sm" style="color:var(--crit)" @click="removeJob(j)">🗑</button>
          </template>
        </div>
      </div>
    </div>
  </template>

  <!-- TARGETS -->
  <template v-else-if="tab === 'targets'">
    <div v-if="!targets.length" class="empty"><div class="big">⛁</div>Noch keine Backup-Ziele</div>
    <div v-else class="card">
      <div class="list">
        <div v-for="t in targets" :key="t.id" class="list-row" style="padding:10px 2px">
          <div class="grow" style="min-width:0">
            <div class="ellipsis"><strong>{{ t.name }}</strong> <span class="badge" style="margin-left:4px">{{ t.type_label }}</span></div>
            <div class="meta muted ellipsis mono">{{ t.where }}<template v-if="t.jobs"> · {{ t.jobs }} Job(s)</template></div>
          </div>
          <div class="row nowrap" style="gap:4px">
            <button class="btn sm ghost" @click="browseTarget(t.id)">Dateien</button>
            <template v-if="can('admin')"><button class="icon-btn sm" title="Bearbeiten" @click="openTarget(t)">✎</button><button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="removeTarget(t)">🗑</button></template>
          </div>
        </div>
      </div>
    </div>
    <div class="muted small" style="margin-top:10px">Ein lokaler Ordner liegt auf demselben Server – für Ausfallsicherheit zusätzlich ein externes Ziel verwenden.</div>
  </template>

  <!-- RUNS -->
  <template v-else-if="tab === 'runs'">
    <div v-if="!runs.length" class="empty"><div class="big">☰</div>Noch keine Läufe</div>
    <div v-else class="card"><div class="list">
      <template v-for="r in runs" :key="r.id">
        <div class="list-row link" style="padding:9px 2px" @click="openLog = openLog === r.id ? null : r.id">
          <span class="dot" :class="r.status === 'success' ? 'ok' : r.status === 'failed' ? 'crit' : 'warn'"></span>
          <div class="grow" style="min-width:0">
            <div class="ellipsis"><strong>{{ r.job_name }}</strong> <span class="muted small">{{ r.target_name }}</span></div>
            <div class="meta muted ellipsis mono">{{ dt(r.started) }}<template v-if="r.filename"> · {{ r.filename }}</template><template v-if="r.encrypted"> 🔒</template></div>
          </div>
          <span class="small muted nowrap">{{ r.size ? bytes(r.size) : '–' }}</span>
        </div>
        <div v-if="openLog === r.id" class="list-row" style="padding:0 2px 10px"><pre class="code-block" style="white-space:pre-wrap;max-height:40vh;width:100%">{{ r.log || '–' }}</pre></div>
      </template>
    </div></div>
  </template>

  <!-- LOGS -->
  <template v-else-if="tab === 'logs'">
    <div class="muted small" style="margin-bottom:12px;max-width:90ch">Überwacht Logdateien externer Backups (z. B. mailcow-Backup per Cron): liest das Protokoll per <code>tail</code> über Agent/SSH, bewertet den letzten Lauf und alarmiert optional bei Problemen.</div>
    <div v-if="!logs.length" class="empty"><div class="big">▤</div>Noch keine überwachten Protokolle</div>
    <div v-else class="grid cards">
      <div v-for="b in logs" :key="b.id" class="ecard" :style="{ opacity: b.enabled ? 1 : .6 }">
        <div class="head">
          <div class="avatar">▤</div>
          <div class="grow" style="min-width:0"><div class="name ellipsis">{{ b.name }}</div><div class="meta ellipsis">{{ b.host_name || '' }}</div></div>
          <span v-if="b.last_status" class="badge" :class="LOG_BADGE[b.last_status] || ''">{{ b.status_label }}</span>
        </div>
        <div class="list" style="margin-top:2px">
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Datei</div><span class="small right ellipsis mono">{{ b.path }}</span></div>
          <div class="list-row" style="padding:6px 2px"><div class="grow dim">Letzter Lauf</div><span class="small">{{ b.last_run ? ago(b.last_run) : '–' }}</span></div>
          <div v-if="b.last_error" class="list-row" style="padding:6px 2px"><div class="grow dim">Hinweis</div><span class="small right ellipsis" :style="{ color: b.last_status === 'ok' ? '' : 'var(--crit)' }">{{ b.last_error }}</span></div>
        </div>
        <div class="row wrap" style="gap:6px">
          <button class="btn sm ghost" :disabled="logBusy === `chk${b.id}`" @click="checkLog(b)"><span v-if="logBusy === `chk${b.id}`" class="spin" style="width:12px;height:12px;border-width:2px"></span><span v-else>Jetzt prüfen</span></button>
          <button class="btn sm ghost" @click="viewLog(b)">{{ logView?.id === b.id ? 'ausblenden' : 'Protokoll' }}</button>
          <template v-if="can('admin')"><button class="btn sm ghost" @click="openLogEdit(b)">Bearbeiten</button><button class="icon-btn sm" style="color:var(--crit)" @click="removeLog(b)">🗑</button></template>
        </div>
        <pre v-if="logView?.id === b.id" class="code-block" style="white-space:pre-wrap;max-height:40vh;margin-top:8px">{{ logView.content || 'Kein Inhalt / Datei noch nicht vorhanden.' }}</pre>
      </div>
    </div>
  </template>

  <!-- RESTORE -->
  <template v-else-if="tab === 'restore'">
    <div class="card" style="border-color:var(--warn);margin-bottom:14px">
      <strong>Wiederherstellung der IT-Manager-Konfiguration</strong>
      <div class="muted small" style="margin-top:6px">Ersetzt Datenbank, Zertifikate, Branding und Schlüssel durch den Stand der Sicherung und startet den IT-Manager neu. Der aktuelle Stand wird vorher automatisch nach <code>/data/pre-restore-…</code> gesichert. Server-Verzeichnis-Sicherungen über „Dateien" herunterladen und auf dem Server selbst zurückspielen.</div>
    </div>
    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap:18px">
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Aus einem Backup-Ziel</h3>
        <select v-model="browse.target_id" style="margin-bottom:10px" @change="browseTarget(browse.target_id)"><option :value="null">– Ziel wählen –</option>
          <option v-for="t in targets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.type_label }})</option></select>
        <div v-if="browse.loading" class="row" style="justify-content:center;padding:20px"><span class="spin"></span></div>
        <div v-else-if="browse.target_id" class="list">
          <div v-for="f in browse.files.filter(isConfigFile)" :key="f.name" class="list-row" style="padding:8px 2px">
            <div class="grow mono small ellipsis">{{ f.name }}</div><span class="muted small">{{ bytes(f.size) }}</span>
            <button class="btn sm ghost" @click="startRestore(f)">Wiederherstellen …</button>
          </div>
          <div v-if="!browse.files.filter(isConfigFile).length" class="muted small" style="padding:12px">{{ targetType(browse.target_id) === 'email' ? 'E-Mail-Sicherungen: Anhang rechts hochladen.' : 'Keine Konfigurations-Sicherungen' }}</div>
        </div>
      </div>
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Datei hochladen</h3>
        <input type="file" accept=".gz,.enc" style="margin-bottom:10px" @change="upload.file = $event.target.files[0]" />
        <label class="field"><span>Passwort (bei verschlüsselten Sicherungen)</span><input v-model="upload.password" type="password" autocomplete="off" /></label>
        <button class="btn" style="margin-top:10px" :disabled="!upload.file || busy === 'restore'" @click="confirmUpload"><span v-if="busy === 'restore'" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Hochladen & wiederherstellen</span></button>
      </div>
    </div>
  </template>

  <!-- file browser modal -->
  <Modal v-if="browse.target_id && tab === 'targets'" title="Dateien im Backup-Ziel" size="wide" @close="browse.target_id = null">
    <div v-if="browse.loading" class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div>
    <div v-else class="list">
      <div v-for="f in browse.files" :key="f.name" class="list-row" style="padding:8px 2px">
        <div class="grow mono small ellipsis">{{ f.name }}</div>
        <span class="muted small nowrap">{{ bytes(f.size) }}<template v-if="f.mtime"> · {{ dt(new Date(f.mtime * 1000)) }}</template></span>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="btn sm ghost" @click="download(f)">⭳</button>
          <button v-if="isConfigFile(f)" class="btn sm ghost" @click="startRestore(f)">Wiederherstellen</button>
        </div>
      </div>
      <div v-if="!browse.files.length" class="muted small" style="padding:16px">{{ targetType(browse.target_id) === 'email' ? 'Sicherungen per E-Mail liegen im Postfach.' : 'Keine Dateien' }}</div>
    </div>
  </Modal>

  <!-- restore confirm -->
  <Modal v-if="restore" title="Sicherung wiederherstellen" @close="restore = null">
    <p style="margin:0">Datei: <span class="mono">{{ restore.name }}</span></p>
    <p class="small" style="color:var(--warn)">Der aktuelle Stand wird ersetzt (vorher gesichert), danach startet der IT-Manager neu. Nur Konfigurations-Sicherungen sind möglich.</p>
    <label v-if="restore.name.endsWith('.enc')" class="field"><span>Backup-Passwort</span><input v-model="restore.password" type="password" autocomplete="off" /></label>
    <label class="field"><span>Zur Bestätigung „WIEDERHERSTELLEN" eingeben</span><input v-model="restore.confirm" /></label>
    <template #foot>
      <button class="btn ghost" @click="restore = null">Abbrechen</button>
      <button class="btn" :disabled="restore.confirm !== 'WIEDERHERSTELLEN' || busy === 'restore'" @click="doRestore"><span v-if="busy === 'restore'" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Wiederherstellen & neu starten</span></button>
    </template>
  </Modal>

  <!-- job editor -->
  <Modal v-if="editJob" :title="editJob.id ? 'Backup-Job bearbeiten' : editJob.kind === 'itm' ? 'IT-Manager-Konfiguration sichern' : 'Server-Verzeichnisse sichern'" size="wide" @close="editJob = null">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="editJob.name" /></label>
      <label class="field"><span>Ziel</span><select v-model="editJob.target_id"><option :value="null">– wählen –</option><option v-for="t in targets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.type_label }})</option></select></label>
    </div>
    <template v-if="editJob.kind === 'host'">
      <label class="field"><span>Host</span><select v-model="editJob.host_id"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <div class="fg2">
        <label class="field"><span>Verzeichnisse (eins pro Zeile)</span><textarea v-model="editJob.pathsText" class="mono" style="width:100%;min-height:80px"></textarea></label>
        <label class="field"><span>Ausschließen (Muster)</span><textarea v-model="editJob.excludesText" class="mono" style="width:100%;min-height:80px" placeholder="*/cache&#10;*.log"></textarea></label>
      </div>
      <label class="field"><span>Vorher-Befehl (optional, als root)</span><input v-model="editJob.pre_command" class="mono" placeholder="docker exec db mysqldump -A > /opt/stacks/db/dump.sql" /></label>
      <label class="field"><span>Nachher-Befehl (optional)</span><input v-model="editJob.post_command" class="mono" /></label>
    </template>
    <label v-else class="row" style="gap:8px"><input v-model="editJob.include_metrics" type="checkbox" style="width:auto" /> Messwert-Verlauf, Protokolle & Historie mitsichern (größer)</label>
    <div class="fg2">
      <label class="field"><span>Zeitplan (Cron)</span><input v-model="editJob.cron" class="mono" placeholder="leer = nur manuell" /></label>
      <label class="field"><span>Vorlage</span><select @change="editJob.cron = $event.target.value"><option value="">–</option><option v-for="(c, l) in PRESETS" :key="l" :value="c">{{ l }}</option></select></label>
      <label class="field"><span>Sicherungen behalten (0 = alle)</span><input v-model.number="editJob.retention_count" type="number" min="0" /></label>
      <label class="field"><span>Max. Alter in Tagen (0 = unbegrenzt)</span><input v-model.number="editJob.retention_days" type="number" min="0" /></label>
    </div>
    <label class="row" style="gap:8px"><input v-model="editJob.encrypt" type="checkbox" style="width:auto" /> Verschlüsseln (AES-256-GCM) – dringend empfohlen</label>
    <label v-if="editJob.encrypt" class="field"><span>Backup-Passwort{{ editJob.password_set ? ' (gesetzt – leer = unverändert)' : ' (mind. 10 Zeichen)' }}</span>
      <div class="row" style="flex-wrap:nowrap;gap:6px"><input v-model="editJob.password" :type="editJob.showPw ? 'text' : 'password'" autocomplete="new-password" class="mono" style="flex:1" />
        <button type="button" class="btn sm ghost" @click="genPassword">Erzeugen</button></div>
      <span class="muted small">Ohne dieses Passwort sind die Sicherungen nicht mehr lesbar – sicher ablegen.</span></label>
    <label class="row" style="gap:8px"><input v-model="editJob.enabled" type="checkbox" style="width:auto" /> aktiv</label>
    <template #foot><button class="btn ghost" @click="editJob = null">Abbrechen</button><button class="btn" @click="saveJob">Speichern</button></template>
  </Modal>

  <!-- target editor -->
  <Modal v-if="editTarget" :title="editTarget.id ? 'Backup-Ziel bearbeiten' : 'Neues Backup-Ziel'" size="wide" @close="editTarget = null">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="editTarget.name" placeholder="z. B. NAS Keller, Nextcloud" /></label>
      <label class="field"><span>Typ</span><select v-model="editTarget.type" @change="changeType"><option v-for="(l, k) in types" :key="k" :value="k">{{ l }}</option></select></label>
    </div>
    <template v-if="editTarget.type === 'local'">
      <label class="field"><span>Ordner im Container</span><input v-model="editTarget.config.path" class="mono" /><span class="muted small">Standard <code>/data/backups</code>. Für ein anderes Laufwerk als Volume einbinden.</span></label>
    </template>
    <template v-else-if="editTarget.type === 'sftp'">
      <div class="field"><span>Zugang</span><div class="row wrap" style="gap:12px">
        <label class="row" style="gap:5px"><input v-model="editTarget.sftpMode" type="radio" value="own" style="width:auto" /> eigene Zugangsdaten</label>
        <label class="row" style="gap:5px"><input v-model="editTarget.sftpMode" type="radio" value="host" style="width:auto" /> SSH-Zugang eines Hosts</label></div></div>
      <label v-if="editTarget.sftpMode === 'host'" class="field"><span>Host</span><select v-model="editTarget.host_id"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select></label>
      <template v-else>
        <div class="fg2">
          <label class="field"><span>Server</span><input v-model="editTarget.config.host" /></label>
          <label class="field"><span>Port</span><input v-model.number="editTarget.config.port" type="number" /></label>
          <label class="field"><span>Benutzer</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
          <label class="field"><span>Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
        </div>
        <label class="field"><span>oder privater Schlüssel{{ hasSecret('private_key') ? ' (gesetzt)' : '' }}</span><textarea v-model="editTarget.secrets.private_key" class="mono" style="width:100%;min-height:60px"></textarea></label>
      </template>
      <label class="field"><span>Zielordner (relativ zum Home oder absolut)</span><input v-model="editTarget.config.path" class="mono" /></label>
    </template>
    <template v-else-if="editTarget.type === 'smb'">
      <div class="fg2">
        <label class="field"><span>Server</span><input v-model="editTarget.config.server" placeholder="nas.local" /></label>
        <label class="field"><span>Freigabe</span><input v-model="editTarget.config.share" placeholder="backup" /></label>
        <label class="field"><span>Unterordner</span><input v-model="editTarget.config.path" class="mono" /></label>
        <label class="field"><span>Benutzer (ggf. DOMÄNE\\benutzer)</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
        <label class="row" style="gap:6px;align-self:end"><input v-model="editTarget.config.encrypt" type="checkbox" style="width:auto" /> SMB3-Verschlüsselung</label>
      </div>
    </template>
    <template v-else-if="editTarget.type === 'webdav'">
      <label class="field"><span>Ordner-URL</span><input v-model="editTarget.config.url" class="mono" /><span class="muted small">Nextcloud: <code>…/remote.php/dav/files/BENUTZER/Ordner</code> mit App-Passwort.</span></label>
      <div class="fg2">
        <label class="field"><span>Benutzer</span><input v-model="editTarget.config.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort / App-Passwort{{ hasSecret('password') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.password" type="password" autocomplete="new-password" /></label>
      </div>
      <label class="row" style="gap:6px"><input v-model="editTarget.config.verify_tls" type="checkbox" style="width:auto" /> TLS-Zertifikat prüfen</label>
    </template>
    <template v-else-if="editTarget.type === 's3'">
      <div class="fg2">
        <label class="field"><span>Endpoint (ohne https://)</span><input v-model="editTarget.config.endpoint" class="mono" /></label>
        <label class="field"><span>Bucket</span><input v-model="editTarget.config.bucket" /></label>
        <label class="field"><span>Präfix / Ordner</span><input v-model="editTarget.config.prefix" class="mono" /></label>
        <label class="field"><span>Region (optional)</span><input v-model="editTarget.config.region" placeholder="eu-central-1" /></label>
        <label class="field"><span>Access Key{{ hasSecret('access_key') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.access_key" type="password" autocomplete="off" /></label>
        <label class="field"><span>Secret Key{{ hasSecret('secret_key') ? ' (gesetzt)' : '' }}</span><input v-model="editTarget.secrets.secret_key" type="password" autocomplete="new-password" /></label>
      </div>
      <label class="row" style="gap:6px"><input v-model="editTarget.config.secure" type="checkbox" style="width:auto" /> HTTPS</label>
      <div class="muted small">AWS S3, Hetzner, Backblaze B2, Wasabi, MinIO … Bucket mit Objektsperre schützt vor Ransomware.</div>
    </template>
    <template v-else-if="editTarget.type === 'email'">
      <label class="field"><span>Empfänger (mehrere mit Komma)</span><input v-model="editTarget.config.recipients" placeholder="backup@firma.de, it@firma.de" /></label>
      <div class="fg2">
        <label class="field"><span>Max. Größe pro Mail (MB)</span><input v-model.number="editTarget.config.max_mb" type="number" min="1" /></label>
        <label class="field"><span>Betreff-Präfix</span><input v-model="editTarget.config.subject" /></label>
      </div>
      <div class="muted small">Versand über den zentralen <router-link to="/integrations/smtp">SMTP-Server</router-link>. Verschlüsselung Pflicht; alte Sicherungen werden nicht automatisch gelöscht.</div>
    </template>
    <div class="row" style="margin-top:4px;gap:10px">
      <button type="button" class="btn ghost" :disabled="busy === 'test'" @click="testTarget"><span v-if="busy === 'test'" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Verbindung testen</span></button>
      <span v-if="testMsg" class="small" style="color:var(--ok)">{{ testMsg }}</span>
    </div>
    <template #foot><button class="btn ghost" @click="editTarget = null">Abbrechen</button><button class="btn" @click="saveTarget">Speichern</button></template>
  </Modal>

  <!-- backup-log editor -->
  <Modal v-if="editLog" :title="editLog.id ? 'Protokoll-Überwachung bearbeiten' : 'Backup-Protokoll überwachen'" size="wide" @close="editLog = null">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="editLog.name" placeholder="z. B. mailcow-Backup" /></label>
      <label class="field"><span>Host</span><select v-model="editLog.host_id"><option :value="null">– wählen –</option><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select></label>
    </div>
    <label class="field"><span>Pfad der Logdatei (auf dem Host)</span><input v-model="editLog.path" class="mono" placeholder="/var/log/mailcow-backup.log" /></label>
    <div class="fg2">
      <label class="field"><span>Anzuzeigende Zeilen</span><input v-model.number="editLog.lines" type="number" min="20" max="5000" /></label>
      <label class="field"><span>Überfällig nach (Stunden, 0 = aus)</span><input v-model.number="editLog.overdue_hours" type="number" min="0" /></label>
    </div>
    <label class="field"><span>Fehler-Muster (Regex, optional)</span><input v-model="editLog.failure_pattern" class="mono" placeholder="leer = Standard" /></label>
    <label class="field"><span>Erfolgs-Muster (Regex, optional)</span><input v-model="editLog.success_pattern" class="mono" placeholder="z. B. Backup finished" /></label>
    <label class="row" style="gap:8px"><input v-model="editLog.sudo" type="checkbox" style="width:auto" /> mit sudo lesen (root-only-Logs)</label>
    <label class="row" style="gap:8px"><input v-model="editLog.alert" type="checkbox" style="width:auto" /> Alarm bei Fehler/überfällig</label>
    <label class="row" style="gap:8px"><input v-model="editLog.enabled" type="checkbox" style="width:auto" /> aktiv (alle 15 Min. prüfen)</label>
    <template #foot><button class="btn ghost" @click="editLog = null">Abbrechen</button><button class="btn" @click="saveLog">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
