<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { customerName, store, toast } from '../store'
import { dt } from '../utils'

const users = ref([])
const edit = ref(null)
const smtpReady = ref(false)
const busy = ref(0)
async function load() { users.value = await get('/users') }
onMounted(() => {
  load()
  get('/mail/smtp', { silent: true }).then(s => (smtpReady.value = !!s.server)).catch(() => {})
})
function open(u) {
  edit.value = u ? { ...u, password: '', reset_totp: false, customers: [...(u.customers || [])], limited: !!u.customers?.length,
    webonly: (u.pages || []).includes('webscan') }
    : { username: '', email: '', role: 'viewer', password: '', active: true, send_invite: smtpReady.value, customers: [], limited: false, webonly: false }
}
async function save() {
  const u = { ...edit.value, customers: edit.value.limited ? edit.value.customers : [], pages: edit.value.webonly ? ['webscan'] : [] }
  if (edit.value.limited && !u.customers.length) { toast('Mindestens einen Kunden wählen', 'error'); return }
  if (u.webonly && u.role === 'admin') { toast('Für „nur Web-Sicherheit“ bitte Rolle Operator wählen', 'error'); return }
  u.id ? await put(`/users/${u.id}`, u) : await post('/users', { ...u, password: u.send_invite ? '' : u.password })
  edit.value = null
  toast(!u.id && u.send_invite ? `Benutzer angelegt – Einladung an ${u.email} gesendet` : 'Gespeichert', 'success')
  load()
}
async function sendReset(u) {
  if (!confirm(`${u.invite_pending ? 'Einladung erneut' : 'Link zum Zurücksetzen des Passworts'} an ${u.email} senden?`)) return
  busy.value = u.id
  try { await post(`/users/${u.id}/send-reset`); toast(`Link an ${u.email} gesendet`, 'success') } finally { busy.value = 0 }
}
async function remove(u) { if (confirm(`Benutzer ${u.username} löschen?`)) { await del(`/users/${u.id}`); load() } }
</script>

<template>
  <div class="page-head"><h1>Benutzer</h1><div class="spacer"></div><button class="primary" @click="open()">+ Benutzer</button></div>
  <p class="muted"><strong>Viewer</strong>: nur lesen · <strong>Operator</strong>: Aktionen ausführen (Skripte, Container, Dienste, Terminal, Zertifikate) · <strong>Admin</strong>: alles inkl. Konfiguration</p>
  <div class="card table-wrap"><table>
    <thead><tr><th>Benutzer</th><th>Rolle</th><th>Kunden</th><th>Anmeldung</th><th>2FA</th><th>Letzter Login</th><th></th></tr></thead>
    <tr v-for="u in users" :key="u.id" :style="{ opacity: u.active ? 1 : .5 }">
      <td><strong>{{ u.username }}</strong><div class="muted small">{{ u.email }}</div></td>
      <td><span class="badge">{{ u.role }}</span>
        <span v-if="(u.pages || []).includes('webscan')" class="badge info small" title="Nur Web-Sicherheit">🛡 nur Web</span></td>
      <td class="small">{{ u.customers?.length ? u.customers.map(customerName).join(', ') : 'alle' }}</td>
      <td><span v-if="u.local" class="tag">lokal</span><span v-if="u.oidc" class="tag">SSO</span>
        <span v-if="u.invite_pending" class="badge warn small">Einladung offen</span></td>
      <td><span class="badge" :class="u.totp_enabled ? 'ok' : ''">{{ u.totp_enabled ? 'aktiv' : 'aus' }}</span></td>
      <td class="small">{{ dt(u.last_login) }}</td>
      <td class="right nowrap">
        <button v-if="u.local && u.email && smtpReady && u.active" class="sm" :disabled="busy === u.id" :title="`Link an ${u.email} senden`" @click="sendReset(u)">
          <span v-if="busy === u.id" class="spin"></span>✉ {{ u.invite_pending ? 'Einladung erneut' : 'Passwort-Link' }}</button>
        <button class="sm" @click="open(u)">Bearbeiten</button> <button class="sm danger" @click="remove(u)">✕</button></td>
    </tr>
  </table></div>
  <Modal v-if="edit" :title="edit.id ? 'Benutzer bearbeiten' : 'Neuer Benutzer'" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label class="field"><span>Benutzername</span><input v-model="edit.username" required /></label>
      <label class="field"><span>E-Mail</span><input v-model="edit.email" type="email" :required="!edit.id && edit.send_invite" /></label>
      <label class="field"><span>Rolle</span><select v-model="edit.role"><option>viewer</option><option>operator</option>
        <option :disabled="edit.limited || edit.webonly">admin</option></select></label>
      <div class="field"><span>Zugriffsumfang</span>
        <label class="check"><input v-model="edit.webonly" type="checkbox" @change="edit.webonly && edit.role === 'admin' && (edit.role = 'operator')" />
          Nur Web-Sicherheit (dieser Benutzer sieht ausschließlich den Web-Sicherheits-Checker)</label>
        <span v-if="edit.webonly" class="hint">Alle anderen Bereiche sind für diesen Benutzer gesperrt – auch direkt per Adresse nicht erreichbar.
          Zum Anlegen/Scannen von Seiten ist mindestens die Rolle <strong>Operator</strong> nötig.</span>
      </div>
      <div v-if="store.customers.length" class="field"><span>Zugriff auf Kunden</span>
        <label class="check"><input v-model="edit.limited" type="radio" :value="false" /> alle Kunden</label>
        <label class="check"><input v-model="edit.limited" type="radio" :value="true" :disabled="edit.role === 'admin'" /> nur ausgewählte
          <span v-if="edit.role === 'admin'" class="muted small">(nicht für Admins)</span></label>
        <div v-if="edit.limited" class="row" style="flex-wrap:wrap;gap:4px 14px;margin-left:22px">
          <label v-for="c in store.customers" :key="c.id" class="check"><input v-model="edit.customers" type="checkbox" :value="c.id" /> {{ c.name }}</label>
        </div>
        <span v-if="edit.limited" class="hint">Sieht nur Hosts, Geräte, Zertifikate und Alarme dieser Kunden. Skripte, Zeitpläne, Backups,
          Benachrichtigungen und Einstellungen sind gesperrt.</span>
      </div>
      <label v-if="!edit.id" class="check"><input v-model="edit.send_invite" type="checkbox" :disabled="!smtpReady" />
        Einladung per E-Mail – der Benutzer legt sein Passwort selbst fest</label>
      <span v-if="!edit.id && !smtpReady" class="hint">Für Einladungen und Passwort-Links muss ein <router-link to="/integrations/smtp">SMTP-Server</router-link> eingerichtet sein.</span>
      <label v-if="edit.id || !edit.send_invite" class="field"><span>Passwort{{ edit.id ? ' (leer = unverändert)' : '' }} – min. 10 Zeichen</span>
        <input v-model="edit.password" type="password" autocomplete="new-password" /></label>
      <span v-if="edit.id && edit.password" class="hint">Alle Sitzungen des Benutzers werden abgemeldet{{ edit.email ? ', eine Info-Mail geht an die hinterlegte Adresse' : '' }}.</span>
      <label class="check"><input v-model="edit.active" type="checkbox" /> aktiv</label>
      <label v-if="edit.id && edit.totp_enabled" class="check"><input v-model="edit.reset_totp" type="checkbox" /> 2FA zurücksetzen</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
