<script setup>
import { onMounted, ref } from 'vue'
import { del, get } from '../api'
import PortLinkEditor from './PortLinkEditor.vue'
import { can } from '../store'
import { DEVICE_ICONS, speed } from '../utils'

// "Angeschlossen an": the switch/firewall ports a host or device is plugged into (live port state from the switch).
const props = defineProps({ hostId: Number, deviceId: Number, customerId: Number })
const links = ref([])
const adding = ref(false)

async function load() {
  links.value = props.hostId ? await get(`/hosts/${props.hostId}/links`)
    : (await get(`/network/devices/${props.deviceId}/links`)).connected_to
}
onMounted(load)
async function remove(l) {
  if (!confirm(`Zuordnung zu ${l.device.name} · ${l.port} entfernen?`)) return
  await del(`/network/devices/${l.device.id}/links?port=${encodeURIComponent(l.port)}`)
  load()
}
</script>

<template>
  <div class="card">
    <div class="row between mb"><h2 style="margin:0">Netzwerk-Anschluss</h2>
      <button v-if="can('operator')" class="sm" @click="adding = true">＋ zuordnen</button></div>
    <table v-if="links.length">
      <tr v-for="l in links" :key="l.id">
        <td class="nowrap"><span class="dot" :class="l.device.status"></span> {{ DEVICE_ICONS[l.device.kind] }}
          <router-link :to="`${l.device.link}?port=${encodeURIComponent(l.port)}`">{{ l.device.name }}</router-link>
          <span class="muted"> · Port</span> <strong>{{ l.port }}</strong>
          <span v-if="l.nic || l.local_port" class="muted small"> ← {{ l.nic || l.local_port }}</span></td>
        <td class="small">
          <template v-if="l.port_info">
            <span class="badge" :class="l.port_info.oper === 'up' ? 'ok' : l.port_info.admin === 'down' ? '' : 'crit'">{{ l.port_info.oper === 'up' ? 'Link' : 'kein Link' }}</span>
            <span v-if="l.port_info.speed && l.port_info.oper === 'up'"> {{ speed(l.port_info.speed) }}</span>
            <span v-if="l.port_info.pvid"> · VLAN {{ l.port_info.pvid }}</span>
            <span v-if="l.port_info.tagged?.length" class="muted"> + {{ l.port_info.tagged.join(', ') }}</span>
            <span v-if="l.port_info.zone"> · {{ l.port_info.zone }}</span>
            <span v-if="l.port_info.poe === 'liefert'"> · ⚡ PoE</span>
          </template>
          <span v-if="l.label" class="muted"> · {{ l.label }}</span></td>
        <td class="right"><button v-if="can('operator')" class="sm ghost" title="Zuordnung entfernen" @click="remove(l)">✕</button></td>
      </tr>
    </table>
    <p v-else class="muted small" style="margin:0">Nicht zugeordnet. Hier oder in der Portliste des Switches festlegen, an welchem Port das Gerät hängt.</p>
    <PortLinkEditor v-if="adding" :customer-id="customerId" :fixed="hostId ? { type: 'host', id: hostId } : { type: 'device', id: deviceId }"
      @close="adding = false" @saved="adding = false; load()" />
  </div>
</template>
