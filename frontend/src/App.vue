<script setup>
import { loadCatalog } from './utils'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from './api'
import { applyBranding, branding } from './branding'
import Brand from './components/Brand.vue'
import Modal from './components/Modal.vue'
import RunView from './components/RunView.vue'
import { PAGE_PATHS, can, connectWs, disconnectWs, dismiss, homePath, loadCustomers, pageAreas, pageLimited, restricted, setCustomer, store } from './store'

const router = useRouter()
const route = useRoute()
const menuOpen = ref(false)
function savedTheme() { try { return localStorage.getItem('itm-theme') } catch { return null } }
function resolveTheme() {
  const pref = savedTheme() || branding.default_theme || 'dark'
  if (pref !== 'auto') return pref
  return matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
}
const theme = ref(resolveTheme())
store.theme = theme.value

function applyTheme() {
  document.documentElement.dataset.theme = theme.value
  store.theme = theme.value
  applyBranding()
}
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  try { localStorage.setItem('itm-theme', theme.value) } catch {}
  applyTheme()
}
applyTheme()

async function checkAuth() {
  try { store.user = await get('/auth/me', { silent: true }) } catch { store.user = null }
  store.authChecked = true
}

// wait for the initial route, otherwise public pages (e.g. password reset) are redirected to /login
onMounted(async () => { await router.isReady(); checkAuth() })

watch(() => store.user, u => {
  if (u) { connectWs(); loadCatalog(); loadCustomers() }
  else { disconnectWs(); if (store.authChecked && !route.meta.public) router.push('/login') }
})
watch(() => [store.authChecked, route.path], () => {
  if (store.authChecked && !store.user && !route.meta.public) router.push('/login')
  menuOpen.value = false
})

async function logout() {
  await post('/auth/logout')
  store.user = null
}

// monochrome line icons for symbols without a plain text glyph (emoji would render in colour)
const SVG = { bell: 'M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 0 1-3.46 0' }

// grouped by task: what runs (infrastructure), how it is watched, what is automated, how the tool itself is set up
const NAV = [
  { section: 'Übersicht' },
  { to: '/', label: 'Dashboard', ico: '◧' },
  { to: '/customers', label: 'Kunden', ico: '◫' },
  { to: '/documents', label: 'Dokumente', ico: '▦' },
  { section: 'Infrastruktur' },
  { to: '/hosts', label: 'Hosts', ico: '▤', module: 'hosts' },
  { to: '/network', label: 'Netzwerkgeräte', ico: '⇄', module: 'network' },
  { to: '/webproxy', label: 'Virtueller Browser', ico: '◱', role: 'operator', module: 'network' },
  { to: '/certificates', label: 'Zertifikate', ico: '⛨', module: 'certificates' },
  { to: '/discovery', label: 'Netzwerk-Scan', ico: '⌕', role: 'admin' },
  { section: 'Überwachung' },
  { to: '/alerts', label: 'Alarme', ico: '⚠', module: 'alerts' },
  { to: '/checks', label: 'Checks', ico: '✓', module: 'alerts' },
  { to: '/webscan', label: 'Web-Sicherheit', ico: '🛡', role: 'operator', module: 'alerts', area: 'webscan' },
  { to: '/breachwatch', label: 'Datenleck-Überwachung', ico: '🔓', role: 'operator', module: 'alerts', area: 'breachwatch' },
  { to: '/notifications', label: 'Benachrichtigungen', svg: 'bell', module: 'alerts' },
  { to: '/messages', label: 'Mitteilungen', ico: '✉', role: 'operator' },
  { section: 'Automatisierung' },
  { to: '/scripts', label: 'Skripte', ico: '❯_', module: 'automation' },
  { to: '/jobs', label: 'Zeitpläne', ico: '◷', module: 'automation' },
  { to: '/runs', label: 'Ausführungen', ico: '☰', module: 'automation' },
  { to: '/backups', label: 'Backups', ico: '⛁', role: 'operator', module: 'backup' },
  { section: 'System' },
  { to: '/integrations', label: 'Integrationen', ico: '⚙', role: 'operator' },
  { to: '/users', label: 'Benutzer', ico: '☺', role: 'admin' },
  { to: '/settings', label: 'Einstellungen', ico: '☷', role: 'admin' },
  { to: '/audit', label: 'Audit-Log', ico: '✎', role: 'admin', module: 'audit' },
  { to: '/docs', label: 'Dokumentation', ico: '?' },
]
// hidden modules and missing roles remove items; a section without visible items disappears too
// users limited to customers only get the customer-specific pages
const SCOPED = ['/', '/customers', '/documents', '/hosts', '/network', '/webproxy', '/certificates', '/alerts', '/docs']
const nav = computed(() => {
  const limited = pageLimited()
  const items = NAV.filter(n => n.section || ((!n.module || !(branding.hidden_modules || []).includes(n.module)) && (!n.role || can(n.role))
    && (limited ? (n.area && pageAreas().includes(n.area)) : (!restricted() || SCOPED.includes(n.to)))))
  return items.filter((n, i) => !n.section || (items[i + 1] && !items[i + 1].section))
})

// confine page-limited users (e.g. web-security-only accounts) to their area, wherever they navigate
const ALLOWED_PREFIXES = () => [...pageAreas().map(a => PAGE_PATHS[a]).filter(Boolean), '/profile']
watch(() => [store.user, route.path], () => {
  if (pageLimited() && !route.meta.public && !ALLOWED_PREFIXES().some(p => route.path === p || route.path.startsWith(p + '/'))) {
    router.replace(homePath())
  }
})
</script>

<template>
  <div v-if="!store.authChecked" class="login-wrap"><span class="spin"></span></div>
  <router-view v-else-if="route.meta.public" />
  <div v-else-if="store.user" class="layout">
    <aside class="sidebar" :class="{ open: menuOpen }">
      <router-link to="/" style="color:inherit;text-decoration:none"><Brand :theme="theme" /></router-link>
      <div v-if="store.customers.length > 1 || store.customers.length && !restricted()" class="customer-pick">
        <select :value="store.customer || ''" title="Kunde – alle Listen zeigen nur diesen Kunden" @change="setCustomer(+$event.target.value)">
          <option v-if="!restricted() || store.customers.length > 1" value="">Alle Kunden</option>
          <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
        </select>
      </div>
      <nav class="nav">
        <template v-for="(n, i) in nav" :key="i">
          <template v-if="!n.role || can(n.role)">
            <div v-if="n.section" class="section">{{ n.section }}</div>
            <router-link v-else :to="n.to" :exact-active-class="n.to === '/' ? 'router-link-active' : ''"
              :class="{ 'router-link-active': n.to !== '/' && (route.path === n.to || route.path.startsWith(n.to + '/')) }">
              <span class="ico"><svg v-if="n.svg" viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2"
                stroke-linecap="round" stroke-linejoin="round" style="vertical-align:-2px"><path :d="SVG[n.svg]" /></svg><template v-else>{{ n.ico }}</template></span>{{ n.label }}
            </router-link>
          </template>
        </template>
      </nav>
      <div class="foot col">
        <div v-if="branding.footer || branding.support_url" class="small muted col" style="gap:2px">
          <span v-if="branding.footer">{{ branding.footer }}</span>
          <a v-if="branding.support_url" :href="branding.support_url" target="_blank" rel="noopener">{{ branding.support_label || 'Support' }}</a>
        </div>
        <div class="row between">
          <router-link to="/profile">{{ store.user.username }}</router-link>
          <span class="badge small">{{ store.user.role }}</span>
        </div>
        <div class="row between">
          <span class="small muted row" :title="store.wsConnected ? 'Live-Verbindung aktiv' : 'Keine Live-Verbindung'">
            <span class="dot" :class="store.wsConnected ? 'ok' : 'crit'"></span> Live
          </span>
          <span class="row">
            <button class="ghost sm" title="Hell/Dunkel" @click="toggleTheme">◐</button>
            <button class="sm" @click="logout">Abmelden</button>
          </span>
        </div>
      </div>
    </aside>
    <main class="main">
      <button class="menu-btn mb" @click="menuOpen = !menuOpen">☰ Menü</button>
      <!-- remount after a server restart so the page reloads its data -->
      <router-view :key="`${route.fullPath}#${store.reconnectTick}#${store.customer}`" />
    </main>
  </div>
  <Modal v-if="store.runOverlay" :title="`Ausführung #${store.runOverlay}`" size="wide" @close="store.runOverlay = null">
    <RunView :key="store.runOverlay" :run-id="store.runOverlay" />
    <template #foot>
      <span class="hint" style="margin-right:auto">Läuft im Hintergrund weiter, auch wenn das Fenster geschlossen wird.</span>
      <button @click="router.push(`/runs/${store.runOverlay}`); store.runOverlay = null">Als Seite öffnen</button>
      <button class="primary" @click="store.runOverlay = null">Schließen</button>
    </template>
  </Modal>
  <div v-if="store.serverDown" class="server-down"><span class="spin"></span> Verbindung zum Server unterbrochen (Neustart/Update?) – wird automatisch wiederhergestellt …</div>
  <div class="toasts">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.type" @click="t.action?.(); dismiss(t.id)">{{ t.message }}</div>
  </div>
</template>

<style scoped>
.customer-pick { padding: 0 12px 10px; }
.customer-pick select { width: 100%; font-weight: 600; }
</style>
