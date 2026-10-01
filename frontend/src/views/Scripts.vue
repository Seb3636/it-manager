<script setup>
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { del, get, post, put } from '../api'
import HostSelect from '../components/HostSelect.vue'
import Modal from '../components/Modal.vue'
import { can, showRun, toast } from '../store'

const router = useRouter()
const scripts = ref([])
const hosts = ref([])
const cur = ref(null)
const runSel = ref(null)

const TEMPLATES = {
  'Leer': { interpreter: 'bash', sudo: false, content: '#!/bin/bash\nset -euo pipefail\n\n' },
  'System-Updates (apt, unbeaufsichtigt)': { interpreter: 'bash', sudo: true, content: `#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get -y -o Dpkg::Options::=--force-confold dist-upgrade
apt-get -y autoremove --purge
apt-get clean
[ -f /var/run/reboot-required ] && echo "HINWEIS: Neustart erforderlich" || true
` },
  'Docker aufräumen': { interpreter: 'bash', sudo: true, content: `#!/bin/bash
set -euo pipefail
docker system df
docker image prune -af --filter "until=168h"
docker builder prune -af --filter "until=168h"
docker system df
` },
  'Alle Compose-Stacks aktualisieren': { interpreter: 'bash', sudo: true, content: `#!/bin/bash
# Aktualisiert alle Compose-Stacks unterhalb von STACK_DIR (pull + up -d)
set -uo pipefail
STACK_DIR=/opt/stacks
rc=0
for f in "$STACK_DIR"/*/compose.y*ml "$STACK_DIR"/*/docker-compose.y*ml; do
  [ -f "$f" ] || continue
  d=$(dirname "$f")
  echo "== $d"
  (cd "$d" && docker compose pull -q && docker compose up -d --remove-orphans) || rc=1
done
docker image prune -f
exit $rc
` },
  'Speicherplatz-Report': { interpreter: 'bash', sudo: false, content: `#!/bin/bash
df -hT -x tmpfs -x devtmpfs -x overlay -x squashfs
echo
echo "Größte Verzeichnisse in /var:"
du -xh --max-depth=2 /var 2>/dev/null | sort -rh | head -15
` },
  'Backup /etc als tar.gz': { interpreter: 'bash', sudo: true, content: `#!/bin/bash
set -euo pipefail
DEST=/var/backups/itm
mkdir -p "$DEST"
tar czf "$DEST/etc-$(date +%F).tar.gz" /etc 2>/dev/null
find "$DEST" -name 'etc-*.tar.gz' -mtime +30 -delete
ls -lh "$DEST"
` },
  'Journal verkleinern': { interpreter: 'bash', sudo: true, content: 'journalctl --vacuum-time=14d\njournalctl --disk-usage\n' },
  'Windows: Datenträger-Report': { interpreter: 'powershell', sudo: false, content: `# läuft auf Windows-Hosts als SYSTEM
Get-Volume | Where-Object DriveLetter | Sort-Object DriveLetter |
  Format-Table DriveLetter, FileSystemLabel, FileSystem,
    @{n='Größe GB';e={[math]::Round($_.Size/1GB,1)}}, @{n='Frei GB';e={[math]::Round($_.SizeRemaining/1GB,1)}},
    @{n='Frei %';e={[math]::Round($_.SizeRemaining/$_.Size*100)}} -AutoSize | Out-String -Width 200
` },
  'Windows: Temp & Update-Cache aufräumen': { interpreter: 'powershell', sudo: true, content: `$before = (Get-PSDrive C).Free
Remove-Item "$env:WINDIR\\Temp\\*" -Recurse -Force -ErrorAction SilentlyContinue
Stop-Service wuauserv -Force
Remove-Item "$env:WINDIR\\SoftwareDistribution\\Download\\*" -Recurse -Force -ErrorAction SilentlyContinue
Start-Service wuauserv
Dism.exe /Online /Cleanup-Image /StartComponentCleanup
$freed = ((Get-PSDrive C).Free - $before) / 1GB
"Freigegeben: {0:N2} GB" -f $freed
` },
  'Windows: gestoppte Autostart-Dienste starten': { interpreter: 'powershell', sudo: true, content: `$svc = Get-CimInstance Win32_Service -Filter "StartMode='Auto' AND State='Stopped'" | Where-Object { $_.ExitCode -ne 0 }
foreach ($s in $svc) { "Starte $($s.Name) ($($s.DisplayName))"; Start-Service -Name $s.Name -ErrorAction Continue }
if (-not $svc) { 'Alle Autostart-Dienste laufen.' }
` },
  'Python-Beispiel': { interpreter: 'python3', sudo: false, content: `import os, platform
print(platform.node(), platform.platform())
print("Hostname laut Verwaltung:", os.environ.get("ITM_HOST"))
` },
}

async function load() {
  scripts.value = await get('/scripts')
  hosts.value = await get('/hosts')
}
onMounted(load)

function select(s) { cur.value = { ...s } }
function newScript(tpl = 'Leer') { cur.value = { name: tpl === 'Leer' ? 'Neues Skript' : tpl, description: '', timeout: 600, ...TEMPLATES[tpl] } }
async function save() {
  const s = cur.value
  cur.value = s.id ? await put(`/scripts/${s.id}`, s) : await post('/scripts', s)
  toast('Gespeichert', 'success')
  scripts.value = await get('/scripts')
}
async function remove() {
  if (!confirm(`Skript ${cur.value.name} löschen? Zugehörige Zeitpläne werden ebenfalls gelöscht.`)) return
  await del(`/scripts/${cur.value.id}`)
  cur.value = null
  load()
}
async function run() {
  const r = await post(`/scripts/${cur.value.id}/run`, runSel.value)
  runSel.value = null
  showRun(r.run_id)
}
function tab(e) {
  const t = e.target, s = t.selectionStart
  t.value = t.value.slice(0, s) + '    ' + t.value.slice(t.selectionEnd)
  t.selectionStart = t.selectionEnd = s + 4
  cur.value.content = t.value
}
</script>

<template>
  <div class="page-head"><h1>Skripte</h1><div class="spacer"></div>
    <select v-if="can('admin')" style="width:auto" @change="newScript($event.target.value); $event.target.value = ''">
      <option value="">+ Neu aus Vorlage…</option><option v-for="(_, k) in TEMPLATES" :key="k">{{ k }}</option>
    </select>
  </div>
  <div class="grid" style="grid-template-columns: minmax(220px, 280px) 1fr">
    <div class="card" style="padding:8px">
      <div v-for="s in scripts" :key="s.id" class="nav"><a href="#" :class="{ 'router-link-active': cur?.id === s.id }" @click.prevent="select(s)">
        <span class="ico">{{ s.interpreter === 'python3' ? 'py' : s.interpreter === 'powershell' ? 'PS' : '$' }}</span>{{ s.name }}</a></div>
      <div v-if="!scripts.length" class="empty small">Noch keine Skripte</div>
    </div>
    <div v-if="cur" class="card">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="cur.name" :disabled="!can('admin')" /></label>
        <label class="field"><span>Beschreibung</span><input v-model="cur.description" :disabled="!can('admin')" /></label>
        <label class="field"><span>Interpreter</span><select v-model="cur.interpreter" :disabled="!can('admin')"><option>bash</option><option>sh</option><option>python3</option><option>perl</option><option value="powershell">powershell (Windows / pwsh)</option></select></label>
        <label class="field"><span>Timeout (s)</span><input v-model.number="cur.timeout" type="number" :disabled="!can('admin')" /></label>
        <label class="check full"><input v-model="cur.sudo" type="checkbox" :disabled="!can('admin')" /> als root ausführen (sudo)</label>
        <label class="field full"><span>Inhalt <span class="hint">– Variablen: $ITM_HOST, $ITM_HOST_ID</span></span>
          <textarea v-model="cur.content" class="code" style="min-height:420px" spellcheck="false" :readonly="!can('admin')" @keydown.tab.prevent="tab"></textarea></label>
      </div>
      <div class="row mt">
        <button v-if="can('admin')" class="primary" @click="save">Speichern</button>
        <button v-if="cur.id && can('operator')" @click="runSel = { host_ids: [], tags: [] }">▶ Ausführen…</button>
        <router-link v-if="cur.id" :to="`/jobs?script=${cur.id}`" class="btn">◷ Zeitplan anlegen</router-link>
        <div class="spacer" style="flex:1"></div>
        <button v-if="cur.id && can('admin')" class="danger" @click="remove">Löschen</button>
      </div>
    </div>
    <div v-else class="card empty">Skript wählen oder neu anlegen</div>
  </div>

  <Modal v-if="runSel" :title="`„${cur.name}“ ausführen auf…`" size="wide" @close="runSel = null">
    <HostSelect v-model:host-ids="runSel.host_ids" v-model:tags="runSel.tags" :hosts="hosts" />
    <template #foot><button @click="runSel = null">Abbrechen</button>
      <button class="primary" :disabled="!runSel.host_ids.length && !runSel.tags.length" @click="run">Ausführen</button></template>
  </Modal>
</template>
