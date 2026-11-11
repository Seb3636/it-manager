<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const route = useRoute()
const jobs = ref([])
const scripts = ref([])
const hosts = ref([])
const loading = ref(true)
const running = ref({})
const cur = ref(null)   // job being created/edited
let off

async function load() {
  try { [jobs.value, scripts.value] = await Promise.all([get('/jobs'), get('/scripts')]) }
  finally { loading.value = false }
}
onMounted(async () => {
  await load()
  if (can('admin')) hosts.value = await get('/hosts', { silent: true }).catch(() => [])
  off = on('jobrun', () => load())
  const sid = Number(route.query.script)
  if (sid && can('admin')) newJob(sid)
})
onUnmounted(() => off && off())

const scriptName = id => scripts.value.find(s => s.id === id)?.name || '–'
const STATUS = { success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'], running: ['info', 'Läuft'] }
function trigger(j) {
  if (j.trigger === 'online') return 'Beim Erreichbarwerden' + (j.online_mode === 'every' ? ' (jedes Mal)' : ' (einmalig)')
  return j.cron
}
function target(j) {
  const h = (j.host_ids || []).length
  return [h ? `${h} Host${h === 1 ? '' : 's'}` : '', ...(j.tags || []).map(x => '#' + x)].filter(Boolean).join(', ') || 'alle'
}
async function run(j) {
  running.value = { ...running.value, [j.id]: true }
  try { await post(`/jobs/${j.id}/run`); toast(`„${j.name}“ gestartet`, 'success') }
  catch {} finally { running.value = { ...running.value, [j.id]: false } }
}

// ---- admin: create / edit / delete ----
const CRON_EXAMPLES = [['0 3 * * *', 'täglich 03:00'], ['*/15 * * * *', 'alle 15 min'], ['0 2 * * 0', 'So 02:00'], ['30 4 1 * *', 'am 1. um 04:30']]
function newJob(scriptId) {
  cur.value = { name: '', script_id: scriptId || scripts.value[0]?.id || null, host_ids: [], tags: [],
    cron: '0 3 * * *', trigger: 'cron', online_mode: 'once', enabled: true, notify_on_failure: true, q: '' }
}
function editJob(j) { cur.value = { ...j, tags: [...(j.tags || [])], host_ids: [...(j.host_ids || [])], q: '' } }
function payload(j) {
  return { name: j.name, script_id: j.script_id, host_ids: j.host_ids, tags: j.tags, cron: j.cron,
    trigger: j.trigger, online_mode: j.online_mode, enabled: j.enabled, notify_on_failure: j.notify_on_failure }
}
async function saveJob() {
  const j = cur.value
  if (!j.name?.trim()) { toast('Name fehlt', 'error'); return }
  if (!j.script_id) { toast('Skript wählen', 'error'); return }
  if (!j.host_ids.length && !j.tags.length) { toast('Mindestens einen Host oder Tag wählen', 'error'); return }
  try {
    if (j.id) await put(`/jobs/${j.id}`, payload(j))
    else await post('/jobs', payload(j))
    toast('Gespeichert', 'success'); cur.value = null; load()
  } catch {}
}
async function removeJob() {
  if (!confirm(`Zeitplan „${cur.value.name}“ löschen?`)) return
  try { await del(`/jobs/${cur.value.id}`); cur.value = null; load() } catch {}
}
async function toggleEnabled(j) {
  try { await put(`/jobs/${j.id}`, { ...payload(j), enabled: !j.enabled }); load() } catch {}
}
const jobHosts = computed(() => {
  if (!cur.value) return []
  const t = (cur.value.q || '').toLowerCase().trim()
  return hosts.value.filter(h => !t || `${h.name} ${h.address || ''}`.toLowerCase().includes(t))
})
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <h2 v-if="jobs.length" style="margin:0;font-size:20px">Zeitpläne</h2>
    <button v-if="can('admin')" class="btn sm right" @click="newJob()">+ Neuer Zeitplan</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:150px"></div></div>
  <div v-else-if="!jobs.length" class="empty"><div class="big">◷</div>Keine Zeitpläne
    <div v-if="can('admin')" style="margin-top:12px"><button class="btn sm" @click="newJob()">+ Neuer Zeitplan</button></div>
  </div>

  <div v-else class="grid cards">
    <div v-for="j in jobs" :key="j.id" class="ecard" :style="{ opacity: j.enabled ? 1 : .55 }">
      <div class="head">
        <div class="avatar">◷</div>
        <div class="grow link" style="min-width:0" @click="can('admin') && editJob(j)">
          <div class="name ellipsis">{{ j.name }}</div>
          <div class="meta ellipsis">❯ {{ scriptName(j.script_id) }}</div>
        </div>
        <span v-if="j.last_status" class="badge" :class="(STATUS[j.last_status] || [''])[0]">{{ (STATUS[j.last_status] || ['', j.last_status])[1] }}</span>
        <span v-else class="badge">neu</span>
      </div>
      <div class="list" style="margin-top:2px">
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Auslöser</div><span class="mono small right ellipsis">{{ trigger(j) }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Ziel</div><span class="small right ellipsis">{{ target(j) }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Zuletzt</div><span class="small">{{ j.last_run ? ago(j.last_run) : '–' }}</span></div>
        <div v-if="j.trigger !== 'online'" class="list-row" style="padding:7px 2px"><div class="grow dim">Nächster</div><span class="small">{{ j.next_run ? dt(j.next_run) : '–' }}</span></div>
      </div>
      <div class="row wrap" style="gap:6px">
        <span v-if="j.notify_on_failure" class="badge">Alarm bei Fehler</span>
        <label v-if="can('admin')" class="row" style="gap:5px;cursor:pointer" title="Aktiv"><input type="checkbox" :checked="j.enabled" style="width:auto" @change="toggleEnabled(j)" /> <span class="small muted">aktiv</span></label>
        <button v-if="can('operator')" class="btn sm right" :disabled="running[j.id]" @click="run(j)">
          <span v-if="running[j.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Jetzt ausführen</span>
        </button>
      </div>
    </div>
  </div>

  <Modal v-if="cur" :title="cur.id ? 'Zeitplan bearbeiten' : 'Neuer Zeitplan'" @close="cur = null">
    <label class="field"><span>Name</span><input v-model="cur.name" placeholder="z. B. Nächtliche Updates" /></label>
    <label class="field"><span>Skript</span>
      <select v-model="cur.script_id"><option v-for="s in scripts" :key="s.id" :value="s.id">{{ s.name }}</option></select></label>

    <div class="field"><span>Auslöser</span>
      <div class="pill-picker">
        <button :class="{ active: cur.trigger === 'cron' }" @click="cur.trigger = 'cron'">Zeitplan (Cron)</button>
        <button :class="{ active: cur.trigger === 'online' }" @click="cur.trigger = 'online'">Bei Erreichbarkeit</button>
      </div>
    </div>
    <label v-if="cur.trigger === 'cron'" class="field"><span>Cron-Ausdruck</span>
      <input v-model="cur.cron" class="mono" placeholder="min std tag monat wochentag" />
      <div class="row wrap" style="gap:5px;margin-top:4px">
        <button v-for="[c, l] in CRON_EXAMPLES" :key="c" class="badge link" @click="cur.cron = c">{{ l }}</button>
      </div>
    </label>
    <label v-else class="field"><span>Modus</span>
      <select v-model="cur.online_mode"><option value="once">einmalig je Host</option><option value="every">jedes Mal beim Erreichbarwerden</option></select></label>

    <div class="field"><span>Ziel-Hosts</span>
      <div class="search" style="max-width:none;margin-bottom:6px"><input v-model="cur.q" placeholder="Hosts filtern …" /></div>
      <div class="list" style="max-height:30vh;overflow:auto;border:1px solid var(--border);border-radius:10px;padding:2px 8px">
        <label v-for="h in jobHosts" :key="h.id" class="list-row link" style="padding:6px 2px;cursor:pointer">
          <input type="checkbox" v-model="cur.host_ids" :value="h.id" style="width:auto" />
          <span class="dot" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''"></span>
          <div class="grow ellipsis">{{ h.name }}</div>
        </label>
        <div v-if="!jobHosts.length" class="empty small" style="padding:16px">Keine Hosts</div>
      </div>
    </div>
    <label class="field"><span>oder nach Tags (kommagetrennt)</span>
      <input :value="cur.tags.join(', ')" placeholder="z. B. linux, produktiv"
        @input="cur.tags = $event.target.value.split(',').map(t => t.trim()).filter(Boolean)" /></label>

    <label class="row" style="gap:8px"><input type="checkbox" v-model="cur.enabled" style="width:auto" /> aktiv</label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="cur.notify_on_failure" style="width:auto" /> Alarm bei Fehlschlag</label>

    <template #foot>
      <button v-if="cur.id" class="btn ghost" style="margin-right:auto;color:var(--crit)" @click="removeJob">Löschen</button>
      <button class="btn ghost" @click="cur = null">Abbrechen</button>
      <button class="btn" @click="saveJob">Speichern</button>
    </template>
  </Modal>
</template>
