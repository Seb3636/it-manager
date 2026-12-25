<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { get, post, put } from '../api'
import { can, toast } from '../store'
import { DEVICE_ICONS } from '../utils'
import Modal from './Modal.vue'
import PveClusterFields from './PveClusterFields.vue'
import TagInput from './TagInput.vue'
import CustomerSelect from './CustomerSelect.vue'

// preset: open the form for a new device with a vendor type preselected (sophos | proxmox | unifi)
const props = defineProps({ device: Object, preset: String, presetHost: Object, prefill: Object }) // presetHost: integration runs on this host; prefill: values for a new device
const emit = defineEmits(['close', 'saved'])
const d = props.device
const kinds = ref({})
const creds = ref([])
const vendors = ref([])
const unifiCtrls = ref([]) // controllers with their devices – for method "über UniFi-Controller"
const unifiChoices = computed(() => (unifiCtrls.value.find(c => c.id === form.value.unifi_ctrl_id)?.devices || [])
  .filter(x => !x.linked || x.linked.id === d?.id))
function pickUnifi(mac) {
  const x = unifiChoices.value.find(v => v.mac === mac)
  if (!x) return
  if (!form.value.name) form.value.name = x.name
  if (!form.value.address && x.ip) form.value.address = x.ip
}
const PROFILE_LABEL = { fast: 'schnell', gentle: 'schonend', minimal: 'minimal' }
const sophosTargets = ref([])
const testResult = ref(null)
const busy = ref('')
const has = k => d?.secret_keys?.includes(k)
const SNMP_KINDS = ['switch', 'router', 'firewall']

const form = ref({
  name: d?.name ?? '', address: d?.address ?? '', kind: d?.kind ?? 'switch', method: d?.method ?? 'snmp',
  port: d?.port ?? 161, credential_id: d?.credential_id ?? null, version: d?.version ?? '2c', community: '',
  v3_user: d?.v3_user ?? '', v3_auth: d?.v3_auth || 'SHA', v3_priv: d?.v3_priv || 'AES', auth_password: '', priv_password: '',
  tags: d ? [...d.tags] : [], description: d?.description ?? '', interval: d?.interval ?? 60,
  integration: d?.integration || '', sophos_url: d?.integration_config?.url || '', sophos_user: d?.integration_config?.username || '',
  api_password: '', sophos_verify_tls: !!d?.integration_config?.verify_tls, sophos_from_target: null,
  pve_url: d?.integration === 'proxmox' ? d.integration_config?.url : '', pve_token_id: d?.integration_config?.token_id || '',
  pve_cluster: d?.integration === 'proxmox' && !!d.integration_config?.cluster,
  pve_nodes: d?.integration === 'proxmox' ? (d.integration_config?.cluster_nodes || []).map(n => ({ ...n })) : [],
  pve_token_secret: '', pve_verify_tls: d?.integration === 'proxmox' && !!d.integration_config?.verify_tls, pve_from_target: null,
  unifi_url: d?.integration === 'unifi' ? d.integration_config?.url : '', unifi_api_key: '',
  unifi_site: d?.integration_config?.site || '', unifi_verify_tls: d?.integration === 'unifi' && !!d.integration_config?.verify_tls,
  fritz_user: d?.integration === 'fritzbox' ? d.integration_config?.user || '' : '', fritz_password: '',
  fritz_tls: d?.integration === 'fritzbox' && !!d.integration_config?.tls,
  fritz_control: d?.integration === 'fritzbox' && !!d.integration_config?.control,
  snmp_profile: d?.integration_config?.snmp_profile || 'auto',
  vendor: d?.integration_config?.vendor ?? null,
  unifi_ctrl_id: d?.unifi_ctrl_id ?? null, unifi_mac: d?.unifi_mac ?? null,
  offline_delay: d?.offline_delay ?? null,
  probe_host_id: d?.probe_host_id ?? null,
  host_id: d?.host_id ?? props.presetHost?.id ?? null,
  customer_id: d?.customer_id ?? props.presetHost?.customer_id ?? null,
})
if (!d && props.prefill) Object.assign(form.value, props.prefill)
if (!d && props.presetHost) {
  form.value.name = props.presetHost.name
  form.value.address = props.presetHost.address
}
const allHosts = ref([])
const probes = ref([])
if (d?.integration === 'sophos') form.value.sophos_url = d.integration_config?.url || ''
else form.value.sophos_url = ''
const proxmoxTargets = ref([])
const pveSource = ref(d?.integration === 'proxmox' ? 'keep' : 'manual')
const sites = ref([])

// vendor integrations are offered as their own device types
const VENDOR_KIND = { sophos: 'firewall', proxmox: 'hypervisor', unifi: 'controller', fritzbox: 'router' }
const type = computed({
  get: () => form.value.integration === 'ups' ? 'ups_snmp' : form.value.integration || form.value.kind,
  set: v => {
    if (v === 'ups_snmp') { // UPS read-only via SNMP: integration "ups" (the plain kind "ups" stays a ping device)
      form.value.kind = 'ups'; form.value.integration = 'ups'
      if (!d) { form.value.method = 'snmp'; form.value.interval = 60 }
      return
    }
    if (VENDOR_KIND[v]) { form.value.kind = VENDOR_KIND[v]; form.value.integration = v }
    else { form.value.kind = v; form.value.integration = '' }
    if (!d) {
      form.value.method = v === 'sophos' || (SNMP_KINDS.includes(v) && !VENDOR_KIND[v]) ? 'snmp' : 'ping'
      form.value.interval = form.value.method === 'ping' ? 30 : 60
    }
  },
})
if (!d && props.preset) type.value = props.preset
const isSophos = computed(() => form.value.integration === 'sophos')
const isProxmox = computed(() => form.value.integration === 'proxmox')
const isUnifi = computed(() => form.value.integration === 'unifi')
const isFritz = computed(() => form.value.integration === 'fritzbox')
const isVendor = computed(() => isProxmox.value || isUnifi.value || isFritz.value)
const apiSource = ref(d?.integration === 'sophos' ? 'keep' : 'target')

onMounted(async () => {
  kinds.value = (await get('/network/meta')).kinds
  allHosts.value = await get('/hosts', { silent: true }).catch(() => [])
  probes.value = allHosts.value.filter(h => h.agent_connected || h.id === form.value.probe_host_id)
  if (!d && props.presetHost && props.preset === 'unifi' && !form.value.unifi_url) form.value.unifi_url = `https://${props.presetHost.address}:8443`
  if (can('operator')) creds.value = await get('/network/credentials')
  vendors.value = await get('/network/snmp-vendors', { silent: true }).catch(() => [])
  unifiCtrls.value = await get('/network/unifi-devices', { silent: true }).catch(() => [])
  if (!d && creds.value.length) form.value.credential_id = creds.value[0].id
  if (can('admin')) sophosTargets.value = await get('/network/sophos-targets', { silent: true }).catch(() => [])
  if (!d && !sophosTargets.value.length) apiSource.value = 'manual'
  if (can('admin')) proxmoxTargets.value = await get('/network/proxmox-targets', { silent: true }).catch(() => [])
})
watch(pveSource, v => { if (v !== 'target') form.value.pve_from_target = null })
function usePveTarget(id) {
  const t = proxmoxTargets.value.find(x => x.id === id)
  form.value.pve_from_target = t ? id : null
  if (t) { form.value.pve_url = t.url; form.value.pve_token_id = t.token_id; if (!form.value.address) form.value.address = new URL(t.url).hostname }
}
function hostFrom(url) { try { if (!form.value.address) form.value.address = new URL(url).hostname } catch {} }
async function loadSites() {
  busy.value = 'sites'
  try {
    sites.value = await post(`/network/unifi-sites${d ? `?device_id=${d.id}` : ''}`, form.value)
    if (!form.value.unifi_site && sites.value.length) form.value.unifi_site = sites.value[0].id
  } finally { busy.value = '' }
}
watch(apiSource, v => { if (v !== 'target') form.value.sophos_from_target = null })
function useTarget(id) {
  const t = sophosTargets.value.find(x => x.id === id)
  form.value.sophos_from_target = t ? id : null
  if (t) { form.value.sophos_url = t.url; form.value.sophos_user = t.username; if (!form.value.address) form.value.address = new URL(t.url).hostname }
}

async function test() {
  busy.value = 'test'
  testResult.value = null
  try { testResult.value = await post(`/network/test${d ? `?device_id=${d.id}` : ''}`, form.value) }
  finally { busy.value = '' }
}
async function save() {
  if (isSophos.value && apiSource.value === 'target' && !form.value.sophos_from_target) return toast('Bitte ein Verteilziel wählen', 'error')
  if (isProxmox.value && pveSource.value === 'target' && !form.value.pve_from_target) return toast('Bitte ein Verteilziel wählen', 'error')
  busy.value = 'save'
  try {
    const r = d ? await put(`/network/devices/${d.id}`, form.value) : await post('/network/devices', form.value)
    toast('Gespeichert', 'success')
    emit('saved', r)
  } finally { busy.value = '' }
}
</script>

<template>
  <Modal :title="d ? `${d.name} bearbeiten` : 'Netzwerkgerät hinzufügen'" size="wide" @close="emit('close')">
    <form class="form" @submit.prevent="save">
      <div class="form two">
        <label class="field"><span>Name</span><input v-model="form.name" required placeholder="z.B. Core-Switch EG, Firewall" /></label>
        <label class="field"><span>IP-Adresse / DNS-Name</span><input v-model="form.address" required /></label>
        <label class="field"><span>Gerätetyp</span>
          <select v-model="type">
            <option value="sophos">⛨ Sophos XGS / SFOS Firewall</option>
            <option value="proxmox">▦ Proxmox VE (Server / Cluster)</option>
            <option value="unifi">📶 UniFi Site (Network-API)</option>
            <option value="fritzbox">⇆ AVM FRITZ!Box (TR-064)</option>
            <option value="ups_snmp">ϟ USV (SNMP, nur lesend – UPS-MIB / APC)</option>
            <option disabled>──────────</option>
            <option v-for="(l, k) in kinds" :key="k" :value="k">{{ DEVICE_ICONS[k] }} {{ l }}</option>
          </select></label>
        <CustomerSelect v-if="!form.host_id" v-model="form.customer_id" :is-new="!d" />
        <label class="field"><span>Tags</span><TagInput v-model="form.tags" /></label>
      </div>

      <!-- SOPHOS: API block -->
      <fieldset v-if="isSophos" class="block">
        <legend>1 · Sophos XML-API <span class="muted small">– Interfaces, Dienste, VPN, Routing, Konfiguration, Update-Einstellungen</span></legend>
        <div class="row mb">
          <label v-if="d?.integration === 'sophos'" class="check"><input v-model="apiSource" type="radio" value="keep" /> Aktuellen Zugang behalten</label>
          <label v-if="sophosTargets.length" class="check"><input v-model="apiSource" type="radio" value="target" /> Aus Zertifikats-Verteilziel übernehmen</label>
          <label class="check"><input v-model="apiSource" type="radio" value="manual" /> Manuell eingeben</label>
        </div>
        <div v-if="apiSource === 'keep'" class="small muted">{{ form.sophos_url }} · Benutzer {{ form.sophos_user }} · Passwort {{ has('api_password') ? 'gespeichert' : 'fehlt' }}</div>
        <label v-if="apiSource === 'target'" class="field"><span>Verteilziel</span>
          <select :value="form.sophos_from_target || ''" @change="useTarget(+$event.target.value)">
            <option value="">– wählen –</option>
            <option v-for="t in sophosTargets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.url }}, {{ t.username }})</option></select></label>
        <div v-if="apiSource === 'manual'" class="form two">
          <label class="field full"><span>Webadmin-URL (inkl. Port)</span><input v-model="form.sophos_url" class="mono" placeholder="https://192.168.250.254:4444" /></label>
          <label class="field"><span>API-Benutzer</span><input v-model="form.sophos_user" autocomplete="off" /></label>
          <label class="field"><span>Passwort{{ has('api_password') ? ' (leer = unverändert)' : '' }}</span><input v-model="form.api_password" type="password" autocomplete="new-password" /></label>
          <label class="check full"><input v-model="form.sophos_verify_tls" type="checkbox" /> TLS-Zertifikat der Firewall prüfen</label>
        </div>
        <p class="hint">Auf der Sophos: <em>Backup &amp; firmware → API</em> aktivieren und die IP dieses Servers erlauben.</p>
      </fieldset>

      <!-- PROXMOX -->
      <fieldset v-if="isProxmox" class="block">
        <legend>Proxmox-API <span class="muted small">– Nodes, VMs/Container, Storages, Backups, Updates, SMART, VM-Aktionen</span></legend>
        <div class="row mb">
          <label v-if="d?.integration === 'proxmox'" class="check"><input v-model="pveSource" type="radio" value="keep" /> Aktuellen Zugang behalten</label>
          <label v-if="proxmoxTargets.length" class="check"><input v-model="pveSource" type="radio" value="target" /> Aus Zertifikats-Verteilziel übernehmen</label>
          <label class="check"><input v-model="pveSource" type="radio" value="manual" /> Manuell eingeben</label>
        </div>
        <div v-if="pveSource === 'keep'" class="small muted">{{ form.pve_url }} · Token {{ form.pve_token_id }} · Secret {{ has('pve_token_secret') ? 'gespeichert' : 'fehlt' }}</div>
        <label v-if="pveSource === 'target'" class="field"><span>Verteilziel</span>
          <select :value="form.pve_from_target || ''" @change="usePveTarget(+$event.target.value)"><option value="">– wählen –</option>
            <option v-for="t in proxmoxTargets" :key="t.id" :value="t.id">{{ t.name }} ({{ t.url }}, {{ t.token_id }})</option></select></label>
        <div v-if="pveSource === 'manual'" class="form two">
          <label class="field full"><span>URL (ein Node des Clusters genügt)</span><input v-model="form.pve_url" class="mono" placeholder="https://192.168.1.10:8006" @blur="hostFrom(form.pve_url)" /></label>
          <label class="field"><span>Token-ID</span><input v-model="form.pve_token_id" class="mono" placeholder="monitoring@pve!itm" /></label>
          <label class="field"><span>Token-Secret{{ has('pve_token_secret') ? ' (leer = unverändert)' : '' }}</span><input v-model="form.pve_token_secret" type="password" autocomplete="new-password" /></label>
          <label class="check full"><input v-model="form.pve_verify_tls" type="checkbox" /> TLS-Zertifikat prüfen</label>
        </div>
        <PveClusterFields :form="form" :hosts="allHosts" />
        <p class="hint">In Proxmox: <em>Rechenzentrum → Berechtigungen → API-Token</em> anlegen (ohne „Privilege Separation“ oder mit eigener Rolle).
          Lesend genügt die Rolle <strong>PVEAuditor</strong> auf „/“; für VM-Aktionen zusätzlich <strong>VM.PowerMgmt</strong>, für die Update-Liste <strong>Sys.Modify</strong>.</p>
      </fieldset>

      <!-- UNIFI -->
      <fieldset v-if="isUnifi" class="block">
        <legend>UniFi Network-API <span class="muted small">– Geräte, Firmware, Clients, Uplink-Traffic</span></legend>
        <div class="form two">
          <label class="field full"><span>Konsole / Controller</span><input v-model="form.unifi_url" class="mono" placeholder="https://192.168.1.1 (UDM/UCG/Cloud Key) oder https://controller:8443" @blur="hostFrom(form.unifi_url)" /></label>
          <label class="field"><span>API-Key{{ has('unifi_api_key') ? ' (leer = unverändert)' : '' }}</span><input v-model="form.unifi_api_key" type="password" autocomplete="new-password" /></label>
          <label class="field"><span>Site</span>
            <div class="row" style="flex-wrap:nowrap">
              <select v-if="sites.length" v-model="form.unifi_site"><option v-for="x in sites" :key="x.id" :value="x.id">{{ x.name }}</option></select>
              <input v-else v-model="form.unifi_site" placeholder="leer = erste Site" />
              <button type="button" :disabled="busy === 'sites'" @click="loadSites"><span v-if="busy === 'sites'" class="spin"></span>Sites laden</button>
            </div></label>
          <label class="check full"><input v-model="form.unifi_verify_tls" type="checkbox" /> TLS-Zertifikat prüfen</label>
        </div>
        <p class="hint">In UniFi Network: <em>Einstellungen → Control Plane → Integrationen</em> einen API-Key erstellen (Network ≥ 9.0). Mehrere Sites = je ein Gerät anlegen.</p>
      </fieldset>
      <fieldset v-if="isUnifi || isProxmox" class="block">
        <legend>Läuft auf Host <span class="muted small">– optional</span></legend>
        <select v-model="form.host_id">
          <option :value="null">– eigenständiges Netzwerkgerät –</option>
          <option v-for="h in allHosts.filter(x => x.platform !== 'windows')" :key="h.id" :value="h.id">{{ h.name }} ({{ h.address }})</option>
        </select>
        <p class="hint">Mit Host erscheint die {{ isUnifi ? 'Site' : 'Proxmox-Übersicht' }} als Reiter im Host statt als eigenes Netzwerkgerät
          (z.B. selbst gehosteter UniFi-Controller auf einem Linux-Server). Bei Hosts mit Agent-Kanal läuft die API über den Agent.</p>
      </fieldset>

      <!-- FRITZ!Box -->
      <fieldset v-if="isFritz" class="block">
        <legend>FRITZ!Box (TR-064) <span class="muted small">– Internet, Traffic, DSL, WLAN, Geräte im Netz, Portfreigaben, Smart Home, Ereignisse, Updates</span></legend>
        <div class="form two">
          <label class="field"><span>Benutzer</span><input v-model="form.fritz_user" autocomplete="off" placeholder="itm-monitor" /></label>
          <label class="field"><span>Passwort{{ has('fritz_password') ? ' (leer = unverändert)' : '' }}</span><input v-model="form.fritz_password" type="password" autocomplete="new-password" /></label>
          <label class="check full"><input v-model="form.fritz_tls" type="checkbox" /> verschlüsselt (Port 49443 statt 49000)</label>
          <label class="check full"><input v-model="form.fritz_control" type="checkbox" /> Steuerung erlauben – Neustart, Internet neu verbinden,
            WLAN an/aus, WPS, Wake-on-LAN, Smart-Home-Schalter, FRITZ!OS-Update (Neustart/Update nur Admins)</label>
        </div>
        <p class="hint">Auf der FRITZ!Box: <em>Heimnetz → Netzwerk → Netzwerkeinstellungen → „Zugriff für Anwendungen zulassen“</em> und unter
          <em>System → FRITZ!Box-Benutzer</em> einen eigenen Benutzer mit dem Recht „FRITZ!Box Einstellungen“ anlegen. Die IP-Adresse oben ist die der FRITZ!Box.</p>
      </fieldset>

      <!-- Monitoring method (SNMP / ping) -->
      <fieldset class="block">
        <legend>{{ isSophos ? '2 · SNMP (Sophos-MIB)' : isVendor ? 'Erreichbarkeit' : 'Überwachung' }}
          <span v-if="isSophos" class="muted small">– Firmware, CPU/RAM/Disk, Lizenzen, HA, Traffic, Update-Check</span></legend>
        <div class="row mb">
          <label class="check"><input v-model="form.method" type="radio" value="snmp" /> SNMP{{ isSophos ? ' (empfohlen)' : form.integration === 'ups' ? ' – nur lesend: Batterie, Last, Laufzeit, Netz' : ' (Ports, VLANs, Traffic)' }}</label>
          <label v-if="form.integration !== 'ups'" class="check"><input v-model="form.method" type="radio" value="ping" /> {{ isSophos ? 'Kein SNMP – nur Erreichbarkeit per Ping' : 'Ping (erreichbar, Antwortzeit)' }}</label>
          <label v-if="!form.integration && unifiCtrls.length" class="check"><input v-model="form.method" type="radio" value="unifi" /> Über UniFi-Controller</label>
        </div>
        <template v-if="form.method === 'unifi'">
          <div class="form two">
            <label class="field"><span>UniFi-Controller</span>
              <select v-model="form.unifi_ctrl_id" @change="form.unifi_mac = null"><option :value="null">– wählen –</option>
                <option v-for="c in unifiCtrls" :key="c.id" :value="c.id">{{ c.name }} ({{ c.devices.length }} Geräte)</option></select></label>
            <label class="field"><span>UniFi-Gerät</span>
              <select v-model="form.unifi_mac" @change="pickUnifi(form.unifi_mac)"><option :value="null">– wählen –</option>
                <option v-for="x in unifiChoices" :key="x.mac" :value="x.mac">{{ x.name }} · {{ x.model }} · {{ x.ip || x.mac }}{{ x.online ? '' : ' (offline)' }}</option></select></label>
          </div>
          <p class="hint">Status, Ports, Clients, Firmware und Auslastung kommen vom UniFi-Controller – das Gerät selbst wird nicht angesprochen.
            So lassen sich UniFi-Geräte Switch-Ports zuordnen und erscheinen als eigenes Netzwerkgerät.</p>
        </template>
        <template v-if="form.method === 'snmp'">
          <template v-if="form.integration !== 'ups'">
          <label class="field"><span>Hersteller</span>
            <select v-model="form.vendor">
              <option :value="null">Automatisch erkennen{{ device?.snapshot?.vendor && !device.snapshot.vendor.manual ? ` (erkannt: ${device.snapshot.vendor.name})` : '' }}</option>
              <option v-for="v in vendors" :key="v.id" :value="v.id">{{ v.name }} – Abfrage {{ PROFILE_LABEL[v.profile] }}</option>
            </select></label>
          <label class="field"><span>Abfrage</span>
            <select v-model="form.snmp_profile">
              <option value="auto">Automatisch (nach Hersteller, wechselt bei Zeitüberschreitungen auf schonend)</option>
              <option value="fast">Schnell – viele parallele Anfragen</option>
              <option value="gentle">Schonend – für langsame Smart-Switches (z.B. TP-Link) und Sonden</option>
              <option value="minimal">Minimal – empfindliche Geräte (z.B. D-Link): eine Anfrage zur Zeit, höchstens alle 5 Minuten</option>
            </select></label>
          </template>
          <label class="field"><span>SNMP-Zugang</span>
            <select v-model="form.credential_id">
              <option :value="null">Individuell für dieses Gerät</option>
              <option v-for="c in creds" :key="c.id" :value="c.id">{{ c.name }} (v{{ c.version }}{{ c.v3_user ? `, ${c.v3_user}` : '' }})</option>
            </select>
            <span class="hint">Profile verwaltest du unter <router-link to="/integrations/snmp">SNMP-Zugänge</router-link>.</span></label>
          <div v-if="!form.credential_id" class="form two mt">
            <label class="field"><span>SNMP-Version</span><select v-model="form.version"><option value="2c">v2c (Community)</option><option value="3">v3 (Benutzer, verschlüsselt)</option></select></label>
            <label class="field"><span>Port (UDP)</span><input v-model.number="form.port" type="number" /></label>
            <label v-if="form.version === '2c'" class="field full"><span>Community (nur lesend){{ has('community') ? ' – leer = unverändert' : '' }}</span>
              <input v-model="form.community" type="password" autocomplete="off" :placeholder="has('community') ? '••••••' : 'public'" /></label>
            <template v-else>
              <label class="field"><span>Benutzer</span><input v-model="form.v3_user" autocomplete="off" /></label><span></span>
              <label class="field"><span>Auth-Protokoll</span><select v-model="form.v3_auth"><option>none</option><option>MD5</option><option>SHA</option><option>SHA256</option><option>SHA512</option></select></label>
              <label class="field"><span>Auth-Passwort{{ has('auth_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.auth_password" type="password" autocomplete="new-password" /></label>
              <label class="field"><span>Privacy-Protokoll</span><select v-model="form.v3_priv"><option>none</option><option>DES</option><option>AES</option><option>AES256</option></select></label>
              <label class="field"><span>Privacy-Passwort{{ has('priv_password') ? ' (gesetzt)' : '' }}</span><input v-model="form.priv_password" type="password" autocomplete="new-password" /></label>
            </template>
          </div>
          <p v-if="isSophos" class="hint">Auf der Sophos: <em>Administration → SNMP</em> (Agent + v3-Benutzer) und <em>Gerätezugriff → SNMP</em> für die Zone freigeben.</p>
        </template>
      </fieldset>

      <fieldset v-if="form.method !== 'unifi'" class="block">
        <legend>Abfrage von <span class="muted small">– für Geräte in anderen Netzen (Kunde, Homeoffice, Außenstelle)</span></legend>
        <select v-model="form.probe_host_id">
          <option :value="null">IT-Manager-Server (direkt)</option>
          <option v-for="h in probes" :key="h.id" :value="h.id">Sonde: {{ h.name }}{{ h.agent_connected ? '' : ' (nicht verbunden)' }}</option>
        </select>
        <p class="hint">Mit einer Sonde laufen Ping, SNMP und die Hersteller-API über den Agent dieses Hosts – das Gerät muss nur von dort erreichbar sein.
          Zur Auswahl stehen Hosts mit verbundenem Agent-Kanal. TLS-Zertifikate des Geräts werden dabei nicht geprüft.</p>
      </fieldset>

      <div class="form two">
        <label class="field"><span>Abfrageintervall (Sekunden, min. {{ form.method === 'snmp' ? 30 : 15 }})</span><input v-model.number="form.interval" type="number" /></label>
        <label class="field"><span>Offline-Meldung nach (Minuten)</span>
          <input :value="form.offline_delay ?? ''" type="number" min="0" max="1440" :placeholder="`Standard: ${form.method === 'ping' ? '5 (Ping)' : 'sofort'}`"
            @input="form.offline_delay = $event.target.value === '' ? null : +$event.target.value" />
          <span class="hint">Erst wenn das Gerät so lange am Stück nicht erreichbar ist, kommt die Meldung. 0 = sofort (kritische Geräte), leer = Standard.</span></label>
        <label class="field"><span>Beschreibung / Standort</span><input v-model="form.description" /></label>
      </div>
      <div class="row">
        <button v-if="form.method !== 'unifi'" type="button" :disabled="busy === 'test'" @click="test"><span v-if="busy === 'test'" class="spin"></span>Verbindung testen</button>
        <span v-if="testResult" class="badge ok">✓ {{ testResult.name || 'erreichbar' }}</span>
      </div>
      <p v-if="testResult" class="hint">{{ testResult.descr }}</p>
    </form>
    <template #foot><button @click="emit('close')">Abbrechen</button><button class="primary" :disabled="busy === 'save'" @click="save">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.block { border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 14px 14px; margin: 0; }
.block legend { padding: 0 6px; font-weight: 600; }
</style>
