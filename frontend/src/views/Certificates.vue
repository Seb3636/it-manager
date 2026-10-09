<script setup>
import CustomerBadge from '../components/CustomerBadge.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get, post } from '../api'
import Modal from '../components/Modal.vue'
import Status from '../components/Status.vue'
import { can, store, toast } from '../store'
import { dt } from '../utils'

const router = useRouter()
const dns = ref([])
const meta = ref({ servers: {}, key_types: [] })
const edit = ref(null)

async function load() {
  const certs = await get('/certificates')
  store.certs = Object.fromEntries(certs.map(c => [c.id, c]))
}
onMounted(async () => { load(); dns.value = await get('/dns'); meta.value = await get('/certificates/meta') })
const certs = computed(() => Object.values(store.certs).sort((a, b) => a.name.localeCompare(b.name)))

function open() {
  edit.value = { name: '', domainsText: '', dns_provider_id: dns.value[0]?.id, key_type: 'EC256', server: 'letsencrypt',
    email: '', auto_renew: true, auto_deploy: true, renew_days: 30 }
}
async function save() {
  const { domainsText, ...d } = edit.value
  d.domains = domainsText.split(/[\s,]+/).filter(Boolean)
  if (!d.name) d.name = d.domains[0]
  d.email = d.email || null
  const c = await post('/certificates', d)
  edit.value = null
  toast('Zertifikat wird angefordert…')
  router.push(`/certificates/${c.id}`)
}
function daysColor(d) { return d == null ? '' : d < 14 ? 'var(--crit)' : d < 30 ? 'var(--warn)' : 'var(--ok)' }
</script>

<template>
  <div class="page-head"><h1>Zertifikate</h1><div class="spacer"></div>
    <button v-if="can('operator')" class="primary" @click="open">+ Zertifikat</button></div>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Domains</th><th>Status</th><th>Gültig bis</th><th>Rest</th><th>Verteilung</th><th>Aussteller</th></tr></thead>
      <tr v-for="c in certs" :key="c.id" class="click" @click="$router.push(`/certificates/${c.id}`)">
        <td><strong>{{ c.name }}</strong> <CustomerBadge :id="c.customer_id" /></td>
        <td class="small">{{ c.domains.join(', ') }}</td>
        <td><Status :value="c.status" /></td>
        <td class="small nowrap">{{ dt(c.not_after) }}</td>
        <td class="nowrap" :style="{ color: daysColor(c.days_left) }">{{ c.days_left != null ? `${c.days_left} T` : '–' }}</td>
        <td><span v-for="d in c.deployments" :key="d.id" class="badge" :class="d.last_status === 'ok' ? (d.deployed_serial === c.serial ? 'ok' : 'warn') : d.last_status ? 'crit' : ''"
          style="margin-right:4px" :title="d.last_message">{{ d.target_name }}</span></td>
        <td class="small muted">{{ c.issuer }}</td>
      </tr>
      <tr v-if="!certs.length"><td colspan="7" class="empty">Noch keine Zertifikate</td></tr>
    </table>
  </div>

  <Modal v-if="edit" title="Neues Zertifikat" size="wide" @close="edit = null">
    <div v-if="!dns.length" class="card">Zuerst einen <router-link to="/certificates?tab=dns">DNS-Provider</router-link> anlegen.</div>
    <form v-else class="form two" @submit.prevent="save">
      <label class="field full"><span>Domains (eine pro Zeile oder kommagetrennt, Wildcards erlaubt)</span>
        <textarea v-model="edit.domainsText" placeholder="example.com&#10;*.example.com" style="min-height:90px" class="mono"></textarea></label>
      <label class="field"><span>Name (optional)</span><input v-model="edit.name" /></label>
      <CustomerSelect v-model="edit.customer_id" is-new />
      <label class="field"><span>DNS-Provider</span><select v-model="edit.dns_provider_id"><option v-for="p in dns" :key="p.id" :value="p.id">{{ p.name }} ({{ p.code }})</option></select></label>
      <label class="field"><span>CA</span><select v-model="edit.server"><option v-for="(l, k) in meta.servers" :key="k" :value="k">{{ l }}</option></select></label>
      <label class="field"><span>Schlüsseltyp</span><select v-model="edit.key_type"><option v-for="k in meta.key_types" :key="k">{{ k }}</option></select>
        <span class="hint">Sophos/ältere Systeme: RSA2048 empfohlen</span></label>
      <label class="field"><span>E-Mail (leer = globale Einstellung)</span><input v-model="edit.email" type="email" /></label>
      <label class="field"><span>Erneuern wenn Restlaufzeit &lt; Tage</span><input v-model.number="edit.renew_days" type="number" /></label>
      <label class="check"><input v-model="edit.auto_renew" type="checkbox" /> Automatisch erneuern</label>
      <label class="check"><input v-model="edit.auto_deploy" type="checkbox" /> Nach Erneuerung automatisch verteilen</label>
      <p class="hint full">Tipp: Zum Testen zuerst „Let's Encrypt (Staging)“ verwenden, um Rate-Limits zu vermeiden.</p>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" :disabled="!dns.length || !edit.domainsText" @click="save">Anfordern</button></template>
  </Modal>
</template>
