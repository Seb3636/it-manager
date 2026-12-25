<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { branding } from '../src/branding'
import {
  can, captureMonitorKey, connectWs, disconnectWs, dismiss, loadCustomers, on, restricted,
  setCustomer, store, toggleTheme,
} from './store'
import { get, post } from './api'
import { loadUpdateStatus, resetUpdate, upd, updRunning } from './update'
import Search from './components/Search.vue'
import Icon from './components/Icon.vue'

const router = useRouter()
const route = useRoute()

const NAV = [
  { to: '/', ico: 'grid', label: 'Übersicht' },
  { to: '/customers', ico: 'building', label: 'Kunden' },
  { to: '/documents', ico: 'file', label: 'Dokumente' },
  { sep: true },
  { to: '/hosts', ico: 'monitor', label: 'Hosts' },
  { to: '/network', ico: 'network', label: 'Netzwerkgeräte' },
  { to: '/docker', ico: 'docker', label: 'Docker', role: 'operator' },
  { to: '/webproxy', ico: 'globe', label: 'Virtueller Browser', role: 'operator', module: 'network' },
  { to: '/certificates', ico: 'certificate', label: 'Zertifikate' },
  { sep: true },
  { to: '/alerts', ico: 'alert', label: 'Alarme' },
  { to: '/tickets', ico: 'ticket', label: 'Tickets', role: 'operator' },
  { to: '/checks', ico: 'checks', label: 'Checks' },
  { to: '/webscan', ico: 'shield', label: 'Web-Sicherheit', role: 'operator' },
  { to: '/breachwatch', ico: 'unlock', label: 'Datenleck-Überwachung', role: 'operator' },
  { to: '/notifications', ico: 'mail', label: 'Benachrichtigungen' },
  { to: '/messages', ico: 'message', label: 'Mitteilungen', role: 'operator' },
  { to: '/rss', ico: 'rss', label: 'RSS-Feeds' },
  { sep: true },
  { to: '/scripts', ico: 'code', label: 'Skripte' },
  { to: '/jobs', ico: 'clock', label: 'Zeitpläne' },
  { to: '/runs', ico: 'play', label: 'Ausführungen' },
  { to: '/backups', ico: 'database', label: 'Backups', role: 'operator' },
  { sep: true },
  { to: '/users', ico: 'users', label: 'Benutzer', role: 'admin' },
  { to: '/settings', ico: 'gear', label: 'Einstellungen', role: 'admin' },
  { to: '/audit', ico: 'clipboard', label: 'Audit-Log', role: 'admin' },
]
const nav = computed(() => {
  const hidden = branding.hidden_modules || []
  const items = NAV.filter(n => n.sep || ((!n.role || can(n.role)) && (!n.module || !hidden.includes(n.module))))
  // drop leading/trailing/duplicate separators left by hidden items
  return items.filter((n, i) => !n.sep || (items[i - 1] && !items[i - 1].sep && items[i + 1] && !items[i + 1].sep))
})
// Monitoring-Display: ?key=… erlaubt die Kiosk-Route ohne Login
const monKey = ref('')
const kiosk = computed(() => !!route.meta.kiosk && !!monKey.value && !store.user)
const title = computed(() => route.meta.title || branding.name)
const initials = computed(() => (store.user?.username || '?').slice(0, 2).toUpperCase())

// Hover-Tooltip für die Seitenleiste: ein einzelnes fixed-Element, das der Hover
// setzt. (Die Rail scrollt mit overflow-x:hidden und würde ein inneres Tooltip klippen.)
const tip = ref({ show: false, text: '', y: 0 })
function showTip(e, text) {
  const r = e.currentTarget.getBoundingClientRect()
  tip.value = { show: true, text, y: r.top + r.height / 2 }
}
function hideTip() { tip.value.show = false }

const openTickets = ref(0)
async function loadTickets() {
  if (!store.user || !can('operator')) { openTickets.value = 0; return }
  try { openTickets.value = (await get('/reports?status=open', { silent: true })).length } catch {}
}
on('report', loadTickets)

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
  if (u) { connectWs(); loadCustomers(); loadTickets(); loadUpdate() }
  else { disconnectWs(); resetUpdate(); openTickets.value = 0; if (store.authChecked && !route.meta.public && !kiosk.value) router.push('/login') }
})
// reloading when the customer filter changes keeps the rail badge in sync with the inbox
watch(() => store.customer, loadTickets)
watch(() => [store.authChecked, route.path], () => {
  if (store.authChecked && !store.user && !route.meta.public && !kiosk.value) router.push('/login')
})

async function logout() { await post('/auth/logout'); store.user = null }
</script>

<template>
  <div v-if="!store.authChecked" class="login-screen"><span class="spin"></span></div>

  <router-view v-else-if="route.meta.public" />

  <!-- bare pages (e.g. undocked terminal popup, Monitoring-Display): ohne App-Chrome,
       authentifiziert per Sitzung ODER (nur Kiosk-Route) per Monitoring-Token -->
  <router-view v-else-if="route.meta.bare && (store.user || kiosk)" />

  <div v-else-if="store.user" class="app-shell">
    <aside class="rail">
      <div class="logo">{{ (branding.short_name || 'IT').slice(0, 2) }}</div>
      <template v-for="(n, i) in nav" :key="i">
        <div v-if="n.sep" class="rail-sep"></div>
        <router-link v-else :to="n.to" class="rail-link"
          :class="{ active: n.to === '/' ? route.path === '/' : route.path.startsWith(n.to) }"
          @mouseenter="showTip($event, n.label)" @mouseleave="hideTip" @click="hideTip">
          <Icon :name="n.ico" />
          <span v-if="n.to === '/tickets' && openTickets" class="rail-badge">{{ openTickets > 99 ? '99+' : openTickets }}</span>
        </router-link>
      </template>
      <div class="grow"></div>
      <button class="rail-link" @click="toggleTheme" @mouseenter="showTip($event, 'Hell / Dunkel')" @mouseleave="hideTip"><Icon name="theme" /></button>
      <a href="/classic" class="rail-link" @mouseenter="showTip($event, 'Klassische Oberfläche')" @mouseleave="hideTip"><Icon name="classic" /></a>
      <router-link to="/profile" class="rail-link" :class="{ active: route.path === '/profile' }"
        @mouseenter="showTip($event, store.user.username + ' · abmelden')" @mouseleave="hideTip" @click="hideTip">
        <span>{{ initials }}</span>
      </router-link>
    </aside>
    <div v-if="tip.show" class="rail-tip" :style="{ top: tip.y + 'px' }">{{ tip.text }}</div>

    <div class="main">
      <header class="topbar">
        <div>
          <h1>{{ title }}</h1>
          <div class="sub">{{ branding.name }}</div>
        </div>
        <div class="spacer"></div>
        <Search />
        <select v-if="store.customers.length > 1 || (store.customers.length && !restricted())"
          :value="store.customer || ''" style="width:auto;min-width:160px" @change="setCustomer(+$event.target.value)">
          <option v-if="!restricted() || store.customers.length > 1" value="">Alle Kunden</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
        <span class="badge" :class="store.wsConnected ? 'ok' : 'warn'" :title="store.wsConnected ? 'Live-Verbindung aktiv' : 'keine Live-Verbindung'">
          <span class="dot" :class="store.wsConnected ? 'ok' : 'warn'"></span> Live
        </span>
        <button class="icon-btn" title="Abmelden" @click="logout">⎋</button>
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
