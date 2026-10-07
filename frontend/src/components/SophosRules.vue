<script setup>
// Rule base of a Sophos firewall: firewall rules (broken down), NAT rules and certificates with live TLS check
import { computed, ref } from 'vue'
import { ago } from '../utils'

// view: 'rules' | 'nat' | 'certs' – the tab itself lives in SophosView's tab bar
const props = defineProps({ api: Object, certs: Object, view: String, threshold: { type: Number, default: 21 } })
const tab = computed(() => props.view)
const q = ref('')
const type = ref('')
const state = ref('')
const group = ref('')
const open = ref(new Set())

const rules = computed(() => props.api?.rules || [])
const nat = computed(() => props.api?.nat || [])
const groups = computed(() => [...new Set(rules.value.map(r => r.group).filter(Boolean))])
const ipOf = computed(() => Object.fromEntries((props.api?.interfaces || []).flatMap(i => [[i.hardware, i.ip], [i.name, i.ip]]).filter(([k, v]) => k && v)))
// "#Port6" = address of interface Port6
const net = n => n.startsWith('#') ? `${n.slice(1)}${ipOf.value[n.slice(1)] ? ` (${ipOf.value[n.slice(1)]})` : ''}` : n

const text = r => [r.name, r.description, r.group, ...(r.src_zones || []), ...(r.src_networks || []), ...(r.dst_zones || []),
  ...(r.dst_networks || []), ...(r.services || []), ...(r.domains || []), r.certificate, r.action, ...(r.identity || [])].join(' ').toLowerCase()
const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return rules.value.filter(r => (!t || text(r).includes(t)) && (!type.value || r.type === type.value)
    && (!state.value || (state.value === 'on') === r.enabled) && (!group.value || r.group === group.value))
})
const natShown = computed(() => {
  const t = q.value.trim().toLowerCase()
  return nat.value.filter(r => !t || [r.name, r.description, ...r.src, ...r.dst, ...r.services, r.to_src, r.to_dst, r.to_service, ...r.in, ...r.out, r.linked_rule]
    .join(' ').toLowerCase().includes(t))
})
// consecutive rules of one rule group form a collapsible block (Sophos keeps group members together); collapsed by default
const expanded = ref(new Set())
const searching = computed(() => !!q.value.trim() || !!group.value)  // while filtering, matching groups open automatically
const items = computed(() => {
  const out = []
  let cur = null
  for (const r of shown.value) {
    if (!r.group) { cur = null; out.push({ kind: 'rule', r }); continue }
    if (!cur || cur.name !== r.group) {
      cur = { kind: 'group', name: r.group, key: `${r.group}@${r.pos}`, rules: [] }
      out.push(cur)
    }
    cur.rules.push(r)
  }
  return out.flatMap(it => it.kind === 'rule' ? [it]
    : [it, ...((searching.value || expanded.value.has(it.key)) ? it.rules.map(r => ({ kind: 'rule', r, inGroup: true })) : [])])
})
const groupKeys = computed(() => items.value.filter(i => i.kind === 'group').map(i => i.key))
function toggleGroup(k) { const s = new Set(expanded.value); s.has(k) ? s.delete(k) : s.add(k); expanded.value = s }
const allOpen = computed(() => groupKeys.value.length && groupKeys.value.every(k => expanded.value.has(k)))
function toggleAll() { expanded.value = allOpen.value ? new Set() : new Set(groupKeys.value) }
const groupActions = g => [...new Set(g.rules.map(r => r.action))]

function toggle(k) { const s = new Set(open.value); s.has(k) ? s.delete(k) : s.add(k); open.value = s }
const actionClass = a => ({ Accept: 'ok', Drop: 'crit', Reject: 'crit' }[a] || '')
const ACTION = { Accept: 'Erlauben', Drop: 'Verwerfen', Reject: 'Ablehnen' }

// certificates: one row per usage (with live TLS result), plus certificates without known usage
const certRows = computed(() => {
  const results = props.certs?.results || []
  const rows = []
  for (const c of props.api?.certificates || []) {
    if (!c.usage.length) { rows.push({ certificate: c.name, unused: true }); continue }
    for (const u of c.usage) rows.push(results.find(r => r.certificate === c.name && r.usage === u.label) || { certificate: c.name, usage: u.label, unchecked: u.kind === 'sslvpn' ? 'kein TLS-Endpunkt geprüft' : 'Regel deaktiviert' })
  }
  const rank = r => r.unused ? 5 : r.unchecked ? 4 : r.error ? 3 : certState(r)[0] === 'ok' ? 2 : 0
  return rows.sort((a, b) => rank(a) - rank(b) || (a.days ?? 1e9) - (b.days ?? 1e9))
})
function certState(r) {
  if (r.unused) return ['', 'keine bekannte Verwendung']
  if (r.unchecked) return ['', r.unchecked]
  if (r.error) return ['warn', 'nicht erreichbar']
  if (r.days < 0) return ['crit', 'abgelaufen']
  if (r.domain_ok === false) return ['crit', 'passt nicht zur Domain']
  if (r.days <= props.threshold) return ['warn', `läuft in ${r.days} Tagen ab`]
  if (r.trusted === false && !r.self_signed) return ['warn', 'Kette nicht vertrauenswürdig']
  return ['ok', r.self_signed ? 'gültig (selbstsigniert)' : 'gültig']
}
const certProblems = computed(() => certRows.value.filter(r => ['crit', 'warn'].includes(certState(r)[0])).length)
const date = s => s ? new Date(s).toLocaleDateString('de-DE') : '–'
</script>

<template>
  <div>

    <!-- FIREWALL RULES -->
    <template v-if="tab === 'rules'">
      <div class="row small mb" style="flex-wrap:wrap">
        <input v-model="q" type="search" placeholder="Filtern: Name, Zone, Netz, Dienst …" style="max-width:260px" />
        <select v-model="type" style="width:auto"><option value="">Alle Typen</option><option>Netzwerk</option><option>Benutzer</option><option>WAF</option></select>
        <select v-model="state" style="width:auto"><option value="">aktiv + inaktiv</option><option value="on">nur aktive</option><option value="off">nur inaktive</option></select>
        <select v-if="groups.length" v-model="group" style="width:auto"><option value="">Alle Gruppen</option><option v-for="g in groups" :key="g">{{ g }}</option></select>
        <span class="muted">{{ shown.length }} von {{ rules.length }} · Reihenfolge = Auswertungsreihenfolge</span>
        <div class="spacer"></div>
        <button v-if="groupKeys.length && !searching" class="sm" @click="toggleAll">{{ allOpen ? 'Alle Gruppen einklappen' : 'Alle Gruppen aufklappen' }}</button>
      </div>
      <div class="table-wrap"><table class="rules">
        <thead><tr><th>#</th><th>Regel</th><th>Quelle</th><th>Ziel</th><th>Dienste</th><th>Aktion</th><th>Schutz</th></tr></thead>
        <template v-for="it in items" :key="it.kind === 'group' ? it.key : it.r.pos">
          <tr v-if="it.kind === 'group'" class="click group-row" @click="!searching && toggleGroup(it.key)">
            <td class="muted">{{ searching || expanded.has(it.key) ? '▾' : '▸' }}</td>
            <td colspan="6"><strong>{{ it.name }}</strong>
              <span class="muted small"> · {{ it.rules.length }} Regel{{ it.rules.length === 1 ? '' : 'n' }}
                (#{{ it.rules[0].pos }}{{ it.rules.length > 1 ? `–${it.rules[it.rules.length - 1].pos}` : '' }})
                · {{ it.rules.filter(r => r.enabled).length }} aktiv</span>
              <span v-for="a in groupActions(it)" :key="a" class="badge small" :class="actionClass(a)" style="margin-left:6px">{{ ACTION[a] || a }}</span>
              <span v-for="t in [...new Set(it.rules.map(r => r.type))]" :key="t" class="tag" style="margin-left:4px">{{ t }}</span></td>
          </tr>
          <template v-else>
          <template v-for="r in [it.r]" :key="r.pos">
          <tr class="click" :class="{ off: !r.enabled, member: it.inGroup }" @click="toggle(r.pos)">
            <td class="muted">{{ r.pos }}</td>
            <td><span class="dot" :class="r.enabled ? 'ok' : ''"></span> <strong>{{ r.name }}</strong>
              <span class="tag">{{ r.type }}</span>
              <div v-if="r.description" class="muted small">{{ r.description }}</div></td>
            <template v-if="r.type === 'WAF'">
              <td class="small"><span class="tag">WAN</span> <span class="muted">{{ net(r.hosted_address) }}</span></td>
              <td class="small"><div v-for="d in r.domains" :key="d" class="mono">{{ d }}</div>
                <div class="muted">→ {{ r.dst_networks.join(', ') || '–' }}</div></td>
            </template>
            <template v-else>
              <td class="small"><span v-for="z in r.src_zones" :key="z" class="tag">{{ z }}</span>
                <div>{{ r.src_networks.map(net).join(', ') || (r.src_zones.length ? '' : 'Beliebig') }}</div>
                <div v-if="r.identity?.length" class="muted">👤 {{ r.identity.join(', ') }}</div></td>
              <td class="small"><span v-for="z in r.dst_zones" :key="z" class="tag">{{ z }}</span>
                <div>{{ r.dst_networks.map(net).join(', ') || (r.dst_zones.length ? '' : 'Beliebig') }}</div></td>
            </template>
            <td class="small">{{ r.services.join(', ') || 'Alle' }}</td>
            <td><span class="badge" :class="actionClass(r.action)">{{ ACTION[r.action] || r.action }}</span>
              <div v-if="r.log" class="muted small">Log</div></td>
            <td class="small">
              <template v-if="r.type === 'WAF'"><span v-if="r.protection" class="badge small">{{ r.protection }}</span>
                <span v-if="r.ips" class="badge small">IPS</span><span v-if="r.certificate" class="badge small" :title="r.certificate">TLS</span></template>
              <span v-for="(v, k) in r.security" :key="k" class="badge small" :title="`${k}: ${v}`">{{ k }}</span></td>
          </tr>
          <tr v-if="open.has(r.pos)" class="detail"><td></td><td colspan="6">
            <dl class="facts">
              <template v-if="r.type === 'WAF'">
                <dt>Gehostete Adresse</dt><dd>{{ net(r.hosted_address) }} · Port {{ r.port }} · {{ r.https ? 'HTTPS' : 'HTTP' }}{{ r.redirect_http ? ' · HTTP→HTTPS-Umleitung' : '' }}</dd>
                <dt>Domains</dt><dd class="mono">{{ r.domains.join(', ') }}</dd>
                <dt>Zertifikat</dt><dd>{{ r.certificate || '–' }}</dd>
                <dt>Pfade</dt><dd><div v-for="p in r.paths" :key="p.path"><span class="mono">{{ p.path }}</span> → {{ p.backends.join(', ') }}
                  <span class="muted">· erlaubt: {{ p.allowed.join(', ') || 'alle' }}{{ p.auth ? ` · Auth: ${p.auth}` : '' }}{{ p.websocket ? ' · WebSocket' : '' }}</span></div></dd>
                <dt>Schutz</dt><dd>{{ r.protection || 'keine Schutzrichtlinie' }} · IPS: {{ r.ips || 'aus' }} · Shaping: {{ r.shaping || 'aus' }} · Ausnahmen: {{ r.exceptions }}</dd>
                <dt>Host-Header</dt><dd>{{ r.pass_host ? 'wird weitergereicht' : 'nicht weitergereicht' }}</dd>
              </template>
              <template v-else>
                <dt>Quelle</dt><dd>Zonen: {{ r.src_zones.join(', ') || 'alle' }} · Netze: {{ r.src_networks.map(net).join(', ') || 'alle' }}</dd>
                <dt>Ziel</dt><dd>Zonen: {{ r.dst_zones.join(', ') || 'alle' }} · Netze: {{ r.dst_networks.map(net).join(', ') || 'alle' }}</dd>
                <dt>Dienste</dt><dd>{{ r.services.join(', ') || 'alle' }}</dd>
                <template v-if="r.identity?.length"><dt>Benutzer/Gruppen</dt><dd>{{ r.identity.join(', ') }}</dd></template>
                <template v-for="(v, k) in r.exclusions" :key="k"><dt>Ausnahme {{ k }}</dt><dd>{{ v.join(', ') }}</dd></template>
                <dt>Zeitplan</dt><dd>{{ r.schedule || 'immer' }}</dd>
                <dt>Protokollierung</dt><dd>{{ r.log ? 'an' : 'aus' }}</dd>
                <dt>Sicherheitsfunktionen</dt><dd><span v-if="!Object.keys(r.security).length" class="muted">keine</span>
                  <span v-for="(v, k) in r.security" :key="k" class="badge small">{{ k }}: {{ v }}</span></dd>
              </template>
              <dt>IP-Version</dt><dd>{{ r.ip_family }}</dd>
            </dl>
          </td></tr>
          </template>
          </template>
        </template>
        <tr v-if="!shown.length"><td colspan="7" class="empty">{{ rules.length ? 'Keine Regel passt zum Filter' : 'Keine Regeldaten – API-Zugang nötig' }}</td></tr>
      </table></div>
    </template>

    <!-- NAT RULES -->
    <input v-if="tab === 'nat'" v-model="q" type="search" placeholder="Filtern: Name, Netz, Dienst …" class="mb" style="max-width:260px" />
    <div v-if="tab === 'nat'" class="table-wrap"><table class="rules">
      <thead><tr><th>#</th><th>Regel</th><th>Original: Quelle → Ziel</th><th>Dienste</th><th>Übersetzt: Quelle → Ziel</th><th>Dienst</th><th>Interfaces</th></tr></thead>
      <tr v-for="r in natShown" :key="r.pos" :class="{ off: !r.enabled }">
        <td class="muted">{{ r.pos }}</td>
        <td><span class="dot" :class="r.enabled ? 'ok' : ''"></span> <strong>{{ r.name }}</strong>
          <div v-if="r.description" class="muted small">{{ r.description }}</div>
          <div v-if="r.linked_rule" class="small">🔗 Firewall-Regel: {{ r.linked_rule }}</div></td>
        <td class="small">{{ r.src.map(net).join(', ') || 'Beliebig' }} → {{ r.dst.map(net).join(', ') || 'Beliebig' }}</td>
        <td class="small">{{ r.services.join(', ') || 'Alle' }}</td>
        <td class="small"><span :class="{ muted: r.to_src === 'Original' }">{{ r.to_src === 'MASQ' ? 'Maskierung (MASQ)' : r.to_src }}</span> →
          <strong v-if="r.to_dst !== 'Original'">{{ r.to_dst }}</strong><span v-else class="muted">Original</span></td>
        <td class="small" :class="{ muted: r.to_service === 'Original' }">{{ r.to_service }}</td>
        <td class="small">{{ r.in.length ? `ein: ${r.in.join(', ')}` : '' }} {{ r.out.length ? `aus: ${r.out.join(', ')}` : '' }}
          <span v-if="!r.in.length && !r.out.length" class="muted">alle</span>
          <div v-if="r.health_check" class="muted">Health-Check</div></td>
      </tr>
      <tr v-if="!natShown.length"><td colspan="7" class="empty">{{ nat.length ? 'Keine Regel passt zum Filter' : 'Keine NAT-Regeln' }}</td></tr>
    </table></div>

    <!-- CERTIFICATES -->
    <template v-if="tab === 'certs'">
      <div class="table-wrap"><table>
        <thead><tr><th>Zertifikat</th><th>Verwendung</th><th>Gültig bis</th><th>Ausgestellt für / von</th><th>Status</th></tr></thead>
        <tr v-for="(r, i) in certRows" :key="i" :style="{ opacity: r.unused || r.unchecked ? .6 : 1 }">
          <td><strong>{{ r.certificate }}</strong></td>
          <td class="small">{{ r.usage || '–' }}<div v-if="r.host" class="muted mono">{{ r.sni || r.host }}:{{ r.port }}</div></td>
          <td class="small nowrap">{{ date(r.not_after) }}<div v-if="r.days != null" class="muted">{{ r.days < 0 ? `seit ${-r.days} Tagen` : `noch ${r.days} Tage` }}</div></td>
          <td class="small">{{ r.subject }}<span v-if="r.sans?.length > 1" class="muted"> +{{ r.sans.length - 1 }}</span>
            <div class="muted">{{ r.issuer }}</div><div v-if="r.error" class="muted">{{ r.error }}</div></td>
          <td><span class="badge" :class="certState(r)[0]">{{ certState(r)[1] }}</span></td>
        </tr>
        <tr v-if="!certRows.length"><td colspan="5" class="empty">Keine Zertifikate – API-Zugang nötig</td></tr>
      </table></div>
      <p class="hint">Die Sophos-API liefert nur die Namen der Zertifikate. Ablaufdatum, Aussteller und Domain werden deshalb am tatsächlich
        ausgelieferten Zertifikat geprüft (Admin-Portal und aktive WAF-Regeln per TLS, alle 6 Stunden{{ certs?.ts ? `, zuletzt ${ago(new Date(certs.ts * 1000))}` : '' }}).
        Alarm über die Regel „Firewall-Zertifikat läuft ab“.</p>
    </template>
  </div>
</template>

<style scoped>
.rules td { vertical-align: top; }
.rules tr.off { opacity: .5; }
.rules tr.detail td { background: var(--bg); border-top: 0; }
.muted-tag { opacity: .7; }
.rules tr.group-row td { background: var(--bg3); font-size: 13px; }
.rules tr.member > td:first-child { border-left: 3px solid var(--accent); }
.facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 16px; margin: 4px 0; font-size: 13px; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; overflow-wrap: anywhere; }
@media (max-width: 700px) { .facts { grid-template-columns: 1fr; } }
</style>
