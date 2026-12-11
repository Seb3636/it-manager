<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post, put } from '../api'
import { can, on, toast } from '../store'
import Modal from '../components/Modal.vue'
import Terminal from '../components/Terminal.vue'

const LOOSE = '__loose__'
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
  if (editing.value || newStack.value) return
  const now = Date.now()
  if (now - last < 4000) return
  last = now
  load(true)
}
let off
onMounted(() => { load(); off = on('host', onHost) })
onUnmounted(() => { off && off(); clearTimeout(runTimer) })

// ---- navigation: stack list ↔ one stack ----
const selHid = computed(() => (route.params.hid ? Number(route.params.hid) : null))
const selProject = computed(() => route.params.project || null)
const host = computed(() => data.value.find(h => h.host_id === selHid.value) || null)
const isLoose = computed(() => selProject.value === LOOSE)
const stack = computed(() => {
  if (!host.value || !selProject.value) return null
  if (isLoose.value) return { project: LOOSE, containers: host.value.loose }
  return host.value.stacks.find(s => s.project === selProject.value) || null
})
function openStack(h, s) { q.value = ''; router.push(`/docker/${h.host_id}/${encodeURIComponent(s.project)}`) }
function openLoose(h) { q.value = ''; router.push(`/docker/${h.host_id}/${LOOSE}`) }
function backToList() { q.value = ''; router.push('/docker') }

// flat list of all stacks (the "groups"), plus a loose-containers entry per host
const cStat = list => {
  let run = 0, bad = 0
  for (const c of list) if (c.state === 'running') { run++; if (c.health === 'unhealthy') bad++ }
  return { run, tot: list.length, bad }
}
const allStacks = computed(() => {
  const out = []
  for (const h of data.value) {
    for (const s of h.stacks) out.push({ host: h, project: s.project, loose: false, containers: s.containers })
    if (h.loose.length) out.push({ host: h, project: LOOSE, loose: true, containers: h.loose })
  }
  out.sort((a, b) => a.loose - b.loose || a.project.localeCompare(b.project) || a.host.name.localeCompare(b.host.name))
  return out
})
const shownStacks = computed(() => {
  const t = q.value.toLowerCase().trim()
  if (!t) return allStacks.value
  return allStacks.value.filter(s => (s.loose ? 'einzelne container ohne compose' : s.project).toLowerCase().includes(t)
    || s.host.name.toLowerCase().includes(t)
    || s.containers.some(c => `${c.name} ${c.image}`.toLowerCase().includes(t)))
})
const title = s => s.loose ? 'Einzelne Container' : s.project
const cDot = c => c.state === 'running' ? (c.health === 'unhealthy' ? 'warn' : 'ok') : 'crit'
const online = h => h && h.status === 'online'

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

// ---- inline compose editor (in the stack detail) ----
const cedit = ref(null)   // { loading, saving, content, orig, file, workdir, error }
const editing = computed(() => !!cedit.value && cedit.value.content !== cedit.value.orig)
async function loadCompose() {
  if (!host.value || !stack.value || isLoose.value) { cedit.value = null; return }
  cedit.value = { loading: true, saving: false, content: '', orig: '', file: '', workdir: '', error: null }
  try {
    const r = await get(`/docker/${host.value.host_id}/compose/${encodeURIComponent(stack.value.project)}`)
    cedit.value = { loading: false, saving: false, content: r.content, orig: r.content, file: r.file, workdir: r.workdir, error: null }
  } catch (e) { cedit.value = { loading: false, saving: false, content: '', orig: '', file: '', workdir: '', error: 'Compose-Datei nicht lesbar' } }
}
watch([selHid, selProject, () => data.value.length], loadCompose, { immediate: true })
async function saveCompose(deploy) {
  const e = cedit.value
  if (!e || e.loading) return
  if (deploy && !confirm(`Stack „${stack.value.project}“ speichern und mit „up -d“ neu ausrollen?`)) return
  cedit.value = { ...e, saving: true }
  try {
    const r = await put(`/docker/${host.value.host_id}/compose/${encodeURIComponent(stack.value.project)}`, { content: e.content, deploy })
    toast(deploy ? 'Gespeichert, Ausrollen gestartet' : 'Compose-Datei gespeichert', 'success')
    cedit.value = { ...cedit.value, saving: false, orig: e.content }
    if (deploy && r.run_id) { runModal.value = { id: r.run_id, title: `${stack.value.project} · up -d @ ${host.value.name}`, loading: true, status: 'running', result: null }; pollRun(r.run_id) }
  } catch { if (cedit.value) cedit.value = { ...cedit.value, saving: false } }
}

// ---- container bash terminal ----
const term = ref(null)   // { hostId, hostName, container }
function openBash(h, c) { term.value = { hostId: h.host_id, hostName: h.name, container: c.name } }

// ---- new stack ----
const TEMPLATE = 'services:\n  app:\n    image: nginx:alpine\n    restart: unless-stopped\n    ports:\n      - "8080:80"\n'
const newStack = ref(null)   // { mode, hid, dir, name, content, repo, ref, subdir, saving }
function openNew() {
  const h = host.value || data.value[0]
  newStack.value = { mode: 'editor', hid: h ? h.host_id : null, dir: '/opt/stacks', name: '',
                     content: TEMPLATE, repo: '', ref: '', subdir: '', saving: false }
}
// derive a stack name from a git URL (last path segment without .git)
function nameFromRepo(url) {
  const m = (url || '').replace(/\.git$/, '').replace(/\/+$/, '').match(/([^/:]+)$/)
  return m ? m[1].toLowerCase().replace(/[^a-z0-9_.-]/g, '-') : ''
}
async function createStack() {
  const n = newStack.value
  if (!n || !n.hid) { toast('Bitte einen Host wählen', 'error'); return }
  if (n.mode === 'git' && !n.name) n.name = nameFromRepo(n.repo)
  if (!/^[A-Za-z0-9_.-]+$/.test(n.name)) { toast('Ungültiger Name (Buchstaben, Ziffern, . _ -)', 'error'); return }
  if (n.mode === 'git' && !/^(https?:\/\/|ssh:\/\/|git:\/\/|git@)/.test((n.repo || '').trim())) {
    toast('Bitte eine gültige Repo-URL angeben (http(s)://, ssh:// oder git@…)', 'error'); return
  }
  newStack.value = { ...n, saving: true }
  const h = data.value.find(x => x.host_id === n.hid)
  try {
    let r, title
    if (n.mode === 'git') {
      r = await post(`/docker/${n.hid}/stacks/from-git`, { repo: n.repo.trim(), name: n.name, dir: n.dir, ref: n.ref || null, subdir: n.subdir || null })
      title = `Git-Stack ${n.name} @ ${h ? h.name : ''}`
      toast(`Repo wird geklont & gestartet …`, 'success')
    } else {
      r = await post(`/docker/${n.hid}/stacks`, { name: n.name, dir: n.dir, content: n.content })
      title = `neuer Stack ${n.name} @ ${h ? h.name : ''}`
      toast(`Stack „${n.name}“ angelegt`, 'success')
    }
    newStack.value = null
    if (r.run_id) { runModal.value = { id: r.run_id, title, loading: true, status: 'running', result: null }; pollRun(r.run_id) }
    router.push(`/docker/${n.hid}/${encodeURIComponent(n.name)}`)
  } catch { if (newStack.value) newStack.value = { ...newStack.value, saving: false } }
}
</script>

<template>
  <!-- ========================= Stack-Liste (die „Gruppen") ========================= -->
  <template v-if="!selProject">
    <div class="row wrap" style="margin-bottom:18px;align-items:center">
      <div class="search"><input v-model="q" placeholder="Stacks durchsuchen …" /></div>
      <span v-if="!loading" class="muted small">{{ allStacks.length }} Stack{{ allStacks.length === 1 ? '' : 's' }}</span>
      <div class="grow"></div>
      <button class="btn sm ghost" @click="load()">⟳ Aktualisieren</button>
      <button v-if="can('operator')" class="btn sm primary" @click="openNew">+ Neuer Stack</button>
    </div>

    <div v-if="loading" class="grid cards"><div v-for="i in 6" :key="i" class="skeleton" style="height:96px"></div></div>

    <div v-else-if="!allStacks.length" class="empty">
      <p>Keine Docker-Stacks gefunden.</p>
      <p class="muted small">Es werden Hosts mit laufendem Docker-Daemon und installiertem IT-Manager-Agenten angezeigt.</p>
    </div>

    <div v-else class="grid cards">
      <div v-for="s in shownStacks" :key="s.host.host_id + '/' + s.project" class="card group-card"
           @click="s.loose ? openLoose(s.host) : openStack(s.host, s)">
        <div class="g-head">
          <span class="g-ico">{{ s.loose ? '▤' : '⬡' }}</span>
          <span class="g-name ellipsis">{{ title(s) }}</span>
          <span class="chev">›</span>
        </div>
        <div class="meta muted ellipsis" style="margin:2px 0 10px">🐳 {{ s.host.name }}</div>
        <div class="row wrap" style="gap:6px">
          <span class="badge" :class="cStat(s.containers).bad ? 'warn' : cStat(s.containers).run === cStat(s.containers).tot ? 'ok' : ''">
            {{ cStat(s.containers).run }}/{{ cStat(s.containers).tot }} Container
          </span>
          <span v-if="cStat(s.containers).bad" class="badge warn">{{ cStat(s.containers).bad }} ungesund</span>
          <span v-if="!online(s.host)" class="badge crit">Host offline</span>
        </div>
      </div>
    </div>
  </template>

  <!-- ========================= ein Stack: Container + Compose ========================= -->
  <template v-else-if="host && stack">
    <div class="row wrap" style="margin-bottom:16px;align-items:center;gap:10px">
      <button class="btn sm ghost" @click="backToList">‹ Stacks</button>
      <span class="s-ico">{{ isLoose ? '▤' : '⬡' }}</span>
      <strong class="s-name ellipsis">{{ isLoose ? 'Einzelne Container' : stack.project }}</strong>
      <router-link :to="`/hosts/${host.host_id}`" class="muted small nowrap">🐳 {{ host.name }}</router-link>
      <span v-if="!online(host)" class="badge crit">Host offline</span>
      <div class="grow"></div>
      <div v-if="!isLoose && can('operator') && online(host)" class="row nowrap wrap" style="gap:4px">
        <button class="btn sm ghost" :disabled="busy['p:'+host.host_id+':'+stack.project]" @click="composeAction(host, stack.project, 'restart')">Neustart</button>
        <button class="btn sm ghost" :disabled="busy['p:'+host.host_id+':'+stack.project]" @click="composeAction(host, stack.project, 'pull')">Pull</button>
        <button class="btn sm ghost" :disabled="busy['p:'+host.host_id+':'+stack.project]" @click="composeAction(host, stack.project, 'up')">Up</button>
        <button class="btn sm ghost danger" :disabled="busy['p:'+host.host_id+':'+stack.project]" @click="composeAction(host, stack.project, 'down')">Down</button>
        <button class="btn sm ghost" @click="stackLogs(host, stack.project)">▤ Stack-Logs</button>
      </div>
    </div>

    <div class="stack-grid">
      <!-- containers -->
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Container ({{ stack.containers.length }})</h3>
        <div v-if="!stack.containers.length" class="muted small">Keine Container.</div>
        <div class="list">
          <div v-for="c in stack.containers" :key="c.id || c.name" class="list-row" style="padding:9px 2px">
            <span class="dot" :class="cDot(c)"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis">{{ c.name }}</div>
              <div class="meta muted ellipsis mono">{{ c.image }}</div>
              <div class="meta muted ellipsis">{{ c.status }}</div>
            </div>
            <div v-if="can('operator') && online(host)" class="row nowrap" style="gap:3px">
              <button v-if="c.state !== 'running'" class="icon-btn sm" title="Starten" :disabled="busy['c:'+host.host_id+':'+c.name]" @click="containerAction(host, c, 'start')">▶</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Neu starten" :disabled="busy['c:'+host.host_id+':'+c.name]" @click="containerAction(host, c, 'restart')">⟳</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Stoppen" :disabled="busy['c:'+host.host_id+':'+c.name]" @click="containerAction(host, c, 'stop')">■</button>
              <button v-if="c.state === 'running'" class="icon-btn sm" title="Bash im Container" @click="openBash(host, c)">▸_</button>
              <button class="icon-btn sm" title="Logs" @click="containerLogs(host, c)">▤</button>
            </div>
            <span v-else class="muted small nowrap">{{ c.state }}</span>
          </div>
        </div>
      </div>

      <!-- compose editor (not for the loose-container group) -->
      <div v-if="!isLoose" class="card">
        <div class="row" style="margin:0 0 10px;align-items:center;gap:8px">
          <h3 style="margin:0;font-size:15px">Compose</h3>
          <span v-if="cedit && cedit.file" class="meta muted mono ellipsis grow" :title="cedit.file">{{ cedit.file }}</span>
        </div>
        <div v-if="!cedit || cedit.loading" class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div>
        <div v-else-if="cedit.error" class="muted small">{{ cedit.error }}</div>
        <template v-else>
          <textarea v-model="cedit.content" class="code-block editor" spellcheck="false" wrap="off" :readonly="!can('operator')"></textarea>
          <div v-if="can('operator')" class="row" style="margin-top:10px;gap:8px;align-items:center">
            <span class="muted small grow">Vor dem Überschreiben wird eine Sicherung angelegt.</span>
            <button class="btn sm" :disabled="cedit.saving || !editing" @click="saveCompose(false)">Speichern</button>
            <button class="btn sm primary" :disabled="cedit.saving || !online(host)" @click="saveCompose(true)">
              <span v-if="cedit.saving" class="spin"></span> Speichern & Ausrollen
            </button>
          </div>
        </template>
      </div>
    </div>
  </template>

  <!-- Stack (noch) nicht geladen oder nicht gefunden -->
  <template v-else>
    <div v-if="loading" class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div>
    <div v-else class="empty">
      <p>Dieser Stack wurde nicht gefunden (evtl. entfernt oder Host offline).</p>
      <button class="btn sm ghost" @click="backToList">‹ Zur Stack-Übersicht</button>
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

  <Modal v-if="newStack" title="Neuer Stack" size="full" @close="newStack = null">
    <div class="row" style="gap:6px;margin-bottom:12px">
      <button class="btn sm" :class="newStack.mode === 'editor' ? 'primary' : 'ghost'" @click="newStack.mode = 'editor'">Compose-Editor</button>
      <button class="btn sm" :class="newStack.mode === 'git' ? 'primary' : 'ghost'" @click="newStack.mode = 'git'">Aus Git-Repo</button>
    </div>

    <div v-if="newStack.mode === 'git'" class="row wrap" style="gap:12px;margin-bottom:10px">
      <label class="field" style="flex:1 1 100%"><span>Repository-URL</span>
        <input v-model="newStack.repo" class="mono" placeholder="https://github.com/user/projekt.git" spellcheck="false"
               @change="!newStack.name && (newStack.name = nameFromRepo(newStack.repo))" />
      </label>
      <label class="field" style="flex:1 1 180px"><span>Host</span>
        <select v-model="newStack.hid"><option v-for="h in data" :key="h.host_id" :value="h.host_id">{{ h.name }}</option></select>
      </label>
      <label class="field" style="flex:1 1 180px"><span>Verzeichnis</span>
        <input v-model="newStack.dir" placeholder="/opt/stacks" spellcheck="false" />
      </label>
      <label class="field" style="flex:1 1 160px"><span>Name (Projekt)</span>
        <input v-model="newStack.name" placeholder="autom. aus URL" spellcheck="false" />
      </label>
      <label class="field" style="flex:1 1 160px"><span>Branch/Tag (optional)</span>
        <input v-model="newStack.ref" placeholder="z. B. main" spellcheck="false" />
      </label>
      <label class="field" style="flex:1 1 160px"><span>Unterordner (optional)</span>
        <input v-model="newStack.subdir" class="mono" placeholder="z. B. docker" spellcheck="false" />
      </label>
    </div>
    <div v-else class="row wrap" style="gap:12px;margin-bottom:10px">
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

    <div v-if="newStack.name" class="meta muted mono ellipsis" style="margin-bottom:8px">→ {{ (newStack.dir || '/opt/stacks').replace(/\/$/, '') }}/{{ newStack.name }}{{ newStack.mode === 'git' ? '' : '/compose.yaml' }}</div>
    <textarea v-if="newStack.mode !== 'git'" v-model="newStack.content" class="code-block editor" spellcheck="false" wrap="off"></textarea>
    <p v-else class="muted small" style="margin:0">Das Repository wird auf dem Host geklont und anschließend <strong class="mono">docker compose up -d</strong> ausgeführt. Enthält die Compose-Datei in einem Unterordner, diesen oben angeben. Benötigt <strong class="mono">git</strong> auf dem Host; private Repos nur mit in der URL hinterlegten Zugangsdaten.</p>

    <template #foot>
      <button class="btn ghost" @click="newStack = null">Abbrechen</button>
      <div class="grow"></div>
      <button class="btn primary" :disabled="newStack.saving || (newStack.mode === 'git' ? !newStack.repo : !newStack.name)" @click="createStack">
        <span v-if="newStack.saving" class="spin"></span> {{ newStack.mode === 'git' ? 'Klonen & Starten' : 'Anlegen & Starten' }}
      </button>
    </template>
  </Modal>

  <Terminal v-if="term" :host-id="term.hostId" :host-name="term.hostName" :container="term.container" @close="term = null" />
</template>

<style scoped>
.group-card { cursor: pointer; transition: border-color .12s, transform .12s; }
.group-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.g-head { display: flex; align-items: center; gap: 9px; }
.g-ico { font-size: 15px; color: var(--accent); }
.g-name { font-size: 15px; font-weight: 600; color: var(--text); flex: 1; min-width: 0; }
.chev { color: var(--muted); font-size: 20px; line-height: 1; }
.s-ico { font-size: 16px; color: var(--accent); }
.s-name { font-size: 17px; }
.stack-grid { display: grid; grid-template-columns: minmax(320px, 1fr) minmax(360px, 1.4fr); gap: 16px; align-items: start; }
@media (max-width: 900px) { .stack-grid { grid-template-columns: 1fr; } }
.btn.danger, .btn.ghost.danger { color: var(--crit, #e5484d); }
.editor { width: 100%; min-height: 46vh; max-height: 64vh; resize: vertical; white-space: pre;
  overflow: auto; tab-size: 2; line-height: 1.5; }
</style>
