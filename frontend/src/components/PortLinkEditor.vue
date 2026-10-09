<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, put } from '../api'
import Modal from './Modal.vue'
import { DEVICE_ICONS } from '../utils'
import { toast } from '../store'

// Edit what is plugged into a port. Opened from a switch/firewall port (deviceId + port given) or from the
// connected host/device (fixed = { type, id }) – then the switch and its port are chosen here.
const props = defineProps({
  deviceId: Number, port: String, current: Object, lldp: Object,
  fixed: Object, // { type: 'host'|'device', id }
  customerId: Number, // only hosts/devices of this customer are offered
})
const emit = defineEmits(['close', 'saved'])
const cand = ref({ hosts: [], devices: [] })
const f = ref({ device_id: props.deviceId || null, port: props.port || '', type: 'host', target_id: null, target_port: '', label: '' })
const busy = ref(false)

onMounted(async () => {
  cand.value = await get(`/port-links/candidates${props.customerId ? `?customer=${props.customerId}` : ''}`)
  const c = props.current
  if (props.fixed) {
    f.value.type = props.fixed.type
    f.value.target_id = props.fixed.id
  } else if (c) {
    f.value.type = c.target.type
    f.value.target_id = c.target.id ?? null
    f.value.target_port = c.target.port || ''
    f.value.label = c.label || (c.target.type === 'other' ? c.target.name : '')
  } else if (props.lldp) {
    // suggestion from LLDP: a known device with that system name, its port
    const n = (props.lldp.sys_name || '').toLowerCase().split('.')[0]
    const d = cand.value.devices.find(x => [x.name, x.sys_name].filter(Boolean).some(s => s.toLowerCase().split('.')[0] === n))
    const h = !d && cand.value.hosts.find(x => x.name.toLowerCase().split('.')[0] === n)
    if (d) { f.value.type = 'device'; f.value.target_id = d.id; f.value.target_port = d.ports.includes(props.lldp.port_id) ? props.lldp.port_id : '' }
    else if (h) { f.value.type = 'host'; f.value.target_id = h.id }
  }
})

const switches = computed(() => cand.value.devices.filter(d => d.ports.length && !(props.fixed?.type === 'device' && d.id === props.fixed.id)))
const switchDev = computed(() => cand.value.devices.find(d => d.id === f.value.device_id))
const portsOfSwitch = computed(() => switchDev.value?.ports || [])
// dropdown entries: active ports highlighted (● green, bold), no link (○ grey), occupied ports named
const fmtSpeed = v => !v ? '' : v >= 1000 ? `${+(v / 1000).toFixed(1)}G` : `${v}M`
function portLabel(dev, p) {
  const st = dev?.port_state?.[p]
  if (!st) return p
  const parts = [st.up ? fmtSpeed(st.speed) || 'aktiv' : st.admin_down ? 'deaktiviert' : 'kein Link']
  if (st.alias && st.alias !== p) parts.push(st.alias)
  if (st.poe === 'liefert') parts.push('PoE')
  return `${st.up ? '●' : '○'} ${p} · ${parts.join(' · ')}${st.taken ? ` → belegt: ${st.taken}` : ''}`
}
function portStyle(dev, p) {
  const st = dev?.port_state?.[p]
  if (!st) return {}
  return st.up ? { color: '#16a34a', fontWeight: 600 } : { color: '#8b98a8' }
}
const activeCount = dev => Object.values(dev?.port_state || {}).filter(s => s.up).length
const targetDevice = computed(() => cand.value.devices.find(d => d.id === f.value.target_id))
const otherDevices = computed(() => cand.value.devices.filter(d => d.id !== f.value.device_id))
const suggestion = computed(() => props.lldp && !props.current
  ? `LLDP meldet: ${props.lldp.sys_name || props.lldp.chassis} · Port ${props.lldp.port_id}` : '')

async function save() {
  if (!f.value.device_id || !f.value.port) return toast('Switch/Firewall und Port wählen', 'error')
  busy.value = true
  try {
    const r = await put(`/network/devices/${f.value.device_id}/links`, {
      port: f.value.port, target_type: f.value.type, target_id: f.value.type === 'other' ? null : f.value.target_id,
      target_port: f.value.type === 'other' ? null : f.value.target_port || null, label: f.value.label || null })
    emit('saved', r)
  } finally { busy.value = false }
}
async function remove() {
  if (!confirm(`Zuordnung von Port ${f.value.port} entfernen?`)) return
  emit('saved', await del(`/network/devices/${f.value.device_id}/links?port=${encodeURIComponent(f.value.port)}`))
}
</script>

<template>
  <Modal :title="fixed ? 'Netzwerk-Anschluss zuordnen' : `Port ${port} – angeschlossen`" @close="emit('close')">
    <form class="form" @submit.prevent="save">
      <template v-if="fixed">
        <label class="field"><span>Switch / Firewall</span>
          <select v-model="f.device_id" required><option :value="null" disabled>– wählen –</option>
            <option v-for="d in switches" :key="d.id" :value="d.id">{{ DEVICE_ICONS[d.kind] }} {{ d.name }} ({{ d.address }})</option></select></label>
        <label class="field"><span>Port</span>
          <select v-model="f.port" required :disabled="!f.device_id"><option value="" disabled>– wählen –</option>
            <option v-for="p in portsOfSwitch" :key="p" :value="p" :style="portStyle(switchDev, p)">{{ portLabel(switchDev, p) }}</option></select>
          <span v-if="switchDev" class="hint">● aktiv ({{ activeCount(switchDev) }} von {{ portsOfSwitch.length }}) · ○ kein Link – Stand der letzten Abfrage</span></label>
        <span v-if="!switches.length" class="hint">Noch kein Switch/Firewall mit abgefragten Ports vorhanden (SNMP oder Sophos-API).</span>
      </template>
      <template v-else>
        <p v-if="suggestion" class="hint" style="margin:0;color:var(--info)">ℹ {{ suggestion }}</p>
        <div class="field"><span>Angeschlossen ist</span>
          <div class="row">
            <label class="check"><input v-model="f.type" type="radio" value="host" /> Host</label>
            <label class="check"><input v-model="f.type" type="radio" value="device" /> Netzwerkgerät</label>
            <label class="check"><input v-model="f.type" type="radio" value="other" /> Sonstiges</label>
          </div></div>
        <label v-if="f.type === 'host'" class="field"><span>Host</span>
          <select v-model="f.target_id" required><option :value="null" disabled>– wählen –</option>
            <option v-for="h in cand.hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
        <label v-if="f.type === 'device'" class="field"><span>Gerät</span>
          <select v-model="f.target_id" required @change="f.target_port = ''"><option :value="null" disabled>– wählen –</option>
            <option v-for="d in otherDevices" :key="d.id" :value="d.id">{{ DEVICE_ICONS[d.kind] }} {{ d.name }} ({{ d.address }})</option></select></label>
      </template>
      <label v-if="f.type === 'device' && targetDevice?.ports.length" class="field"><span>Port am Gerät (Uplink, optional)</span>
        <select v-model="f.target_port"><option value="">– keiner / unbekannt –</option>
          <option v-for="p in targetDevice.ports" :key="p" :value="p" :style="portStyle(targetDevice, p)">{{ portLabel(targetDevice, p) }}</option></select>
        <span class="hint">● aktiv ({{ activeCount(targetDevice) }} von {{ targetDevice.ports.length }}) · ○ kein Link. Mit Port ist die Verbindung auch in der Portliste des anderen Geräts zu sehen.</span></label>
      <label v-if="f.type === 'host'" class="field"><span>Netzwerkkarte am Host (optional)</span>
        <input v-model="f.target_port" placeholder="z.B. eno1, eth0, bond0" /></label>
      <label class="field"><span>{{ f.type === 'other' ? 'Was ist angeschlossen?' : 'Notiz (optional)' }}</span>
        <input v-model="f.label" :required="f.type === 'other'" :placeholder="f.type === 'other' ? 'z.B. Drucker Empfang, Dose 2.14, WLAN-AP Flur' : 'z.B. Patchfeld B/12'" /></label>
    </form>
    <template #foot>
      <button v-if="current && !fixed" class="danger" style="margin-right:auto" @click="remove">Zuordnung entfernen</button>
      <button @click="emit('close')">Abbrechen</button>
      <button class="primary" :disabled="busy" @click="save">Speichern</button>
    </template>
  </Modal>
</template>
