<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get, post } from '../api'
import { can, on, toast } from '../store'
import { ago, dt } from '../../src/utils'

const route = useRoute()
const router = useRouter()
const id = Number(route.params.id)
const cert = ref(null)
const loading = ref(true)
const issuing = ref(false)
const deploying = ref(false)
const runningDep = ref({})
const showLog = ref(false)
let off

async function load() { try { cert.value = await get(`/certificates/${id}`) } finally { loading.value = false } }
onMounted(() => { load(); off = on('cert', d => { if (d.id === id) load() }) })
onUnmounted(() => off && off())

async function issue() {
  issuing.value = true
  try { await post(`/certificates/${id}/issue`); toast('Ausstellung gestartet', 'success'); setTimeout(load, 1000) }
  catch {} finally { issuing.value = false }
}
async function deployAll() {
  deploying.value = true
  try { const r = await post(`/certificates/${id}/deploy`); const bad = (r.results || []).filter(x => !x.ok).length
    toast(bad ? `${bad} Verteilung(en) fehlgeschlagen` : 'Verteilt', bad ? 'error' : 'success'); await load() }
  catch {} finally { deploying.value = false }
}
async function runDep(d) {
  runningDep.value = { ...runningDep.value, [d.id]: true }
  try { const r = await post(`/deployments/${d.id}/run`); toast(r.ok ? `„${d.target_name}“ verteilt` : `Fehler: ${r.message}`, r.ok ? 'success' : 'error'); await load() }
  catch {} finally { runningDep.value = { ...runningDep.value, [d.id]: false } }
}

function expiry(c) {
  if (c.status === 'error') return { cls: 'crit', text: 'Fehler' }
  if (c.status === 'running') return { cls: 'info', text: 'läuft …' }
  if (c.days_left == null) return { cls: '', text: c.status }
  if (c.days_left < 0) return { cls: 'crit', text: 'abgelaufen' }
  if (c.days_left < 14) return { cls: 'crit', text: `noch ${c.days_left} Tage` }
  if (c.days_left < 30) return { cls: 'warn', text: `noch ${c.days_left} Tage` }
  return { cls: 'ok', text: `noch ${c.days_left} Tage` }
}
const depCls = s => s === 'ok' ? 'ok' : s === 'error' ? 'crit' : ''
const outdated = d => cert.value?.serial && d.deployed_serial && d.deployed_serial !== cert.value.serial
</script>

<template>
  <div v-if="loading && !cert" class="grid tiles"><div v-for="i in 3" :key="i" class="skeleton" style="height:120px"></div></div>

  <template v-else-if="cert">
    <div class="row wrap" style="gap:14px;margin-bottom:20px">
      <button class="icon-btn" title="Zurück" @click="router.push('/certificates')">←</button>
      <div class="avatar" style="width:46px;height:46px;border-radius:14px;font-size:22px;background:var(--surface-2);display:grid;place-items:center">⛨</div>
      <div style="min-width:0">
        <h2 style="margin:0;font-size:22px;letter-spacing:-.01em">{{ cert.name }}</h2>
        <div class="muted mono ellipsis" style="font-size:13px">{{ (cert.domains || []).join(', ') }}</div>
      </div>
      <span class="badge" :class="expiry(cert).cls" style="margin-left:6px">
        <span v-if="cert.status === 'running'" class="spin" style="width:12px;height:12px;border-width:2px"></span>{{ expiry(cert).text }}
      </span>
      <div class="right row wrap" style="gap:8px">
        <a :href="`/classic/certificates/${id}`" class="btn sm ghost">klassische Ansicht →</a>
        <template v-if="can('operator')">
          <button class="btn sm" :disabled="deploying || !cert.deployments?.length" @click="deployAll">
            <span v-if="deploying" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Alle verteilen</span>
          </button>
          <button class="btn sm primary" :disabled="issuing || cert.status === 'running'" @click="issue">
            <span v-if="issuing" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Jetzt erneuern</span>
          </button>
        </template>
      </div>
    </div>

    <div v-if="cert.last_error" class="card" style="margin-bottom:18px;border-color:color-mix(in srgb,var(--crit) 40%,transparent)">
      <div class="row"><span class="dot crit"></span><strong>Letzter Fehler</strong></div>
      <div class="meta muted" style="margin-top:6px">{{ cert.last_error }}</div>
    </div>

    <div class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); align-items: start">
      <!-- info -->
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:16px">Details</h3>
        <div class="list">
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Status</div><span class="badge" :class="expiry(cert).cls">{{ cert.status }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Gültig bis</div><span>{{ cert.not_after ? dt(cert.not_after) : '–' }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Aussteller</div><span class="right ellipsis small">{{ cert.issuer || '–' }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Schlüssel</div><span>{{ cert.key_type }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">ACME-Server</div><span class="small ellipsis right">{{ cert.server }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Auto-Erneuerung</div><span class="badge" :class="cert.auto_renew ? 'ok' : ''">{{ cert.auto_renew ? `ab ${cert.renew_days} Tagen` : 'aus' }}</span></div>
          <div class="list-row" style="padding:7px 2px"><div class="grow dim">Auto-Verteilung</div><span class="badge" :class="cert.auto_deploy ? 'ok' : ''">{{ cert.auto_deploy ? 'an' : 'aus' }}</span></div>
          <div v-if="cert.last_run" class="list-row" style="padding:7px 2px"><div class="grow dim">Letzter Lauf</div><span>{{ ago(cert.last_run) }}</span></div>
          <div v-if="cert.fingerprint" class="list-row" style="padding:7px 2px"><div class="grow dim">Fingerprint</div><span class="mono small ellipsis right" :title="cert.fingerprint">{{ cert.fingerprint }}</span></div>
        </div>
        <div v-if="(cert.sans || []).length" style="margin-top:10px">
          <div class="dim small" style="margin-bottom:6px">Enthaltene Namen (SAN)</div>
          <div class="row wrap" style="gap:6px"><span v-for="s in cert.sans" :key="s" class="badge mono">{{ s }}</span></div>
        </div>
      </div>

      <!-- deployments -->
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:16px">Verteilziele ({{ (cert.deployments || []).length }})</h3>
        <div v-if="!cert.deployments?.length" class="empty" style="padding:30px">Keine Verteilziele zugeordnet
          <div class="muted small" style="margin-top:6px">In der klassischen Oberfläche am Zertifikat zuordnen.</div>
        </div>
        <div v-else class="list">
          <div v-for="d in cert.deployments" :key="d.id" class="list-row" style="align-items:flex-start;padding:10px 2px" :style="{ opacity: d.enabled ? 1 : .55 }">
            <span class="dot" :class="depCls(d.last_status)" style="margin-top:6px"></span>
            <div class="grow" style="min-width:0">
              <div class="ellipsis"><strong>{{ d.target_name }}</strong> <span class="muted small">· {{ d.target_type }}</span></div>
              <div class="meta muted">
                {{ d.last_status === 'ok' ? 'verteilt' : d.last_status === 'error' ? 'Fehler' : 'noch nicht verteilt' }}
                <template v-if="d.last_run"> · {{ ago(d.last_run) }}</template>
                <span v-if="outdated(d)" class="badge warn" style="margin-left:6px">veraltet</span>
              </div>
              <div v-if="d.last_status === 'error' && d.last_message" class="meta" style="color:var(--crit);margin-top:3px">{{ d.last_message }}</div>
            </div>
            <button v-if="can('operator')" class="btn sm ghost" :disabled="runningDep[d.id]" @click="runDep(d)">
              <span v-if="runningDep[d.id]" class="spin" style="width:14px;height:14px;border-width:2px"></span><span v-else>Verteilen</span>
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- log -->
    <div v-if="cert.last_log" class="card" style="margin-top:18px">
      <div class="row link" @click="showLog = !showLog" style="cursor:pointer">
        <h3 style="margin:0;font-size:16px">Protokoll</h3>
        <span class="right muted">{{ showLog ? '▾' : '▸' }}</span>
      </div>
      <pre v-if="showLog" class="code-block" style="margin-top:12px">{{ cert.last_log }}</pre>
    </div>
  </template>
</template>
