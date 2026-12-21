<script setup>
defineProps({ modelValue: String, options: Array, label: String })
defineEmits(['update:modelValue'])
</script>
<template>
  <div class="seg" role="group" :aria-label="label">
    <button v-for="[k, l] in options" :key="k" type="button" :aria-pressed="modelValue === k" @click="$emit('update:modelValue', k)">{{ l }}</button>
  </div>
</template>
