<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { branding } from '../../src/branding'
import { get, post } from '../api'
import { store } from '../store'

const router = useRouter()
const route = useRoute()
const cfg = ref({ local_enabled: true })
const username = ref(route.query.user ? String(route.query.user) : '')
const password = ref('')
const code = ref('')
const ticket = ref('')
const err = ref('')
const info = ref('')
const busy = ref(false)
const mode = ref('login')          // login | forgot | sent
const forgotLogin = ref('')
const showLocal = ref(true)

const ERRORS = {
  oidc_state: 'SSO-Anmeldung abgelaufen, bitte erneut versuchen',
  oidc_forbidden: 'Keine Berechtigung (Gruppe fehlt)',
  oidc_unknown_user: 'Benutzer nicht bekannt',
  disabled: 'Benutzer deaktiviert',
}

onMounted(async () => {
  if (store.user) { router.replace('/'); return }
  try { cfg.value = await get('/auth/config', { silent: true }) } catch {}
  showLocal.value = cfg.value.local_enabled !== false
  if (route.query.error) err.value = ERRORS[route.query.error] || String(route.query.error)
  if (route.query.reset) info.value = 'Passwort gespeichert – du kannst dich jetzt anmelden.'
})

async function submit() {
  err.value = ''
  busy.value = true
  try {
    const r = ticket.value
      ? await post('/auth/login/totp', { ticket: ticket.value, code: code.value }, { silent: true })
      : await post('/auth/login', { username: username.value, password: password.value }, { silent: true })
    if (r.totp_required) { ticket.value = r.ticket; busy.value = false; return }
    done(r.user)
  } catch (e) {
    err.value = e.message || 'Anmeldung fehlgeschlagen'
    busy.value = false
  }
}
function done(user) {
  store.user = user
  store.authChecked = true
  router.replace('/')
}

function startForgot() { mode.value = 'forgot'; forgotLogin.value = username.value; err.value = ''; info.value = '' }
async function sendForgot() {
  err.value = ''
  busy.value = true
  try { await post('/auth/forgot', { login: forgotLogin.value }, { silent: true }); mode.value = 'sent' }
  catch (e) { err.value = e.message } finally { busy.value = false }
}
</script>

<template>
  <div class="login-screen">
    <div class="login-box">
      <div class="brand">
        <div class="mark">{{ (branding.short_name || 'IT').slice(0, 2) }}</div>
        <h1>{{ branding.name }}</h1>
        <p>{{ branding.login_subtitle || 'Moderne Oberfläche · bitte anmelden' }}</p>
      </div>
      <div class="card">
        <!-- forgot password -->
        <form v-if="mode === 'forgot'" @submit.prevent="sendForgot">
          <p class="muted small" style="margin:0 0 12px">Benutzername oder E-Mail eingeben. Ist eine Adresse hinterlegt, kommt ein Link zum Zurücksetzen.</p>
          <label class="field"><span>Benutzername oder E-Mail</span><input v-model="forgotLogin" autofocus autocomplete="username" required /></label>
          <p v-if="err" class="err">{{ err }}</p>
          <button class="btn primary" type="submit" :disabled="busy || !forgotLogin.trim()" style="width:100%;height:44px">
            <span v-if="busy" class="spin" style="width:18px;height:18px;border-width:2px"></span><span v-else>Link anfordern</span>
          </button>
          <a href="#" class="small" style="display:block;text-align:center;margin-top:12px" @click.prevent="mode = 'login'">← zurück zur Anmeldung</a>
        </form>

        <!-- link sent -->
        <div v-else-if="mode === 'sent'">
          <p class="note-ok">Wenn ein passender lokaler Benutzer mit E-Mail-Adresse existiert, ist ein Link unterwegs. Er ist 30 Minuten gültig – schau auch im Spam-Ordner nach.</p>
          <a href="#" class="small" style="display:block;text-align:center;margin-top:12px" @click.prevent="mode = 'login'">← zurück zur Anmeldung</a>
        </div>

        <!-- login -->
        <form v-else @submit.prevent="submit">
          <a v-if="cfg.oidc_enabled && !ticket" class="btn primary oidc" href="/api/auth/oidc/login?next=/" style="width:100%;height:44px">
            Anmelden mit {{ cfg.oidc_name }}
          </a>
          <div v-if="cfg.oidc_enabled && !ticket && !showLocal" style="text-align:center;margin:14px 0 2px">
            <a href="#" class="small" @click.prevent="showLocal = true">lokale Anmeldung →</a>
          </div>
          <div v-if="cfg.oidc_enabled && !ticket && showLocal" class="or-sep"><span>oder lokal</span></div>

          <template v-if="showLocal || ticket">
            <template v-if="!ticket">
              <label class="field"><span>Benutzername</span><input v-model="username" autofocus autocomplete="username" required /></label>
              <label class="field"><span>Passwort</span><input v-model="password" type="password" autocomplete="current-password" required /></label>
            </template>
            <label v-else class="field"><span>Bestätigungscode (2FA)</span>
              <input v-model="code" inputmode="numeric" autocomplete="one-time-code" autofocus maxlength="7" placeholder="6-stelliger Code" required /></label>
          </template>

          <p v-if="info" class="note-ok">{{ info }}</p>
          <p v-if="err" class="err">{{ err }}</p>

          <button v-if="showLocal || ticket" class="btn primary" type="submit" :disabled="busy" style="width:100%;height:44px;margin-top:4px">
            <span v-if="busy" class="spin" style="width:18px;height:18px;border-width:2px"></span>
            <span v-else>{{ ticket ? 'Bestätigen' : 'Anmelden' }}</span>
          </button>
          <a v-if="!ticket && (showLocal || !cfg.oidc_enabled) && cfg.reset_enabled && cfg.local_enabled" href="#" class="small" style="display:block;text-align:center;margin-top:12px" @click.prevent="startForgot">Passwort vergessen?</a>
        </form>
      </div>
      <div v-if="branding.footer || branding.support_url" class="login-foot">
        {{ branding.footer }}<template v-if="branding.footer && branding.support_url"> · </template>
        <a v-if="branding.support_url" :href="branding.support_url" target="_blank" rel="noopener">{{ branding.support_label || 'Support' }}</a>
      </div>
    </div>
    <a href="/classic" class="v2-switch">← zur klassischen Oberfläche</a>
  </div>
</template>

<style scoped>
.oidc { justify-content: center; text-decoration: none; }
.or-sep { display: flex; align-items: center; gap: 10px; margin: 14px 0; color: var(--muted); font-size: 12px; }
.or-sep::before, .or-sep::after { content: ""; flex: 1; height: 1px; background: var(--border); }
.note-ok { color: var(--ok); font-size: 13px; background: color-mix(in srgb, var(--ok) 12%, transparent); border: 1px solid color-mix(in srgb, var(--ok) 30%, transparent); border-radius: 10px; padding: 9px 11px; margin: 0 0 4px; line-height: 1.45; }
.login-foot { text-align: center; margin-top: 16px; font-size: 12.5px; color: var(--muted); }
.login-foot a { color: var(--muted); }
</style>
