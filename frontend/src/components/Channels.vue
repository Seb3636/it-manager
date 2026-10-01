<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from './Modal.vue'
import { can, toast } from '../store'

// Push/chat/ticket channels. The form of every type is described by the backend (/channels/meta).
const channels = ref([])
const types = ref({})
const users = ref([])
const chan = ref(null)
const busy = ref(0)

async function load() {
  const [list, meta] = await Promise.all([get('/channels'), can('admin') ? get('/channels/meta') : { types: {}, users: [] }])
  channels.value = list
  types.value = meta.types
  users.value = meta.users
}
onMounted(load)

const groups = computed(() => {
  const g = {}
  for (const [k, t] of Object.entries(types.value)) (g[t.group] ||= []).push([k, t])
  return Object.entries(g)
})
const spec = computed(() => types.value[chan.value?.type] || { fields: [] })

function defaults(type) {
  const cfg = {}
  for (const f of types.value[type]?.fields || []) if (!f.secret && f.default !== undefined) cfg[f.key] = f.default
  return cfg
}
function open(c) {
  chan.value = c ? { ...c, config: { ...defaults(c.type), ...c.config }, secrets: {} }
    : { name: '', type: 'teams', config: defaults('teams'), secrets: {}, enabled: true }
}
function setType(t) { chan.value.type = t; chan.value.config = defaults(t); chan.value.secrets = {} }
const model = f => f.secret ? chan.value.secrets : chan.value.config
function toggleUser(id) {
  const s = new Set(chan.value.config.user_ids || [])
  s.has(id) ? s.delete(id) : s.add(id)
  chan.value.config.user_ids = [...s]
}

async function save() {
  const c = chan.value
  c.id ? await put(`/channels/${c.id}`, c) : await post('/channels', c)
  chan.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(c) {
  if (!confirm(`Kanal ${c.name} löschen? Er wird auch aus allen Benachrichtigungsregeln entfernt.`)) return
  await del(`/channels/${c.id}`)
  load()
}
async function test(c) {
  busy.value = c.id
  try { await post(`/channels/${c.id}/test`); toast(`Testnachricht über „${c.name}“ gesendet`, 'success') } finally { busy.value = 0 }
}
function target(c) {
  const x = c.config || {}
  if (c.type === 'webpush') return x.user_ids?.length ? x.user_ids.map(i => users.value.find(u => u.id === i)?.name).filter(Boolean).join(', ') : 'alle mit Push'
  if (c.type === 'signal') return (x.recipients || '').split(/\s+/).filter(Boolean).join(', ')
  if (c.type === 'syslog') return `${x.host}:${x.port || 514}/${x.protocol || 'udp'}`
  if (c.type === 'homeassistant') return `notify.${(x.service || '').replace(/^notify\./, '')}`
  return x.topic || x.chat_id || x.room || x.group && `Gruppe ${x.group}` || x.channel || x.server || x.url || (c.secret_keys?.length ? '(URL hinterlegt)' : '')
}
</script>

<template>
  <p class="muted">Kanäle sind Zustellwege. <strong>Wann</strong> welcher Kanal benachrichtigt wird, legst du in den
    <router-link to="/notifications">Benachrichtigungsregeln</router-link> fest (Meldungstyp, Hosts, Tags, Schwere, Behoben, Erinnerungen).</p>
  <div class="row mb"><button v-if="can('admin')" class="primary" @click="open()">+ Kanal</button></div>
  <div class="card table-wrap"><table>
    <thead><tr><th>Name</th><th>Typ</th><th>Ziel</th><th></th></tr></thead>
    <tr v-for="c in channels" :key="c.id" :style="{ opacity: c.enabled ? 1 : .5 }">
      <td><strong>{{ c.name }}</strong></td><td>{{ c.type_label }}</td>
      <td class="small mono" style="max-width:380px;overflow:hidden;text-overflow:ellipsis">{{ target(c) }}</td>
      <td v-if="can('admin')" class="right nowrap">
        <button class="sm" :disabled="busy === c.id" @click="test(c)"><span v-if="busy === c.id" class="spin"></span>Test</button>
        <button class="sm" @click="open(c)">Bearbeiten</button> <button class="sm danger" @click="remove(c)">✕</button></td>
    </tr>
    <tr v-if="!channels.length"><td colspan="4" class="empty">Noch keine Kanäle</td></tr>
  </table></div>

  <Modal v-if="chan" :title="chan.id ? 'Kanal bearbeiten' : 'Neuer Kanal'" size="wide" @close="chan = null">
    <form class="form" @submit.prevent="save">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="chan.name" required placeholder="z.B. Technik-Team" /></label>
        <label class="field"><span>Typ</span>
          <select :value="chan.type" :disabled="!!chan.id" @change="setType($event.target.value)">
            <optgroup v-for="[g, list] in groups" :key="g" :label="g">
              <option v-for="[k, t] in list" :key="k" :value="k">{{ t.label }}</option></optgroup>
          </select></label>
      </div>
      <p v-if="spec.hint" class="hint" style="margin:0">{{ spec.hint }}</p>
      <template v-for="f in spec.fields" :key="f.key">
        <label v-if="f.type === 'bool'" class="check"><input v-model="model(f)[f.key]" type="checkbox" /> {{ f.label }}</label>
        <div v-else-if="f.type === 'users'" class="field"><span>{{ f.label }}</span>
          <div class="row"><label v-for="u in users" :key="u.id" class="check badge">
            <input type="checkbox" :checked="(chan.config.user_ids || []).includes(u.id)" @change="toggleUser(u.id)" />
            {{ u.name }} <span class="muted small">{{ u.push ? `${u.push} Browser` : 'kein Push' }}</span></label></div></div>
        <label v-else class="field"><span>{{ f.label }}</span>
          <select v-if="f.type === 'select'" v-model="model(f)[f.key]">
            <option v-for="(l, v) in f.options" :key="v" :value="v">{{ l }}</option></select>
          <textarea v-else-if="f.type === 'textarea'" v-model="model(f)[f.key]" class="mono" style="min-height:70px"
            :placeholder="f.secret && chan.secret_keys?.includes(f.key) ? 'gesetzt – leer lassen zum Beibehalten' : f.placeholder"></textarea>
          <input v-else v-model="model(f)[f.key]" :type="f.type === 'number' ? 'number' : f.type === 'password' ? 'password' : 'text'"
            :placeholder="f.secret && chan.secret_keys?.includes(f.key) ? 'gesetzt – leer lassen zum Beibehalten' : f.placeholder"
            autocomplete="off" /></label>
      </template>
      <label class="check"><input v-model="chan.enabled" type="checkbox" /> aktiv</label>
    </form>
    <template #foot><button @click="chan = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
