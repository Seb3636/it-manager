<script setup>
// Großes Log-Fenster (route meta.bare, per window.open geöffnet) im Stil der Sophos-Protokollansicht:
// Tabs je Log-Art (Firewall, WAF, Content Filtering, Event, System Health …), je Tab eine echte
// Tabelle mit typgerechten Spalten und passenden Filtern (Aktion Erlaubt/Verweigert, Kategorie,
// Schwere, Volltext). Zeile anklicken = alle Rohfelder.
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get } from '../api'

const route = useRoute()
const id = Number(route.params.id)

const info = ref({ port: 514, source: null, configured: null, sources: [], types: [], subtypes: [], device: '' })
const lines = ref([])
const connected = ref(false)
const paused = ref(false)
const autoscroll = ref(true)
const source = ref(null)
const activeType = ref('')     // '' = Alle
const subtype = ref('')        // Aktion/Subtyp (serverseitig)
const maxSev = ref('')
const q = ref('')
const extraVal = ref('')       // typ-spezifischer Zusatzfilter (z. B. Kategorie), clientseitig
const expanded = ref(new Set())
const pane = ref(null)
const now = ref(Date.now())
let ws = null, clock = null
const MAX = 6000

const sevClass = s => s == null ? 'dim' : s <= 3 ? 'crit' : s === 4 ? 'warn' : s <= 6 ? 'info' : 'dim'
const BOILER = new Set(['device_name', 'timestamp', 'device_model', 'device_serial_id', 'log_id', 'log_version',
  'log_type', 'log_subtype', 'log_component', 'severity', 'fw_rule_section'])

function parseKV(msg) {
  const out = {}; const re = /(\w+)=(?:"([^"]*)"|(\S+))/g; let m
  while ((m = re.exec(msg || ''))) out[m[1]] = m[2] !== undefined ? m[2] : m[3]
  return out
}
function fieldsOf(l) { if (!l._f) l._f = parseKV(l.msg); return l._f }
function hostport(ip, port) { return ip ? (port ? `${ip}:${port}` : ip) : '' }
function healthVals(f) { return Object.entries(f).filter(([k]) => !BOILER.has(k)).map(([k, v]) => `${k}=${v}`).join('  ') }
function actCls(st) {
  const s = (st || '').toLowerCase()
  if (['denied', 'drop', 'dropped', 'deny', 'blocked', 'reset'].includes(s)) return 'deny'
  if (['allowed', 'allow', 'accept', 'permitted'].includes(s)) return 'allow'
  return 'neutral'
}

// Spaltenlayout je Log-Art. get(l, f) liefert den Zelltext; act:true nutzt Aktions-Farbe.
const LAYOUTS = {
  'Firewall': {
    cols: [
      { label: 'Aktion', w: '92px', act: true, get: l => l.subtype },
      { label: 'Regel', w: '64px', get: (l, f) => f.fw_rule_id ? '#' + f.fw_rule_id : '' },
      { label: 'Quell-IP', w: '140px', get: (l, f) => f.src_ip },
      { label: 'Ziel-IP', w: '140px', get: (l, f) => f.dst_ip },
      { label: 'Ziel-Port', w: '78px', get: (l, f) => f.dst_port },
      { label: 'Proto', w: '64px', get: (l, f) => f.protocol },
      { label: 'Quell-Interface', w: '120px', get: (l, f) => f.in_interface },
      { label: 'Ziel-Interface', w: '120px', get: (l, f) => f.out_interface },
    ],
  },
  'Content Filtering': {
    extra: { field: 'http_category', label: 'Kategorie' },
    cols: [
      { label: 'Aktion', w: '92px', act: true, get: l => l.subtype },
      { label: 'Quell-IP', w: '130px', get: (l, f) => f.src_ip },
      { label: 'Kategorie', w: '170px', get: (l, f) => f.http_category },
      { label: 'Domain', w: '190px', get: (l, f) => f.domain },
      { label: 'URL', grow: true, get: (l, f) => f.url },
      { label: 'Status', w: '64px', get: (l, f) => f.http_status },
    ],
  },
  'WAF': {
    extra: { field: 'http_status', label: 'Status' },
    cols: [
      { label: 'Status', w: '64px', get: (l, f) => f.http_status },
      { label: 'Methode', w: '78px', get: (l, f) => f.http_method },
      { label: 'Quell-IP', w: '130px', get: (l, f) => f.src_ip },
      { label: 'Benutzer', w: '110px', get: (l, f) => f.user_name },
      { label: 'Domain', w: '180px', get: (l, f) => f.domain },
      { label: 'URL', grow: true, get: (l, f) => f.url },
      { label: 'Grund', w: '200px', get: (l, f) => f.reason || f.message },
    ],
  },
  'Event': {
    cols: [
      { label: 'Komponente', w: '160px', get: (l, f) => f.log_component },
      { label: 'Subtyp', w: '110px', get: l => l.subtype },
      { label: 'Status', w: '88px', get: (l, f) => f.status },
      { label: 'Benutzer', w: '130px', get: (l, f) => f.user_name },
      { label: 'Quell-IP', w: '130px', get: (l, f) => f.src_ip },
      { label: 'Meldung', grow: true, get: (l, f) => f.message },
    ],
  },
  'System Health': {
    cols: [
      { label: 'Komponente', w: '170px', get: (l, f) => f.log_component },
      { label: 'Subtyp', w: '120px', get: l => l.subtype },
      { label: 'Werte', grow: true, get: (l, f) => healthVals(f) },
    ],
  },
}
const GENERIC = {
  cols: [
    { label: 'Typ', w: '200px', get: (l, f) => [l.log_type, f.log_component].filter(Boolean).join(' · ') },
    { label: 'Meldung', grow: true, get: (l, f) => healthVals(f) || l.msg },
  ],
}
const layout = computed(() => LAYOUTS[activeType.value] || GENERIC)

function timeOf(l) {
  const f = fieldsOf(l)
  const d = new Date(f.timestamp || l.ts)
  return isNaN(d) ? '' : d.toLocaleTimeString('de-DE')
}
function cell(l, c) { return c.get(l, fieldsOf(l)) || '' }
// Spalten füllen die Fensterbreite: proportional zur Grundbreite wachsen (grow-Spalte stärker),
// aber bei schmalem Fenster schrumpfen (Ellipsis).
function colStyle(c) {
  if (c.grow) return { flex: '400 1 220px', minWidth: '160px' }
  const n = parseInt(c.w) || 100
  return { flex: `${n} 1 ${n}px` }
}
function toggle(lid) { const s = new Set(expanded.value); s.has(lid) ? s.delete(lid) : s.add(lid); expanded.value = s }

// Tabs je Log-Art mit Zähler (kein „Alle" – jede Art hat ihre eigene Spalten-/Filter-Ansicht)
const tabs = computed(() => info.value.types.map(t => ({ type: t.type, label: t.type === '—' ? 'Sonstige' : t.type, lines: t.lines })))

// clientseitiger Zusatzfilter (Kategorie o. ä.) + abgeleitete Optionen
const extraField = computed(() => layout.value.extra?.field || null)
const extraOptions = computed(() => {
  if (!extraField.value) return []
  const set = new Map()
  for (const l of lines.value) { const v = fieldsOf(l)[extraField.value]; if (v) set.set(v, (set.get(v) || 0) + 1) }
  return [...set.entries()].sort((a, b) => b[1] - a[1]).map(([v, n]) => ({ v, n }))
})
const rows = computed(() => (extraField.value && extraVal.value)
  ? lines.value.filter(l => fieldsOf(l)[extraField.value] === extraVal.value) : lines.value)

const lastTs = computed(() => lines.value.length ? new Date(lines.value[lines.value.length - 1].ts).getTime() : 0)
const staleSec = computed(() => lastTs.value > 1.6e12 ? Math.round((now.value - lastTs.value) / 1000) : null)

function matchLive(l) {
  if (activeType.value && activeType.value !== '—' && (l.log_type || '') !== activeType.value) return false
  if (subtype.value && (l.subtype || '') !== subtype.value) return false
  if (maxSev.value !== '' && !(l.sev != null && l.sev <= Number(maxSev.value))) return false
  if (q.value && !(l.msg || '').toLowerCase().includes(q.value.toLowerCase())) return false
  return true
}

async function scrollDown() { await nextTick(); if (autoscroll.value && pane.value) pane.value.scrollTop = pane.value.scrollHeight }
function onScroll() { if (pane.value) autoscroll.value = pane.value.scrollHeight - pane.value.scrollTop - pane.value.clientHeight < 40 }

function wsConnect() {
  if (ws) { try { ws.close() } catch {} ws = null }
  if (!source.value) return
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  ws = new WebSocket(`${proto}://${location.host}/api/network/devices/${id}/syslog/ws?source=${encodeURIComponent(source.value)}`)
  ws.onopen = () => { connected.value = true }
  ws.onclose = () => { connected.value = false }
  ws.onmessage = e => {
    if (paused.value) return
    const m = JSON.parse(e.data)
    if (m.type === 'line' && matchLive(m.line)) {
      lines.value.push(m.line)
      if (lines.value.length > MAX) lines.value.splice(0, lines.value.length - MAX)
      scrollDown()
    }
  }
}

async function reload() {
  const p = new URLSearchParams({ limit: '2000' })
  if (source.value) p.set('source', source.value)
  if (activeType.value && activeType.value !== '—') p.set('log_type', activeType.value)
  if (subtype.value) p.set('subtype', subtype.value)
  if (maxSev.value !== '') p.set('max_sev', maxSev.value)
  if (q.value) p.set('q', q.value)
  const r = await get(`/network/devices/${id}/syslog?${p}`).catch(() => null)
  if (!r) return
  info.value = r
  if (!source.value) source.value = r.source
  lines.value = r.lines || []
  expanded.value = new Set()
  wsConnect()
  scrollDown()
}
function pickTab(t) { if (activeType.value === t) return; activeType.value = t; subtype.value = ''; extraVal.value = ''; reload() }
function pickSource(ip) { source.value = ip; lines.value = []; reload() }
let searchTimer
function onSearch() { clearTimeout(searchTimer); searchTimer = setTimeout(reload, 350) }

onMounted(async () => {
  document.title = `Log · Gerät ${id}`
  await reload()
  if (info.value.device) document.title = `Log · ${info.value.device}`
  if (!activeType.value && info.value.types.length) pickTab(info.value.types[0].type)  // Standard: häufigste Log-Art
  clock = setInterval(() => { now.value = Date.now() }, 1000)
})
onUnmounted(() => { if (ws) try { ws.close() } catch {}; clearInterval(clock) })
</script>

<template>
  <div class="slog">
    <header class="slog-head">
      <strong>{{ info.device || 'Syslog' }}</strong>
      <span class="dot" :class="connected ? 'ok' : ''" :title="connected ? 'Live verbunden' : 'getrennt'"></span>
      <span class="muted small">Port {{ info.port }}</span>
      <div class="grow"></div>
      <label class="chip">Quelle
        <select :value="source || ''" class="mono" @change="pickSource($event.target.value)">
          <option v-if="!info.sources.length" value="">—</option>
          <option v-for="s in info.sources" :key="s.ip" :value="s.ip">{{ s.ip }} · {{ s.lines }}</option>
        </select>
      </label>
      <button class="btn sm ghost" @click="reload">↻ Neu laden</button>
    </header>

    <nav class="slog-tabs">
      <button v-for="t in tabs" :key="t.type" class="tab" :class="{ active: activeType === t.type }" @click="pickTab(t.type)">
        {{ t.label }} <span class="cnt">{{ t.lines }}</span>
      </button>
    </nav>

    <div class="slog-filters">
      <label v-if="info.subtypes.length" class="chip">Aktion
        <select v-model="subtype" @change="reload">
          <option value="">alle</option>
          <option v-for="s in info.subtypes" :key="s.subtype" :value="s.subtype">{{ s.subtype }} ({{ s.lines }})</option>
        </select>
      </label>
      <label v-if="extraField" class="chip">{{ layout.extra.label }}
        <select v-model="extraVal">
          <option value="">alle</option>
          <option v-for="o in extraOptions" :key="o.v" :value="o.v">{{ o.v }} ({{ o.n }})</option>
        </select>
      </label>
      <label class="chip">Schwere
        <select v-model="maxSev" @change="reload">
          <option value="">alle</option>
          <option value="4">≥ Warnung</option>
          <option value="3">≥ Fehler</option>
          <option value="2">≥ Kritisch</option>
        </select>
      </label>
      <input v-model="q" class="search grow" placeholder="Volltext filtern (IP, Benutzer, Regel …)" @input="onSearch" />
      <button class="btn sm" :class="{ primary: paused }" @click="paused = !paused">{{ paused ? '▶ Weiter' : '⏸ Pause' }}</button>
    </div>

    <div v-if="staleSec !== null && staleSec > 120" class="slog-note">
      Seit {{ Math.floor(staleSec / 60) }} min kein neuer Eintrag – sendet die Firewall noch? (Syslog-Ziel {{ info.port }}/UDP prüfen.)
    </div>

    <div ref="pane" class="slog-body" @scroll="onScroll">
      <div v-if="!rows.length" class="empty" style="padding:40px">Keine Log-Einträge für die aktuelle Auswahl.</div>
      <div v-else class="grid">
        <div class="ghead">
          <span class="gcol" style="flex:0 0 88px">Zeit</span>
          <span class="gcol" style="flex:0 0 72px">Schwere</span>
          <span v-for="c in layout.cols" :key="c.label" class="gcol" :style="colStyle(c)">{{ c.label }}</span>
        </div>
        <template v-for="(l, i) in rows" :key="l.id">
          <div class="grow-row" :class="{ open: expanded.has(l.id), alt: i % 2 === 1 }" @click="toggle(l.id)">
            <span class="gcol time mono" style="flex:0 0 88px">{{ timeOf(l) }}</span>
            <span class="gcol" style="flex:0 0 72px"><span class="sev" :class="sevClass(l.sev)">{{ l.sev_label || '·' }}</span></span>
            <span v-for="c in layout.cols" :key="c.label" class="gcol" :style="colStyle(c)" :title="cell(l, c)">
              <span v-if="c.act" class="act" :class="actCls(cell(l, c))">{{ cell(l, c) || '·' }}</span>
              <span v-else class="mono">{{ cell(l, c) }}</span>
            </span>
          </div>
          <div v-if="expanded.has(l.id)" class="detail">
            <div class="fields">
              <template v-for="(v, k) in fieldsOf(l)" :key="k"><span class="fk">{{ k }}</span><span class="fv mono">{{ v }}</span></template>
              <template v-if="!Object.keys(fieldsOf(l)).length"><span class="fk">msg</span><span class="fv mono">{{ l.msg }}</span></template>
            </div>
          </div>
        </template>
      </div>
    </div>

    <footer class="slog-foot muted small">{{ rows.length }} Einträge · dauerhaft gespeichert (~30 Tage) · Zeile anklicken für alle Felder</footer>
  </div>
</template>

<style scoped>
.slog { position: fixed; inset: 0; display: flex; flex-direction: column; background: var(--bg); color: var(--text); font-size: 13px; }
.slog-head, .slog-filters, .slog-foot { display: flex; align-items: center; gap: 10px; padding: 9px 14px; border-bottom: 1px solid var(--border); flex: 0 0 auto; }
.slog-filters { flex-wrap: wrap; }
.slog-foot { border-top: 1px solid var(--border); border-bottom: 0; }
.slog-note { flex: 0 0 auto; padding: 7px 14px; background: var(--warn); color: #1a1205; font-size: 12px; }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--muted); }
.chip select, .slog-head select { background: var(--surface-2); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 4px 6px; }

.slog-tabs { display: flex; gap: 4px; padding: 6px 12px 0; border-bottom: 1px solid var(--border); flex: 0 0 auto; overflow-x: auto; }
.tab { background: transparent; border: 0; border-bottom: 2px solid transparent; color: var(--muted); padding: 6px 12px 8px;
  cursor: pointer; white-space: nowrap; font-size: 13px; }
.tab:hover { color: var(--text); }
.tab.active { color: var(--text); border-bottom-color: var(--accent, #4a90d9); font-weight: 600; }
.tab .cnt { font-size: 11px; color: var(--text-dim); margin-left: 2px; }

.slog-body { flex: 1 1 auto; min-height: 0; overflow: auto; }
.grid { width: 100%; }
/* --surface-2 ist halbtransparent → über solidem --bg schichten, sonst scheinen Zeilen durch den Kopf */
.ghead { display: flex; position: sticky; top: 0; z-index: 2;
  background: linear-gradient(var(--surface-2), var(--surface-2)), var(--bg);
  border-bottom: 1px solid var(--border); }
.ghead .gcol { font-weight: 600; color: var(--muted); font-size: 11.5px; padding: 6px 8px; }
.grow-row { display: flex; align-items: baseline; border-bottom: 1px solid var(--border); cursor: pointer; }
.grow-row.alt { background: color-mix(in srgb, var(--text) 5%, transparent); }  /* Zebrastreifen (hell/dunkel-tauglich) */
.grow-row:hover { background: var(--surface-hover); }
.grow-row.open { background: var(--surface-2); }
.gcol { padding: 4px 8px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
.gcol.time { color: var(--text-dim); }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.sev { font-weight: 600; }
.sev.crit { color: var(--crit); } .sev.warn { color: var(--warn); } .sev.info { color: var(--info); } .sev.dim { color: var(--text-dim); }
.act { display: inline-block; padding: 1px 8px; border-radius: 10px; font-size: 11.5px; font-weight: 600; }
.act.deny { background: color-mix(in srgb, var(--crit) 22%, transparent); color: var(--crit); }
.act.allow { background: color-mix(in srgb, var(--ok, #3fb950) 22%, transparent); color: var(--ok, #3fb950); }
.act.neutral { background: var(--surface-2); color: var(--muted); }

.detail { background: var(--surface); padding: 8px 12px 12px; white-space: normal; border-bottom: 1px solid var(--border); }
.fields { display: grid; grid-template-columns: max-content 1fr; gap: 3px 16px; }
.fk { color: var(--muted); }
.fv { word-break: break-all; }
</style>
