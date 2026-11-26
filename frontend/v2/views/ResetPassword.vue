<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { branding } from '../../src/branding'
import { post } from '../api'

const route = useRoute()
const router = useRouter()
const token = route.query.token || ''
const info = ref(null)
const error = ref('')
const busy = ref(false)
const pw = ref({ new: '', repeat: '' })

onMounted(async () => {
  // drop the token from the address bar / history
  router.replace({ query: {} })
  if (!token) { error.value = 'Kein Link-Token angegeben'; return }
  try { info.value = await post('/auth/reset/check', { token }, { silent: true }) }
  catch (e) { error.value = e.message }
})

const strength = computed(() => {
  const p = pw.value.new
  let s = 0
  if (p.length >= (info.value?.min_length || 10)) s++
  if (p.length >= 14) s++
  if (/[a-z]/.test(p) && /[A-Z]/.test(p)) s++
  if (/\d/.test(p)) s++
  if (/[^A-Za-z0-9]/.test(p)) s++
  return s
})
const STRENGTH = ['zu kurz', 'schwach', 'mittel', 'gut', 'stark', 'sehr stark']
const valid = computed(() => pw.value.new.length >= (info.value?.min_length || 10) && pw.value.new === pw.value.repeat)

async function submit() {
  busy.value = true
  error.value = ''
  try {
    await post('/auth/reset', { token, password: pw.value.new }, { silent: true })
    router.push('/login')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<template>
  <div class="login-screen">
    <div class="login-box">
      <div class="brand">
        <div class="mark">{{ (branding.short_name || 'IT').slice(0, 2) }}</div>
        <h1>{{ branding.name }}</h1>
        <p>{{ info?.kind === 'invite' ? 'Passwort festlegen' : 'Neues Passwort' }}</p>
      </div>
      <div class="card">
        <form v-if="info" @submit.prevent="submit">
          <p class="muted small" style="margin:0 0 10px">Benutzer: <strong>{{ info.username }}</strong></p>
          <input type="text" autocomplete="username" :value="info.username" hidden />
          <label class="field"><span>Neues Passwort (min. {{ info.min_length }} Zeichen)</span>
            <input v-model="pw.new" type="password" autocomplete="new-password" autofocus /></label>
          <div v-if="pw.new" class="small" style="margin:-4px 0 8px">
            <div style="height:4px;border-radius:2px;background:var(--border);overflow:hidden">
              <div :style="{ width: `${strength * 20}%`, height: '100%', background: strength < 2 ? 'var(--crit)' : strength < 4 ? 'var(--warn)' : 'var(--ok)' }"></div></div>
            <span class="muted">{{ STRENGTH[strength] }}</span>
          </div>
          <label class="field"><span>Wiederholen</span><input v-model="pw.repeat" type="password" autocomplete="new-password" /></label>
          <p v-if="pw.repeat && pw.new !== pw.repeat" class="small" style="color:var(--crit);margin:-4px 0 8px">Passwörter stimmen nicht überein</p>
          <p v-if="info.totp" class="muted small" style="margin:0 0 10px">2FA bleibt aktiv – bei der Anmeldung brauchst du weiterhin deinen Code.</p>
          <p v-if="error" class="err">{{ error }}</p>
          <button class="btn primary" type="submit" :disabled="busy || !valid" style="width:100%;height:44px">
            <span v-if="busy" class="spin" style="width:18px;height:18px;border-width:2px"></span>
            <span v-else>Passwort speichern</span>
          </button>
        </form>
        <div v-else>
          <p v-if="error" class="err">{{ error }}</p>
          <div v-else class="row" style="justify-content:center;padding:14px"><span class="spin"></span></div>
          <router-link to="/login" class="small" style="display:block;text-align:center;margin-top:10px">Zur Anmeldung – dort kannst du einen neuen Link anfordern</router-link>
        </div>
      </div>
    </div>
    <a href="/classic" class="v2-switch">← zur klassischen Oberfläche</a>
  </div>
</template>
