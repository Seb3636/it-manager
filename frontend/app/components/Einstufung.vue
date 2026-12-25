<script setup>
defineProps({ p: Object })
</script>
<template><b v-if="p.level" :class="p.tone">{{ p.level }}</b><span v-if="p.kind">{{ p.kind }}</span></template>
<style scoped>
b { font-weight: 600; display: inline-block; } b::first-letter { text-transform: uppercase; }
.high { color: var(--crit); } .mid { color: var(--warn); }
</style>
