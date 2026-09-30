<script setup>
import { ref } from 'vue'
const props = defineProps({ modelValue: Array, placeholder: { type: String, default: 'Tag + Enter' } })
const emit = defineEmits(['update:modelValue'])
const text = ref('')
function add() {
  const v = text.value.trim().replace(/,$/, '')
  if (v && !props.modelValue.includes(v)) emit('update:modelValue', [...props.modelValue, v])
  text.value = ''
}
function remove(t) { emit('update:modelValue', props.modelValue.filter(x => x !== t)) }
</script>

<template>
  <div class="row" style="border:1px solid var(--border);border-radius:6px;padding:4px 6px;background:var(--bg)">
    <span v-for="t in modelValue" :key="t" class="tag" style="cursor:pointer" @click="remove(t)">{{ t }} ✕</span>
    <input v-model="text" :placeholder="placeholder" style="border:none;flex:1;min-width:120px;padding:3px"
      @keydown.enter.prevent="add" @keydown.,.prevent="add" @blur="add" />
  </div>
</template>
