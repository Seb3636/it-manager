<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post } from '../api'
import { store, toast } from '../store'

const pw = ref({ current: '', new: '', repeat: '' })
const setup = ref(null)
const code = ref('')

async function changePw() {
  if (pw.value.new !== pw.value.repeat) return toast('Passwörter stimmen nicht überein', 'error')
  await post('/auth/password', pw.value)
  pw.value = { current: '', new: '', repeat: '' }
  store.user.has_password = true
  toast('Passwort geändert – alle anderen Sitzungen wurden abgemeldet', 'success')
}
async function startTotp() { setup.value = await post('/auth/totp/setup'); code.value = '' }
async function enableTotp() {
  await post('/auth/totp/enable', { code: code.value })
  store.user.totp_enabled = true
  setup.value = null
  toast('2FA aktiviert', 'success')
}
async function disableTotp() {
  const c = prompt('Aktuellen 2FA-Code eingeben:')
  if (!c) return
  await post('/auth/totp/disable', { code: c })
  store.user.totp_enabled = false
  toast('2FA deaktiviert')
}

// browser push (Web Push via service worker)
const pushSupported = 'serviceWorker' in navigator && 'PushManager' in window && window.isSecureContext
const pushHere = ref(null) // subscription of this browser
const pushSubs = ref([])
const pushBusy = ref(false)
const pushPerm = ref(typeof Notification !== 'undefined' ? Notification.permission : 'default')
function b64ToBytes(s) {
  const raw = atob((s + '='.repeat((4 - s.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/'))
  return Uint8Array.from(raw, c => c.charCodeAt(0))
}
async function loadPush() {
  pushSubs.value = await get('/push/subscriptions', { silent: true }).catch(() => [])
  if (!pushSupported) return
  const reg = await navigator.serviceWorker.getRegistration('/')
  pushHere.value = reg ? await reg.pushManager.getSubscription() : null
}
onMounted(loadPush)
async function enablePush() {
  pushBusy.value = true
  try {
    pushPerm.value = await Notification.requestPermission()
    if (pushPerm.value !== 'granted') return toast('Benachrichtigungen wurden im Browser blockiert', 'error')
    const reg = await navigator.serviceWorker.register('/sw.js', { scope: '/' })
    await navigator.serviceWorker.ready
    const { key } = await get('/push/key')
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) })
    await post('/push/subscribe', sub.toJSON())
    toast('Push in diesem Browser aktiviert', 'success')
    await loadPush()
  } catch (e) { toast(`Push konnte nicht aktiviert werden: ${e.message || e}`, 'error', 8000) } finally { pushBusy.value = false }
}
async function disablePush() {
  if (!pushHere.value) return
  await post('/push/unsubscribe', { endpoint: pushHere.value.endpoint })
  await pushHere.value.unsubscribe()
  await loadPush()
}
async function removeSub(s) { await del(`/push/subscriptions/${s.id}`); loadPush() }
async function testPush() { await post('/push/test'); toast('Test gesendet', 'success') }
const device = ua => !ua ? 'Unbekannt' : `${/Firefox/.test(ua) ? 'Firefox' : /Edg\//.test(ua) ? 'Edge' : /Chrome/.test(ua) ? 'Chrome' : /Safari/.test(ua) ? 'Safari' : 'Browser'} · ${/Android/.test(ua) ? 'Android' : /iPhone|iPad/.test(ua) ? 'iOS' : /Windows/.test(ua) ? 'Windows' : /Mac/.test(ua) ? 'macOS' : /Linux/.test(ua) ? 'Linux' : ''}`
</script>

<template>
  <div class="page-head"><h1>Profil: {{ store.user.username }}</h1><span class="badge">{{ store.user.role }}</span></div>
  <div class="grid g2">
    <div class="card">
      <h2>Passwort ändern</h2>
      <form class="form" @submit.prevent="changePw">
        <label v-if="store.user.has_password" class="field"><span>Aktuelles Passwort</span><input v-model="pw.current" type="password" autocomplete="current-password" /></label>
        <label class="field"><span>Neues Passwort (min. 10 Zeichen)</span><input v-model="pw.new" type="password" autocomplete="new-password" /></label>
        <label class="field"><span>Wiederholen</span><input v-model="pw.repeat" type="password" autocomplete="new-password" /></label>
        <div><button class="primary">Ändern</button></div>
      </form>
    </div>
    <div class="card">
      <h2>Zwei-Faktor-Authentifizierung</h2>
      <template v-if="store.user.totp_enabled">
        <p><span class="badge ok">aktiv</span></p>
        <button class="danger" @click="disableTotp">2FA deaktivieren</button>
      </template>
      <template v-else-if="setup">
        <p class="small">QR-Code mit einer Authenticator-App (z.B. Aegis, 2FAS, Google/Microsoft Authenticator) scannen:</p>
        <div style="background:white;display:inline-block;padding:8px;border-radius:6px" v-html="setup.qr_svg"></div>
        <p class="small mono">{{ setup.secret }}</p>
        <div class="row"><input v-model="code" placeholder="6-stelliger Code" style="max-width:160px" inputmode="numeric" />
          <button class="primary" @click="enableTotp">Aktivieren</button></div>
      </template>
      <template v-else>
        <p class="muted">Schützt den lokalen Login mit einem zusätzlichen Einmal-Code.</p>
        <button class="primary" @click="startTotp">2FA einrichten</button>
      </template>
    </div>
    <div class="card">
      <h2>Push-Benachrichtigungen</h2>
      <p class="muted small">Alarme direkt als Benachrichtigung in diesem Browser bzw. auf dem Handy (als Web-App zum Startbildschirm hinzugefügt).
        Welche Meldungen kommen, bestimmen die <router-link to="/notifications">Benachrichtigungsregeln</router-link> mit einem Kanal vom Typ „Browser-Push“.</p>
      <p v-if="!pushSupported" class="badge warn" style="white-space:normal">Dieser Browser unterstützt hier kein Push – nötig sind HTTPS und ein aktueller Browser
        (iPhone/iPad: erst „Zum Home-Bildschirm“ hinzufügen und von dort öffnen).</p>
      <div v-else class="row">
        <template v-if="pushHere"><span class="badge ok">in diesem Browser aktiv</span>
          <button @click="testPush">Test senden</button><button class="danger" @click="disablePush">Deaktivieren</button></template>
        <button v-else class="primary" :disabled="pushBusy" @click="enablePush"><span v-if="pushBusy" class="spin"></span>In diesem Browser aktivieren</button>
        <span v-if="pushPerm === 'denied'" class="hint" style="color:var(--crit)">Im Browser blockiert – in den Website-Einstellungen erlauben.</span>
      </div>
      <table v-if="pushSubs.length" class="mt">
        <tr v-for="s in pushSubs" :key="s.id"><td class="small">{{ device(s.agent) }}<span v-if="pushHere?.endpoint === s.endpoint" class="tag">dieser</span></td>
          <td class="small muted">{{ s.last_ok ? 'zuletzt zugestellt ' + new Date(s.last_ok).toLocaleString('de-DE') : 'noch nichts zugestellt' }}</td>
          <td class="right"><button class="sm danger" @click="removeSub(s)">✕</button></td></tr>
      </table>
    </div>
  </div>
</template>
