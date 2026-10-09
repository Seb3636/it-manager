<script setup>
// Problems reported by users via the "Hilfe" shortcut on this host – open ones raise an alarm until marked done
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../utils'

const props = defineProps({ hostId: [Number, String] })
const rows = ref([])
const showDone = ref(false)
const open = ref(null)
const note = ref('')
async function load() { rows.value = await get(`/hosts/${props.hostId}/reports`, { silent: true }).catch(() => []) }
onMounted(load)
const off = on('report', e => { if (String(e.host_id) === String(props.hostId)) load() })
onBeforeUnmount(off)
const shown = computed(() => rows.value.filter(r => showDone.value || r.status === 'open'))
const openCount = computed(() => rows.value.filter(r => r.status === 'open').length)
const PRIO = { high: 'crit', normal: 'warn', low: '' }
async function done(r) {
  await post(`/reports/${r.id}/done`, { note: note.value || null })
  toast(`Meldung #${r.id} erledigt`, 'success')
  note.value = ''; open.value = null
  load()
}
</script>

<template>
  <div v-if="rows.length" class="card mb" :style="openCount ? { borderColor: 'var(--warn)' } : {}">
    <div class="row mb"><h2 style="margin:0">Gemeldete Probleme</h2>
      <span v-if="openCount" class="badge warn">{{ openCount }} offen</span><span v-else class="badge ok">alles erledigt</span>
      <div class="spacer"></div>
      <label class="check small"><input v-model="showDone" type="checkbox" /> erledigte anzeigen</label></div>
    <div class="table-wrap"><table>
      <thead><tr><th>Nr.</th><th>Problem</th><th>Gemeldet von</th><th>Betrifft</th><th>Wichtigkeit</th><th>Wann</th><th></th></tr></thead>
      <template v-for="r in shown" :key="r.id">
        <tr class="click" :style="{ opacity: r.status === 'open' ? 1 : .6 }" @click="open = open === r.id ? null : r.id">
          <td class="muted">#{{ r.id }}</td>
          <td><strong>{{ r.short }}</strong></td>
          <td class="small">{{ r.reporter_name || r.reporter }}<div v-if="r.reporter && r.reporter !== r.reporter_name" class="muted mono">{{ r.reporter }}</div></td>
          <td class="small">{{ r.scope_label }}</td>
          <td><span class="badge" :class="PRIO[r.priority]">{{ r.priority_label }}</span></td>
          <td class="small nowrap" :title="dt(r.created)">{{ ago(r.created) }}</td>
          <td class="right"><span v-if="r.status === 'done'" class="badge ok">erledigt</span></td>
        </tr>
        <tr v-if="open === r.id" class="detail"><td></td><td colspan="6">
          <p style="white-space:pre-wrap;margin:4px 0 10px">{{ r.details || '(keine Details angegeben)' }}</p>
          <p v-if="r.contact" class="small">Rückruf: <strong>{{ r.contact }}</strong></p>
          <p v-if="r.status === 'done'" class="small muted">Erledigt {{ dt(r.done_at) }} von {{ r.done_by }}{{ r.note ? ` – ${r.note}` : '' }}</p>
          <div v-else-if="can('operator')" class="row">
            <input v-model="note" placeholder="Notiz zur Lösung (optional)" style="max-width:380px" />
            <button class="primary" @click="done(r)">Erledigt</button>
          </div>
        </td></tr>
      </template>
      <tr v-if="!shown.length"><td colspan="7" class="empty">Keine offenen Meldungen</td></tr>
    </table></div>
  </div>
</template>

<style scoped>
tr.detail td { background: var(--bg); }
</style>
