<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { branding } from '../../src/branding'
import { post } from '../api'
import { store } from '../store'

const router = useRouter()
const username = ref('')
const password = ref('')
const code = ref('')
const ticket = ref('')
const err = ref('')
const busy = ref(false)

onMounted(() => { if (store.user) router.replace('/') })

async function submit() {
  err.value = ''
  busy.value = true
  try {
    if (ticket.value) {
      const r = await post('/auth/login/totp', { ticket: ticket.value, code: code.value }, { silent: true })
      done(r.user)
      return
    }
    const r = await post('/auth/login', { username: username.value, password: password.value }, { silent: true })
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
</script>

<template>
  <div class="login-screen">
    <div class="login-box">
      <div class="brand">
        <div class="mark">{{ (branding.short_name || 'IT').slice(0, 2) }}</div>
        <h1>{{ branding.name }}</h1>
        <p>Moderne Oberfläche · bitte anmelden</p>
      </div>
      <div class="card">
        <form @submit.prevent="submit">
          <template v-if="!ticket">
            <label class="field"><span>Benutzername</span>
              <input v-model="username" autofocus autocomplete="username" required /></label>
            <label class="field"><span>Passwort</span>
              <input v-model="password" type="password" autocomplete="current-password" required /></label>
          </template>
          <template v-else>
            <label class="field"><span>Bestätigungscode (2FA)</span>
              <input v-model="code" inputmode="numeric" autocomplete="one-time-code" autofocus required
                placeholder="6-stelliger Code" /></label>
          </template>
          <p v-if="err" class="err">{{ err }}</p>
          <button class="btn primary" type="submit" :disabled="busy" style="width:100%;height:44px">
            <span v-if="busy" class="spin" style="width:18px;height:18px;border-width:2px"></span>
            <span v-else>{{ ticket ? 'Bestätigen' : 'Anmelden' }}</span>
          </button>
        </form>
      </div>
    </div>
    <a href="/" class="v2-switch">← zur klassischen Oberfläche</a>
  </div>
</template>
