<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import { dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const router = useRouter()
const scripts = ref([])
const hosts = ref([])
const loading = ref(true)
const q = ref('')
const cur = ref(null)       // script being viewed/edited
const runSel = ref(null)    // { host_ids, tags, q }

const TEMPLATES = {
  'Leer': { interpreter: 'bash', sudo: false, content: '#!/bin/bash\nset -euo pipefail\n\n' },
  'Docker aufräumen': { interpreter: 'bash', sudo: true, content: `#!/bin/bash
set -euo pipefail
docker system df
docker image prune -af --filter "until=168h"
docker builder prune -af --filter "until=168h"
docker system df
` },
  'Speicherplatz-Report': { interpreter: 'bash', sudo: false, content: `#!/bin/bash
df -hT -x tmpfs -x devtmpfs -x overlay -x squashfs
echo
echo "Größte Verzeichnisse in /var:"
du -xh --max-depth=2 /var 2>/dev/null | sort -rh | head -15
` },
  'Journal verkleinern': { interpreter: 'bash', sudo: true, content: 'journalctl --vacuum-time=14d\njournalctl --disk-usage\n' },
  'Windows: Datenträger-Report': { interpreter: 'powershell', sudo: false, content: `# läuft auf Windows-Hosts als SYSTEM
Get-Volume | Where-Object DriveLetter | Sort-Object DriveLetter |
  Format-Table DriveLetter, FileSystemLabel, FileSystem,
    @{n='Größe GB';e={[math]::Round($_.Size/1GB,1)}}, @{n='Frei GB';e={[math]::Round($_.SizeRemaining/1GB,1)}},
    @{n='Frei %';e={[math]::Round($_.SizeRemaining/$_.Size*100)}} -AutoSize | Out-String -Width 200
` },
  'Python-Beispiel': { interpreter: 'python3', sudo: false, content: `import os, platform
print(platform.node(), platform.platform())
print("Hostname laut Verwaltung:", os.environ.get("ITM_HOST"))
` },
}

async function load() {
  try {
    scripts.value = await get('/scripts')
    if (can('operator')) hosts.value = await get('/hosts', { silent: true }).catch(() => [])
  } finally { loading.value = false }
}
onMounted(load)

const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return scripts.value.filter(s => !t || `${s.name} ${s.description || ''} ${s.interpreter}`.toLowerCase().includes(t))
})
const INT = { bash: '🐧', sh: '🐧', powershell: '🪟', python3: '🐍', perl: '🐫' }
const lines = s => (s.content || '').split('\n').length

function open(s) { cur.value = { ...s } }
function newScript(tpl) {
  if (!tpl) return
  cur.value = { name: tpl === 'Leer' ? 'Neues Skript' : tpl, description: '', timeout: 600, ...TEMPLATES[tpl] }
}
async function save() {
  const s = cur.value
  if (!s.name?.trim()) { toast('Name fehlt', 'error'); return }
  try {
    const saved = s.id ? await put(`/scripts/${s.id}`, s) : await post('/scripts', s)
    cur.value = saved
    toast('Gespeichert', 'success')
    scripts.value = await get('/scripts')
  } catch {}
}
async function remove() {
  if (!confirm(`Skript „${cur.value.name}“ löschen? Zugehörige Zeitpläne werden ebenfalls gelöscht.`)) return
  try { await del(`/scripts/${cur.value.id}`); cur.value = null; scripts.value = await get('/scripts') } catch {}
}
function tabKey(e) {
  const t = e.target, s = t.selectionStart
  cur.value.content = t.value.slice(0, s) + '    ' + t.value.slice(t.selectionEnd)
  requestAnimationFrame(() => { t.selectionStart = t.selectionEnd = s + 4 })
}

const runHosts = computed(() => {
  if (!runSel.value) return []
  const t = (runSel.value.q || '').toLowerCase().trim()
  return hosts.value.filter(h => !t || `${h.name} ${h.address || ''}`.toLowerCase().includes(t))
})
function startRun() { runSel.value = { host_ids: [], tags: [], q: '' } }
async function run() {
  if (!runSel.value.host_ids.length && !runSel.value.tags.length) return
  try {
    const r = await post(`/scripts/${cur.value.id}/run`, { host_ids: runSel.value.host_ids, tags: runSel.value.tags })
    runSel.value = null; cur.value = null
    router.push('/runs/' + r.run_id)
  } catch {}
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:18px;gap:10px">
    <div class="search"><input v-model="q" placeholder="Skripte durchsuchen …" /></div>
    <select v-if="can('admin')" class="right" style="width:auto" @change="newScript($event.target.value); $event.target.value = ''">
      <option value="">+ Neu aus Vorlage …</option>
      <option v-for="(_, k) in TEMPLATES" :key="k" :value="k">{{ k }}</option>
    </select>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:130px"></div></div>
  <div v-else-if="!shown.length" class="empty"><div class="big">❯_</div>Keine Skripte</div>

  <div v-else class="grid cards">
    <div v-for="s in shown" :key="s.id" class="ecard link" @click="open(s)">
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

  <!-- editor / viewer -->
  <Modal v-if="cur" :title="can('admin') ? (cur.id ? 'Skript bearbeiten' : 'Neues Skript') : cur.name" size="wide" @close="cur = null">
    <div class="form-grid">
      <label class="field"><span>Name</span><input v-model="cur.name" :disabled="!can('admin')" /></label>
      <label class="field"><span>Beschreibung</span><input v-model="cur.description" :disabled="!can('admin')" /></label>
      <label class="field"><span>Interpreter</span>
        <select v-model="cur.interpreter" :disabled="!can('admin')">
          <option>bash</option><option>sh</option><option>python3</option><option>perl</option>
          <option value="powershell">powershell (Windows / pwsh)</option>
        </select></label>
      <label class="field"><span>Timeout (s)</span><input v-model.number="cur.timeout" type="number" :disabled="!can('admin')" /></label>
    </div>
    <label class="row" style="gap:8px;margin:2px"><input type="checkbox" v-model="cur.sudo" :disabled="!can('admin')" style="width:auto" /> als root ausführen (sudo)</label>
    <div class="field" style="margin:0">
      <span>Inhalt <span class="muted small">– Variablen: $ITM_HOST, $ITM_HOST_ID</span></span>
      <textarea v-model="cur.content" class="code-block" spellcheck="false" :readonly="!can('admin')"
        style="width:100%;min-height:360px;white-space:pre;overflow:auto;resize:vertical" @keydown.tab.prevent="tabKey"></textarea>
    </div>
    <template #foot>
      <button v-if="cur.id && can('admin')" class="btn ghost" style="margin-right:auto;color:var(--crit)" @click="remove">Löschen</button>
      <router-link v-if="cur.id" :to="`/jobs?script=${cur.id}`" class="btn ghost">◷ Zeitplan</router-link>
      <button v-if="cur.id && can('operator')" class="btn ghost" @click="startRun">▶ Ausführen …</button>
      <button v-if="can('admin')" class="btn" @click="save">Speichern</button>
    </template>
  </Modal>

  <!-- run target picker -->
  <Modal v-if="runSel" :title="`„${cur.name}“ ausführen auf …`" @close="runSel = null">
    <div class="search" style="max-width:none"><input v-model="runSel.q" placeholder="Hosts filtern …" /></div>
    <div class="list" style="max-height:48vh;overflow:auto">
      <label v-for="h in runHosts" :key="h.id" class="list-row link" style="padding:8px 2px;cursor:pointer">
        <input type="checkbox" v-model="runSel.host_ids" :value="h.id" style="width:auto" />
        <span class="dot" :class="h.status === 'online' ? 'ok' : h.status === 'offline' ? 'crit' : ''"></span>
        <div class="grow" style="min-width:0"><div class="ellipsis">{{ h.name }}</div><div class="meta muted ellipsis">{{ h.address || h.os || '' }}</div></div>
      </label>
      <div v-if="!runHosts.length" class="empty" style="padding:24px">Keine Hosts</div>
    </div>
    <label class="field" style="margin:0"><span>oder nach Tags (kommagetrennt)</span>
      <input :value="runSel.tags.join(', ')" placeholder="z. B. linux, produktiv"
        @input="runSel.tags = $event.target.value.split(',').map(t => t.trim()).filter(Boolean)" /></label>
    <template #foot>
      <span class="muted small" style="margin-right:auto">{{ runSel.host_ids.length }} Host(s)<template v-if="runSel.tags.length"> + {{ runSel.tags.length }} Tag(s)</template></span>
      <button class="btn ghost" @click="runSel = null">Abbrechen</button>
      <button class="btn" :disabled="!runSel.host_ids.length && !runSel.tags.length" @click="run">Ausführen</button>
    </template>
  </Modal>
</template>

<style scoped>
.form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .form-grid { grid-template-columns: 1fr; } }
</style>
