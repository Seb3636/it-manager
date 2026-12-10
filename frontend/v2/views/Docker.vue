<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post, put } from '../api'
import { can, on, toast } from '../store'
import Modal from '../components/Modal.vue'
import Terminal from '../components/Terminal.vue'

const route = useRoute()
const router = useRouter()
const data = ref([])          // [{host_id,name,status,transport,error,stacks:[...],loose:[...]}]
const loading = ref(true)
const q = ref('')
const busy = ref({})
const setBusy = (k, v) => { busy.value = { ...busy.value, [k]: v } }

async function load(silent = false) {
  try { data.value = await get('/docker/overview', { silent }) }
  catch {} finally { loading.value = false }
}

// live refresh when host snapshots change (throttled, don't disturb open editors)
let last = 0
function onHost() {
  if (editor.value || newStack.value) return
  const now = Date.now()
  if (now - last < 4000) return
  last = now
  load(true)
}
let off
onMounted(() => { load(); off = on('host', onHost) })
onUnmounted(() => { off && off(); clearTimeout(runTimer) })

// ---- navigation: group list ↔ one host ----
const selectedHid = computed(() => (route.params.hid ? Number(route.params.hid) : null))
const selected = computed(() => data.value.find(h => h.host_id === selectedHid.value) || null)
function openGroup(h) { q.value = ''; router.push(`/docker/${h.host_id}`) }
function backToGroups() { q.value = ''; router.push('/docker') }

const cStats = h => {
  let run = 0, tot = 0, bad = 0
  const all = [...h.stacks.flatMap(s => s.containers), ...h.loose]
  for (const c of all) { tot++; if (c.state === 'running') { run++; if (c.health === 'unhealthy') bad++ } }
  return { run, tot, bad, stopped: tot - run }
}
const groups = computed(() => {
  const t = q.value.toLowerCase().trim()
  if (!t) return data.value
  return data.value.filter(h => h.name.toLowerCase().includes(t)
    || h.stacks.some(s => s.project.toLowerCase().includes(t)))
})
const matchC = (c, t) => `${c.name} ${c.image}`.toLowerCase().includes(t)
const hostStacks = computed(() => {
  if (!selected.value) return []
  const t = q.value.toLowerCase().trim()
  if (!t) return selected.value.stacks
  return selected.value.stacks.filter(s => s.project.toLowerCase().includes(t) || s.containers.some(c => matchC(c, t)))
})
const hostLoose = computed(() => {
  if (!selected.value) return []
  const t = q.value.toLowerCase().trim()
  return t ? selected.value.loose.filter(c => matchC(c, t)) : selected.value.loose
})
const cDot = c => c.state === 'running' ? (c.health === 'unhealthy' ? 'warn' : 'ok') : 'crit'
const online = h => h.status === 'online'

// ---- container actions (reuse host endpoints) ----
async function containerAction(h, c, action) {
  const inf = { start: 'starten', stop: 'stoppen', restart: 'neu starten' }[action]
  if ((action === 'stop' || action === 'restart') && !confirm(`Container „${c.name}“ wirklich ${inf}?`)) return
  const k = `c:${h.host_id}:${c.name}`
  setBusy(k, true)
  try {
    const r = await post(`/hosts/${h.host_id}/docker/${encodeURIComponent(c.name)}/${action}`)
    if (r.exit === 0 || r.exit == null) { toast(`Container „${c.name}“ ${action === 'start' ? 'gestartet' : action === 'stop' ? 'gestoppt' : 'neu gestartet'}`, 'success'); load(true) }
    else toast(r.stderr || r.stdout || `Aktion fehlgeschlagen (Exit ${r.exit})`, 'error')
  } catch {} finally { setBusy(k, false) }
}

// ---- compose stack actions (reuse host endpoints) → run modal ----
const CMP = { up: ['hochfahren (up -d)'], down: ['herunterfahren (down)'], restart: ['neu starten'], pull: ['Images aktualisieren (pull)'] }
const runModal = ref(null)
let runTimer
async function composeAction(h, project, action) {
  const [inf] = CMP[action] || [action]
  if (!confirm(`Stack „${project}“ auf „${h.name}“ wirklich ${inf}?`)) return
  const k = `p:${h.host_id}:${project}`
  setBusy(k, true)
  try {
    const r = await post(`/hosts/${h.host_id}/docker/compose/${encodeURIComponent(project)}/${action}`)
    runModal.value = { id: r.run_id, title: `${project} · ${action} @ ${h.name}`, loading: true, status: 'running', result: null }
    pollRun(r.run_id)
  } catch {} finally { setBusy(k, false) }
}
async function pollRun(rid) {
  if (!runModal.value || runModal.value.id !== rid) return
  try {
    const r = await get(`/runs/${rid}`, { silent: true })
    if (!runModal.value || runModal.value.id !== rid) return
    const res = Object.values(r.results || {})[0] || null
    runModal.value = { ...runModal.value, loading: false, status: r.status, result: res }
    if (r.status === 'running' || r.status === 'queued') runTimer = setTimeout(() => pollRun(rid), 1500)
    else { load(true); if (r.status === 'success') toast(`„${runModal.value.title}“ fertig`, 'success') }
  } catch { runTimer = setTimeout(() => pollRun(rid), 2500) }
}
function closeRun() { clearTimeout(runTimer); runModal.value = null }

// ---- logs (container + stack) ----
const logsModal = ref(null)   // { title, loading, text }
async function containerLogs(h, c) {
  logsModal.value = { title: `Logs · ${c.name}`, loading: true, text: '' }
  try {
    const r = await get(`/hosts/${h.host_id}/docker/${encodeURIComponent(c.name)}/logs?tail=400`, { silent: true })
    logsModal.value = { ...logsModal.value, loading: false, text: r.stdout || r.stderr || '(keine Ausgabe)' }
  } catch { logsModal.value = null }
}
async function stackLogs(h, project) {
  logsModal.value = { title: `Logs · Stack ${project}`, loading: true, text: '' }
  try {
    const r = await get(`/docker/${h.host_id}/compose/${encodeURIComponent(project)}/logs?tail=400`, { silent: true })
    logsModal.value = { ...logsModal.value, loading: false, text: r.stdout || r.stderr || '(keine Ausgabe)' }
  } catch { logsModal.value = null }
}

// ---- compose file editor ----
const editor = ref(null)   // { hid, hname, project, file, workdir, content, orig, loading, saving }
async function openEditor(h, project) {
  editor.value = { hid: h.host_id, hname: h.name, project, loading: true, saving: false, content: '', orig: '', file: '', workdir: '' }
  try {
    const r = await get(`/docker/${h.host_id}/compose/${encodeURIComponent(project)}`)
    editor.value = { ...editor.value, loading: false, content: r.content, orig: r.content, file: r.file, workdir: r.workdir }
  } catch { editor.value = null }
}
const editorDirty = computed(() => editor.value && editor.value.content !== editor.value.orig)
async function saveEditor(deploy) {
  const e = editor.value
  if (!e) return
  if (deploy && !confirm(`Stack „${e.project}“ speichern und mit „up -d“ neu ausrollen?`)) return
  editor.value = { ...e, saving: true }
  try {
    const r = await put(`/docker/${e.hid}/compose/${encodeURIComponent(e.project)}`, { content: e.content, deploy })
    toast(deploy ? 'Gespeichert, Ausrollen gestartet' : 'Compose-Datei gespeichert', 'success')
    const proj = e.project, hname = e.hname
    editor.value = null
    if (deploy && r.run_id) { runModal.value = { id: r.run_id, title: `${proj} · up -d @ ${hname}`, loading: true, status: 'running', result: null }; pollRun(r.run_id) }
  } catch { if (editor.value) editor.value = { ...editor.value, saving: false } }
}

// ---- container bash terminal ----
const term = ref(null)   // { hostId, hostName, container }
function openBash(h, c) { term.value = { hostId: h.host_id, hostName: h.name, container: c.name } }

// ---- new stack ----
const TEMPLATE = 'services:\n  app:\n    image: nginx:alpine\n    restart: unless-stopped\n    ports:\n      - "8080:80"\n'
const newStack = ref(null)   // { hid, dir, name, content, saving }
function openNew() {
  const h = selected.value || data.value[0]
  newStack.value = { hid: h ? h.host_id : null, dir: '/opt/stacks', name: '', content: TEMPLATE, saving: false }
}
async function createStack() {
  const n = newStack.value
  if (!n || !n.hid) { toast('Bitte einen Host wählen', 'error'); return }
  if (!/^[A-Za-z0-9_.-]+$/.test(n.name)) { toast('Ungültiger Name (Buchstaben, Ziffern, . _ -)', 'error'); return }
  newStack.value = { ...n, saving: true }
  try {
    const r = await post(`/docker/${n.hid}/stacks`, { name: n.name, dir: n.dir, content: n.content })
    const hname = (data.value.find(h => h.host_id === n.hid) || {}).name || ''
    toast(`Stack „${n.name}“ angelegt`, 'success')
    newStack.value = null
    if (r.run_id) { runModal.value = { id: r.run_id, title: `neuer Stack ${n.name} @ ${hname}`, loading: true, status: 'running', result: null }; pollRun(r.run_id) }
  } catch { if (newStack.value) newStack.value = { ...newStack.value, saving: false } }
}
</script>

<template>
  <!-- ========================= Gruppenliste (Docker-Hosts) ========================= -->
  <template v-if="!selectedHid">
    <div class="row wrap" style="margin-bottom:18px;align-items:center">
      <div class="search"><input v-model="q" placeholder="Docker-Hosts durchsuchen …" /></div>
      <span v-if="!loading" class="muted small">{{ data.length }} Gruppe{{ data.length === 1 ? '' : 'n' }}</span>
      <div class="grow"></div>
      <button class="btn sm ghost" @click="load()">⟳ Aktualisieren</button>
      <button v-if="can('operator')" class="btn sm primary" @click="openNew">+ Neuer Stack</button>
    </div>

    <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:120px"></div></div>

    <div v-else-if="!data.length" class="empty">
      <p>Keine Docker-Hosts gefunden.</p>
      <p class="muted small">Es werden Hosts mit laufendem Docker-Daemon und installiertem IT-Manager-Agenten angezeigt.</p>
    </div>

    <div v-else class="grid cards">
      <div v-for="h in groups" :key="h.host_id" class="card group-card" @click="openGroup(h)">
        <div class="g-head">
          <span class="dot" :class="online(h) ? 'ok' : h.status === 'offline' ? 'crit' : 'warn'"></span>
          <span class="g-name ellipsis">🐳 {{ h.name }}</span>
          <span class="chev">›</span>
        </div>
        <div class="row wrap" style="gap:6px;margin-top:10px">
          <span class="badge">{{ h.stacks.length }} Stack{{ h.stacks.length === 1 ? '' : 's' }}</span>
          <span class="badge" :class="cStats(h).bad ? 'warn' : cStats(h).run === cStats(h).tot ? 'ok' : ''">
            {{ cStats(h).run }}/{{ cStats(h).tot }} Container
          </span>
          <span v-if="cStats(h).bad" class="badge warn">{{ cStats(h).bad }} ungesund</span>
          <span v-if="!online(h)" class="badge crit">offline</span>
          <span v-if="h.error" class="badge crit" :title="h.error">Docker-Fehler</span>
        </div>
        <div class="meta muted" style="margin-top:8px">{{ h.transport === 'agent' ? 'Agent' : 'SSH' }}</div>
      </div>
    </div>
  </template>

  <!-- ========================= eine Gruppe: Stacks eines Hosts ========================= -->
  <template v-else-if="selected">
    <div class="row wrap" style="margin-bottom:16px;align-items:center;gap:10px">
      <button class="btn sm ghost" @click="backToGroups">‹ Gruppen</button>
      <span class="dot" :class="online(selected) ? 'ok' : selected.status === 'offline' ? 'crit' : 'warn'"></span>
      <router-link :to="`/hosts/${selected.host_id}`" class="h-name ellipsis">🐳 {{ selected.name }}</router-link>
      <span class="muted small nowrap">{{ selected.stacks.length }} Stacks · {{ selected.transport === 'agent' ? 'Agent' : 'SSH' }}</span>
      <span v-if="selected.error" class="badge crit" :title="selected.error">Docker-Fehler</span>
      <div class="grow"></div>
      <div class="search" style="max-width:260px"><input v-model="q" placeholder="Stacks & Container …" /></div>
      <button class="btn sm ghost" @click="load()">⟳</button>
      <button v-if="can('operator')" class="btn sm primary" @click="openNew">+ Neuer Stack</button>
    </div>

    <div v-if="!selected.stacks.length && !selected.loose.length" class="empty"><p>Keine Container auf diesem Host.</p></div>

    <div class="masonry">
      <!-- one card per compose stack -->
      <div v-for="s in hostStacks" :key="s.project" class="card">
        <div class="cmp-head">
          <span class="cmp-name ellipsis">⬡ {{ s.project }}</span>
          <div v-if="can('operator') && online(selected)" class="row nowrap" style="gap:4px">
            <button class="icon-btn sm" title="Compose bearbeiten" :disabled="busy['p:'+selected.host_id+':'+s.project]" @click="openEditor(selected, s.project)">✎</button>
            <button class="icon-btn sm" title="Stack-Logs" @click="stackLogs(selected, s.project)">▤</button>
            <button class="btn sm ghost" :disabled="busy['p:'+selected.host_id+':'+s.project]" @click="composeAction(selected, s.project, 'restart')">Neustart</button>
            <button class="btn sm ghost" :disabled="busy['p:'+selected.host_id+':'+s.project]" @click="composeAction(selected, s.project, 'pull')">Pull</button>
            <button class="btn sm ghost" :disabled="busy['p:'+selected.host_id+':'+s.project]" @click="composeAction(selected, s.project, 'up')">Up</button>
            <button class="btn sm ghost danger" :disabled="busy['p:'+selected.host_id+':'+s.project]" @click="composeAction(selected, s.project, 'down')">Down</button>
          </div>
        </div>
        <div class="list">
          <div v-for="c in s.containers" :key="c.id || c.name" class="list-row" style="padding:8px 2px">
            <span class="dot" :class="cDot(c)"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis">{{ c.name }}</div>
              <div class="meta muted ellipsis mono">{{ c.image }}</div>
            </div>
            <div v-if="can('operator') && online(selected)" class="row nowrap" style="gap:3px">
              <button v-if="c.state !== 'running'" class="icon-btn sm" title="Starten" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'start')">▶</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Neu starten" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'restart')">⟳</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Stoppen" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'stop')">■</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Bash im Container" @click="openBash(selected, c)">▸_</button>
              <button class="icon-btn sm" title="Logs" @click="containerLogs(selected, c)">▤</button>
            </div>
            <span v-else class="muted small nowrap">{{ c.state }}</span>
          </div>
        </div>
      </div>

      <!-- loose containers (no compose project) -->
      <div v-if="hostLoose.length" class="card">
        <div class="cmp-head"><span class="cmp-name ellipsis muted">— ohne Compose —</span></div>
        <div class="list">
          <div v-for="c in hostLoose" :key="c.id || c.name" class="list-row" style="padding:8px 2px">
            <span class="dot" :class="cDot(c)"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis">{{ c.name }}</div>
              <div class="meta muted ellipsis mono">{{ c.image }}</div>
            </div>
            <div v-if="can('operator') && online(selected)" class="row nowrap" style="gap:3px">
              <button v-if="c.state !== 'running'" class="icon-btn sm" title="Starten" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'start')">▶</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Neu starten" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'restart')">⟳</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Stoppen" :disabled="busy['c:'+selected.host_id+':'+c.name]" @click="containerAction(selected, c, 'stop')">■</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Bash im Container" @click="openBash(selected, c)">▸_</button>
              <button class="icon-btn sm" title="Logs" @click="containerLogs(selected, c)">▤</button>
            </div>
            <span v-else class="muted small nowrap">{{ c.state }}</span>
          </div>
        </div>
      </div>
    </div>
  </template>

  <!-- Host (noch) nicht geladen oder ohne Docker -->
  <template v-else>
    <div v-if="loading" class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div>
    <div v-else class="empty">
      <p>Dieser Host hat keine Docker-Daten (mehr).</p>
      <button class="btn sm ghost" @click="backToGroups">‹ Zur Gruppenübersicht</button>
    </div>
  </template>

  <!-- ========================= geteilte Modals ========================= -->
  <Modal v-if="runModal" :title="runModal.title" @close="closeRun">
    <div v-if="runModal.loading || runModal.status === 'running'" class="row" style="justify-content:center;padding:28px;gap:10px">
      <span class="spin"></span><span class="muted">läuft …</span>
    </div>
    <template v-else>
      <p class="row" style="gap:8px"><span class="dot" :class="runModal.status === 'success' ? 'ok' : 'crit'"></span>
        <strong>{{ runModal.status === 'success' ? 'Erfolgreich' : runModal.status === 'partial' ? 'Teilweise' : 'Fehlgeschlagen' }}</strong></p>
      <pre v-if="runModal.result && (runModal.result.output || runModal.result.error)" class="code-block" style="max-height:52vh;white-space:pre-wrap">{{ runModal.result.output || runModal.result.error }}</pre>
    </template>
    <template #foot><button class="btn" @click="closeRun">Schließen</button></template>
  </Modal>

  <Modal v-if="logsModal" :title="logsModal.title" size="wide" @close="logsModal = null">
    <div v-if="logsModal.loading" class="row" style="justify-content:center;padding:34px"><span class="spin"></span></div>
    <pre v-else class="code-block" style="max-height:62vh;white-space:pre-wrap">{{ logsModal.text }}</pre>
  </Modal>

  <Modal v-if="editor" :title="`Compose · ${editor.project} @ ${editor.hname}`" size="full" @close="editor = null">
    <div v-if="editor.loading" class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div>
    <template v-else>
      <div class="meta muted mono ellipsis" style="margin-bottom:8px" :title="editor.file">{{ editor.file }}</div>
      <textarea v-model="editor.content" class="code-block editor" spellcheck="false" wrap="off"></textarea>
      <p class="muted small" style="margin-top:8px">Vor dem Überschreiben wird eine Sicherung (<span class="mono">.itm-bak-…</span>) angelegt. Secrets im Compose nur, wenn unvermeidbar.</p>
    </template>
    <template #foot>
      <button class="btn ghost" @click="editor = null">Abbrechen</button>
      <div class="grow"></div>
      <button class="btn" :disabled="editor.saving || editor.loading || !editorDirty" @click="saveEditor(false)">Speichern</button>
      <button class="btn primary" :disabled="editor.saving || editor.loading" @click="saveEditor(true)">
        <span v-if="editor.saving" class="spin"></span> Speichern & Ausrollen
      </button>
    </template>
  </Modal>

  <Modal v-if="newStack" title="Neuer Stack" size="full" @close="newStack = null">
    <div class="row wrap" style="gap:12px;margin-bottom:10px">
      <label class="field" style="flex:1 1 220px"><span>Host</span>
        <select v-model="newStack.hid">
          <option v-for="h in data" :key="h.host_id" :value="h.host_id">{{ h.name }}</option>
        </select>
      </label>
      <label class="field" style="flex:1 1 220px"><span>Verzeichnis</span>
        <input v-model="newStack.dir" placeholder="/opt/stacks" spellcheck="false" />
      </label>
      <label class="field" style="flex:1 1 220px"><span>Name (Projekt)</span>
        <input v-model="newStack.name" placeholder="z. B. meinapp" spellcheck="false" />
      </label>
    </div>
    <div v-if="newStack.name" class="meta muted mono ellipsis" style="margin-bottom:8px">→ {{ (newStack.dir || '/opt/stacks').replace(/\/$/, '') }}/{{ newStack.name }}/compose.yaml</div>
    <textarea v-model="newStack.content" class="code-block editor" spellcheck="false" wrap="off"></textarea>
    <template #foot>
      <button class="btn ghost" @click="newStack = null">Abbrechen</button>
      <div class="grow"></div>
      <button class="btn primary" :disabled="newStack.saving || !newStack.name" @click="createStack">
        <span v-if="newStack.saving" class="spin"></span> Anlegen & Starten
      </button>
    </template>
  </Modal>

  <Terminal v-if="term" :host-id="term.hostId" :host-name="term.hostName" :container="term.container" @close="term = null" />
</template>

<style scoped>
.group-card { cursor: pointer; transition: border-color .12s, transform .12s; }
.group-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.g-head { display: flex; align-items: center; gap: 10px; }
.g-name { font-size: 15px; font-weight: 600; color: var(--text); flex: 1; min-width: 0; }
.chev { color: var(--muted); font-size: 20px; line-height: 1; }
.h-name { font-size: 16px; font-weight: 600; color: var(--text); text-decoration: none; }
.h-name:hover { text-decoration: underline; }
.masonry { display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; align-items: start; }
.cmp-head { display: flex; align-items: center; gap: 8px; margin: 0 2px 8px; }
.cmp-name { font-size: 14px; color: var(--text); flex: 1; min-width: 0; }
.btn.danger, .btn.ghost.danger { color: var(--crit, #e5484d); }
.editor { width: 100%; min-height: 48vh; max-height: 62vh; resize: vertical; white-space: pre;
  overflow: auto; tab-size: 2; line-height: 1.5; }
</style>
