<script setup>
import { onMounted, onUnmounted } from 'vue'
const props = defineProps({ title: String, size: String })
const emit = defineEmits(['close'])
function onKey(e) { if (e.key === 'Escape') emit('close') }
onMounted(() => document.addEventListener('keydown', onKey))
onUnmounted(() => document.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <div class="modal-backdrop" @click.self="emit('close')">
      <div class="modal-card" :style="size === 'wide' ? 'max-width:880px' : size === 'full' ? 'max-width:1100px' : ''">
        <div class="modal-head">
          <h3>{{ title }}</h3>
          <button class="icon-btn" @click="emit('close')">✕</button>
        </div>
        <div class="modal-body"><slot /></div>
        <div v-if="$slots.foot" class="modal-foot"><slot name="foot" /></div>
      </div>
    </div>
  </Teleport>
</template>
