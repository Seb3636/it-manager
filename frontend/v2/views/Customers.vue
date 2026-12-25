<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, setCustomer, toast } from '../store'
import Modal from '../components/Modal.vue'

const router = useRouter()
const items = ref([])
const loading = ref(true)
const q = ref('')
const cur = ref(null)       // customer being created/edited
const moveTo = ref(null)    // target id when deleting a non-empty customer

async function load() {
  try { items.value = await get('/customers', { allCustomers: true }) } finally { loading.value = false }
}
onMounted(load)

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return items.value.filter(c => !t || `${c.name} ${c.short || ''}`.toLowerCase().includes(t))
})
function pick(c) { setCustomer(c.unassigned ? null : c.id); router.push('/') }
const initials = c => (c.short || c.name || '?').slice(0, 2).toUpperCase()
const realCustomers = computed(() => items.value.filter(c => typeof c.id === 'number' && !c.unassigned))

function newCustomer() { cur.value = { name: '', short: '', color: '#6366f1', notes: '', own: false, useColor: false }; moveTo.value = null }
function editCustomer(c) { cur.value = { ...c, useColor: !!c.color, color: c.color || '#6366f1' }; moveTo.value = null }
function payload(c) {
  return { name: c.name, short: c.short || null, color: c.useColor ? c.color : null, notes: c.notes || null, own: !!c.own, proxy_client_id: c.proxy_client_id ?? null }
}
async function save() {
  const c = cur.value
  if (!c.name?.trim()) { toast('Name fehlt', 'error'); return }
  try {
    if (c.id) await put(`/customers/${c.id}`, payload(c))
    else await post('/customers', payload(c))
    toast('Gespeichert', 'success'); cur.value = null; load()
  } catch {}
}
const curObjects = computed(() => {
  const n = cur.value?.counts
  return n ? (n.hosts || 0) + (n.devices || 0) + (n.certs || 0) + (n.docs || 0) : 0
})
async function remove() {
  const c = cur.value
  if (curObjects.value && moveTo.value == null) { toast('Bitte Ziel-Kunde für die Objekte wählen', 'error'); return }
  if (!confirm(`Kunde „${c.name}“ löschen?${curObjects.value ? ' Objekte werden verschoben.' : ''}`)) return
  try {
    await del(`/customers/${c.id}${moveTo.value != null ? `?move_to=${moveTo.value}` : ''}`)
    toast('Gelöscht', 'success'); cur.value = null; load()
  } catch {}
}
</script>

<template>
  <div class="toolbar">
    <div class="search"><input v-model="q" placeholder="Kunden durchsuchen …" /></div>
    <button v-if="can('admin')" class="btn sm primary right" @click="newCustomer">+ Kunde</button>
  </div>

  <div v-if="loading" class="skeleton" style="height:260px"></div>
  <div v-else-if="!shown.length" class="empty">Keine Kunden</div>

  <div v-else class="rows" style="--cols:34px minmax(180px, 1.6fr) repeat(4, minmax(70px, .5fr)) minmax(150px, .9fr);--cols-sm:34px minmax(0, 1fr) auto">
    <div class="trow thead"><span></span><span>Name</span><span>Hosts</span><span>Netzwerk</span><span>Zertifikate</span><span>Dokumente</span><span></span></div>
    <div v-for="c in shown" :key="c.id ?? c.name" class="trow link" title="Cockpit auf diesen Kunden filtern" @click="pick(c)">
      <span class="ini" :style="c.color ? { background: `color-mix(in srgb, ${c.color} 22%, transparent)`, color: `color-mix(in srgb, ${c.color} 75%, var(--text))` } : {}">{{ initials(c) }}</span>
      <div>
        <div class="t ellipsis">{{ c.name }}</div>
        <div v-if="c.own || c.unassigned" class="s">{{ c.own ? 'Eigene Umgebung' : 'nicht zugeordnet' }}</div>
      </div>
      <span class="num opt dim">{{ c.counts?.hosts || 0 }}</span>
      <span class="num opt dim">{{ c.counts?.devices || 0 }}</span>
      <span class="num opt dim">{{ c.counts?.certs || 0 }}</span>
      <span class="num opt dim">{{ c.counts?.docs || 0 }}</span>
      <div class="end">
        <span v-if="c.counts?.alerts" class="badge crit">{{ c.counts.alerts }} {{ c.counts.alerts === 1 ? 'Alarm' : 'Alarme' }}</span>
        <button v-if="can('admin') && typeof c.id === 'number' && !c.unassigned" class="btn sm ghost" @click.stop="editCustomer(c)">Bearbeiten</button>
      </div>
    </div>
  </div>

  <Modal v-if="cur" :title="cur.id ? 'Kunde bearbeiten' : 'Neuer Kunde'" @close="cur = null">
    <label class="field"><span>Name</span><input v-model="cur.name" placeholder="Firmenname" /></label>
    <label class="field"><span>Kürzel (max. 16)</span><input v-model="cur.short" maxlength="16" placeholder="z. B. ACME" /></label>
    <div class="field"><span>Farbe</span>
      <label class="row" style="gap:8px"><input type="checkbox" v-model="cur.useColor" style="width:auto" /> eigene Farbe
        <input v-if="cur.useColor" type="color" v-model="cur.color" style="width:46px;height:28px;padding:0;border:none;background:none" /></label>
    </div>
    <label class="field"><span>Notizen</span><textarea v-model="cur.notes" rows="3" style="width:100%;resize:vertical"></textarea></label>
    <label class="row" style="gap:8px"><input type="checkbox" v-model="cur.own" style="width:auto" /> Eigene Umgebung (nur ein Kunde)</label>

    <div v-if="cur.id && curObjects" class="field"><span style="color:var(--crit)">Beim Löschen: {{ curObjects }} Objekte verschieben nach</span>
      <select v-model="moveTo">
        <option :value="null">— bitte wählen —</option>
        <option v-for="c in realCustomers.filter(x => x.id !== cur.id)" :key="c.id" :value="c.id">{{ c.name }}</option>
      </select>
    </div>

    <template #foot>
      <button v-if="cur.id" class="btn ghost" style="margin-right:auto;color:var(--crit)" @click="remove">Löschen</button>
      <button class="btn ghost" @click="cur = null">Abbrechen</button>
      <button class="btn" @click="save">Speichern</button>
    </template>
  </Modal>
</template>

<style scoped>
.ini { width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center; font-size: 12px; font-weight: 700; background: var(--surface-2); }
</style>
