<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import { can, toast } from '../store'

const items = ref([])
const hosts = ref([])
const edit = ref(null)
const TYPES = {
  sftp: 'Linux (SFTP/SSH)', windows: 'Windows (IIS / Zertifikatsspeicher / Dateien)', sophos: 'Sophos Firewall (XGS/XG)', proxmox: 'Proxmox VE', npm: 'Nginx Proxy Manager', homeassistant: 'Home Assistant', webhook: 'Webhook',
}
const DEFAULTS = {
  sftp: { directory: '/etc/ssl/itm', cert_mode: '644', key_mode: '600', owner: 'root:root', sudo: true, post_command: 'systemctl reload nginx' },
  sophos: { url: 'https://firewall.example.local:4444', username: 'api-user', verify_tls: false },
  proxmox: { url: 'https://pve.example.local:8006', node: 'pve', token_id: 'root@pam!itm', verify_tls: false },
  npm: { url: 'http://192.168.250.10:81', username: '', verify_tls: false },
  homeassistant: { directory: '/ssl', cert_name: 'fullchain.pem', key_name: 'privkey.pem', restart: true, restart_command: 'ha core restart', sudo: false },
  webhook: { url: '', verify_tls: true, include_key: true },
  windows: { import_store: true, iis_site: '', iis_port: 443, iis_hostname: '', iis_sni: true, rdp: false, directory: '', formats: [], remove_old: true, post_command: '' },
}
const SECRETS = { sophos: ['password'], proxmox: ['token_secret'], npm: ['password'], webhook: ['auth_header'], sftp: [], windows: ['pfx_password'], homeassistant: [] }
const winHosts = () => hosts.value.filter(h => h.platform === 'windows')
const pveHosts = () => hosts.value.filter(h => h.proxmox)

async function load() { items.value = await get('/targets'); hosts.value = await get('/hosts') }
onMounted(load)

function open(t) {
  edit.value = t ? { ...t, config: { ...t.config }, secrets: {} } : { name: '', type: 'sftp', host_id: null, config: { ...DEFAULTS.sftp }, secrets: {} }
}
function changeType() { edit.value.config = { ...DEFAULTS[edit.value.type] }; edit.value.host_id = null }
async function save() {
  const d = edit.value
  d.id ? await put(`/targets/${d.id}`, d) : await post('/targets', d)
  edit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function remove(t) {
  if (!confirm(`Ziel ${t.name} löschen? Zugehörige Zertifikats-Verteilungen werden entfernt.`)) return
  await del(`/targets/${t.id}`)
  load()
}
const hostName = id => hosts.value.find(h => h.id === id)?.name
</script>

<template>
  <div class="page-head"><h1>Verteilziele</h1><div class="spacer"></div>
    <button v-if="can('admin')" class="primary" @click="open()">+ Ziel</button></div>
  <p class="muted">Systeme, auf die Zertifikate automatisch nach Ausstellung/Erneuerung verteilt werden. Die Zuordnung erfolgt am Zertifikat.</p>
  <div class="card table-wrap">
    <table>
      <thead><tr><th>Name</th><th>Typ</th><th>Ziel</th><th></th></tr></thead>
      <tr v-for="t in items" :key="t.id">
        <td><strong>{{ t.name }}</strong></td>
        <td><span class="badge">{{ TYPES[t.type] }}</span></td>
        <td class="small mono">{{ t.type === 'sftp' ? `${hostName(t.host_id) || '?'}:${t.config.directory || ''}`
          : t.type === 'windows' ? [hostName(t.host_id) || '?', t.config.iis_site && `IIS ${t.config.iis_site}`, t.config.rdp && 'RDP', t.config.directory].filter(Boolean).join(' · ')
          : t.type === 'proxmox' && t.host_id ? `Host ${hostName(t.host_id) || '?'}${t.config.node ? ' · ' + t.config.node : ' · alle Nodes'}`
          : t.type === 'npm' ? `${t.config.url || '?'}${t.config.username ? ' · ' + t.config.username : ''}`
          : t.type === 'homeassistant' ? `${hostName(t.host_id) || '?'}:${t.config.directory || '/ssl'}${t.config.restart === false ? '' : ' · Neustart'}` : t.config.url }}</td>
        <td class="right nowrap" v-if="can('admin')"><button class="sm" @click="open(t)">Bearbeiten</button> <button class="sm danger" @click="remove(t)">Löschen</button></td>
      </tr>
      <tr v-if="!items.length"><td colspan="4" class="empty">Noch keine Ziele</td></tr>
    </table>
  </div>

  <Modal v-if="edit" :title="edit.id ? 'Ziel bearbeiten' : 'Neues Verteilziel'" size="wide" @close="edit = null">
    <form class="form two" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="edit.name" required /></label>
      <label class="field"><span>Typ</span><select v-model="edit.type" @change="changeType"><option v-for="(l, k) in TYPES" :key="k" :value="k">{{ l }}</option></select></label>

      <template v-if="edit.type === 'sftp'">
        <label class="field full"><span>Host (verwendet dessen SSH-Zugang)</span>
          <select v-model="edit.host_id" required><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select></label>
        <label class="field full"><span>Standard-Verzeichnis</span><input v-model="edit.config.directory" class="mono" />
          <span class="hint">Dateien: &lt;domain&gt;.crt, .key, .chain.pem, .fullchain.pem — pro Zertifikat einzeln überschreibbar</span></label>
        <label class="field"><span>Besitzer (user:group)</span><input v-model="edit.config.owner" class="mono" /></label>
        <label class="check" style="align-self:end"><input v-model="edit.config.sudo" type="checkbox" /> per sudo schreiben</label>
        <label class="field"><span>Rechte Zertifikat</span><input v-model="edit.config.cert_mode" class="mono" /></label>
        <label class="field"><span>Rechte Schlüssel</span><input v-model="edit.config.key_mode" class="mono" /></label>
        <label class="field full"><span>Befehl nach Deployment (optional)</span><input v-model="edit.config.post_command" class="mono" placeholder="systemctl reload nginx" /></label>
      </template>

      <template v-if="edit.type === 'windows'">
        <label class="field full"><span>Windows-Host (verwendet dessen SSH-Zugang, Administrator nötig)</span>
          <select v-model="edit.host_id" required><option v-for="h in winHosts()" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select>
          <span v-if="!winHosts().length" class="hint">Noch kein Host mit Betriebssystem „Windows“ – unter Hosts anlegen.</span></label>
        <label class="check full"><input v-model="edit.config.import_store" type="checkbox" /> In den Zertifikatsspeicher des Computers importieren (LocalMachine\My)</label>
        <label class="field"><span>IIS-Site (optional)</span><input v-model="edit.config.iis_site" placeholder="Default Web Site" /></label>
        <label class="field"><span>HTTPS-Port</span><input v-model.number="edit.config.iis_port" type="number" /></label>
        <label class="field"><span>Hostname der Bindung (optional)</span><input v-model="edit.config.iis_hostname" placeholder="www.firma.de" /></label>
        <label class="check" style="align-self:end"><input v-model="edit.config.iis_sni" type="checkbox" /> SNI (mehrere Zertifikate auf Port 443)</label>
        <label class="check full"><input v-model="edit.config.rdp" type="checkbox" /> Als Remotedesktop-Zertifikat setzen (RDP)</label>
        <label class="field full"><span>Zusätzlich als Dateien ablegen in (optional)</span><input v-model="edit.config.directory" class="mono" placeholder="C:\Certs" /></label>
        <div v-if="edit.config.directory" class="field full"><span>Formate</span><div class="row">
          <label class="check"><input v-model="edit.config.formats" type="checkbox" value="pem" /> PEM (.crt, .key, .chain.pem, .fullchain.pem)</label>
          <label class="check"><input v-model="edit.config.formats" type="checkbox" value="pfx" /> PFX</label></div></div>
        <label v-if="edit.config.formats?.includes('pfx')" class="field full"><span>Passwort für die PFX-Datei{{ edit.secret_keys?.includes('pfx_password') ? ' (gesetzt)' : '' }}</span>
          <input v-model="edit.secrets.pfx_password" type="password" placeholder="leer = ohne Passwort" /></label>
        <label class="check full"><input v-model="edit.config.remove_old" type="checkbox" /> Vorherige Version aus dem Zertifikatsspeicher entfernen</label>
        <label class="field full"><span>PowerShell danach (optional)</span><input v-model="edit.config.post_command" class="mono" placeholder="Restart-Service W3SVC" /></label>
        <p class="hint full">IIS-Bindung wird angelegt, falls sie fehlt, sonst wird nur das Zertifikat getauscht. Schlüsseldateien sind nur für Administratoren/SYSTEM lesbar.
          Site, Hostname und Ordner lassen sich pro Zertifikat überschreiben.</p>
      </template>

      <template v-if="edit.type === 'sophos'">
        <label class="field full"><span>URL Webadmin (inkl. Port)</span><input v-model="edit.config.url" class="mono" /></label>
        <label class="field"><span>API-Benutzer</span><input v-model="edit.config.username" /></label>
        <label class="field"><span>Passwort{{ edit.secret_keys?.includes('password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.password" type="password" /></label>
        <label class="check full"><input v-model="edit.config.verify_tls" type="checkbox" /> TLS-Zertifikat der Firewall prüfen</label>
        <p class="hint full">Auf der Sophos: <em>Administration → Backup &amp; firmware → API</em> aktivieren und die IP dieses Servers erlauben. Das Zertifikat erscheint unter <em>Certificates</em> und kann dann in WAF-Regeln, SSL-VPN, Admin-Konsole usw. ausgewählt werden. Bei Erneuerung wird es unter gleichem Namen aktualisiert.</p>
      </template>

      <template v-if="edit.type === 'proxmox'">
        <label class="field full"><span>Proxmox-Server</span>
          <select v-model="edit.host_id" @change="edit.host_id && edit.config.node === 'pve' && (edit.config.node = '')"><option :value="null">– manuell (URL & Token eingeben) –</option>
            <option v-for="h in pveHosts()" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }}) – Proxmox-Host</option></select>
          <span class="hint">Proxmox-Hosts verwenden den dort eingerichteten API-Zugang (auch über den Agent-Kanal).</span></label>
        <template v-if="!edit.host_id">
          <label class="field full"><span>URL</span><input v-model="edit.config.url" class="mono" /></label>
          <label class="field"><span>API-Token-ID</span><input v-model="edit.config.token_id" class="mono" placeholder="root@pam!itm" /></label>
          <label class="field"><span>Token-Secret{{ edit.secret_keys?.includes('token_secret') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.token_secret" type="password" /></label>
          <label class="check full"><input v-model="edit.config.verify_tls" type="checkbox" /> TLS prüfen</label>
        </template>
        <label class="field full"><span>Node(s), kommagetrennt{{ edit.host_id ? ' – leer = alle Nodes des Clusters' : '' }}</span><input v-model="edit.config.node" /></label>
        <p class="hint full">Token benötigt die Berechtigung <code>Sys.Modify</code> auf /nodes/&lt;node&gt;. pveproxy wird automatisch neu gestartet.</p>
      </template>

      <template v-if="edit.type === 'npm'">
        <label class="field full"><span>URL der Admin-Oberfläche (inkl. Port)</span><input v-model="edit.config.url" class="mono" placeholder="http://192.168.250.10:81" /></label>
        <label class="field"><span>Benutzer (E-Mail)</span><input v-model="edit.config.username" autocomplete="off" placeholder="admin@firma.de" /></label>
        <label class="field"><span>Passwort{{ edit.secret_keys?.includes('password') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.password" type="password" autocomplete="new-password" /></label>
        <label class="field full"><span>Name im Nginx Proxy Manager (optional)</span><input v-model="edit.config.nice_name" placeholder="= Zertifikatsname" />
          <span class="hint">Leer = Name des Zertifikats. Pro Zertifikat überschreibbar.</span></label>
        <label class="check full"><input v-model="edit.config.verify_tls" type="checkbox" /> TLS-Zertifikat der Admin-Oberfläche prüfen</label>
        <p class="hint full">Das Zertifikat wird als „Custom“-Zertifikat angelegt und bei jeder Erneuerung unter gleichem Namen aktualisiert (nginx wird automatisch neu geladen). Danach lässt es sich im Nginx Proxy Manager den Proxy-Hosts zuweisen. Der NPM-Benutzer braucht Rechte auf „SSL-Zertifikate“.</p>
      </template>

      <template v-if="edit.type === 'homeassistant'">
        <label class="field full"><span>Home-Assistant-Host (verwendet dessen SSH-Zugang)</span>
          <select v-model="edit.host_id" required><option v-for="h in hosts" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option></select>
          <span class="hint">SSH z. B. über das Add-on „Advanced SSH &amp; Web Terminal“. In configuration.yaml darauf verweisen: http: ssl_certificate / ssl_key</span></label>
        <label class="field full"><span>Verzeichnis</span><input v-model="edit.config.directory" class="mono" placeholder="/ssl" /></label>
        <label class="field"><span>Dateiname Zertifikat (fullchain)</span><input v-model="edit.config.cert_name" class="mono" placeholder="fullchain.pem" /></label>
        <label class="field"><span>Dateiname Schlüssel</span><input v-model="edit.config.key_name" class="mono" placeholder="privkey.pem" /></label>
        <label class="check full"><input v-model="edit.config.restart" type="checkbox" /> Home Assistant Core danach neu starten</label>
        <label v-if="edit.config.restart" class="field full"><span>Neustart-Befehl</span><input v-model="edit.config.restart_command" class="mono" placeholder="ha core restart" />
          <span class="hint">HA OS / Supervised: ha core restart · Container-Installation z. B. docker restart homeassistant</span></label>
        <label class="check full"><input v-model="edit.config.sudo" type="checkbox" /> per sudo schreiben (meist aus – Add-on-SSH ist bereits root)</label>
      </template>

      <template v-if="edit.type === 'webhook'">
        <label class="field full"><span>URL (POST, JSON)</span><input v-model="edit.config.url" class="mono" /></label>
        <label class="field full"><span>Authorization-Header{{ edit.secret_keys?.includes('auth_header') ? ' (gesetzt)' : '' }}</span><input v-model="edit.secrets.auth_header" type="password" placeholder="Bearer …" /></label>
        <label class="check"><input v-model="edit.config.include_key" type="checkbox" /> privaten Schlüssel mitsenden</label>
        <label class="check"><input v-model="edit.config.verify_tls" type="checkbox" /> TLS prüfen</label>
      </template>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Speichern</button></template>
  </Modal>
</template>
