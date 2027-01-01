<script setup>
import { onMounted, ref } from 'vue'
import { post } from '../../v2/api'
import { store, toast } from '../../v2/store'
import { applyTheme, disablePush, enablePush, pushSub, pushSupported } from '../ui'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'
import { install } from '../install'
import { call, native } from '../native'

const push = ref(null)
const busy = ref(false)
const app = ref(null)
if (native) call('info').then(i => { app.value = i }).catch(() => {})
onMounted(async () => { push.value = await pushSub().catch(() => null) })
async function togglePush() {
  busy.value = true
  try {
    if (push.value) { await disablePush(); push.value = null } else push.value = await enablePush()
  } catch (e) { toast(`Push konnte nicht geändert werden: ${e.message || e}`, 'error', 8000) } finally { busy.value = false }
}
async function test() { try { await post('/push/test'); toast('Test gesendet', 'success') } catch {} }
async function logout() {
  if (push.value) await disablePush().catch(() => {})     // sonst bekäme ein abgemeldetes Gerät weiter Meldungen
  try { await post('/auth/logout') } catch { return }
  store.user = null
}
const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone
const ios = /iPhone|iPad/.test(navigator.userAgent)
</script>

<template>
  <main class="page">
    <h1>Mehr</h1>
    <section class="section">
      <h2>Dieses Gerät</h2>
      <div class="rows">
        <button v-if="!native && !standalone && install.event" class="row" @click="install.prompt()"><span class="mid"><strong>App installieren</strong><span class="sub">Eigenes Symbol, ohne Browserleiste</span></span><Ico name="next" :size="20" class="go" /></button>
        <div v-else-if="!native && !standalone" class="row"><span class="mid"><strong>App installieren</strong><span class="sub">{{ ios ? 'In Safari auf Teilen tippen, dann „Zum Home-Bildschirm“.' : 'Im Browsermenü „App installieren“ oder „Zum Startbildschirm hinzufügen“ wählen.' }}</span></span></div>
        <button v-if="pushSupported" class="row" role="switch" :aria-checked="!!push" :disabled="busy" @click="togglePush"><span class="mid"><strong>Push-Benachrichtigungen</strong><span class="sub">{{ push ? 'Eingeschaltet' : 'Ausgeschaltet' }}</span></span><i class="switch" :class="{ on: push }"></i></button>
        <div v-else class="row"><span class="mid"><strong>Push-Benachrichtigungen</strong><span class="sub">{{ native ? 'Auf diesem Gerät fehlen die Google Play-Dienste.' : ios && !standalone ? 'Erst verfügbar, wenn die App auf dem Home-Bildschirm liegt.' : 'Braucht eine HTTPS-Adresse und einen aktuellen Browser.' }}</span></span></div>
        <button v-if="push" class="row" @click="test"><span class="mid"><strong>Test senden</strong></span><Ico name="next" :size="20" class="go" /></button>
        <button v-if="app" class="row" @click="call('server')"><span class="mid"><strong>Server wechseln</strong><span class="sub">{{ app.server }}</span></span><Ico name="next" :size="20" class="go" /></button>
      </div>
    </section>
    <section class="section"><h2>Darstellung</h2><Seg :model-value="store.theme" label="Darstellung" :options="[['dark', 'Dunkel'], ['light', 'Hell']]" @update:model-value="applyTheme" /></section>
    <section class="section">
      <h2>Konto</h2>
      <div class="rows">
        <a class="row" href="/" target="_blank" rel="noopener"><span class="mid"><strong>Volle Oberfläche öffnen</strong><span class="sub">Skripte, Zertifikate, Backups, Einstellungen</span></span><Ico name="next" :size="20" class="go" /></a>
        <button class="row" @click="logout"><span class="mid"><strong>Abmelden</strong><span class="sub">Angemeldet als {{ store.user?.username }}</span></span></button>
      </div>
      <p v-if="app" class="sub ver">Android-App {{ app.version }}</p>
    </section>
  </main>
</template>

<style scoped>
.ver { padding-top: 14px; border-top: 1px solid var(--line); }
.switch { position: relative; width: 52px; height: 32px; border-radius: 16px; background: var(--s2); border: 1.5px solid var(--muted); flex: none; }
.switch::after { content: ""; position: absolute; top: 4px; left: 4px; width: 21px; height: 21px; border-radius: 50%; background: var(--muted); }
.switch.on { background: var(--btn); border-color: var(--btn); }
.switch.on::after { left: 24px; background: #fff; }
</style>
