<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, bytes, dt } from '../../src/utils'

const jobs = ref([])
const loading = ref(true)
const running = ref({})
let off

async function load() {
  try { jobs.value = await get('/backup/jobs') } finally { loading.value = false }
}
onMounted(() => { load(); off = on('backuprun', () => load()) })
onUnmounted(() => off && off())

async function runBackup(j) {
  if (!confirm(`Backup „${j.name}“ jetzt starten?`)) return
  running.value = { ...running.value, [j.id]: true }
  try { await post(`/backup/jobs/${j.id}/run`); toast(`„${j.name}“ gestartet`, 'success'); setTimeout(load, 1500) }
  catch {} finally { running.value = { ...running.value, [j.id]: false } }
}

const STATUS = {
  success: ['ok', 'Erfolgreich'], failed: ['crit', 'Fehlgeschlagen'], partial: ['warn', 'Teilweise'],
  running: ['info', 'Läuft'], overdue: ['warn', 'Überfällig'],
}
function st(j) {
  if (j.running) return ['info', 'Läuft']
  return STATUS[j.last_status] || ['', j.last_status ? j.last_status : 'noch nie']
}
const stats = computed(() => ({
  total: jobs.value.length,
  ok: jobs.value.filter(j => j.last_status === 'success').length,
  bad: jobs.value.filter(j => j.last_status === 'failed' || j.last_status === 'overdue').length,
}))
</script>

<template>
  <div class="grid tiles" style="margin-bottom:18px">
    <div class="tile" :style="{ '--tint': 'var(--info)' }"><div class="tile-top"><div class="ico">⛁</div></div><div class="value">{{ stats.total }}</div><div class="label">Backup-Aufträge</div></div>
    <div class="tile" :style="{ '--tint': 'var(--ok)' }"><div class="tile-top"><div class="ico">✓</div></div><div class="value">{{ stats.ok }}</div><div class="label">zuletzt erfolgreich</div></div>
    <div class="tile" :style="{ '--tint': 'var(--crit)' }"><div class="tile-top"><div class="ico">⚠</div></div><div class="value">{{ stats.bad }}</div><div class="label">mit Problemen</div></div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:150px"></div></div>
  <div v-else-if="!jobs.length" class="empty"><div class="big">⛁</div>Keine Backup-Aufträge</div>

  <div v-else class="grid cards">
    <div v-for="j in jobs" :key="j.id" class="ecard" :style="{ opacity: j.enabled ? 1 : .55 }">
      <div class="head">
        <div class="avatar">{{ j.kind === 'itm' ? '◧' : '⛁' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ j.name }}</div>
          <div class="meta ellipsis">{{ j.host_name || 'IT-Manager' }}<template v-if="j.target_name"> → {{ j.target_name }}</template></div>
        </div>
        <span class="badge" :class="st(j)[0]"><span class="dot" :class="st(j)[0]"></span>{{ st(j)[1] }}</span>
      </div>
      <div class="list" style="margin-top:2px">
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Letzter Lauf</div><span>{{ j.last_run ? ago(j.last_run) : '–' }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Nächster Lauf</div><span>{{ j.next_run ? dt(j.next_run) : (j.cron ? '–' : 'manuell') }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Größe</div><span>{{ j.last_size ? bytes(j.last_size) : '–' }}</span></div>
      </div>
      <div class="row wrap" style="gap:6px">
        <span v-if="j.encrypt" class="badge ok">🔒 verschlüsselt</span>
        <span v-if="!j.enabled" class="badge">deaktiviert</span>
        <button v-if="can('operator') && !j.running" class="btn sm ghost right" :disabled="running[j.id]" @click="runBackup(j)">
          <span v-if="running[j.id]" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Jetzt sichern</span>
        </button>
      </div>
    </div>
  </div>
</template>
