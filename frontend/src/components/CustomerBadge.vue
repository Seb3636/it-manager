<script setup>
// customer of an object – only shown while "Alle Kunden" is selected
import { computed } from 'vue'
import { store } from '../store'

const props = defineProps({ id: Number, always: Boolean })
const c = computed(() => store.customers.find(x => x.id === props.id))
</script>

<template>
  <span v-if="c && (always || !store.customer) && store.customers.length > 1" class="badge small cust"
    :style="c.color ? { borderColor: c.color, color: c.color } : null" :title="`Kunde: ${c.name}`">{{ c.short || c.name }}</span>
</template>

<style scoped>
.cust { background: transparent; border: 1px solid var(--border); white-space: nowrap; }
</style>
