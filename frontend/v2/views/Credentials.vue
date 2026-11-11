<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import Modal from '../components/Modal.vue'

const items = ref([])
const loading = ref(true)
const edit = ref(null)

async function load() { try { items.value = await get('/credentials') } finally { loading.value = false } }
onMounted(load)

function open(c) {
  edit.value = c ? { ...c, secret: '', passphrase: '', sudo_password: null, generate: false }
    : { name: '', username: 'root', auth_type: 'key', secret: '', passphrase: '', sudo_password: '', generate: true }
}
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const d = { ...edit.value }
  if (d.sudo_password === null) delete d.sudo_password
  try {
    d.id ? await put(`/credentials/${d.id}`, d) : await post('/credentials', d)
    edit.value = null; toast('Gespeichert', 'success'); load()
  } catch {}
}
async function remove(c) {
  if (!confirm(`SSH-Zugang „${c.name}“ löschen?`)) return
  try { await del(`/credentials/${c.id}`); load() } catch {}
}
function copy(t) { navigator.clipboard?.writeText(t); toast('Kopiert') }
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">SSH-Zugänge</h2>
      <div class="muted small" style="margin-top:2px;max-width:60ch">Verschlüsselt gespeichert, mehreren Hosts zuweisbar. Für Nicht-root wird <code>sudo</code> verwendet (Passwort optional oder NOPASSWD).</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open()">+ Zugang</button>
  </div>

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 3" :key="i" class="skeleton" style="height:140px"></div></div>
  <div v-else-if="!items.length" class="empty" style="margin-top:20px"><div class="big">⚿</div>Noch keine Zugänge</div>

  <div v-else class="grid cards" style="margin-top:14px">
    <div v-for="c in items" :key="c.id" class="ecard">
      <div class="head">
        <div class="avatar">⚿</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis">{{ c.username }}@ · {{ c.auth_type === 'key' ? 'Schlüssel' : 'Passwort' }}</div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="icon-btn sm" title="Bearbeiten" @click="open(c)">✎</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(c)">🗑</button>
        </div>
      </div>
      <div v-if="c.public_key">
        <div class="row" style="margin-bottom:4px"><span class="muted small">Öffentlicher Schlüssel</span>
          <button class="btn sm ghost right" @click="copy(c.public_key)">Kopieren</button></div>
        <pre class="code-block" style="max-height:92px;white-space:pre-wrap;word-break:break-all;font-size:11px">{{ c.public_key }}</pre>
      </div>
      <div class="meta muted" style="margin-top:6px">sudo-Passwort: {{ c.has_sudo_password ? 'hinterlegt' : 'nicht hinterlegt' }}</div>
    </div>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'SSH-Zugang bearbeiten' : 'Neuer SSH-Zugang'" @close="edit = null">
    <div class="form-grid">
      <label class="field"><span>Name</span><input v-model="edit.name" /></label>
      <label class="field"><span>Benutzer</span><input v-model="edit.username" /></label>
    </div>
    <label class="field"><span>Authentifizierung</span>
      <select v-model="edit.auth_type"><option value="key">SSH-Schlüssel</option><option value="password">Passwort</option></select></label>
    <template v-if="edit.auth_type === 'key'">
      <label class="row" style="gap:8px"><input v-model="edit.generate" type="checkbox" style="width:auto" /> Neues Ed25519-Schlüsselpaar generieren</label>
      <template v-if="!edit.generate">
        <label class="field"><span>Privater Schlüssel (PEM/OpenSSH){{ edit.id ? ' – leer = unverändert' : '' }}</span>
          <textarea v-model="edit.secret" class="code-block" spellcheck="false" style="width:100%;min-height:140px;white-space:pre;overflow:auto"></textarea></label>
        <label class="field"><span>Passphrase (optional)</span><input v-model="edit.passphrase" type="password" autocomplete="new-password" /></label>
      </template>
    </template>
    <label v-else class="field"><span>Passwort{{ edit.id ? ' (leer = unverändert)' : '' }}</span><input v-model="edit.secret" type="password" autocomplete="new-password" /></label>
    <label class="field"><span>sudo-Passwort (optional{{ edit.id ? ', leer = entfernen' : '' }})</span>
      <input v-model="edit.sudo_password" type="password" autocomplete="new-password" :placeholder="edit.id && edit.sudo_password === null ? 'unverändert' : ''" /></label>
    <template #foot>
      <button class="btn ghost" @click="edit = null">Abbrechen</button>
      <button class="btn" @click="save">Speichern</button>
    </template>
  </Modal>
</template>

<style scoped>
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .form-grid { grid-template-columns: 1fr; } }
</style>
