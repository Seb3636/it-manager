<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../../src/utils'

const jobs = ref([])
const scripts = ref([])
const loading = ref(true)
const running = ref({})
let off

async function load() {
  try { [jobs.value, scripts.value] = await Promise.all([get('/jobs'), get('/scripts')]) }
  finally { loading.value = false }
}
onMounted(() => { load(); off = on('jobrun', () => load()) })
onUnmounted(() => off && off())

const scriptName = id => scripts.value.find(s => s.id === id)?.name || '–'
const STATUS = { success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'], running: ['info', 'Läuft'] }
function trigger(j) {
  if (j.trigger === 'online') return 'Beim Erreichbarwerden' + (j.online_mode === 'every' ? ' (jedes Mal)' : ' (einmalig)')
  return j.cron
}
function target(j) {
  const h = (j.host_ids || []).length, t = (j.tags || []).length
  return [h ? `${h} Host${h === 1 ? '' : 's'}` : '', ...(j.tags || []).map(x => '#' + x)].filter(Boolean).join(', ') || 'alle'
}
async function run(j) {
  running.value = { ...running.value, [j.id]: true }
  try { await post(`/jobs/${j.id}/run`); toast(`„${j.name}“ gestartet`, 'success') }
  catch {} finally { running.value = { ...running.value, [j.id]: false } }
}
</script>

<template>
  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:150px"></div></div>
  <div v-else-if="!jobs.length" class="empty"><div class="big">◷</div>Keine Zeitpläne
    <div class="muted small" style="margin-top:8px">Zeitpläne werden in der klassischen Oberfläche angelegt.</div>
  </div>

  <div v-else class="grid cards">
    <div v-for="j in jobs" :key="j.id" class="ecard" :style="{ opacity: j.enabled ? 1 : .55 }">
      <div class="head">
        <div class="avatar">◷</div>
        <div class="grow" style="min-width:0">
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
        <span v-if="!j.enabled" class="badge">deaktiviert</span>
        <span v-if="j.notify_on_failure" class="badge">Alarm bei Fehler</span>
        <button v-if="can('operator')" class="btn sm right" :disabled="running[j.id]" @click="run(j)">
          <span v-if="running[j.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Jetzt ausführen</span>
        </button>
      </div>
    </div>
  </div>
</template>
