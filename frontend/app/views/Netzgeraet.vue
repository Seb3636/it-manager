<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { get } from '../../v2/api'
import { ago, duration, ms, rate, speed } from '../../src/utils'
import { data, devLevel } from '../data'
import { layout } from '../layout'
import Ico from '../components/Ico.vue'
import Sev from '../components/Sev.vue'

const id = Number(useRoute().params.id)
const router = useRouter()
const full = ref(null)
const failed = ref(false)
onMounted(async () => { try { full.value = await get(`/network/devices/${id}`, { silent: true }) } catch { failed.value = true } })
// Live-Stand aus dem gemeinsamen Datenbestand, Ports aus dem Einzelabruf
const dev = computed(() => { const l = data.devices.find(d => d.id === id); return l || full.value ? { ...full.value, ...l } : null })
const alarms = computed(() => data.alerts.filter(a => a.target?.link === `/network/${id}`))
const ports = computed(() => ((full.value?.snapshot?.ports) || []).filter(p => p.physical))
const state = computed(() => {
  const d = dev.value
  if (d.paused) return 'Pausiert'
  if (d.status === 'offline') return `Nicht erreichbar, zuletzt gesehen ${ago(d.last_seen)}`
  return d.status === 'online' ? `Online${d.uptime ? ` seit ${duration(d.uptime)}` : ''}` : 'Zustand unbekannt'
})
const facts = computed(() => {
  const d = dev.value
  return [
    ['Adresse', d.address], ['Modell', d.model], ['Antwortzeit', d.rtt != null ? ms(d.rtt) : null],
    ['Paketverlust', d.loss ? `${Math.round(d.loss)} %` : null],
    ['Datenverkehr', d.in_rate != null ? `${rate(d.in_rate)} rein, ${rate(d.out_rate)} raus` : null],
    ['USV-Ladung', d.ups?.charge != null ? `${d.ups.charge} %${d.ups.on_battery ? ', läuft auf Batterie' : ''}` : null],
    ['Restlaufzeit', d.ups?.runtime_min != null ? `${Math.round(d.ups.runtime_min)} min` : null],
    ['Gäste', d.proxmox?.guests_total ? `${d.proxmox.guests_running} von ${d.proxmox.guests_total} laufen` : null],
  ].filter(f => f[1])
})
function back() { window.history.state?.back ? router.back() : router.replace('/hosts?t=network') }
</script>

<template>
  <main class="page">
    <header v-if="!layout.split" class="top"><button class="icon" aria-label="Zurück" @click="back"><Ico name="back" /></button></header>
    <p v-if="!dev && failed" class="empty">Dieses Gerät ist nicht erreichbar oder wurde gelöscht.</p>
    <div v-else-if="!dev" class="wait"><span class="spin"></span></div>
    <template v-else>
      <div class="title"><h1>{{ dev.name }}</h1><p class="state"><Sev :level="devLevel(dev)" /><span>{{ state }}</span></p><p class="sub">{{ dev.kind_label }}</p></div>
      <section v-if="alarms.length" class="rows">
        <div v-for="a in alarms" :key="a.id" class="row"><Sev :level="a.severity === 'critical' ? 'crit' : 'warn'" /><span class="mid"><strong>{{ a.message }}</strong><span class="sub">{{ ago(a.started) }}{{ a.acknowledged ? ', bestätigt' : '' }}</span></span></div>
      </section>
      <dl class="rows"><div v-for="[k, v] in facts" :key="k" class="fact"><dt>{{ k }}</dt><dd class="num">{{ v }}</dd></div></dl>
      <section v-if="ports.length" class="section">
        <h2>{{ dev.ports_up }} von {{ ports.length }} Ports aktiv</h2>
        <ul class="ports"><li v-for="p in ports" :key="p.index" :class="p.oper === 'up' ? 'up' : 'down'"><strong>{{ p.name }}</strong><span>{{ p.oper === 'up' ? speed(p.speed) : 'frei' }}</span></li></ul>
      </section>
      <a class="btn big" :href="`/network/${id}`" target="_blank" rel="noopener">In voller Oberfläche öffnen</a>
    </template>
  </main>
</template>

<style scoped>
.top { margin: 0 0 -10px -12px; }
.title { display: flex; flex-direction: column; gap: 6px; }
.state { display: flex; align-items: center; gap: 6px; color: var(--dim); }
dl { margin: 0; }
.fact { display: flex; justify-content: space-between; gap: 18px; padding: 13px 0; }
dt { color: var(--dim); flex: none; } dd { margin: 0; text-align: right; overflow-wrap: anywhere; min-width: 0; }
.ports { display: grid; grid-template-columns: repeat(auto-fill, minmax(76px, 1fr)); gap: 6px; }
.ports li { padding: 8px 10px; border-radius: 8px; font-size: 13px; display: flex; flex-direction: column; min-width: 0; }
.ports strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ports .up { background: var(--s2); } .ports .up span { color: var(--ok); }
.ports .down { border: 1px solid var(--line); color: var(--dim); }
</style>
