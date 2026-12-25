<script setup>
import { onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get } from '../v2/api'
import { can, connectWs, disconnectWs, dismiss, loadCustomers, store } from '../v2/store'
import { data, loadAll, loadTickets, reset } from './data'
import { feeds, loadUnread, resetFeeds } from './feeds'
import { answer, ask, closeRun, run, runActive } from './ui'
import Ico from './components/Ico.vue'
import Sheet from './components/Sheet.vue'

const route = useRoute()
const router = useRouter()
const TABS = [['lage', '/', 'Lage'], ['geraete', '/hosts', 'Geräte'], ['tickets', '/tickets', 'Tickets'], ['feeds', '/feeds', 'Feeds'], ['mehr', '/more', 'Mehr']]

function refresh() { if (store.user) { loadAll(); loadTickets(); loadUnread() } }
// Handy aus der Tasche geholt: sofort frische Daten statt des Stands von vor einer Stunde
function onVisible() { if (document.visibilityState === 'visible' && store.user) { connectWs(); refresh() } }
let timer
onMounted(async () => {
  await router.isReady()
  try { store.user = await get('/auth/me', { silent: true }) } catch { store.user = null }
  store.authChecked = true
  document.addEventListener('visibilitychange', onVisible)
  timer = setInterval(() => document.visibilityState === 'visible' && refresh(), 60000)
})
onUnmounted(() => { clearInterval(timer); document.removeEventListener('visibilitychange', onVisible) })

const guard = () => {
  if (store.authChecked && !store.user && !route.meta.public) router.replace({ path: '/login', query: { next: route.fullPath } })
}
watch(() => store.user, (u, old) => {
  if (u && !old) { connectWs(); loadCustomers(); refresh() }
  if (!u && old) { disconnectWs(); reset(); resetFeeds(); closeRun(); guard() }
})
watch(() => [store.authChecked, route.path], guard)
watch(() => store.customer, () => { reset(); refresh() })
const RUN = { running: 'Läuft', queued: 'Wartet', success: 'Fertig', partial: 'Teilweise fertig' }
</script>

<template>
  <div v-if="store.serverDown" class="lost" role="status">Keine Verbindung zum Server. Angezeigt wird der letzte Stand.</div>
  <div v-if="!store.authChecked" class="wait"><span class="spin"></span></div>
  <router-view v-else-if="route.meta.public" />
  <template v-else-if="store.user">
    <router-view :key="`${route.path}#${store.customer ?? 'all'}`" />
    <nav v-if="!route.meta.full" class="tabs" aria-label="Hauptnavigation">
      <template v-for="[k, to, label] in TABS" :key="k">
        <router-link v-if="k !== 'tickets' || can('operator')" :to="to" :class="{ on: route.meta.tab === k }" :aria-current="route.meta.tab === k ? 'page' : undefined">
          <Ico :name="k" /><span>{{ label }}</span>
          <span v-if="k === 'tickets' && data.openTickets" class="count">{{ data.openTickets > 99 ? '99+' : data.openTickets }}</span>
          <span v-if="k === 'feeds' && feeds.unread.hits" class="count calm">{{ feeds.unread.hits > 99 ? '99+' : feeds.unread.hits }}</span>
        </router-link>
      </template>
    </nav>
  </template>

  <Sheet v-if="run.id" :title="run.title" @close="closeRun">
    <p class="sub" role="status">{{ RUN[run.status] || 'Fehlgeschlagen' }}<template v-if="run.phase && runActive()">, {{ run.phase }}</template></p>
    <pre v-if="run.out" class="out">{{ run.out }}</pre>
    <div v-else-if="runActive()" class="wait"><span class="spin"></span></div>
    <p v-if="runActive()" class="sub">Läuft auf dem Server weiter, auch wenn du die App schließt.</p>
    <button class="btn big" @click="closeRun">Schließen</button>
  </Sheet>
  <Sheet v-if="ask.open" :title="ask.title" @close="answer(false)">
    <p v-if="ask.text" class="sub">{{ ask.text }}</p>
    <button class="btn big" :class="ask.danger ? 'danger' : 'main'" @click="answer(true)">{{ ask.action }}</button>
    <button class="btn big" @click="answer(false)">Abbrechen</button>
  </Sheet>
  <div class="toasts" aria-live="polite">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.type" @click="dismiss(t.id)">{{ t.message }}</div>
  </div>
</template>
