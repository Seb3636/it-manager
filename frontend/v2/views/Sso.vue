<script setup>
import { onMounted, ref } from 'vue'
import { get, put } from '../api'
import { toast } from '../store'

const s = ref(null)
const saving = ref(false)
const origin = location.origin.replace(/\/$/, '')

onMounted(async () => {
  s.value = await get('/settings')
  s.value.oidc = { enabled: false, issuer: '', client_id: '', scopes: 'openid profile email', button_label: 'SSO',
    username_claim: 'preferred_username', groups_claim: 'groups', admin_group: '', operator_group: '', required_group: '',
    default_role: 'viewer', auto_create: true, sync_roles: true, link_existing: false, disable_local: false, ...s.value.oidc }
  s.value.oidc_client_secret = ''
})
async function save() {
  saving.value = true
  try {
    const fresh = await put('/settings', { oidc: s.value.oidc, oidc_client_secret: s.value.oidc_client_secret })
    s.value = { ...s.value, ...fresh, oidc: s.value.oidc, oidc_client_secret: '' }
    toast('Gespeichert', 'success')
  } catch {} finally { saving.value = false }
}
</script>

<template>
  <div class="row wrap" style="margin-bottom:16px;gap:12px">
    <div>
      <h2 style="margin:0;font-size:20px">Single Sign-On (OIDC)</h2>
      <div class="muted small" style="margin-top:2px">Getestet mit Authentik, Keycloak, Microsoft Entra ID und Zitadel.</div>
    </div>
    <button v-if="s" class="btn sm right" :disabled="saving" @click="save"><span v-if="saving" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Speichern</span></button>
  </div>

  <div v-if="!s" class="card"><div class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div></div>

  <div v-else class="card" style="max-width:720px">
    <label class="row" style="gap:8px"><input v-model="s.oidc.enabled" type="checkbox" style="width:auto" /> OIDC aktivieren</label>
    <label class="field"><span>Issuer-URL</span><input v-model="s.oidc.issuer" placeholder="https://auth.example.com/application/o/itm/" /></label>
    <div class="fg2">
      <label class="field"><span>Client-ID</span><input v-model="s.oidc.client_id" /></label>
      <label class="field"><span>Client-Secret {{ s.oidc_secret_set ? '(gesetzt)' : '' }}</span><input v-model="s.oidc_client_secret" type="password" autocomplete="new-password" /></label>
    </div>
    <div class="muted small">Redirect-URI beim IdP eintragen: <code>{{ origin }}/api/auth/oidc/callback</code></div>
    <div class="fg2">
      <label class="field"><span>Button-Beschriftung</span><input v-model="s.oidc.button_label" /></label>
      <label class="field"><span>Scopes</span><input v-model="s.oidc.scopes" /></label>
      <label class="field"><span>Claim Benutzername</span><input v-model="s.oidc.username_claim" /></label>
      <label class="field"><span>Claim Gruppen</span><input v-model="s.oidc.groups_claim" /></label>
      <label class="field"><span>Gruppe → Admin</span><input v-model="s.oidc.admin_group" /></label>
      <label class="field"><span>Gruppe → Operator</span><input v-model="s.oidc.operator_group" /></label>
      <label class="field"><span>Pflichtgruppe für Zugang (optional)</span><input v-model="s.oidc.required_group" /></label>
      <label class="field"><span>Standardrolle</span><select v-model="s.oidc.default_role"><option>viewer</option><option>operator</option><option>admin</option></select></label>
    </div>
    <label class="row" style="gap:8px"><input v-model="s.oidc.auto_create" type="checkbox" style="width:auto" /> Benutzer beim ersten Login automatisch anlegen</label>
    <label class="row" style="gap:8px"><input v-model="s.oidc.sync_roles" type="checkbox" style="width:auto" /> Rollen bei jedem Login aus Gruppen übernehmen</label>
    <label class="row" style="gap:8px"><input v-model="s.oidc.link_existing" type="checkbox" style="width:auto" /> Mit gleichnamigen lokalen Benutzern verknüpfen</label>
    <label class="row" style="gap:8px"><input v-model="s.oidc.disable_local" type="checkbox" style="width:auto" /> Lokalen Login deaktivieren (Admins können sich weiterhin lokal anmelden)</label>
    <div class="muted small" style="margin-top:4px">Beim IdP eine Anwendung „OpenID Connect / Confidential" anlegen und die Redirect-URI eintragen. Ein lokaler Admin bleibt als Notzugang immer möglich.</div>
  </div>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
