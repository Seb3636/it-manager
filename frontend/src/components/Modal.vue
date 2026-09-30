<script setup>
defineProps({ title: String, size: { type: String, default: '' } })
const emit = defineEmits(['close'])
</script>

<template>
  <Teleport to="body">
    <div class="modal-bg" @mousedown.self="emit('close')">
      <div class="modal" :class="size">
        <div class="modal-head">
          <h2>{{ title }}</h2>
          <button class="ghost" @click="emit('close')">✕</button>
        </div>
        <div class="modal-body"><slot /></div>
        <div v-if="$slots.foot" class="modal-foot"><slot name="foot" /></div>
      </div>
    </div>
  </Teleport>
</template>
