<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { post } from '../api'
import { setTheme, store, toast } from '../store'

const router = useRouter()
const cur = ref('')
const nw = ref('')
const nw2 = ref('')
const busy = ref(false)

async function changePw() {
  if (nw.value !== nw2.value) { toast('Passwörter stimmen nicht überein', 'error'); return }
  busy.value = true
  try {
    await post('/auth/password', { current: cur.value, new: nw.value })
    cur.value = nw.value = nw2.value = ''
    toast('Passwort geändert', 'success')
  } catch {} finally { busy.value = false }
}
async function logout() { await post('/auth/logout'); store.user = null; router.push('/login') }
</script>

<template>
  <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); align-items: start">
    <div class="card">
      <h3 style="margin:0 0 14px">Konto</h3>
      <div class="list">
        <div class="list-row"><div class="grow dim">Benutzer</div><strong>{{ store.user?.username }}</strong></div>
        <div class="list-row"><div class="grow dim">E-Mail</div><span>{{ store.user?.email || '–' }}</span></div>
        <div class="list-row"><div class="grow dim">Rolle</div><span class="badge info">{{ store.user?.role }}</span></div>
        <div class="list-row"><div class="grow dim">2FA</div><span class="badge" :class="store.user?.totp_enabled ? 'ok' : ''">{{ store.user?.totp_enabled ? 'aktiv' : 'aus' }}</span></div>
      </div>
      <div class="row" style="margin-top:16px">
        <a href="/profile" class="btn ghost">Erweiterte Einstellungen →</a>
        <button class="btn right" @click="logout">Abmelden</button>
      </div>
    </div>

    <div class="card">
      <h3 style="margin:0 0 14px">Darstellung</h3>
      <div class="field"><span>Design</span>
        <div class="pill-picker">
          <button :class="{ active: store.theme === 'dark' }" @click="setTheme('dark')">🌙 Dunkel</button>
          <button :class="{ active: store.theme === 'light' }" @click="setTheme('light')">☀ Hell</button>
        </div>
      </div>
      <p class="muted" style="font-size:13px;margin-top:14px">Das Design gilt für beide Oberflächen.</p>
    </div>

    <div class="card">
      <h3 style="margin:0 0 14px">Passwort ändern</h3>
      <form class="grid" style="gap:12px" @submit.prevent="changePw">
        <label class="field"><span>Aktuelles Passwort</span><input v-model="cur" type="password" autocomplete="current-password" required /></label>
        <label class="field"><span>Neues Passwort</span><input v-model="nw" type="password" autocomplete="new-password" required /></label>
        <label class="field"><span>Neues Passwort wiederholen</span><input v-model="nw2" type="password" autocomplete="new-password" required /></label>
        <button class="btn primary" type="submit" :disabled="busy">Speichern</button>
      </form>
    </div>
  </div>
</template>
