<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { toast } from '../store'
import { dt } from '../utils'

const users = ref([])
const edit = ref(null)
async function load() { users.value = await get('/users') }
onMounted(load)
function open(u) { edit.value = u ? { ...u, password: '', reset_totp: false } : { username: '', email: '', role: 'viewer', password: '', active: true } }
async function save() {
  const u = edit.value
  u.id ? await put(`/users/${u.id}`, u) : await post('/users', u)
  edit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(u) { if (confirm(`Benutzer ${u.username} löschen?`)) { await del(`/users/${u.id}`); load() } }
</script>

<template>
  <div class="page-head"><h1>Benutzer</h1><div class="spacer"></div><button class="primary" @click="open()">+ Benutzer</button></div>
  <p class="muted"><strong>Viewer</strong>: nur lesen · <strong>Operator</strong>: Aktionen ausführen (Skripte, Container, Dienste, Terminal, Zertifikate) · <strong>Admin</strong>: alles inkl. Konfiguration</p>
  <div class="card table-wrap"><table>
    <thead><tr><th>Benutzer</th><th>Rolle</th><th>Anmeldung</th><th>2FA</th><th>Letzter Login</th><th></th></tr></thead>
    <tr v-for="u in users" :key="u.id" :style="{ opacity: u.active ? 1 : .5 }">
      <td><strong>{{ u.username }}</strong><div class="muted small">{{ u.email }}</div></td>
      <td><span class="badge">{{ u.role }}</span></td>
      <td><span v-if="u.local" class="tag">lokal</span><span v-if="u.oidc" class="tag">SSO</span></td>
      <td><span class="badge" :class="u.totp_enabled ? 'ok' : ''">{{ u.totp_enabled ? 'aktiv' : 'aus' }}</span></td>
      <td class="small">{{ dt(u.last_login) }}</td>
      <td class="right nowrap"><button class="sm" @click="open(u)">Bearbeiten</button> <button class="sm danger" @click="remove(u)">✕</button></td>
    </tr>
  </table></div>
  <Modal v-if="edit" :title="edit.id ? 'Benutzer bearbeiten' : 'Neuer Benutzer'" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label class="field"><span>Benutzername</span><input v-model="edit.username" required /></label>
      <label class="field"><span>E-Mail</span><input v-model="edit.email" type="email" /></label>
      <label class="field"><span>Rolle</span><select v-model="edit.role"><option>viewer</option><option>operator</option><option>admin</option></select></label>
      <label class="field"><span>Passwort{{ edit.id ? ' (leer = unverändert)' : '' }} – min. 10 Zeichen</span><input v-model="edit.password" type="password" autocomplete="new-password" /></label>
      <label class="check"><input v-model="edit.active" type="checkbox" /> aktiv</label>
      <label v-if="edit.id && edit.totp_enabled" class="check"><input v-model="edit.reset_totp" type="checkbox" /> 2FA zurücksetzen</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
