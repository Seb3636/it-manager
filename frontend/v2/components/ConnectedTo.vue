<script setup>
import { onMounted, ref, watch } from 'vue'
import { del, get } from '../api'
import PortLinkEditor from './PortLinkEditor.vue'
import { can } from '../store'
import { kindIcon, speed } from '../../src/utils'

// "Netzwerk-Anschluss": the switch/firewall ports a host or device is plugged into (live port state from the switch).
const props = defineProps({ hostId: Number, deviceId: Number, customerId: Number })
const links = ref([])
const adding = ref(false)

async function load() {
  links.value = props.hostId ? await get(`/hosts/${props.hostId}/links`).catch(() => [])
    : (await get(`/network/devices/${props.deviceId}/links`).catch(() => ({ connected_to: [] }))).connected_to
}
onMounted(load)
watch(() => [props.hostId, props.deviceId], load)
defineExpose({ reload: load })

async function remove(l) {
  if (!confirm(`Zuordnung zu ${l.device.name} · ${l.port} entfernen?`)) return
  await del(`/network/devices/${l.device.id}/links?port=${encodeURIComponent(l.port)}`)
  load()
}
</script>

<template>
  <div class="card" style="margin-bottom:18px">
    <div class="row" style="margin-bottom:10px;align-items:center">
      <h3 style="margin:0;font-size:16px">Netzwerk-Anschluss</h3>
      <div class="grow"></div>
      <button v-if="can('operator')" class="btn sm" @click="adding = true">＋ zuordnen</button>
    </div>
    <div v-if="links.length" class="list">
      <div v-for="l in links" :key="l.id" class="list-row conn-row" style="padding:9px 2px;align-items:flex-start">
        <span class="dot" :class="l.device.status" style="margin-top:6px"></span>
        <div class="grow" style="min-width:0">
          <div class="name-line">{{ kindIcon(l.device.kind) }}
            <router-link :to="`${l.device.link}?port=${encodeURIComponent(l.port)}`">{{ l.device.name }}</router-link>
          </div>
          <div class="port-line small">
            <span class="muted">Port</span> <strong>{{ l.port }}</strong>
            <span v-if="l.nic || l.local_port" class="muted"> ← {{ l.nic || l.local_port }}</span>
          </div>
          <div class="meta link-line">
            <template v-if="l.port_info">
              <span class="badge" :class="l.port_info.oper === 'up' ? 'ok' : l.port_info.admin === 'down' ? '' : 'crit'">{{ l.port_info.oper === 'up' ? 'Link' : 'kein Link' }}</span>
              <span v-if="l.port_info.speed && l.port_info.oper === 'up'" class="small">{{ speed(l.port_info.speed) }}</span>
              <span v-if="l.port_info.pvid" class="small">· VLAN {{ l.port_info.pvid }}</span>
              <span v-if="l.port_info.tagged?.length" class="muted small">+ {{ l.port_info.tagged.join(', ') }}</span>
              <span v-if="l.port_info.zone" class="small">· {{ l.port_info.zone }}</span>
              <span v-if="l.port_info.poe === 'liefert'" class="small">· ⚡ PoE</span>
            </template>
            <span v-if="l.label" class="muted small">· {{ l.label }}</span>
          </div>
        </div>
        <button v-if="can('operator')" class="icon-btn sm" title="Zuordnung entfernen" @click="remove(l)">✕</button>
      </div>
    </div>
    <p v-else class="muted small" style="margin:0">Nicht zugeordnet. Hier oder in der Portliste des Switches festlegen, an welchem Port das Gerät hängt.</p>

    <PortLinkEditor v-if="adding" :customer-id="customerId"
      :fixed="hostId ? { type: 'host', id: hostId } : { type: 'device', id: deviceId }"
      @close="adding = false" @saved="adding = false; load()" />
  </div>
</template>

<style scoped>
/* klar untereinander: Gerätename · Port-Zuordnung · Link-Status – auch auf dem Handy aufgeräumt */
.name-line { font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.port-line { margin-top: 2px; }
.link-line { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; margin-top: 5px; }
</style>
