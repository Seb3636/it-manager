<script setup>
// Problems reported by users via the "Hilfe" shortcut on this host – open ones raise an alarm until marked done.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../../src/utils'

const props = defineProps({ hostId: [Number, String] })
const rows = ref([])
const showDone = ref(false)
const open = ref(null)
const note = ref('')
const busy = ref(false)

async function load() { rows.value = await get(`/hosts/${props.hostId}/reports`, { silent: true }).catch(() => []) }
onMounted(load)
const off = on('report', e => { if (String(e.host_id) === String(props.hostId)) load() })
onBeforeUnmount(off)

const shown = computed(() => rows.value.filter(r => showDone.value || r.status === 'open'))
const openCount = computed(() => rows.value.filter(r => r.status === 'open').length)
const PRIO = { high: 'crit', normal: 'warn', low: '' }

async function done(r) {
  busy.value = true
  try {
    await post(`/reports/${r.id}/done`, { note: note.value || null })
    toast(`Meldung #${r.id} erledigt`, 'success')
    note.value = ''; open.value = null
    await load()
  } catch {} finally { busy.value = false }
}
</script>

<template>
  <div v-if="rows.length" class="card" :style="openCount ? { borderColor: 'var(--warn)' } : {}">
    <div class="row" style="align-items:center;gap:10px;margin-bottom:10px">
      <h3 style="margin:0;font-size:16px">Gemeldete Probleme</h3>
      <span v-if="openCount" class="badge warn">{{ openCount }} offen</span>
      <span v-else class="badge ok">alles erledigt</span>
      <span class="grow"></span>
      <label class="row small muted" style="gap:6px;cursor:pointer"><input v-model="showDone" type="checkbox" style="width:auto" /> erledigte anzeigen</label>
    </div>

    <div class="list">
      <template v-for="r in shown" :key="r.id">
        <div class="list-row click rep-row" :style="{ opacity: r.status === 'open' ? 1 : .6 }" @click="open = open === r.id ? null : r.id">
          <span class="dot" :class="PRIO[r.priority]"></span>
          <div class="grow" style="min-width:0">
            <div class="ellipsis"><strong>{{ r.short }}</strong></div>
            <div class="small muted ellipsis">{{ r.reporter_name || r.reporter || 'unbekannt' }} · {{ r.scope_label }}</div>
          </div>
          <div class="rep-meta">
            <span class="badge" :class="PRIO[r.priority]">{{ r.priority_label }}</span>
            <span class="small muted nowrap" :title="dt(r.created)">{{ ago(r.created) }}</span>
            <span v-if="r.status === 'done'" class="badge ok">erledigt</span>
          </div>
        </div>
        <div v-if="open === r.id" class="rep-detail">
          <p style="white-space:pre-wrap;margin:2px 0 10px">{{ r.details || '(keine Details angegeben)' }}</p>
          <p v-if="r.contact" class="small" style="margin:0 0 8px">Rückruf: <strong>{{ r.contact }}</strong></p>
          <p v-if="r.status === 'done'" class="small muted" style="margin:0">Erledigt {{ dt(r.done_at) }} von {{ r.done_by }}<template v-if="r.note"> – {{ r.note }}</template></p>
          <div v-else-if="can('operator')" class="row" style="gap:8px">
            <input v-model="note" placeholder="Notiz zur Lösung (optional)" style="max-width:380px" />
            <button class="btn primary" :disabled="busy" @click.stop="done(r)">Erledigt</button>
          </div>
        </div>
      </template>
      <div v-if="!shown.length" class="muted small" style="padding:8px 2px">Keine offenen Meldungen</div>
    </div>
  </div>
</template>

<style scoped>
.rep-detail { padding: 10px 12px 12px; margin: 2px 0 6px; background: var(--surface-2); border-radius: 11px; }
.nowrap { white-space: nowrap; }
.rep-row { flex-wrap: wrap; }
.rep-meta { display: flex; align-items: center; gap: 8px; margin-left: auto; flex: none; }
@media (max-width: 640px) {
  .rep-meta { width: 100%; margin-left: 26px; margin-top: 4px; }
}
</style>
