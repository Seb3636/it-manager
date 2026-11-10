<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago } from '../../src/utils'
import Modal from '../components/Modal.vue'

const cfg = ref({ has_key: false, catalog: {} })
const entries = ref([])
const loading = ref(true)
const pw = ref('')
const pwResult = ref(null)
const pwBusy = ref(false)
const editor = ref(null)
const keyEditor = ref(null)
const detail = ref(null)
const checking = ref({})
let off

async function load() {
  try { [cfg.value, entries.value] = await Promise.all([get('/breachwatch/config'), get('/breachwatch')]) }
  finally { loading.value = false }
}
onMounted(() => { load(); off = on('breachwatch', () => load()) })
onUnmounted(() => off && off())

const SEV = { critical: ['crit', 'Kritisch'], high: ['crit', 'Hoch'], medium: ['warn', 'Mittel'], low: ['info', 'Niedrig'], info: ['', 'Info'] }
const SUM = [['stealer_logs', 'Stealer-Logs', 'crit'], ['breaches', 'Breaches', 'warn'], ['pastes', 'Pastes', 'warn'], ['catalog', 'Katalog', 'info']]
const nf = new Intl.NumberFormat('de-DE')

async function checkPw() {
  if (!pw.value) return
  pwBusy.value = true
  try { pwResult.value = await post('/breachwatch/password-check', { password: pw.value }); pw.value = '' }
  catch { pwResult.value = null } finally { pwBusy.value = false }
}
async function recheck(t) {
  checking.value = { ...checking.value, [t.id]: true }
  try { await post(`/breachwatch/${t.id}/check`); await load() } catch {}
  finally { checking.value = { ...checking.value, [t.id]: false } }
}
async function openDetail(t) { try { detail.value = await get(`/breachwatch/${t.id}`) } catch {} }
function openEditor(t) { editor.value = t ? { ...t } : { kind: 'email', value: '', label: '', interval_hours: 168, alert: true, enabled: true } }
async function save() {
  const e = editor.value
  try { e.id ? await put(`/breachwatch/${e.id}`, e) : await post('/breachwatch', e); editor.value = null; await load(); toast('Gespeichert', 'success') } catch {}
}
async function remove(t) { if (confirm(`„${t.label || t.value}“ löschen?`)) { await del(`/breachwatch/${t.id}`); load() } }
async function saveKey() {
  try { await put('/breachwatch/config', { api_key: keyEditor.value }); keyEditor.value = null; await load(); toast('Schlüssel gespeichert', 'success') } catch {}
}
const statusCls = s => s === 'exposed' ? 'crit' : s === 'ok' ? 'ok' : s === 'error' ? 'crit' : ''
</script>

<template>
  <!-- password check + key status -->
  <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); margin-bottom:20px; align-items:start">
    <div class="card">
      <h3 style="margin:0 0 12px;font-size:16px">Passwort prüfen</h3>
      <form class="row wrap" style="gap:10px" @submit.prevent="checkPw">
        <input v-model="pw" type="password" autocomplete="off" placeholder="Passwort eingeben" style="flex:1;min-width:180px" />
        <button class="btn primary" :disabled="pwBusy"><span v-if="pwBusy" class="spin" style="width:16px;height:16px;border-width:2px"></span><span v-else>Prüfen</span></button>
      </form>
      <div v-if="pwResult" style="margin-top:12px">
        <div v-if="pwResult.count" class="badge crit" style="font-size:14px">⚠ {{ nf.format(pwResult.count) }}× in Leaks gefunden</div>
        <div v-else class="badge ok" style="font-size:14px">✓ in keinem bekannten Leak gefunden</div>
      </div>
      <p class="muted small" style="margin:12px 0 0">Das Passwort verlässt den Server nie (nur ein Hash-Präfix wird gesendet) und wird nicht gespeichert.</p>
    </div>

    <div class="card">
      <h3 style="margin:0 0 12px;font-size:16px">Datenquellen</h3>
      <div class="list">
        <div class="list-row" style="padding:8px 2px"><div class="grow dim">HIBP-API-Schlüssel</div>
          <span class="badge" :class="cfg.has_key ? 'ok' : 'warn'">{{ cfg.has_key ? 'aktiv' : 'nicht gesetzt' }}</span></div>
        <div class="list-row" style="padding:8px 2px"><div class="grow dim">Breach-Katalog</div><span>{{ nf.format(cfg.catalog?.count || 0) }} Breaches</span></div>
      </div>
      <div v-if="!cfg.has_key" class="muted small" style="margin-top:8px">Ohne Schlüssel laufen Passwort-Check und Domain-Katalog-Abgleich. E-Mail-/Domain-Prüfung inkl. Stealer-Logs braucht einen HIBP-Schlüssel.</div>
      <button v-if="can('admin')" class="btn sm" style="margin-top:12px" @click="keyEditor = ''">Schlüssel {{ cfg.has_key ? 'ändern' : 'hinterlegen' }}</button>
    </div>
  </div>

  <div class="row wrap" style="margin-bottom:14px">
    <div class="section-title" style="margin:0">Überwachte Adressen &amp; Domains</div>
    <button v-if="can('operator')" class="btn sm right" @click="openEditor()">+ Eintrag</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 3" :key="i" class="skeleton" style="height:140px"></div></div>
  <div v-else-if="!entries.length" class="empty"><div class="big">🔓</div>Noch keine Einträge</div>
  <div v-else class="grid cards">
    <div v-for="t in entries" :key="t.id" class="ecard link" :style="{ opacity: t.enabled ? 1 : .55 }" @click="openDetail(t)">
      <div class="head">
        <div class="avatar">{{ t.kind === 'domain' ? '🌐' : '✉' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ t.label || t.value }}</div>
          <div class="meta ellipsis mono">{{ t.value }}</div>
        </div>
        <span class="badge" :class="statusCls(t.last_status)">{{ t.status_label || 'neu' }}</span>
      </div>
      <div class="row wrap" style="gap:6px">
        <template v-for="s in SUM" :key="s[0]">
          <span v-if="t.last_summary?.[s[0]]" class="badge" :class="s[2]">{{ t.last_summary[s[0]] }} {{ s[1] }}</span>
        </template>
        <span v-if="t.last_checked" class="badge">⟳ {{ ago(t.last_checked) }}</span>
        <span v-if="t.customer_name" class="badge">{{ t.customer_name }}</span>
      </div>
      <div v-if="can('operator')" class="row" style="gap:8px" @click.stop>
        <button class="btn sm" :disabled="checking[t.id]" @click="recheck(t)">
          <span v-if="checking[t.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Prüfen</span>
        </button>
        <button class="btn sm ghost" @click="openEditor(t)">Bearbeiten</button>
        <button class="btn sm ghost right" @click="remove(t)">✕</button>
      </div>
    </div>
  </div>

  <!-- detail -->
  <Modal v-if="detail" :title="detail.label || detail.value" @close="detail = null">
    <div class="row"><span class="badge" :class="statusCls(detail.last_status)">{{ detail.status_label }}</span>
      <span class="muted small">{{ detail.last_checked ? 'geprüft ' + ago(detail.last_checked) : 'noch nicht geprüft' }}</span></div>
    <div v-if="detail.last_error" class="badge crit">{{ detail.last_error }}</div>
    <div v-if="(detail.findings || []).length" class="list">
      <div v-for="(f, i) in detail.findings" :key="i" class="list-row" style="align-items:flex-start">
        <span class="dot" :class="SEV[f.severity]?.[0]" style="margin-top:6px"></span>
        <div class="grow">
          <div><strong>{{ f.title }}</strong> <span class="badge" :class="SEV[f.severity]?.[0]" style="margin-left:4px">{{ SEV[f.severity]?.[1] }}</span></div>
          <div class="meta muted">{{ f.detail }}</div>
          <div v-if="f.recommendation" class="meta dim" style="margin-top:3px">→ {{ f.recommendation }}</div>
        </div>
      </div>
    </div>
    <div v-else class="empty" style="padding:30px"><div class="big">✓</div>Keine Treffer</div>
  </Modal>

  <!-- entry editor -->
  <Modal v-if="editor" :title="editor.id ? 'Eintrag bearbeiten' : 'Eintrag hinzufügen'" @close="editor = null">
    <label class="field"><span>Typ</span><select v-model="editor.kind"><option value="email">E-Mail-Adresse</option><option value="domain">Domain</option></select></label>
    <label class="field"><span>{{ editor.kind === 'domain' ? 'Domain' : 'E-Mail-Adresse' }}</span>
      <input v-model="editor.value" class="mono" :placeholder="editor.kind === 'domain' ? 'firma.de' : 'name@firma.de'" required /></label>
    <label class="field"><span>Bezeichnung (optional)</span><input v-model="editor.label" placeholder="z. B. Geschäftsführung" /></label>
    <label class="field"><span>Automatisch prüfen</span>
      <select v-model.number="editor.interval_hours"><option :value="0">manuell</option><option :value="24">täglich</option><option :value="168">wöchentlich</option><option :value="720">monatlich</option></select></label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="editor.alert" style="width:auto" /> bei neuem Treffer alarmieren</label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="editor.enabled" style="width:auto" /> aktiv</label>
    <template #foot>
      <button class="btn ghost" @click="editor = null">Abbrechen</button>
      <button class="btn primary" @click="save">Speichern</button>
    </template>
  </Modal>

  <!-- key editor -->
  <Modal v-if="keyEditor !== null" title="HIBP-API-Schlüssel" @close="keyEditor = null">
    <label class="field"><span>Schlüssel</span><input v-model="keyEditor" type="password" autocomplete="off" placeholder="leer lassen = entfernen" /></label>
    <p class="muted small">Der Schlüssel wird verschlüsselt gespeichert und schaltet E-Mail-/Domain-Prüfung samt Stealer-Logs frei.</p>
    <template #foot>
      <button class="btn ghost" @click="keyEditor = null">Abbrechen</button>
      <button class="btn primary" @click="saveKey">Speichern</button>
    </template>
  </Modal>
</template>
