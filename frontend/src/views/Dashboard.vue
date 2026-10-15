<script setup>
import RefreshButton from '../components/RefreshButton.vue'
import { computed, onMounted, ref } from 'vue'
import { get, post } from '../api'
import { branding } from '../branding'
import Activity from '../components/Activity.vue'
import Bar from '../components/Bar.vue'
import Status from '../components/Status.vue'
import Modal from '../components/Modal.vue'
import { can, showRun, store, toast } from '../store'
import { ago, byIp, DEVICE_ICONS, dt, duration, ms, rate } from '../utils'

const data = ref(null)
const hidden = m => (branding.hidden_modules || []).includes(m)
async function load() {
  data.value = await get('/dashboard')
  data.value.hosts.forEach(h => (store.hosts[h.id] = h))
  data.value.certs.forEach(c => (store.certs[c.id] = c))
  ;(data.value.devices || []).forEach(d => (store.netdevs[d.id] = d))
}
onMounted(load)

// integration devices that belong to a host (its Proxmox/UniFi) are shown at the host, not in the network inventory
const netdevs = computed(() => Object.values(store.netdevs).filter(d => !d.host_id))
const net = computed(() => ({ total: netdevs.value.length, online: netdevs.value.filter(d => d.status === 'online').length,
  up: netdevs.value.reduce((s, d) => s + d.ports_up, 0), ports: netdevs.value.reduce((s, d) => s + d.ports_total, 0),
  watchedDown: netdevs.value.reduce((s, d) => s + d.watched_down, 0),
  snmp: netdevs.value.filter(d => d.method === 'snmp').length, ping: netdevs.value.filter(d => d.method === 'ping').length }))
// problems first, then by IP
const deviceRows = computed(() => [...netdevs.value].sort((a, b) =>
  (a.status === 'offline' ? 0 : a.watched_down ? 1 : 2) - (b.status === 'offline' ? 0 : b.watched_down ? 1 : 2) || byIp()(a, b)))
const hosts = computed(() => Object.values(store.hosts).sort(byIp()))
const certs = computed(() => Object.values(store.certs).sort((a, b) => (a.days_left ?? 9999) - (b.days_left ?? 9999)))
const stats = computed(() => {
  const h = hosts.value
  return {
    online: h.filter(x => x.status === 'online').length, total: h.length,
    containers: h.reduce((s, x) => s + x.containers_total, 0),
    running: h.reduce((s, x) => s + x.containers_running, 0),
    updates: h.reduce((s, x) => s + (x.updates || 0), 0),
    reboot: h.filter(x => x.reboot_required).length,
  }
})
async function ack(a) { await post(`/events/${a.id}/ack`); a.acknowledged = true }

const detail = ref(null)
const detailBusy = ref(false)
async function openDetail(a) {
  detail.value = { ...a, loading: true }
  detailBusy.value = true
  try { detail.value = { ...a, ...(await get(`/events/${a.id}`)) } } catch { detail.value = { ...a, error: true } } finally { detailBusy.value = false }
}
async function copyPrompt() {
  try { await navigator.clipboard.writeText(detail.value.prompt); toast('KI-Prompt kopiert', 'success') }
  catch { toast('Kopieren nicht möglich – bitte manuell markieren', 'error') }
}
async function ackDetail() { await ack(detail.value); detail.value.acknowledged = true }
</script>

<template>
  <div class="page-head"><h1>Dashboard</h1><div class="spacer"></div><RefreshButton :action="load" /></div>
  <div v-if="data">
    <div class="grid g4 mb">
      <router-link to="/hosts" class="card stat" style="color:inherit;text-decoration:none">
        <div class="label">Hosts online</div>
        <div class="value">{{ stats.online }}<span class="muted" style="font-size:16px"> / {{ stats.total }}</span></div>
        <div class="sub" :style="{ color: stats.total - stats.online ? 'var(--crit)' : '' }">{{ stats.total - stats.online }} offline</div>
      </router-link>
      <div class="card stat">
        <div class="label">Container</div>
        <div class="value">{{ stats.running }}<span class="muted" style="font-size:16px"> / {{ stats.containers }}</span></div>
        <div class="sub">laufend</div>
      </div>
      <div class="card stat">
        <div class="label">Ausstehende Updates</div>
        <div class="value" :style="{ color: stats.updates ? 'var(--warn)' : '' }">{{ stats.updates }}</div>
        <div class="sub">{{ stats.reboot }} Host(s) brauchen Neustart</div>
      </div>
      <router-link v-if="net.total && !hidden('network')" to="/network" class="card stat" style="color:inherit;text-decoration:none">
        <div class="label">Netzwerkgeräte online</div>
        <div class="value">{{ net.online }}<span class="muted" style="font-size:16px"> / {{ net.total }}</span></div>
        <div class="sub" :style="{ color: net.watchedDown || net.online < net.total ? 'var(--crit)' : '' }">
          {{ net.total - net.online }} offline<template v-if="net.snmp"> · {{ net.up }}/{{ net.ports }} Ports</template>{{ net.watchedDown ? ` · ${net.watchedDown} überwacht down` : '' }}</div>
      </router-link>
      <router-link v-if="data.stats.backup_jobs && !hidden('backup')" to="/backups" class="card stat" style="color:inherit;text-decoration:none">
        <div class="label">Backups</div>
        <div class="value" :style="{ color: data.stats.backup_failed ? 'var(--crit)' : 'var(--ok)' }">{{ data.stats.backup_ok }}<span class="muted" style="font-size:16px"> / {{ data.stats.backup_jobs }}</span></div>
        <div class="sub" :style="{ color: data.stats.backup_failed ? 'var(--crit)' : '' }">{{ data.stats.backup_failed ? `${data.stats.backup_failed} fehlgeschlagen` : data.stats.backup_last_success ? `letzte Sicherung ${ago(data.stats.backup_last_success)}` : 'noch keine Sicherung' }}</div>
      </router-link>
      <router-link v-if="!hidden('certificates')" to="/certificates" class="card stat" style="color:inherit;text-decoration:none">
        <div class="label">Zertifikate</div>
        <div class="value">{{ certs.length }}</div>
        <div class="sub" :style="{ color: data.stats.certs_expiring ? 'var(--warn)' : '' }">{{ data.stats.certs_expiring }} laufen in &lt; 21 Tagen ab</div>
      </router-link>
    </div>

    <div v-if="data.alerts.length" class="card mb" style="border-color:color-mix(in srgb,var(--crit) 50%,transparent)">
      <h2>Aktive Alarme ({{ data.alerts.length }})</h2>
      <table>
        <tr v-for="a in data.alerts" :key="a.id" class="click" :style="{ opacity: a.acknowledged ? .55 : 1 }" @click="openDetail(a)">
          <td style="width:90px"><span class="badge" :class="a.severity">{{ a.severity }}</span></td>
          <td>{{ a.message }}</td>
          <td class="small nowrap" @click.stop><router-link v-if="a.target?.link" :to="a.target.link">{{ a.target.name }} →</router-link></td>
          <td class="muted small nowrap">{{ ago(a.started) }}</td>
          <td class="right" @click.stop><button class="sm" @click="openDetail(a)">Details</button>
            <button v-if="!a.acknowledged && can('operator')" class="sm" @click="ack(a)">Bestätigen</button></td>
        </tr>
      </table>
    </div>

    <Modal v-if="detail" :title="detail.kind_label || 'Alarm'" size="wide" @close="detail = null">
      <div class="row mb"><span class="badge" :class="detail.severity">{{ detail.severity }}</span>
        <span v-if="detail.system" class="muted">{{ detail.system }}</span>
        <span class="muted small">· seit {{ ago(detail.started) }}</span>
        <router-link v-if="detail.target?.link" :to="detail.target.link" class="btn sm" @click="detail = null">{{ detail.target.name }} öffnen →</router-link>
      </div>
      <p style="margin:0 0 12px;white-space:pre-wrap">{{ detail.message }}</p>
      <div v-if="detailBusy" class="muted small"><span class="spin"></span> lade Details …</div>
      <table v-if="detail.facts?.length" class="mb">
        <tr v-for="f in detail.facts" :key="f.k"><td class="muted nowrap" style="width:160px;vertical-align:top">{{ f.k }}</td>
          <td style="white-space:pre-wrap">{{ f.v }}</td></tr>
      </table>
      <template v-if="detail.prompt">
        <div class="row between" style="margin-bottom:6px"><strong class="small">KI-Prompt zur Fehlerbehebung</strong>
          <button class="sm primary" @click="copyPrompt">📋 Prompt kopieren</button></div>
        <pre class="small" style="max-height:300px;white-space:pre-wrap">{{ detail.prompt }}</pre>
        <p class="hint">In ChatGPT, Claude o. Ä. einfügen. Prüfe vorgeschlagene Befehle vor dem Ausführen – keine sensiblen Daten teilen.</p>
      </template>
      <template #foot>
        <button v-if="detail.id && !detail.acknowledged && can('operator')" @click="ackDetail">Bestätigen</button>
        <button class="primary" @click="detail = null">Schließen</button>
      </template>
    </Modal>

    <div class="card mb">
      <h2>Hosts</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th></th><th>Name</th><th style="width:140px">CPU</th><th style="width:140px">RAM</th><th style="width:140px">Disk</th><th>Netz ↓/↑</th><th>Container</th><th>Updates</th><th>Uptime</th></tr></thead>
          <tbody>
            <tr v-for="h in hosts" :key="h.id" class="click" @click="$router.push(`/hosts/${h.id}`)">
              <td><span class="dot" :class="h.status" :title="h.status"></span></td>
              <td><strong>{{ h.name }}</strong> <Activity :host-id="h.id" /><div v-if="h.subtitle" class="small">{{ h.subtitle }}</div><div class="muted small">{{ h.os || h.address }}</div></td>
              <td><Bar :value="h.cpu" /></td>
              <td><Bar :value="h.mem" /></td>
              <td><Bar :value="h.disk" :warn="80" :crit="90" /></td>
              <td class="small mono nowrap">{{ rate(h.net?.rx) }}<br />{{ rate(h.net?.tx) }}</td>
              <td class="nowrap">{{ h.containers_total ? `${h.containers_running}/${h.containers_total}` : '–' }}</td>
              <td><span v-if="h.updates" class="badge warn">{{ h.updates }}</span><span v-else class="muted">–</span>
                <span v-if="h.reboot_required" class="badge crit" title="Neustart erforderlich">↻</span></td>
              <td class="small nowrap">{{ duration(h.uptime) }}</td>
            </tr>
            <tr v-if="!hosts.length"><td colspan="9" class="empty">Noch keine Hosts. <router-link to="/hosts">Host hinzufügen →</router-link></td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="net.total && !hidden('network')" class="card mb">
      <div class="row between mb"><h2 style="margin:0">Netzwerkgeräte</h2><router-link to="/network" class="small">alle →</router-link></div>
      <div class="table-wrap"><table>
        <thead><tr><th></th><th>Name</th><th>Typ</th><th>Zustand</th><th>Traffic ↓/↑ bzw. Ping</th><th>Uptime</th></tr></thead>
        <tr v-for="d in deviceRows" :key="d.id" class="click" @click="$router.push(`/network/${d.id}`)">
          <td><span class="dot" :class="d.status"></span></td>
          <td><strong>{{ d.name }}</strong><div class="muted small mono">{{ d.address }}</div></td>
          <td class="small nowrap">{{ DEVICE_ICONS[d.kind] }} {{ d.kind_label }}</td>
          <td class="small">
            <span v-if="d.status === 'offline'" class="badge crit">nicht erreichbar</span>
            <template v-else-if="d.proxmox">
              <span v-if="d.proxmox.api_error" class="badge crit" :title="d.proxmox.api_error">API-Fehler</span>
              <template v-else>{{ d.proxmox.nodes_online }}/{{ d.proxmox.nodes_total }} Nodes · {{ d.proxmox.guests_running }}/{{ d.proxmox.guests_total }} Gäste
                <span v-if="d.proxmox.cpu != null" class="muted"> · CPU {{ d.proxmox.cpu }}% · RAM {{ d.proxmox.mem }}%</span></template>
              <span v-if="d.proxmox.watched_down.length" class="badge crit">{{ d.proxmox.watched_down.length }} überwacht gestoppt</span>
              <span v-if="d.proxmox.backups_failed" class="badge crit">{{ d.proxmox.backups_failed }} Backup-Fehler</span>
              <span v-if="d.proxmox.updates" class="badge warn">{{ d.proxmox.updates }} Updates</span>
            </template>
            <template v-else-if="d.unifi">
              <span v-if="d.unifi.api_error" class="badge crit" :title="d.unifi.api_error">API-Fehler</span>
              <template v-else>Site {{ d.unifi.site }} · {{ d.unifi.devices_online }}/{{ d.unifi.devices_total }} Geräte · {{ d.unifi.clients }} Clients</template>
              <span v-if="d.unifi.devices_offline.length" class="badge crit">{{ d.unifi.devices_offline.length }} offline</span>
              <span v-if="d.unifi.firmware_updates.length" class="badge warn">{{ d.unifi.firmware_updates.length }} Firmware</span>
            </template>
            <template v-else-if="d.sophos">
              <span v-if="d.sophos.cpu != null">CPU {{ d.sophos.cpu }}% · RAM {{ d.sophos.mem }}%</span>
              <span v-else>{{ d.sophos.links_up }}/{{ d.sophos.links_total }} Links</span>
              <span v-if="d.sophos.services_down.length" class="badge crit">{{ d.sophos.services_down.length }} Dienst(e) aus</span>
              <span v-if="d.sophos.watched_down.length" class="badge crit">{{ d.sophos.watched_down.join(', ') }} ohne Link</span>
              <span v-if="d.sophos.license_min_days != null && d.sophos.license_min_days < 30" class="badge warn">Lizenz: {{ d.sophos.license_min_days }} T</span>
              <span v-if="d.sophos.api_error" class="badge warn" :title="d.sophos.api_error">API-Fehler</span>
            </template>
            <template v-else-if="d.method === 'snmp'">{{ d.ports_up }}/{{ d.ports_total }} Ports
              <span v-if="d.watched_down" class="badge crit">{{ d.watched_down }} überwacht down</span>
              <span v-if="d.ports_errors" class="badge warn">{{ d.ports_errors }} mit Fehlern</span></template>
            <template v-else><span class="badge ok">erreichbar</span> <span v-if="d.loss" class="badge warn">{{ d.loss }}% Verlust</span></template>
          </td>
          <td class="small mono nowrap"><template v-if="d.method === 'snmp'">{{ rate(d.in_rate) }} / {{ rate(d.out_rate) }}</template><template v-else>{{ ms(d.rtt) }}</template></td>
          <td class="small">{{ d.uptime ? duration(d.uptime) : '–' }}</td>
        </tr>
      </table></div>
    </div>

    <div class="grid g2">
      <div v-if="!hidden('certificates')" class="card">
        <h2>Zertifikate</h2>
        <table>
          <tr v-for="c in certs.slice(0, 8)" :key="c.id" class="click" @click="$router.push(`/certificates/${c.id}`)">
            <td><strong>{{ c.name }}</strong><div class="muted small">{{ c.domains.join(', ') }}</div></td>
            <td><Status :value="c.status" /></td>
            <td class="right nowrap" :style="{ color: c.days_left < 14 ? 'var(--crit)' : c.days_left < 30 ? 'var(--warn)' : '' }">
              {{ c.days_left != null ? `${c.days_left} Tage` : '–' }}</td>
          </tr>
          <tr v-if="!certs.length"><td class="empty">Keine Zertifikate</td></tr>
        </table>
      </div>
      <div v-if="!hidden('automation')" class="card">
        <h2>Letzte Ausführungen</h2>
        <table>
          <tr v-for="r in data.runs" :key="r.id" class="click" @click="showRun(r.id)">
            <td>{{ r.title }}<div class="muted small">{{ r.triggered_by }}</div></td>
            <td><Status :value="r.status" /></td>
            <td class="right muted small nowrap">{{ dt(r.started) }}</td>
          </tr>
          <tr v-if="!data.runs.length"><td class="empty">Noch keine Ausführungen</td></tr>
        </table>
      </div>
    </div>
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>
