<script setup>
// Host settings card: remote desktop (RDP/VNC) – protocol, credentials, reachability test, enable RDP on Windows
import { computed, onMounted, ref } from 'vue'
import { get, post, put } from '../api'
import { toast } from '../store'

const props = defineProps({ host: Object })
const emit = defineEmits(['saved'])
const cfg = ref(null)
const form = ref(null)
const busy = ref('')
const isWin = computed(() => props.host.platform === 'windows')

async function load() {
  cfg.value = await get(`/hosts/${props.host.id}/desktop`)
  form.value = { ...cfg.value, port: cfg.value.port, target: cfg.value.target || '', password: '', save_password: cfg.value.has_password }
}
onMounted(load)

function protoChanged() { form.value.port = form.value.protocol === 'rdp' ? 3389 : 5900 }
async function save() {
  busy.value = 'save'
  try {
    const body = { ...form.value, password: form.value.password || null, target: form.value.target || null }
    cfg.value = await put(`/hosts/${props.host.id}/desktop`, body)
    form.value.password = ''
    toast('Fernsteuerung gespeichert', 'success')
    emit('saved')
  } finally { busy.value = '' }
}
async function test() {
  busy.value = 'test'
  try { toast((await post(`/hosts/${props.host.id}/desktop/test`)).message, 'success') } finally { busy.value = '' }
}
const assistPossible = computed(() => cfg.value?.assist_possible)
async function assistAction(action) {
  const q = { install: cfg.value?.assist?.installed ? `Assistenz auf ${props.host.name} neu einrichten? (Konfiguration und Passwort werden neu geschrieben)` : `UltraVNC auf ${props.host.name} installieren?\n\nDownload vom Hersteller (uvnc.eu), Prüfsumme wird kontrolliert. UltraVNC lauscht nur lokal, `
      + 'läuft nur während einer Sitzung, und der Benutzer muss jede Verbindung am PC bestätigen.',
    uninstall: `UltraVNC von ${props.host.name} entfernen?` }[action]
  if (q && !confirm(q)) return
  busy.value = `assist-${action}`
  try {
    const r = await post(`/hosts/${props.host.id}/assist/${action}`)
    toast(r.message || (r.installed ? `UltraVNC ${r.version}, Dienst: ${r.service}, Konfiguration: ${r.config_problem || 'sicher'}` : 'nicht installiert'),
      r.config_problem ? 'error' : 'success')
    await load(); emit('saved')
  } finally { busy.value = '' }
}

async function enableRdp() {
  if (!confirm(`RDP auf ${props.host.name} aktivieren (Remotedesktop an, NLA an, Firewall-Regel „Remotedesktop“ frei)?`)) return
  busy.value = 'rdp'
  try { toast((await post(`/hosts/${props.host.id}/desktop/enable-rdp`)).message, 'success') } finally { busy.value = '' }
}
</script>

<template>
  <div class="card">
    <h2>Fernsteuerung (Bildschirm)</h2>
    <p class="muted small">Desktop des Hosts im Browser – RDP (Windows Server/Pro, xrdp, KDE krdp, GNOME) oder VNC.
      {{ host.transport === 'agent' ? 'Läuft über den Agent-Kanal: keine offenen Ports nötig, der Agent verbindet sich lokal.' : 'Der IT-Manager verbindet sich direkt mit dem Host.' }}</p>
    <form v-if="form" class="form" @submit.prevent="save">
      <label class="check"><input v-model="form.enabled" type="checkbox" /> Fernsteuerung aktiv (Reiter „Bildschirm“, nur Administratoren)</label>
      <div class="form two">
        <label class="field"><span>Protokoll</span>
          <select v-model="form.protocol" @change="protoChanged"><option value="rdp">RDP</option><option value="vnc">VNC</option></select></label>
        <label class="field"><span>Port</span><input v-model.number="form.port" type="number" min="1" max="65535" /></label>
        <label class="field"><span>Benutzer</span><input v-model="form.username" autocomplete="off" :placeholder="form.protocol === 'rdp' ? 'Administrator' : 'meist leer'" /></label>
        <label v-if="form.protocol === 'rdp'" class="field"><span>Domäne (optional)</span><input v-model="form.domain" autocomplete="off" /></label>
        <label class="field"><span>Passwort{{ cfg.has_password ? ' (leer = unverändert)' : '' }}</span>
          <input v-model="form.password" type="password" autocomplete="new-password" :disabled="!form.save_password" /></label>
        <label class="check" style="align-self:end"><input v-model="form.save_password" type="checkbox" /> Passwort verschlüsselt speichern
          <span class="muted small">(sonst Abfrage bei jeder Verbindung)</span></label>
      </div>
      <details class="small">
        <summary>Erweitert</summary>
        <div class="form two mt">
          <label class="field"><span>Zieladresse</span><input v-model="form.target" :placeholder="cfg.via_agent ? '127.0.0.1 (auf dem Host selbst)' : host.address" /></label>
          <label class="field"><span>Tastaturlayout des Hosts</span>
            <select v-model="form.layout"><option v-for="(l, k) in cfg.layouts" :key="k" :value="k">{{ l }}</option></select></label>
          <label v-if="form.protocol === 'rdp'" class="field"><span>Sicherheit</span>
            <select v-model="form.security"><option v-for="(l, k) in cfg.securities" :key="k" :value="k">{{ l }}</option></select></label>
          <label class="field"><span>Farbtiefe</span>
            <select v-model.number="form.color_depth"><option :value="16">16 Bit (schneller)</option><option :value="24">24 Bit</option><option :value="32">32 Bit</option></select></label>
          <label v-if="form.protocol === 'rdp'" class="check"><input v-model="form.ignore_cert" type="checkbox" /> Zertifikat des Hosts nicht prüfen (selbstsigniert, Standard bei RDP)</label>
        </div>
      </details>
      <div class="row">
        <button class="primary" type="submit" :disabled="busy === 'save'">Speichern</button>
        <button type="button" :disabled="busy === 'test' || !cfg.enabled" title="Prüft, ob der RDP/VNC-Port vom Agent bzw. Server aus erreichbar ist" @click="test">Verbindung prüfen</button>
        <button v-if="isWin" type="button" :disabled="busy === 'rdp'" @click="enableRdp">RDP auf dem Host aktivieren</button>
      </div>
    </form>
    <div v-if="isWin && cfg" class="mt" style="border-top:1px solid var(--border);padding-top:12px">
      <h3 style="margin:0 0 6px">Assistenz – gemeinsam mit dem Benutzer (wie TeamViewer)</h3>
      <p class="muted small">Zeigt den Bildschirm des angemeldeten Benutzers. Bei jeder Verbindung erscheint auf seinem PC ein Dialog „Zulassen / Ablehnen“
        (30 s, ohne Antwort abgelehnt). Technik: UltraVNC, nur lokal erreichbar über den Agent-Kanal, läuft nur während einer Sitzung.</p>
      <p v-if="!assistPossible" class="hint">Nur bei Windows-Hosts mit Agent-Kanal möglich.</p>
      <template v-else>
        <div class="row small mb">
          <span v-if="cfg.assist?.installed" class="badge" :class="cfg.assist.config_problem ? 'crit' : 'ok'">installiert · UltraVNC {{ cfg.assist.version || '' }}</span>
          <span v-if="cfg.assist?.installed && cfg.assist.config_problem" class="badge crit" :title="cfg.assist.config">Konfiguration {{ cfg.assist.config_problem }}</span>
          <span v-else-if="cfg.assist?.installed && cfg.assist.config" class="badge ok" :title="cfg.assist.config">Bestätigung + nur lokal: geprüft</span>
          <span v-else class="badge">nicht installiert</span>
          <span v-if="cfg.assist?.service" class="muted">Dienst: {{ cfg.assist.service }}</span>
        </div>
        <div class="row">
          <button v-if="!cfg.assist?.installed" class="primary" :disabled="!!busy" @click="assistAction('install')">
            <span v-if="busy === 'assist-install'" class="spin"></span>Assistenz installieren</button>
          <button v-if="cfg.assist?.installed" :disabled="!!busy" @click="assistAction('status')"><span v-if="busy === 'assist-status'" class="spin"></span>Status prüfen</button>
          <button v-if="cfg.assist?.installed" :disabled="!!busy" title="Konfiguration und Passwort neu schreiben (ohne erneuten Download)" @click="assistAction('install')">
            <span v-if="busy === 'assist-install'" class="spin"></span>Neu einrichten</button>
          <button v-if="cfg.assist?.installed" class="danger" :disabled="!!busy" @click="assistAction('uninstall')">
            <span v-if="busy === 'assist-uninstall'" class="spin"></span>Entfernen</button>
        </div>
      </template>
    </div>
    <details v-if="!isWin" class="small mt">
      <summary>Linux: Fernzugriff einrichten</summary>
      <ul>
        <li><strong>KDE Plasma 6 (Wayland):</strong> Systemeinstellungen → Fernsteuerung (krdp): RDP aktivieren, Benutzer anlegen → hier RDP, Port 3389.
          Nur bei angemeldeter Sitzung erreichbar.</li>
        <li><strong>GNOME:</strong> Einstellungen → System → Entfernter Desktop → „Fernanmeldung“ (RDP, auch ohne angemeldete Sitzung).</li>
        <li><strong>X11 (z.B. XFCE, KDE X11):</strong> <span class="mono">x11vnc -storepasswd</span> und <span class="mono">x11vnc -display :0 -auth guess -rfbauth ~/.vnc/passwd -localhost -forever</span>
          → hier VNC, Port 5900. Mit <span class="mono">-localhost</span> nur über den Agent erreichbar.</li>
        <li><strong>Server ohne Desktop-Sitzung:</strong> <span class="mono">xrdp</span> installieren → RDP, eigene Sitzung je Anmeldung.</li>
      </ul>
    </details>
  </div>
</template>
