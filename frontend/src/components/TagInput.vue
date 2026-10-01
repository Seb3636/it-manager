<script setup>
import { computed, onMounted, ref } from 'vue'
import { get } from '../api'
import Tag from './Tag.vue'
import { TAG_META } from '../utils'

// Tags with suggestions: existing tags of hosts and network devices are offered on focus and filtered while typing.
const props = defineProps({ modelValue: Array, placeholder: { type: String, default: 'Tag + Enter' }, suggestions: Array })
const emit = defineEmits(['update:modelValue'])
const text = ref('')
const open = ref(false)
const active = ref(0)
const navigated = ref(false) // arrow keys used -> Enter takes the highlighted suggestion
const known = ref([])

onMounted(async () => {
  if (props.suggestions) return
  const [hosts, devs] = await Promise.all([get('/hosts', { silent: true }).catch(() => []),
    get('/network/devices', { silent: true }).catch(() => [])])
  known.value = [...new Set([...hosts, ...devs].flatMap(x => x.tags || []))]
})
const pool = computed(() => props.suggestions || [...new Set([...known.value, ...Object.keys(TAG_META)])])
const matches = computed(() => {
  const q = text.value.trim().toLowerCase()
  const rest = pool.value.filter(t => !props.modelValue.includes(t))
  // prefix matches first, then other matches
  const by = (a, b) => a.localeCompare(b)
  return [...rest.filter(t => t.toLowerCase().startsWith(q)).sort(by),
    ...rest.filter(t => q && !t.toLowerCase().startsWith(q) && t.toLowerCase().includes(q)).sort(by)].slice(0, 12)
})
const showList = computed(() => open.value && matches.value.length > 0)

function addValue(v) {
  v = (v || '').trim().replace(/,$/, '')
  if (v && !props.modelValue.includes(v)) emit('update:modelValue', [...props.modelValue, v])
  text.value = ''
  active.value = 0
  navigated.value = false
}
function onEnter() {
  // Enter: highlighted suggestion if chosen with the arrow keys (or typed exactly), otherwise the typed text as new tag
  const typed = text.value.trim()
  const exact = matches.value.find(t => t.toLowerCase() === typed.toLowerCase())
  if (showList.value && navigated.value) addValue(matches.value[active.value])
  else addValue(exact || typed)
}
function onTab(e) {
  if (showList.value && text.value.trim()) { e.preventDefault(); addValue(matches.value[active.value]) }
}
function move(d) {
  if (!showList.value) { open.value = true; return }
  active.value = navigated.value ? (active.value + d + matches.value.length) % matches.value.length : (d > 0 ? 0 : matches.value.length - 1)
  navigated.value = true
}
function onBackspace() { if (!text.value && props.modelValue.length) remove(props.modelValue[props.modelValue.length - 1]) }
function onBlur() { addValue(text.value); open.value = false }
function remove(t) { emit('update:modelValue', props.modelValue.filter(x => x !== t)) }
</script>

<template>
  <div class="tag-input">
    <Tag v-for="t in modelValue" :key="t" :name="t" style="cursor:pointer" @click.prevent="remove(t)">{{ t }} ✕</Tag>
    <input v-model="text" :placeholder="modelValue.length ? '' : placeholder" @focus="open = true" @input="open = true; active = 0; navigated = false"
      @keydown.enter.prevent="onEnter" @keydown.,.prevent="addValue(text)" @keydown.tab="onTab"
      @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)" @keydown.esc="open = false"
      @keydown.backspace="onBackspace" @blur="onBlur" />
    <div v-if="showList" class="tag-suggest">
      <div v-for="(t, i) in matches" :key="t" class="item" :class="{ active: i === active, nav: navigated }"
        @mousedown.prevent="addValue(t)" @mouseenter="active = i"><Tag :name="t" />
        <span v-if="TAG_META[t]?.description" class="muted small"> {{ TAG_META[t].description }}</span></div>
      <div class="hint-row">Klick oder ↑↓ + Enter übernimmt · Tab ergänzt · neuer Tag: tippen + Enter</div>
    </div>
  </div>
</template>

<style scoped>
.tag-input { position: relative; display: flex; flex-wrap: wrap; align-items: center; gap: 4px; border: 1px solid var(--border);
  border-radius: 6px; padding: 4px 6px; background: var(--bg); }
.tag-input input { border: none; flex: 1; min-width: 120px; padding: 3px; background: transparent; }
.tag-input input:focus { outline: none; box-shadow: none; }
.tag-suggest { position: absolute; left: 0; right: 0; top: calc(100% + 4px); z-index: 50; background: var(--bg2);
  border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.3); padding: 4px; max-height: 260px; overflow: auto; }
.tag-suggest .item { padding: 6px 10px; border-radius: 5px; cursor: pointer; font-size: 13px; }
.tag-suggest .item.active.nav, .tag-suggest .item:hover { background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--text); }
.tag-suggest .hint-row { font-size: 11px; color: var(--muted); padding: 4px 10px 2px; border-top: 1px solid var(--border); margin-top: 4px; }
</style>
