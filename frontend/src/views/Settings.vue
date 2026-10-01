<script setup>
import { onMounted, ref } from 'vue'
import { get, put } from '../api'
import { toast } from '../store'

// embed="sso": only the OIDC settings (used inside Integrationen)
const props = defineProps({ embed: String })
const s = ref(null)
const eab = ref({ zerossl: { kid: '', hmac: '' }, googletrust: { kid: '', hmac: '' } })
const origin = location.origin

onMounted(async () => {
  s.value = await get('/settings')
  s.value.oidc = { enabled: false, issuer: '', client_id: '', scopes: 'openid profile email', button_label: 'SSO',
    username_claim: 'preferred_username', groups_claim: 'groups', admin_group: '', operator_group: '', required_group: '',
    default_role: 'viewer', auto_create: true, sync_roles: true, link_existing: false, disable_local: false, ...s.value.oidc }
  s.value.oidc_client_secret = ''
  if (s.value.agent_verify_tls == null) s.value.agent_verify_tls = true
  for (const k of Object.keys(eab.value)) eab.value[k].kid = s.value.acme_eab?.[k]?.kid || ''
})
async function save() {
  s.value = { ...s.value, ...(await put('/settings', { ...s.value, acme_eab: eab.value })), oidc: s.value.oidc, oidc_client_secret: '' }
  toast('Gespeichert', 'success')
}
</script>

<template>
  <div v-if="embed === 'sso'">
    <div v-if="s" class="grid g2">
    <div class="card">
      <div class="row between mb"><h2 style="margin:0">Single Sign-On (OIDC)</h2><button class="primary" @click="save">Speichern</button></div>
      <div class="form">
        <label class="check"><input v-model="s.oidc.enabled" type="checkbox" /> OIDC aktivieren</label>
        <label class="field"><span>Issuer-URL</span><input v-model="s.oidc.issuer" placeholder="https://auth.example.com/application/o/itm/" /></label>
        <div class="form two">
          <label class="field"><span>Client-ID</span><input v-model="s.oidc.client_id" /></label>
          <label class="field"><span>Client-Secret {{ s.oidc_secret_set ? '(gesetzt)' : '' }}</span><input v-model="s.oidc_client_secret" type="password" /></label>
        </div>
        <p class="hint">Redirect-URI beim IdP eintragen: <code>{{ (s.public_url || origin).replace(/\/$/, '') }}/api/auth/oidc/callback</code></p>
        <div class="form two">
          <label class="field"><span>Button-Beschriftung</span><input v-model="s.oidc.button_label" /></label>
          <label class="field"><span>Scopes</span><input v-model="s.oidc.scopes" /></label>
          <label class="field"><span>Claim Benutzername</span><input v-model="s.oidc.username_claim" /></label>
          <label class="field"><span>Claim Gruppen</span><input v-model="s.oidc.groups_claim" /></label>
          <label class="field"><span>Gruppe → Admin</span><input v-model="s.oidc.admin_group" /></label>
          <label class="field"><span>Gruppe → Operator</span><input v-model="s.oidc.operator_group" /></label>
          <label class="field"><span>Pflichtgruppe für Zugang (optional)</span><input v-model="s.oidc.required_group" /></label>
          <label class="field"><span>Standardrolle</span><select v-model="s.oidc.default_role"><option>viewer</option><option>operator</option><option>admin</option></select></label>
        </div>
        <label class="check"><input v-model="s.oidc.auto_create" type="checkbox" /> Benutzer beim ersten Login automatisch anlegen</label>
        <label class="check"><input v-model="s.oidc.sync_roles" type="checkbox" /> Rollen bei jedem Login aus Gruppen übernehmen</label>
        <label class="check"><input v-model="s.oidc.link_existing" type="checkbox" /> Mit gleichnamigen lokalen Benutzern verknüpfen</label>
        <label class="check"><input v-model="s.oidc.disable_local" type="checkbox" /> Lokalen Login deaktivieren (Admins können sich weiterhin lokal anmelden)</label>
      </div>
    </div>
      <div class="card">
        <h2>Hinweise</h2>
        <p class="small">Getestet mit Authentik, Keycloak, Microsoft Entra ID und Zitadel. Beim IdP eine Anwendung vom Typ „OpenID Connect / Confidential“ anlegen und die Redirect-URI eintragen.</p>
        <p class="small">Mit Gruppen-Zuordnung erhalten Benutzer beim Login automatisch die Rolle Admin, Operator oder Viewer. Ein lokaler Admin bleibt als Notzugang immer möglich.</p>
      </div>
    </div>
  </div>
  <template v-else>
  <div class="page-head"><h1>Einstellungen</h1><div class="spacer"></div><button v-if="s" class="primary" @click="save">Speichern</button></div>
  <div v-if="s" class="grid g2">
    <div class="col" style="gap:16px">
      <div class="card">
        <h2>Allgemein</h2>
        <div class="form">
          <label class="field"><span>Öffentliche URL dieser Instanz</span><input v-model="s.public_url" :placeholder="origin" />
            <span class="hint">Wird für OIDC-Redirect und als Standard für Agenten verwendet.</span></label>
          <label class="field"><span>URL, unter der Agenten den Server erreichen (optional)</span><input v-model="s.agent_server_url" :placeholder="s.public_url || origin" />
            <span class="hint">z.B. interne IP http://192.168.250.30:8095, falls die öffentliche URL aus dem LAN nicht erreichbar ist.</span></label>
          <label class="check"><input v-model="s.agent_verify_tls" type="checkbox" /> Agenten prüfen TLS-Zertifikat des Servers</label>
        </div>
      </div>
      <div class="card">
        <h2>ACME / Zertifikate</h2>
        <div class="form">
          <label class="field"><span>Standard-E-Mail für ACME-Konto</span><input v-model="s.acme_email" type="email" /></label>
          <label class="field"><span>DNS-Resolver für Propagation-Check</span><input v-model="s.dns_resolvers" class="mono" :placeholder="s.dns_resolvers_default" />
            <span class="hint">Leer = {{ s.dns_resolvers_default }}. Öffentliche Resolver verwenden – lokale DNS-Server/Firewalls cachen oft negative Antworten oder haben Split-DNS-Zonen. Pro DNS-Provider überschreibbar.</span></label>
          <h3 class="mt">External Account Binding (optional)</h3>
          <div v-for="(v, k) in eab" :key="k" class="form two">
            <label class="field"><span>{{ k }} EAB-KID</span><input v-model="v.kid" /></label>
            <label class="field"><span>{{ k }} EAB-HMAC {{ s.acme_eab?.[k]?.hmac_set ? '(gesetzt)' : '' }}</span><input v-model="v.hmac" type="password" /></label>
          </div>
        </div>
      </div>
      <div class="card">
        <h2>Backup</h2>
        <p class="muted small">Automatische, verschlüsselte Sicherungen auf NAS, Nextcloud, S3 usw. inkl. Wiederherstellung richtest du unter Backups ein.
          Hier kannst du zusätzlich sofort eine unverschlüsselte Kopie herunterladen (enthält Zugangsdaten – sicher aufbewahren!).</p>
        <div class="row"><router-link to="/backups" class="btn">⛁ Zu den Backups</router-link><a class="btn" href="/api/backup">⭳ Sofort herunterladen</a></div>
      </div>
    </div>
    <div class="card">
      <h2>Integrationen</h2>
      <p class="muted small">SMTP-Server, Benachrichtigungskanäle, API-Tokens, Single Sign-On, SSH-/SNMP-Zugänge, DNS-Provider und Verteilziele findest du gesammelt unter Integrationen.</p>
      <router-link to="/integrations" class="btn">⚙ Zu den Integrationen</router-link>
    </div>
  </div>
  </template>
</template>
