<script setup>
// Client list helper: link to the existing entry for this IP, or add the client as ping device (prefilled form)
import { computed, onMounted, ref } from 'vue'
import { known, knownKey, loadKnown } from '../known'
import { can } from '../store'
import DeviceForm from './DeviceForm.vue'

const props = defineProps({ name: String, ip: String, probeHostId: Number, source: String, customerId: Number })
const open = ref(false)
const existing = computed(() => props.ip ? known.byIp[knownKey(props.customerId, props.ip)] : null)
onMounted(() => loadKnown())
const prefill = computed(() => ({
  name: props.name || props.ip, address: props.ip, kind: 'other', method: 'ping', interval: 60,
  probe_host_id: props.probeHostId || null, customer_id: props.customerId || null, description: props.source ? `aus ${props.source}` : '',
}))
function saved() { open.value = false; loadKnown(true) }
</script>

<template>
  <router-link v-if="existing" :to="existing.link" class="small nowrap" :title="`${ip} ist bereits angelegt`" @click.stop>→ {{ existing.name }}</router-link>
  <button v-else-if="ip && can('admin')" class="sm nowrap" title="Als Ping-Gerät anlegen (Erreichbarkeit, Antwortzeit, Alarm)" @click.stop="open = true">＋ Ping</button>
  <DeviceForm v-if="open" :prefill="prefill" @close="open = false" @saved="saved" />
</template>
