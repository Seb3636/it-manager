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

// ----- two-factor (TOTP) -----
const setup = ref(null)          // { secret, uri, qr_svg } while enrolling
const code = ref('')
const totpBusy = ref(false)
const disarm = ref(false)        // showing the disable code field
const dcode = ref('')

async function startTotp() {
  totpBusy.value = true
  try { setup.value = await post('/auth/totp/setup'); code.value = '' } catch {} finally { totpBusy.value = false }
}
async function enableTotp() {
  if (!code.value.trim()) return
  totpBusy.value = true
  try {
    await post('/auth/totp/enable', { code: code.value })
    store.user.totp_enabled = true; setup.value = null; code.value = ''
    toast('Zwei-Faktor-Authentifizierung aktiviert', 'success')
  } catch {} finally { totpBusy.value = false }
}
function cancelSetup() { setup.value = null; code.value = '' }
async function disableTotp() {
  if (!dcode.value.trim()) return
  totpBusy.value = true
  try {
    await post('/auth/totp/disable', { code: dcode.value })
    store.user.totp_enabled = false; disarm.value = false; dcode.value = ''
    toast('Zwei-Faktor-Authentifizierung deaktiviert', 'success')
  } catch {} finally { totpBusy.value = false }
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
        <a href="/classic/profile" class="btn ghost">Erweiterte Einstellungen →</a>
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
      <p class="muted" style="font-size:13px;margin:10px 0 0">Unterwegs: <a href="/app" style="color:var(--accent)">Handy-App öffnen</a> und dort unter „Mehr“ installieren.</p>
    </div>

    <!-- Two-factor authentication -->
    <div class="card">
      <div class="row" style="margin-bottom:14px"><h3 style="margin:0">Zwei-Faktor-Authentifizierung</h3>
        <span class="badge right" :class="store.user?.totp_enabled ? 'ok' : ''">{{ store.user?.totp_enabled ? 'aktiv' : 'aus' }}</span>
      </div>

      <!-- active -->
      <template v-if="store.user?.totp_enabled">
        <p class="muted" style="font-size:13px;margin:0 0 14px">Dein Konto ist durch einen zeitbasierten Code (TOTP) zusätzlich geschützt.</p>
        <template v-if="disarm">
          <label class="field"><span>Aktuellen 2FA-Code zur Bestätigung eingeben</span>
            <input v-model="dcode" inputmode="numeric" autocomplete="one-time-code" placeholder="6-stelliger Code" @keyup.enter="disableTotp" /></label>
          <div class="row" style="margin-top:12px">
            <button class="btn ghost" @click="disarm = false; dcode = ''">Abbrechen</button>
            <button class="btn right" style="border-color:color-mix(in srgb,var(--crit) 50%,transparent);color:var(--crit)" :disabled="totpBusy" @click="disableTotp">
              <span v-if="totpBusy" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>Deaktivieren</span>
            </button>
          </div>
        </template>
        <button v-else class="btn" style="border-color:color-mix(in srgb,var(--crit) 50%,transparent);color:var(--crit)" @click="disarm = true">2FA deaktivieren</button>
      </template>

      <!-- enrolling -->
      <template v-else-if="setup">
        <p class="muted" style="font-size:13px;margin:0 0 12px">Scanne den QR-Code mit einer Authenticator-App (z. B. Google Authenticator, Aegis) und gib anschließend den angezeigten Code ein.</p>
        <div class="qr" v-html="setup.qr_svg"></div>
        <p class="mono small" style="text-align:center;word-break:break-all;color:var(--text-dim);margin:10px 0 14px">{{ setup.secret }}</p>
        <label class="field"><span>Code aus der App</span>
          <input v-model="code" inputmode="numeric" autocomplete="one-time-code" placeholder="6-stelliger Code" @keyup.enter="enableTotp" /></label>
        <div class="row" style="margin-top:12px">
          <button class="btn ghost" @click="cancelSetup">Abbrechen</button>
          <button class="btn primary right" :disabled="totpBusy" @click="enableTotp">
            <span v-if="totpBusy" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>Aktivieren</span>
          </button>
        </div>
      </template>

      <!-- off -->
      <template v-else>
        <p class="muted" style="font-size:13px;margin:0 0 14px">Schütze dein Konto mit einem zusätzlichen Einmalcode aus einer Authenticator-App.</p>
        <button class="btn primary" :disabled="totpBusy" @click="startTotp">
          <span v-if="totpBusy" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>2FA einrichten</span>
        </button>
      </template>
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

<style scoped>
.qr { background: #fff; display: block; width: fit-content; margin: 0 auto; padding: 10px; border-radius: 12px; }
.qr :deep(svg) { display: block; width: 180px; height: 180px; }
</style>
