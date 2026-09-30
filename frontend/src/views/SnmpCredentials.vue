<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, toast } from '../store'

const items = ref([])
const edit = ref(null)
async function load() { items.value = await get('/network/credentials') }
onMounted(load)

function open(c) {
  edit.value = c ? { ...c, community: '', auth_password: '', priv_password: '' }
    : { name: '', version: '2c', community: '', v3_user: '', v3_auth: 'SHA', v3_priv: 'AES', auth_password: '', priv_password: '' }
}
const has = k => edit.value?.secret_keys?.includes(k)
async function save() {
  const c = edit.value
  c.id ? await put(`/network/credentials/${c.id}`, c) : await post('/network/credentials', c)
  edit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(c) {
  const hint = c.used_by ? ` ${c.used_by} Gerät(e) verwenden dieses Profil und stehen danach ohne Zugang da.` : ''
  if (!confirm(`SNMP-Zugang „${c.name}“ löschen?${hint}`)) return
  await del(`/network/credentials/${c.id}`)
  load()
}
</script>

<template>
  <div class="page-head"><h1>SNMP-Zugänge</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="open()">+ Zugang</button></div>
  <p class="muted">Wiederverwendbare SNMP-Zugangsdaten – z.B. eine Community für alle Switches eines Standorts. Änderungen wirken sofort auf alle zugeordneten Geräte. Alles wird verschlüsselt gespeichert.</p>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Version</th><th>Details</th><th>Verwendet von</th><th></th></tr></thead>
      <tr v-for="c in items" :key="c.id">
        <td><strong>{{ c.name }}</strong></td>
        <td><span class="badge">v{{ c.version }}</span></td>
        <td class="small">{{ c.version === '3' ? `Benutzer ${c.v3_user} · ${c.v3_auth}/${c.v3_priv}` : (c.secret_keys.includes('community') ? 'Community gesetzt' : 'keine Community') }}</td>
        <td>{{ c.used_by }} Gerät(e)</td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="open(c)">Bearbeiten</button> <button class="sm danger" @click="remove(c)">Löschen</button></td>
      </tr>
      <tr v-if="!items.length"><td colspan="5" class="empty">Noch keine Profile – Geräte können ihre Zugangsdaten auch einzeln speichern.</td></tr>
    </table>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'SNMP-Zugang bearbeiten' : 'Neuer SNMP-Zugang'" @close="edit = null">
    <form class="form two" @submit.prevent="save">
      <label class="field full"><span>Name</span><input v-model="edit.name" required placeholder="z.B. Switches Standort A" /></label>
      <label class="field full"><span>Version</span><select v-model="edit.version"><option value="2c">v2c (Community)</option><option value="3">v3 (Benutzer, verschlüsselt)</option></select></label>
      <label v-if="edit.version === '2c'" class="field full"><span>Community{{ has('community') ? ' – leer = unverändert' : '' }}</span>
        <input v-model="edit.community" type="password" autocomplete="off" /></label>
      <template v-else>
        <label class="field full"><span>Benutzer</span><input v-model="edit.v3_user" autocomplete="off" /></label>
        <label class="field"><span>Auth-Protokoll</span><select v-model="edit.v3_auth"><option>none</option><option>MD5</option><option>SHA</option><option>SHA256</option><option>SHA512</option></select></label>
        <label class="field"><span>Auth-Passwort{{ has('auth_password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.auth_password" type="password" autocomplete="new-password" /></label>
        <label class="field"><span>Privacy-Protokoll</span><select v-model="edit.v3_priv"><option>none</option><option>DES</option><option>AES</option><option>AES256</option></select></label>
        <label class="field"><span>Privacy-Passwort{{ has('priv_password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.priv_password" type="password" autocomplete="new-password" /></label>
      </template>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
