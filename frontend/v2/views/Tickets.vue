<script setup>
// Central inbox for problems users reported via the "Hilfe" shortcut on their hosts.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../api'
import { can, customerName, on, store, toast } from '../store'
import { ago, dt } from '../../src/utils'

const rows = ref([])
const loading = ref(true)
const showDone = ref(false)
const open = ref(null)
const note = ref('')
const busy = ref(false)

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
    await post(`/reports/${r.id}/done`, { note: note.value || null })
    toast(`Ticket #${r.id} erledigt`, 'success')
    note.value = ''; open.value = null
    await load()
  } catch {} finally { busy.value = false }
}
</script>

<template>
  <div style="margin-bottom:14px">
    <h2 style="margin:0;font-size:20px">Tickets</h2>
    <div class="muted small" style="margin-top:2px">Probleme, die Benutzer über die „Hilfe"-Verknüpfung auf ihren Rechnern gemeldet haben.</div>
  </div>

  <div class="row" style="align-items:center;gap:10px;margin-bottom:14px">
    <span class="badge" :class="openCount ? 'warn' : 'ok'">{{ openCount }} offen</span>
    <span class="grow"></span>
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
            <router-link class="link" :to="`/hosts/${r.host_id}`" @click.stop>{{ r.host }}</router-link>
            · {{ r.reporter_name || r.reporter || 'unbekannt' }} · {{ r.scope_label }}
          </div>
        </div>
        <div class="rep-meta">
          <span v-if="multiCustomer && r.customer_id" class="badge info nowrap">{{ customerName(r.customer_id) }}</span>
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
