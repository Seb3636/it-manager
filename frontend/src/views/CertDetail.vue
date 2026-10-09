<script setup>
import CustomerBadge from '../components/CustomerBadge.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import Status from '../components/Status.vue'
import { can, store, toast } from '../store'
import { dt } from '../utils'

const props = defineProps({ id: String })
const router = useRouter()
const cert = ref(null)
const targets = ref([])
const dns = ref([])
const meta = ref({ servers: {}, key_types: [] })
const showLog = ref(false)
const dep = ref(null)
const edit = ref(null)
const busy = ref('')
const pfxPw = ref('')

async function load() { cert.value = await get(`/certificates/${props.id}`) }
onMounted(async () => {
  load()
  targets.value = await get('/targets')
  dns.value = await get('/dns')
  meta.value = await get('/certificates/meta')
})
watch(() => store.certs[props.id], (n) => {
  if (!n || !cert.value) return
  const wasRunning = cert.value.status === 'running'
  Object.assign(cert.value, n)
  if (wasRunning && n.status !== 'running') load()
})

async function issue(force) {
  if (force && !confirm('Zertifikat jetzt neu ausstellen (auch wenn noch nicht fällig)?')) return
  await post(`/certificates/${props.id}/issue?force=${force}`)
  cert.value.status = 'running'
  toast('Anforderung gestartet – das kann durch die DNS-Propagation einige Minuten dauern')
}
async function deployAll() {
  busy.value = 'deploy'
  try {
    const r = await post(`/certificates/${props.id}/deploy`)
    const failed = r.results.filter(x => !x.ok).length
    toast(failed ? `${failed} Verteilung(en) fehlgeschlagen` : 'Alle Verteilungen erfolgreich', failed ? 'error' : 'success')
  } finally { busy.value = ''; load() }
}
async function runDep(d) {
  busy.value = `dep${d.id}`
  try {
    const r = await post(`/deployments/${d.id}/run`)
    toast(r.ok ? `${d.target_name}: OK` : `${d.target_name}: ${r.message}`, r.ok ? 'success' : 'error', r.ok ? 4000 : 12000)
  } finally { busy.value = ''; load() }
}

const target = computed(() => targets.value.find(t => t.id === dep.value?.target_id))
function openDep(d) {
  dep.value = d ? { ...d, options: { ...d.options } } : { target_id: targets.value[0]?.id, options: {}, enabled: true }
}
async function saveDep() {
  const d = dep.value
  cert.value = d.id ? await put(`/deployments/${d.id}`, d) : await post(`/certificates/${props.id}/deployments`, d)
  dep.value = null
  load()
}
async function removeDep(d) {
  if (!confirm(`Verteilung an ${d.target_name} entfernen?`)) return
  await del(`/deployments/${d.id}`)
  load()
}

function openEdit() { edit.value = { ...cert.value, domainsText: cert.value.domains.join('\n') } }
async function saveEdit() {
  const { domainsText, ...d } = edit.value
  d.domains = domainsText.split(/[\s,]+/).filter(Boolean)
  d.email = d.email || null
  await put(`/certificates/${props.id}`, d)
  edit.value = null
  toast('Gespeichert – bei geänderten Domains „Neu ausstellen“ ausführen', 'success')
  load()
}
async function remove() {
  if (!confirm(`Zertifikat ${cert.value.name} inkl. Schlüssel löschen?`)) return
  await del(`/certificates/${props.id}`)
  router.push('/certificates')
}
function dl(fmt) {
  const q = fmt === 'pfx' ? `&password=${encodeURIComponent(pfxPw.value)}` : ''
  location.href = `/api/certificates/${props.id}/download?fmt=${fmt}${q}`
}
</script>

<template>
  <div v-if="cert">
    <div class="page-head">
      <router-link to="/certificates" class="muted">Zertifikate /</router-link>
      <h1>{{ cert.name }} <CustomerBadge :id="cert.customer_id" always /></h1><Status :value="cert.status" />
      <div class="spacer"></div>
      <template v-if="can('operator')">
        <button class="primary" :disabled="cert.status === 'running'" @click="issue(false)">{{ cert.serial ? 'Erneuern falls fällig' : 'Ausstellen' }}</button>
        <button :disabled="cert.status === 'running'" @click="issue(true)">Neu ausstellen</button>
        <button @click="openEdit">Bearbeiten</button>
      </template>
    </div>
    <div v-if="cert.last_error" class="card mb" style="border-color:var(--crit)">
      <strong style="color:var(--crit)">Fehler:</strong> <span class="mono small">{{ cert.last_error }}</span>
      <button class="sm" style="margin-left:8px" @click="showLog = true">Log anzeigen</button>
    </div>
    <div class="grid g2 mb">
      <div class="card">
        <h2>Details</h2>
        <table>
          <tr><td class="muted">Domains</td><td><span v-for="d in cert.domains" :key="d" class="tag mono">{{ d }}</span></td></tr>
          <tr><td class="muted">Gültig</td><td>{{ dt(cert.not_before) }} – {{ dt(cert.not_after) }}
            <strong v-if="cert.days_left != null" :style="{ color: cert.days_left < 14 ? 'var(--crit)' : 'var(--ok)' }"> ({{ cert.days_left }} Tage)</strong></td></tr>
          <tr><td class="muted">Aussteller</td><td>{{ cert.issuer || '–' }} <span class="muted small">via {{ meta.servers[cert.server] || cert.server }}</span></td></tr>
          <tr><td class="muted">Schlüssel</td><td>{{ cert.key_type }}</td></tr>
          <tr><td class="muted">Seriennummer</td><td class="mono small">{{ cert.serial || '–' }}</td></tr>
          <tr v-if="cert.fingerprint"><td class="muted">SHA-256</td><td class="mono small" style="word-break:break-all">{{ cert.fingerprint }}</td></tr>
          <tr><td class="muted">Erneuerung</td><td>{{ cert.auto_renew ? `automatisch bei < ${cert.renew_days} Tagen` : 'manuell' }}{{ cert.auto_deploy ? ', danach Verteilung' : '' }}</td></tr>
          <tr><td class="muted">Letzter Lauf</td><td>{{ dt(cert.last_run) }} <a v-if="cert.last_log" href="#" @click.prevent="showLog = true">Log</a></td></tr>
        </table>
      </div>
      <div class="card">
        <h2>Download</h2>
        <div v-if="cert.serial && can('operator')" class="col">
          <div class="row"><button @click="dl('zip')">ZIP (crt, key, chain, fullchain)</button><button @click="dl('fullchain')">fullchain.pem</button></div>
          <div class="row" style="flex-wrap:nowrap"><input v-model="pfxPw" type="password" placeholder="PFX-Passwort" style="max-width:200px" /><button @click="dl('pfx')">PFX / PKCS#12</button></div>
          <span class="hint">PFX z.B. für Windows/IIS/Exchange</span>
        </div>
        <p v-else class="muted">Noch nicht ausgestellt</p>
        <h2 class="mt">Gefahrenzone</h2>
        <button v-if="can('admin')" class="danger" @click="remove">Zertifikat löschen</button>
      </div>
    </div>

    <div class="card">
      <div class="row between mb">
        <h2 style="margin:0">Verteilung</h2>
        <div v-if="can('operator')" class="row">
          <button :disabled="!cert.deployments.length || busy === 'deploy' || !cert.serial" @click="deployAll"><span v-if="busy === 'deploy'" class="spin"></span>Alle jetzt verteilen</button>
          <button class="primary" :disabled="!targets.length" @click="openDep()">+ Ziel zuordnen</button>
        </div>
      </div>
      <p v-if="!targets.length" class="muted">Zuerst unter <router-link to="/certificates?tab=targets">Verteilziele</router-link> ein Ziel anlegen.</p>
      <div class="table-wrap"><table>
        <thead><tr><th>Ziel</th><th>Optionen</th><th>Status</th><th>Zuletzt</th><th></th></tr></thead>
        <tr v-for="d in cert.deployments" :key="d.id" :style="{ opacity: d.enabled ? 1 : .5 }">
          <td><strong>{{ d.target_name }}</strong> <span class="badge small">{{ d.target_type }}</span></td>
          <td class="small mono">{{ Object.entries(d.options).filter(([, v]) => v !== '' && v != null).map(([k, v]) => `${k}=${v}`).join(' · ') || 'Standard' }}</td>
          <td>
            <Status v-if="d.last_status" :value="d.last_status" />
            <span v-if="d.last_status === 'ok' && d.deployed_serial !== cert.serial" class="badge warn">veraltet</span>
            <span v-if="!d.last_status" class="muted">noch nie</span>
          </td>
          <td class="small muted nowrap" :title="d.last_message">{{ dt(d.last_run) }}</td>
          <td class="right nowrap" v-if="can('operator')">
            <button class="sm" :disabled="busy === `dep${d.id}` || !cert.serial" @click="runDep(d)"><span v-if="busy === `dep${d.id}`" class="spin"></span>Jetzt</button>
            <button class="sm" @click="openDep(d)">Bearbeiten</button>
            <button class="sm danger" @click="removeDep(d)">✕</button>
          </td>
        </tr>
        <tr v-for="d in cert.deployments.filter(x => x.last_status === 'error')" :key="'e' + d.id">
          <td colspan="5"><pre style="color:var(--crit);max-height:160px">{{ d.target_name }}: {{ d.last_message }}</pre></td>
        </tr>
      </table></div>
    </div>

    <Modal v-if="showLog" title="lego-Log" size="xwide" @close="showLog = false"><pre style="max-height:75vh">{{ cert.last_log || 'Kein Log' }}</pre></Modal>

    <Modal v-if="dep" :title="dep.id ? 'Verteilung bearbeiten' : 'Ziel zuordnen'" size="wide" @close="dep = null">
      <form class="form two" @submit.prevent="saveDep">
        <label class="field full"><span>Ziel</span><select v-model="dep.target_id"><option v-for="t in targets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.type }})</option></select></label>
        <template v-if="target?.type === 'sftp'">
          <p class="hint full">Leer = Standard des Ziels ({{ target.config.directory }}/&lt;domain&gt;.*). Nur ausgefüllte Pfade werden geschrieben, wenn Einzelpfade gesetzt sind und kein Verzeichnis.</p>
          <label class="field"><span>Verzeichnis</span><input v-model="dep.options.directory" class="mono" :placeholder="target.config.directory" /></label>
          <label class="field"><span>Dateiname-Basis</span><input v-model="dep.options.filename" class="mono" :placeholder="cert.domains[0].replace('*', 'wildcard')" /></label>
          <label class="field"><span>Pfad Zertifikat</span><input v-model="dep.options.cert_path" class="mono" /></label>
          <label class="field"><span>Pfad Schlüssel</span><input v-model="dep.options.key_path" class="mono" /></label>
          <label class="field"><span>Pfad Fullchain</span><input v-model="dep.options.fullchain_path" class="mono" /></label>
          <label class="field"><span>Pfad Chain</span><input v-model="dep.options.chain_path" class="mono" /></label>
          <label class="field"><span>Pfad Kombi-PEM (key+fullchain, z.B. HAProxy)</span><input v-model="dep.options.pem_path" class="mono" /></label>
          <label class="field"><span>Besitzer</span><input v-model="dep.options.owner" class="mono" :placeholder="target.config.owner" /></label>
          <label class="field full"><span>Post-Befehl (überschreibt Ziel-Standard)</span><input v-model="dep.options.post_command" class="mono" :placeholder="target.config.post_command" /></label>
        </template>
        <template v-if="target?.type === 'sophos'">
          <label class="field"><span>Zertifikatsname auf der Sophos</span><input v-model="dep.options.cert_name" :placeholder="cert.domains[0].replace('*', 'wildcard')" /></label>
          <label class="check"><input v-model="dep.options.upload_ca" type="checkbox" /> Aussteller-CA(s) hochladen</label>
          <p class="hint full">Nicht nötig für Let's Encrypt – die Sophos bringt ISRG Root X1/X2 und alle LE-Zwischenzertifikate mit. Nur für andere CAs aktivieren.</p>
        </template>
        <template v-if="target?.type === 'windows'">
          <p class="hint full">Leer = Standard des Ziels. So lässt sich ein Ziel (ein Server) für mehrere Zertifikate/Sites verwenden.</p>
          <label class="field"><span>IIS-Site</span><input v-model="dep.options.iis_site" :placeholder="target.config.iis_site || '– keine –'" /></label>
          <label class="field"><span>Hostname der Bindung</span><input v-model="dep.options.iis_hostname" :placeholder="target.config.iis_hostname || cert.domains[0]" /></label>
          <label class="field"><span>Ordner für Dateien</span><input v-model="dep.options.directory" class="mono" :placeholder="target.config.directory" /></label>
          <label class="field"><span>Dateiname-Basis</span><input v-model="dep.options.filename" class="mono" :placeholder="cert.domains[0].replace('*', 'wildcard')" /></label>
          <label class="field full"><span>PowerShell danach (überschreibt Ziel-Standard)</span><input v-model="dep.options.post_command" class="mono" :placeholder="target.config.post_command" /></label>
        </template>
        <template v-if="target?.type === 'proxmox'">
          <label class="field"><span>Node(s) (leer = Ziel-Standard)</span><input v-model="dep.options.node" :placeholder="target.config.node" /></label>
        </template>
        <label class="check full"><input v-model="dep.enabled" type="checkbox" /> aktiv</label>
      </form>
      <template #foot><button @click="dep = null">Abbrechen</button><button class="primary" @click="saveDep">Speichern</button></template>
    </Modal>

    <Modal v-if="edit" title="Zertifikat bearbeiten" size="wide" @close="edit = null">
      <form class="form two" @submit.prevent="saveEdit">
        <label class="field full"><span>Domains</span><textarea v-model="edit.domainsText" class="mono" style="min-height:90px"></textarea></label>
        <label class="field"><span>Name</span><input v-model="edit.name" /></label>
        <CustomerSelect v-model="edit.customer_id" />
        <label class="field"><span>DNS-Provider</span><select v-model="edit.dns_provider_id"><option v-for="p in dns" :key="p.id" :value="p.id">{{ p.name }}</option></select></label>
        <label class="field"><span>CA</span><select v-model="edit.server"><option v-for="(l, k) in meta.servers" :key="k" :value="k">{{ l }}</option></select></label>
        <label class="field"><span>Schlüsseltyp</span><select v-model="edit.key_type"><option v-for="k in meta.key_types" :key="k">{{ k }}</option></select></label>
        <label class="field"><span>E-Mail</span><input v-model="edit.email" /></label>
        <label class="field"><span>Erneuern bei &lt; Tagen</span><input v-model.number="edit.renew_days" type="number" /></label>
        <label class="check"><input v-model="edit.auto_renew" type="checkbox" /> Automatisch erneuern</label>
        <label class="check"><input v-model="edit.auto_deploy" type="checkbox" /> Automatisch verteilen</label>
      </form>
      <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="saveEdit">Speichern</button></template>
    </Modal>
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>
