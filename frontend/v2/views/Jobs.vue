<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../../src/utils'
import Menu from '../components/Menu.vue'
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
// häufige Zeitpläne in Klartext, alles andere als Cron-Ausdruck
function cronText(c) {
  const known = CRON_EXAMPLES.find(([x]) => x === c)
  if (known) return known[1]
  const m = /^(\d+) (\d+) (\*|\d+) \* (\*|[0-7]|1-5)$/.exec(c || '')
  if (!m) return c
  const at = `${m[2].padStart(2, '0')}:${m[1].padStart(2, '0')}`
  if (m[4] !== '*') return m[3] !== '*' ? c : `${m[4] === '1-5' ? 'Mo bis Fr' : ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'][m[4] % 7]} ${at}`
  return m[3] === '*' ? `täglich ${at}` : `am ${m[3]}. um ${at}`
}
function trigger(j) {
  if (j.trigger === 'online') return 'Beim Erreichbarwerden' + (j.online_mode === 'every' ? ' (jedes Mal)' : ' (einmalig)')
  return cronText(j.cron)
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
  <div class="toolbar">
    <span class="dim">Skripte, die nach Zeitplan oder bei Erreichbarkeit laufen.</span>
    <button v-if="can('admin')" class="btn sm primary right" @click="newJob()">+ Zeitplan</button>
  </div>

  <div v-if="loading" class="skeleton" style="height:260px"></div>
  <div v-else-if="!jobs.length" class="empty">Noch keine Zeitpläne</div>

  <div v-else class="rows" style="--cols:minmax(180px, 1.4fr) minmax(130px, 1fr) minmax(130px, .9fr) minmax(110px, .7fr) auto;--cols-sm:minmax(0, 1fr) auto">
    <div v-for="j in jobs" :key="j.id" class="trow" :class="{ link: can('admin'), off: !j.enabled }" @click="can('admin') && editJob(j)">
      <div>
        <div class="t ellipsis">{{ j.name }}</div>
        <div class="s ellipsis">{{ scriptName(j.script_id) }}, {{ target(j) }}</div>
      </div>
      <span class="dim ellipsis opt">{{ trigger(j) }}</span>
      <span class="dim ellipsis opt">{{ !j.enabled ? 'pausiert' : j.next_run ? `nächster ${dt(j.next_run)}` : '' }}</span>
      <span class="ellipsis opt" :class="j.last_status === 'failed' ? 'is-crit' : j.last_status === 'partial' ? 'is-warn' : 'dim'" :title="j.last_run ? dt(j.last_run) : ''">
        {{ !j.last_run ? 'noch nie gelaufen' : ['failed', 'partial'].includes(j.last_status) ? (STATUS[j.last_status] || ['', j.last_status])[1] : ago(j.last_run) }}</span>
      <div class="end" style="flex-wrap:nowrap" @click.stop>
        <button v-if="can('operator')" class="btn sm ghost" :disabled="running[j.id]" @click="run(j)">
          <span v-if="running[j.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Ausführen</span>
        </button>
        <Menu v-if="can('admin')">
          <button @click="editJob(j)">Bearbeiten</button>
          <button @click="toggleEnabled(j)">{{ j.enabled ? 'Pausieren' : 'Aktivieren' }}</button>
        </Menu>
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
