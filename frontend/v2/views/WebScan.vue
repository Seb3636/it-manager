<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago } from '../../src/utils'
import Modal from '../components/Modal.vue'

const targets = ref([])
const loading = ref(true)
const quickUrl = ref('')
const quickBusy = ref(false)
const result = ref(null)          // { name, ...scan }
const editor = ref(null)          // add/edit target
const scanning = ref({})          // id -> bool
let off

async function load() {
  try { targets.value = await get('/webscan') } finally { loading.value = false }
}
onMounted(() => { load(); off = on('webscan', () => load()) })
onUnmounted(() => off && off())

const SEV = { critical: ['crit', 'Kritisch'], high: ['crit', 'Hoch'], medium: ['warn', 'Mittel'], low: ['info', 'Niedrig'], info: ['', 'Info'] }
const gradeCls = g => !g ? '' : g === 'A' || g === 'B' ? 'ok' : g === 'C' ? 'warn' : 'crit'

async function quickScan() {
  if (!quickUrl.value.trim()) return
  quickBusy.value = true
  try { result.value = { name: quickUrl.value.trim(), ...(await post('/webscan/scan', { url: quickUrl.value.trim() })) } }
  catch {} finally { quickBusy.value = false }
}
async function rescan(t) {
  scanning.value = { ...scanning.value, [t.id]: true }
  try { await post(`/webscan/${t.id}/scan`); await load(); toast(`„${t.name}“ gescannt`, 'success') }
  catch {} finally { scanning.value = { ...scanning.value, [t.id]: false } }
}
async function openDetail(t) {
  try { result.value = { name: t.name, ...(await get(`/webscan/${t.id}`)) } } catch {}
}
function openEditor(t) { editor.value = t ? { ...t } : { name: '', url: '', interval_hours: 24, alert: true, enabled: true } }
async function save() {
  const e = editor.value
  try {
    e.id ? await put(`/webscan/${e.id}`, e) : await post('/webscan', e)
    editor.value = null; await load(); toast('Gespeichert', 'success')
  } catch {}
}
async function remove(t) {
  if (!confirm(`Ziel „${t.name}“ löschen?`)) return
  await del(`/webscan/${t.id}`); load()
}
const sevList = ['critical', 'high', 'medium', 'low']
</script>

<template>
  <div class="card" style="margin-bottom:20px">
    <h3 style="margin:0 0 12px;font-size:16px">Schnell-Scan</h3>
    <form class="row wrap" style="gap:10px" @submit.prevent="quickScan">
      <input v-model="quickUrl" placeholder="https://www.example.de" style="flex:1;min-width:240px" />
      <button class="btn primary" :disabled="quickBusy">
        <span v-if="quickBusy" class="spin" style="width:16px;height:16px;border-width:2px"></span><span v-else>Scannen</span>
      </button>
    </form>
    <p class="muted small" style="margin:10px 0 0">Passive Prüfung (TLS, Header, Cookies, offengelegte Dateien, bekannte Versionen) – ohne Angriff.</p>
  </div>

  <div class="row wrap" style="margin-bottom:14px">
    <div class="section-title" style="margin:0">Überwachte Seiten</div>
    <button v-if="can('operator')" class="btn sm right" @click="openEditor()">+ Seite</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 3" :key="i" class="skeleton" style="height:150px"></div></div>
  <div v-else-if="!targets.length" class="empty"><div class="big">🛡</div>Noch keine überwachten Seiten</div>
  <div v-else class="grid cards">
    <div v-for="t in targets" :key="t.id" class="ecard link" :style="{ opacity: t.enabled ? 1 : .55 }" @click="openDetail(t)">
      <div class="head">
        <div class="avatar" style="font-weight:800" :class="gradeCls(t.last_grade)"
          :style="{ background: 'var(--surface-2)' }">{{ t.last_grade || '–' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ t.name }}</div>
          <div class="meta ellipsis mono">{{ t.url }}</div>
        </div>
        <span class="badge" :class="t.last_status === 'ok' ? 'ok' : t.last_status === 'error' ? 'crit' : t.last_status === 'findings' ? 'warn' : ''">{{ t.status_label || 'neu' }}</span>
      </div>
      <div class="row wrap" style="gap:6px">
        <template v-for="s in sevList" :key="s">
          <span v-if="t.last_summary?.[s]" class="badge" :class="SEV[s][0]">{{ t.last_summary[s] }} {{ SEV[s][1] }}</span>
        </template>
        <span v-if="t.last_scanned" class="badge">⟳ {{ ago(t.last_scanned) }}</span>
        <span v-if="t.customer_name" class="badge">{{ t.customer_name }}</span>
      </div>
      <div v-if="can('operator')" class="row" style="gap:8px" @click.stop>
        <button class="btn sm" :disabled="scanning[t.id]" @click="rescan(t)">
          <span v-if="scanning[t.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Scannen</span>
        </button>
        <button class="btn sm ghost" @click="openEditor(t)">Bearbeiten</button>
        <button class="btn sm ghost right" @click="remove(t)">✕</button>
      </div>
    </div>
  </div>

  <!-- scan result / detail -->
  <Modal v-if="result" :title="result.name" @close="result = null">
    <div class="row" style="gap:14px">
      <div class="avatar" style="width:56px;height:56px;border-radius:16px;font-size:26px;font-weight:800;display:grid;place-items:center;background:var(--surface-2)" :class="gradeCls(result.grade)">{{ result.grade || '–' }}</div>
      <div>
        <div style="font-size:15px"><strong>{{ result.score != null ? result.score + ' / 100' : 'nicht erreichbar' }}</strong></div>
        <div class="muted small">{{ result.url }}</div>
      </div>
    </div>
    <div v-if="result.error" class="badge crit">{{ result.error }}</div>
    <div v-if="(result.findings || []).length" class="list">
      <div v-for="(f, i) in result.findings" :key="i" class="list-row" style="align-items:flex-start">
        <span class="dot" :class="SEV[f.severity]?.[0]" style="margin-top:6px"></span>
        <div class="grow">
          <div><strong>{{ f.title }}</strong> <span class="badge" :class="SEV[f.severity]?.[0]" style="margin-left:4px">{{ SEV[f.severity]?.[1] }}</span></div>
          <div class="meta muted">{{ f.detail }}</div>
          <div v-if="f.recommendation" class="meta dim" style="margin-top:3px">→ {{ f.recommendation }}</div>
        </div>
      </div>
    </div>
    <div v-else-if="!result.error" class="empty" style="padding:30px"><div class="big">✓</div>Keine Auffälligkeiten</div>
  </Modal>

  <!-- editor -->
  <Modal v-if="editor" :title="editor.id ? 'Seite bearbeiten' : 'Seite hinzufügen'" @close="editor = null">
    <label class="field"><span>Name</span><input v-model="editor.name" required /></label>
    <label class="field"><span>URL</span><input v-model="editor.url" class="mono" placeholder="https://www.example.de" required /></label>
    <label class="field"><span>Automatisch prüfen</span>
      <select v-model.number="editor.interval_hours"><option :value="0">manuell</option><option :value="24">täglich</option><option :value="168">wöchentlich</option></select></label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="editor.alert" style="width:auto" /> bei Auffälligkeiten alarmieren</label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="editor.enabled" style="width:auto" /> aktiv</label>
    <template #foot>
      <button class="btn ghost" @click="editor = null">Abbrechen</button>
      <button class="btn primary" @click="save">Speichern</button>
    </template>
  </Modal>
</template>
