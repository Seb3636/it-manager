<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from '../api'
import { branding } from '../branding'
import Brand from '../components/Brand.vue'
import { store } from '../store'

const router = useRouter()
const route = useRoute()
const cfg = ref({ local_enabled: true })
const form = ref({ username: route.query.user || '', password: '' })
const mode = ref('login') // login | forgot | sent
const forgotLogin = ref('')
const ticket = ref(null)
const code = ref('')
const error = ref('')
const busy = ref(false)
const info = ref('')
const ERRORS = { oidc_state: 'SSO-Anmeldung abgelaufen, bitte erneut versuchen', oidc_forbidden: 'Keine Berechtigung (Gruppe fehlt)',
  oidc_unknown_user: 'Benutzer nicht bekannt', disabled: 'Benutzer deaktiviert' }

onMounted(async () => {
  cfg.value = await get('/auth/config')
  if (route.query.error) error.value = ERRORS[route.query.error] || route.query.error
  if (route.query.reset) info.value = 'Passwort gespeichert – du kannst dich jetzt anmelden.'
  if (store.user) router.push('/')
})

async function submit() {
  busy.value = true
  error.value = ''
  try {
    const r = ticket.value
      ? await post('/auth/login/totp', { ticket: ticket.value, code: code.value }, { silent: true })
      : await post('/auth/login', form.value, { silent: true })
    if (r.totp_required) { ticket.value = r.ticket; return }
    store.user = r.user
    router.push('/')
  } catch (e) {
    error.value = e.message
  } finally { busy.value = false }
}

function startForgot() { mode.value = 'forgot'; forgotLogin.value = form.value.username; error.value = ''; info.value = '' }
async function sendForgot() {
  busy.value = true
  error.value = ''
  try { await post('/auth/forgot', { login: forgotLogin.value }, { silent: true }); mode.value = 'sent' }
  catch (e) { error.value = e.message }
  finally { busy.value = false }
}
</script>

<template>
  <div class="login-wrap" :style="{
    backgroundColor: branding.login_bg_color || undefined,
    backgroundImage: branding.urls?.login_bg ? `url(${branding.urls.login_bg})` : undefined }">
    <div class="card login">
      <Brand :theme="store.theme" large style="padding:0 0 12px" />
      <h2 v-if="branding.login_title" style="margin:4px 0 2px">{{ branding.login_title }}</h2>
      <p v-if="branding.login_subtitle" class="muted small" style="margin:0 0 14px;white-space:pre-line">{{ branding.login_subtitle }}</p>
      <form v-if="mode === 'forgot'" class="form" @submit.prevent="sendForgot">
        <p class="muted small" style="margin:0">Gib deinen Benutzernamen oder deine E-Mail-Adresse ein. Ist eine Adresse hinterlegt, bekommst du einen Link zum Zurücksetzen.</p>
        <label class="field"><span>Benutzername oder E-Mail</span><input v-model="forgotLogin" autofocus autocomplete="username" required /></label>
        <div v-if="error" class="badge crit" style="white-space:normal">{{ error }}</div>
        <button class="primary" :disabled="busy || !forgotLogin.trim()" style="justify-content:center"><span v-if="busy" class="spin"></span>Link anfordern</button>
        <a href="#" class="small" style="text-align:center" @click.prevent="mode = 'login'">← zurück zur Anmeldung</a>
      </form>
      <div v-else-if="mode === 'sent'" class="form">
        <div class="badge ok" style="white-space:normal;padding:10px 12px;line-height:1.45">Wenn ein passender lokaler Benutzer mit E-Mail-Adresse existiert, ist ein Link unterwegs.
          Er ist 30 Minuten gültig. Schau auch im Spam-Ordner nach.</div>
        <a href="#" class="small" style="text-align:center" @click.prevent="mode = 'login'">← zurück zur Anmeldung</a>
      </div>
      <form v-else class="form" @submit.prevent="submit">
        <template v-if="!ticket">
          <label class="field"><span>Benutzername</span><input v-model="form.username" autofocus autocomplete="username" /></label>
          <label class="field"><span>Passwort</span><input v-model="form.password" type="password" autocomplete="current-password" /></label>
        </template>
        <label v-else class="field"><span>2FA-Code aus der Authenticator-App</span>
          <input v-model="code" inputmode="numeric" autocomplete="one-time-code" autofocus maxlength="7" />
        </label>
        <div v-if="info" class="badge ok" style="white-space:normal">{{ info }}</div>
        <div v-if="error" class="badge crit" style="white-space:normal">{{ error }}</div>
        <button class="primary" :disabled="busy" style="justify-content:center">
          <span v-if="busy" class="spin"></span>{{ ticket ? 'Bestätigen' : 'Anmelden' }}
        </button>
        <a v-if="cfg.oidc_enabled" class="btn" style="justify-content:center" href="/api/auth/oidc/login?next=/classic">
          Anmelden mit {{ cfg.oidc_name }}
        </a>
        <a v-if="!ticket && cfg.reset_enabled && cfg.local_enabled" href="#" class="small" style="text-align:center" @click.prevent="startForgot">Passwort vergessen?</a>
      </form>
    </div>
    <div v-if="branding.footer || branding.support_url" class="login-foot">
      {{ branding.footer }}<template v-if="branding.footer && branding.support_url"> · </template>
      <a v-if="branding.support_url" :href="branding.support_url" target="_blank" rel="noopener">{{ branding.support_label || 'Support' }}</a>
    </div>
  </div>
</template>
