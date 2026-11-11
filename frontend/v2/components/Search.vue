<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { setCustomer, store } from '../store'

const router = useRouter()
const open = ref(false)
const q = ref('')
const inputEl = ref(null)
const active = ref(0)
const loaded = ref(false)
const cache = ref({ hosts: [], devices: [], certs: [], customers: [] })
const docs = ref([])
let dt

async function ensureData() {
  if (loaded.value) return
  const silent = { silent: true }
  const [hosts, devices, certs, customers] = await Promise.all([
    get('/hosts', silent).catch(() => []),
    get('/network/devices', silent).catch(() => []),
    get('/certificates', silent).catch(() => []),
    get('/customers', silent).catch(() => []),
  ])
  cache.value = { hosts, devices, certs, customers }
  loaded.value = true
}

function show() { open.value = true; ensureData(); nextTick(() => inputEl.value?.focus()) }
function hide() { open.value = false }

// documents are searched server-side (also matches content)
watch(q, v => {
  active.value = 0
  clearTimeout(dt)
  const t = v.trim()
  if (t.length < 2) { docs.value = []; return }
  dt = setTimeout(async () => {
    try { docs.value = (await get(`/documents?q=${encodeURIComponent(t)}`, { silent: true })).slice(0, 6) }
    catch { docs.value = [] }
  }, 250)
})

const PER = 6
const results = computed(() => {
  const t = q.value.trim().toLowerCase()
  if (!t) return []
  const out = []
  const match = (...parts) => parts.filter(Boolean).join(' ').toLowerCase().includes(t)

  for (const h of cache.value.hosts) {
    if (match(h.name, h.subtitle, h.os, h.address, (h.tags || []).join(' '))) {
      out.push({ k: 'host', ico: '▤', label: h.name, sub: h.subtitle || h.os || h.address || 'Host',
        to: `/hosts/${h.id}`, cust: h.customer_id })
      if (out.filter(r => r.k === 'host').length >= PER) break
    }
  }
  for (const d of cache.value.devices) {
    if (match(d.name, d.address, d.model, d.kind_label)) {
      out.push({ k: 'device', ico: '⇄', label: d.name, sub: [d.kind_label, d.address].filter(Boolean).join(' · ') || 'Netzwerkgerät',
        to: `/network/${d.id}`, cust: d.customer_id })
      if (out.filter(r => r.k === 'device').length >= PER) break
    }
  }
  for (const c of cache.value.certs) {
    if (match(c.name, (c.domains || []).join(' '), c.issuer)) {
      out.push({ k: 'cert', ico: '⛨', label: c.name || (c.domains || [])[0], sub: (c.domains || []).join(', ') || 'Zertifikat',
        to: `/certificates/${c.id}`, cust: c.customer_id })
      if (out.filter(r => r.k === 'cert').length >= PER) break
    }
  }
  for (const c of cache.value.customers) {
    if (match(c.name)) {
      out.push({ k: 'customer', ico: '◫', label: c.name, sub: 'Kunde – Filter setzen', customer: c.id })
      if (out.filter(r => r.k === 'customer').length >= PER) break
    }
  }
  for (const d of docs.value) {
    out.push({ k: 'doc', ico: '▣', label: d.title, sub: d.match || d.folder || 'Dokument', doc: d.id })
  }
  return out
})
const groups = computed(() => {
  const names = { host: 'Hosts', device: 'Netzwerkgeräte', cert: 'Zertifikate', customer: 'Kunden', doc: 'Dokumente' }
  const g = []
  for (const r of results.value) {
    let grp = g.find(x => x.k === r.k)
    if (!grp) g.push(grp = { k: r.k, name: names[r.k], items: [] })
    grp.items.push(r)
  }
  return g
})
// flat list index <-> result for keyboard nav
const flat = computed(() => results.value)

function go(r) {
  hide()
  if (r.customer != null) { setCustomer(r.customer); router.push('/'); return }
  if (r.doc != null) { router.push(`/documents?doc=${r.doc}`); return }
  router.push(r.to)
}
function onKeydown(e) {
  if ((e.key === 'k' && (e.metaKey || e.ctrlKey)) || (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) && !e.target.isContentEditable)) {
    e.preventDefault(); show(); return
  }
  if (!open.value) return
  if (e.key === 'Escape') { hide() }
  else if (e.key === 'ArrowDown') { e.preventDefault(); active.value = Math.min(active.value + 1, flat.value.length - 1) }
  else if (e.key === 'ArrowUp') { e.preventDefault(); active.value = Math.max(active.value - 1, 0) }
  else if (e.key === 'Enter' && flat.value[active.value]) { e.preventDefault(); go(flat.value[active.value]) }
}
onMounted(() => window.addEventListener('keydown', onKeydown))
onUnmounted(() => window.removeEventListener('keydown', onKeydown))
watch(open, v => { if (!v) { q.value = ''; docs.value = []; active.value = 0 } })

// index of a result within the flat list (for highlight)
const idx = r => flat.value.indexOf(r)
defineExpose({ show })
</script>

<template>
  <button class="search-trigger" title="Suche (⌘K)" @click="show">
    <span class="ico">⌕</span><span class="txt">Suchen …</span><span class="kbd">⌘K</span>
  </button>

  <Teleport to="body">
    <div v-if="open" class="palette-backdrop" @click.self="hide">
      <div class="palette">
        <div class="palette-search">
          <span class="ico">⌕</span>
          <input ref="inputEl" v-model="q" placeholder="Hosts, Geräte, Zertifikate, Dokumente, Kunden …" />
          <button class="esc" @click="hide">Esc</button>
        </div>
        <div class="palette-body">
          <div v-if="!q.trim()" class="palette-hint">Tippe, um zu suchen. <kbd>↑</kbd><kbd>↓</kbd> navigieren · <kbd>↵</kbd> öffnen</div>
          <div v-else-if="!flat.length" class="palette-hint">Keine Treffer für „{{ q }}"</div>
          <template v-else>
            <div v-for="grp in groups" :key="grp.k" class="palette-group">
              <div class="palette-glabel">{{ grp.name }}</div>
              <div v-for="r in grp.items" :key="r.k + (r.to || r.doc || r.customer)"
                class="palette-row" :class="{ active: idx(r) === active }"
                @click="go(r)" @mousemove="active = idx(r)">
                <span class="ri">{{ r.ico }}</span>
                <div class="grow" style="min-width:0">
                  <div class="ellipsis">{{ r.label }}</div>
                  <div class="palette-sub ellipsis">{{ r.sub }}</div>
                </div>
                <span class="go">↵</span>
              </div>
            </div>
          </template>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.search-trigger { display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 12px; border-radius: 12px;
  border: 1px solid var(--border); background: var(--surface-2); color: var(--muted); cursor: pointer; min-width: 180px;
  transition: border-color .15s, color .15s; }
.search-trigger:hover { border-color: var(--border-strong); color: var(--text); }
.search-trigger .ico { font-size: 17px; }
.search-trigger .txt { font-size: 14px; flex: 1; text-align: left; }
.search-trigger .kbd { font-size: 11px; border: 1px solid var(--border); border-radius: 6px; padding: 1px 6px; opacity: .8; }

.palette-backdrop { position: fixed; inset: 0; z-index: 120; display: flex; justify-content: center; align-items: flex-start;
  padding: 12vh 16px 16px; background: color-mix(in srgb, var(--bg) 55%, transparent); backdrop-filter: blur(4px); }
.palette { width: 100%; max-width: 580px; background: var(--surface); border: 1px solid var(--border-strong);
  border-radius: 18px; box-shadow: var(--shadow-lg); overflow: hidden; display: flex; flex-direction: column; max-height: 70vh; }
.palette-search { display: flex; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid var(--border); }
.palette-search .ico { font-size: 20px; color: var(--muted); }
.palette-search input { flex: 1; border: none; background: none; padding: 0; font-size: 16px; color: var(--text); outline: none; }
.palette-search .esc { font-size: 11px; color: var(--muted); border: 1px solid var(--border); border-radius: 6px; padding: 3px 7px; background: var(--surface-2); cursor: pointer; }
.palette-body { overflow-y: auto; padding: 8px; }
.palette-hint { padding: 26px 14px; text-align: center; color: var(--muted); font-size: 14px; }
.palette-hint kbd, .palette-hint :deep(kbd) { border: 1px solid var(--border); border-radius: 5px; padding: 1px 5px; margin: 0 2px; font-size: 12px; }
.palette-group + .palette-group { margin-top: 6px; }
.palette-glabel { font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); padding: 8px 10px 4px; }
.palette-row { display: flex; align-items: center; gap: 12px; padding: 10px 10px; border-radius: 10px; cursor: pointer; }
.palette-row.active { background: var(--surface-2); }
.palette-row .ri { width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; background: var(--surface-2); font-size: 16px; flex: none; }
.palette-row.active .ri { background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--accent); }
.palette-sub { font-size: 12.5px; color: var(--muted); }
.palette-row .go { font-size: 13px; color: var(--muted); opacity: 0; }
.palette-row.active .go { opacity: 1; }
@media (max-width: 560px) {
  .search-trigger .txt, .search-trigger .kbd { display: none; }
  .search-trigger { min-width: 0; width: 40px; justify-content: center; padding: 0; }
  .palette-backdrop { padding-top: 8vh; }
}
</style>
