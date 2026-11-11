<script setup>
import { onMounted, ref } from 'vue'
import { get, post, put } from '../api'
import { toast } from '../store'

const smtp = ref(null)
const loading = ref(true)
const saving = ref(false)
const testTo = ref('')
const testing = ref(false)

const PRESETS = {
  m365: { server: 'smtp.office365.com', port: 587, security: 'starttls' },
  gmail: { server: 'smtp.gmail.com', port: 587, security: 'starttls' },
  ionos: { server: 'smtp.ionos.de', port: 587, security: 'starttls' },
  strato: { server: 'smtp.strato.de', port: 465, security: 'ssl' },
  local: { server: '', port: 25, security: 'none' },
}

async function load() {
  try { smtp.value = { ...(await get('/mail/smtp')), password: null } } finally { loading.value = false }
}
onMounted(load)

function preset(p) { Object.assign(smtp.value, PRESETS[p]) }
async function save() {
  saving.value = true
  try { smtp.value = { ...(await put('/mail/smtp', smtp.value)), password: null }; toast('SMTP gespeichert', 'success') }
  catch {} finally { saving.value = false }
}
async function test() {
  if (!testTo.value.trim()) return
  testing.value = true
  try { await post('/mail/smtp/test', { to: testTo.value.trim() }); toast(`Test-Mail an ${testTo.value.trim()} gesendet`, 'success'); testTo.value = '' }
  catch {} finally { testing.value = false }
}
</script>

<template>
  <div style="margin-bottom:16px">
    <h2 style="margin:0;font-size:20px">E-Mail-Versand (SMTP)</h2>
    <div class="muted small" style="margin-top:2px">Zentraler Mailserver für alle Benachrichtigungen.</div>
  </div>

  <div v-if="loading" class="card"><div class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div></div>

  <template v-else-if="smtp">
    <div class="card" style="max-width:640px">
      <div class="row wrap" style="gap:6px;margin-bottom:14px">
        <span class="muted small">Vorlage:</span>
        <button class="btn sm ghost" @click="preset('m365')">Microsoft 365</button>
        <button class="btn sm ghost" @click="preset('gmail')">Gmail</button>
        <button class="btn sm ghost" @click="preset('ionos')">IONOS</button>
        <button class="btn sm ghost" @click="preset('strato')">Strato</button>
        <button class="btn sm ghost" @click="preset('local')">Lokales Relay</button>
      </div>
      <div class="fg2">
        <label class="field" style="grid-column:1/-1"><span>Server</span><input v-model="smtp.server" placeholder="smtp.example.com" /></label>
        <label class="field"><span>Port</span><input v-model.number="smtp.port" type="number" /></label>
        <label class="field"><span>Verschlüsselung</span>
          <select v-model="smtp.security"><option value="none">keine</option><option value="starttls">STARTTLS</option><option value="ssl">SSL/TLS</option></select></label>
        <label class="field"><span>Benutzer (leer = ohne Anmeldung)</span><input v-model="smtp.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort {{ smtp.password_set ? '(gesetzt)' : '' }}</span>
          <input v-model="smtp.password" type="password" autocomplete="new-password" :placeholder="smtp.password_set ? 'unverändert' : ''" /></label>
        <label class="field"><span>Absenderadresse</span><input v-model="smtp.from_addr" placeholder="monitoring@firma.de" /></label>
        <label class="field"><span>Absendername (leer = App-Name)</span><input v-model="smtp.from_name" /></label>
        <label class="row" style="gap:8px;grid-column:1/-1"><input v-model="smtp.insecure" type="checkbox" style="width:auto" /> TLS-Zertifikat nicht prüfen (nur interne Relays)</label>
      </div>
      <div class="row" style="margin-top:14px">
        <button class="btn" :disabled="saving" @click="save"><span v-if="saving" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Speichern</span></button>
      </div>
    </div>

    <div class="card" style="max-width:640px;margin-top:16px">
      <h3 style="margin:0 0 10px;font-size:15px">Test-Mail</h3>
      <div class="row wrap" style="gap:8px">
        <input v-model="testTo" placeholder="test@firma.de" style="flex:1;min-width:200px" />
        <button class="btn ghost" :disabled="testing || !smtp.server" @click="test"><span v-if="testing" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Senden</span></button>
      </div>
      <div v-if="!smtp.server" class="muted small" style="margin-top:8px">Erst Server speichern.</div>
    </div>
  </template>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
