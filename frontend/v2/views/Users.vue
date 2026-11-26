<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { customerName, store, toast } from '../store'
import { dt } from '../../src/utils'
import Modal from '../components/Modal.vue'

const users = ref([])
const loading = ref(true)
const smtpReady = ref(false)
const edit = ref(null)
const busy = ref(0)          // user id currently getting a reset mail
const saving = ref(false)

const AREAS = [
  { key: 'webscan', label: 'Web-Sicherheit' },
  { key: 'breachwatch', label: 'Datenleck-Überwachung' },
]
const ROLES = { viewer: 'Betrachter', operator: 'Bearbeiter', admin: 'Administrator' }
const roleCls = r => r === 'admin' ? 'crit' : r === 'operator' ? 'info' : ''

async function load() {
  try { users.value = await get('/users') } finally { loading.value = false }
}
onMounted(() => {
  load()
  get('/mail/smtp', { silent: true }).then(s => (smtpReady.value = !!s.server)).catch(() => {})
})

function open(u) {
  edit.value = u
    ? { ...u, password: '', reset_totp: false, customers: [...(u.customers || [])], limited: !!u.customers?.length,
        pages: [...(u.pages || [])], confined: !!u.pages?.length }
    : { username: '', email: '', role: 'viewer', password: '', active: true, send_invite: smtpReady.value,
        customers: [], limited: false, pages: [], confined: false }
}
function onRole() {   // admins always have full, unrestricted access
  if (edit.value.role === 'admin') { edit.value.limited = false; edit.value.confined = false }
}
async function save() {
  const e = edit.value
  const u = { ...e, customers: e.limited ? e.customers : [], pages: e.confined ? e.pages : [] }
  if (u.role === 'admin' && (e.limited || e.confined)) { toast('Administratoren haben immer vollen Zugriff', 'error'); return }
  if (e.limited && !u.customers.length) { toast('Mindestens einen Kunden wählen', 'error'); return }
  if (e.confined && !u.pages.length) { toast('Mindestens einen Bereich wählen', 'error'); return }
  saving.value = true
  try {
    u.id ? await put(`/users/${u.id}`, u) : await post('/users', { ...u, password: u.send_invite ? '' : u.password })
    edit.value = null
    toast(!u.id && u.send_invite ? `Benutzer angelegt – Einladung an ${u.email} gesendet` : 'Gespeichert', 'success')
    load()
  } catch {} finally { saving.value = false }
}
async function sendReset(u) {
  if (!confirm(`${u.invite_pending ? 'Einladung erneut' : 'Link zum Zurücksetzen des Passworts'} an ${u.email} senden?`)) return
  busy.value = u.id
  try { await post(`/users/${u.id}/send-reset`); toast(`Link an ${u.email} gesendet`, 'success') }
  catch {} finally { busy.value = 0 }
}
async function remove(u) {
  if (!confirm(`Benutzer „${u.username}“ wirklich löschen?`)) return
  try { await del(`/users/${u.id}`); toast('Benutzer gelöscht', 'success'); load() } catch {}
}

function scope(u) {
  const parts = []
  if (u.customers?.length) parts.push(u.customers.map(customerName).filter(Boolean).join(', '))
  if (u.pages?.length) parts.push('nur ' + u.pages.map(p => AREAS.find(a => a.key === p)?.label || p).join(', '))
  return parts.join(' · ')
}
const stat = computed(() => ({
  total: users.value.length,
  active: users.value.filter(u => u.active).length,
  admins: users.value.filter(u => u.role === 'admin' && u.active).length,
  pending: users.value.filter(u => u.invite_pending).length,
}))
</script>

<template>
  <!-- summary -->
  <div class="grid tiles" style="margin-bottom:20px">
    <div class="tile" style="--tint:var(--info)"><div class="tile-top"><div class="ico">◑</div></div>
      <div class="value">{{ stat.total }}</div><div class="label">Benutzer</div><div class="foot">{{ stat.active }} aktiv</div></div>
    <div class="tile" style="--tint:var(--info)"><div class="tile-top"><div class="ico">★</div></div>
      <div class="value">{{ stat.admins }}</div><div class="label">Administratoren</div><div class="foot">voller Zugriff</div></div>
    <div class="tile" :style="{ '--tint': stat.pending ? 'var(--warn)' : 'var(--ok)' }"><div class="tile-top"><div class="ico">✉</div></div>
      <div class="value">{{ stat.pending }}</div><div class="label">Einladungen offen</div><div class="foot">{{ stat.pending ? 'warten auf Passwort' : 'keine offen' }}</div></div>
  </div>

  <div class="row wrap" style="margin-bottom:14px">
    <div class="section-title" style="margin:0">Benutzerkonten</div>
    <button class="btn sm primary right" @click="open()">+ Benutzer</button>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 4" :key="i" class="skeleton" style="height:150px"></div></div>
  <div v-else-if="!users.length" class="empty"><div class="big">◑</div>Keine Benutzer</div>
  <div v-else class="grid cards">
    <div v-for="u in users" :key="u.id" class="ecard" :style="{ opacity: u.active ? 1 : .55 }">
      <div class="head">
        <div class="avatar" :class="roleCls(u.role)">{{ (u.username || '?').slice(0, 2).toUpperCase() }}</div>
        <div class="grow" style="min-width:0">
          <div class="name ellipsis">{{ u.username }}</div>
          <div class="meta ellipsis">{{ u.email || 'keine E-Mail' }}</div>
        </div>
        <span class="badge" :class="roleCls(u.role)">{{ ROLES[u.role] || u.role }}</span>
      </div>
      <div class="list" style="margin-top:2px">
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Zugriff</div>
          <span class="small right ellipsis">{{ scope(u) || 'alle Kunden · voller Zugriff' }}</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Letzter Login</div>
          <span class="small right">{{ u.last_login ? dt(u.last_login) : 'noch nie' }}</span></div>
      </div>
      <div class="row wrap" style="gap:6px">
        <span v-if="u.oidc" class="badge">SSO</span>
        <span v-else class="badge">lokal</span>
        <span class="badge" :class="u.totp_enabled ? 'ok' : ''">2FA {{ u.totp_enabled ? 'an' : 'aus' }}</span>
        <span v-if="u.invite_pending" class="badge warn">Einladung offen</span>
        <span v-if="!u.active" class="badge">deaktiviert</span>
      </div>
      <div class="row" style="gap:8px">
        <button v-if="u.local && u.email && smtpReady && u.active" class="btn sm" :disabled="busy === u.id" @click="sendReset(u)">
          <span v-if="busy === u.id" class="spin" style="width:14px;height:14px;border-width:2px"></span>
          <span v-else>✉ {{ u.invite_pending ? 'Einladung' : 'Passwort-Link' }}</span>
        </button>
        <button class="btn sm ghost" @click="open(u)">Bearbeiten</button>
        <button class="btn sm ghost right" title="Löschen" @click="remove(u)">✕</button>
      </div>
    </div>
  </div>

  <!-- editor -->
  <Modal v-if="edit" :title="edit.id ? 'Benutzer bearbeiten' : 'Neuer Benutzer'" @close="edit = null">
    <label class="field"><span>Benutzername</span><input v-model="edit.username" :disabled="edit.oidc" required /></label>
    <label class="field"><span>E-Mail</span><input v-model="edit.email" type="email" :required="!edit.id && edit.send_invite" /></label>
    <label class="field"><span>Rolle</span>
      <select v-model="edit.role" @change="onRole">
        <option value="viewer">Betrachter – nur lesen</option>
        <option value="operator">Bearbeiter – Aktionen ausführen</option>
        <option value="admin">Administrator – alles inkl. Konfiguration</option>
      </select>
    </label>

    <div v-if="edit.role !== 'admin'" class="field"><span>Bereiche einschränken</span>
      <label class="row" style="gap:8px"><input type="checkbox" v-model="edit.confined" style="width:auto" />
        nur bestimmte Bereiche sichtbar</label>
      <div v-if="edit.confined" class="row wrap" style="gap:6px 16px;margin:4px 0 0 22px">
        <label v-for="a in AREAS" :key="a.key" class="row" style="gap:6px">
          <input type="checkbox" v-model="edit.pages" :value="a.key" style="width:auto" /> {{ a.label }}
        </label>
      </div>
      <span v-if="edit.confined" class="muted small">Alle anderen Bereiche sind gesperrt – auch direkt per Adresse nicht erreichbar. Zum Anlegen/Scannen ist mindestens die Rolle <strong>Bearbeiter</strong> nötig.</span>
    </div>

    <div v-if="edit.role !== 'admin' && store.customers.length" class="field"><span>Zugriff auf Kunden</span>
      <label class="row" style="gap:8px"><input type="radio" :value="false" v-model="edit.limited" style="width:auto" /> alle Kunden</label>
      <label class="row" style="gap:8px"><input type="radio" :value="true" v-model="edit.limited" style="width:auto" /> nur ausgewählte</label>
      <div v-if="edit.limited" class="row wrap" style="gap:4px 16px;margin:4px 0 0 22px">
        <label v-for="c in store.customers" :key="c.id" class="row" style="gap:6px">
          <input type="checkbox" v-model="edit.customers" :value="c.id" style="width:auto" /> {{ c.name }}
        </label>
      </div>
      <span v-if="edit.limited" class="muted small">Sieht nur Hosts, Geräte, Zertifikate und Alarme dieser Kunden. Skripte, Zeitpläne, Backups und Einstellungen sind gesperrt.</span>
    </div>

    <label v-if="!edit.id" class="row" style="gap:8px"><input type="checkbox" v-model="edit.send_invite" :disabled="!smtpReady" style="width:auto" />
      Einladung per E-Mail – der Benutzer legt sein Passwort selbst fest</label>
    <span v-if="!edit.id && !smtpReady" class="muted small">Für Einladungen und Passwort-Links muss ein <a href="/classic/integrations/smtp">SMTP-Server</a> eingerichtet sein.</span>

    <label v-if="!edit.oidc && (edit.id || !edit.send_invite)" class="field">
      <span>Passwort{{ edit.id ? ' (leer = unverändert)' : '' }} – min. 10 Zeichen</span>
      <input v-model="edit.password" type="password" autocomplete="new-password" />
    </label>
    <span v-if="edit.id && edit.password" class="muted small">Alle Sitzungen des Benutzers werden abgemeldet{{ edit.email ? ', eine Info-Mail geht an die hinterlegte Adresse' : '' }}.</span>

    <label class="row" style="gap:8px"><input type="checkbox" v-model="edit.active" style="width:auto" /> aktiv</label>
    <label v-if="edit.id && edit.totp_enabled" class="row" style="gap:8px"><input type="checkbox" v-model="edit.reset_totp" style="width:auto" /> 2FA zurücksetzen</label>

    <template #foot>
      <button class="btn ghost" @click="edit = null">Abbrechen</button>
      <button class="btn primary" :disabled="saving" @click="save">
        <span v-if="saving" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>Speichern</span>
      </button>
    </template>
  </Modal>
</template>
