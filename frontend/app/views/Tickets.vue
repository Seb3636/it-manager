<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../../v2/api'
import { can, customerName, on, store, toast } from '../../v2/store'
import { ago } from '../../src/utils'
import { loadTickets } from '../data'
import { layout } from '../layout'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'
import Sheet from '../components/Sheet.vue'
import TicketDetail from '../components/TicketDetail.vue'

const rows = ref(null)
const failed = ref(false)
const tab = ref('open')
const open = ref(null)
const closing = ref(null)
const note = ref('')
const busy = ref(false)
async function load() { try { rows.value = await get('/reports', { silent: true }); failed.value = false } catch { failed.value = !rows.value } }
onMounted(load)
onUnmounted(on('report', load))

const ORDER = { high: 0, normal: 1, low: 2 }
const list = s => (rows.value || []).filter(r => r.status === s)
const shown = computed(() => tab.value === 'open'
  ? list('open').sort((a, b) => (ORDER[a.priority] ?? 1) - (ORDER[b.priority] ?? 1) || b.id - a.id)
  : list('done').sort((a, b) => String(b.done_at).localeCompare(String(a.done_at))).slice(0, 50))
const headline = computed(() => {
  if (!rows.value) return 'Tickets'
  const n = list('open').length
  return n ? `${n} ${n === 1 ? 'offenes Ticket' : 'offene Tickets'}` : 'Keine offenen Tickets'
})
const from = r => [r.reporter_name || r.reporter, r.host || r.source, !store.customer && r.customer_id ? customerName(r.customer_id) : ''].filter(Boolean).join(', ')
// Tablet: das gewählte Ticket steht rechts, ohne Auswahl das oberste
const side = computed(() => layout.split ? shown.value.find(r => r.id === open.value) || shown.value[0] : null)
async function done() {
  const r = closing.value
  busy.value = true
  try {
    const u = await post(`/reports/${r.id}/done`, { note: note.value.trim() || null })
    const i = rows.value.findIndex(x => x.id === r.id)
    if (i >= 0) rows.value[i] = { ...rows.value[i], ...u }
    toast('Ticket erledigt', 'success')
    closing.value = open.value = null
    note.value = ''
    loadTickets()
  } catch {} finally { busy.value = false }
}
</script>

<template>
  <div :class="{ panes: layout.split }">
  <main class="page pane">
    <header class="head"><h1>{{ headline }}</h1><router-link v-if="can('operator')" to="/tickets/new" class="btn main new"><Ico name="plus" :size="22" />Neu</router-link></header>
    <Seg v-model="tab" label="Status" :options="[['open', 'Offen'], ['done', 'Erledigt']]" />
    <p v-if="failed" class="empty">Tickets konnten nicht geladen werden. <button class="btn" @click="load">Erneut laden</button></p>
    <div v-else-if="!rows" class="wait"><span class="spin"></span></div>
    <p v-else-if="!shown.length" class="empty">{{ tab === 'open' ? 'Gerade wartet niemand auf dich.' : 'Noch kein Ticket erledigt.' }}</p>
    <ul v-else class="rows">
      <li v-for="r in shown" :key="r.id" :class="{ panel: !layout.split && open === r.id, chosen: side?.id === r.id }">
        <button class="ticket" :aria-expanded="layout.split ? undefined : open === r.id" :aria-current="side?.id === r.id || undefined" @click="open = open === r.id && !layout.split ? null : r.id">
          <span class="line sub"><b :class="r.priority">{{ r.priority_label }}</b><span>{{ ago(r.created) }}</span></span>
          <strong>{{ r.short }}</strong>
          <span class="sub">{{ from(r) }}</span>
        </button>
        <TicketDetail v-if="!layout.split && open === r.id" :r="r" @done="closing = r" />
      </li>
    </ul>
    <Sheet v-if="closing" :title="closing.short" @close="closing = null">
      <label class="field">Was war die Lösung? (optional)<textarea v-model="note" rows="3" maxlength="2000"></textarea></label>
      <button class="btn big main" :disabled="busy" @click="done">Als erledigt markieren</button>
      <button class="btn big" @click="closing = null">Abbrechen</button>
    </Sheet>
  </main>
  <section v-if="layout.split" class="pane" aria-label="Ticket">
    <div v-if="side" :key="side.id" class="page">
      <div class="title"><span class="line sub"><b :class="side.priority">{{ side.priority_label }}</b><span>{{ ago(side.created) }}</span></span><h1>{{ side.short }}</h1><p class="sub">{{ from(side) }}</p></div>
      <TicketDetail :r="side" @done="closing = side" />
    </div>
  </section>
  </div>
</template>

<style scoped>
.new { min-height: 48px; font-size: 16px; padding: 0 16px 0 12px; border-radius: 12px; }
.ticket { width: 100%; padding: 14px 0; display: flex; flex-direction: column; gap: 3px; overflow-wrap: anywhere; }
.ticket strong { font-size: 17px; font-weight: 600; }
.line { display: flex; justify-content: space-between; }
.line b { font-weight: 600; display: inline-block; } .line b::first-letter { text-transform: uppercase; } .high { color: var(--crit); } .normal { color: var(--warn); }
li.panel { padding: 0 16px 16px; border-top: 0; margin-bottom: 8px; }
li.panel + li { border-top: 0; }
.title { display: flex; flex-direction: column; gap: 10px; }
.title h1 { font-size: 26px; line-height: 1.18; }
</style>
