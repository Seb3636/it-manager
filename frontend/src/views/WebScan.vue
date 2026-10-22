<script setup>
import { onMounted, ref, watch } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, on, store, toast } from '../store'
import { dt } from '../utils'

const targets = ref([])
const edit = ref(null)
const result = ref(null)       // { name, ...scanResult }
const quickUrl = ref('')
const busy = ref('')

const SEV = ['critical', 'high', 'medium', 'low', 'info']
const SEV_LABEL = { critical: 'Kritisch', high: 'Hoch', medium: 'Mittel', low: 'Niedrig', info: 'Info' }
const SEV_CLASS = { critical: 'critical', high: 'crit', medium: 'warn', low: 'info', info: '' }
const GRADE_CLASS = { A: 'ok', B: 'ok', C: 'warn', D: 'warn', F: 'crit' }
const INTERVALS = [[0, 'nur manuell'], [24, 'täglich'], [168, 'wöchentlich'], [720, 'monatlich']]

async function load() { targets.value = await get('/webscan') }
onMounted(load)
let timer
on('webscan', () => { clearTimeout(timer); timer = setTimeout(load, 1500) })

function open(t) {
  edit.value = t
    ? { ...t }
    : { name: '', url: '', customer_id: null, interval_hours: 0, alert: true, enabled: true }
}
async function save() {
  const e = edit.value
  if (!e.url.trim()) return toast('URL fehlt', 'error')
  const body = { name: e.name.trim() || e.url.trim(), url: e.url.trim(), customer_id: e.customer_id,
    interval_hours: Number(e.interval_hours) || 0, alert: e.alert, enabled: e.enabled }
  if (e.id) await put(`/webscan/${e.id}`, body); else await post('/webscan', body)
  edit.value = null
  await load()
  toast('Gespeichert', 'success')
}
async function remove(t) {
  if (!confirm(`„${t.name}“ wirklich löschen?`)) return
  await del(`/webscan/${t.id}`); await load()
}
async function scan(t) {
  busy.value = `scan${t.id}`
  try {
    const r = await post(`/webscan/${t.id}/scan`)
    result.value = { name: t.name, ...r }
    await load()
  } finally { busy.value = '' }
}
async function quickScan() {
  if (!quickUrl.value.trim()) return
  busy.value = 'quick'
  try {
    const r = await post('/webscan/scan', { url: quickUrl.value.trim() })
    result.value = { name: r.url || quickUrl.value.trim(), ...r }
  } finally { busy.value = '' }
}
async function viewResult(t) {
  const d = await get(`/webscan/${t.id}`)
  result.value = { name: t.name, status: d.last_status, grade: d.last_grade, score: d.last_score,
    summary: d.last_summary, findings: d.findings || [], url: d.url, error: d.last_error }
}
function count(t, sev) { return (t.last_summary || {})[sev] || 0 }
</script>

<template>
  <div class="page-head"><h1>Web-Sicherheit</h1><div class="spacer"></div>
    <button v-if="can('operator')" class="primary" @click="open()">+ Website</button></div>
  <p class="muted">Prüft Webseiten <strong>schonend und nur lesend</strong> auf typische Schwachstellen: TLS-Zertifikat,
    fehlende Schutz-Header, unsichere Cookies, veraltete Software (z.&nbsp;B. die PHP-Lücke <code>CVE-2024-4577</code>) und
    öffentlich erreichbare Dateien wie <code>.env</code> oder <code>.git</code>. Es werden keine Angriffe ausgeführt.
    Prüfe nur eigene bzw. von dir betreute Seiten.</p>

  <div class="card" style="margin-bottom:16px">
    <div class="row" style="gap:8px;align-items:flex-end">
      <label class="field" style="flex:1;margin:0"><span>Schnell-Scan einer Adresse (ohne Speichern)</span>
        <input v-model="quickUrl" class="mono" placeholder="https://beispiel.de" @keyup.enter="quickScan" /></label>
      <button class="primary" :disabled="busy === 'quick'" @click="quickScan">
        <span v-if="busy === 'quick'" class="spin"></span> Scannen</button>
    </div>
  </div>

  <div class="card table-wrap"><table>
    <thead><tr><th>Website</th><th>Note</th><th>Befunde</th><th>Zuletzt geprüft</th><th>Intervall</th><th></th></tr></thead>
    <tr v-for="t in targets" :key="t.id" :style="{ opacity: t.enabled ? 1 : .5 }">
      <td><strong>{{ t.name }}</strong><div class="muted small mono">{{ t.url }}</div>
        <div v-if="t.customer_name" class="muted small">{{ t.customer_name }}</div></td>
      <td>
        <span v-if="t.last_grade" class="badge" :class="GRADE_CLASS[t.last_grade]" style="font-weight:700">{{ t.last_grade }}</span>
        <span v-else class="muted small">—</span>
        <div v-if="t.last_status === 'error'" class="badge crit small" style="margin-top:3px">Fehler</div>
      </td>
      <td class="nowrap">
        <template v-for="s in SEV" :key="s">
          <span v-if="count(t, s)" class="badge small" :class="SEV_CLASS[s]" :title="SEV_LABEL[s]">{{ count(t, s) }} {{ SEV_LABEL[s] }}</span>
        </template>
        <span v-if="t.last_status === 'ok'" class="badge ok small">unauffällig</span>
        <span v-if="!t.last_scanned" class="muted small">noch nicht geprüft</span>
      </td>
      <td class="small nowrap">{{ t.last_scanned ? dt(t.last_scanned) : '–' }}</td>
      <td class="small nowrap">{{ (INTERVALS.find(i => i[0] === t.interval_hours) || [])[1] || t.interval_hours + ' h' }}</td>
      <td class="right nowrap">
        <button v-if="can('operator')" class="sm" :disabled="busy === `scan${t.id}` || !t.enabled" @click="scan(t)">
          <span v-if="busy === `scan${t.id}`" class="spin"></span>Jetzt scannen</button>
        <button v-if="t.last_scanned" class="sm" @click="viewResult(t)">Bericht</button>
        <template v-if="can('operator')"> <button class="sm" @click="open(t)">Bearbeiten</button>
          <button class="sm danger" @click="remove(t)">✕</button></template>
      </td>
    </tr>
    <tr v-if="!targets.length"><td colspan="6" class="empty">Noch keine Website hinterlegt. Mit „+ Website“ anlegen oder oben einen Schnell-Scan starten.</td></tr>
  </table></div>

  <!-- editor -->
  <Modal v-if="edit" :title="edit.id ? 'Website bearbeiten' : 'Neue Website'" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label class="field"><span>Adresse (URL)</span><input v-model="edit.url" class="mono" required placeholder="https://beispiel.de" /></label>
      <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z.B. Kundenshop" /></label>
      <label v-if="store.customers.length" class="field"><span>Kunde</span>
        <select v-model="edit.customer_id"><option :value="null">– Eigene / keiner –</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
      <label class="field"><span>Automatisch prüfen</span>
        <select v-model.number="edit.interval_hours"><option v-for="[h, l] in INTERVALS" :key="h" :value="h">{{ l }}</option></select></label>
      <div class="row"><label class="check"><input v-model="edit.alert" type="checkbox" /> Alarm bei kritischen/hohen Befunden</label>
        <label class="check"><input v-model="edit.enabled" type="checkbox" /> Aktiv</label></div>
      <span class="hint">Für Alarme muss zusätzlich eine Alarmregel vom Typ „Sicherheitslücke auf Website“ bestehen.</span>
      <div class="row right"><button type="button" class="sm" @click="edit = null">Abbrechen</button>
        <button class="primary" type="submit">Speichern</button></div>
    </form>
  </Modal>

  <!-- report -->
  <Modal v-if="result" :title="`Sicherheitsbericht – ${result.name}`" size="wide" @close="result = null">
    <div v-if="result.status === 'error'" class="banner crit">Seite nicht erreichbar: {{ result.error }}</div>
    <template v-else>
      <div class="row" style="align-items:center;gap:14px;margin-bottom:12px">
        <div class="grade" :class="GRADE_CLASS[result.grade]">{{ result.grade }}</div>
        <div>
          <div><strong>{{ result.score }}/100</strong> Punkte</div>
          <div class="muted small mono">{{ result.url }}</div>
        </div>
        <div class="spacer"></div>
        <div class="nowrap"><template v-for="s in SEV" :key="s">
          <span v-if="(result.summary || {})[s]" class="badge small" :class="SEV_CLASS[s]">{{ result.summary[s] }} {{ SEV_LABEL[s] }}</span>
        </template></div>
      </div>
      <div v-if="!result.findings.length" class="banner ok">Keine Auffälligkeiten gefunden. 🎉</div>
      <div v-for="(f, i) in result.findings" :key="i" class="finding">
        <div class="row" style="gap:8px;align-items:center">
          <span class="badge small" :class="SEV_CLASS[f.severity]">{{ SEV_LABEL[f.severity] }}</span>
          <strong>{{ f.title }}</strong>
          <a v-if="f.cve" class="muted small" :href="`https://nvd.nist.gov/vuln/detail/${f.cve}`" target="_blank" rel="noopener">{{ f.cve }} ↗</a>
          <span v-if="f.confidence && f.confidence !== 'sicher'" class="tag" :title="'Einschätzung: ' + f.confidence">{{ f.confidence }}</span>
        </div>
        <div v-if="f.detail" class="small" style="margin-top:3px">{{ f.detail }}</div>
        <div v-if="f.recommendation" class="muted small" style="margin-top:3px">➜ {{ f.recommendation }}</div>
      </div>
    </template>
  </Modal>
</template>

<style scoped>
.grade { width: 54px; height: 54px; border-radius: 12px; display: flex; align-items: center; justify-content: center;
  font-size: 30px; font-weight: 800; background: var(--bg3); border: 2px solid var(--border); }
.grade.ok { color: var(--ok); border-color: var(--ok); }
.grade.warn { color: var(--warn); border-color: var(--warn); }
.grade.crit { color: var(--crit); border-color: var(--crit); }
.finding { padding: 9px 2px; border-top: 1px solid var(--border); }
.badge.critical { font-weight: 600; }
.banner { padding: 10px 12px; border-radius: 8px; margin: 6px 0; }
.banner.ok { color: var(--ok); background: color-mix(in srgb, var(--ok) 12%, transparent); }
.banner.crit { color: var(--crit); background: color-mix(in srgb, var(--crit) 12%, transparent); }
</style>
