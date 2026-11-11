<script setup>
import { computed, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { can, toast } from '../store'
import { dt } from '../../src/utils'

const routes = ref([])
const kinds = ref({})
const smtp = ref(null)
const log = ref([])
const loading = ref(true)
const testing = ref({})
const testTo = ref('')
const smtpBusy = ref(false)

async function load() {
  // each section loads independently – one failing endpoint must never blank the whole page
  const jobs = [
    get('/mail/routes').then(r => { routes.value = r }).catch(() => {}),
    get('/alert-kinds', { silent: true }).then(k => { kinds.value = k }).catch(() => {}),
  ]
  if (can('admin')) jobs.push(get('/mail/smtp', { silent: true }).then(s => { smtp.value = s }).catch(() => {}))
  if (can('operator')) jobs.push(get('/mail/log?limit=100', { silent: true }).then(l => { log.value = l || [] }).catch(() => {}))
  await Promise.allSettled(jobs)
  loading.value = false
}
onMounted(load)

const SEV = { info: ['info', 'ab Info'], warning: ['warn', 'ab Warnung'], critical: ['crit', 'nur Kritisch'] }
function scope(r) {
  const parts = []
  if (r.host_ids?.length) parts.push(`${r.host_ids.length} Host(s)`)
  if (r.device_ids?.length) parts.push(`${r.device_ids.length} Gerät(e)`)
  if (r.customer_ids?.length) parts.push(`${r.customer_ids.length} Kunde(n)`)
  if (r.tags?.length) parts.push(...r.tags.map(t => '#' + t))
  return parts.join(', ') || 'alle'
}
function kindText(r) {
  if (!r.kinds?.length) return 'alle Alarmtypen'
  const names = r.kinds.map(k => kinds.value[k] || k)
  return names.length > 3 ? `${names.slice(0, 3).join(', ')} +${names.length - 3}` : names.join(', ')
}
async function testRoute(r) {
  testing.value = { ...testing.value, [r.id]: true }
  try { await post(`/mail/routes/${r.id}/test`); toast(`Test an „${r.name}“ gesendet`, 'success') }
  catch {} finally { testing.value = { ...testing.value, [r.id]: false } }
}
async function testSmtp() {
  if (!testTo.value.trim()) return
  smtpBusy.value = true
  try { await post('/mail/smtp/test', { to: testTo.value.trim() }); toast('Test-E-Mail gesendet', 'success'); testTo.value = '' }
  catch {} finally { smtpBusy.value = false }
}
const logCls = s => s === 'sent' || s === 'ok' ? 'ok' : s === 'failed' || s === 'error' ? 'crit' : ''
// recipients can arrive as an array (routes) or a comma-separated string (log) – render both safely
const recips = r => Array.isArray(r) ? r.join(', ') : (r || '')
</script>

<template>
  <div v-if="loading" class="grid cards"><div v-for="i in 3" :key="i" class="skeleton" style="height:140px"></div></div>

  <template v-else>
    <!-- SMTP -->
    <div v-if="can('admin')" class="card" style="margin-bottom:20px">
      <div class="row" style="margin-bottom:12px">
        <h3 style="margin:0;font-size:16px">E-Mail-Versand (SMTP)</h3>
        <span class="badge right" :class="smtp?.server ? 'ok' : 'warn'">{{ smtp?.server ? 'konfiguriert' : 'nicht eingerichtet' }}</span>
      </div>
      <div v-if="smtp?.server" class="list">
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Server</div><span class="mono small">{{ smtp.server }}:{{ smtp.port }} ({{ smtp.security }})</span></div>
        <div class="list-row" style="padding:7px 2px"><div class="grow dim">Absender</div><span class="small">{{ smtp.from_name ? smtp.from_name + ' · ' : '' }}{{ smtp.from_addr || '–' }}</span></div>
      </div>
      <div class="row wrap" style="gap:8px;margin-top:12px">
        <input v-model="testTo" placeholder="test@firma.de" style="flex:1;min-width:200px" />
        <button class="btn" :disabled="smtpBusy || !smtp?.server" @click="testSmtp">
          <span v-if="smtpBusy" class="spin" style="width:15px;height:15px;border-width:2px"></span><span v-else>Test-E-Mail senden</span>
        </button>
        <router-link to="/integrations/smtp" class="btn ghost">Einrichten →</router-link>
      </div>
    </div>

    <!-- routes -->
    <div class="section-title" style="margin:0 2px 12px">Benachrichtigungsregeln</div>
    <div v-if="!routes.length" class="empty"><div class="big">✉</div>Keine Regeln
      <div class="muted small" style="margin-top:8px">Legt fest, wer bei welchen Alarmen informiert wird – in der klassischen Oberfläche anlegen.</div>
    </div>
    <div v-else class="grid cards">
      <div v-for="r in routes" :key="r.id" class="ecard" :style="{ opacity: r.enabled ? 1 : .55 }">
        <div class="head">
          <div class="avatar">✉</div>
          <div class="grow" style="min-width:0">
            <div class="name ellipsis">{{ r.name }}</div>
            <div class="meta ellipsis">{{ recips(r.recipients) || (r.channel_ids?.length ? r.channel_ids.length + ' Kanal/Kanäle' : 'keine Empfänger') }}</div>
          </div>
          <span class="badge" :class="SEV[r.min_severity]?.[0]">{{ SEV[r.min_severity]?.[1] || r.min_severity }}</span>
        </div>
        <div class="list" style="margin-top:2px">
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Alarmtypen</div><span class="small right ellipsis">{{ kindText(r) }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Bereich</div><span class="small right ellipsis">{{ scope(r) }}</span></div>
        </div>
        <div class="row wrap" style="gap:6px">
          <span v-if="r.send_resolved" class="badge">auch „behoben“</span>
          <span v-if="r.repeat_hours" class="badge">Wiederholung {{ r.repeat_hours }} h</span>
          <span v-if="r.schedule?.enabled" class="badge">Ruhezeiten</span>
          <span v-if="!r.enabled" class="badge">deaktiviert</span>
          <button v-if="can('operator')" class="btn sm right" :disabled="testing[r.id]" @click="testRoute(r)">
            <span v-if="testing[r.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Test</span>
          </button>
        </div>
      </div>
    </div>

    <!-- log -->
    <template v-if="can('operator') && log.length">
      <div class="section-title">Versand-Protokoll</div>
      <div class="card">
        <div class="list">
          <div v-for="x in log" :key="x.id" class="list-row">
            <span class="dot" :class="logCls(x.status)"></span>
            <div class="grow">
              <div class="ellipsis">{{ x.subject }}</div>
              <div class="meta muted ellipsis">{{ x.route || x.channel }} · {{ recips(x.recipients) }}<template v-if="x.error"> · {{ x.error }}</template></div>
            </div>
            <span class="muted small nowrap">{{ dt(x.ts) }}</span>
          </div>
        </div>
      </div>
    </template>
  </template>
</template>
