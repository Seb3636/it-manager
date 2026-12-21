<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { branding } from '../../src/branding'
import { get, post } from '../../v2/api'
import { store } from '../../v2/store'

const route = useRoute()
const router = useRouter()
const cfg = ref(null)
const username = ref('')
const password = ref('')
const code = ref('')
const ticket = ref('')
const err = ref('')
const busy = ref(false)
const ERRORS = { oidc_state: 'Die SSO-Anmeldung ist abgelaufen. Bitte noch einmal versuchen.', oidc_forbidden: 'Dein Konto hat hier keine Berechtigung.', oidc_unknown_user: 'Dieser Benutzer ist nicht bekannt.', disabled: 'Dieser Benutzer ist deaktiviert.' }
const next = () => { const n = String(route.query.next || '/'); return n.startsWith('/') && !n.startsWith('//') && !n.startsWith('/login') ? n : '/' }

onMounted(async () => {
  if (store.user) return router.replace(next())
  if (route.query.error) err.value = ERRORS[route.query.error] || 'Anmeldung fehlgeschlagen.'
  try { cfg.value = await get('/auth/config', { silent: true }) } catch { cfg.value = { local_enabled: true } }
})
async function submit() {
  err.value = ''
  busy.value = true
  try {
    const r = ticket.value
      ? await post('/auth/login/totp', { ticket: ticket.value, code: code.value.trim() }, { silent: true })
      : await post('/auth/login', { username: username.value.trim(), password: password.value }, { silent: true })
    if (r.totp_required) { ticket.value = r.ticket; return }
    store.user = r.user
    router.replace(next())
  } catch (e) { err.value = e.message || 'Anmeldung fehlgeschlagen.' } finally { busy.value = false }
}
</script>

<template>
  <main class="page login">
    <h1>{{ branding.name }}</h1>
    <div v-if="!cfg" class="wait"><span class="spin"></span></div>
    <form v-else @submit.prevent="submit">
      <a v-if="cfg.oidc_enabled && !ticket" class="btn big main" :href="`/api/auth/oidc/login?next=${encodeURIComponent('/app' + next())}`">Anmelden mit {{ cfg.oidc_name }}</a>
      <template v-if="ticket"><label class="field">Code aus der Authenticator-App<input v-model="code" inputmode="numeric" autocomplete="one-time-code" maxlength="7" required autofocus /></label></template>
      <template v-else-if="cfg.local_enabled !== false">
        <label class="field">Benutzername<input v-model="username" autocomplete="username" autocapitalize="off" required /></label>
        <label class="field">Passwort<input v-model="password" type="password" autocomplete="current-password" required /></label>
      </template>
      <p v-if="err" class="err" role="alert">{{ err }}</p>
      <button v-if="ticket || cfg.local_enabled !== false" class="btn big" :class="{ main: ticket || !cfg.oidc_enabled }" :disabled="busy">{{ ticket ? 'Bestätigen' : 'Anmelden' }}</button>
      <a v-if="cfg.reset_enabled && !ticket" class="forgot sub" href="/login">Passwort vergessen</a>
    </form>
  </main>
</template>

<style scoped>
.login { min-height: 100dvh; justify-content: center; max-width: 420px; padding-bottom: 40px; }
form { display: flex; flex-direction: column; gap: 16px; }
.forgot { min-height: 44px; display: grid; place-items: center; }
</style>
