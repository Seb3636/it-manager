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
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Kunden durchsuchen …" /></div>
    <button v-if="can('admin')" class="btn sm right" @click="newCustomer">+ Neuer Kunde</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:170px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">◫</div>Keine Kunden</div>

  <div v-else class="grid cards">
    <div v-for="c in shown" :key="c.id ?? c.name" class="ecard link" :style="{ '--tint': c.color || 'var(--accent)' }" @click="pick(c)">
      <div class="head">
        <div class="avatar" :style="{ background: c.color ? `color-mix(in srgb, ${c.color} 22%, transparent)` : '', color: c.color || '' }">{{ initials(c) }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ c.name }}</div>
          <div class="meta ellipsis">{{ c.own ? 'Eigene Umgebung' : c.unassigned ? 'nicht zugeordnet' : (c.short || 'Kunde') }}</div>
        </div>
        <button v-if="can('admin') && typeof c.id === 'number' && !c.unassigned" class="icon-btn sm" title="Bearbeiten" @click.stop="editCustomer(c)">✎</button>
        <span v-if="c.counts?.alerts" class="badge crit">{{ c.counts.alerts }} Alarm{{ c.counts.alerts > 1 ? 'e' : '' }}</span>
      </div>
      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span class="badge" :class="c.counts?.hosts_offline ? 'warn' : ''">▤ {{ c.counts?.hosts || 0 }} Hosts<template v-if="c.counts?.hosts_offline"> · {{ c.counts.hosts_offline }} offline</template></span>
        <span class="badge" :class="c.counts?.devices_offline ? 'warn' : ''">⇄ {{ c.counts?.devices || 0 }}</span>
        <span class="badge">⛨ {{ c.counts?.certs || 0 }}</span>
        <span v-if="c.counts?.docs" class="badge">▦ {{ c.counts.docs }}</span>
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
