<script setup>
// Reiner Monitoring-Screen für Wand-/TV-Displays: keine Bedienelemente, nur Status.
// „bare“-Route (ohne App-Chrome), angemeldete Sitzung, immer alle Kunden, auto-aktualisierend.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { get } from '../api'
import { monitorKey, on, store } from '../store'
import { branding } from '../../src/branding'
import { ago } from '../../src/utils'

const data = ref(null)
const loading = ref(true)
const now = ref(new Date())
const updated = ref(null)
let poll, clock, offs = []

// Auto-Scroll für überlange Listen (Wanddisplay, keine Bedienung): oben halten →
// langsam nach unten → unten halten → zügig zurück. Pausiert, wenn alles passt.
const alertsEl = ref(null)
const wallEl = ref(null)
function useAutoScroll(elRef, { speed = 22, topPause = 2500, bottomPause = 4500 } = {}) {
  let raf, phase = 'top', until = 0, last = 0
  function frame(ts) {
    raf = requestAnimationFrame(frame)
    const el = elRef.value
    const dt = last ? ts - last : 0
    last = ts
    if (!el) return
    const max = el.scrollHeight - el.clientHeight
    if (max <= 2) { el.scrollTop = 0; phase = 'top'; until = 0; return }  // passt → nichts tun
    if (phase === 'top') {
      until ||= ts + topPause
      if (ts >= until) { phase = 'down'; until = 0 }
    } else if (phase === 'down') {
      el.scrollTop += speed * dt / 1000
      if (el.scrollTop >= max - 1) { el.scrollTop = max; phase = 'bottom'; until = 0 }
    } else if (phase === 'bottom') {
      until ||= ts + bottomPause
      if (ts >= until) { phase = 'up'; until = 0 }
    } else {  // up: zügig zurück nach oben
      el.scrollTop -= speed * 5 * dt / 1000
      if (el.scrollTop <= 1) { el.scrollTop = 0; phase = 'top'; until = 0 }
    }
  }
  onMounted(() => { raf = requestAnimationFrame(frame) })
  onUnmounted(() => cancelAnimationFrame(raf))
}
useAutoScroll(alertsEl)
useAutoScroll(wallEl)

async function load() {
  try {
    const key = store.user ? '' : monitorKey()
    if (key) {
      // Kiosk-Modus: token-authentifiziert, immer alle Kunden
      const r = await fetch('/api/widget/dashboard', { headers: { 'X-API-Key': key } })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      data.value = await r.json()
    } else {
      // angemeldete Sitzung: allCustomers zeigt bewusst die ganze Flotte, unabhängig vom Filter
      data.value = await get('/dashboard', { silent: true, allCustomers: true })
    }
    updated.value = new Date()
  } catch {} finally { loading.value = false }
}

onMounted(() => {
  load()
  poll = setInterval(load, 20000)
  clock = setInterval(() => { now.value = new Date() }, 1000)
  for (const ev of ['alert', 'host', 'cert', 'netdev']) offs.push(on(ev, load))
})
onUnmounted(() => { clearInterval(poll); clearInterval(clock); offs.forEach(f => f()) })

const s = computed(() => data.value?.stats || {})
const hosts = computed(() => data.value?.hosts || [])
const devices = computed(() => data.value?.devices || [])
const alerts = computed(() => data.value?.alerts || [])

// ---- Uhr / Kopf ----
const WD = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa']
const clockStr = computed(() => now.value.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' }))
const dateStr = computed(() => `${WD[now.value.getDay()]}, ${now.value.toLocaleDateString('de-DE', { day: '2-digit', month: 'long', year: 'numeric' })}`)

// ---- KPIs ----
const kindStat = k => { const h = hosts.value.filter(x => (x.kind || 'server') === k); return { online: h.filter(x => x.status === 'online').length, total: h.length } }
const srv = computed(() => kindStat('server'))
const cl = computed(() => kindStat('client'))

const kpis = computed(() => {
  const x = s.value, S = srv.value, C = cl.value
  const out = [
    { label: 'Server', value: `${S.online}/${S.total}`, state: S.online < S.total ? 'crit' : 'ok',
      foot: S.total ? (S.total - S.online ? `${S.total - S.online} offline` : 'alle online') : '—' },
  ]
  if (C.total) out.push({ label: 'Clients', value: `${C.online}/${C.total}`, state: C.online < C.total ? 'warn' : 'ok',
    foot: C.total - C.online ? `${C.total - C.online} offline` : 'alle online' })
  out.push({ label: 'Netzwerk', value: `${x.devices_online ?? 0}/${x.devices_total ?? 0}`,
    state: (x.devices_online ?? 0) < (x.devices_total ?? 0) ? 'warn' : 'ok',
    foot: x.devices_total ? ((x.devices_total - x.devices_online) ? `${x.devices_total - x.devices_online} offline` : 'alle erreichbar') : '—' })
  out.push({ label: 'Alarme', value: alerts.value.length, state: critCount.value ? 'crit' : alerts.value.length ? 'warn' : 'ok',
    foot: alerts.value.length ? (critCount.value ? `${critCount.value} kritisch` : 'offen') : 'alles ruhig' })
  out.push({ label: 'Zertifikate', value: x.certs_total ?? 0, state: x.certs_expiring ? 'warn' : 'ok',
    foot: x.certs_expiring ? `${x.certs_expiring} laufen bald ab` : 'alle gültig' })
  if (x.backup_jobs != null) out.push({ label: 'Backups', value: `${x.backup_ok ?? 0}/${x.backup_jobs}`,
    state: x.backup_failed ? 'crit' : 'ok', foot: x.backup_failed ? `${x.backup_failed} fehlgeschlagen` : 'alle ok' })
  if (x.updates) out.push({ label: 'Updates', value: x.updates, state: 'warn', foot: 'verfügbar' })
  return out
})

// ---- Alarme ----
const sevRank = { critical: 0, warning: 1, info: 2 }
const critCount = computed(() => alerts.value.filter(a => a.severity === 'critical').length)
const sortedAlerts = computed(() => [...alerts.value].sort((a, b) =>
  (sevRank[a.severity] ?? 3) - (sevRank[b.severity] ?? 3) || new Date(b.started || 0) - new Date(a.started || 0)))
const sevCls = sev => sev === 'critical' ? 'crit' : sev === 'warning' ? 'warn' : 'info'

// ---- Status-Kacheln (Hosts + Netzwerkgeräte zusammengefasst) ----
function hostState(h) {
  if (h.status !== 'online') return h.alert_offline === false ? 'idle' : 'crit'
  if ((h.cpu ?? 0) >= 90 || (h.mem ?? 0) >= 90 || (h.disk ?? 0) >= 90) return 'warn'
  return 'ok'
}
function hostNote(h) {
  if (h.status !== 'online') return h.alert_offline === false ? 'aus' : 'offline'
  const p = []
  if ((h.cpu ?? 0) >= 90) p.push('CPU')
  if ((h.mem ?? 0) >= 90) p.push('RAM')
  if ((h.disk ?? 0) >= 90) p.push('Disk')
  return p.length ? p.join('·') : 'online'
}
function devState(d) {
  if (d.paused) return 'idle'
  if (d.status !== 'online') return 'crit'
  if (d.watched_down) return 'warn'
  return 'ok'
}
function devNote(d) {
  if (d.paused) return 'pausiert'
  if (d.status !== 'online') return 'offline'
  if (d.watched_down) return `${d.watched_down} Port${d.watched_down > 1 ? 's' : ''} down`
  return 'erreichbar'
}
const STATE_ORDER = { crit: 0, warn: 1, ok: 2, idle: 3 }
const tiles = computed(() => {
  const list = [
    ...hosts.value.map(h => ({ key: 'h' + h.id, name: h.name, state: hostState(h), note: hostNote(h),
      kind: (h.kind || 'server') === 'client' ? 'Client' : 'Server' })),
    ...devices.value.map(d => ({ key: 'd' + d.id, name: d.name, state: devState(d), note: devNote(d),
      kind: d.kind_label || 'Gerät' })),
  ]
  return list.sort((a, b) => (STATE_ORDER[a.state] - STATE_ORDER[b.state]) || a.name.localeCompare(b.name))
})

// Hosts mit Last, separat hervorgehoben
const attention = computed(() => hosts.value
  .filter(h => h.status === 'online' && ((h.cpu ?? 0) >= 85 || (h.mem ?? 0) >= 85 || (h.disk ?? 0) >= 85))
  .sort((a, b) => Math.max(b.cpu ?? 0, b.mem ?? 0, b.disk ?? 0) - Math.max(a.cpu ?? 0, a.mem ?? 0, a.disk ?? 0))
  .slice(0, 6))
const barCls = v => v >= 90 ? 'crit' : v >= 80 ? 'warn' : 'ok'
</script>

<template>
  <div class="mon">
    <!-- Kopf -->
    <header class="mon-head">
      <div class="brand">
        <div class="logo">{{ (branding.short_name || 'IT').slice(0, 2) }}</div>
        <div>
          <div class="bname">{{ branding.name }}</div>
          <div class="bsub">Betriebsüberwachung</div>
        </div>
      </div>
      <div class="clock">
        <div class="time">{{ clockStr }}</div>
        <div class="date">{{ dateStr }}</div>
      </div>
      <div class="live">
        <span class="dot" :class="store.wsConnected ? 'ok' : 'warn'"></span>
        <span>{{ store.wsConnected ? 'Live' : 'getrennt' }}</span>
        <span v-if="updated" class="upd">· {{ ago(updated) }} aktualisiert</span>
      </div>
    </header>

    <!-- KPI-Leiste -->
    <div class="kpis">
      <div v-for="k in kpis" :key="k.label" class="kpi" :class="k.state">
        <div class="k-val">{{ k.value }}</div>
        <div class="k-lbl">{{ k.label }}</div>
        <div class="k-foot">{{ k.foot }}</div>
      </div>
    </div>

    <!-- Hauptbereich -->
    <div class="body">
      <!-- Alarme -->
      <section class="panel alerts" :class="{ hot: critCount }">
        <div class="p-head">
          <h2>Alarme</h2>
          <span class="count" :class="critCount ? 'crit' : alerts.length ? 'warn' : 'ok'">{{ alerts.length }}</span>
        </div>
        <div v-if="!alerts.length" class="all-clear">
          <div class="big-ok">✓</div><div>Keine offenen Alarme</div>
        </div>
        <div v-else ref="alertsEl" class="a-list">
          <div v-for="a in sortedAlerts" :key="a.id" class="a-row" :class="[sevCls(a.severity), { ackd: a.acknowledged }]">
            <span class="bar"></span>
            <div class="a-main">
              <div class="a-msg">{{ a.message }}</div>
              <div class="a-meta">{{ a.target?.name || '' }}<span v-if="a.target?.name"> · </span>{{ ago(a.started) }}<span v-if="a.acknowledged"> · bestätigt</span></div>
            </div>
          </div>
        </div>
      </section>

      <!-- Status-Wand + Last -->
      <div class="rightcol">
        <section class="panel grow">
          <div class="p-head">
            <h2>Systeme &amp; Geräte</h2>
            <span class="legend">
              <span><i class="sw ok"></i>OK</span>
              <span><i class="sw warn"></i>Last</span>
              <span><i class="sw crit"></i>Störung</span>
              <span><i class="sw idle"></i>Aus</span>
            </span>
          </div>
          <div v-if="loading && !tiles.length" class="all-clear"><span class="spin" style="width:28px;height:28px"></span></div>
          <div v-else ref="wallEl" class="wall">
            <div v-for="t in tiles" :key="t.key" class="cell" :class="t.state">
              <span class="dot" :class="t.state === 'idle' ? '' : t.state"></span>
              <div class="c-main">
                <div class="c-name">{{ t.name }}</div>
                <div class="c-note">{{ t.kind }} · {{ t.note }}</div>
              </div>
            </div>
          </div>
        </section>

        <section v-if="attention.length" class="panel load">
          <div class="p-head"><h2>Höchste Auslastung</h2></div>
          <div class="l-grid">
            <div v-for="h in attention" :key="h.id" class="l-row">
              <div class="l-name">{{ h.name }}</div>
              <div class="l-bars">
                <div v-for="m in [{l:'CPU',v:h.cpu},{l:'RAM',v:h.mem},{l:'HDD',v:h.disk}]" :key="m.l" class="l-metric">
                  <span class="l-lbl">{{ m.l }}</span>
                  <span class="meter"><span :class="barCls(m.v ?? 0)" :style="{ width: Math.min(100, Math.round(m.v ?? 0)) + '%' }"></span></span>
                  <span class="l-pct">{{ m.v != null ? Math.round(m.v) + '%' : '–' }}</span>
                </div>
              </div>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mon {
  position: fixed; inset: 0; background: var(--bg); color: var(--text);
  display: flex; flex-direction: column; gap: 14px; padding: 18px 22px; overflow: hidden;
  font-feature-settings: 'tnum' 1;
}
/* Kopf */
.mon-head { display: flex; align-items: center; gap: 24px; }
.brand { display: flex; align-items: center; gap: 14px; min-width: 0; }
.logo { width: 52px; height: 52px; border-radius: 14px; background: var(--accent, #3b82f6); color: #fff;
  display: grid; place-items: center; font-weight: 800; font-size: 22px; letter-spacing: -.02em; flex: none; }
.bname { font-size: 24px; font-weight: 700; letter-spacing: -.01em; }
.bsub { font-size: 14px; color: var(--muted); letter-spacing: .14em; text-transform: uppercase; }
.clock { margin-left: auto; text-align: right; line-height: 1; }
.time { font-size: 46px; font-weight: 700; letter-spacing: .01em; }
.date { font-size: 15px; color: var(--text-dim); margin-top: 6px; }
.live { display: flex; align-items: center; gap: 8px; font-size: 15px; color: var(--text-dim); padding-left: 22px; }
.live .upd { color: var(--muted); font-size: 13px; }

/* KPI */
.kpis { display: grid; grid-auto-flow: column; grid-auto-columns: 1fr; gap: 14px; }
.kpi { border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 14px 18px; background: var(--surface);
  position: relative; overflow: hidden; }
.kpi::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 5px; background: var(--muted); }
.kpi.ok::before { background: var(--ok); } .kpi.warn::before { background: var(--warn); } .kpi.crit::before { background: var(--crit); }
.k-val { font-size: 40px; font-weight: 800; letter-spacing: -.02em; line-height: 1; }
.kpi.crit .k-val { color: var(--crit); } .kpi.warn .k-val { color: var(--warn); }
.k-lbl { font-size: 15px; font-weight: 600; margin-top: 8px; }
.k-foot { font-size: 13px; color: var(--muted); margin-top: 3px; }

/* Hauptbereich */
.body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(360px, 34%) 1fr; gap: 14px; }
.rightcol { display: flex; flex-direction: column; gap: 14px; min-height: 0; }
.panel { border: 1px solid var(--border); border-radius: var(--radius); background: var(--surface);
  padding: 16px 18px; display: flex; flex-direction: column; min-height: 0; }
.panel.grow { flex: 1; }
.p-head { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; flex: none; }
.p-head h2 { margin: 0; font-size: 18px; font-weight: 700; }

/* Alarme */
.alerts.hot { border-color: color-mix(in srgb, var(--crit) 55%, transparent); }
.count { margin-left: auto; min-width: 34px; height: 30px; padding: 0 10px; border-radius: 8px; display: grid; place-items: center;
  font-weight: 800; font-size: 17px; background: var(--surface-2); }
.count.crit { background: var(--crit); color: #fff; } .count.warn { background: var(--warn); color: #1b1300; } .count.ok { background: var(--surface-2); color: var(--muted); }
.a-list { overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.a-row { display: flex; gap: 10px; background: var(--surface-2); border-radius: 10px; padding: 11px 12px; }
.a-row.ackd { opacity: .5; }
.a-row .bar { width: 4px; border-radius: 4px; background: var(--muted); flex: none; }
.a-row.crit .bar { background: var(--crit); } .a-row.warn .bar { background: var(--warn); } .a-row.info .bar { background: var(--info); }
.a-msg { font-size: 16px; font-weight: 600; line-height: 1.25; }
.a-meta { font-size: 13px; color: var(--muted); margin-top: 3px; }
.a-row.crit .a-msg { color: var(--crit); }

/* Status-Wand */
.legend { margin-left: auto; display: flex; gap: 14px; font-size: 13px; color: var(--muted); }
.legend span { display: inline-flex; align-items: center; gap: 5px; }
.sw { width: 11px; height: 11px; border-radius: 3px; display: inline-block; }
.sw.ok { background: var(--ok); } .sw.warn { background: var(--warn); } .sw.crit { background: var(--crit); } .sw.idle { background: var(--muted); }
.wall { overflow-y: auto; display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 9px; align-content: start; }
.cell { display: flex; align-items: center; gap: 9px; padding: 9px 11px; border-radius: 10px; background: var(--surface-2);
  border: 1px solid transparent; min-width: 0; }
.cell.ok { border-color: color-mix(in srgb, var(--ok) 30%, transparent); }
.cell.warn { border-color: color-mix(in srgb, var(--warn) 45%, transparent); background: color-mix(in srgb, var(--warn) 12%, var(--surface-2)); }
.cell.crit { border-color: color-mix(in srgb, var(--crit) 55%, transparent); background: color-mix(in srgb, var(--crit) 15%, var(--surface-2)); }
.cell.idle { opacity: .55; }
.c-main { min-width: 0; }
.c-name { font-size: 15px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.c-note { font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cell.crit .c-note { color: var(--crit); } .cell.warn .c-note { color: var(--warn); }

/* Last */
.load { flex: none; max-height: 38%; }
.l-grid { overflow-y: auto; display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 8px 24px; }
.l-row { display: flex; align-items: center; gap: 12px; }
.l-name { width: 150px; flex: none; font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.l-bars { flex: 1; display: flex; gap: 14px; }
.l-metric { flex: 1; display: flex; align-items: center; gap: 6px; }
.l-lbl { font-size: 11px; color: var(--muted); width: 26px; flex: none; }
.l-pct { font-size: 12px; color: var(--text-dim); width: 38px; text-align: right; flex: none; }
.l-metric .meter { flex: 1; height: 7px; border-radius: 4px; background: var(--surface-2); overflow: hidden; }
.l-metric .meter > span { display: block; height: 100%; }
.l-metric .meter > span.ok { background: var(--ok); } .l-metric .meter > span.warn { background: var(--warn); } .l-metric .meter > span.crit { background: var(--crit); }

/* gemeinsame */
.dot { width: 11px; height: 11px; border-radius: 50%; background: var(--muted); flex: none; }
.dot.ok { background: var(--ok); } .dot.warn { background: var(--warn); } .dot.crit { background: var(--crit); }
.all-clear { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--muted); font-size: 16px; }
.big-ok { font-size: 48px; color: var(--ok); }
.alerts.hot .count.crit { animation: pulse 1.6s ease-in-out infinite; }
@keyframes pulse { 50% { opacity: .55; } }

@media (max-width: 1100px) {
  .body { grid-template-columns: 1fr; }
  .kpis { grid-auto-flow: row; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); grid-auto-columns: unset; }
}
</style>
