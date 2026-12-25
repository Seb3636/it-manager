<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { branding, logoFor } from '../src/branding'
import {
  can, captureMonitorKey, connectWs, disconnectWs, dismiss, loadCustomers, on, restricted,
  setCustomer, store, toggleTheme,
} from './store'
import { get, post } from './api'
import { loadUpdateStatus, resetUpdate, upd, updRunning } from './update'
import { locate, visibleAreas } from './nav'
import Search from './components/Search.vue'
import Icon from './components/Icon.vue'

const router = useRouter()
const route = useRoute()

const areas = computed(visibleAreas)
// Eigenes Logo aus „Erscheinungsbild"; ohne Logo Kürzel und Name. Die schmale Leiste zeigt lieber das quadratische Favicon.
const logo = computed(() => logoFor(store.theme))
const here = computed(() => locate(areas.value, route.path))
const tabs = computed(() => (here.value?.exact && here.value.area.tabs.length > 1 ? here.value.area.tabs : []))
// Unterseiten der Einstellungen und Listen-Werkzeuge (Agent-Registrierung, Scan) haben keinen eigenen Reiter, aber einen Weg zurück
const parent = computed(() => {
  const h = here.value
  if (!h || h.exact || /^\/(hosts|network|certificates|runs)\/\d+$/.test(route.path)) return null
  return h.tab
})
// Monitoring-Display: ?key=… erlaubt die Kiosk-Route ohne Login
const monKey = ref('')
const kiosk = computed(() => !!route.meta.kiosk && !!monKey.value && !store.user)
// Detailseiten von Hosts und Geräten behalten ihre volle Breite: dort zeigt die Seitenleiste bei wenig Platz nur Symbole
const detail = computed(() => /^\/(hosts|network)\/\d+$/.test(route.path))
const title = computed(() => (tabs.value.length ? here.value.area.label : route.meta.title || branding.name))
const initials = computed(() => (store.user?.username || '?').slice(0, 2).toUpperCase())

const openTickets = ref(0)
async function loadTickets() {
  if (!store.user || !can('operator')) { openTickets.value = 0; return }
  try { openTickets.value = (await get('/reports?status=open', { silent: true })).length } catch {}
}
on('report', loadTickets)
const openAlerts = ref(0)
async function loadAlerts() {
  if (!store.user) { openAlerts.value = 0; return }
  try { openAlerts.value = (await get('/events?open_only=true', { silent: true })).filter(e => !e.acknowledged).length } catch {}
}
on('alert', loadAlerts)
on('ack', loadAlerts)
const badges = computed(() => ({ tickets: openTickets.value, alerts: openAlerts.value }))
const cap = n => (n > 99 ? '99+' : n)

const updateAvail = computed(() => (upd.st?.available ? upd.st.latest : null))
const showUpdate = computed(() => store.user && can('admin') && !store.serverDown && !route.meta.bare && !route.meta.public)
function loadUpdate() {
  if (store.user && can('admin')) loadUpdateStatus()
  else resetUpdate()
}
const reloadPage = () => location.reload()

async function checkAuth() {
  try { store.user = await get('/auth/me', { silent: true }) } catch { store.user = null }
  store.authChecked = true
}
onMounted(async () => {
  document.documentElement.dataset.theme = store.theme
  await router.isReady()
  if (route.meta.kiosk) monKey.value = captureMonitorKey()
  await checkAuth()
  if (kiosk.value) connectWs()   // Live-Kanal per Token, ohne Sitzung
})

watch(() => store.user, u => {
  if (u) { connectWs(); loadCustomers(); loadTickets(); loadAlerts(); loadUpdate() }
  else { disconnectWs(); resetUpdate(); openTickets.value = 0; openAlerts.value = 0; if (store.authChecked && !route.meta.public && !kiosk.value) router.push('/login') }
})
// reloading when the customer filter changes keeps the rail badge in sync with the inbox
watch(() => store.customer, () => { loadTickets(); loadAlerts() })
watch(() => [store.authChecked, route.path], () => {
  if (store.authChecked && !store.user && !route.meta.public && !kiosk.value) router.push('/login')
})

// auf dem Handy sind Seitenleiste und Reiter waagerecht scrollbar: aktiven Eintrag sichtbar halten
watch(() => [here.value?.tab, store.user], () => nextTick(() => {
  for (const el of document.querySelectorAll('.side-link.active, .tab.active')) el.scrollIntoView({ block: 'nearest', inline: 'center' })
}), { immediate: true })

async function logout() { await post('/auth/logout'); store.user = null }
</script>

<template>
  <div v-if="!store.authChecked" class="login-screen"><span class="spin"></span></div>

  <router-view v-else-if="route.meta.public" />

  <!-- bare pages (e.g. undocked terminal popup, Monitoring-Display): ohne App-Chrome,
       authentifiziert per Sitzung ODER (nur Kiosk-Route) per Monitoring-Token -->
  <router-view v-else-if="route.meta.bare && (store.user || kiosk)" />

  <div v-else-if="store.user" class="app-shell" :class="{ slim: detail }">
    <aside class="side">
      <router-link to="/" class="side-brand" :class="{ 'has-logo': logo }" :title="branding.name">
        <template v-if="logo">
          <img class="logo" :src="logo" :alt="branding.name" :style="{ height: `${branding.logo_height || 28}px` }" />
          <img class="logo-slim" :src="branding.urls?.favicon || logo" :alt="branding.name" />
        </template>
        <span v-else class="mark">{{ (branding.short_name || 'IT').slice(0, 2) }}</span>
        <span v-if="!logo || branding.show_name !== false" class="name ellipsis">{{ branding.name }}</span>
      </router-link>
      <nav class="side-nav" aria-label="Bereiche">
        <router-link v-for="a in areas" :key="a.key" :to="a.tabs[0].to" class="side-link" :class="{ active: here?.area.key === a.key }" :title="detail ? a.label : undefined"
          :aria-current="here?.area.key === a.key ? 'page' : undefined">
          <Icon :name="a.ico" />
          <span class="txt">{{ a.label }}</span>
          <span v-if="badges[a.badge]" class="side-badge">{{ cap(badges[a.badge]) }}</span>
        </router-link>
      </nav>
      <div class="side-foot">
        <router-link to="/profile" class="side-link" :class="{ active: route.path === '/profile' }" title="Profil und Darstellung">
          <span class="who">{{ initials }}</span>
          <span class="txt ellipsis">{{ store.user.username }}</span>
        </router-link>
        <button class="side-link sq" title="Hell oder dunkel" aria-label="Hell oder dunkel" @click="toggleTheme"><Icon name="theme" /></button>
        <button class="side-link sq" title="Abmelden" aria-label="Abmelden" @click="logout"><Icon name="logout" /></button>
      </div>
    </aside>

    <div class="main">
      <header class="topbar">
        <div class="title">
          <router-link v-if="parent" :to="parent.to" class="crumb">‹ {{ parent.label }}</router-link>
          <h1>{{ title }}</h1>
        </div>
        <div class="spacer"></div>
        <span v-if="!store.wsConnected" class="badge warn" title="Werte aktualisieren sich erst wieder, wenn die Verbindung steht">Keine Live-Verbindung</span>
        <Search />
        <select v-if="store.customers.length > 1 || (store.customers.length && !restricted())" aria-label="Kunde"
          :value="store.customer || ''" style="width:auto;min-width:160px" @change="setCustomer(+$event.target.value)">
          <option v-if="!restricted() || store.customers.length > 1" value="">Alle Kunden</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
        <nav v-if="tabs.length" class="tabs" aria-label="Seiten in diesem Bereich">
          <router-link v-for="t in tabs" :key="t.to" :to="t.to" class="tab" :class="{ active: here.tab === t }"
            :aria-current="here.tab === t ? 'page' : undefined">{{ t.label }}</router-link>
        </nav>
      </header>

      <main class="content">
        <!-- remount when the selected customer changes so each page reloads its (now filtered) data -->
        <router-view :key="`${route.fullPath}#${store.customer ?? 'all'}`" />
      </main>
    </div>
  </div>

  <div v-if="store.serverDown" class="server-down"><span class="spin" style="width:16px;height:16px;border-width:2px"></span> Verbindung zum Server … wird wiederhergestellt</div>
  <a v-if="showUpdate && upd.needReload" href="#" class="update-banner" @click.prevent="reloadPage">
    Update abgeschlossen – Seite neu laden
  </a>
  <router-link v-else-if="showUpdate && updRunning" to="/settings/update" class="update-banner">
    <span class="spin" style="width:16px;height:16px;border-width:2px"></span> Update läuft …
  </router-link>
  <router-link v-else-if="showUpdate && updateAvail" to="/settings/update" class="update-banner">
    ⬆ Update verfügbar ({{ updateAvail.short }}) – jetzt installieren
  </router-link>
  <div class="toasts">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.type" @click="dismiss(t.id)">{{ t.message }}</div>
  </div>
</template>
