<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import Modal from '../components/Modal.vue'

const items = ref([])
const codes = ref([])
const loading = ref(true)
const edit = ref(null)
const help = ref(null)
const extraKey = ref('')
const POPULAR = ['cloudflare', 'hetzner', 'inwx', 'ionos', 'netcup', 'technitium', 'desec', 'ovh', 'route53', 'pdns', 'rfc2136', 'hostingde', 'autodns', 'acmedns']

async function load() { items.value = await get('/dns') }
onMounted(async () => { try { await load(); codes.value = await get('/dns/codes') } finally { loading.value = false } })

const sortedCodes = computed(() => [...POPULAR.filter(c => codes.value.includes(c)), '──', ...codes.value.filter(c => !POPULAR.includes(c))])

function open(p) {
  edit.value = p ? { ...p, env: Object.fromEntries(p.env_keys.map(k => [k, ''])) }
    : { name: '', code: 'cloudflare', env: {}, resolvers: '', propagation_wait: null }
}
watch(() => edit.value?.code, async code => {
  if (!code || code === '──') return
  help.value = await get(`/dns/help/${code}`, { silent: true }).catch(() => null)
  const env = edit.value.env
  help.value?.credentials?.forEach(c => { if (!(c.name in env)) env[c.name] = '' })
})
function addExtra() { if (extraKey.value) edit.value.env[extraKey.value.toUpperCase()] = ''; extraKey.value = '' }
function removeKey(k) { if (edit.value.id && edit.value.env_keys?.includes(k)) edit.value.env[k] = '__delete__'; else delete edit.value.env[k] }
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const d = { ...edit.value }
  try { d.id ? await put(`/dns/${d.id}`, d) : await post('/dns', d); edit.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function remove(p) {
  if (!confirm(`DNS-Provider „${p.name}“ löschen?`)) return
  try { await del(`/dns/${p.id}`); load() } catch {}
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">DNS-Provider</h2>
      <div class="muted small" style="margin-top:2px;max-width:76ch">Zugangsdaten für die ACME DNS-01-Challenge (über lego, {{ codes.length }} Provider). API-Tokens werden verschlüsselt gespeichert.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open()">+ Provider</button>
  </div>

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 2" :key="i" class="skeleton" style="height:70px"></div></div>
  <div v-else-if="!items.length" class="empty" style="margin-top:20px"><div class="big">⚶</div>Noch keine DNS-Provider</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="p in items" :key="p.id" class="list-row" style="padding:10px 2px">
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ p.name }}</strong> <span class="badge" style="margin-left:4px">{{ p.code }}</span></div>
          <div class="meta muted ellipsis mono">{{ p.env_keys.join(', ') }}<template v-if="p.resolvers"> · Resolver {{ p.resolvers }}</template><template v-if="p.propagation_wait"> · Wartezeit {{ p.propagation_wait }}s</template></div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="icon-btn sm" title="Bearbeiten" @click="open(p)">✎</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(p)">🗑</button>
        </div>
      </div>
    </div>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'DNS-Provider bearbeiten' : 'DNS-Provider hinzufügen'" size="wide" @close="edit = null">
    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap:18px">
      <div>
        <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z. B. Cloudflare Firma" /></label>
        <label class="field"><span>Provider</span>
          <select v-model="edit.code"><option v-for="c in sortedCodes" :key="c" :disabled="c === '──'">{{ c }}</option></select></label>
        <div class="field"><span>Zugangsdaten{{ edit.id ? ' (leer = unverändert)' : '' }}</span>
          <template v-for="(v, k) in edit.env" :key="k">
            <div v-if="v !== '__delete__'" class="row" style="flex-wrap:nowrap;gap:6px;margin-bottom:4px">
              <span class="mono small" style="min-width:150px;overflow:hidden;text-overflow:ellipsis">{{ k }}</span>
              <input v-model="edit.env[k]" type="password" autocomplete="off" style="flex:1" :placeholder="edit.env_keys?.includes(k) ? '••• gesetzt' : ''" />
              <button type="button" class="icon-btn sm" @click="removeKey(k)">✕</button>
            </div>
          </template>
          <div class="row" style="flex-wrap:nowrap;gap:6px"><input v-model="extraKey" placeholder="Weitere Variable, z. B. CLOUDFLARE_TTL" class="mono" style="flex:1" />
            <button type="button" class="btn sm ghost" @click="addExtra">+</button></div>
        </div>
        <label class="field"><span>DNS-Resolver für Propagation-Check (leer = global)</span><input v-model="edit.resolvers" placeholder="1.1.1.1:53,9.9.9.9:53" /></label>
        <label class="field"><span>Feste Wartezeit statt Check, Sekunden (optional)</span><input v-model.number="edit.propagation_wait" type="number" /></label>
      </div>
      <div>
        <div class="section-title" style="margin:0 2px 6px">Hilfe zu {{ edit.code }}</div>
        <pre v-if="help" class="code-block" style="max-height:52vh;font-size:11.5px;white-space:pre-wrap">{{ help.text }}</pre>
      </div>
    </div>
    <template #foot><button class="btn ghost" @click="edit = null">Abbrechen</button><button class="btn" @click="save">Speichern</button></template>
  </Modal>
</template>
