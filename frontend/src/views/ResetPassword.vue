<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { post } from '../api'
import { branding } from '../branding'
import Brand from '../components/Brand.vue'
import { store } from '../store'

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
    const r = await post('/auth/reset', { token, password: pw.value.new }, { silent: true })
    router.push({ path: '/login', query: { reset: 1, user: r.username } })
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<template>
  <div class="login-wrap" :style="{
    backgroundColor: branding.login_bg_color || undefined,
    backgroundImage: branding.urls?.login_bg ? `url(${branding.urls.login_bg})` : undefined }">
    <div class="card login">
      <Brand :theme="store.theme" large style="padding:0 0 12px" />
      <h2 style="margin:4px 0 12px">{{ info?.kind === 'invite' ? 'Passwort festlegen' : 'Neues Passwort' }}</h2>
      <form v-if="info" class="form" @submit.prevent="submit">
        <p class="muted small" style="margin:0">Benutzer: <strong>{{ info.username }}</strong></p>
        <input type="text" autocomplete="username" :value="info.username" hidden />
        <label class="field"><span>Neues Passwort (min. {{ info.min_length }} Zeichen)</span>
          <input v-model="pw.new" type="password" autocomplete="new-password" autofocus /></label>
        <div v-if="pw.new" class="small">
          <div style="height:4px;border-radius:2px;background:var(--border);overflow:hidden">
            <div :style="{ width: `${strength * 20}%`, height: '100%', background: strength < 2 ? 'var(--crit)' : strength < 4 ? 'var(--warn)' : 'var(--ok)' }"></div></div>
          <span class="muted">{{ STRENGTH[strength] }}</span>
        </div>
        <label class="field"><span>Wiederholen</span><input v-model="pw.repeat" type="password" autocomplete="new-password" /></label>
        <span v-if="pw.repeat && pw.new !== pw.repeat" class="hint" style="color:var(--crit)">Passwörter stimmen nicht überein</span>
        <p v-if="info.totp" class="hint" style="margin:0">2FA bleibt aktiv – bei der Anmeldung brauchst du weiterhin deinen Code.</p>
        <div v-if="error" class="badge crit" style="white-space:normal">{{ error }}</div>
        <button class="primary" :disabled="busy || !valid" style="justify-content:center"><span v-if="busy" class="spin"></span>Passwort speichern</button>
      </form>
      <div v-else class="form">
        <div v-if="error" class="badge crit" style="white-space:normal">{{ error }}</div>
        <span v-else class="spin"></span>
        <router-link to="/login" class="small" style="text-align:center">Zur Anmeldung – dort kannst du einen neuen Link anfordern</router-link>
      </div>
    </div>
  </div>
</template>
