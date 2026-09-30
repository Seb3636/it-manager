<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import HostSelect from '../components/HostSelect.vue'
import Modal from '../components/Modal.vue'
import Status from '../components/Status.vue'
import { can, showRun, toast } from '../store'
import { dt } from '../utils'

const route = useRoute()
const router = useRouter()
const jobs = ref([])
const scripts = ref([])
const hosts = ref([])
const edit = ref(null)
const PRESETS = { 'Täglich 03:00': '0 3 * * *', 'Sonntags 04:00': '0 4 * * 0', 'Stündlich': '0 * * * *', 'Alle 15 min': '*/15 * * * *', 'Monatlich am 1.': '0 5 1 * *' }

async function load() {
  jobs.value = await get('/jobs')
  scripts.value = await get('/scripts')
  hosts.value = await get('/hosts')
  if (route.query.script) open(null, +route.query.script)
}
onMounted(load)

function open(j, scriptId) {
  edit.value = j ? { ...j } : { name: scripts.value.find(s => s.id === scriptId)?.name || '', script_id: scriptId || scripts.value[0]?.id,
    host_ids: [], tags: [], cron: '0 3 * * *', enabled: true, notify_on_failure: true }
}
async function save() {
  const j = edit.value
  j.id ? await put(`/jobs/${j.id}`, j) : await post('/jobs', j)
  edit.value = null
  toast('Gespeichert', 'success')
  router.replace({ query: {} })
  jobs.value = await get('/jobs')
}
async function remove(j) {
  if (!confirm(`Zeitplan ${j.name} löschen?`)) return
  await del(`/jobs/${j.id}`)
  jobs.value = await get('/jobs')
}
async function trigger(j) {
  const r = await post(`/jobs/${j.id}/run`)
  showRun(r.run_id)
}
async function toggle(j) {
  await put(`/jobs/${j.id}`, { ...j, enabled: !j.enabled })
  jobs.value = await get('/jobs')
}
const scriptName = id => scripts.value.find(s => s.id === id)?.name
const targetText = j => [...j.tags.map(t => `#${t}`), ...j.host_ids.map(id => hosts.value.find(h => h.id === id)?.name)].filter(Boolean).join(', ')
</script>

<template>
  <div class="page-head"><h1>Zeitpläne</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" :disabled="!scripts.length" @click="open()">+ Zeitplan</button></div>
  <p class="muted">Skripte regelmäßig per Cron-Ausdruck ausführen (Zeitzone Europe/Berlin). Fehlschläge lösen die Alarmregel „Job fehlgeschlagen“ aus.</p>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Skript</th><th>Ziele</th><th>Cron</th><th>Nächster Lauf</th><th>Letzter Lauf</th><th></th></tr></thead>
      <tr v-for="j in jobs" :key="j.id" :style="{ opacity: j.enabled ? 1 : .5 }">
        <td><strong>{{ j.name }}</strong></td>
        <td>{{ scriptName(j.script_id) }}</td>
        <td class="small">{{ targetText(j) }}</td>
        <td class="mono">{{ j.cron }}</td>
        <td class="small nowrap">{{ j.enabled ? dt(j.next_run) : 'deaktiviert' }}</td>
        <td class="nowrap"><Status v-if="j.last_status" :value="j.last_status" /> <span class="small muted">{{ dt(j.last_run) }}</span></td>
        <td class="right nowrap">
          <button v-if="can('operator')" class="sm" @click="trigger(j)">▶ Jetzt</button>
          <router-link :to="`/runs?job=${j.id}`" class="btn sm" style="padding:3px 8px;font-size:12px">Verlauf</router-link>
          <template v-if="can('admin')">
            <button class="sm" @click="toggle(j)">{{ j.enabled ? 'Pausieren' : 'Aktivieren' }}</button>
            <button class="sm" @click="open(j)">Bearbeiten</button>
            <button class="sm danger" @click="remove(j)">✕</button>
          </template>
        </td>
      </tr>
      <tr v-if="!jobs.length"><td colspan="7" class="empty">Keine Zeitpläne</td></tr>
    </table>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'Zeitplan bearbeiten' : 'Neuer Zeitplan'" size="wide" @close="edit = null">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
      <label class="field"><span>Skript</span><select v-model="edit.script_id"><option v-for="s in scripts" :key="s.id" :value="s.id">{{ s.name }}</option></select></label>
      <label class="field"><span>Cron (Minute Stunde Tag Monat Wochentag)</span><input v-model="edit.cron" class="mono" /></label>
      <label class="field"><span>Vorlage</span><select @change="edit.cron = $event.target.value"><option value="">–</option><option v-for="(c, l) in PRESETS" :key="l" :value="c">{{ l }}</option></select></label>
      <div class="full"><HostSelect v-model:host-ids="edit.host_ids" v-model:tags="edit.tags" :hosts="hosts" /></div>
      <label class="check"><input v-model="edit.enabled" type="checkbox" /> aktiv</label>
      <label class="check"><input v-model="edit.notify_on_failure" type="checkbox" /> bei Fehler benachrichtigen</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
