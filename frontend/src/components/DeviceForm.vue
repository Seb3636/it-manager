<script setup>
import { onMounted, ref, watch } from 'vue'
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
const form = ref(d ? { name: d.name, address: d.address, kind: d.kind, method: d.method, port: d.port, credential_id: d.credential_id,
  version: d.version, community: '', v3_user: d.v3_user, v3_auth: d.v3_auth || 'SHA', v3_priv: d.v3_priv || 'AES',
  auth_password: '', priv_password: '', tags: [...d.tags], description: d.description, interval: d.interval,
  integration: d.integration || '', sophos_url: d.integration_config?.url || '', sophos_user: d.integration_config?.username || '',
  api_password: '', sophos_verify_tls: !!d.integration_config?.verify_tls, sophos_from_target: null }
  : { name: '', address: '', kind: 'switch', method: 'snmp', port: 161, credential_id: null, version: '2c', community: '',
    v3_user: '', v3_auth: 'SHA', v3_priv: 'AES', auth_password: '', priv_password: '', tags: [], description: '', interval: 60 })
const testResult = ref(null)
const busy = ref('')
const has = k => d?.secret_keys?.includes(k)
const SNMP_KINDS = ['switch', 'router', 'firewall']

onMounted(async () => {
  kinds.value = (await get('/network/meta')).kinds
  if (can('operator')) creds.value = await get('/network/credentials')
  if (!d && creds.value.length) form.value.credential_id = creds.value[0].id
  if (can('admin')) sophosTargets.value = await get('/network/sophos-targets', { silent: true }).catch(() => [])
})
function useTarget(id) {
  const t = sophosTargets.value.find(x => x.id === id)
  form.value.sophos_from_target = id || null
  if (t) { form.value.sophos_url = t.url; form.value.sophos_user = t.username }
}
// sensible default: infrastructure via SNMP, end devices via ping
watch(() => form.value.kind, k => {
  if (d) return
  form.value.method = SNMP_KINDS.includes(k) ? 'snmp' : 'ping'
  form.value.interval = form.value.method === 'ping' ? 30 : 60
})

async function test() {
  busy.value = 'test'
  testResult.value = null
  try { testResult.value = await post(`/network/test${d ? `?device_id=${d.id}` : ''}`, form.value) }
  finally { busy.value = '' }
}
async function save() {
  busy.value = 'save'
  try {
    const r = d ? await put(`/network/devices/${d.id}`, form.value) : await post('/network/devices', form.value)
    toast('Gespeichert', 'success')
    emit('saved', r)
  } finally { busy.value = '' }
}
</script>

<template>
  <Modal :title="d ? 'Gerät bearbeiten' : 'Netzwerkgerät hinzufügen'" size="wide" @close="emit('close')">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="form.name" required placeholder="z.B. Core-Switch EG, Drucker Büro" /></label>
      <label class="field"><span>IP-Adresse / DNS-Name</span><input v-model="form.address" required /></label>
      <label class="field"><span>Gerätetyp</span>
        <select v-model="form.kind"><option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option></select></label>
      <div class="field"><span>Überwachung</span>
        <div class="row" style="padding-top:6px">
          <label class="check"><input v-model="form.method" type="radio" value="snmp" /> SNMP (Ports, VLANs, Traffic)</label>
          <label class="check"><input v-model="form.method" type="radio" value="ping" /> Ping (erreichbar, Antwortzeit)</label>
        </div></div>

      <template v-if="form.method === 'snmp'">
        <label class="field full"><span>SNMP-Zugang</span>
          <select v-model="form.credential_id">
            <option :value="null">Individuell für dieses Gerät</option>
            <option v-for="c in creds" :key="c.id" :value="c.id">{{ c.name }} (v{{ c.version }})</option>
          </select>
          <span class="hint">Profile für viele Geräte mit gleicher Community verwaltest du unter <router-link to="/network-credentials">SNMP-Zugänge</router-link>.</span></label>
        <template v-if="!form.credential_id">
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
        </template>
        <label v-else class="field"><span>Port (UDP)</span><input v-model.number="form.port" type="number" /></label>
      </template>

      <template v-if="form.kind === 'firewall'">
        <label class="field full"><span>Hersteller-Integration</span>
          <select v-model="form.integration"><option value="">keine</option><option value="sophos">Sophos Firewall (SFOS / XGS) – XML-API</option></select></label>
        <template v-if="form.integration === 'sophos'">
          <label v-if="sophosTargets.length" class="field full"><span>API-Zugang übernehmen aus Verteilziel</span>
            <select :value="form.sophos_from_target" @change="useTarget(+$event.target.value)">
              <option :value="0">– manuell eingeben –</option>
              <option v-for="t in sophosTargets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.url }}, {{ t.username }})</option></select></label>
          <template v-if="!form.sophos_from_target">
            <label class="field full"><span>Webadmin-URL (inkl. Port)</span><input v-model="form.sophos_url" class="mono" placeholder="https://192.168.250.254:4444" /></label>
            <label class="field"><span>API-Benutzer</span><input v-model="form.sophos_user" autocomplete="off" /></label>
            <label class="field"><span>Passwort{{ has('api_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.api_password" type="password" autocomplete="new-password" /></label>
            <label class="check full"><input v-model="form.sophos_verify_tls" type="checkbox" /> TLS-Zertifikat prüfen</label>
          </template>
          <p class="hint full">Die XML-API liefert Links, Dienste, VPN und Konfiguration. <strong>CPU/RAM/Disk, Firmware, Lizenzen, HA und Traffic</strong> kommen per SNMP (Sophos-MIB) –
            dafür oben „SNMP“ wählen (v3 empfohlen). Ohne SNMP „Ping“ wählen, dann wird nur die Erreichbarkeit zusätzlich geprüft.</p>
        </template>
      </template>
      <label class="field"><span>Abfrageintervall (Sekunden, min. {{ form.method === 'ping' ? 15 : 30 }})</span><input v-model.number="form.interval" type="number" /></label>
      <label class="field"><span>Tags</span><TagInput v-model="form.tags" /></label>
      <label class="field full"><span>Beschreibung / Standort</span><input v-model="form.description" /></label>
      <div class="full row">
        <button type="button" :disabled="busy === 'test'" @click="test"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button>
        <span v-if="testResult" class="badge ok">✓ {{ testResult.name || 'erreichbar' }}</span>
      </div>
      <p v-if="testResult" class="hint full">{{ testResult.descr }}</p>
      <p class="hint full">{{ form.method === 'snmp'
        ? 'Nur lesender Zugriff (IF-MIB, Q-BRIDGE-, LLDP-, BRIDGE-, POWER-ETHERNET-MIB). SNMP auf dem Gerät aktivieren und die IP dieses Servers erlauben.'
        : 'ICMP-Echo (4 Pakete pro Abfrage). Das Gerät bzw. die Firewall muss Ping erlauben.' }}</p>
    </form>
    <template #foot><button @click="emit('close')">Abbrechen</button><button class="primary" :disabled="busy === 'save'" @click="save">Speichern</button></template>
  </Modal>
</template>
