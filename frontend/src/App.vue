<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from './api'
import { applyBranding, branding } from './branding'
import Brand from './components/Brand.vue'
import Modal from './components/Modal.vue'
import RunView from './components/RunView.vue'
import { can, connectWs, disconnectWs, dismiss, store } from './store'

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

onMounted(checkAuth)

watch(() => store.user, u => {
  if (u) connectWs()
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

const NAV = [
  { section: 'Übersicht' },
  { to: '/', label: 'Dashboard', ico: '◧' },
  { section: 'Monitoring', module: 'alerts' },
  { to: '/alerts', label: 'Alarme', ico: '⚠', module: 'alerts' },
  { to: '/notifications', label: 'E-Mail-Benachrichtigungen', ico: '✉', module: 'alerts' },
  { section: 'Systeme', module: 'hosts' },
  { to: '/hosts', label: 'Hosts', ico: '▤', module: 'hosts' },
  { to: '/credentials', label: 'SSH-Zugänge', ico: '⚿', role: 'operator', module: 'hosts' },
  { section: 'Netzwerk', module: 'network' },
  { to: '/network', label: 'Netzwerkgeräte', ico: '⇄', module: 'network' },
  { to: '/network-credentials', label: 'SNMP-Zugänge', ico: '⚿', role: 'operator', module: 'network' },
  { section: 'Zertifikate', module: 'certificates' },
  { to: '/certificates', label: 'Zertifikate', ico: '⛨', module: 'certificates' },
  { to: '/dns', label: 'DNS-Provider', ico: '◎', module: 'certificates' },
  { to: '/targets', label: 'Verteilziele', ico: '⇶', module: 'certificates' },
  { section: 'Automatisierung', module: 'automation' },
  { to: '/scripts', label: 'Skripte', ico: '❯_', module: 'automation' },
  { to: '/jobs', label: 'Zeitpläne', ico: '◷', module: 'automation' },
  { to: '/runs', label: 'Ausführungen', ico: '☰', module: 'automation' },
  { section: 'Verwaltung', role: 'admin' },
  { to: '/users', label: 'Benutzer', ico: '☺', role: 'admin' },
  { to: '/settings', label: 'Einstellungen', ico: '⚙', role: 'admin' },
  { to: '/branding', label: 'Erscheinungsbild', ico: '◐', role: 'admin' },
  { to: '/api-tokens', label: 'API & Widgets', ico: '⌘', role: 'admin' },
  { to: '/audit', label: 'Audit-Log', ico: '✎', role: 'admin', module: 'audit' },
]
const nav = computed(() => NAV.filter(n => !n.module || !(branding.hidden_modules || []).includes(n.module)))
</script>

<template>
  <div v-if="!store.authChecked" class="login-wrap"><span class="spin"></span></div>
  <router-view v-else-if="route.meta.public" />
  <div v-else-if="store.user" class="layout">
    <aside class="sidebar" :class="{ open: menuOpen }">
      <router-link to="/" style="color:inherit;text-decoration:none"><Brand :theme="theme" /></router-link>
      <nav class="nav">
        <template v-for="(n, i) in nav" :key="i">
          <template v-if="!n.role || can(n.role)">
            <div v-if="n.section" class="section">{{ n.section }}</div>
            <router-link v-else :to="n.to" :exact-active-class="n.to === '/' ? 'router-link-active' : ''"
              :class="{ 'router-link-active': n.to !== '/' && (route.path === n.to || route.path.startsWith(n.to + '/')) }">
              <span class="ico">{{ n.ico }}</span>{{ n.label }}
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
      <router-view :key="route.fullPath" />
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
  <div class="toasts">
    <div v-for="t in store.toasts" :key="t.id" class="toast" :class="t.type" @click="t.action?.(); dismiss(t.id)">{{ t.message }}</div>
  </div>
</template>
