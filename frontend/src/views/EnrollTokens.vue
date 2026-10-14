<script setup>
import CustomerBadge from '../components/CustomerBadge.vue'
import CustomerSelect from '../components/CustomerSelect.vue'
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from '../components/Modal.vue'
import TagInput from '../components/TagInput.vue'
import { toast } from '../store'
import { dt } from '../utils'

const tokens = ref([])
const help = ref(null)
async function loadHelp() { help.value = await get('/help-settings').catch(() => null) }
async function saveHelp() { help.value = await put('/help-settings', help.value); toast('Gespeichert – die Windows-Agents übernehmen das beim nächsten Verbinden bzw. innerhalb einer Stunde', 'success') }
const edit = ref(null)
const created = ref(null) // token + commands, shown exactly once
const DURATIONS = [[1, '1 Stunde'], [8, '8 Stunden'], [24, '24 Stunden'], [72, '3 Tage'], [168, '7 Tage'], [720, '30 Tage']]

async function load() { tokens.value = await get('/enroll-tokens') }
onMounted(() => { load(); loadHelp() })

function open() {
  edit.value = { name: '', valid_hours: 24, max_uses: 1, tags: [], monitor_only: false, require_approval: false, custom: false,
    customer_id: null }
}
async function save() {
  created.value = await post('/enroll-tokens', edit.value)
  edit.value = null
  load()
}
async function revoke(t) {
  if (!confirm(`Token „${t.name}“ widerrufen? Bereits registrierte Hosts bleiben verbunden.`)) return
  await post(`/enroll-tokens/${t.id}/revoke`)
  load()
}
async function remove(t) {
  if (!confirm(`Token „${t.name}“ löschen?`)) return
  await del(`/enroll-tokens/${t.id}`)
  load()
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Kopiert', 'success') } catch { toast('Bitte manuell kopieren', 'error') }
}
const stateClass = s => ({ aktiv: 'ok', aufgebraucht: '', abgelaufen: '', widerrufen: 'crit' }[s])
</script>

<template>
  <div class="page-head">
    <router-link to="/hosts" class="muted">Hosts /</router-link><h1>Agent-Registrierung</h1><div class="spacer"></div>
    <button class="primary" @click="open">+ Registrierungs-Token</button></div>
  <p class="muted">Hosts mit Agent bauen selbst eine verschlüsselte Verbindung zum IT-Manager auf – ideal für Systeme außerhalb des eigenen Netzes
    (Homeoffice, Kunden, Cloud). Es werden keine offenen Ports und kein SSH benötigt. Für die Installation ist ein Token nötig, das nur
    eine begrenzte Zeit und für eine begrenzte Anzahl Geräte gilt.</p>

  <div class="card table-wrap"><table>
    <thead><tr><th>Name</th><th>Status</th><th>Verwendet</th><th>Gültig bis</th><th>Voreinstellungen</th><th>Registrierte Hosts</th><th></th></tr></thead>
    <tr v-for="t in tokens" :key="t.id" :style="{ opacity: t.active ? 1 : .6 }">
      <td><strong>{{ t.name }}</strong> <CustomerBadge :id="t.customer_id" /><div class="muted small mono">{{ t.prefix }}… · von {{ t.created_by }}</div></td>
      <td><span class="badge" :class="stateClass(t.state)">{{ t.state }}</span></td>
      <td class="nowrap">{{ t.uses }} / {{ t.max_uses }}</td>
      <td class="small nowrap">{{ dt(t.expires) }}</td>
      <td class="small"><span v-for="g in t.tags" :key="g" class="tag">{{ g }}</span>
        <span v-if="t.monitor_only" class="badge small">Nur-Monitoring</span>
        <span v-if="t.require_approval" class="badge small">Freigabe nötig</span></td>
      <td class="small"><router-link v-for="h in t.hosts" :key="h.id" :to="`/hosts/${h.id}`" style="display:block">{{ h.name }}
        <span v-if="!h.approved" class="badge warn small">wartet</span></router-link><span v-if="!t.hosts.length" class="muted">–</span></td>
      <td class="right nowrap"><button v-if="t.active" class="sm" @click="revoke(t)">Widerrufen</button>
        <button class="sm danger" @click="remove(t)">✕</button></td>
    </tr>
    <tr v-if="!tokens.length"><td colspan="7" class="empty">Noch keine Registrierungs-Tokens</td></tr>
  </table></div>

  <div v-if="help" class="card mt">
    <h2>Hilfe-Verknüpfung auf Windows-PCs</h2>
    <p class="muted small">Der Agent legt auf dem Desktop aller Benutzer eine Verknüpfung an. Darüber melden Benutzer ein Problem (wer betroffen ist,
      Kurzbeschreibung, Details, Wichtigkeit) – im Cockpit entsteht eine Meldung am Gerät mit Alarm und Benachrichtigung. Die Meldung läuft über den
      Agent-Kanal; Benutzer erhalten keinen Zugriff auf den Agent-Schlüssel.</p>
    <form class="form" @submit.prevent="saveHelp">
      <label class="check"><input v-model="help.enabled" type="checkbox" /> Verknüpfung anlegen</label>
      <label class="field" style="max-width:320px"><span>Name der Verknüpfung</span><input v-model="help.name" maxlength="40" /></label>
      <div><button class="primary" type="submit">Speichern</button></div>
    </form>
  </div>

  <Modal v-if="edit" title="Neues Registrierungs-Token" @close="edit = null">
    <form class="form" @submit.prevent="save">
      <label class="field"><span>Name</span><input v-model="edit.name" required placeholder="z.B. Rollout Kunde Meier" /></label>
      <div class="form two">
        <label class="field"><span>Gültig für</span>
          <select v-if="!edit.custom" v-model.number="edit.valid_hours"><option v-for="[h, l] in DURATIONS" :key="h" :value="h">{{ l }}</option></select>
          <input v-else v-model.number="edit.valid_hours" type="number" min="0.05" step="0.5" placeholder="Stunden" />
          <label class="check small"><input v-model="edit.custom" type="checkbox" /> eigene Dauer (Stunden)</label></label>
        <label class="field"><span>Maximale Anzahl Geräte</span><input v-model.number="edit.max_uses" type="number" min="1" max="1000" /></label>
      </div>
      <CustomerSelect v-model="edit.customer_id" label="Kunde der registrierten Hosts" is-new />
      <label class="field"><span>Tags für registrierte Hosts</span><TagInput v-model="edit.tags" /></label>
      <label class="check"><input v-model="edit.require_approval" type="checkbox" /> Neue Hosts müssen erst freigegeben werden (bis dahin keine Befehle)</label>
      <label class="check"><input v-model="edit.monitor_only" type="checkbox" /> Nur-Monitoring: der Agent nimmt keine Befehle an (keine Updates, Skripte, Terminal …)</label>
    </form>
    <template #foot><button @click="edit = null">Abbrechen</button><button class="primary" @click="save">Token erzeugen</button></template>
  </Modal>

  <Modal v-if="created" title="Token erzeugt" size="wide" @close="created = null">
    <p><strong>Das Token wird nur jetzt angezeigt.</strong> Gültig bis {{ dt(created.expires) }} für {{ created.max_uses }} Gerät(e).</p>
    <div class="field"><span>Linux (als root bzw. mit sudo ausführen)</span>
      <div class="row" style="flex-wrap:nowrap"><pre class="small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.linux }}</pre>
        <button @click="copy(created.commands.linux)">Kopieren</button></div></div>
    <div class="field mt"><span>Windows (PowerShell als Administrator, Windows 10/11 bzw. Server 2016+)</span>
      <div class="row" style="flex-wrap:nowrap"><pre class="small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.windows }}</pre>
        <button @click="copy(created.commands.windows)">Kopieren</button></div></div>
    <details v-if="created.commands.https" class="mt small"><summary>Bei selbstsigniertem Zertifikat des Servers</summary>
      <p class="hint">Das Zertifikat wird bei der Registrierung festgenagelt (spätere Änderungen werden abgelehnt).</p>
      <div class="row" style="flex-wrap:nowrap"><pre class="small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.linux_insecure }}</pre>
        <button @click="copy(created.commands.linux_insecure)">Kopieren</button></div>
      <div class="row mt" style="flex-wrap:nowrap"><pre class="small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.windows_insecure }}</pre>
        <button @click="copy(created.commands.windows_insecure)">Kopieren</button></div></details>
    <div class="field mt"><span>Token</span>
      <div class="row" style="flex-wrap:nowrap"><code style="flex:1">{{ created.token }}</code><button @click="copy(created.token)">Kopieren</button></div></div>
    <p class="hint">Die Hosts müssen <span class="mono">{{ created.commands.server_url }}</span> erreichen (Einstellung „URL, unter der Agenten den Server erreichen“).
      Linux: benötigt python3 (wird bei Bedarf installiert) und systemd. Windows: wird als Dienst <span class="mono">ITManagerAgent</span> installiert (kompiliert, läuft als SYSTEM); klappt der Dienst nicht, weicht der Installer automatisch auf den PowerShell-Agent aus.</p>
    <template #foot><button class="primary" @click="created = null">Fertig</button></template>
  </Modal>
</template>
