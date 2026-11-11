<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { get } from '../api'
import { ago } from '../../src/utils'
import Modal from '../components/Modal.vue'

const route = useRoute()

marked.setOptions({ gfm: true, breaks: true })
const html = text => DOMPurify.sanitize(marked.parse(text || ''), { ADD_ATTR: ['target'] })
DOMPurify.removeHooks('afterSanitizeAttributes')
DOMPurify.addHook('afterSanitizeAttributes', n => { if (n.tagName === 'A') { n.setAttribute('target', '_blank'); n.setAttribute('rel', 'noopener') } })

const docs = ref([])
const loading = ref(true)
const q = ref('')
const open = ref(null)
let t

async function load() {
  loading.value = true
  try { docs.value = await get(`/documents?q=${encodeURIComponent(q.value.trim())}`) } finally { loading.value = false }
}
onMounted(async () => {
  if (route.query.q) q.value = String(route.query.q)
  await load()
  if (route.query.doc) openDoc({ id: Number(route.query.doc) })
})
watch(q, () => { clearTimeout(t); t = setTimeout(load, 300) })

const groups = computed(() => {
  const g = {}
  for (const d of docs.value) (g[d.folder || ''] ||= []).push(d)
  return Object.entries(g).sort((a, b) => (a[0] || '￿').localeCompare(b[0] || '￿'))
})
async function openDoc(d) { open.value = { ...d, loading: true }; try { open.value = await get(`/documents/${d.id}`) } catch { open.value = null } }
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px">
    <div class="search"><input v-model="q" placeholder="Dokumente durchsuchen (Titel & Inhalt) …" /></div>
  </div>

  <div v-if="loading && !docs.length" class="card"><div v-for="i in 5" :key="i" class="skeleton" style="height:40px;margin:8px 0"></div></div>
  <div v-else-if="!docs.length" class="empty"><div class="big">▦</div>{{ q ? 'Nichts gefunden' : 'Keine Dokumente' }}
    <div v-if="!q" class="muted small" style="margin-top:8px">Dokumente werden in der klassischen Oberfläche erstellt.</div>
  </div>

  <template v-else>
    <div v-for="[folder, items] in groups" :key="folder" style="margin-bottom:22px">
      <div class="section-title" style="margin:0 2px 10px">{{ folder || 'Ohne Ordner' }}</div>
      <div class="card" style="padding:6px 16px">
        <div class="list">
          <div v-for="d in items" :key="d.id" class="list-row link" @click="openDoc(d)">
            <span style="font-size:18px">{{ d.pinned ? '★' : '▦' }}</span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ d.title }}</strong></div>
              <div class="meta muted ellipsis">
                <template v-if="d.match">{{ d.match }}</template>
                <template v-else>geändert {{ ago(d.updated) }}<template v-if="d.updated_by"> von {{ d.updated_by }}</template></template>
              </div>
            </div>
            <span v-if="d.hosts?.length || d.devices?.length" class="badge">🔗 {{ (d.hosts?.length || 0) + (d.devices?.length || 0) }}</span>
          </div>
        </div>
      </div>
    </div>
  </template>

  <Modal v-if="open" :title="open.title" @close="open = null">
    <div class="row wrap" style="gap:6px">
      <span v-if="open.folder" class="badge">{{ open.folder }}</span>
      <span class="badge">v{{ open.version }}</span>
      <span v-if="open.updated" class="badge">geändert {{ ago(open.updated) }}<template v-if="open.updated_by"> · {{ open.updated_by }}</template></span>
    </div>
    <div v-if="open.hosts?.length || open.devices?.length" class="row wrap" style="gap:6px">
      <span class="dim small">Verknüpft:</span>
      <router-link v-for="h in open.hosts" :key="'h'+h.id" :to="`/hosts/${h.id}`" class="badge info" @click="open = null">▤ {{ h.name }}</router-link>
      <router-link v-for="x in open.devices" :key="'d'+x.id" :to="`/network/${x.id}`" class="badge info" @click="open = null">⇄ {{ x.name }}</router-link>
    </div>
    <div v-if="open.loading" class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div>
    <div v-else-if="open.format === 'text'"><pre class="code-block" style="white-space:pre-wrap">{{ open.content }}</pre></div>
    <div v-else class="doc-content" v-html="html(open.content)"></div>
  </Modal>
</template>
