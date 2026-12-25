<script setup>
import { computed, onMounted, ref } from 'vue'
import { get } from '../api'
import { branding } from '../../src/branding'

const s = ref(null)
const loading = ref(true)
const status = ref({})

// Verzeichnis aller Einstellungen. status: Schlüssel in loadStatus(), nur dort steht rechts ein Stand.
const ITEMS = [
  { group: 'Allgemein', title: 'Adressen und ACME', desc: 'URL dieser Instanz, Agenten, Zertifikatskonto', to: '/settings/general' },
  { group: 'Allgemein', title: 'Erscheinungsbild', desc: 'Name, Logo, Farben, Module', to: '/settings/branding' },
  { group: 'Allgemein', title: 'Listen und Typen', desc: 'Auswahllisten und Gerätetypen', to: '/settings/catalog' },
  { group: 'Allgemein', title: 'Update', desc: 'Neueste Version einspielen', to: '/settings/update' },
  { group: 'Zugänge', key: 'sso', title: 'Single Sign-On', desc: 'Anmeldung über OIDC', to: '/settings/sso' },
  { group: 'Zugänge', key: 'ssh', title: 'SSH-Zugänge', desc: 'Schlüssel und Passwörter für Hosts', to: '/integrations/ssh', module: 'hosts' },
  { group: 'Zugänge', key: 'snmp', title: 'SNMP-Zugänge', desc: 'v2c-Communities und v3-Benutzer', to: '/integrations/snmp', module: 'network' },
  { group: 'Zugänge', key: 'api', title: 'API & Widgets', desc: 'Lesende Tokens für Homepage, Home Assistant, Grafana', to: '/integrations/api' },
  { group: 'Hersteller', key: 'sophos', title: 'Sophos Firewall', desc: 'XGS/SFOS per XML-API und SNMP', to: '/integrations/sophos', module: 'network' },
  { group: 'Hersteller', key: 'proxmox', title: 'Proxmox VE', desc: 'Server, Cluster, VMs und Container', to: '/integrations/proxmox', module: 'network' },
  { group: 'Hersteller', key: 'unifi', title: 'UniFi Network', desc: 'Sites, Geräte und Clients', to: '/integrations/unifi', module: 'network' },
  { group: 'Hersteller', key: 'fritzbox', title: 'AVM FRITZ!Box', desc: 'Internet, WLAN, Geräte und Updates', to: '/integrations/fritzbox', module: 'network' },
  { group: 'Versand und Ziele', key: 'smtp', title: 'E-Mail (SMTP)', desc: 'Mailserver für Benachrichtigungen', to: '/integrations/smtp' },
  { group: 'Versand und Ziele', key: 'channels', title: 'Benachrichtigungskanäle', desc: 'Teams, Telegram, ntfy, Push und weitere', to: '/integrations/channels' },
  { group: 'Versand und Ziele', title: 'DNS-Provider', desc: 'Für Zertifikate per DNS-01', to: '/certificates/dns' },
  { group: 'Versand und Ziele', title: 'Verteilziele', desc: 'Wohin Zertifikate verteilt werden', to: '/certificates/targets' },
  { group: 'Versand und Ziele', title: 'Backup-Ziele', desc: 'Speicherorte für Sicherungen', to: '/backups?tab=targets' },
  { group: 'Hilfe', title: 'Dokumentation', desc: 'Schnittstellen, OIDs, Endpunkte', to: '/docs' },
  { group: 'Hilfe', title: 'Klassische Oberfläche', desc: 'Die frühere Ansicht des Cockpits', href: '/classic' },
]
const items = computed(() => ITEMS.filter(i => !i.module || !(branding.hidden_modules || []).includes(i.module)))
const groups = computed(() => [...new Set(items.value.map(i => i.group))])

async function load() {
  try { s.value = await get('/settings') }
  finally { loading.value = false }
  loadStatus()
}
onMounted(load)

async function loadStatus() {
  const q = u => get(u, { silent: true }).catch(() => null)
  const [smtp, channels, tokens, ssh, snmp, devices] = await Promise.all([
    q('/mail/smtp'), q('/channels'), q('/tokens'), q('/credentials'), q('/network/credentials'), q('/network/devices')])
  const st = (ok, text, warn = false) => ({ ok, text, warn })
  const oidc = s.value?.oidc || {}
  status.value = {
    sso: st(!!oidc.enabled, oidc.enabled ? 'aktiv' : 'aus'),
    smtp: smtp && st(!!smtp.server, smtp.server ? `${smtp.server}:${smtp.port}` : 'nicht eingerichtet', !smtp.server),
    channels: channels && (() => {
      const active = channels.filter(c => c.enabled)
      return st(active.length > 0, channels.length ? `${active.length} von ${channels.length} aktiv` : 'keine')
    })(),
    api: tokens && st(tokens.length > 0, tokens.length ? `${tokens.length} Token` : 'keine Tokens'),
    ssh: ssh && st(ssh.length > 0, ssh.length ? String(ssh.length) : 'keine', !ssh.length),
    snmp: snmp && st(snmp.length > 0, snmp.length ? String(snmp.length) : 'keine'),
    ...Object.fromEntries(['sophos', 'proxmox', 'unifi', 'fritzbox'].map(k => {
      const list = (devices || []).filter(d => d.integration === k)
      const bad = list.filter(d => d[k]?.api_error || d.status !== 'online').length
      return [k, devices && st(list.length > 0 && !bad, list.length ? `${list.length} verbunden${bad ? ` · ${bad} mit Fehler` : ''}` : 'nicht verbunden', bad > 0)]
    })),
  }
}


</script>

<template>
  <div v-if="loading" class="skeleton" style="height:420px"></div>

  <div v-else class="sets">
    <section v-for="g in groups" :key="g">
      <h2 class="rows-title">{{ g }}</h2>
      <div class="rows">
        <component :is="i.href ? 'a' : 'router-link'" v-for="i in items.filter(x => x.group === g)" :key="i.title"
          :to="i.href ? undefined : i.to" :href="i.href" class="trow link">
          <div>
            <div class="t">{{ i.title }}</div>
            <div class="s ellipsis">{{ i.desc }}</div>
          </div>
          <span v-if="status[i.key]" class="s" :class="{ 'is-warn': status[i.key].warn }">{{ status[i.key].text }}</span>
        </component>
      </div>
    </section>
  </div>
</template>

<style scoped>
.sets { columns: 2; column-gap: 26px; }
.sets section { break-inside: avoid; margin-bottom: 26px; }
.trow { --cols: minmax(0, 1fr) auto; --cols-sm: minmax(0, 1fr) auto; }
@media (max-width: 1080px) { .sets { columns: 1; } }
</style>
