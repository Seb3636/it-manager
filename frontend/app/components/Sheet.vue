<script setup>
import { nextTick, onMounted, ref } from 'vue'
defineProps({ title: String })
const emit = defineEmits(['close'])
const el = ref(null)
// natives <dialog>: Fokusfalle, Escape und Zurück-Geste (Android) kommen vom Browser
onMounted(() => nextTick(() => el.value?.showModal()))
</script>
<template>
  <dialog ref="el" class="sheet" :aria-label="title" @cancel.prevent="emit('close')" @click.self="emit('close')">
    <div class="sheet-in"><h2>{{ title }}</h2><slot /></div>
  </dialog>
</template>
