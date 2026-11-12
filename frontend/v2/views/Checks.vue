<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, fmtValue } from '../../src/utils'
import Modal from '../components/Modal.vue'

const checks = ref([])
const problems = ref([])
const hosts = ref([])
const types = ref({})
const sources = ref({})
const loading = ref(true)
const running = ref({})
const edit = ref(null)
const testHost = ref(null)
const testResult = ref(null)
const busy = ref('')
let off

async function load() {
  try { [checks.value, problems.value, hosts.value] = await Promise.all([get('/checks'), get('/checks/problems'), get('/hosts')]) }
  finally { loading.value = false }
}
onMounted(async () => {
  try { const m = await get('/checks/meta'); types.value = m.types; sources.value = m.trigger_sources || {} } catch {}
  load()
  off = on('check', () => load())
})
onUnmounted(() => off && off())

const stats = computed(() => ({
  total: checks.value.length,
  problems: problems.value.length,
  hosts: new Set(problems.value.map(p => p.host_id)).size,
}))
function agg(c) {
  const n = c.counts || {}
  if (n.crit) return ['crit', `${n.crit} kritisch`]
  if (n.warn) return ['warn', `${n.warn} Warnung`]
  if (n.ok) return ['ok', 'OK']
  return ['', 'keine Daten']
}

const allTags = computed(() => [...new Set(hosts.value.flatMap(h => h.tags || []))].sort())
function toggleIn(arr, v) { const i = arr.indexOf(v); i >= 0 ? arr.splice(i, 1) : arr.push(v) }

// ---- editor (ported from the classic view) --------------------------------
const INTERVALS = [[60, '1 Minute'], [300, '5 Minuten'], [900, '15 Minuten'], [3600, '1 Stunde'], [21600, '6 Stunden'], [86400, '1 Tag']]
const VALUE_TYPES = ['command', 'process', 'file', 'http', 'tcp']
const DEFAULT_UNIT = { file: 'min', http: 'ms', tcp: 'ms', process: '' }
const WIN_LEVELS = [[1, 'Kritisch'], [2, 'Fehler'], [3, 'Warnung'], [4, 'Information']]

const PRESETS = [
  { label: 'Freier Speicher auf / (in %)', c: { name: 'Belegung /', type: 'command', unit: '%', warn: 80, crit: 90,
    config: { command: "df --output=pcent / | tail -1 | tr -dc '0-9'", exit_mode: 'ignore' } } },
  { label: 'Dienst läuft (systemd)', c: { name: 'nginx läuft', type: 'service', config: { unit: 'nginx' } } },
  { label: 'Prozess läuft', c: { name: 'Prozess sshd', type: 'process', config: { pattern: 'sshd', match: 'name', min_count: 1 } } },
  { label: 'Backup-Datei aktuell (Alter)', c: { name: 'Backup aktuell', type: 'file', unit: 'min', warn: 1500, crit: 2880,
    config: { path: '/var/backups/latest.tar.gz' }, interval: 900 } },
  { label: 'Webseite erreichbar', c: { name: 'Web erreichbar', type: 'http', unit: 'ms', warn: 1000, crit: 5000,
    config: { url: 'https://{address}/', expect_status: '', keyword: '', verify_tls: true, follow_redirects: true } } },
  { label: 'TCP-Port offen', c: { name: 'Port 443', type: 'tcp', unit: 'ms', config: { port: 443 } } },
  { label: 'Nagios-/Monitoring-Plugin', c: { name: 'Plugin', type: 'command',
    config: { command: '/usr/lib/nagios/plugins/check_load -w 4,3,2 -c 8,6,4', exit_mode: 'nagios' } } },
  { label: 'Anzahl Fehler im Log (letzte Stunde)', c: { name: 'Fehler im Syslog', type: 'command', unit: '', warn: 1, crit: 20, sudo: true,
    config: { command: "journalctl --since '-1h' -p err --no-pager -q | wc -l", exit_mode: 'ignore' } } },
  { label: 'Trigger: Dienst abgestürzt (Windows-Ereignis)', c: { name: 'Dienst abgestürzt', type: 'trigger',
    config: { source: 'winevent', channel: 'System', providers: ['Service Control Manager'], event_ids: [7031, 7034],
      levels: [], match: '', match_mode: 'sub', severity: 'crit', cooldown: 60, auto_resolve: 900 } } },
  { label: 'Trigger: Programmabsturz / Fehler (Windows-Ereignis)', c: { name: 'Anwendungsfehler', type: 'trigger',
    config: { source: 'winevent', channel: 'Application', providers: [], event_ids: [], levels: [2], match: '', match_mode: 'sub',
      severity: 'warn', cooldown: 60, auto_resolve: 900 } } },
  { label: 'Trigger: fehlgeschlagene Anmeldung (Windows-Sicherheit)', c: { name: 'Fehlgeschlagene Anmeldung', type: 'trigger',
    config: { source: 'winevent', channel: 'Security', providers: [], event_ids: [4625], levels: [], match: '', match_mode: 'sub',
      severity: 'warn', cooldown: 30, auto_resolve: 900 } } },
  { label: 'Trigger: Fehler im Journal (Linux)', c: { name: 'Journal-Fehler', type: 'trigger',
    config: { source: 'journal', unit: '', priority: 3, match: '', match_mode: 'sub', severity: 'warn', cooldown: 60, auto_resolve: 900 } } },
  { label: 'Trigger: Muster in einer Logdatei', c: { name: 'Logdatei-Muster', type: 'trigger',
    config: { source: 'logfile', path: '/var/log/syslog', match: 'ERROR', match_mode: 'sub', severity: 'warn', cooldown: 60, auto_resolve: 900 } } },
]

function triggerBlank(source) {
  const base = { source, severity: 'warn', cooldown: 60, auto_resolve: 900, match: '', match_mode: 'sub', notify: true }
  if (source === 'winevent') return { ...base, channel: 'System', providers: [], event_ids: [], levels: [] }
  if (source === 'journal') return { ...base, unit: '', priority: '' }
  if (source === 'logfile') return { ...base, path: '' }
  return base
}
const idsText = computed({
  get: () => (edit.value?.config.event_ids || []).join(', '),
  set: v => { edit.value.config.event_ids = String(v).split(',').map(s => parseInt(s.trim(), 10)).filter(n => !isNaN(n)) },
})
const provText = computed({
  get: () => (edit.value?.config.providers || []).join(', '),
  set: v => { edit.value.config.providers = String(v).split(',').map(s => s.trim()).filter(Boolean) },
})
function toggleLevel(n) {
  const l = edit.value.config.levels || (edit.value.config.levels = [])
  const i = l.indexOf(n); i >= 0 ? l.splice(i, 1) : l.push(n)
}

function blank() {
  return { name: '', description: '', type: 'command', config: { exit_mode: 'nagios' }, host_ids: [], tags: [], interval: 300,
    timeout: 30, sudo: false, unit: '', warn: null, crit: null, compare: 'gt', pinned: true, enabled: true }
}
function open(c) {
  edit.value = c ? JSON.parse(JSON.stringify(c)) : blank()
  testResult.value = null
  testHost.value = hosts.value.find(h => edit.value.host_ids.includes(h.id) || edit.value.tags.some(t => (h.tags || []).includes(t)))?.id || hosts.value[0]?.id
}
function applyPreset(i) {
  if (i === '') return
  const p = PRESETS[i].c
  edit.value = { ...blank(), ...JSON.parse(JSON.stringify(p)), host_ids: edit.value.host_ids, tags: edit.value.tags, _preset: p.type }
}
watch(() => edit.value?.type, (t, old) => {
  if (!edit.value || !old || t === old) return
  if (edit.value._preset === t) { delete edit.value._preset; return }
  edit.value.config = t === 'process' ? { match: 'name', min_count: 1 } : t === 'http' ? { url: 'https://{address}/', verify_tls: true, follow_redirects: true }
    : t === 'command' ? { exit_mode: 'nagios' } : t === 'trigger' ? triggerBlank('winevent') : {}
  edit.value.unit = DEFAULT_UNIT[t] ?? ''
})
watch(() => edit.value?.config.source, (s, old) => {
  if (!edit.value || edit.value.type !== 'trigger' || !old || s === old) return
  if (edit.value._preset) return
  const keep = { severity: edit.value.config.severity, cooldown: edit.value.config.cooldown, auto_resolve: edit.value.config.auto_resolve,
    match: edit.value.config.match, match_mode: edit.value.config.match_mode, notify: edit.value.config.notify }
  edit.value.config = { ...triggerBlank(s), ...keep }
})
const isTrigger = computed(() => edit.value?.type === 'trigger')
const hasValue = computed(() => edit.value && VALUE_TYPES.includes(edit.value.type))
const sshType = computed(() => edit.value && ['command', 'service', 'process', 'file'].includes(edit.value.type))

function payload() {
  const c = { ...edit.value }
  for (const k of ['warn', 'crit']) if (c[k] === '' || c[k] === undefined) c[k] = null
  return c
}
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const c = payload()
  try {
    c.id ? await put(`/checks/${c.id}`, c) : await post('/checks', c)
    edit.value = null
    toast('Gespeichert – der Check läuft in Kürze auf allen passenden Hosts', 'success')
    load()
  } catch {}
}
async function test() {
  busy.value = 'test'; testResult.value = null
  try { testResult.value = await post('/checks/test', { ...payload(), host_id: testHost.value }) }
  catch {} finally { busy.value = '' }
}
async function runCheck(c) {
  running.value = { ...running.value, [c.id]: true }
  try { const r = await post(`/checks/${c.id}/run`); toast(`${c.name}: ${r.length} Host(s) geprüft`, 'success'); setTimeout(load, 1200) }
  catch {} finally { running.value = { ...running.value, [c.id]: false } }
}
async function toggle(c) { try { await put(`/checks/${c.id}`, { ...c, enabled: !c.enabled }); load() } catch {} }
async function remove(c) {
  if (!confirm(`Check „${c.name}“ löschen? Verlauf und offene Alarme dazu werden entfernt.`)) return
  try { await del(`/checks/${c.id}`); load() } catch {}
}
const STATUS = { ok: 'OK', warn: 'Warnung', crit: 'Kritisch', unknown: 'Unbekannt' }
const fmt = fmtValue
</script>

<template>
  <div class="row" style="margin-bottom:14px">
    <div><h2 style="margin:0;font-size:20px">Checks</h2>
      <div class="muted small" style="margin-top:2px">Eigene Prüfungen für Hosts oder Tag-Gruppen. Trigger melden Ereignisse (Windows-Ereignis, Journal, Logdatei) direkt vom Client.</div></div>
    <button v-if="can('admin')" class="btn primary right" @click="open()">+ Check</button>
  </div>

  <div class="grid tiles" style="margin-bottom:18px">
    <div class="tile" :style="{ '--tint': 'var(--info)' }"><div class="tile-top"><div class="ico">✓</div></div><div class="value">{{ stats.total }}</div><div class="label">Checks</div></div>
    <div class="tile" :style="{ '--tint': stats.problems ? 'var(--crit)' : 'var(--ok)' }"><div class="tile-top"><div class="ico">⚠</div></div><div class="value">{{ stats.problems }}</div><div class="label">aktuelle Probleme</div></div>
    <div class="tile" :style="{ '--tint': stats.hosts ? 'var(--warn)' : 'var(--ok)' }"><div class="tile-top"><div class="ico">▤</div></div><div class="value">{{ stats.hosts }}</div><div class="label">betroffene Hosts</div></div>
  </div>

  <template v-if="problems.length">
    <div class="section-title">Aktuelle Probleme</div>
    <div class="card" style="margin-bottom:20px">
      <div class="list">
        <div v-for="p in problems" :key="p.check_id + '-' + p.host_id" class="list-row">
          <span class="dot" :class="p.status === 'crit' ? 'crit' : 'warn'"></span>
          <div class="grow">
            <div class="ellipsis"><strong>{{ p.check }}</strong> <span class="muted">· {{ p.host }}</span></div>
            <div class="meta muted ellipsis">{{ p.output || '' }}</div>
          </div>
          <span class="muted small nowrap">seit {{ ago(p.since) }}</span>
        </div>
      </div>
    </div>
  </template>

  <div class="section-title">Alle Checks</div>
  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:110px"></div></div>
  <div v-else-if="!checks.length" class="empty"><div class="big">✓</div>Keine Checks konfiguriert. Mit „+ Check“ und einer Vorlage geht’s am schnellsten.</div>
  <div v-else class="grid cards">
    <div v-for="c in checks" :key="c.id" class="ecard" :class="{ link: can('admin') }" :style="{ opacity: c.enabled ? 1 : .55 }" @click="can('admin') && open(c)">
      <div class="head">
        <div class="avatar">{{ c.pinned ? '★' : '✓' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis">{{ c.type_label }} · {{ c.host_count }} Host{{ c.host_count === 1 ? '' : 's' }}</div>
        </div>
        <span class="badge" :class="agg(c)[0]">{{ agg(c)[1] }}</span>
      </div>
      <div v-if="c.description" class="meta muted ellipsis">{{ c.description }}</div>
      <div class="row wrap" style="gap:6px">
        <span v-if="c.counts?.ok" class="badge ok">{{ c.counts.ok }} OK</span>
        <span v-if="c.counts?.warn" class="badge warn">{{ c.counts.warn }} Warnung</span>
        <span v-if="c.counts?.crit" class="badge crit">{{ c.counts.crit }} kritisch</span>
        <span v-if="c.sudo" class="badge">sudo</span>
        <span v-if="!c.enabled" class="badge">deaktiviert</span>
        <span class="grow"></span>
        <button v-if="can('operator') && c.enabled && c.type !== 'trigger'" class="btn sm ghost" :disabled="running[c.id]" @click.stop="runCheck(c)">
          <span v-if="running[c.id]" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Jetzt prüfen</span>
        </button>
        <button v-if="can('admin')" class="btn sm ghost" @click.stop="toggle(c)">{{ c.enabled ? 'Aus' : 'An' }}</button>
        <button v-if="can('admin')" class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click.stop="remove(c)">🗑</button>
      </div>
    </div>
  </div>

  <!-- editor -->
  <Modal v-if="edit" :title="edit.id ? 'Check bearbeiten' : 'Neuer Check'" size="wide" @close="edit = null">
    <label v-if="!edit.id" class="field"><span>Vorlage (optional)</span>
      <select @change="applyPreset($event.target.value)"><option value="">– leer beginnen –</option>
        <option v-for="(p, i) in PRESETS" :key="i" :value="i">{{ p.label }}</option></select></label>
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
      <label class="field"><span>Typ</span><select v-model="edit.type"><option v-for="(l, k) in types" :key="k" :value="k">{{ l }}</option></select></label>
    </div>
    <label class="field"><span>Beschreibung (optional)</span><input v-model="edit.description" /></label>

    <!-- type specific -->
    <template v-if="edit.type === 'command'">
      <label class="field"><span>Befehl (läuft per SSH; <code>{address}</code>/<code>{name}</code> werden ersetzt)</span>
        <textarea v-model="edit.config.command" class="mono" rows="3" placeholder="/usr/local/bin/mein-check.sh"></textarea></label>
      <div class="fg2">
        <label class="field"><span>Status aus Exit-Code</span><select v-model="edit.config.exit_mode">
          <option value="nagios">Nagios: 0 OK · 1 Warnung · 2 Kritisch</option>
          <option value="zero_ok">0 = OK, sonst Kritisch</option>
          <option value="ignore">ignorieren – nur Schwellwerte</option></select></label>
        <label class="field"><span>Wert aus Ausgabe (Regex, optional)</span><input v-model="edit.config.value_regex" class="mono" placeholder="z. B. used=(\d+)" /></label>
      </div>
      <span class="muted small">Ohne Regex gilt ein Wert, wenn die Ausgabe nur eine Zahl ist oder Nagios-Perfdata enthält (<code>text | wert=12;…</code>). Skripte mit Shebang laufen mit diesem Interpreter.</span>
    </template>
    <label v-if="edit.type === 'service'" class="field"><span>systemd-Unit</span><input v-model="edit.config.unit" placeholder="nginx.service" /></label>
    <div v-if="edit.type === 'process'" class="fg2">
      <label class="field"><span>Prozess</span><input v-model="edit.config.pattern" placeholder="nginx" /></label>
      <label class="field"><span>Vergleich</span><select v-model="edit.config.match">
        <option value="name">Prozessname (exakt)</option><option value="cmdline">Teil der Kommandozeile</option></select></label>
      <label class="field"><span>Mindestanzahl</span><input v-model.number="edit.config.min_count" type="number" min="1" /></label>
    </div>
    <template v-if="edit.type === 'file'">
      <label class="field"><span>Pfad (Wert = Alter in Minuten)</span><input v-model="edit.config.path" class="mono" placeholder="/var/backups/db.sql.gz" /></label>
      <span class="muted small">Fehlt die Datei, ist der Check kritisch. Schwellwerte z. B. Warnung 1500 / Kritisch 2880 (= 25 h / 48 h).</span>
    </template>
    <template v-if="edit.type === 'http'">
      <label class="field"><span>URL (läuft vom IT-Manager aus)</span><input v-model="edit.config.url" class="mono" placeholder="https://{address}/" /></label>
      <div class="fg2">
        <label class="field"><span>Erwarteter Status (leer = alles unter 400)</span><input v-model="edit.config.expect_status" placeholder="200, 301" /></label>
        <label class="field"><span>Muss enthalten (optional)</span><input v-model="edit.config.keyword" /></label>
      </div>
      <div class="row wrap" style="gap:14px"><label class="row" style="gap:8px"><input v-model="edit.config.verify_tls" type="checkbox" style="width:auto" /> Zertifikat prüfen</label>
        <label class="row" style="gap:8px"><input v-model="edit.config.follow_redirects" type="checkbox" style="width:auto" /> Weiterleitungen folgen</label></div>
    </template>
    <div v-if="edit.type === 'tcp'" class="fg2">
      <label class="field"><span>Ziel (leer = Host-Adresse)</span><input v-model="edit.config.host" placeholder="{address}" /></label>
      <label class="field"><span>Port</span><input v-model.number="edit.config.port" type="number" /></label>
    </div>

    <!-- trigger -->
    <template v-if="isTrigger">
      <label class="field"><span>Quelle (läuft direkt auf dem Client)</span>
        <select v-model="edit.config.source"><option v-for="(l, k) in sources" :key="k" :value="k">{{ l }}</option></select></label>
      <span class="muted small">Der Agent beobachtet die Quelle und meldet jedes passende Ereignis sofort – ohne Zeitplan. Windows-Quellen nur auf Windows, Journal nur auf Linux.</span>

      <template v-if="edit.config.source === 'winevent'">
        <div class="fg2">
          <label class="field"><span>Protokoll / Kanal</span><input v-model="edit.config.channel" list="winlogs" placeholder="System" />
            <datalist id="winlogs"><option>System</option><option>Application</option><option>Security</option>
              <option>Microsoft-Windows-Windows Defender/Operational</option><option>Setup</option></datalist></label>
          <label class="field"><span>Ereignis-IDs (optional, mit Komma)</span><input v-model="idsText" class="mono" placeholder="7031, 7034" /></label>
        </div>
        <label class="field"><span>Quelle/Provider (optional, mit Komma)</span><input v-model="provText" placeholder="Service Control Manager" /></label>
        <div class="field"><span>Schweregrad (leer = alle)</span>
          <div class="row wrap" style="gap:6px"><label v-for="[n, l] in WIN_LEVELS" :key="n" class="badge link" :class="{ ok: (edit.config.levels || []).includes(n) }" style="cursor:pointer">
            <input type="checkbox" :checked="(edit.config.levels || []).includes(n)" style="display:none" @change="toggleLevel(n)" /> {{ l }}</label></div></div>
      </template>

      <div v-if="edit.config.source === 'journal'" class="fg2">
        <label class="field"><span>Dienst / Unit (optional)</span><input v-model="edit.config.unit" placeholder="nginx.service" /></label>
        <label class="field"><span>Höchste Priorität</span><select v-model.number="edit.config.priority">
          <option value="">alle</option><option :value="0">Emergency (0)</option><option :value="1">Alert (1)</option>
          <option :value="2">Critical (2)</option><option :value="3">Error (3)</option><option :value="4">Warning (4)</option>
          <option :value="5">Notice (5)</option><option :value="6">Info (6)</option></select></label>
      </div>

      <label v-if="edit.config.source === 'logfile'" class="field"><span>Pfad der Logdatei</span>
        <input v-model="edit.config.path" class="mono" placeholder="/var/log/syslog bzw. C:\\Programme\\App\\app.log" /></label>

      <div class="fg2">
        <label class="field"><span>Nur wenn Text enthalten (optional)</span><input v-model="edit.config.match" class="mono" placeholder="z. B. Fehler oder segfault" /></label>
        <label class="field"><span>Textvergleich</span><select v-model="edit.config.match_mode">
          <option value="sub">enthält Text</option><option value="re">regulärer Ausdruck</option></select></label>
      </div>
      <label class="field"><span>Bei Auslösung</span><select v-model="edit.config.notify">
        <option :value="true">Alarm &amp; Benachrichtigung (Regel „Trigger ausgelöst“)</option>
        <option :value="false">nur protokollieren – kein Alarm, keine Mail</option></select></label>
      <div class="fg3">
        <label class="field"><span>Wichtigkeit</span><select v-model="edit.config.severity">
          <option value="warn">Warnung</option><option value="crit">Kritisch</option></select></label>
        <label class="field"><span>Mindestabstand (Sek.)</span><input v-model.number="edit.config.cooldown" type="number" min="0" /></label>
        <label v-if="edit.config.notify" class="field"><span>Automatisch beruhigen (Sek.)</span><input v-model.number="edit.config.auto_resolve" type="number" min="0" /></label>
      </div>
    </template>

    <label v-if="sshType" class="row" style="gap:8px;margin:4px 0"><input v-model="edit.sudo" type="checkbox" style="width:auto" /> mit sudo ausführen</label>

    <!-- thresholds -->
    <div v-if="hasValue" class="card" style="padding:10px 12px;margin:4px 0">
      <div class="muted small" style="margin-bottom:8px">Schwellwerte für den Messwert (optional){{ edit.type === 'http' || edit.type === 'tcp' ? ' – Wert ist die Antwortzeit' : '' }}</div>
      <div class="fg4">
        <label class="field"><span>Einheit (nur Anzeige)</span><input v-model="edit.unit" placeholder="%, ms, GB …" /></label>
        <label class="field"><span>Schlecht wenn</span><select v-model="edit.compare"><option value="gt">größer als</option><option value="lt">kleiner als</option></select></label>
        <label class="field"><span>Warnung</span><input v-model.number="edit.warn" type="number" step="any" /></label>
        <label class="field"><span>Kritisch</span><input v-model.number="edit.crit" type="number" step="any" /></label>
      </div>
    </div>

    <!-- scope -->
    <div class="field"><span>Gilt für <span class="muted small">(leer = alle Hosts)</span></span>
      <div v-if="allTags.length" class="row wrap" style="gap:5px;margin-bottom:6px"><label v-for="t in allTags" :key="t" class="badge link" :class="{ ok: edit.tags.includes(t) }" style="cursor:pointer">
        <input type="checkbox" :checked="edit.tags.includes(t)" style="display:none" @change="toggleIn(edit.tags, t)" /> #{{ t }}</label></div>
      <div class="row wrap" style="gap:5px;max-height:150px;overflow:auto"><label v-for="h in hosts" :key="h.id" class="badge link" :class="{ ok: edit.host_ids.includes(h.id) }" style="cursor:pointer">
        <input type="checkbox" :checked="edit.host_ids.includes(h.id)" style="display:none" @change="toggleIn(edit.host_ids, h.id)" /> {{ h.name }}</label></div></div>

    <div v-if="!isTrigger" class="fg2">
      <label class="field"><span>Intervall</span><select v-model.number="edit.interval"><option v-for="[v, l] in INTERVALS" :key="v" :value="v">{{ l }}</option></select></label>
      <label class="field"><span>Timeout (Sekunden)</span><input v-model.number="edit.timeout" type="number" min="2" max="300" /></label>
    </div>
    <div class="row wrap" style="gap:14px;margin:4px 0">
      <label class="row" style="gap:8px"><input v-model="edit.pinned" type="checkbox" style="width:auto" /> in der Host-Übersicht anzeigen</label>
      <label class="row" style="gap:8px"><input v-model="edit.enabled" type="checkbox" style="width:auto" /> aktiv</label>
    </div>

    <!-- test -->
    <div v-if="isTrigger" class="card" style="padding:10px 12px">
      <span class="muted small">Trigger lassen sich nicht vorab testen – nach dem Speichern übernimmt der Agent den Trigger in wenigen Sekunden. Ausgelöste Trigger erscheinen in der Host-Ansicht unter „Checks“.</span>
    </div>
    <div v-else class="card" style="padding:10px 12px">
      <div class="row wrap" style="gap:8px"><strong class="small">Ausprobieren auf</strong>
        <select v-model="testHost" style="max-width:220px;width:auto"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select>
        <button class="btn sm" type="button" :disabled="busy === 'test' || !testHost" @click="test"><span v-if="busy === 'test'" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Testen</span></button></div>
      <div v-if="testResult" style="margin-top:10px">
        <span class="badge" :class="testResult.status === 'unknown' ? '' : testResult.status">{{ STATUS[testResult.status] }}</span>
        <strong v-if="testResult.value != null" style="margin-left:6px">{{ fmt(testResult.value, edit.unit) }}</strong>
        <span class="muted small"> · {{ testResult.duration_ms }} ms</span>
        <pre v-if="testResult.output" class="code-block" style="max-height:160px;margin-top:8px;white-space:pre-wrap">{{ testResult.output }}</pre>
      </div>
    </div>

    <template #foot><button class="btn ghost" @click="edit = null">Abbrechen</button><button class="btn primary" @click="save">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.fg3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
.fg4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; }
.field { margin-bottom: 10px; }
code { font-family: var(--mono); font-size: .92em; background: var(--surface-2); padding: 1px 4px; border-radius: 4px; }
@media (max-width: 640px) { .fg2, .fg3, .fg4 { grid-template-columns: 1fr; } }
</style>
