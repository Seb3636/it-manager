<script setup>
import { ref } from 'vue'
import { post, put } from '../api'
import Modal from './Modal.vue'
import TagInput from './TagInput.vue'
import { toast } from '../store'

const props = defineProps({ device: Object })
const emit = defineEmits(['close', 'saved'])
const d = props.device
const form = ref(d ? { name: d.name, address: d.address, port: d.port, version: d.version, community: '', v3_user: d.v3_user,
  v3_auth: d.v3_auth || 'SHA', v3_priv: d.v3_priv || 'AES', auth_password: '', priv_password: '', tags: [...d.tags],
  description: d.description, interval: d.interval }
  : { name: '', address: '', port: 161, version: '2c', community: '', v3_user: '', v3_auth: 'SHA', v3_priv: 'AES',
    auth_password: '', priv_password: '', tags: [], description: '', interval: 60 })
const testResult = ref(null)
const busy = ref('')
const has = k => d?.secret_keys?.includes(k)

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
  <Modal :title="d ? 'Switch bearbeiten' : 'Switch hinzufügen'" size="wide" @close="emit('close')">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="form.name" required placeholder="z.B. Core-Switch EG" /></label>
      <label class="field"><span>IP-Adresse / DNS-Name</span><input v-model="form.address" required /></label>
      <label class="field"><span>SNMP-Version</span><select v-model="form.version"><option value="2c">v2c (Community)</option><option value="3">v3 (Benutzer, verschlüsselt)</option></select></label>
      <label class="field"><span>Port (UDP)</span><input v-model.number="form.port" type="number" /></label>
      <label v-if="form.version === '2c'" class="field full"><span>Community (nur lesend){{ has('community') ? ' – leer = unverändert' : '' }}</span>
        <input v-model="form.community" type="password" autocomplete="off" :placeholder="has('community') ? '••••••' : 'public'" /></label>
      <template v-else>
        <label class="field"><span>Benutzer</span><input v-model="form.v3_user" autocomplete="off" /></label>
        <span></span>
        <label class="field"><span>Auth-Protokoll</span><select v-model="form.v3_auth"><option>none</option><option>MD5</option><option>SHA</option><option>SHA256</option><option>SHA512</option></select></label>
        <label class="field"><span>Auth-Passwort{{ has('auth_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.auth_password" type="password" autocomplete="new-password" /></label>
        <label class="field"><span>Privacy-Protokoll</span><select v-model="form.v3_priv"><option>none</option><option>DES</option><option>AES</option><option>AES256</option></select></label>
        <label class="field"><span>Privacy-Passwort{{ has('priv_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.priv_password" type="password" autocomplete="new-password" /></label>
      </template>
      <label class="field"><span>Abfrageintervall (Sekunden)</span><input v-model.number="form.interval" type="number" min="30" /></label>
      <label class="field"><span>Tags</span><TagInput v-model="form.tags" /></label>
      <label class="field full"><span>Beschreibung / Standort</span><input v-model="form.description" /></label>
      <div class="full row">
        <button type="button" :disabled="busy === 'test'" @click="test"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button>
        <span v-if="testResult" class="badge ok">✓ {{ testResult.name || 'erreichbar' }}</span>
      </div>
      <p v-if="testResult" class="hint full">{{ testResult.descr }}</p>
      <p class="hint full">Es wird nur lesend abgefragt (IF-MIB, Q-BRIDGE-MIB, LLDP-MIB, BRIDGE-MIB, POWER-ETHERNET-MIB). Auf dem Switch SNMP aktivieren und die IP dieses Servers erlauben.</p>
    </form>
    <template #foot><button @click="emit('close')">Abbrechen</button><button class="primary" :disabled="busy === 'save'" @click="save">Speichern</button></template>
  </Modal>
</template>
