<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, toast } from '../store'
import Modal from '../components/Modal.vue'

const items = ref([])
const hosts = ref([])
const loading = ref(true)
const edit = ref(null)
const TYPES = { sftp: 'Linux (SFTP/SSH)', windows: 'Windows (IIS / Speicher / Dateien)', sophos: 'Sophos Firewall', proxmox: 'Proxmox VE', npm: 'Nginx Proxy Manager', homeassistant: 'Home Assistant', webhook: 'Webhook' }
const DEFAULTS = {
  sftp: { directory: '/etc/ssl/itm', cert_mode: '644', key_mode: '600', owner: 'root:root', sudo: true, post_command: 'systemctl reload nginx' },
  sophos: { url: 'https://firewall.example.local:4444', username: 'api-user', verify_tls: false },
  proxmox: { url: 'https://pve.example.local:8006', node: 'pve', token_id: 'root@pam!itm', verify_tls: false },
  npm: { url: 'http://192.168.250.10:81', username: '', verify_tls: false },
  homeassistant: { directory: '/ssl', cert_name: 'fullchain.pem', key_name: 'privkey.pem', restart: true, restart_command: 'ha core restart', sudo: false },
  webhook: { url: '', verify_tls: true, include_key: true },
  windows: { import_store: true, iis_site: '', iis_port: 443, iis_hostname: '', iis_sni: true, rdp: false, directory: '', formats: [], remove_old: true, post_command: '' },
}
const winHosts = () => hosts.value.filter(h => h.platform === 'windows')
const pveHosts = () => hosts.value.filter(h => h.proxmox)

async function load() { try { items.value = await get('/targets'); hosts.value = await get('/hosts', { silent: true }).catch(() => []) } finally { loading.value = false } }
onMounted(load)

function open(t) { edit.value = t ? { ...t, config: { ...t.config }, secrets: {} } : { name: '', type: 'sftp', host_id: null, config: { ...DEFAULTS.sftp }, secrets: {} } }
function changeType() { edit.value.config = { ...DEFAULTS[edit.value.type] }; edit.value.host_id = null }
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  const d = edit.value
  try { d.id ? await put(`/targets/${d.id}`, d) : await post('/targets', d); edit.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function remove(t) {
  if (!confirm(`Ziel „${t.name}“ löschen? Zugehörige Zertifikats-Verteilungen werden entfernt.`)) return
  try { await del(`/targets/${t.id}`); load() } catch {}
}
const hostName = id => hosts.value.find(h => h.id === id)?.name
function line(t) {
  return t.type === 'sftp' ? `${hostName(t.host_id) || '?'}:${t.config.directory || ''}`
    : t.type === 'windows' ? [hostName(t.host_id) || '?', t.config.iis_site && `IIS ${t.config.iis_site}`, t.config.rdp && 'RDP', t.config.directory].filter(Boolean).join(' · ')
    : t.type === 'proxmox' && t.host_id ? `Host ${hostName(t.host_id) || '?'}${t.config.node ? ' · ' + t.config.node : ' · alle Nodes'}`
    : t.type === 'npm' ? `${t.config.url || '?'}${t.config.username ? ' · ' + t.config.username : ''}`
    : t.type === 'homeassistant' ? `${hostName(t.host_id) || '?'}:${t.config.directory || '/ssl'}${t.config.restart === false ? '' : ' · Neustart'}` : t.config.url
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">Verteilziele</h2>
      <div class="muted small" style="margin-top:2px;max-width:76ch">Systeme, auf die Zertifikate nach Ausstellung/Erneuerung automatisch verteilt werden. Die Zuordnung erfolgt am Zertifikat.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open()">+ Ziel</button>
  </div>

  <div v-if="loading" class="grid cards" style="margin-top:14px"><div v-for="i in 2" :key="i" class="skeleton" style="height:70px"></div></div>
  <div v-else-if="!items.length" class="empty" style="margin-top:20px"><div class="big">⇪</div>Noch keine Ziele</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="t in items" :key="t.id" class="list-row" style="padding:10px 2px">
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ t.name }}</strong> <span class="badge" style="margin-left:4px">{{ TYPES[t.type] }}</span></div>
          <div class="meta muted ellipsis mono">{{ line(t) }}</div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button class="icon-btn sm" title="Bearbeiten" @click="open(t)">✎</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(t)">🗑</button>
        </div>
      </div>
    </div>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'Ziel bearbeiten' : 'Neues Verteilziel'" size="wide" @close="edit = null">
    <div class="fg2">
      <label class="field"><span>Name</span><input v-model="edit.name" /></label>
      <label class="field"><span>Typ</span><select v-model="edit.type" @change="changeType"><option v-for="(l, k) in TYPES" :key="k" :value="k">{{ l }}</option></select></label>
    </div>

    <template v-if="edit.type === 'sftp'">
      <label class="field"><span>Host (verwendet dessen SSH-Zugang)</span>
        <select v-model="edit.host_id"><option :value="null">– wählen –</option><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <label class="field"><span>Standard-Verzeichnis</span><input v-model="edit.config.directory" class="mono" /></label>
      <div class="fg2">
        <label class="field"><span>Besitzer (user:group)</span><input v-model="edit.config.owner" class="mono" /></label>
        <label class="row" style="gap:6px;align-self:end"><input v-model="edit.config.sudo" type="checkbox" style="width:auto" /> per sudo schreiben</label>
        <label class="field"><span>Rechte Zertifikat</span><input v-model="edit.config.cert_mode" class="mono" /></label>
        <label class="field"><span>Rechte Schlüssel</span><input v-model="edit.config.key_mode" class="mono" /></label>
      </div>
      <label class="field"><span>Befehl nach Deployment (optional)</span><input v-model="edit.config.post_command" class="mono" placeholder="systemctl reload nginx" /></label>
    </template>

    <template v-if="edit.type === 'windows'">
      <label class="field"><span>Windows-Host (SSH, Administrator nötig)</span>
        <select v-model="edit.host_id"><option :value="null">– wählen –</option><option v-for="h in winHosts()" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <label class="row" style="gap:6px"><input v-model="edit.config.import_store" type="checkbox" style="width:auto" /> In Computer-Zertifikatsspeicher importieren (LocalMachine\My)</label>
      <div class="fg2">
        <label class="field"><span>IIS-Site (optional)</span><input v-model="edit.config.iis_site" placeholder="Default Web Site" /></label>
        <label class="field"><span>HTTPS-Port</span><input v-model.number="edit.config.iis_port" type="number" /></label>
        <label class="field"><span>Hostname der Bindung (optional)</span><input v-model="edit.config.iis_hostname" placeholder="www.firma.de" /></label>
        <label class="row" style="gap:6px;align-self:end"><input v-model="edit.config.iis_sni" type="checkbox" style="width:auto" /> SNI</label>
      </div>
      <label class="row" style="gap:6px"><input v-model="edit.config.rdp" type="checkbox" style="width:auto" /> Als RDP-Zertifikat setzen</label>
      <label class="field"><span>Zusätzlich als Dateien ablegen in (optional)</span><input v-model="edit.config.directory" class="mono" placeholder="C:\Certs" /></label>
      <div v-if="edit.config.directory" class="field"><span>Formate</span>
        <div class="row wrap" style="gap:12px">
          <label class="row" style="gap:6px"><input v-model="edit.config.formats" type="checkbox" value="pem" style="width:auto" /> PEM</label>
          <label class="row" style="gap:6px"><input v-model="edit.config.formats" type="checkbox" value="pfx" style="width:auto" /> PFX</label></div></div>
      <label v-if="edit.config.formats?.includes('pfx')" class="field"><span>PFX-Passwort{{ edit.secret_keys?.includes('pfx_password') ? ' (gesetzt)' : '' }}</span>
        <input v-model="edit.secrets.pfx_password" type="password" placeholder="leer = ohne Passwort" /></label>
      <label class="row" style="gap:6px"><input v-model="edit.config.remove_old" type="checkbox" style="width:auto" /> Vorherige Version aus dem Speicher entfernen</label>
      <label class="field"><span>PowerShell danach (optional)</span><input v-model="edit.config.post_command" class="mono" placeholder="Restart-Service W3SVC" /></label>
    </template>

    <template v-if="edit.type === 'sophos'">
      <label class="field"><span>URL Webadmin (inkl. Port)</span><input v-model="edit.config.url" class="mono" /></label>
      <div class="fg2">
        <label class="field"><span>API-Benutzer</span><input v-model="edit.config.username" /></label>
        <label class="field"><span>Passwort{{ edit.secret_keys?.includes('password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.password" type="password" /></label>
      </div>
      <label class="row" style="gap:6px"><input v-model="edit.config.verify_tls" type="checkbox" style="width:auto" /> TLS-Zertifikat der Firewall prüfen</label>
    </template>

    <template v-if="edit.type === 'proxmox'">
      <label class="field"><span>Proxmox-Server</span>
        <select v-model="edit.host_id"><option :value="null">– manuell (URL & Token) –</option>
          <option v-for="h in pveHosts()" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <template v-if="!edit.host_id">
        <label class="field"><span>URL</span><input v-model="edit.config.url" class="mono" /></label>
        <div class="fg2">
          <label class="field"><span>API-Token-ID</span><input v-model="edit.config.token_id" class="mono" placeholder="root@pam!itm" /></label>
          <label class="field"><span>Token-Secret{{ edit.secret_keys?.includes('token_secret') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.token_secret" type="password" /></label>
        </div>
        <label class="row" style="gap:6px"><input v-model="edit.config.verify_tls" type="checkbox" style="width:auto" /> TLS prüfen</label>
      </template>
      <label class="field"><span>Node(s), kommagetrennt{{ edit.host_id ? ' – leer = alle Nodes' : '' }}</span><input v-model="edit.config.node" /></label>
    </template>

    <template v-if="edit.type === 'npm'">
      <label class="field"><span>URL der Admin-Oberfläche (inkl. Port)</span><input v-model="edit.config.url" class="mono" placeholder="http://192.168.250.10:81" /></label>
      <div class="fg2">
        <label class="field"><span>Benutzer (E-Mail)</span><input v-model="edit.config.username" autocomplete="off" /></label>
        <label class="field"><span>Passwort{{ edit.secret_keys?.includes('password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.password" type="password" autocomplete="new-password" /></label>
      </div>
      <label class="field"><span>Name im NPM (optional, leer = Zertifikatsname)</span><input v-model="edit.config.nice_name" /></label>
      <label class="row" style="gap:6px"><input v-model="edit.config.verify_tls" type="checkbox" style="width:auto" /> TLS der Admin-Oberfläche prüfen</label>
    </template>

    <template v-if="edit.type === 'homeassistant'">
      <label class="field"><span>Home-Assistant-Host (verwendet dessen SSH-Zugang)</span>
        <select v-model="edit.host_id"><option :value="null">– wählen –</option><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
      <div class="muted small" style="margin:-4px 0 4px">SSH z. B. über das Add-on „Advanced SSH &amp; Web Terminal". In <span class="mono">configuration.yaml</span> auf die Dateien verweisen: <span class="mono">http: ssl_certificate / ssl_key</span>.</div>
      <label class="field"><span>Verzeichnis</span><input v-model="edit.config.directory" class="mono" placeholder="/ssl" /></label>
      <div class="fg2">
        <label class="field"><span>Dateiname Zertifikat (fullchain)</span><input v-model="edit.config.cert_name" class="mono" placeholder="fullchain.pem" /></label>
        <label class="field"><span>Dateiname Schlüssel</span><input v-model="edit.config.key_name" class="mono" placeholder="privkey.pem" /></label>
      </div>
      <label class="row" style="gap:6px"><input v-model="edit.config.restart" type="checkbox" style="width:auto" /> Home Assistant Core danach neu starten</label>
      <label v-if="edit.config.restart" class="field"><span>Neustart-Befehl</span><input v-model="edit.config.restart_command" class="mono" placeholder="ha core restart" /></label>
      <div v-if="edit.config.restart" class="muted small" style="margin-top:-4px">HA OS / Supervised: <span class="mono">ha core restart</span> · Container-Installation z. B. <span class="mono">docker restart homeassistant</span>.</div>
      <label class="row" style="gap:6px"><input v-model="edit.config.sudo" type="checkbox" style="width:auto" /> per sudo schreiben (meist aus – Add-on-SSH ist bereits root)</label>
    </template>

    <template v-if="edit.type === 'webhook'">
      <label class="field"><span>URL (POST, JSON)</span><input v-model="edit.config.url" class="mono" /></label>
      <label class="field"><span>Authorization-Header{{ edit.secret_keys?.includes('auth_header') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.auth_header" type="password" placeholder="Bearer …" /></label>
      <label class="row" style="gap:6px"><input v-model="edit.config.include_key" type="checkbox" style="width:auto" /> privaten Schlüssel mitsenden</label>
      <label class="row" style="gap:6px"><input v-model="edit.config.verify_tls" type="checkbox" style="width:auto" /> TLS prüfen</label>
    </template>

    <template #foot><button class="btn ghost" @click="edit = null">Abbrechen</button><button class="btn" @click="save">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
