<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ago, ms } from '../../src/utils'
import { data, isClient, lanes } from '../data'
import { layout } from '../layout'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'
import Sev from '../components/Sev.vue'

const route = useRoute()
const router = useRouter()
const tab = computed({
  get: () => {
    if (['server', 'client', 'network'].includes(route.query.t)) return route.query.t
    // Tablet: Detail direkt geöffnet (z. B. aus einem Alarm), dann die passende Gruppe zeigen
    return lanes.value.find(l => l.items.some(i => `/${l.key === 'network' ? 'network' : 'hosts'}/${i.x.id}` === route.path))?.key || 'server'
  },
  set: t => router.replace({ query: { ...route.query, t } }),
})
const q = ref('')
const hit = x => `${x.name} ${x.subtitle || ''} ${x.address || ''} ${x.os || ''} ${x.model || ''} ${x.last_user?.name || ''} ${(x.users || []).join(' ')} ${(x.tags || []).join(' ')}`.toLowerCase()
// Suche geht immer über alle drei Gruppen – am Telefon weiß man selten, ob der Name ein Client oder ein Server ist
const shown = computed(() => {
  const t = q.value.trim().toLowerCase()
  if (t) return lanes.value.flatMap(l => l.items.map(i => ({ ...i, key: l.key }))).filter(i => hit(i.x).includes(t))
  return lanes.value.find(l => l.key === tab.value).items.map(i => ({ ...i, key: tab.value }))
})
const path = i => i.key === 'network' ? `/network/${i.x.id}` : `/hosts/${i.x.id}`
const to = i => layout.split ? { path: path(i), query: { t: i.key } } : path(i)
function sub(i) {
  const x = i.x
  if (x.paused) return 'Pausiert'
  if (x.status === 'offline') return `Offline, zuletzt gesehen ${ago(x.last_seen)}`
  if (i.key === 'network') return [x.kind_label, x.ports_total ? `${x.ports_up} von ${x.ports_total} Ports aktiv` : x.rtt != null ? ms(x.rtt) : ''].filter(Boolean).join(', ')
  return [x.subtitle || x.os || x.address, isClient(x) && x.users?.length ? x.users[0] : '', x.updates ? `${x.updates} Updates` : ''].filter(Boolean).join(', ')
}
const vals = i => i.key === 'network' || i.x.status !== 'online' ? [] : [['CPU', i.x.cpu], ['RAM', i.x.mem], ['Disk', i.x.disk]].filter(v => v[1] != null)
</script>

<template>
  <main class="page">
    <h1>Geräte</h1>
    <label class="search panel"><Ico name="search" :size="20" /><input v-model="q" type="search" enterkeyhint="search" autocapitalize="off" autocomplete="off" aria-label="Geräte suchen" placeholder="Name, IP oder Benutzer" /></label>
    <Seg v-if="!q.trim()" v-model="tab" label="Geräteart" :options="lanes.map(l => [l.key, `${l.label} ${l.items.length}`])" />
    <div v-if="!data.loaded" class="wait"><span class="spin"></span></div>
    <p v-else-if="!shown.length" class="empty">{{ q.trim() ? `Kein Gerät passt zu „${q.trim()}“.` : 'Hier ist noch kein Gerät eingerichtet.' }}</p>
    <div v-else class="rows">
      <router-link v-for="i in shown" :key="i.key + i.x.id" :to="to(i)" class="row" :class="{ chosen: path(i) === route.path }">
        <Sev :level="i.level" />
        <span class="mid">
          <strong>{{ i.x.name }}</strong><span class="sub">{{ sub(i) }}</span>
          <span v-if="vals(i).length" class="sub vals num"><span v-for="[l, v] in vals(i)" :key="l" :class="{ hot: v >= 90 }">{{ l }} {{ Math.round(v) }} %</span></span>
        </span>
        <Ico name="next" :size="20" class="go" />
      </router-link>
    </div>
  </main>
</template>

<style scoped>
.vals { display: flex; gap: 14px; }
.hot { color: var(--warn); font-weight: 700; }
</style>
