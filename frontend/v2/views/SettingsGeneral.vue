<script setup>
import { onMounted, ref } from 'vue'
import { get, put } from '../api'
import { toast } from '../store'

const s = ref(null)
const savingGen = ref(false)
const savingAcme = ref(false)
const origin = location.origin.replace(/\/$/, '')

onMounted(async () => {
  const r = await get('/settings').catch(() => null)
  if (r && r.agent_verify_tls == null) r.agent_verify_tls = true
  s.value = r
})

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
</script>

<template>
  <div v-if="!s" class="skeleton" style="height:320px"></div>
  <template v-else>
    <!-- addresses -->
    <div class="card sect">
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
    <div class="card sect">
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
  </template>
</template>

<style scoped>
.sect { max-width: 760px; margin-bottom: 18px; display: flex; flex-direction: column; gap: 14px; }
.sect > .row:first-child { margin-bottom: 0 !important; }
.field > .muted { font-weight: 400; }
</style>
