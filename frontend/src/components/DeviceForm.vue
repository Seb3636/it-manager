<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { get, post, put } from '../api'
import { can, toast } from '../store'
import { DEVICE_ICONS } from '../utils'
import Modal from './Modal.vue'
import TagInput from './TagInput.vue'

const props = defineProps({ device: Object })
const emit = defineEmits(['close', 'saved'])
const d = props.device
const kinds = ref({})
const creds = ref([])
const sophosTargets = ref([])
const testResult = ref(null)
const busy = ref('')
const has = k => d?.secret_keys?.includes(k)
const SNMP_KINDS = ['switch', 'router', 'firewall']

const form = ref({
  name: d?.name ?? '', address: d?.address ?? '', kind: d?.kind ?? 'switch', method: d?.method ?? 'snmp',
  port: d?.port ?? 161, credential_id: d?.credential_id ?? null, version: d?.version ?? '2c', community: '',
  v3_user: d?.v3_user ?? '', v3_auth: d?.v3_auth || 'SHA', v3_priv: d?.v3_priv || 'AES', auth_password: '', priv_password: '',
  tags: d ? [...d.tags] : [], description: d?.description ?? '', interval: d?.interval ?? 60,
  integration: d?.integration || '', sophos_url: d?.integration_config?.url || '', sophos_user: d?.integration_config?.username || '',
  api_password: '', sophos_verify_tls: !!d?.integration_config?.verify_tls, sophos_from_target: null,
})

// "Sophos XGS" is offered as its own type: firewall + Sophos integration
const type = computed({
  get: () => (form.value.integration === 'sophos' ? 'sophos' : form.value.kind),
  set: v => {
    if (v === 'sophos') { form.value.kind = 'firewall'; form.value.integration = 'sophos' }
    else { form.value.kind = v; form.value.integration = '' }
    if (!d) {
      form.value.method = v === 'sophos' || SNMP_KINDS.includes(v) ? 'snmp' : 'ping'
      form.value.interval = form.value.method === 'ping' ? 30 : 60
    }
  },
})
const isSophos = computed(() => form.value.integration === 'sophos')
const apiSource = ref(d?.integration === 'sophos' ? 'keep' : 'target')

onMounted(async () => {
  kinds.value = (await get('/network/meta')).kinds
  if (can('operator')) creds.value = await get('/network/credentials')
  if (!d && creds.value.length) form.value.credential_id = creds.value[0].id
  if (can('admin')) sophosTargets.value = await get('/network/sophos-targets', { silent: true }).catch(() => [])
  if (!d && !sophosTargets.value.length) apiSource.value = 'manual'
})
watch(apiSource, v => { if (v !== 'target') form.value.sophos_from_target = null })
function useTarget(id) {
  const t = sophosTargets.value.find(x => x.id === id)
  form.value.sophos_from_target = t ? id : null
  if (t) { form.value.sophos_url = t.url; form.value.sophos_user = t.username; if (!form.value.address) form.value.address = new URL(t.url).hostname }
}

async function test() {
  busy.value = 'test'
  testResult.value = null
  try { testResult.value = await post(`/network/test${d ? `?device_id=${d.id}` : ''}`, form.value) }
  finally { busy.value = '' }
}
async function save() {
  if (isSophos.value && apiSource.value === 'target' && !form.value.sophos_from_target) return toast('Bitte ein Verteilziel wählen', 'error')
  busy.value = 'save'
  try {
    const r = d ? await put(`/network/devices/${d.id}`, form.value) : await post('/network/devices', form.value)
    toast('Gespeichert', 'success')
    emit('saved', r)
  } finally { busy.value = '' }
}
</script>

<template>
  <Modal :title="d ? `${d.name} bearbeiten` : 'Netzwerkgerät hinzufügen'" size="wide" @close="emit('close')">
    <form class="form" @submit.prevent="save">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="form.name" required placeholder="z.B. Core-Switch EG, Firewall" /></label>
        <label class="field"><span>IP-Adresse / DNS-Name</span><input v-model="form.address" required /></label>
        <label class="field"><span>Gerätetyp</span>
          <select v-model="type">
            <option value="sophos">⛨ Sophos XGS / SFOS Firewall</option>
            <option disabled>──────────</option>
            <option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option>
          </select></label>
        <label class="field"><span>Tags</span><TagInput v-model="form.tags" /></label>
      </div>

      <!-- SOPHOS: API block -->
      <fieldset v-if="isSophos" class="block">
        <legend>1 · Sophos XML-API <span class="muted small">– Interfaces, Dienste, VPN, Routing, Konfiguration, Update-Einstellungen</span></legend>
        <div class="row mb">
          <label v-if="d?.integration === 'sophos'" class="check"><input v-model="apiSource" type="radio" value="keep" /> Aktuellen Zugang behalten</label>
          <label v-if="sophosTargets.length" class="check"><input v-model="apiSource" type="radio" value="target" /> Aus Zertifikats-Verteilziel übernehmen</label>
          <label class="check"><input v-model="apiSource" type="radio" value="manual" /> Manuell eingeben</label>
        </div>
        <div v-if="apiSource === 'keep'" class="small muted">{{ form.sophos_url }} · Benutzer {{ form.sophos_user }} · Passwort {{ has('api_password') ? 'gespeichert' : 'fehlt' }}</div>
        <label v-if="apiSource === 'target'" class="field"><span>Verteilziel</span>
          <select :value="form.sophos_from_target || ''" @change="useTarget(+$event.target.value)">
            <option value="">– wählen –</option>
            <option v-for="t in sophosTargets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.url }}, {{ t.username }})</option></select></label>
        <div v-if="apiSource === 'manual'" class="form two">
          <label class="field full"><span>Webadmin-URL (inkl. Port)</span><input v-model="form.sophos_url" class="mono" placeholder="https://192.168.250.254:4444" /></label>
          <label class="field"><span>API-Benutzer</span><input v-model="form.sophos_user" autocomplete="off" /></label>
          <label class="field"><span>Passwort{{ has('api_password') ? ' (leer = unverändert)' : '' }}</span><input v-model="form.api_password" type="password" autocomplete="new-password" /></label>
          <label class="check full"><input v-model="form.sophos_verify_tls" type="checkbox" /> TLS-Zertifikat der Firewall prüfen</label>
        </div>
        <p class="hint">Auf der Sophos: <em>Backup &amp; firmware → API</em> aktivieren und die IP dieses Servers erlauben.</p>
      </fieldset>

      <!-- Monitoring method (SNMP / ping) -->
      <fieldset class="block">
        <legend>{{ isSophos ? '2 · SNMP (Sophos-MIB)' : 'Überwachung' }}
          <span v-if="isSophos" class="muted small">– Firmware, CPU/RAM/Disk, Lizenzen, HA, Traffic, Update-Check</span></legend>
        <div class="row mb">
          <label class="check"><input v-model="form.method" type="radio" value="snmp" /> SNMP{{ isSophos ? ' (empfohlen)' : ' (Ports, VLANs, Traffic)' }}</label>
          <label class="check"><input v-model="form.method" type="radio" value="ping" /> {{ isSophos ? 'Kein SNMP – nur Erreichbarkeit per Ping' : 'Ping (erreichbar, Antwortzeit)' }}</label>
        </div>
        <template v-if="form.method === 'snmp'">
          <label class="field"><span>SNMP-Zugang</span>
            <select v-model="form.credential_id">
              <option :value="null">Individuell für dieses Gerät</option>
              <option v-for="c in creds" :key="c.id" :value="c.id">{{ c.name }} (v{{ c.version }}{{ c.v3_user ? `, ${c.v3_user}` : '' }})</option>
            </select>
            <span class="hint">Profile verwaltest du unter <router-link to="/network-credentials">SNMP-Zugänge</router-link>.</span></label>
          <div v-if="!form.credential_id" class="form two mt">
            <label class="field"><span>SNMP-Version</span><select v-model="form.version"><option value="2c">v2c (Community)</option><option value="3">v3 (Benutzer, verschlüsselt)</option></select></label>
            <label class="field"><span>Port (UDP)</span><input v-model.number="form.port" type="number" /></label>
            <label v-if="form.version === '2c'" class="field full"><span>Community (nur lesend){{ has('community') ? ' – leer = unverändert' : '' }}</span>
              <input v-model="form.community" type="password" autocomplete="off" :placeholder="has('community') ? '••••••' : 'public'" /></label>
            <template v-else>
              <label class="field"><span>Benutzer</span><input v-model="form.v3_user" autocomplete="off" /></label><span></span>
              <label class="field"><span>Auth-Protokoll</span><select v-model="form.v3_auth"><option>none</option><option>MD5</option><option>SHA</option><option>SHA256</option><option>SHA512</option></select></label>
              <label class="field"><span>Auth-Passwort{{ has('auth_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.auth_password" type="password" autocomplete="new-password" /></label>
              <label class="field"><span>Privacy-Protokoll</span><select v-model="form.v3_priv"><option>none</option><option>DES</option><option>AES</option><option>AES256</option></select></label>
              <label class="field"><span>Privacy-Passwort{{ has('priv_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.priv_password" type="password" autocomplete="new-password" /></label>
            </template>
          </div>
          <p v-if="isSophos" class="hint">Auf der Sophos: <em>Administration → SNMP</em> (Agent + v3-Benutzer) und <em>Gerätezugriff → SNMP</em> für die Zone freigeben.</p>
        </template>
      </fieldset>

      <div class="form two">
        <label class="field"><span>Abfrageintervall (Sekunden, min. {{ form.method === 'ping' ? 15 : 30 }})</span><input v-model.number="form.interval" type="number" /></label>
        <label class="field"><span>Beschreibung / Standort</span><input v-model="form.description" /></label>
      </div>
      <div class="row">
        <button type="button" :disabled="busy === 'test'" @click="test"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button>
        <span v-if="testResult" class="badge ok">✓ {{ testResult.name || 'erreichbar' }}</span>
      </div>
      <p v-if="testResult" class="hint">{{ testResult.descr }}</p>
    </form>
    <template #foot><button @click="emit('close')">Abbrechen</button><button class="primary" :disabled="busy === 'save'" @click="save">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.block { border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 14px 14px; margin: 0; }
.block legend { padding: 0 6px; font-weight: 600; }
</style>
