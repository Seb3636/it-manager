<script setup>
import { computed, onMounted, ref } from 'vue'
import { get, put } from '../api'
import { toast } from '../store'
import { branding } from '../../src/branding'

const s = ref(null)
const loading = ref(true)
const savingGen = ref(false)
const savingAcme = ref(false)
const status = ref({})
const origin = location.origin.replace(/\/$/, '')

// integration services – edited in the classic UI, here only status + deep link
const ITEMS = [
  { key: 'smtp', group: 'Benachrichtigung', ico: '✉', title: 'E-Mail (SMTP)', desc: 'Zentraler Mailserver für alle Benachrichtigungen', to: '/integrations/smtp', v2: true },
  { key: 'channels', group: 'Benachrichtigung', ico: '➤', title: 'Benachrichtigungskanäle', desc: 'Teams, Slack, Discord, Matrix, Telegram, ntfy, Push …', to: '/integrations/channels', v2: true },
  { key: 'sophos', group: 'Hersteller-Schnittstellen', ico: '⛨', title: 'Sophos Firewall', desc: 'XGS/SFOS per XML-API und SNMP', to: '/integrations/sophos', module: 'network', v2: true },
  { key: 'proxmox', group: 'Hersteller-Schnittstellen', ico: '▦', title: 'Proxmox VE', desc: 'Server/Cluster, VMs & Container per API-Token', to: '/integrations/proxmox', module: 'network', v2: true },
  { key: 'unifi', group: 'Hersteller-Schnittstellen', ico: '📶', title: 'UniFi Network', desc: 'Sites, Geräte und Clients per API-Key', to: '/integrations/unifi', module: 'network', v2: true },
  { key: 'fritzbox', group: 'Hersteller-Schnittstellen', ico: '⇆', title: 'AVM FRITZ!Box', desc: 'Internet, WLAN, Geräte & Updates per TR-064', to: '/integrations/fritzbox', module: 'network', v2: true },
  { key: 'ssh', group: 'Zugangsdaten', ico: '⚿', title: 'SSH-Zugänge', desc: 'Schlüssel und Passwörter für Hosts', to: '/integrations/ssh', module: 'hosts', v2: true },
  { key: 'snmp', group: 'Zugangsdaten', ico: '⇄', title: 'SNMP-Zugänge', desc: 'v2c-Communities und v3-Benutzer', to: '/integrations/snmp', module: 'network', v2: true },
  { key: 'api', group: 'Externer Zugriff', ico: '⌘', title: 'API & Widgets', desc: 'Lesende Tokens für Homepage, Home Assistant, Grafana', to: '/integrations/api', v2: true },
]
const items = computed(() => ITEMS.filter(i => !i.module || !(branding.hidden_modules || []).includes(i.module)))
const groups = computed(() => [...new Set(items.value.map(i => i.group))])

async function load() {
  try { s.value = await get('/settings') }
  finally { loading.value = false }
  if (s.value.agent_verify_tls == null) s.value.agent_verify_tls = true
  loadStatus()
}
onMounted(load)

async function loadStatus() {
  const q = u => get(u, { silent: true }).catch(() => null)
  const [smtp, channels, tokens, ssh, snmp, devices] = await Promise.all([
    q('/mail/smtp'), q('/channels'), q('/tokens'), q('/credentials'), q('/network/credentials'), q('/network/devices')])
  const st = (ok, text, warn = false) => ({ ok, text, warn })
  status.value = {
    smtp: smtp && st(!!smtp.server, smtp.server ? `${smtp.server}:${smtp.port}` : 'nicht eingerichtet', !smtp.server),
    channels: channels && (() => {
      const active = channels.filter(c => c.enabled)
      return st(active.length > 0, channels.length ? `${active.length} von ${channels.length} aktiv` : 'keine')
    })(),
    api: tokens && st(tokens.length > 0, tokens.length ? `${tokens.length} Token` : 'keine Tokens'),
    ssh: ssh && st(ssh.length > 0, `${ssh.length} Zugang/Zugänge`, !ssh.length),
    snmp: snmp && st(snmp.length > 0, `${snmp.length} Profil(e)`),
    ...Object.fromEntries(['sophos', 'proxmox', 'unifi', 'fritzbox'].map(k => {
      const list = (devices || []).filter(d => d.integration === k)
      const bad = list.filter(d => d[k]?.api_error || d.status !== 'online').length
      return [k, devices && st(list.length > 0 && !bad, list.length ? `${list.length} verbunden${bad ? ` · ${bad} mit Fehler` : ''}` : 'nicht verbunden', bad > 0)]
    })),
  }
}

async function saveGeneral() {
  savingGen.value = true
  try {
    const fresh = await put('/settings', { public_url: s.value.public_url, agent_server_url: s.value.agent_server_url, agent_verify_tls: s.value.agent_verify_tls })
    s.value = { ...s.value, ...fresh }
    toast('Adressen gespeichert', 'success')
  } catch {} finally { savingGen.value = false }
}
async function saveAcme() {
  savingAcme.value = true
  try {
    const fresh = await put('/settings', { acme_email: s.value.acme_email, dns_resolvers: s.value.dns_resolvers })
    s.value = { ...s.value, ...fresh }
    toast('ACME-Einstellungen gespeichert', 'success')
  } catch {} finally { savingAcme.value = false }
}

const sso = computed(() => s.value?.oidc || {})
</script>

<template>
  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:160px"></div></div>

  <template v-else-if="s">
    <!-- addresses -->
    <div class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:12px"><h3 style="margin:0;font-size:16px">Adressen</h3>
        <button class="btn sm primary right" :disabled="savingGen" @click="saveGeneral">
          <span v-if="savingGen" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Speichern</span>
        </button>
      </div>
      <label class="field"><span>Öffentliche URL dieser Instanz</span>
        <input v-model="s.public_url" class="mono" :placeholder="origin" />
        <span class="muted small">Für Links in E-Mails/Benachrichtigungen, OIDC-Redirect und als Standard für Agenten.</span></label>
      <label class="field"><span>URL, unter der Agenten den Server erreichen (optional)</span>
        <input v-model="s.agent_server_url" class="mono" :placeholder="s.public_url || origin" />
        <span class="muted small">z. B. interne IP, falls die öffentliche URL aus dem LAN nicht erreichbar ist.</span></label>
      <label class="row" style="gap:8px"><input type="checkbox" v-model="s.agent_verify_tls" style="width:auto" /> Agenten prüfen das TLS-Zertifikat des Servers</label>
    </div>

    <!-- ACME -->
    <div class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:12px"><h3 style="margin:0;font-size:16px">Zertifikate (ACME)</h3>
        <button class="btn sm primary right" :disabled="savingAcme" @click="saveAcme">
          <span v-if="savingAcme" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Speichern</span>
        </button>
      </div>
      <label class="field"><span>Standard-E-Mail für das ACME-Konto</span><input v-model="s.acme_email" type="email" /></label>
      <label class="field"><span>DNS-Resolver für den Propagation-Check</span>
        <input v-model="s.dns_resolvers" class="mono" :placeholder="s.dns_resolvers_default" />
        <span class="muted small">Leer = {{ s.dns_resolvers_default }}. Öffentliche Resolver verwenden. External Account Binding (EAB) in der klassischen Oberfläche.</span></label>
    </div>

    <!-- SSO -->
    <div class="card" style="margin-bottom:18px">
      <div class="row" style="margin-bottom:10px"><h3 style="margin:0;font-size:16px">Anmeldung &amp; Single Sign-On</h3>
        <span class="badge right" :class="sso.enabled ? 'ok' : ''">{{ sso.enabled ? 'aktiv' : 'aus' }}</span>
      </div>
      <div class="list">
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">OIDC-Provider</div>
          <span class="small right ellipsis">{{ sso.enabled ? (sso.issuer || 'ohne Issuer') : 'lokale Anmeldung' }}</span></div>
        <div v-if="sso.enabled" class="list-row" style="padding:7px 2px"><div class="grow dim">Lokaler Login</div>
          <span class="small right">{{ sso.disable_local ? 'deaktiviert (außer Admins)' : 'erlaubt' }}</span></div>
      </div>
      <router-link to="/settings/sso" class="btn sm ghost" style="margin-top:12px">SSO konfigurieren →</router-link>
    </div>

    <!-- integrations -->
    <div v-for="g in groups" :key="g" style="margin-bottom:22px">
      <div class="section-title" style="margin:0 2px 12px">{{ g }}</div>
      <div class="grid cards">
        <component :is="i.v2 ? 'router-link' : 'a'" v-for="i in items.filter(x => x.group === g)" :key="i.key"
          :to="i.v2 ? i.to : undefined" :href="i.v2 ? undefined : i.to" class="ecard link" style="text-decoration:none">
          <div class="head">
            <div class="avatar">{{ i.ico }}</div>
            <div class="grow" style="min-width:0">
              <div class="name ellipsis">{{ i.title }}</div>
              <div class="meta ellipsis">{{ i.desc }}</div>
            </div>
            <span class="dim">›</span>
          </div>
          <div class="row small" style="gap:8px">
            <template v-if="status[i.key]">
              <span class="dot" :class="status[i.key].ok ? 'ok' : status[i.key].warn ? 'warn' : ''"></span>
              <span :class="{ muted: !status[i.key].ok }">{{ status[i.key].text }}</span>
            </template>
            <span v-else class="muted">…</span>
          </div>
        </component>
      </div>
    </div>

    <!-- more config shortcuts -->
    <div class="section-title" style="margin:0 2px 12px">Weitere Konfiguration</div>
    <div class="grid cards">
      <router-link to="/settings/branding" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">◧</div><div class="grow"><div class="name">Erscheinungsbild</div><div class="meta">Name, Logo, Farben, Theme</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/settings/catalog" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">≡</div><div class="grow"><div class="name">Listen &amp; Typen</div><div class="meta">Auswahllisten und Gerätetypen</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/docs" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">❔</div><div class="grow"><div class="name">Dokumentation</div><div class="meta">Schnittstellen, OIDs, Endpunkte</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/certificates/dns" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">⚶</div><div class="grow"><div class="name">DNS-Provider</div><div class="meta">für DNS-01-Zertifikate</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/certificates/targets" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">⇪</div><div class="grow"><div class="name">Verteilziele</div><div class="meta">SFTP, NPM, Sophos, Proxmox, Webhook …</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/backups?tab=targets" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">⛁</div><div class="grow"><div class="name">Backup-Ziele</div><div class="meta">Speicherorte für Sicherungen</div></div><span class="dim">›</span></div>
      </router-link>
      <router-link to="/settings/update" class="ecard link" style="text-decoration:none">
        <div class="head"><div class="avatar">⬆</div><div class="grow"><div class="name">Update</div><div class="meta">Neueste Version ziehen &amp; installieren</div></div><span class="dim">›</span></div>
      </router-link>
    </div>
  </template>
</template>
