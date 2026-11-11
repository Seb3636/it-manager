<script setup>
import { onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { can, store, toast } from '../store'
import { dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const tokens = ref([])
const help = ref(null)
const loading = ref(true)
const edit = ref(null)
const created = ref(null)
const DURATIONS = [[1, '1 Stunde'], [8, '8 Stunden'], [24, '24 Stunden'], [72, '3 Tage'], [168, '7 Tage'], [720, '30 Tage']]

async function load() { tokens.value = await get('/enroll-tokens') }
async function loadHelp() { help.value = await get('/help-settings', { silent: true }).catch(() => null) }
onMounted(async () => { try { await load(); loadHelp() } finally { loading.value = false } })

function open() { edit.value = { name: '', valid_hours: 24, max_uses: 1, tags: [], monitor_only: false, require_approval: false, custom: false, customer_id: null } }
async function save() {
  if (!edit.value.name?.trim()) { toast('Name fehlt', 'error'); return }
  try { created.value = await post('/enroll-tokens', edit.value); edit.value = null; load() } catch {}
}
async function revoke(t) { if (!confirm(`Token „${t.name}“ widerrufen? Bereits registrierte Hosts bleiben verbunden.`)) return; try { await post(`/enroll-tokens/${t.id}/revoke`); load() } catch {} }
async function remove(t) { if (!confirm(`Token „${t.name}“ löschen?`)) return; try { await del(`/enroll-tokens/${t.id}`); load() } catch {} }
async function saveHelp() { try { help.value = await put('/help-settings', help.value); toast('Gespeichert – Windows-Agents übernehmen das beim nächsten Verbinden', 'success') } catch {} }
async function copy(text) { try { await navigator.clipboard.writeText(text); toast('Kopiert', 'success') } catch { toast('Bitte manuell kopieren', 'error') } }
function addTag(e) { const v = e.target.value.trim(); if (v && !edit.value.tags.includes(v)) edit.value.tags.push(v); e.target.value = '' }
const stateClass = s => ({ aktiv: 'ok', aufgebraucht: '', abgelaufen: '', widerrufen: 'crit' }[s] || '')
</script>

<template>
  <div class="row wrap" style="margin-bottom:8px;gap:12px">
    <div>
      <div class="muted small"><router-link to="/hosts" style="color:inherit">Hosts /</router-link></div>
      <h2 style="margin:0;font-size:20px">Agent-Registrierung</h2>
      <div class="muted small" style="margin-top:2px;max-width:86ch">Hosts mit Agent bauen selbst eine verschlüsselte Verbindung auf – ideal für Systeme außerhalb des eigenen Netzes. Keine offenen Ports, kein SSH nötig. Die Installation braucht ein zeitlich und mengenmäßig begrenztes Token.</div>
    </div>
    <button v-if="can('admin')" class="btn sm right" @click="open">+ Registrierungs-Token</button>
  </div>

  <div v-if="loading" class="card" style="margin-top:14px"><div class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div></div>
  <div v-else-if="!tokens.length" class="empty" style="margin-top:20px"><div class="big">⇣</div>Noch keine Registrierungs-Tokens</div>

  <div v-else class="card" style="margin-top:14px">
    <div class="list">
      <div v-for="t in tokens" :key="t.id" class="list-row" style="padding:10px 2px" :style="{ opacity: t.active ? 1 : .6 }">
        <div class="grow" style="min-width:0">
          <div class="ellipsis"><strong>{{ t.name }}</strong> <span class="badge" :class="stateClass(t.state)" style="margin-left:4px">{{ t.state }}</span>
            <span v-if="t.monitor_only" class="badge" style="margin-left:4px">Nur-Monitoring</span>
            <span v-if="t.require_approval" class="badge" style="margin-left:4px">Freigabe nötig</span></div>
          <div class="meta muted ellipsis">{{ t.prefix }}… · {{ t.uses }}/{{ t.max_uses }} · bis {{ dt(t.expires) }}<template v-if="t.hosts?.length"> · {{ t.hosts.length }} Host(s)</template></div>
        </div>
        <div v-if="can('admin')" class="row nowrap" style="gap:4px">
          <button v-if="t.active" class="btn sm ghost" @click="revoke(t)">Widerrufen</button>
          <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="remove(t)">🗑</button>
        </div>
      </div>
    </div>
  </div>

  <div v-if="help" class="card" style="margin-top:16px;max-width:640px">
    <h3 style="margin:0 0 6px;font-size:15px">Hilfe-Verknüpfung auf Windows-PCs</h3>
    <p class="muted small" style="margin:0 0 10px">Der Agent legt auf dem Desktop eine Verknüpfung an, über die Benutzer ein Problem melden – daraus entsteht im Cockpit eine Meldung am Gerät.</p>
    <label class="row" style="gap:8px"><input v-model="help.enabled" type="checkbox" style="width:auto" /> Verknüpfung anlegen</label>
    <label class="field" style="max-width:320px"><span>Name der Verknüpfung</span><input v-model="help.name" maxlength="40" /></label>
    <button class="btn sm" style="margin-top:8px" @click="saveHelp">Speichern</button>
  </div>

  <Modal v-if="edit" title="Neues Registrierungs-Token" @close="edit = null">
    <label class="field"><span>Name</span><input v-model="edit.name" placeholder="z. B. Rollout Kunde Meier" /></label>
    <div class="fg2">
      <label class="field"><span>Gültig für</span>
        <select v-if="!edit.custom" v-model.number="edit.valid_hours"><option v-for="[h, l] in DURATIONS" :key="h" :value="h">{{ l }}</option></select>
        <input v-else v-model.number="edit.valid_hours" type="number" min="0.05" step="0.5" placeholder="Stunden" />
        <label class="row small" style="gap:5px;margin-top:4px"><input v-model="edit.custom" type="checkbox" style="width:auto" /> eigene Dauer (Stunden)</label></label>
      <label class="field"><span>Maximale Anzahl Geräte</span><input v-model.number="edit.max_uses" type="number" min="1" max="1000" /></label>
    </div>
    <label v-if="store.customers.length" class="field"><span>Kunde der registrierten Hosts</span>
      <select v-model="edit.customer_id"><option :value="null">— nicht zugeordnet —</option><option v-for="c in store.customers" :key="c.id" :value="c.id">{{ c.name }}</option></select></label>
    <label class="field"><span>Tags für registrierte Hosts</span>
      <div class="row wrap" style="gap:5px">
        <span v-for="(t, i) in edit.tags" :key="t" class="badge">#{{ t }} <span class="link" style="margin-left:3px" @click="edit.tags.splice(i, 1)">✕</span></span>
        <input placeholder="+ Tag, Enter" style="width:120px" @keydown.enter.prevent="addTag" @keydown.,.prevent="addTag" />
      </div></label>
    <label class="row" style="gap:8px"><input v-model="edit.require_approval" type="checkbox" style="width:auto" /> Neue Hosts müssen erst freigegeben werden</label>
    <label class="row" style="gap:8px"><input v-model="edit.monitor_only" type="checkbox" style="width:auto" /> Nur-Monitoring: Agent nimmt keine Befehle an</label>
    <template #foot><button class="btn ghost" @click="edit = null">Abbrechen</button><button class="btn" @click="save">Token erzeugen</button></template>
  </Modal>

  <Modal v-if="created" title="Token erzeugt" size="wide" @close="created = null">
    <p style="margin:0"><strong>Das Token wird nur jetzt angezeigt.</strong> Gültig bis {{ dt(created.expires) }} für {{ created.max_uses }} Gerät(e).</p>
    <div class="field"><span>Linux (als root bzw. mit sudo)</span>
      <div class="row" style="flex-wrap:nowrap;gap:6px"><pre class="code-block small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.linux }}</pre><button class="btn sm ghost" @click="copy(created.commands.linux)">Kopieren</button></div></div>
    <div class="field"><span>Windows (PowerShell als Administrator)</span>
      <div class="row" style="flex-wrap:nowrap;gap:6px"><pre class="code-block small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.windows }}</pre><button class="btn sm ghost" @click="copy(created.commands.windows)">Kopieren</button></div></div>
    <details v-if="created.commands.https" class="small"><summary>Bei selbstsigniertem Zertifikat</summary>
      <div class="row" style="flex-wrap:nowrap;gap:6px;margin-top:6px"><pre class="code-block small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.linux_insecure }}</pre><button class="btn sm ghost" @click="copy(created.commands.linux_insecure)">Kopieren</button></div>
      <div class="row" style="flex-wrap:nowrap;gap:6px;margin-top:6px"><pre class="code-block small" style="flex:1;margin:0;white-space:pre-wrap;word-break:break-all">{{ created.commands.windows_insecure }}</pre><button class="btn sm ghost" @click="copy(created.commands.windows_insecure)">Kopieren</button></div></details>
    <div class="field"><span>Token</span><div class="row" style="flex-wrap:nowrap;gap:6px"><code style="flex:1;word-break:break-all">{{ created.token }}</code><button class="btn sm ghost" @click="copy(created.token)">Kopieren</button></div></div>
    <p class="muted small">Die Hosts müssen <span class="mono">{{ created.commands.server_url }}</span> erreichen. Windows: Dienst <span class="mono">ITManagerAgent</span>.</p>
    <template #foot><button class="btn" @click="created = null">Fertig</button></template>
  </Modal>
</template>

<style scoped>
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
</style>
