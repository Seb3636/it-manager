<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { del, get, post } from '../api'
import ScopeSelect from '../components/ScopeSelect.vue'
import { can, on, store, toast } from '../store'
import { dt } from '../utils'

const hosts = ref([])
const notices = ref([])
const busy = ref(false)
const form = ref(blank())

function blank() {
  return { title: '', body: '', severity: 'info', host_ids: [], tags: [], all_hosts: false, expires_hours: null }
}

// only hosts whose agent can receive a message (agent transport, commands allowed)
const agentHosts = computed(() => hosts.value.filter(h => h.transport === 'agent' && !h.monitor_only))

async function load() {
  ;[hosts.value, notices.value] = await Promise.all([get('/hosts'), get('/notices')])
}
onMounted(load)
const off = on('notice', n => {
  const i = notices.value.findIndex(x => x.id === n.id)
  if (i >= 0) notices.value[i] = n
  else notices.value.unshift(n)
})
onUnmounted(off)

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
  } finally { busy.value = false }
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
  pending: ['zugestellt – wartet', 'warn'], offline: ['offline – wartet', 'off'],
}
const stateLabel = s => (STATE[s] || ['unbekannt', 'off'])[0]
const stateClass = s => (STATE[s] || ['', 'off'])[1]
const SEV = { info: 'Information', warn: 'Warnung', crit: 'Dringend' }

async function removeBatch(b) {
  if (!confirm('Diese Mitteilung aus der Liste entfernen?')) return
  if (b.batch) await del(`/notices/batch/${b.batch}`)
  else await del(`/notices/${b.rows[0].id}`)
  await load()
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <h1>Mitteilungen</h1>
      <p class="hint">Eine Meldung an angemeldete Benutzer schicken – sie erscheint als kleines Fenster, das quittiert werden muss.</p>
    </header>

    <div v-if="can('operator')" class="card compose">
      <h2>Neue Mitteilung</h2>
      <div class="col">
        <label>Dringlichkeit
          <select v-model="form.severity">
            <option value="info">Information</option>
            <option value="warn">Warnung</option>
            <option value="crit">Dringend</option>
          </select>
        </label>
        <label>Titel
          <input v-model="form.title" maxlength="200" placeholder="z. B. Wartung heute Abend" />
        </label>
        <label>Nachricht
          <textarea v-model="form.body" rows="4" maxlength="4000"
                    placeholder="Text, der dem Benutzer angezeigt wird …"></textarea>
        </label>
        <label>Gültig bis (Stunden, optional)
          <input v-model.number="form.expires_hours" type="number" min="1" max="720" style="max-width:8rem"
                 placeholder="unbegrenzt" />
          <span class="hint">Nach Ablauf wird die Mitteilung nicht mehr neu zugestellt (z. B. wenn der Rechner erst später angeht).</span>
        </label>
        <div>
          <label class="check"><input type="checkbox" v-model="form.all_hosts" /> An alle Hosts mit Agent</label>
        </div>
        <div v-if="!form.all_hosts">
          <div class="hint" style="margin-bottom:4px">Empfänger auswählen:</div>
          <ScopeSelect :hosts="agentHosts" :show-devices="false"
                       v-model:hostIds="form.host_ids" v-model:tags="form.tags" />
        </div>
        <div class="row foot">
          <button class="primary" :disabled="busy" @click="send">
            An {{ targetCount }} Host(s) senden
          </button>
        </div>
      </div>
    </div>

    <h2 class="sec">Gesendet</h2>
    <p v-if="!batches.length" class="hint">Noch keine Mitteilungen gesendet.</p>
    <div v-for="b in batches" :key="b.key" class="card batch">
      <div class="batch-head">
        <span class="sev" :class="b.severity">{{ SEV[b.severity] || b.severity }}</span>
        <strong>{{ b.title }}</strong>
        <span class="spacer"></span>
        <span class="hint">{{ dt(b.created) }}<template v-if="b.created_by"> · {{ b.created_by }}</template></span>
        <span class="badge">{{ ackCount(b) }}/{{ b.rows.length }} quittiert</span>
        <button class="ghost" title="Aus Liste entfernen" @click="removeBatch(b)">✕</button>
      </div>
      <p v-if="b.body" class="batch-body">{{ b.body }}</p>
      <table class="rows">
        <tbody>
          <tr v-for="r in b.rows" :key="r.id">
            <td class="host">{{ r.host_name || ('Host ' + r.host_id) }}</td>
            <td><span class="st" :class="stateClass(r.state)">{{ stateLabel(r.state) }}</span></td>
            <td class="when">
              <template v-if="r.acknowledged">quittiert {{ dt(r.acknowledged) }}<template v-if="r.ack_user"> · {{ r.ack_user }}</template></template>
              <template v-else-if="r.delivered">angezeigt {{ dt(r.delivered) }}</template>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.compose { max-width: 720px; }
.compose h2, .sec { margin: 0 0 .6rem; }
.sec { margin-top: 1.4rem; }
.col { display: flex; flex-direction: column; gap: .7rem; }
.col > label { display: flex; flex-direction: column; gap: .25rem; font-weight: 600; }
.col input, .col select, .col textarea { font: inherit; }
.foot { justify-content: flex-end; margin-top: .3rem; }
.batch { margin-bottom: .8rem; }
.batch-head { display: flex; align-items: center; gap: .6rem; flex-wrap: wrap; }
.batch-head .spacer { flex: 1; }
.batch-body { margin: .5rem 0 .4rem; white-space: pre-wrap; color: var(--text-dim, #aaa); }
.sev { padding: .1rem .5rem; border-radius: 1rem; font-size: .8rem; font-weight: 700; color: #fff; }
.sev.info { background: #2563eb; } .sev.warn { background: #ea9b08; } .sev.crit { background: #ef4444; }
table.rows { width: 100%; border-collapse: collapse; margin-top: .4rem; }
table.rows td { padding: .25rem .4rem; border-top: 1px solid var(--border, #333); font-size: .9rem; }
table.rows td.host { font-weight: 600; } td.when { color: var(--text-dim, #999); text-align: right; }
.st { font-weight: 600; } .st.ok { color: #22c55e; } .st.warn { color: #ea9b08; } .st.off { color: #888; }
</style>
