<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post } from '../api'
import { can, on, toast } from '../store'
import { dt } from '../../src/utils'

const hosts = ref([])
const notices = ref([])
const busy = ref(false)
const loading = ref(true)
const form = ref(blank())

function blank() {
  return { title: '', body: '', severity: 'info', host_ids: [], tags: [], all_hosts: false, expires_hours: null }
}

// only hosts whose agent can receive a message (agent transport, commands allowed)
const agentHosts = computed(() => hosts.value.filter(h => h.transport === 'agent' && !h.monitor_only))
const allTags = computed(() => [...new Set(agentHosts.value.flatMap(h => h.tags || []))].sort())

async function load() {
  try { [hosts.value, notices.value] = await Promise.all([get('/hosts'), get('/notices')]) }
  finally { loading.value = false }
}
onMounted(load)
const off = on('notice', n => {
  const i = notices.value.findIndex(x => x.id === n.id)
  if (i >= 0) notices.value[i] = n
  else notices.value.unshift(n)
})
onUnmounted(off)

function toggleIn(arr, v) { const i = arr.indexOf(v); i >= 0 ? arr.splice(i, 1) : arr.push(v) }

const targetCount = computed(() => {
  if (form.value.all_hosts) return agentHosts.value.length
  const tags = new Set(form.value.tags.map(t => t.toLowerCase()))
  return agentHosts.value.filter(h => form.value.host_ids.includes(h.id)
    || (tags.size && (h.tags || []).some(t => tags.has(String(t).toLowerCase())))).length
})

async function send() {
  if (!form.value.title.trim()) return toast('Bitte einen Titel eingeben', 'error')
  if (!targetCount.value) return toast('Keine Empfänger ausgewählt', 'error')
  busy.value = true
  try {
    const r = await post('/notices', form.value)
    toast(`Mitteilung an ${r.count} Host(s) gesendet`, 'success')
    form.value = blank()
    await load()
  } catch {} finally { busy.value = false }
}

// group notices by batch (one "send" = one card)
const batches = computed(() => {
  const map = new Map()
  for (const n of notices.value) {
    const key = n.batch || `single-${n.id}`
    if (!map.has(key)) map.set(key, { key, batch: n.batch, title: n.title, body: n.body, severity: n.severity,
                                       created: n.created, created_by: n.created_by, rows: [] })
    map.get(key).rows.push(n)
  }
  return [...map.values()].sort((a, b) => String(b.created).localeCompare(String(a.created)))
})
const ackCount = b => b.rows.filter(r => r.state === 'acknowledged').length

const STATE = {
  acknowledged: ['quittiert', 'ok'], delivered: ['angezeigt', 'warn'],
  pending: ['zugestellt – wartet', 'warn'], offline: ['offline – wartet', ''],
}
const stateLabel = s => (STATE[s] || ['unbekannt', ''])[0]
const stateClass = s => (STATE[s] || ['', ''])[1]
const SEV = { info: 'Information', warn: 'Warnung', crit: 'Dringend' }
const sevClass = s => ({ info: 'info', warn: 'warn', crit: 'crit' }[s] || 'info')

async function removeBatch(b) {
  if (!confirm('Diese Mitteilung aus der Liste entfernen?')) return
  try {
    if (b.batch) await del(`/notices/batch/${b.batch}`)
    else await del(`/notices/${b.rows[0].id}`)
    await load()
  } catch {}
}
</script>

<template>
  <div style="margin-bottom:14px">
    <h2 style="margin:0;font-size:20px">Mitteilungen</h2>
    <div class="muted small" style="margin-top:2px">Eine Meldung an angemeldete Benutzer schicken – sie erscheint als kleines Fenster, das quittiert werden muss.</div>
  </div>

  <div v-if="can('operator')" class="card" style="max-width:720px;margin-bottom:22px">
    <h3 style="margin:0 0 12px;font-size:16px">Neue Mitteilung</h3>
    <label class="field"><span>Dringlichkeit</span>
      <select v-model="form.severity">
        <option value="info">Information</option>
        <option value="warn">Warnung</option>
        <option value="crit">Dringend</option>
      </select></label>
    <label class="field"><span>Titel</span>
      <input v-model="form.title" maxlength="200" placeholder="z. B. Wartung heute Abend" /></label>
    <label class="field"><span>Nachricht</span>
      <textarea v-model="form.body" rows="4" maxlength="4000" placeholder="Text, der dem Benutzer angezeigt wird …"></textarea></label>
    <label class="field"><span>Gültig bis (Stunden, optional)</span>
      <input v-model.number="form.expires_hours" type="number" min="1" max="720" style="max-width:8rem" placeholder="unbegrenzt" />
      <span class="muted small">Nach Ablauf wird die Mitteilung nicht mehr neu zugestellt (z. B. wenn der Rechner erst später angeht).</span></label>

    <label class="row" style="gap:8px;margin:6px 0"><input type="checkbox" v-model="form.all_hosts" style="width:auto" /> An alle Hosts mit Agent ({{ agentHosts.length }})</label>

    <template v-if="!form.all_hosts">
      <div class="field" v-if="allTags.length"><span>Tags</span>
        <div class="row wrap" style="gap:5px"><label v-for="t in allTags" :key="t" class="badge link" :class="{ ok: form.tags.includes(t) }" style="cursor:pointer">
          <input type="checkbox" :checked="form.tags.includes(t)" style="display:none" @change="toggleIn(form.tags, t)" /> #{{ t }}</label></div></div>
      <div class="field"><span>Hosts</span>
        <div class="row wrap" style="gap:5px;max-height:160px;overflow:auto"><label v-for="h in agentHosts" :key="h.id" class="badge link" :class="{ ok: form.host_ids.includes(h.id) }" style="cursor:pointer">
          <input type="checkbox" :checked="form.host_ids.includes(h.id)" style="display:none" @change="toggleIn(form.host_ids, h.id)" /> {{ h.name }}</label>
          <span v-if="!agentHosts.length" class="muted small">Keine Hosts mit Agent.</span></div></div>
    </template>

    <div class="row" style="justify-content:flex-end;margin-top:12px">
      <button class="btn primary" :disabled="busy || !targetCount" @click="send">
        <span v-if="busy" class="spin" style="width:14px;height:14px;border-width:2px"></span>
        <span v-else>An {{ targetCount }} Host(s) senden</span>
      </button>
    </div>
  </div>

  <div class="section-title" style="margin:0 2px 12px">Gesendet</div>
  <div v-if="loading" class="card"><div class="row" style="justify-content:center;padding:30px"><span class="spin"></span></div></div>
  <p v-else-if="!batches.length" class="muted">Noch keine Mitteilungen gesendet.</p>

  <div v-for="b in batches" :key="b.key" class="card" style="margin-bottom:12px">
    <div class="row wrap" style="gap:8px;align-items:center">
      <span class="badge" :class="sevClass(b.severity)">{{ SEV[b.severity] || b.severity }}</span>
      <strong>{{ b.title }}</strong>
      <span class="grow"></span>
      <span class="muted small">{{ dt(b.created) }}<template v-if="b.created_by"> · {{ b.created_by }}</template></span>
      <span class="badge" :class="ackCount(b) === b.rows.length ? 'ok' : ''">{{ ackCount(b) }}/{{ b.rows.length }} quittiert</span>
      <button class="icon-btn" title="Aus Liste entfernen" @click="removeBatch(b)">✕</button>
    </div>
    <p v-if="b.body" class="muted" style="margin:8px 0 4px;white-space:pre-wrap">{{ b.body }}</p>
    <div class="list" style="margin-top:6px">
      <div v-for="r in b.rows" :key="r.id" class="list-row" style="padding:5px 2px">
        <div class="grow ellipsis"><strong>{{ r.host_name || ('Host ' + r.host_id) }}</strong></div>
        <span class="dot" :class="stateClass(r.state)"></span>
        <span class="small" style="min-width:120px">{{ stateLabel(r.state) }}</span>
        <span class="muted small right ellipsis">
          <template v-if="r.acknowledged">quittiert {{ dt(r.acknowledged) }}<template v-if="r.ack_user"> · {{ r.ack_user }}</template></template>
          <template v-else-if="r.delivered">angezeigt {{ dt(r.delivered) }}</template>
        </span>
      </div>
    </div>
  </div>
</template>
