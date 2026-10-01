<script setup>
import { computed, defineAsyncComponent, h, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { get } from '../api'
import { branding } from '../branding'
import { can } from '../store'

const props = defineProps({ tab: { type: String, default: '' } })
const router = useRouter()

const view = (loader, embed, extra) => defineAsyncComponent(async () => {
  const comp = (await loader()).default
  return embed || extra ? { render: () => h(comp, { ...(embed ? { embed } : {}), ...(extra || {}) }) } : comp
})

// all integration services in one place; existing pages are reused (some in an embedded mode)
const ITEMS = [
  { key: 'smtp', group: 'Benachrichtigung', ico: '✉', title: 'E-Mail (SMTP)', desc: 'Zentraler Mailserver für alle Benachrichtigungen', role: 'admin',
    comp: view(() => import('./Notifications.vue'), 'smtp') },
  { key: 'channels', group: 'Benachrichtigung', ico: '➤', title: 'Benachrichtigungskanäle', desc: 'Push/Chat: ntfy, Gotify, Telegram, Webhook – Zuordnung unter Benachrichtigungen', role: 'admin',
    comp: view(() => import('./Alerts.vue'), 'channels') },
  { key: 'api', group: 'Zugriff & Schnittstellen', ico: '⌘', title: 'API & Widgets', desc: 'Lesende API-Tokens für Homepage, Home Assistant, Grafana', role: 'admin',
    comp: view(() => import('./ApiTokens.vue')) },
  { key: 'sso', group: 'Zugriff & Schnittstellen', ico: '🔑', title: 'Single Sign-On (OIDC)', desc: 'Anmeldung über Authentik, Keycloak, Entra ID …', role: 'admin',
    comp: view(() => import('./Settings.vue'), 'sso') },
  { key: 'sophos', group: 'Systeme & Netzwerk', ico: '⛨', title: 'Sophos Firewall', desc: 'XGS/SFOS per XML-API und SNMP', role: 'operator', module: 'network',
    comp: view(() => import('../components/IntegrationDevices.vue'), null, { integration: 'sophos' }) },
  { key: 'proxmox', group: 'Systeme & Netzwerk', ico: '▦', title: 'Proxmox VE', desc: 'Server/Cluster, VMs & Container per API-Token', role: 'operator', module: 'network',
    comp: view(() => import('../components/IntegrationDevices.vue'), null, { integration: 'proxmox' }) },
  { key: 'unifi', group: 'Systeme & Netzwerk', ico: '📶', title: 'UniFi Network', desc: 'Sites, Geräte und Clients per API-Key', role: 'operator', module: 'network',
    comp: view(() => import('../components/IntegrationDevices.vue'), null, { integration: 'unifi' }) },
  { key: 'ssh', group: 'Zugangsdaten', ico: '⚿', title: 'SSH-Zugänge', desc: 'Schlüssel und Passwörter für Hosts', role: 'operator', module: 'hosts',
    comp: view(() => import('./Credentials.vue')) },
  { key: 'snmp', group: 'Zugangsdaten', ico: '⇄', title: 'SNMP-Zugänge', desc: 'v2c-Communities und v3-Benutzer für Netzwerkgeräte', role: 'operator', module: 'network',
    comp: view(() => import('./SnmpCredentials.vue')) },
  { key: 'backup', group: 'Datensicherung', ico: '⛁', title: 'Backup-Ziele', desc: 'Lokal, SFTP, SMB, WebDAV/Nextcloud, S3', role: 'operator', module: 'backup',
    comp: view(() => import('./Backups.vue'), 'targets') },
  { key: 'dns', group: 'Zertifikate', ico: '◎', title: 'DNS-Provider', desc: 'API-Zugänge für die ACME DNS-01-Challenge', role: 'viewer', module: 'certificates',
    comp: view(() => import('./DnsProviders.vue')) },
  { key: 'targets', group: 'Zertifikate', ico: '⇶', title: 'Verteilziele', desc: 'Sophos, Proxmox, Linux (SFTP), Webhook', role: 'viewer', module: 'certificates',
    comp: view(() => import('./Targets.vue')) },
]
const items = computed(() => ITEMS.filter(i => can(i.role) && (!i.module || !(branding.hidden_modules || []).includes(i.module))))
const groups = computed(() => [...new Set(items.value.map(i => i.group))])
const current = computed(() => items.value.find(i => i.key === props.tab))

// status per integration for the overview
const status = ref({})
async function loadStatus() {
  const q = (url) => get(url, { silent: true }).catch(() => null)
  const [smtp, channels, tokens, settings, ssh, snmp, dns, targets, devices, btargets] = await Promise.all([
    can('admin') ? q('/mail/smtp') : null, can('admin') ? q('/channels') : null, can('admin') ? q('/tokens') : null,
    can('admin') ? q('/settings') : null, can('operator') ? q('/credentials') : null, can('operator') ? q('/network/credentials') : null,
    q('/dns'), q('/targets'), q('/network/devices'), can('operator') ? q('/backup/targets') : null])
  const st = (ok, text, warn = false) => ({ ok, text, warn })
  status.value = {
    smtp: smtp && st(!!smtp.server, smtp.server ? `${smtp.server}:${smtp.port}` : 'nicht eingerichtet', !smtp.server),
    channels: channels && (() => {
      const active = channels.filter(c => c.enabled)
      const names = { ntfy: 'ntfy', gotify: 'Gotify', telegram: 'Telegram', webhook: 'Webhook' }
      return st(active.length > 0, channels.length ? `${active.length} von ${channels.length} aktiv · ${[...new Set(channels.map(c => names[c.type] || c.type))].join(', ')}` : 'keine')
    })(),
    api: tokens && st(tokens.length > 0, tokens.length ? `${tokens.length} Token · zuletzt ${tokens.some(t => t.last_used) ? 'benutzt' : 'unbenutzt'}` : 'keine Tokens'),
    sso: settings && st(!!settings.oidc?.enabled, settings.oidc?.enabled ? (settings.oidc.issuer || 'aktiv') : 'deaktiviert'),
    ssh: ssh && st(ssh.length > 0, `${ssh.length} Zugang/Zugänge`, !ssh.length),
    snmp: snmp && st(snmp.length > 0, `${snmp.length} Profil(e)`),
    dns: dns && st(dns.length > 0, dns.length ? dns.map(d => d.code).join(', ') : 'keine', !dns.length),
    ...Object.fromEntries(['sophos', 'proxmox', 'unifi'].map(k => {
      const list = (devices || []).filter(d => d.integration === k)
      const bad = list.filter(d => d[k]?.api_error || d.status !== 'online').length
      return [k, devices && st(list.length > 0 && !bad, list.length ? `${list.length} verbunden${bad ? ` · ${bad} mit Fehler` : ''}` : 'nicht verbunden', bad > 0)]
    })),
    backup: btargets && st(btargets.length > 0, btargets.length ? btargets.map(t => t.type_label.split(' ')[0]).join(', ') : 'keine', !btargets.length),
    targets: targets && st(targets.length > 0, targets.length ? `${targets.length} · ${[...new Set(targets.map(t => t.type))].join(', ')}` : 'keine'),
  }
}
onMounted(loadStatus)
function open(key) { router.push(key ? `/integrations/${key}` : '/integrations') }
</script>

<template>
  <div class="page-head">
    <h1>Integrationen</h1>
    <span v-if="current" class="muted">/ {{ current.title }}</span>
  </div>

  <div class="tabs">
    <button :class="{ active: !current }" @click="open('')">Übersicht</button>
    <button v-for="i in items" :key="i.key" :class="{ active: current?.key === i.key }" @click="open(i.key)">{{ i.title }}</button>
  </div>

  <!-- OVERVIEW -->
  <template v-if="!current">
    <p class="muted">Alle Anbindungen an externe Dienste und alle Zugangsdaten an einem Ort. Zugangsdaten und Passwörter werden verschlüsselt gespeichert.</p>
    <div v-for="g in groups" :key="g" class="mb">
      <h2 class="mt">{{ g }}</h2>
      <div class="grid g3">
        <div v-for="i in items.filter(x => x.group === g)" :key="i.key" class="card integ" @click="open(i.key)">
          <div class="row between" style="flex-wrap:nowrap">
            <div class="row" style="flex-wrap:nowrap;gap:12px">
              <div class="integ-ico">{{ i.ico }}</div>
              <div><strong>{{ i.title }}</strong><div class="muted small">{{ i.desc }}</div></div>
            </div>
            <span class="muted">›</span>
          </div>
          <div class="row small" style="margin-top:12px">
            <template v-if="status[i.key]">
              <span class="dot" :class="status[i.key].ok ? 'ok' : status[i.key].warn ? 'warn' : ''"></span>
              <span :class="{ muted: !status[i.key].ok }">{{ status[i.key].text }}</span>
            </template>
            <span v-else class="muted">…</span>
          </div>
        </div>
      </div>
    </div>
  </template>

  <!-- DETAIL: the existing page, embedded -->
  <div v-else class="integ-body">
    <component :is="current.comp" :key="current.key" />
  </div>
</template>

<style scoped>
.integ { cursor: pointer; transition: border-color .15s, transform .15s; }
.integ:hover { border-color: var(--accent); transform: translateY(-1px); }
.integ-ico { width: 38px; height: 38px; border-radius: 10px; display: grid; place-items: center; font-size: 18px; flex-shrink: 0;
  background: color-mix(in srgb, var(--accent) 15%, transparent); color: var(--accent); }
.integ-body :deep(.page-head h1) { font-size: 18px; }
</style>
