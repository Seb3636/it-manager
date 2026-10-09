<script setup>
// Documents/notes per customer: folders, search, Markdown or plain text, version history, import/download of .txt/.md
import DOMPurify from 'dompurify'
import { marked } from 'marked'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import CustomerBadge from '../components/CustomerBadge.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import Modal from '../components/Modal.vue'
import { can, store, toast } from '../store'
import { ago, dt } from '../utils'

const props = defineProps({ id: String })
const router = useRouter()
const route = useRoute()
const targets = ref(null) // hosts/devices for "Verknüpft mit" (all customers, filtered by the document's customer)
async function loadTargets() {
  if (targets.value) return
  const [hosts, devices] = await Promise.all([get('/hosts', { allCustomers: true }), get('/network/devices', { allCustomers: true })])
  targets.value = { hosts: hosts.sort((a, b) => a.name.localeCompare(b.name)), devices: devices.sort((a, b) => a.name.localeCompare(b.name)) }
}
const docs = ref([])
const q = ref('')
const doc = ref(null)
const edit = ref(null) // editor state; null = view mode
const preview = ref(true)
const closed = ref(new Set()) // collapsed folders
const versions = ref(null)
const busy = ref(false)
const fileInput = ref(null)

async function loadList() { docs.value = await get(`/documents${q.value.trim() ? `?q=${encodeURIComponent(q.value.trim())}` : ''}`) }
async function loadDoc() {
  doc.value = props.id ? await get(`/documents/${props.id}`).catch(() => null) : null
}
onMounted(async () => {
  loadList()
  if (props.id && props.id !== 'neu') return loadDoc()
  if (props.id !== 'neu') return
  // opened from a host/device page: link it and take over its customer
  const host = +route.query.host || null, device = +route.query.device || null
  if (host || device) {
    await loadTargets()
    const o = host ? targets.value.hosts.find(h => h.id === host) : targets.value.devices.find(d => d.id === device)
    startNew({ host_ids: host ? [host] : [], device_ids: device ? [device] : [], customer_id: o?.customer_id ?? null })
  } else startNew()
})
let searchTimer
watch(q, () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadList, 250) })

// ---- list grouped by folder (pinned first)
const groups = computed(() => {
  const g = new Map()
  const pinned = docs.value.filter(d => d.pinned)
  if (pinned.length) g.set('★ Angeheftet', pinned)
  for (const d of docs.value) {
    const k = d.folder || 'Ohne Ordner'
    if (!g.has(k)) g.set(k, [])
    g.get(k).push(d)
  }
  return [...g.entries()].sort(([a], [b]) => (a.startsWith('★') ? -1 : b.startsWith('★') ? 1
    : a === 'Ohne Ordner' ? 1 : b === 'Ohne Ordner' ? -1 : a.localeCompare(b)))
})
const folders = computed(() => [...new Set(docs.value.map(d => d.folder).filter(Boolean))].sort())
function toggleFolder(f) { closed.value.has(f) ? closed.value.delete(f) : closed.value.add(f) }
function openDoc(d) { if (String(d.id) !== props.id) router.push(`/documents/${d.id}`) }

// ---- rendering
marked.setOptions({ gfm: true, breaks: true })
const html = text => DOMPurify.sanitize(marked.parse(text || ''), { ADD_ATTR: ['target'] })
DOMPurify.removeHooks('afterSanitizeAttributes') // links open in a new tab (hook added once per page view)
DOMPurify.addHook('afterSanitizeAttributes', n => { if (n.tagName === 'A') { n.setAttribute('target', '_blank'); n.setAttribute('rel', 'noopener') } })

// ---- editing
const dirty = computed(() => edit.value && (!edit.value.id || edit.value.content !== doc.value?.content || edit.value.title !== doc.value?.title
  || edit.value.folder !== (doc.value?.folder || '') || edit.value.format !== doc.value?.format || edit.value.customer_id !== doc.value?.customer_id
  || JSON.stringify([edit.value.host_ids, edit.value.device_ids]) !== JSON.stringify([doc.value?.host_ids, doc.value?.device_ids])))
function startNew(prefill = {}) {
  doc.value = null
  edit.value = { title: '', folder: '', format: 'markdown', content: '', pinned: false, customer_id: null, host_ids: [], device_ids: [], ...prefill }
  loadTargets()
}
function startEdit() { edit.value = { ...doc.value, host_ids: [...doc.value.host_ids], device_ids: [...doc.value.device_ids] }; loadTargets() }
// link picker: only hosts/devices of the document's customer
const linkable = computed(() => {
  const t = targets.value, e = edit.value
  if (!t || !e) return { hosts: [], devices: [] }
  const same = o => !e.customer_id || o.customer_id === e.customer_id
  return { hosts: t.hosts.filter(h => same(h) && !e.host_ids.includes(h.id)),
    devices: t.devices.filter(d => same(d) && !d.host_id && !e.device_ids.includes(d.id)) }
})
const linkName = (type, id) => (targets.value?.[type === 'host' ? 'hosts' : 'devices'] || []).find(o => o.id === id)?.name || `#${id}`
function addLink(ev) {
  const [type, id] = ev.target.value.split(':')
  ev.target.value = ''
  if (type) edit.value[type === 'host' ? 'host_ids' : 'device_ids'].push(+id)
}
// another customer chosen: links to hosts/devices of the previous customer no longer apply
watch(() => edit.value?.customer_id, (n, o) => {
  if (!edit.value || !targets.value || o === undefined || n === o) return
  const same = (list, id) => list.find(x => x.id === id)?.customer_id === n
  edit.value.host_ids = edit.value.host_ids.filter(id => same(targets.value.hosts, id))
  edit.value.device_ids = edit.value.device_ids.filter(id => same(targets.value.devices, id))
})
function dropLink(type, id) {
  const l = edit.value[type === 'host' ? 'host_ids' : 'device_ids']
  l.splice(l.indexOf(id), 1)
}
function cancel() {
  if (dirty.value && !confirm('Änderungen verwerfen?')) return
  edit.value = null
  if (!doc.value) router.push('/documents')
}
async function save() {
  if (!edit.value || busy.value) return
  if (!edit.value.title.trim()) { toast('Bitte einen Titel eingeben', 'error'); return }
  busy.value = true
  try {
    const e = edit.value
    const saved = e.id ? await put(`/documents/${e.id}`, e) : await post('/documents', e)
    doc.value = saved
    edit.value = null
    toast('Gespeichert', 'success')
    loadList()
    if (String(saved.id) !== props.id) router.replace(`/documents/${saved.id}`)
  } finally { busy.value = false }
}
async function togglePin() {
  doc.value = await put(`/documents/${doc.value.id}`, { ...doc.value, pinned: !doc.value.pinned })
  loadList()
}
async function remove() {
  if (!confirm(`Dokument „${doc.value.title}“ löschen? (inkl. Verlauf)`)) return
  await del(`/documents/${doc.value.id}`)
  toast('Gelöscht', 'success')
  router.push('/documents')
}
function download() { location.href = `/api/documents/${doc.value.id}/download` }

// ---- import of local text files (read in the browser, stored as new document)
function importFile(ev) {
  const f = ev.target.files?.[0]
  ev.target.value = ''
  if (!f) return
  if (f.size > 1_000_000) { toast('Datei zu groß (max. 1 MB)', 'error'); return }
  const reader = new FileReader()
  reader.onload = () => {
    const md = /\.(md|markdown)$/i.test(f.name)
    startNew({ title: f.name.replace(/\.[^.]+$/, ''), format: md ? 'markdown' : 'text', content: String(reader.result) })
  }
  reader.readAsText(f, 'utf-8')
}

// ---- versions
async function showVersions() { versions.value = { list: await get(`/documents/${doc.value.id}/versions`), sel: null } }
async function pickVersion(v) { versions.value.sel = await get(`/documents/${doc.value.id}/versions/${v.id}`) }
function restoreVersion() {
  const v = versions.value.sel
  edit.value = { ...doc.value, title: v.title, content: v.content }
  versions.value = null
  toast(`Version ${v.version} in den Editor geladen – zum Übernehmen speichern`, 'info')
}

// ---- keyboard / unsaved guard
function onKey(e) {
  if ((e.ctrlKey || e.metaKey) && e.key === 's' && edit.value) { e.preventDefault(); save() }
}
function onUnload(e) { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(() => { window.addEventListener('keydown', onKey); window.addEventListener('beforeunload', onUnload) })
onBeforeUnmount(() => { window.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', onUnload) })
onBeforeRouteLeave(() => !dirty.value || confirm('Ungespeicherte Änderungen verwerfen?'))
// Tab inserts two spaces instead of leaving the text field
function onTab(e) {
  const t = e.target, s = t.selectionStart
  edit.value.content = edit.value.content.slice(0, s) + '  ' + edit.value.content.slice(t.selectionEnd)
  requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = s + 2 })
}
</script>

<template>
  <div class="page-head"><h1>Dokumente</h1><div class="spacer"></div>
    <template v-if="can('operator')">
      <button @click="fileInput.click()" title=".txt oder .md-Datei als neues Dokument übernehmen">Importieren</button>
      <input ref="fileInput" type="file" accept=".txt,.md,.markdown,.log,.conf,.cfg,.ini,.csv,.json,.yaml,.yml,text/*" hidden @change="importFile" />
      <button class="primary" @click="router.push('/documents/neu')">+ Dokument</button>
    </template>
  </div>

  <div class="docs">
    <aside class="card list">
      <input v-model="q" placeholder="Suchen (Titel, Ordner, Inhalt)" class="mb" />
      <div v-for="[folder, items] in groups" :key="folder" class="folder">
        <div class="fhead" @click="toggleFolder(folder)">
          <span class="muted">{{ closed.has(folder) ? '▸' : '▾' }}</span> {{ folder }} <span class="muted small">{{ items.length }}</span></div>
        <template v-if="!closed.has(folder) || q">
          <a v-for="d in items" :key="d.id" class="item" :class="{ active: String(d.id) === id }" @click="openDoc(d)">
            <div class="row" style="gap:6px"><span class="ttl">{{ d.title }}</span><CustomerBadge :id="d.customer_id" /></div>
            <div v-if="d.match" class="muted small match">{{ d.match }}</div>
            <div v-else class="muted small">{{ ago(d.updated) }}{{ d.updated_by ? ` · ${d.updated_by}` : '' }}</div>
          </a>
        </template>
      </div>
      <p v-if="!docs.length" class="empty small">{{ q ? 'Nichts gefunden' : 'Noch keine Dokumente' }}</p>
    </aside>

    <section class="main-doc">
      <!-- editor -->
      <div v-if="edit" class="card">
        <div class="form two">
          <label class="field"><span>Titel</span><input v-model="edit.title" required placeholder="z.B. VLAN-Übersicht" /></label>
          <label class="field"><span>Ordner (optional, Unterordner mit /)</span>
            <input v-model="edit.folder" list="doc-folders" placeholder="z.B. Netzwerk/Firewall" />
            <datalist id="doc-folders"><option v-for="f in folders" :key="f" :value="f" /></datalist></label>
          <CustomerSelect v-model="edit.customer_id" :is-new="!edit.id" />
          <label class="field"><span>Format</span><select v-model="edit.format">
            <option value="markdown">Markdown (Überschriften, Listen, Tabellen, Links)</option><option value="text">Reiner Text (.txt)</option></select></label>
        </div>
        <div class="field mt"><span>Verknüpft mit (optional – erscheint auf der Seite des Hosts/Geräts)</span>
          <div class="row" style="flex-wrap:wrap;gap:6px">
            <span v-for="hid in edit.host_ids" :key="`h${hid}`" class="badge link">▤ {{ linkName('host', hid) }}
              <a title="Entfernen" @click="dropLink('host', hid)">✕</a></span>
            <span v-for="did in edit.device_ids" :key="`d${did}`" class="badge link">⇄ {{ linkName('device', did) }}
              <a title="Entfernen" @click="dropLink('device', did)">✕</a></span>
            <select style="max-width:260px" @change="addLink">
              <option value="">+ Host/Gerät verknüpfen …</option>
              <optgroup v-if="linkable.hosts.length" label="Hosts"><option v-for="h in linkable.hosts" :key="h.id" :value="`host:${h.id}`">{{ h.name }}</option></optgroup>
              <optgroup v-if="linkable.devices.length" label="Netzwerkgeräte"><option v-for="d in linkable.devices" :key="d.id" :value="`device:${d.id}`">{{ d.name }}</option></optgroup>
            </select>
          </div>
        </div>
        <div class="row mt mb">
          <label v-if="edit.format === 'markdown'" class="check small"><input v-model="preview" type="checkbox" /> Vorschau</label>
          <span class="muted small">Strg+S speichert</span><div class="spacer"></div>
          <button @click="cancel">Abbrechen</button>
          <button class="primary" :disabled="busy" @click="save"><span v-if="busy" class="spin"></span>Speichern</button>
        </div>
        <div class="editor" :class="{ split: edit.format === 'markdown' && preview }">
          <textarea v-model="edit.content" spellcheck="false" placeholder="Text …" @keydown.tab.prevent="onTab"></textarea>
          <div v-if="edit.format === 'markdown' && preview" class="md rendered" v-html="html(edit.content)"></div>
        </div>
      </div>

      <!-- viewer -->
      <div v-else-if="doc" class="card">
        <div class="row" style="flex-wrap:wrap">
          <h2 style="margin:0">{{ doc.title }}</h2><CustomerBadge :id="doc.customer_id" always />
          <span v-if="doc.folder" class="badge small">▦ {{ doc.folder }}</span>
          <div class="spacer"></div>
          <button v-if="can('operator')" class="sm" :title="doc.pinned ? 'Nicht mehr anheften' : 'Oben anheften'" @click="togglePin">{{ doc.pinned ? '★' : '☆' }}</button>
          <button class="sm" @click="showVersions">Verlauf</button>
          <button class="sm" @click="download">⤓ {{ doc.format === 'markdown' ? '.md' : '.txt' }}</button>
          <button v-if="can('operator')" class="sm primary" @click="startEdit">Bearbeiten</button>
          <button v-if="can('operator')" class="sm danger" @click="remove">✕</button>
        </div>
        <div v-if="doc.hosts.length || doc.devices.length" class="row small" style="flex-wrap:wrap;gap:6px;margin-top:8px">
          <span class="muted">Verknüpft mit:</span>
          <router-link v-for="h in doc.hosts" :key="`h${h.id}`" :to="`/hosts/${h.id}`" class="badge">▤ {{ h.name }}</router-link>
          <router-link v-for="d in doc.devices" :key="`d${d.id}`" :to="`/network/${d.id}`" class="badge">⇄ {{ d.name }}</router-link>
        </div>
        <p class="muted small">Version {{ doc.version }} · geändert {{ dt(doc.updated) }}{{ doc.updated_by ? ` von ${doc.updated_by}` : '' }}
          · erstellt {{ dt(doc.created) }}{{ doc.created_by ? ` von ${doc.created_by}` : '' }}</p>
        <div v-if="doc.format === 'markdown'" class="md" v-html="html(doc.content)"></div>
        <pre v-else class="txt">{{ doc.content }}</pre>
        <p v-if="!doc.content" class="empty">Leer</p>
      </div>
      <div v-else-if="id && id !== 'neu'" class="card empty">Dokument nicht gefunden.</div>
      <div v-else class="card empty">
        Wählen Sie links ein Dokument aus{{ can('operator') ? ' oder legen Sie mit „+ Dokument“ ein neues an' : '' }}.
        <p class="small">Hier können Sie Netzwerkpläne, Anleitungen, Ansprechpartner und andere Notizen zum oben gewählten Kunden ablegen.
          Die Inhalte werden unverschlüsselt gespeichert. Passwörter gehören deshalb nicht hierher, sondern in den Passwortmanager.</p>
      </div>
    </section>
  </div>

  <Modal v-if="versions" :title="`Verlauf: ${doc.title}`" size="wide" @close="versions = null">
    <div class="grid" style="grid-template-columns:260px 1fr">
      <div>
        <a class="item" :class="{ active: !versions.sel }" @click="versions.sel = null"><strong>Aktuell (Version {{ doc.version }})</strong>
          <div class="muted small">{{ dt(doc.updated) }} · {{ doc.updated_by }}</div></a>
        <a v-for="v in versions.list" :key="v.id" class="item" :class="{ active: versions.sel?.id === v.id }" @click="pickVersion(v)">
          Version {{ v.version }}<div class="muted small">{{ dt(v.saved) }} · {{ v.saved_by || '–' }} · {{ v.size }} Zeichen</div></a>
        <p v-if="!versions.list.length" class="muted small">Noch keine älteren Versionen.</p>
      </div>
      <div>
        <pre class="txt" style="max-height:55vh;overflow:auto">{{ versions.sel ? versions.sel.content : doc.content }}</pre>
      </div>
    </div>
    <template #foot>
      <button @click="versions = null">Schließen</button>
      <button v-if="versions.sel && can('operator')" class="primary" @click="restoreVersion">Version {{ versions.sel.version }} wiederherstellen</button>
    </template>
  </Modal>
</template>

<style scoped>
.docs { display: grid; grid-template-columns: 300px 1fr; gap: 16px; align-items: start; }
@media (max-width: 900px) { .docs { grid-template-columns: 1fr; } }
.list { position: sticky; top: 16px; max-height: calc(100vh - 120px); overflow-y: auto; padding: 12px; }
.list input { width: 100%; }
.fhead { font-weight: 600; font-size: 13px; padding: 6px 4px; cursor: pointer; user-select: none; }
.item { display: block; padding: 6px 8px 6px 18px; border-radius: calc(var(--radius) * .75); color: var(--text); cursor: pointer; text-decoration: none; }
.item:hover { background: var(--bg); }
.item.active { background: color-mix(in srgb, var(--accent) 15%, transparent); }
.ttl { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.match { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.editor textarea { width: 100%; min-height: 60vh; font-family: var(--mono); font-size: 13px; line-height: 1.5; resize: vertical; }
.editor.split { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.editor.split .rendered { border: 1px solid var(--border); border-radius: var(--radius); padding: 8px 14px; max-height: 70vh; overflow: auto; }
.txt { white-space: pre-wrap; word-break: break-word; background: var(--bg); padding: 12px; border-radius: var(--radius); margin: 0; }
.md { line-height: 1.6; word-break: break-word; }
.badge.link a { cursor: pointer; margin-left: 4px; opacity: .7; }
.md :deep(h1) { font-size: 22px; margin: 18px 0 8px; } .md :deep(h2) { font-size: 18px; margin: 16px 0 6px; } .md :deep(h3) { font-size: 15px; margin: 14px 0 4px; }
.md :deep(table) { border-collapse: collapse; margin: 8px 0; } .md :deep(th), .md :deep(td) { border: 1px solid var(--border); padding: 4px 8px; }
.md :deep(pre) { background: var(--bg); padding: 10px; border-radius: var(--radius); overflow-x: auto; }
.md :deep(code) { background: var(--bg); padding: 1px 4px; border-radius: 4px; }
.md :deep(pre code) { padding: 0; }
.md :deep(blockquote) { border-left: 3px solid var(--border); margin: 8px 0; padding-left: 12px; color: var(--muted); }
.md :deep(img) { max-width: 100%; }
.md :deep(ul), .md :deep(ol) { padding-left: 22px; }
</style>
