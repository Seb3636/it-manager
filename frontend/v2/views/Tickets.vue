<script setup>
// Central inbox for problems users reported via the "Hilfe" shortcut on their hosts (and tickets logged by hand).
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { get, post, upload } from '../api'
import { can, customerName, on, store, toast } from '../store'
import { ago, dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const rows = ref([])
const loading = ref(true)
const showDone = ref(false)
const open = ref(null)
const note = ref('')
const busy = ref(false)

// --- create a ticket by hand (e.g. a phone/e-mail request) ---
const hosts = ref([])
const form = ref(null)
const SCOPES = { user: 'Einzelner Benutzer', department: 'Abteilung', company: 'Ganzes Unternehmen' }
const PRIOS = { high: 'Sehr wichtig', normal: 'Wichtig', low: 'Nicht wichtig' }
function blankForm() { return { host_id: '', customer_id: store.customer || '', name: '', contact: '', scope: 'user', short: '', details: '', priority: 'normal' } }

// --- screenshots to attach to the new ticket (local previews until the ticket exists) ---
const shots = ref([])   // { file, url }
function addFiles(list) {
  for (const file of Array.from(list || [])) {
    if (!file.type.startsWith('image/')) continue
    if (shots.value.length >= 10) { toast('Höchstens 10 Bilder', 'error'); break }
    shots.value.push({ file, url: URL.createObjectURL(file) })
  }
}
function onPick(e) { addFiles(e.target.files); e.target.value = '' }
function removeShot(i) { URL.revokeObjectURL(shots.value[i].url); shots.value.splice(i, 1) }
function clearShots() { shots.value.forEach(s => URL.revokeObjectURL(s.url)); shots.value = [] }
function onPaste(e) {
  if (!form.value) return
  const files = Array.from(e.clipboardData?.items || []).filter(i => i.type.startsWith('image/')).map(i => i.getAsFile()).filter(Boolean)
  if (files.length) { e.preventDefault(); addFiles(files) }
}
watch(form, (f) => {
  if (f) document.addEventListener('paste', onPaste)
  else { document.removeEventListener('paste', onPaste); clearShots() }
})

async function openCreate() {
  if (!hosts.value.length) { try { hosts.value = await get('/hosts', { silent: true }) } catch {} }
  form.value = blankForm()
}
async function submitNew() {
  const f = form.value
  if (!f.short.trim()) return toast('Bitte eine Kurzbeschreibung eingeben', 'error')
  busy.value = true
  try {
    const created = await post('/reports', {
      ...f,
      host_id: f.host_id ? Number(f.host_id) : null,
      customer_id: !f.host_id && f.customer_id ? Number(f.customer_id) : null,
    })
    let failed = 0
    for (const s of shots.value) {
      try { await upload(`/reports/${created.id}/attachments`, s.file, { silent: true }) } catch { failed++ }
    }
    toast(failed ? `Ticket erstellt – ${failed} Bild(er) konnten nicht angehängt werden` : 'Ticket erstellt', failed ? 'error' : 'success')
    form.value = null
    await load()
  } catch {} finally { busy.value = false }
}

async function load() {
  try { rows.value = await get('/reports') } finally { loading.value = false }
}
onMounted(load)
const off = on('report', load)
onUnmounted(off)

const PRIO = { high: 'crit', normal: 'warn', low: '' }
const ORDER = { high: 0, normal: 1, low: 2 }
const openCount = computed(() => rows.value.filter(r => r.status === 'open').length)
const multiCustomer = computed(() => store.customers.length > 1 && !store.customer)

const shown = computed(() => rows.value
  .filter(r => showDone.value || r.status === 'open')
  .sort((a, b) => (a.status === 'open' ? 0 : 1) - (b.status === 'open' ? 0 : 1)
    || (ORDER[a.priority] ?? 1) - (ORDER[b.priority] ?? 1)
    || String(b.created).localeCompare(String(a.created))))

async function done(r) {
  busy.value = true
  try {
    const updated = await post(`/reports/${r.id}/done`, { note: note.value || null })
    // Zeile sofort lokal aktualisieren, damit sie ohne Reload verschwindet (nicht auf den Hintergrund-Refresh warten)
    const i = rows.value.findIndex(x => x.id === r.id)
    if (i >= 0) rows.value[i] = { ...rows.value[i], ...updated }
    toast(`Ticket #${r.id} erledigt`, 'success')
    note.value = ''; open.value = null
    load().catch(() => {})   // Abgleich im Hintergrund; ein Fehler darf die lokale Aktualisierung nicht zurücknehmen
  } catch {} finally { busy.value = false }
}
</script>

<template>
  <div style="margin-bottom:14px">
    <h2 style="margin:0;font-size:20px">Tickets</h2>
    <div class="muted small" style="margin-top:2px">Probleme, die Benutzer über die „Hilfe"-Verknüpfung gemeldet haben – oder von Hand erfasste Anliegen (z. B. telefonisch).</div>
  </div>

  <div class="row" style="align-items:center;gap:10px;margin-bottom:14px">
    <span class="badge" :class="openCount ? 'warn' : 'ok'">{{ openCount }} offen</span>
    <span class="grow"></span>
    <button v-if="can('operator')" class="btn sm primary" @click="openCreate">+ Neues Ticket</button>
    <label class="row small muted" style="gap:6px;cursor:pointer"><input v-model="showDone" type="checkbox" style="width:auto" /> erledigte anzeigen</label>
  </div>

  <div v-if="loading" class="card"><div class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div></div>
  <div v-else-if="!shown.length" class="card"><p class="muted" style="margin:0;padding:8px 2px">{{ showDone ? 'Noch keine Tickets.' : 'Keine offenen Tickets. 🎉' }}</p></div>

  <div v-else class="list card">
    <template v-for="r in shown" :key="r.id">
      <div class="list-row click rep-row" :style="{ opacity: r.status === 'open' ? 1 : .6 }" @click="open = open === r.id ? null : r.id">
        <span class="dot" :class="PRIO[r.priority]"></span>
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ r.short }}</strong></div>
          <div class="small muted ellipsis">
            <router-link v-if="r.host_id" class="link" :to="`/hosts/${r.host_id}`" @click.stop>{{ r.host }}</router-link>
            <span v-else>{{ r.source || 'Allgemein' }}</span>
            · {{ r.reporter_name || r.reporter || 'unbekannt' }} · {{ r.scope_label }}
          </div>
        </div>
        <div class="rep-meta">
          <span v-if="r.attachments && r.attachments.length" class="small muted nowrap" title="Screenshots angehängt">📎 {{ r.attachments.length }}</span>
          <span v-if="multiCustomer && r.customer_id" class="badge info nowrap">{{ customerName(r.customer_id) }}</span>
          <span class="badge" :class="PRIO[r.priority]">{{ r.priority_label }}</span>
          <span class="small muted nowrap" :title="dt(r.created)">{{ ago(r.created) }}</span>
          <span v-if="r.status === 'done'" class="badge ok">erledigt</span>
        </div>
      </div>
      <div v-if="open === r.id" class="rep-detail">
        <p style="white-space:pre-wrap;margin:2px 0 10px">{{ r.details || '(keine Details angegeben)' }}</p>
        <div v-if="r.attachments && r.attachments.length" class="shots" @click.stop>
          <a v-for="a in r.attachments" :key="a.id" :href="`/api/reports/${r.id}/attachments/${a.id}`" target="_blank" rel="noopener" :title="a.filename">
            <img :src="`/api/reports/${r.id}/attachments/${a.id}`" alt="Screenshot" loading="lazy" />
          </a>
        </div>
        <p v-if="r.contact" class="small" style="margin:0 0 8px">Rückruf: <strong>{{ r.contact }}</strong></p>
        <p v-if="r.status === 'done'" class="small muted" style="margin:0">Erledigt {{ dt(r.done_at) }} von {{ r.done_by }}<template v-if="r.note"> – {{ r.note }}</template></p>
        <div v-else-if="can('operator')" class="row" style="gap:8px">
          <input v-model="note" placeholder="Notiz zur Lösung (optional)" style="max-width:380px" />
          <button class="btn primary" :disabled="busy" @click.stop="done(r)">Erledigt</button>
        </div>
      </div>
    </template>
  </div>

  <Modal v-if="form" title="Neues Ticket" @close="form = null">
    <label class="field"><span>Betroffener Host</span>
      <select v-model="form.host_id">
        <option value="">Kein bestimmter Host (allgemeines Anliegen)</option>
        <option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }}<template v-if="multiCustomer && h.customer_id"> · {{ customerName(h.customer_id) }}</template></option>
      </select></label>
    <label v-if="!form.host_id && store.customers.length" class="field"><span>Kunde</span>
      <select v-model="form.customer_id">
        <option value="">– kein bestimmter Kunde –</option>
        <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
      </select></label>
    <label class="field"><span>Kurzbeschreibung</span>
      <input v-model="form.short" maxlength="160" placeholder="z. B. Drucker im Büro geht nicht" /></label>
    <label class="field"><span>Details</span>
      <textarea v-model="form.details" rows="4" maxlength="8000" placeholder="Was genau ist das Problem?"></textarea></label>
    <div class="row wrap" style="gap:12px">
      <label class="field grow" style="min-width:160px"><span>Wichtigkeit</span>
        <select v-model="form.priority"><option v-for="(l, k) in PRIOS" :key="k" :value="k">{{ l }}</option></select></label>
      <label class="field grow" style="min-width:160px"><span>Betrifft</span>
        <select v-model="form.scope"><option v-for="(l, k) in SCOPES" :key="k" :value="k">{{ l }}</option></select></label>
    </div>
    <div class="row wrap" style="gap:12px">
      <label class="field grow" style="min-width:160px"><span>Gemeldet von (optional)</span>
        <input v-model="form.name" maxlength="128" placeholder="Name der Person" /></label>
      <label class="field grow" style="min-width:160px"><span>Rückruf / Kontakt (optional)</span>
        <input v-model="form.contact" maxlength="128" placeholder="Telefon oder E-Mail" /></label>
    </div>
    <div class="field">
      <span>Screenshots (optional)</span>
      <label class="shot-add">
        <input type="file" accept="image/*" multiple hidden @change="onPick" />
        <span class="btn sm ghost">Bild auswählen …</span>
        <span class="muted small">oder mit Strg+V einfügen · PNG/JPEG, max. 10 Bilder</span>
      </label>
      <div v-if="shots.length" class="shots" style="margin-top:8px">
        <div v-for="(s, i) in shots" :key="i" class="shot-prev">
          <img :src="s.url" alt="Vorschau" />
          <button type="button" class="shot-del" title="Entfernen" @click="removeShot(i)">×</button>
        </div>
      </div>
    </div>
    <template #foot>
      <button class="btn ghost" @click="form = null">Abbrechen</button>
      <button class="btn primary" :disabled="busy || !form.short.trim()" @click="submitNew">
        <span v-if="busy" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Ticket erstellen</span>
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.rep-detail { padding: 10px 12px 12px; margin: 2px 0 6px; background: var(--surface-2); border-radius: 11px; }
.shots { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 10px; }
.shots a, .shot-prev { display: block; position: relative; }
.shots img { height: 96px; max-width: 220px; object-fit: cover; border-radius: 8px; border: 1px solid var(--border); background: var(--surface); }
.shots a:hover img { border-color: var(--accent); }
.shot-add { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; cursor: pointer; }
.shot-del { position: absolute; top: -6px; right: -6px; width: 20px; height: 20px; border-radius: 50%; border: none;
  background: var(--crit, #ef4444); color: #fff; font-size: 14px; line-height: 1; cursor: pointer; }
.nowrap { white-space: nowrap; }
.rep-row { flex-wrap: wrap; }
.rep-meta { display: flex; align-items: center; gap: 8px; margin-left: auto; flex: none; }
@media (max-width: 640px) {
  .rep-meta { width: 100%; margin-left: 26px; margin-top: 4px; }
}
</style>
