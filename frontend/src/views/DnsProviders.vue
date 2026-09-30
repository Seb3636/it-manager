<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, toast } from '../store'

const items = ref([])
const codes = ref([])
const edit = ref(null)
const help = ref(null)
const extraKey = ref('')
const POPULAR = ['cloudflare', 'hetzner', 'inwx', 'ionos', 'netcup', 'technitium', 'desec', 'ovh', 'route53', 'pdns', 'rfc2136', 'hostingde', 'autodns', 'acmedns']

async function load() { items.value = await get('/dns') }
onMounted(async () => { load(); codes.value = await get('/dns/codes') })

const sortedCodes = computed(() => [...POPULAR.filter(c => codes.value.includes(c)), '──', ...codes.value.filter(c => !POPULAR.includes(c))])

function open(p) {
  edit.value = p ? { ...p, env: Object.fromEntries(p.env_keys.map(k => [k, ''])) }
    : { name: '', code: 'cloudflare', env: {}, resolvers: '', propagation_wait: null }
}
watch(() => edit.value?.code, async code => {
  if (!code || code === '──') return
  help.value = await get(`/dns/help/${code}`)
  const env = edit.value.env
  help.value.credentials.forEach(c => { if (!(c.name in env)) env[c.name] = '' })
})
function addExtra() {
  if (extraKey.value) edit.value.env[extraKey.value.toUpperCase()] = ''
  extraKey.value = ''
}
function removeKey(k) {
  if (edit.value.id && edit.value.env_keys?.includes(k)) edit.value.env[k] = '__delete__'
  else delete edit.value.env[k]
}
async function save() {
  const d = { ...edit.value }
  d.id ? await put(`/dns/${d.id}`, d) : await post('/dns', d)
  edit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(p) {
  if (!confirm(`DNS-Provider ${p.name} löschen?`)) return
  await del(`/dns/${p.id}`)
  load()
}
</script>

<template>
  <div class="page-head"><h1>DNS-Provider</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="open()">+ Provider</button></div>
  <p class="muted">Zugangsdaten für die ACME DNS-01 Challenge (über <a href="https://go-acme.github.io/lego/dns/" target="_blank">lego</a>, {{ codes.length }} Provider). API-Tokens werden verschlüsselt gespeichert.</p>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Provider</th><th>Variablen</th><th>Optionen</th><th></th></tr></thead>
      <tr v-for="p in items" :key="p.id">
        <td><strong>{{ p.name }}</strong></td>
        <td><span class="badge">{{ p.code }}</span></td>
        <td><span v-for="k in p.env_keys" :key="k" class="tag mono">{{ k }}</span></td>
        <td class="small muted">{{ p.resolvers ? `Resolver: ${p.resolvers}` : '' }} {{ p.propagation_wait ? `Wartezeit ${p.propagation_wait}s` : '' }}</td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="open(p)">Bearbeiten</button> <button class="sm danger" @click="remove(p)">Löschen</button></td>
      </tr>
      <tr v-if="!items.length"><td colspan="5" class="empty">Noch keine DNS-Provider</td></tr>
    </table>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'DNS-Provider bearbeiten' : 'DNS-Provider hinzufügen'" size="wide" @close="edit = null">
    <div class="grid g2">
      <form class="form" @submit.prevent="save">
        <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z.B. Cloudflare Firma" required /></label>
        <label class="field"><span>Provider</span>
          <select v-model="edit.code"><option v-for="c in sortedCodes" :key="c" :disabled="c === '──'">{{ c }}</option></select></label>
        <div class="field"><span>Zugangsdaten{{ edit.id ? ' (leer = unverändert)' : '' }}</span>
          <div v-for="(v, k) in edit.env" :key="k" class="row" style="flex-wrap:nowrap">
            <template v-if="v !== '__delete__'">
              <span class="mono small" style="min-width:210px">{{ k }}</span>
              <input v-model="edit.env[k]" type="password" autocomplete="off" :placeholder="edit.env_keys?.includes(k) ? '••••••• gesetzt' : ''" />
              <button type="button" class="ghost sm" @click="removeKey(k)">✕</button>
            </template>
          </div>
          <div class="row" style="flex-wrap:nowrap"><input v-model="extraKey" placeholder="Weitere Variable, z.B. CLOUDFLARE_TTL" class="mono" />
            <button type="button" class="sm" @click="addExtra">+</button></div>
        </div>
        <label class="field"><span>DNS-Resolver für Propagation-Check (leer = globale Einstellung)</span><input v-model="edit.resolvers" placeholder="1.1.1.1:53,9.9.9.9:53" /></label>
        <label class="field"><span>Feste Wartezeit statt Propagation-Check, Sekunden (optional)</span><input v-model.number="edit.propagation_wait" type="number" /></label>
      </form>
      <div>
        <h3>Hilfe zu {{ edit.code }}</h3>
        <pre v-if="help" style="max-height:60vh;font-size:11.5px">{{ help.text }}</pre>
      </div>
    </div>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
