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
    host_ids: [], tags: [], cron: '0 3 * * *', trigger: 'cron', online_mode: 'once', enabled: true, notify_on_failure: true }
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
async function reset(j) {
  if (!confirm(`„${j.name}“ auf allen Ziel-Hosts erneut ausführen, sobald sie online sind?`)) return
  await post(`/jobs/${j.id}/reset`)
  jobs.value = await get('/jobs')
}
const ST = { success: '✓', failed: '✕', running: '…', pending: '○' }
const progress = j => j.online_progress ? `${j.online_progress.filter(p => p.status === 'success').length}/${j.online_progress.length} erledigt` : ''
const progressTitle = j => (j.online_progress || []).map(p => `${ST[p.status]} ${p.host}${p.status === 'failed' ? ' (fehlgeschlagen – erneut beim nächsten Online-Gehen)' : p.status === 'pending' ? ' (wartet)' : ''}`).join('\n')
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
  <p class="muted">Skripte regelmäßig per Cron-Ausdruck ausführen (Zeitzone Europe/Berlin) – oder dann, wenn ein Host online ist
    (z.B. Laptops/Workstations, die nicht dauerhaft laufen). Fehlschläge lösen die Alarmregel „Job fehlgeschlagen“ aus.</p>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Skript</th><th>Ziele</th><th>Auslöser</th><th>Nächster Lauf</th><th>Letzter Lauf</th><th></th></tr></thead>
      <tr v-for="j in jobs" :key="j.id" :style="{ opacity: j.enabled ? 1 : .5 }">
        <td><strong>{{ j.name }}</strong></td>
        <td>{{ scriptName(j.script_id) }}</td>
        <td class="small">{{ targetText(j) }}</td>
        <td v-if="j.trigger === 'online'" class="small">{{ j.online_mode === 'once' ? 'nächstes Mal online' : 'jedes Mal, wenn online' }}</td>
        <td v-else class="mono">{{ j.cron }}</td>
        <td class="small nowrap">
          <template v-if="!j.enabled">deaktiviert</template>
          <span v-else-if="j.online_progress" :title="progressTitle(j)">{{ progress(j) }}
            <span v-for="p in j.online_progress" :key="p.host_id" :style="{ color: { success: 'var(--ok)', failed: 'var(--crit)' }[p.status] || 'var(--muted)' }">{{ ST[p.status] }}</span></span>
          <template v-else-if="j.trigger === 'online'">bei Wiederkehr</template>
          <template v-else>{{ dt(j.next_run) }}</template></td>
        <td class="nowrap"><Status v-if="j.last_status" :value="j.last_status" /> <span class="small muted">{{ dt(j.last_run) }}</span></td>
        <td class="right nowrap">
          <button v-if="can('operator')" class="sm" @click="trigger(j)">▶ Jetzt</button>
          <router-link :to="`/runs?job=${j.id}`" class="btn sm" style="padding:3px 8px;font-size:12px">Verlauf</router-link>
          <template v-if="can('admin')">
            <button v-if="j.online_progress" class="sm" title="Auf allen Hosts erneut ausführen, sobald sie online sind" @click="reset(j)">↺</button>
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
      <div class="field full"><span>Ausführen</span><div class="row">
        <label class="check"><input v-model="edit.trigger" type="radio" value="cron" /> nach Zeitplan</label>
        <label class="check"><input v-model="edit.trigger" type="radio" value="online" /> wenn der Host online ist</label></div></div>
      <template v-if="edit.trigger === 'cron'">
        <label class="field"><span>Cron (Minute Stunde Tag Monat Wochentag)</span><input v-model="edit.cron" class="mono" /></label>
        <label class="field"><span>Vorlage</span><select @change="edit.cron = $event.target.value"><option value="">–</option><option v-for="(c, l) in PRESETS" :key="l" :value="c">{{ l }}</option></select></label>
      </template>
      <template v-else>
        <label class="field full"><span>Wann</span><select v-model="edit.online_mode">
          <option value="once">einmalig – sobald der Host das nächste Mal online ist (jeder Host genau einmal)</option>
          <option value="every">jedes Mal, wenn der Host wieder online kommt</option></select></label>
        <p class="hint full" style="margin:0">{{ edit.online_mode === 'once'
          ? 'Ist ein Host bereits online, läuft das Skript sofort. Schlägt es fehl, wird es beim nächsten Online-Gehen erneut versucht. Mit ↺ in der Liste lässt sich alles erneut auslösen.'
          : 'Läuft ca. 20 Sekunden nachdem ein Host von offline zu online wechselt (z.B. nach dem Einschalten) – nicht bei Hosts, die ohnehin laufen.' }}
          Ob ein Host online ist, erkennt das Monitoring (Agent oder SSH-Abfrage).</p>
      </template>
      <div class="full"><HostSelect v-model:host-ids="edit.host_ids" v-model:tags="edit.tags" :hosts="hosts" /></div>
      <label class="check"><input v-model="edit.enabled" type="checkbox" /> aktiv</label>
      <label class="check"><input v-model="edit.notify_on_failure" type="checkbox" /> bei Fehler benachrichtigen</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
