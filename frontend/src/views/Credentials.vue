<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, toast } from '../store'

const items = ref([])
const edit = ref(null)
async function load() { items.value = await get('/credentials') }
onMounted(load)

function open(c) {
  edit.value = c ? { ...c, secret: '', passphrase: '', sudo_password: null, generate: false }
    : { name: '', username: 'root', auth_type: 'key', secret: '', passphrase: '', sudo_password: '', generate: true }
}
async function save() {
  const d = { ...edit.value }
  if (d.sudo_password === null) delete d.sudo_password
  d.id ? await put(`/credentials/${d.id}`, d) : await post('/credentials', d)
  edit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(c) {
  if (!confirm(`Zugang ${c.name} löschen?`)) return
  await del(`/credentials/${c.id}`)
  load()
}
function copy(t) { navigator.clipboard?.writeText(t); toast('Kopiert') }
</script>

<template>
  <div class="page-head"><h1>SSH-Zugänge</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="open()">+ Zugang</button></div>
  <p class="muted">Zugangsdaten werden verschlüsselt gespeichert und können mehreren Hosts zugewiesen werden.
    Für Nicht-root-Benutzer wird <code>sudo</code> verwendet (Passwort optional hinterlegen oder NOPASSWD).</p>
  <div class="grid g2">
    <div v-for="c in items" :key="c.id" class="card">
      <div class="row between mb">
        <div><strong>{{ c.name }}</strong> <span class="muted">{{ c.username }}@ · {{ c.auth_type === 'key' ? 'Schlüssel' : 'Passwort' }}</span></div>
        <div v-if="can('admin')" class="row"><button class="sm" @click="open(c)">Bearbeiten</button><button class="sm danger" @click="remove(c)">Löschen</button></div>
      </div>
      <div v-if="c.public_key">
        <div class="row between"><span class="hint">Öffentlicher Schlüssel (in ~/.ssh/authorized_keys eintragen):</span>
          <button class="sm" @click="copy(c.public_key)">Kopieren</button></div>
        <pre style="margin-top:6px">{{ c.public_key }}</pre>
        <div class="hint" style="margin-top:6px">Oder per Einzeiler auf dem Zielsystem:</div>
        <pre style="margin-top:4px">mkdir -p ~/.ssh && echo '{{ c.public_key }}' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys</pre>
      </div>
      <div class="small muted" style="margin-top:6px">sudo-Passwort: {{ c.has_sudo_password ? 'hinterlegt' : 'nicht hinterlegt' }}</div>
    </div>
  </div>
  <div v-if="!items.length" class="card empty">Noch keine Zugänge</div>

  <Modal v-if="edit" :title="edit.id ? 'Zugang bearbeiten' : 'Neuer SSH-Zugang'" @close="edit = null">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
      <label class="field"><span>Benutzer</span><input v-model="edit.username" required /></label>
      <label class="field full"><span>Authentifizierung</span>
        <select v-model="edit.auth_type"><option value="key">SSH-Schlüssel</option><option value="password">Passwort</option></select></label>
      <template v-if="edit.auth_type === 'key'">
        <label class="check full"><input v-model="edit.generate" type="checkbox" /> {{ edit.id ? 'Neues' : 'Neues' }} Ed25519-Schlüsselpaar generieren</label>
        <template v-if="!edit.generate">
          <label class="field full"><span>Privater Schlüssel (PEM/OpenSSH){{ edit.id ? ' – leer lassen = unverändert' : '' }}</span>
            <textarea v-model="edit.secret" class="code" style="min-height:140px"></textarea></label>
          <label class="field full"><span>Passphrase (optional)</span><input v-model="edit.passphrase" type="password" /></label>
        </template>
      </template>
      <label v-else class="field full"><span>Passwort{{ edit.id ? ' (leer = unverändert)' : '' }}</span><input v-model="edit.secret" type="password" /></label>
      <label class="field full"><span>sudo-Passwort (optional{{ edit.id ? ', leer = entfernen' : '' }})</span>
        <input v-model="edit.sudo_password" type="password" :placeholder="edit.id && edit.sudo_password === null ? 'unverändert' : ''" /></label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
