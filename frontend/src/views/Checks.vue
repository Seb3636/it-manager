<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import ScopeSelect from '../components/ScopeSelect.vue'
import { can, store, toast } from '../store'
import { fmtValue } from '../utils'

const checks = ref([])
const hosts = ref([])
const types = ref({})
const sources = ref({})
const edit = ref(null)
const testHost = ref(null)
const testResult = ref(null)
const busy = ref('')

async function load() {
  ;[checks.value, hosts.value] = await Promise.all([get('/checks'), get('/hosts')])
}
onMounted(async () => { const m = await get('/checks/meta'); types.value = m.types; sources.value = m.trigger_sources || {}; load() })
let timer
watch(() => store.checkTick, () => { clearTimeout(timer); timer = setTimeout(load, 2000) })

const INTERVALS = [[60, '1 Minute'], [300, '5 Minuten'], [900, '15 Minuten'], [3600, '1 Stunde'], [21600, '6 Stunden'], [86400, '1 Tag']]
const VALUE_TYPES = ['command', 'process', 'file', 'http', 'tcp']
const DEFAULT_UNIT = { file: 'min', http: 'ms', tcp: 'ms', process: '' }

// ready-made examples – fill the form, everything stays editable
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
  { label: 'Anzahl Zeilen/Fehler im Log (letzte Stunde)', c: { name: 'Fehler im Syslog', type: 'command', unit: '', warn: 1, crit: 20, sudo: true,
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
// edit event_ids / providers / levels as comma text
const idsText = computed({
  get: () => (edit.value?.config.event_ids || []).join(', '),
  set: v => { edit.value.config.event_ids = String(v).split(',').map(s => parseInt(s.trim(), 10)).filter(n => !isNaN(n)) },
})
const provText = computed({
  get: () => (edit.value?.config.providers || []).join(', '),
  set: v => { edit.value.config.providers = String(v).split(',').map(s => s.trim()).filter(Boolean) },
})
const WIN_LEVELS = [[1, 'Kritisch'], [2, 'Fehler'], [3, 'Warnung'], [4, 'Information']]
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
  testHost.value = hosts.value.find(h => edit.value.host_ids.includes(h.id) || edit.value.tags.some(t => h.tags.includes(t)))?.id || hosts.value[0]?.id
}
function applyPreset(i) {
  if (i === '') return
  const p = PRESETS[i].c
  // _preset: the type watcher must not reset the preset's config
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
  const c = payload()
  c.id ? await put(`/checks/${c.id}`, c) : await post('/checks', c)
  edit.value = null
  toast('Gespeichert – der Check läuft in Kürze auf allen passenden Hosts', 'success')
  load()
}
async function test() {
  busy.value = 'test'
  testResult.value = null
  try { testResult.value = await post('/checks/test', { ...payload(), host_id: testHost.value }) } finally { busy.value = '' }
}
async function runNow(c) {
  busy.value = `run${c.id}`
  try {
    const r = await post(`/checks/${c.id}/run`)
    toast(`${c.name}: ${r.length} Host(s) geprüft`, 'success')
    load()
  } finally { busy.value = '' }
}
async function toggle(c) { await put(`/checks/${c.id}`, { ...c, enabled: !c.enabled }); load() }
async function remove(c) { if (confirm(`Check ${c.name} löschen? Verlauf und offene Alarme dazu werden entfernt.`)) { await del(`/checks/${c.id}`); load() } }

const scope = c => (!c.host_ids.length && !c.tags.length) ? 'alle Hosts'
  : [...c.tags.map(t => `#${t}`), ...c.host_ids.map(id => hosts.value.find(h => h.id === id)?.name)].filter(Boolean).join(', ')
const every = s => INTERVALS.find(([v]) => v === s)?.[1] || `${s} s`
const STATUS = { ok: 'OK', warn: 'Warnung', crit: 'Kritisch', unknown: 'Unbekannt' }
const fmt = fmtValue
</script>

<template>
  <div class="page-head"><h1>Checks</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="open()">+ Check</button></div>
  <p class="muted">Eigene Prüfungen für einzelne Hosts oder Tag-Gruppen – z.B. ob ein Dienst läuft, wie alt die letzte Backup-Datei ist,
    ein Wert aus einem eigenen Skript oder ob eine Webseite antwortet. Ergebnisse erscheinen in der Host-Ansicht unter „Checks“;
    Alarme dazu kommen über die Alarmregel „Eigener Check nicht OK“.
    <strong>Trigger</strong> laufen stattdessen direkt auf dem Client: Der Agent beobachtet dort ein Ereignis (Windows-Ereignisprotokoll,
    systemd-Journal, Logdatei) und meldet sich sofort, wenn es eintritt – ohne Zeitplan. Alarme dazu kommen über „Trigger auf einem Client ausgelöst“.</p>

  <div class="card table-wrap"><table>
    <thead><tr><th>Name</th><th>Typ</th><th>Gilt für</th><th>Intervall</th><th>Status</th><th></th></tr></thead>
    <tr v-for="c in checks" :key="c.id" :style="{ opacity: c.enabled ? 1 : .5 }">
      <td><strong>{{ c.name }}</strong><div v-if="c.description" class="muted small">{{ c.description }}</div></td>
      <td class="small">{{ c.type_label }}<span v-if="c.sudo" class="tag">sudo</span></td>
      <td class="small">{{ scope(c) }} <span class="muted">({{ c.host_count }})</span></td>
      <td class="small nowrap">{{ c.type === 'trigger' ? 'bei Ereignis' : every(c.interval) }}</td>
      <td class="nowrap">
        <span v-for="s in ['crit', 'warn', 'unknown', 'ok']" :key="s">
          <span v-if="c.counts[s]" class="badge" :class="s === 'unknown' ? '' : s" :title="STATUS[s]">{{ c.counts[s] }} {{ STATUS[s] }}</span> </span>
        <span v-if="!Object.keys(c.counts).length" class="muted small">noch nicht gelaufen</span></td>
      <td class="right nowrap">
        <button v-if="can('operator') && c.type !== 'trigger'" class="sm" :disabled="busy === `run${c.id}` || !c.enabled" @click="runNow(c)"><span v-if="busy === `run${c.id}`" class="spin"></span>Jetzt prüfen</button>
        <template v-if="can('admin')"> <button class="sm" @click="toggle(c)">{{ c.enabled ? 'Aus' : 'An' }}</button>
          <button class="sm" @click="open(c)">Bearbeiten</button> <button class="sm danger" @click="remove(c)">✕</button></template></td>
    </tr>
    <tr v-if="!checks.length"><td colspan="6" class="empty">Noch keine Checks. Mit „+ Check“ und einer Vorlage geht's am schnellsten.</td></tr>
  </table></div>

  <Modal v-if="edit" :title="edit.id ? 'Check bearbeiten' : 'Neuer Check'" size="wide" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label v-if="!edit.id" class="field"><span>Vorlage (optional)</span>
        <select @change="applyPreset($event.target.value)"><option value="">– leer beginnen –</option>
          <option v-for="(p, i) in PRESETS" :key="i" :value="i">{{ p.label }}</option></select></label>
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
        <label class="field"><span>Typ</span><select v-model="edit.type"><option v-for="(l, k) in types" :key="k" :value="k">{{ l }}</option></select></label>
      </div>
      <label class="field"><span>Beschreibung (optional)</span><input v-model="edit.description" /></label>

      <!-- type specific -->
      <template v-if="edit.type === 'command'">
        <label class="field"><span>Befehl (läuft per SSH auf dem Host; <code>{address}</code>/<code>{name}</code> werden ersetzt)</span>
          <textarea v-model="edit.config.command" class="mono" style="min-height:70px" placeholder="/usr/local/bin/mein-check.sh"></textarea></label>
        <div class="form two">
          <label class="field"><span>Status aus Exit-Code</span><select v-model="edit.config.exit_mode">
            <option value="nagios">Nagios: 0 OK · 1 Warnung · 2 Kritisch · sonst Unbekannt</option>
            <option value="zero_ok">0 = OK, alles andere Kritisch</option>
            <option value="ignore">ignorieren – nur Schwellwerte zählen</option></select></label>
          <label class="field"><span>Wert aus Ausgabe (Regex, optional)</span><input v-model="edit.config.value_regex" class="mono" placeholder="z.B. used=(\d+)" /></label>
        </div>
        <span class="hint">Ohne Regex wird ein Wert erkannt, wenn die Ausgabe nur aus einer Zahl besteht oder Nagios-Perfdata enthält (<code>text | wert=12;…</code>).
          Skripte mit Shebang (<code>#!/bin/bash</code>, <code>#!/usr/bin/env python3</code>) laufen mit diesem Interpreter.</span>
      </template>
      <label v-if="edit.type === 'service'" class="field"><span>systemd-Unit</span><input v-model="edit.config.unit" placeholder="nginx.service" /></label>
      <div v-if="edit.type === 'process'" class="form two">
        <label class="field"><span>Prozess</span><input v-model="edit.config.pattern" placeholder="nginx" /></label>
        <label class="field"><span>Vergleich</span><select v-model="edit.config.match">
          <option value="name">Prozessname (exakt)</option><option value="cmdline">Teil der Kommandozeile</option></select></label>
        <label class="field"><span>Mindestanzahl</span><input v-model.number="edit.config.min_count" type="number" min="1" /></label>
      </div>
      <template v-if="edit.type === 'file'">
        <label class="field"><span>Pfad (Wert = Alter in Minuten)</span><input v-model="edit.config.path" class="mono" placeholder="/var/backups/db.sql.gz" /></label>
        <span class="hint">Fehlt die Datei, ist der Check kritisch. Schwellwerte z.B. Warnung 1500 / Kritisch 2880 (= 25 h / 48 h).</span>
      </template>
      <template v-if="edit.type === 'http'">
        <label class="field"><span>URL (läuft vom IT-Manager aus)</span><input v-model="edit.config.url" class="mono" placeholder="https://{address}/" /></label>
        <div class="form two">
          <label class="field"><span>Erwarteter Status (leer = alles unter 400)</span><input v-model="edit.config.expect_status" placeholder="200, 301" /></label>
          <label class="field"><span>Muss enthalten (optional)</span><input v-model="edit.config.keyword" /></label>
        </div>
        <div class="row"><label class="check"><input v-model="edit.config.verify_tls" type="checkbox" /> Zertifikat prüfen</label>
          <label class="check"><input v-model="edit.config.follow_redirects" type="checkbox" /> Weiterleitungen folgen</label></div>
      </template>
      <div v-if="edit.type === 'tcp'" class="form two">
        <label class="field"><span>Ziel (leer = Host-Adresse)</span><input v-model="edit.config.host" placeholder="{address}" /></label>
        <label class="field"><span>Port</span><input v-model.number="edit.config.port" type="number" /></label>
      </div>

      <!-- trigger: runs on the client, reports when the event happens -->
      <template v-if="isTrigger">
        <label class="field"><span>Quelle (läuft direkt auf dem Client)</span>
          <select v-model="edit.config.source"><option v-for="(l, k) in sources" :key="k" :value="k">{{ l }}</option></select></label>
        <span class="hint">Der Agent beobachtet die Quelle auf dem Gerät und meldet jedes passende Ereignis sofort – ohne Zeitplan.
          Windows-Quellen laufen nur auf Windows-Hosts, das Journal nur auf Linux.</span>

        <template v-if="edit.config.source === 'winevent'">
          <div class="form two">
            <label class="field"><span>Protokoll / Kanal</span><input v-model="edit.config.channel" list="winlogs" placeholder="System" />
              <datalist id="winlogs"><option>System</option><option>Application</option><option>Security</option>
                <option>Microsoft-Windows-Windows Defender/Operational</option><option>Setup</option></datalist></label>
            <label class="field"><span>Ereignis-IDs (optional, mit Komma)</span><input v-model="idsText" class="mono" placeholder="7031, 7034" /></label>
          </div>
          <label class="field"><span>Quelle/Provider (optional, mit Komma)</span><input v-model="provText" placeholder="Service Control Manager" /></label>
          <div><div class="hint">Schweregrad (leer = alle):</div>
            <label v-for="[n, l] in WIN_LEVELS" :key="n" class="check" style="display:inline-flex;margin-right:12px">
              <input type="checkbox" :checked="(edit.config.levels || []).includes(n)" @change="toggleLevel(n)" /> {{ l }}</label></div>
        </template>

        <template v-if="edit.config.source === 'journal'">
          <div class="form two">
            <label class="field"><span>Dienst / Unit (optional)</span><input v-model="edit.config.unit" placeholder="nginx.service" /></label>
            <label class="field"><span>Höchste Priorität</span><select v-model.number="edit.config.priority">
              <option value="">alle</option><option :value="0">Emergency (0)</option><option :value="1">Alert (1)</option>
              <option :value="2">Critical (2)</option><option :value="3">Error (3)</option><option :value="4">Warning (4)</option>
              <option :value="5">Notice (5)</option><option :value="6">Info (6)</option></select></label>
          </div>
        </template>

        <label v-if="edit.config.source === 'logfile'" class="field"><span>Pfad der Logdatei</span>
          <input v-model="edit.config.path" class="mono" placeholder="/var/log/syslog bzw. C:\\Programme\\App\\app.log" /></label>

        <div class="form two">
          <label class="field"><span>Nur wenn Text enthalten (optional)</span><input v-model="edit.config.match" class="mono" placeholder="z.B. Fehler oder segfault" /></label>
          <label class="field"><span>Textvergleich</span><select v-model="edit.config.match_mode">
            <option value="sub">enthält Text</option><option value="re">regulärer Ausdruck</option></select></label>
        </div>
        <label class="field"><span>Bei Auslösung</span><select v-model="edit.config.notify">
          <option :value="true">Alarm &amp; Benachrichtigung (Regel „Trigger auf einem Client ausgelöst“)</option>
          <option :value="false">nur protokollieren – kein Alarm, keine Mail</option></select></label>
        <div class="form" style="grid-template-columns:repeat(3,1fr);display:grid;gap:10px">
          <label class="field"><span>Wichtigkeit</span><select v-model="edit.config.severity">
            <option value="warn">Warnung</option><option value="crit">Kritisch</option></select></label>
          <label class="field"><span>Mindestabstand (Sek.)</span><input v-model.number="edit.config.cooldown" type="number" min="0" title="Gleiches Ereignis innerhalb dieser Zeit nur einmal melden" /></label>
          <label v-if="edit.config.notify" class="field"><span>Automatisch beruhigen nach (Sek.)</span><input v-model.number="edit.config.auto_resolve" type="number" min="0" title="0 = bleibt offen bis bestätigt" /></label>
        </div>
        <span class="hint">„Nur protokollieren“ schreibt jede Auslösung in der Host-Ansicht unter „Checks“ mit, löst aber keinen Alarm aus und
          verschickt keine Mail. Bei „Alarm &amp; Benachrichtigung“ läuft alles über die Alarmregel „Trigger auf einem Client ausgelöst“;
          „Automatisch beruhigen“ schließt den Alarm nach der Zeit still (ohne Behoben-Mail), 0 lässt ihn offen bis er bestätigt wird.</span>
      </template>

      <label v-if="sshType" class="check"><input v-model="edit.sudo" type="checkbox" /> mit sudo ausführen</label>

      <!-- thresholds -->
      <fieldset v-if="hasValue" class="card" style="padding:10px 12px">
        <div class="hint" style="margin-bottom:6px">Schwellwerte für den Messwert (optional){{ edit.type === 'http' || edit.type === 'tcp' ? ' – Wert ist die Antwortzeit' : '' }}</div>
        <div class="form" style="grid-template-columns:repeat(4,1fr);display:grid;gap:10px">
          <label class="field"><span>Einheit (nur Anzeige)</span><input v-model="edit.unit" placeholder="%, ms, GB, Fehler …" /></label>
          <label class="field"><span>Schlecht wenn</span><select v-model="edit.compare"><option value="gt">größer als</option><option value="lt">kleiner als</option></select></label>
          <label class="field"><span>Warnung</span><input v-model.number="edit.warn" type="number" step="any" /></label>
          <label class="field"><span>Kritisch</span><input v-model.number="edit.crit" type="number" step="any" /></label>
        </div>
      </fieldset>

      <div><div class="hint">Gilt für (leer = alle Hosts):</div>
        <ScopeSelect v-model:host-ids="edit.host_ids" v-model:tags="edit.tags" :hosts="hosts" :show-devices="false" /></div>
      <div v-if="!isTrigger" class="form two">
        <label class="field"><span>Intervall</span><select v-model.number="edit.interval"><option v-for="[v, l] in INTERVALS" :key="v" :value="v">{{ l }}</option></select></label>
        <label class="field"><span>Timeout (Sekunden)</span><input v-model.number="edit.timeout" type="number" min="2" max="300" /></label>
      </div>
      <div class="row"><label class="check"><input v-model="edit.pinned" type="checkbox" /> in der Host-Übersicht anzeigen</label>
        <label class="check"><input v-model="edit.enabled" type="checkbox" /> aktiv</label></div>

      <div v-if="isTrigger" class="card" style="padding:10px 12px">
        <span class="muted small">Trigger lassen sich nicht vorab testen – nach dem Speichern übernimmt der Agent den Trigger innerhalb
          weniger Sekunden und meldet sich, sobald das Ereignis auf dem Client eintritt. Ausgelöste Trigger erscheinen in der
          Host-Ansicht unter „Checks“.</span>
      </div>
      <div v-else class="card" style="padding:10px 12px">
        <div class="row"><strong class="small">Ausprobieren auf</strong>
          <select v-model="testHost" style="max-width:220px"><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}</option></select>
          <button type="button" :disabled="busy === 'test' || !testHost" @click="test"><span v-if="busy === 'test'" class="spin"></span>Testen</button></div>
        <div v-if="testResult" class="mt">
          <span class="badge" :class="testResult.status === 'unknown' ? '' : testResult.status">{{ STATUS[testResult.status] }}</span>
          <strong v-if="testResult.value != null" style="margin-left:6px">{{ fmt(testResult.value, edit.unit) }}</strong>
          <span class="muted small"> · {{ testResult.duration_ms }} ms</span>
          <pre v-if="testResult.output" class="mt" style="max-height:160px">{{ testResult.output }}</pre>
        </div>
      </div>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
