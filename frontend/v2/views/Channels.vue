<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import Modal from '../components/Modal.vue'

const channels = ref([])
const types = ref({})
const users = ref([])
const loading = ref(true)
const chan = ref(null)
const busy = ref(0)

async function load() {
  try {
    const [list, meta] = await Promise.all([get('/channels'), can('admin') ? get('/channels/meta') : { types: {}, users: [] }])
    channels.value = list; types.value = meta.types; users.value = meta.users
  } finally { loading.value = false }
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
  if (!chan.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const c = chan.value
  try { c.id ? await put(`/channels/${c.id}`, c) : await post('/channels', c); chan.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function remove(c) {
  if (!confirm(`Kanal „${c.name}“ löschen? Er wird auch aus allen Benachrichtigungsregeln entfernt.`)) return
  try { await del(`/channels/${c.id}`); load() } catch {}
}
async function test(c) {
  busy.value = c.id
  try { await post(`/channels/${c.id}/test`); toast(`Testnachricht über „${c.name}“ gesendet`, 'success') }
  catch {} finally { busy.value = 0 }
}
function target(c) {
  const x = c.config || {}
  if (c.type === 'webpush') return x.user_ids?.length ? x.user_ids.map(i => users.value.find(u => u.id === i)?.name).filter(Boolean).join(', ') : 'alle mit Push'
  if (c.type === 'signal') return (x.recipients || '').split(/\s+/).filter(Boolean).join(', ')
  if (c.type === 'syslog') return `${x.host}:${x.port || 514}/${x.protocol || 'udp'}`
  if (c.type === 'homeassistant') return `notify.${(x.service || '').replace(/^notify\./, '')}`
  return x.topic || x.chat_id || x.room || (x.group && `Gruppe ${x.group}`) || x.channel || x.server || x.url || (c.secret_keys?.length ? '(URL hinterlegt)' : '')
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">Benachrichtigungskanäle</h2>
      <div class="muted small" style="margin-top:2px;max-width:76ch">Zustellwege (Teams, Slack, Discord, Matrix, Telegram, ntfy, Push, Syslog …). <strong>Wann</strong> welcher Kanal benachrichtigt, legst du in den <router-link to="/notifications">Benachrichtigungsregeln</router-link> fest.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open()">+ Kanal</button>
  </div>

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 3" :key="i" class="skeleton" style="height:70px"></div></div>
  <div v-else-if="!channels.length" class="empty" style="margin-top:20px"><div class="big">➤</div>Noch keine Kanäle</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="c in channels" :key="c.id" class="list-row" style="padding:10px 2px" :style="{ opacity: c.enabled ? 1 : .5 }">
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ c.name }}</strong> <span class="badge" style="margin-left:4px">{{ c.type_label }}</span><span v-if="!c.enabled" class="badge" style="margin-left:4px">aus</span></div>
          <div class="meta muted ellipsis mono">{{ target(c) }}</div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="btn sm ghost" :disabled="busy === c.id" @click="test(c)"><span v-if="busy === c.id" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>Test</span></button>
          <button class="icon-btn sm" title="Bearbeiten" @click="open(c)">✎</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(c)">🗑</button>
        </div>
      </div>
    </div>
  </div>

  <Modal v-if="chan" :title="chan.id ? 'Kanal bearbeiten' : 'Neuer Kanal'" size="wide" @close="chan = null">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="chan.name" placeholder="z. B. Technik-Team" /></label>
      <label class="field"><span>Typ</span>
        <select :value="chan.type" :disabled="!!chan.id" @change="setType($event.target.value)">
          <optgroup v-for="[g, list] in groups" :key="g" :label="g"><option v-for="[k, t] in list" :key="k" :value="k">{{ t.label }}</option></optgroup>
        </select></label>
    </div>
    <div v-if="spec.hint" class="muted small">{{ spec.hint }}</div>
    <template v-for="f in spec.fields" :key="f.key">
      <label v-if="f.type === 'bool'" class="row" style="gap:8px"><input v-model="model(f)[f.key]" type="checkbox" style="width:auto" /> {{ f.label }}</label>
      <div v-else-if="f.type === 'users'" class="field"><span>{{ f.label }}</span>
        <div class="row wrap" style="gap:5px">
          <label v-for="u in users" :key="u.id" class="badge link" :class="{ ok: (chan.config.user_ids || []).includes(u.id) }" style="cursor:pointer">
            <input type="checkbox" :checked="(chan.config.user_ids || []).includes(u.id)" style="display:none" @change="toggleUser(u.id)" />
            {{ u.name }} <span class="muted" style="margin-left:3px">{{ u.push ? `${u.push}×` : 'kein Push' }}</span></label>
        </div></div>
      <label v-else class="field"><span>{{ f.label }}</span>
        <select v-if="f.type === 'select'" v-model="model(f)[f.key]"><option v-for="(l, v) in f.options" :key="v" :value="v">{{ l }}</option></select>
        <textarea v-else-if="f.type === 'textarea'" v-model="model(f)[f.key]" class="mono" style="width:100%;min-height:70px"
          :placeholder="f.secret && chan.secret_keys?.includes(f.key) ? 'gesetzt – leer lassen zum Beibehalten' : f.placeholder"></textarea>
        <input v-else v-model="model(f)[f.key]" :type="f.type === 'number' ? 'number' : f.type === 'password' ? 'password' : 'text'" autocomplete="off"
          :placeholder="f.secret && chan.secret_keys?.includes(f.key) ? 'gesetzt – leer lassen zum Beibehalten' : f.placeholder" /></label>
    </template>
    <label class="row" style="gap:8px"><input v-model="chan.enabled" type="checkbox" style="width:auto" /> aktiv</label>
    <template #foot>
      <button class="btn ghost" @click="chan = null">Abbrechen</button>
      <button class="btn" @click="save">Speichern</button>
    </template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
