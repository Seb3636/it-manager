<script setup>
import { computed, ref } from 'vue'
import { post } from '../../v2/api'
import { can, restricted, setCustomer, store } from '../../v2/store'
import { ago } from '../../src/utils'
import { data, lanes } from '../data'
import Ico from '../components/Ico.vue'
import Sev from '../components/Sev.vue'

const RANK = { critical: 0, warning: 1, info: 2 }
const LEVEL = { critical: 'crit', warning: 'warn' }
const sorted = computed(() => [...data.alerts].sort((a, b) => (RANK[a.severity] ?? 3) - (RANK[b.severity] ?? 3) || b.id - a.id))
const todo = computed(() => sorted.value.filter(a => !a.acknowledged))
const seen = computed(() => sorted.value.filter(a => a.acknowledged))
const n = (c, one, many) => c ? `${c} ${c === 1 ? one : many}` : ''
const headline = computed(() => {
  const c = s => todo.value.filter(a => a.severity === s).length
  const p = [n(c('critical'), 'Störung', 'Störungen'), n(c('warning'), 'Warnung', 'Warnungen')].filter(Boolean)
  return p.length ? p : [todo.value.length ? n(todo.value.length, 'Hinweis', 'Hinweise') : 'Alles ruhig']
})
const count = l => `${l.items.filter(i => i.x.status === 'online').length} von ${l.items.length} online`
// Alarme aus Tickets tragen den ganzen Meldetext; hier reicht die erste Zeile, der Rest steht im Ticket
const line1 = m => (m || '').split('\n')[0]
const alarmTo = a => /^\/(hosts|network)\/\d+$/.test(a.target?.link || '') ? a.target.link : null
const busy = ref(null)
async function ack(a) {
  busy.value = a.id
  try { await post(`/events/${a.id}/ack`); a.acknowledged = true } catch {} finally { busy.value = null }
}
const showCustomers = computed(() => store.customers.length > 1 || (store.customers.length && !restricted()))
const customerLabel = computed(() => store.customers.find(c => c.id === store.customer)?.name || 'Alle Kunden')
</script>

<template>
  <main class="page lage">
    <header class="head">
      <label v-if="showCustomers" class="pick">
        <span>{{ customerLabel }}</span><Ico name="down" :size="18" />
        <select aria-label="Kunde" :value="store.customer || ''" @change="setCustomer(+$event.target.value)">
          <option value="">Alle Kunden</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
      </label>
      <span v-else></span>
      <span class="live sub" role="status"><i :class="{ on: store.wsConnected }"></i>{{ store.wsConnected ? 'Live' : 'Verbinde' }}</span>
    </header>

    <div v-if="!data.loaded" class="wait"><span class="spin"></span></div>
    <template v-else>
      <h1><template v-for="(p, i) in headline" :key="i"><span class="part">{{ p }}{{ i < headline.length - 1 ? ',' : '' }}</span>{{ ' ' }}</template></h1>

      <div class="cols">
      <section class="panel lanes" aria-label="Geräte">
        <template v-for="l in lanes" :key="l.key">
          <router-link v-if="l.items.length" :to="{ path: '/hosts', query: { t: l.key } }">
            <span class="lab"><strong>{{ l.label }}</strong><span class="sub num">{{ count(l) }}</span></span>
            <span class="cells" aria-hidden="true">
              <span v-for="i in l.items" :key="i.x.id" :class="i.level">{{ i.level === 'crit' || i.level === 'warn' ? i.x.name : '' }}</span>
            </span>
          </router-link>
        </template>
        <p v-if="!lanes.some(l => l.items.length)" class="sub none">Noch keine Geräte eingerichtet.</p>
      </section>

      <div class="cols-in">
      <section class="section">
        <h2>Zu erledigen</h2>
        <p v-if="!todo.length" class="empty">Keine offenen Alarme.</p>
        <ul v-else class="rows">
          <li v-for="a in todo" :key="a.id" class="row alarm">
            <Sev :level="LEVEL[a.severity] || 'info'" />
            <component :is="alarmTo(a) ? 'router-link' : 'div'" :to="alarmTo(a) || undefined" class="mid">
              <strong>{{ line1(a.message) }}</strong>
              <span class="sub">{{ a.target?.name ? a.target.name + ', ' : '' }}{{ ago(a.started) }}</span>
            </component>
            <button v-if="can('operator')" class="btn" :disabled="busy === a.id" :aria-label="`Bestätigen: ${line1(a.message)}`" @click="ack(a)">Bestätigen</button>
          </li>
        </ul>
      </section>

      <details v-if="seen.length" class="section">
        <summary>{{ seen.length }} bestätigt, noch offen</summary>
        <ul class="rows">
          <li v-for="a in seen" :key="a.id">
            <component :is="alarmTo(a) ? 'router-link' : 'div'" :to="alarmTo(a) || undefined" class="row">
              <Sev :level="LEVEL[a.severity] || 'info'" />
              <span class="mid"><strong>{{ line1(a.message) }}</strong><span class="sub">{{ a.target?.name ? a.target.name + ', ' : '' }}{{ ago(a.started) }}</span></span>
            </component>
          </li>
        </ul>
      </details>
      </div>
      </div>
    </template>
  </main>
</template>

<style scoped>
.pick { position: relative; display: flex; align-items: center; gap: 6px; min-height: 44px; min-width: 0; color: var(--dim); font-weight: 600; }
.pick span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pick select { position: absolute; inset: 0; width: 100%; opacity: 0; font-size: 16px; }
.pick:focus-within { outline: 2px solid var(--link); outline-offset: 2px; border-radius: 8px; }
.live { display: flex; align-items: center; gap: 8px; flex: none; }
.live i { width: 8px; height: 8px; border-radius: 50%; background: var(--warn); }
.live i.on { background: var(--ok); }
.lanes { padding: 4px 16px; }
.lanes a { display: flex; flex-direction: column; gap: 8px; padding: 12px 0; }
.lanes .none { padding: 14px 0; }
.lab { display: flex; justify-content: space-between; font-size: 14px; }
.cells { display: flex; flex-wrap: wrap; gap: 5px; }
.cells span { width: 10px; height: 30px; border-radius: 3px; }
.cells .ok { background: var(--ok-quiet); }
.cells .off { border: 1.5px solid var(--muted); opacity: .6; }
.part { white-space: nowrap; }
.cells .crit, .cells .warn { width: auto; max-width: 100%; padding: 0 10px; border-radius: 6px; font-size: 14px; font-weight: 700; line-height: 30px; color: var(--on); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cells .crit { background: var(--crit); }
.cells .warn { background: var(--warn); }
.alarm { align-items: flex-start; }
.alarm .btn { align-self: center; }
summary { min-height: 44px; display: flex; align-items: center; color: var(--dim); font-weight: 600; cursor: pointer; }
</style>
