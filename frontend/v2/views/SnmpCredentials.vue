<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import Modal from '../components/Modal.vue'

const items = ref([])
const loading = ref(true)
const edit = ref(null)

async function load() { try { items.value = await get('/network/credentials') } finally { loading.value = false } }
onMounted(load)

function open(c) {
  edit.value = c ? { ...c, community: '', auth_password: '', priv_password: '' }
    : { name: '', version: '2c', community: '', v3_user: '', v3_auth: 'SHA', v3_priv: 'AES', auth_password: '', priv_password: '' }
}
const has = k => edit.value?.secret_keys?.includes(k)
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const c = edit.value
  try {
    c.id ? await put(`/network/credentials/${c.id}`, c) : await post('/network/credentials', c)
    edit.value = null; toast('Gespeichert', 'success'); load()
  } catch {}
}
async function remove(c) {
  const hint = c.used_by ? ` ${c.used_by} Gerät(e) verwenden dieses Profil und stehen danach ohne Zugang da.` : ''
  if (!confirm(`SNMP-Zugang „${c.name}“ löschen?${hint}`)) return
  try { await del(`/network/credentials/${c.id}`); load() } catch {}
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">SNMP-Zugänge</h2>
      <div class="muted small" style="margin-top:2px;max-width:66ch">Wiederverwendbare Zugangsdaten – z. B. eine Community für alle Switches eines Standorts. Änderungen wirken sofort auf zugeordnete Geräte. Alles verschlüsselt gespeichert.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open()">+ Zugang</button>
  </div>

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 3" :key="i" class="skeleton" style="height:110px"></div></div>
  <div v-else-if="!items.length" class="empty" style="margin-top:20px"><div class="big">⇄</div>Noch keine Profile – Geräte können ihre Zugangsdaten auch einzeln speichern.</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="c in items" :key="c.id" class="list-row" style="padding:10px 2px">
        <span class="avatar" style="width:34px;height:34px;border-radius:10px;font-size:13px">v{{ c.version }}</span>
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ c.name }}</strong></div>
          <div class="meta muted ellipsis">{{ c.version === '3' ? `Benutzer ${c.v3_user} · ${c.v3_auth}/${c.v3_priv}` : (c.secret_keys.includes('community') ? 'Community gesetzt' : 'keine Community') }} · {{ c.used_by }} Gerät(e)</div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="icon-btn sm" title="Bearbeiten" @click="open(c)">✎</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(c)">🗑</button>
        </div>
      </div>
    </div>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'SNMP-Zugang bearbeiten' : 'Neuer SNMP-Zugang'" @close="edit = null">
    <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z. B. Switches Standort A" /></label>
    <label class="field"><span>Version</span>
      <select v-model="edit.version"><option value="2c">v2c (Community)</option><option value="3">v3 (Benutzer, verschlüsselt)</option></select></label>
    <label v-if="edit.version === '2c'" class="field"><span>Community{{ has('community') ? ' – leer = unverändert' : '' }}</span>
      <input v-model="edit.community" type="password" autocomplete="off" /></label>
    <template v-else>
      <label class="field"><span>Benutzer</span><input v-model="edit.v3_user" autocomplete="off" /></label>
      <div class="form-grid">
        <label class="field"><span>Auth-Protokoll</span><select v-model="edit.v3_auth"><option>none</option><option>MD5</option><option>SHA</option><option>SHA256</option><option>SHA512</option></select></label>
        <label class="field"><span>Auth-Passwort{{ has('auth_password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.auth_password" type="password" autocomplete="new-password" /></label>
        <label class="field"><span>Privacy-Protokoll</span><select v-model="edit.v3_priv"><option>none</option><option>DES</option><option>AES</option><option>AES256</option></select></label>
        <label class="field"><span>Privacy-Passwort{{ has('priv_password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.priv_password" type="password" autocomplete="new-password" /></label>
      </div>
    </template>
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
