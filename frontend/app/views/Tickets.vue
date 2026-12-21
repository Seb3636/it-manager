<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get, post } from '../../v2/api'
import { can, customerName, on, store, toast } from '../../v2/store'
import { ago, dt } from '../../src/utils'
import { loadTickets } from '../data'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'
import Sheet from '../components/Sheet.vue'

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
// Kontakt ist Freitext: nur eindeutige Nummern bzw. Adressen werden antippbar
function contact(r) {
  const c = (r.contact || '').trim()
  if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(c)) return { href: `mailto:${c}`, label: 'E-Mail' }
  if (/^\+?[\d\s/()-]{5,}$/.test(c)) return { href: `tel:${c.replace(/[^\d+]/g, '')}`, label: 'Anrufen' }
  return null
}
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
  <main class="page">
    <header class="head"><h1>{{ headline }}</h1><router-link v-if="can('operator')" to="/tickets/new" class="btn main new"><Ico name="plus" :size="22" />Neu</router-link></header>
    <Seg v-model="tab" label="Status" :options="[['open', 'Offen'], ['done', 'Erledigt']]" />
    <p v-if="failed" class="empty">Tickets konnten nicht geladen werden. <button class="btn" @click="load">Erneut laden</button></p>
    <div v-else-if="!rows" class="wait"><span class="spin"></span></div>
    <p v-else-if="!shown.length" class="empty">{{ tab === 'open' ? 'Gerade wartet niemand auf dich.' : 'Noch kein Ticket erledigt.' }}</p>
    <ul v-else class="rows">
      <li v-for="r in shown" :key="r.id" :class="{ panel: open === r.id }">
        <button class="ticket" :aria-expanded="open === r.id" @click="open = open === r.id ? null : r.id">
          <span class="line sub"><b :class="r.priority">{{ r.priority_label }}</b><span>{{ ago(r.created) }}</span></span>
          <strong>{{ r.short }}</strong>
          <span class="sub">{{ from(r) }}</span>
        </button>
        <div v-if="open === r.id" class="more">
          <p v-if="r.details" class="details">{{ r.details }}</p>
          <div v-if="r.attachments?.length" class="shots"><a v-for="a in r.attachments" :key="a.id" :href="`/api/reports/${r.id}/attachments/${a.id}`" target="_blank" rel="noopener"><img :src="`/api/reports/${r.id}/attachments/${a.id}`" :alt="a.filename || 'Bild zum Ticket'" loading="lazy" /></a></div>
          <p v-if="r.contact" class="sub">Rückruf: {{ r.contact }}</p>
          <p v-if="r.status === 'done'" class="sub">Erledigt {{ dt(r.done_at) }} von {{ r.done_by }}{{ r.note ? `: ${r.note}` : '' }}</p>
          <router-link v-if="r.host_id" :to="`/hosts/${r.host_id}`" class="hostlink">{{ r.host }} ansehen</router-link>
          <div v-if="r.status === 'open'" class="acts">
            <a v-if="contact(r)" class="btn" :href="contact(r).href">{{ contact(r).label }}</a>
            <button v-if="can('operator')" class="btn main" @click="closing = r">Erledigt</button>
          </div>
        </div>
      </li>
    </ul>
    <Sheet v-if="closing" :title="closing.short" @close="closing = null">
      <label class="field">Was war die Lösung? (optional)<textarea v-model="note" rows="3" maxlength="2000"></textarea></label>
      <button class="btn big main" :disabled="busy" @click="done">Als erledigt markieren</button>
      <button class="btn big" @click="closing = null">Abbrechen</button>
    </Sheet>
  </main>
</template>

<style scoped>
.new { min-height: 48px; font-size: 16px; padding: 0 16px 0 12px; border-radius: 12px; }
.ticket { width: 100%; padding: 14px 0; display: flex; flex-direction: column; gap: 3px; overflow-wrap: anywhere; }
.ticket strong { font-size: 17px; font-weight: 600; }
.line { display: flex; justify-content: space-between; }
.line b { font-weight: 600; display: inline-block; } .line b::first-letter { text-transform: uppercase; } .high { color: var(--crit); } .normal { color: var(--warn); }
li.panel { padding: 0 16px 16px; border-top: 0; margin-bottom: 8px; }
li.panel + li { border-top: 0; }
.more { display: flex; flex-direction: column; gap: 10px; }
.details { white-space: pre-wrap; overflow-wrap: anywhere; }
.shots { display: flex; gap: 8px; overflow-x: auto; }
.shots img { height: 120px; max-width: 220px; object-fit: cover; border-radius: 10px; display: block; background: var(--s2); }
.hostlink { color: var(--link); font-weight: 600; min-height: 44px; display: flex; align-items: center; }
.acts { display: flex; gap: 8px; }
.acts .btn { flex: 1; min-height: 48px; font-size: 16px; }
</style>
