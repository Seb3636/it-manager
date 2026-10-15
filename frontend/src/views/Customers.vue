<script setup>
// Customers: status per customer (click = select it in the header), create/edit/delete, assign objects
import { byIp } from '../utils'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, loadCustomers, setCustomer, store, toast } from '../store'

const router = useRouter()
const list = ref([])
const edit = ref(null)
const remove = ref(null)
const assign = ref(null)
const COLORS = ['', '#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#14b8a6', '#64748b']

async function load() { list.value = await get('/customers', { allCustomers: true }) }
onMounted(load)
const customers = computed(() => list.value.filter(c => !c.unassigned))
const unassigned = computed(() => list.value.find(c => c.unassigned))

function open(c) {
  setCustomer(c.id)
  router.push('/')
}
const proxyHosts = ref([])
async function openEdit(c) {
  edit.value = c ? { ...c } : { name: '', short: '', color: '', notes: '', own: !customers.value.length }
  proxyHosts.value = []
  if (c?.id) {
    const hosts = await get('/hosts', { allCustomers: true }).catch(() => [])
    proxyHosts.value = hosts.filter(h => h.customer_id === c.id && h.transport === 'agent' && !h.monitor_only)
  }
}
async function save() {
  const c = edit.value
  c.id ? await put(`/customers/${c.id}`, c) : await post('/customers', c)
  edit.value = null
  toast('Gespeichert', 'success')
  await Promise.all([load(), loadCustomers()])
}
function askRemove(c) {
  const n = c.counts.hosts + c.counts.devices + c.counts.certs + (c.counts.docs || 0)
  remove.value = { c, n, move_to: n ? customers.value.find(x => x.id !== c.id)?.id : null }
}
async function doRemove() {
  const { c, move_to } = remove.value
  await del(`/customers/${c.id}${move_to ? `?move_to=${move_to}` : ''}`)
  remove.value = null
  if (store.customer === c.id) setCustomer(null)
  toast(`Kunde „${c.name}“ gelöscht`, 'success')
  await Promise.all([load(), loadCustomers()])
}

// assignment: all hosts/devices/certificates of all customers, the chosen ones move to the target customer
async function openAssign(c) {
  const [hosts, devices, certs] = await Promise.all([get('/hosts', { allCustomers: true }), get('/network/devices', { allCustomers: true }),
    get('/certificates', { allCustomers: true })])
  assign.value = { c, filter: '', onlyOther: true, sel: new Set(),
    items: [...hosts.map(h => ({ key: `hosts:${h.id}`, type: 'Host', name: h.name, address: h.address, customer_id: h.customer_id })),
      ...devices.filter(d => !d.host_id).map(d => ({ key: `devices:${d.id}`, type: 'Gerät', name: d.name, address: d.address, customer_id: d.customer_id })),
      ...certs.map(x => ({ key: `certs:${x.id}`, type: 'Zertifikat', name: x.name, address: (x.domains || []).join(', '), customer_id: x.customer_id }))] }
}
const assignRows = computed(() => {
  const a = assign.value
  if (!a) return []
  const f = a.filter.toLowerCase()
  return a.items.filter(i => (!a.onlyOther || i.customer_id !== a.c.id) && (!f || `${i.name} ${i.address} ${i.type}`.toLowerCase().includes(f)))
    .sort(byIp())
})
const custName = id => customers.value.find(c => c.id === id)?.name || '–'
function toggle(key) { const s = assign.value.sel; s.has(key) ? s.delete(key) : s.add(key) }
function toggleAll() {
  const s = assign.value.sel
  const all = assignRows.value.every(r => s.has(r.key))
  for (const r of assignRows.value) all ? s.delete(r.key) : s.add(r.key)
}
async function doAssign() {
  const body = { hosts: [], devices: [], certs: [] }
  for (const k of assign.value.sel) { const [t, id] = k.split(':'); body[t].push(+id) }
  const r = await post(`/customers/${assign.value.c.id}/assign`, body)
  toast(`${r.count} Objekte → ${assign.value.c.name}`, 'success')
  assign.value = null
  load()
}
</script>

<template>
  <div class="page-head"><h1>Kunden</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="openEdit()">+ Kunde</button></div>
  <p class="muted">Ein Klick auf einen Kunden wählt ihn oben im Menü aus – Dashboard, Hosts, Netzwerkgeräte, Zertifikate und Alarme zeigen
    dann nur noch seine Objekte. Neue Objekte gehören automatisch zum ausgewählten Kunden.</p>

  <div class="grid g3">
    <div v-for="c in customers" :key="c.id" class="card cust click" :class="{ active: store.customer === c.id }"
      :style="c.color ? { borderLeft: `4px solid ${c.color}` } : null" @click="open(c)">
      <div class="row">
        <h2 style="margin:0">{{ c.name }}</h2>
        <span v-if="c.short" class="badge small">{{ c.short }}</span>
        <span v-if="c.own" class="badge small" title="Eigene Firma – Standard für neue Objekte">eigen</span>
        <div class="spacer"></div>
        <span v-if="c.counts.alerts" class="badge crit" title="Offene Alarme">⚠ {{ c.counts.alerts }}</span>
        <span v-else class="badge ok">OK</span>
      </div>
      <div class="nums mt">
        <div><div class="value">{{ c.counts.hosts }}</div><div class="label">Hosts</div>
          <div v-if="c.counts.hosts_offline" class="small" style="color:var(--crit)">{{ c.counts.hosts_offline }} offline</div></div>
        <div><div class="value">{{ c.counts.devices }}</div><div class="label">Netzwerkgeräte</div>
          <div v-if="c.counts.devices_offline" class="small" style="color:var(--crit)">{{ c.counts.devices_offline }} offline</div></div>
        <div><div class="value">{{ c.counts.certs }}</div><div class="label">Zertifikate</div></div>
        <div><div class="value">{{ c.counts.docs || 0 }}</div><div class="label">Dokumente</div></div>
      </div>
      <p v-if="c.notes" class="muted small mt" style="white-space:pre-line">{{ c.notes }}</p>
      <div v-if="can('admin')" class="row mt" @click.stop>
        <button class="sm" @click="openEdit(c)">Bearbeiten</button>
        <button class="sm" @click="openAssign(c)">Objekte zuordnen</button>
        <div class="spacer"></div>
        <button class="sm danger" @click="askRemove(c)">✕</button>
      </div>
    </div>
    <div v-if="unassigned && can('admin')" class="card" style="border-style:dashed">
      <h2 style="margin:0">Ohne Kunde</h2>
      <p class="muted small">{{ unassigned.counts.hosts }} Hosts · {{ unassigned.counts.devices }} Geräte · {{ unassigned.counts.certs }} Zertifikate –
        nur unter „Alle Kunden“ sichtbar. Über „Objekte zuordnen“ einem Kunden zuweisen.</p>
    </div>
  </div>
  <div v-if="!customers.length" class="card empty">Noch keine Kunden angelegt.</div>

  <Modal v-if="edit" :title="edit.id ? 'Kunde bearbeiten' : 'Neuer Kunde'" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
        <label class="field"><span>Kürzel (optional, in Listen)</span><input v-model="edit.short" maxlength="16" placeholder="z.B. EH" /></label>
      </div>
      <div class="field"><span>Farbe</span>
        <div class="row"><button v-for="col in COLORS" :key="col" type="button" class="swatch" :class="{ on: (edit.color || '') === col }"
          :style="{ background: col || 'transparent' }" :title="col || 'keine'" @click="edit.color = col">{{ col ? '' : '–' }}</button></div></div>
      <label class="field"><span>Notizen</span><textarea v-model="edit.notes" rows="3" placeholder="Ansprechpartner, Adresse, Vertrag …"></textarea></label>
      <label v-if="edit.id" class="field"><span>Standard-Client für den virtuellen Browser</span>
        <select v-model="edit.proxy_client_id">
          <option :value="null">– keiner –</option>
          <option v-for="h in proxyHosts" :key="h.id" :value="h.id">{{ h.name }}</option>
        </select>
        <small class="muted">Netz-Standpunkt, über dessen Agent Geräte-Weboberflächen dieses Kunden geöffnet werden.</small>
      </label>
      <label class="check"><input v-model="edit.own" type="checkbox" /> Eigene Firma (Standard für neue Objekte, wenn oben „Alle Kunden“ gewählt ist)</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>

  <Modal v-if="remove" :title="`Kunde „${remove.c.name}“ löschen`" @close="remove = null">
    <p v-if="!remove.n">Dem Kunden ist nichts zugeordnet.</p>
    <template v-else>
      <p>Dem Kunden sind noch {{ remove.n }} Objekte zugeordnet (Hosts, Geräte, Zertifikate, Dokumente, Registrierungs-Token). Sie werden verschoben zu:</p>
      <select v-model="remove.move_to"><option v-for="c in customers.filter(x => x.id !== remove.c.id)" :key="c.id" :value="c.id">{{ c.name }}</option></select>
    </template>
    <p class="hint">Benutzer, die nur diesen Kunden sehen durften, verlieren den Zugriff darauf (sie sehen danach den Ziel-Kunden bzw. nichts).</p>
    <template #foot><button @click="remove = null">Abbrechen</button>
      <button class="danger" :disabled="remove.n && !remove.move_to" @click="doRemove">Löschen</button></template>
  </Modal>

  <Modal v-if="assign" :title="`Objekte zu „${assign.c.name}“ verschieben`" size="wide" @close="assign = null">
    <div class="row mb">
      <input v-model="assign.filter" placeholder="Filter: Name, Adresse, Typ" style="max-width:280px" />
      <label class="check small"><input v-model="assign.onlyOther" type="checkbox" /> nur Objekte anderer Kunden</label>
      <div class="spacer"></div><span class="muted small">{{ assign.sel.size }} ausgewählt</span>
    </div>
    <div class="table-wrap" style="max-height:55vh;overflow:auto"><table class="small">
      <thead><tr><th><input type="checkbox" :checked="assignRows.length && assignRows.every(r => assign.sel.has(r.key))" @change="toggleAll" /></th>
        <th>Typ</th><th>Name</th><th>Adresse</th><th>Kunde jetzt</th></tr></thead>
      <tr v-for="r in assignRows" :key="r.key" class="click" @click="toggle(r.key)">
        <td><input type="checkbox" :checked="assign.sel.has(r.key)" @click.stop="toggle(r.key)" /></td>
        <td>{{ r.type }}</td><td><strong>{{ r.name }}</strong></td><td class="mono">{{ r.address }}</td><td>{{ custName(r.customer_id) }}</td>
      </tr>
      <tr v-if="!assignRows.length"><td colspan="5" class="empty">Nichts gefunden</td></tr>
    </table></div>
    <p class="hint">Geräte, die zu einem Host gehören (z.B. Proxmox-API), wandern mit dem Host mit.</p>
    <template #foot><button @click="assign = null">Abbrechen</button>
      <button class="primary" :disabled="!assign.sel.size" @click="doAssign">{{ assign.sel.size }} verschieben</button></template>
  </Modal>
</template>

<style scoped>
.cust.active { box-shadow: 0 0 0 2px var(--accent); }
.nums { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.nums .value { font-size: 22px; font-weight: 600; }
.nums .label { color: var(--muted); font-size: 12px; }
.swatch { width: 28px; height: 28px; padding: 0; border-radius: 50%; border: 2px solid var(--border); }
.swatch.on { border-color: var(--text); }
</style>
