<script setup>
// "Kunde" field for forms: preselects the customer chosen in the header (or the own company) for new objects
import { onMounted } from 'vue'
import { store } from '../store'

const model = defineModel({ type: [Number, null] })
const props = defineProps({ label: { type: String, default: 'Kunde' }, isNew: Boolean })
onMounted(() => {
  if (props.isNew && !model.value) model.value = store.customer || store.customers.find(c => c.own)?.id || store.customers[0]?.id || null
})
</script>

<template>
  <label v-if="store.customers.length" class="field"><span>{{ label }}</span>
    <select v-model="model">
      <option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option>
    </select>
  </label>
</template>
