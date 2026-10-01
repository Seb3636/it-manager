<script setup>
import { ref } from 'vue'
import { post } from '../api'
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
  </div>
</template>
