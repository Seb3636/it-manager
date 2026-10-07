<script setup>
// UPS (USV) read-only via SNMP: power state, battery, load, runtime, input/output, self-test
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, post } from '../api'
import { can, on } from '../store'
import { ago, duration } from '../utils'
import Bar from './Bar.vue'
import MetricChart from './MetricChart.vue'
import RefreshButton from './RefreshButton.vue'
import Tag from './Tag.vue'

const props = defineProps({ dev: Object })
const emit = defineEmits(['changed', 'edit', 'remove'])
const u = computed(() => props.dev.snapshot?.ups || null)
const hours = ref(24)
const history = ref([])
const events = ref([])
async function loadExtras() {
  history.value = await get(`/network/devices/${props.dev.id}/metrics?hours=${hours.value}`)
  events.value = (await get('/events?open_only=true')).filter(e => e.target?.link === `/network/${props.dev.id}`)
}
onMounted(loadExtras)
watch(hours, loadExtras)
const off = on('alert', loadExtras)
onBeforeUnmount(off)
async function refresh() { await post(`/network/devices/${props.dev.id}/poll`); emit('changed'); await loadExtras() }

const fmt = (v, unit, d = 0) => v == null ? '–' : `${Number(v).toLocaleString('de-DE', { maximumFractionDigits: d })} ${unit}`
const runtime = m => m == null ? '–' : m >= 60 ? `${Math.floor(m / 60)} h ${Math.round(m % 60)} min` : `${Math.round(m)} min`
const stateClass = computed(() => !u.value ? '' : u.value.on_battery ? 'crit' : (u.value.problems || []).length ? 'warn' : 'ok')
const chargeHist = computed(() => history.value.filter(m => m.ups_charge != null || m.ups_load != null))
const runtimeHist = computed(() => history.value.filter(m => m.ups_runtime != null))
const voltHist = computed(() => history.value.filter(m => m.ups_input_v != null))
</script>

<template>
  <div class="card hero mb">
    <div class="hero-main">
      <div class="hero-icon" :class="dev.status === 'online' ? stateClass : 'offline'">ϟ</div>
      <div style="min-width:0">
        <h1 style="margin:0">{{ dev.name }}</h1>
        <div class="muted small">{{ u?.manufacturer || '' }} {{ u?.model || 'USV' }} · <span class="mono">{{ dev.address }}</span>
          {{ dev.probe_host_id ? '· über Sonde' : '' }} · {{ u?.mib || 'SNMP' }} · nur lesend</div>
        <div class="row mt"><Tag v-for="t in dev.tags" :key="t" :name="t" />
          <span v-if="u" class="badge" :class="u.on_battery ? 'crit' : 'ok'">{{ u.output_state }}</span>
          <span v-if="dev.status === 'offline'" class="badge crit">nicht erreichbar</span>
          <span class="muted small">aktualisiert {{ ago(dev.last_seen) }}</span></div>
      </div>
    </div>
    <div class="row">
      <RefreshButton v-if="can('operator')" :action="refresh" label="Aktualisieren" />
      <button v-if="can('admin')" class="primary" @click="emit('edit')">✎ Bearbeiten</button>
    </div>
  </div>

  <div v-if="dev.status === 'offline'" class="card mb" style="border-color:var(--crit)"><strong style="color:var(--crit)">Nicht erreichbar:</strong> {{ dev.last_error }}</div>
  <div v-if="(u?.problems || []).length" class="card mb" :style="{ borderColor: u.on_battery ? 'var(--crit)' : 'var(--warn)' }">
    <strong>{{ u.on_battery ? '⚠ Stromausfall – die USV versorgt aus der Batterie' : 'Hinweise' }}</strong>
    <ul style="margin:6px 0 0;padding-left:20px"><li v-for="p in u.problems" :key="p">{{ p }}</li></ul>
  </div>
  <div v-if="events.length" class="card mb">
    <h2>Offene Alarme ({{ events.length }})</h2>
    <div v-for="e in events" :key="e.id" class="row" style="padding:3px 0"><span class="badge" :class="e.severity">{{ e.severity }}</span> {{ e.message }} <span class="muted small">{{ ago(e.started) }}</span></div>
  </div>

  <template v-if="u">
    <div class="grid kpis mb">
      <div class="card stat"><div class="label">Batterieladung</div><div class="value">{{ fmt(u.charge, '%') }}</div>
        <Bar v-if="u.charge != null" :value="u.charge" :warn="101" :crit="101" /><div class="sub">Batterie {{ u.battery_state }}</div></div>
      <div class="card stat"><div class="label">Restlaufzeit</div><div class="value">{{ runtime(u.runtime_min) }}</div>
        <div class="sub">{{ u.on_battery ? `auf Batterie seit ${runtime(u.on_battery_min)}` : 'bei aktueller Last' }}</div></div>
      <div class="card stat"><div class="label">Last</div><div class="value">{{ fmt(u.load, '%') }}</div>
        <Bar v-if="u.load != null" :value="u.load" /><div class="sub">{{ u.output_w != null ? fmt(u.output_w, 'W') : '' }}{{ u.rated_w ? ` von ${fmt(u.rated_w, 'W')}` : '' }}</div></div>
      <div class="card stat"><div class="label">Netz (Eingang)</div><div class="value" style="font-size:20px">{{ fmt(u.input_v, 'V') }}</div>
        <div class="sub">{{ fmt(u.input_freq, 'Hz', 1) }}{{ u.fail_cause ? ` · letzter Umschaltgrund: ${u.fail_cause}` : '' }}</div></div>
    </div>

    <div class="grid g2 mb">
      <div class="card">
        <h2>Batterie & Ausgang</h2>
        <table class="small">
          <tr><td class="muted">Batteriezustand</td><td><span class="badge" :class="u.battery_low ? 'crit' : 'ok'">{{ u.battery_state }}</span>
            <span v-if="u.battery_replace" class="badge crit">Austausch nötig</span><span v-else-if="u.battery_replace === false" class="badge ok">kein Austausch nötig</span></td></tr>
          <tr><td class="muted">Batteriespannung</td><td>{{ fmt(u.battery_v, 'V', 1) }}</td></tr>
          <tr><td class="muted">Batterietemperatur</td><td>{{ fmt(u.battery_temp, '°C') }}</td></tr>
          <tr v-if="u.battery_replaced"><td class="muted">Batterie getauscht</td><td>{{ u.battery_replaced }}</td></tr>
          <tr><td class="muted">Selbsttest</td><td><span v-if="u.test_result" class="badge" :class="u.test_failed ? 'crit' : u.test_result === 'bestanden' ? 'ok' : ''">{{ u.test_result }}</span>
            <span v-else class="muted">–</span> <span class="muted">{{ u.test_date || '' }}</span></td></tr>
          <tr><td class="muted">Ausgang</td><td>{{ u.output_state }} · {{ fmt(u.output_v, 'V') }} · {{ fmt(u.output_freq, 'Hz', 1) }}{{ u.output_a != null ? ` · ${fmt(u.output_a, 'A', 1)}` : '' }}</td></tr>
          <tr v-if="u.alarms != null"><td class="muted">Aktive Alarme</td><td>{{ u.alarms }}</td></tr>
          <tr v-if="u.input_events != null"><td class="muted">Netzereignisse (gezählt)</td><td>{{ u.input_events }}</td></tr>
        </table>
      </div>
      <div class="card">
        <h2>Gerät</h2>
        <table class="small">
          <tr><td class="muted">Hersteller / Modell</td><td>{{ u.manufacturer || '–' }} {{ u.model }}</td></tr>
          <tr v-if="u.name"><td class="muted">Name</td><td>{{ u.name }}</td></tr>
          <tr><td class="muted">Firmware</td><td>{{ u.firmware || '–' }}{{ u.agent ? ` · Karte ${u.agent}` : '' }}</td></tr>
          <tr v-if="u.serial"><td class="muted">Seriennummer</td><td class="mono">{{ u.serial }}</td></tr>
          <tr v-if="u.manufactured"><td class="muted">Hergestellt</td><td>{{ u.manufactured }}</td></tr>
          <tr v-if="u.rated_va"><td class="muted">Nennleistung</td><td>{{ fmt(u.rated_va, 'VA') }}{{ u.rated_w ? ` / ${fmt(u.rated_w, 'W')}` : '' }}</td></tr>
          <tr><td class="muted">Netzwerkkarte</td><td>{{ u.sys_descr || '–' }}</td></tr>
          <tr><td class="muted">Laufzeit Karte</td><td>{{ duration(u.uptime) }}</td></tr>
          <tr v-if="u.location"><td class="muted">Standort</td><td>{{ u.location }}</td></tr>
          <tr><td class="muted">MIB</td><td>{{ u.mib }}</td></tr>
        </table>
      </div>
    </div>
  </template>
  <div v-else-if="dev.status !== 'offline'" class="card mb empty">Noch keine Daten – erste Abfrage läuft.</div>

  <div class="card mb">
    <div class="row between mb"><h2 style="margin:0">Verlauf</h2>
      <select v-model.number="hours" style="width:auto"><option :value="6">6 h</option><option :value="24">24 h</option><option :value="168">7 Tage</option><option :value="336">14 Tage</option></select></div>
    <div class="grid g2">
      <div><h3>Ladung / Last</h3><MetricChart v-if="chargeHist.length" :data="chargeHist" :max="100" :format="v => v == null ? '–' : Math.round(v) + ' %'"
        :series="[{ key: 'ups_charge', label: 'Ladung', color: '#22c55e' }, { key: 'ups_load', label: 'Last', color: '#f59e0b' }]" /><p v-else class="empty small">Noch keine Messwerte</p></div>
      <div><h3>Restlaufzeit</h3><MetricChart v-if="runtimeHist.length" :data="runtimeHist" :format="v => v == null ? '–' : Math.round(v) + ' min'"
        :series="[{ key: 'ups_runtime', label: 'Restlaufzeit', color: '#3b82f6' }]" /><p v-else class="empty small">Noch keine Messwerte</p></div>
      <div><h3>Netzspannung</h3><MetricChart v-if="voltHist.length" :data="voltHist" :format="v => v == null ? '–' : Math.round(v) + ' V'"
        :series="[{ key: 'ups_input_v', label: 'Eingang', color: '#a855f7' }]" /><p v-else class="empty small">Noch keine Messwerte</p></div>
    </div>
  </div>
  <div v-if="can('admin')" class="row"><button class="danger" @click="emit('remove')">Gerät löschen</button></div>
</template>

<style scoped>
.hero { display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(120deg, color-mix(in srgb, var(--accent) 14%, var(--bg2)), var(--bg2) 60%); }
.hero-main { display: flex; gap: 16px; align-items: center; min-width: 0; }
.hero-icon { width: 56px; height: 56px; border-radius: 14px; display: grid; place-items: center; font-size: 30px; color: #fff; background: var(--muted); flex-shrink: 0; }
.hero-icon.ok { background: var(--ok); }
.hero-icon.warn { background: var(--warn); }
.hero-icon.crit, .hero-icon.offline { background: var(--crit); }
.kpis { grid-template-columns: repeat(4, minmax(160px, 1fr)); }
@media (max-width: 1000px) { .kpis { grid-template-columns: 1fr 1fr; } }
</style>
