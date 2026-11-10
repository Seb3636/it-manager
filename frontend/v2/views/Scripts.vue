<script setup>
import { computed, onMounted, ref } from 'vue'
import { get } from '../api'
import { dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const scripts = ref([])
const loading = ref(true)
const q = ref('')
const view = ref(null)

async function load() { try { scripts.value = await get('/scripts') } finally { loading.value = false } }
onMounted(load)

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return scripts.value.filter(s => !t || `${s.name} ${s.description || ''} ${s.interpreter}`.toLowerCase().includes(t))
})
const INT = { bash: '🐧', sh: '🐧', powershell: '🪟', python: '🐍', cmd: '🪟' }
const lines = s => (s.content || '').split('\n').length
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Skripte durchsuchen …" /></div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:130px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">❯_</div>Keine Skripte</div>

  <div v-else class="grid cards">
    <div v-for="s in shown" :key="s.id" class="ecard link" @click="view = s">
      <div class="head">
        <div class="avatar">{{ INT[s.interpreter] || '❯' }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ s.name }}</div>
          <div class="meta ellipsis">{{ s.description || 'keine Beschreibung' }}</div>
        </div>
      </div>
      <div class="row wrap" style="gap:6px;margin-top:auto">
        <span class="badge">{{ s.interpreter }}</span>
        <span class="badge">{{ lines(s) }} Zeilen</span>
        <span v-if="s.sudo" class="badge warn">sudo</span>
        <span class="badge">⏱ {{ s.timeout }}s</span>
      </div>
    </div>
  </div>

  <Modal v-if="view" :title="view.name" @close="view = null">
    <div class="row wrap" style="gap:6px">
      <span class="badge">{{ view.interpreter }}</span>
      <span v-if="view.sudo" class="badge warn">sudo</span>
      <span class="badge">Timeout {{ view.timeout }}s</span>
      <span class="badge">geändert {{ dt(view.updated) }}</span>
    </div>
    <p v-if="view.description" class="muted" style="margin:0">{{ view.description }}</p>
    <pre class="code-block">{{ view.content }}</pre>
  </Modal>
</template>
