<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, on, store, toast } from '../store'
import { dt } from '../utils'

const entries = ref([])
const cfg = ref({ has_key: false, catalog: {} })
const edit = ref(null)
const result = ref(null)      // { label, ...checkResult }
const busy = ref('')

// password check (free, no key)
const pw = ref('')
const pwResult = ref(null)

// key management (admin)
const keyEdit = ref(false)
const keyInput = ref('')

const SEV = ['critical', 'high', 'medium', 'low', 'info']
const SEV_LABEL = { critical: 'Kritisch', high: 'Hoch', medium: 'Mittel', low: 'Niedrig', info: 'Info' }
const SEV_CLASS = { critical: 'critical', high: 'crit', medium: 'warn', low: 'info', info: '' }
const STATUS_CLASS = { exposed: 'crit', ok: 'ok', error: 'warn', nokey: '', pending: '' }
const INTERVALS = [[0, 'nur manuell'], [24, 'täglich'], [168, 'wöchentlich'], [720, 'monatlich']]

async function load() {
  ;[entries.value, cfg.value] = await Promise.all([get('/breachwatch'), get('/breachwatch/config')])
}
onMounted(load)
let timer
on('breachwatch', () => { clearTimeout(timer); timer = setTimeout(load, 1500) })

async function checkPassword() {
  if (!pw.value) return
  busy.value = 'pw'
  try {
    const r = await post('/breachwatch/password-check', { password: pw.value })
    pwResult.value = r.count
    pw.value = ''   // never keep the password around
  } finally { busy.value = '' }
}

async function saveKey() {
  await put('/breachwatch/config', { api_key: keyInput.value.trim() })
  keyInput.value = ''; keyEdit.value = false
  await load()
  toast('Gespeichert', 'success')
}

function open(t) {
  edit.value = t
    ? { ...t }
    : { kind: 'email', value: '', label: '', customer_id: null, interval_hours: 0, alert: true, enabled: true }
}
async function save() {
  const e = edit.value
  if (!e.value.trim()) return toast(e.kind === 'domain' ? 'Domain fehlt' : 'Adresse fehlt', 'error')
  const body = { kind: e.kind, value: e.value.trim(), label: e.label?.trim() || null, customer_id: e.customer_id,
    interval_hours: Number(e.interval_hours) || 0, alert: e.alert, enabled: e.enabled }
  try {
    if (e.id) await put(`/breachwatch/${e.id}`, body); else await post('/breachwatch', body)
  } catch (err) { return toast(err.message || 'Fehler', 'error') }
  edit.value = null
  await load()
  toast('Gespeichert', 'success')
}
async function remove(t) {
  if (!confirm(`„${t.label || t.value}“ wirklich entfernen?`)) return
  await del(`/breachwatch/${t.id}`); await load()
}
async function check(t) {
  busy.value = `c${t.id}`
  try {
    const r = await post(`/breachwatch/${t.id}/check`)
    result.value = { label: t.label || t.value, status: r.last_status, summary: r.last_summary,
      findings: r.findings || [], value: r.value, error: r.last_error }
    if (r.new_count) toast(`${r.new_count} neue(r) Treffer für ${t.value}`, 'error')
    await load()
  } finally { busy.value = '' }
}
async function viewResult(t) {
  const d = await get(`/breachwatch/${t.id}`)
  result.value = { label: t.label || t.value, status: d.last_status, summary: d.last_summary,
    findings: d.findings || [], value: d.value, error: d.last_error }
}
function count(t, key) { return (t.last_summary || {})[key] || 0 }
function worst(t) {
  const f = (t.last_findings) || []
  for (const s of SEV) if (f.some(x => x.severity === s)) return s
  return null
}
</script>

<template>
  <div class="page-head"><h1>Datenleck-Überwachung</h1><div class="spacer"></div>
    <button v-if="can('operator')" class="primary" @click="open()">+ Eintrag</button></div>
  <p class="muted">Prüft <strong>schonend und nur lesend</strong>, ob E-Mail-Adressen oder ganze Domains in bekannten
    Datenlecks, Pastes oder Infostealer-Logs auftauchen. Datenquelle: <strong>Have I Been Pwned</strong>.
    Prüfe nur eigene bzw. von dir betreute Adressen/Domains.</p>

  <!-- free password check -->
  <div class="card" style="margin-bottom:14px">
    <div class="row" style="gap:8px;align-items:flex-end">
      <label class="field" style="flex:1;margin:0"><span>Passwort-Check (kostenlos, Passwort wird <strong>nicht</strong> übertragen)</span>
        <input v-model="pw" type="password" autocomplete="off" placeholder="Passwort eingeben…" @keyup.enter="checkPassword" /></label>
      <button class="primary" :disabled="busy === 'pw'" @click="checkPassword">
        <span v-if="busy === 'pw'" class="spin"></span> Prüfen</button>
    </div>
    <div v-if="pwResult !== null" class="banner" :class="pwResult > 0 ? 'crit' : 'ok'" style="margin:10px 0 0">
      {{ pwResult > 0
        ? `⚠ Dieses Passwort steht ${pwResult.toLocaleString('de-DE')}× in bekannten Leaks – nicht (mehr) verwenden!`
        : '✔ Dieses Passwort taucht in keinem bekannten Leak auf.' }}
    </div>
  </div>

  <!-- key status -->
  <div class="card" style="margin-bottom:16px">
    <div class="row" style="align-items:center;gap:10px">
      <span class="badge" :class="cfg.has_key ? 'ok' : 'warn'">{{ cfg.has_key ? 'HIBP-Schlüssel aktiv' : 'kein HIBP-Schlüssel' }}</span>
      <span class="small muted">{{ cfg.has_key
        ? 'Adress- und Domain-Abfragen inkl. Stealer-Logs und Pastes sind aktiv.'
        : 'Ohne Schlüssel sind nur Passwort-Check und der öffentliche Katalog aktiv – Adress-/Domain-Abfragen bleiben inaktiv.' }}</span>
      <span class="spacer"></span>
      <span v-if="cfg.catalog?.count" class="small muted">{{ cfg.catalog.count.toLocaleString('de-DE') }} bekannte Breaches im Katalog</span>
      <button v-if="can('admin')" class="sm" @click="keyEdit = !keyEdit">{{ cfg.has_key ? 'Schlüssel ändern' : 'Schlüssel hinterlegen' }}</button>
    </div>
    <div v-if="keyEdit && can('admin')" class="row" style="gap:8px;align-items:flex-end;margin-top:10px">
      <label class="field" style="flex:1;margin:0"><span>HIBP API-Schlüssel (leer = entfernen)</span>
        <input v-model="keyInput" class="mono" autocomplete="off" placeholder="haveibeenpwned.com/API/Key" /></label>
      <button class="primary" @click="saveKey">Speichern</button>
      <button class="sm" @click="keyEdit = false">Abbrechen</button>
    </div>
  </div>

  <div class="card table-wrap"><table>
    <thead><tr><th>Überwacht</th><th>Status</th><th>Treffer</th><th>Zuletzt geprüft</th><th>Intervall</th><th></th></tr></thead>
    <tr v-for="t in entries" :key="t.id" :style="{ opacity: t.enabled ? 1 : .5 }">
      <td><strong>{{ t.label || t.value }}</strong>
        <div class="muted small mono">{{ t.kind === 'domain' ? '🌐 ' : '✉ ' }}{{ t.value }}</div>
        <div v-if="t.customer_name" class="muted small">{{ t.customer_name }}</div></td>
      <td>
        <span v-if="t.last_status" class="badge small" :class="STATUS_CLASS[t.last_status]">{{ t.status_label }}</span>
        <span v-else class="muted small">—</span>
      </td>
      <td class="nowrap">
        <span v-if="count(t, 'stealer_logs')" class="badge small critical">{{ count(t, 'stealer_logs') }} Stealer-Log</span>
        <span v-if="count(t, 'breaches')" class="badge small crit">{{ count(t, 'breaches') }} Leak</span>
        <span v-if="count(t, 'pastes')" class="badge small warn">{{ count(t, 'pastes') }} Paste</span>
        <span v-if="count(t, 'catalog')" class="badge small info">{{ count(t, 'catalog') }} Katalog</span>
        <span v-if="t.last_status === 'ok'" class="badge ok small">unauffällig</span>
        <span v-if="!t.last_checked" class="muted small">noch nicht geprüft</span>
      </td>
      <td class="small nowrap">{{ t.last_checked ? dt(t.last_checked) : '–' }}</td>
      <td class="small nowrap">{{ (INTERVALS.find(i => i[0] === t.interval_hours) || [])[1] || t.interval_hours + ' h' }}</td>
      <td class="right nowrap">
        <button v-if="can('operator')" class="sm" :disabled="busy === `c${t.id}` || !t.enabled" @click="check(t)">
          <span v-if="busy === `c${t.id}`" class="spin"></span>Jetzt prüfen</button>
        <button v-if="t.last_checked" class="sm" @click="viewResult(t)">Bericht</button>
        <template v-if="can('operator')"> <button class="sm" @click="open(t)">Bearbeiten</button>
          <button class="sm danger" @click="remove(t)">✕</button></template>
      </td>
    </tr>
    <tr v-if="!entries.length"><td colspan="6" class="empty">Noch nichts hinterlegt. Mit „+ Eintrag“ eine Adresse oder Domain aufnehmen.</td></tr>
  </table></div>

  <!-- editor -->
  <Modal v-if="edit" :title="edit.id ? 'Eintrag bearbeiten' : 'Neuer Eintrag'" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label class="field"><span>Art</span>
        <select v-model="edit.kind"><option value="email">E-Mail-Adresse</option><option value="domain">Ganze Domain</option></select></label>
      <label class="field"><span>{{ edit.kind === 'domain' ? 'Domain' : 'E-Mail-Adresse' }}</span>
        <input v-model="edit.value" class="mono" required :placeholder="edit.kind === 'domain' ? 'beispiel.de' : 'name@beispiel.de'" /></label>
      <label class="field"><span>Bezeichnung (optional)</span><input v-model="edit.label" placeholder="z.B. Geschäftsführung" /></label>
      <label v-if="store.customers.length" class="field"><span>Kunde</span>
        <select v-model="edit.customer_id"><option :value="null">– Eigene / keiner –</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
      <label class="field"><span>Automatisch prüfen</span>
        <select v-model.number="edit.interval_hours"><option v-for="[h, l] in INTERVALS" :key="h" :value="h">{{ l }}</option></select></label>
      <div class="row"><label class="check"><input v-model="edit.alert" type="checkbox" /> Alarm bei neuem Treffer</label>
        <label class="check"><input v-model="edit.enabled" type="checkbox" /> Aktiv</label></div>
      <span v-if="edit.kind === 'domain'" class="hint">Domain-Abfragen setzen einen HIBP-Schlüssel <em>und</em> eine bei HIBP verifizierte Domain voraus.</span>
      <span class="hint">Für Alarme muss zusätzlich eine Alarmregel vom Typ „Datenleck (E-Mail/Domain betroffen)“ bestehen.</span>
      <div class="row right"><button type="button" class="sm" @click="edit = null">Abbrechen</button>
        <button class="primary" type="submit">Speichern</button></div>
    </form>
  </Modal>

  <!-- report -->
  <Modal v-if="result" :title="`Leak-Bericht – ${result.label}`" size="wide" @close="result = null">
    <div v-if="result.status === 'error'" class="banner crit">Abfrage fehlgeschlagen: {{ result.error }}</div>
    <div v-else-if="result.status === 'nokey'" class="banner warn">Für Adress-Abfragen ist ein HIBP-Schlüssel nötig – oben hinterlegen.</div>
    <template v-else>
      <div class="row" style="align-items:center;gap:10px;margin-bottom:12px">
        <span class="badge" :class="STATUS_CLASS[result.status]" style="font-weight:700">{{ result.status === 'exposed' ? 'Betroffen' : 'Unauffällig' }}</span>
        <span class="muted small mono">{{ result.value }}</span>
        <div class="spacer"></div>
        <div class="nowrap small muted">
          <span v-if="(result.summary||{}).stealer_logs">{{ result.summary.stealer_logs }} Stealer-Log · </span>
          <span v-if="(result.summary||{}).breaches">{{ result.summary.breaches }} Leak · </span>
          <span v-if="(result.summary||{}).pastes">{{ result.summary.pastes }} Paste · </span>
          <span v-if="(result.summary||{}).catalog">{{ result.summary.catalog }} Katalog</span>
        </div>
      </div>
      <div v-if="!result.findings.length" class="banner ok">Keine Treffer gefunden. 🎉</div>
      <div v-for="(f, i) in result.findings" :key="i" class="finding">
        <div class="row" style="gap:8px;align-items:center">
          <span class="badge small" :class="SEV_CLASS[f.severity]">{{ SEV_LABEL[f.severity] }}</span>
          <strong>{{ f.title }}</strong>
          <span v-if="f.when" class="muted small">{{ f.when }}</span>
          <span class="spacer"></span>
          <span v-if="f.source" class="muted small">{{ f.source }}</span>
        </div>
        <div v-if="f.detail" class="small" style="margin-top:3px">{{ f.detail }}</div>
        <div v-if="f.recommendation" class="muted small" style="margin-top:3px">➜ {{ f.recommendation }}</div>
      </div>
    </template>
  </Modal>
</template>

<style scoped>
.finding { padding: 9px 2px; border-top: 1px solid var(--border); }
.badge.critical { font-weight: 600; }
.banner { padding: 10px 12px; border-radius: 8px; margin: 6px 0; }
.banner.ok { color: var(--ok); background: color-mix(in srgb, var(--ok) 12%, transparent); }
.banner.warn { color: var(--warn); background: color-mix(in srgb, var(--warn) 12%, transparent); }
.banner.crit { color: var(--crit); background: color-mix(in srgb, var(--crit) 12%, transparent); }
</style>
