<script setup>
import { computed, onMounted, onUnmounted } from 'vue'
import { feeds, loadItems, markAll, openFeeds, parts, when } from '../feeds'
import Einstufung from '../components/Einstufung.vue'
import Ico from '../components/Ico.vue'
import Seg from '../components/Seg.vue'

onMounted(openFeeds)
const tab = computed({ get: () => feeds.tab, set: t => { feeds.tab = t; feeds.items = null; loadItems() } })
let typing
function search() { clearTimeout(typing); typing = setTimeout(loadItems, 350) }
onUnmounted(() => clearTimeout(typing))

const headline = computed(() => {
  const hits = feeds.tab === 'hits', n = hits ? feeds.unread.hits : feeds.unread.all
  if (!feeds.items || !['hits', 'all'].includes(feeds.tab)) return 'Feeds'
  if (!n) return hits ? 'Keine neuen Treffer' : 'Alles gelesen'
  return hits ? `${n} ungelesene${n === 1 ? 'r' : ''} Treffer` : `${n} ungelesene Meldung${n === 1 ? '' : 'en'}`
})
const days = computed(() => {
  const out = [], today = new Date().toDateString(), yesterday = new Date(Date.now() - 864e5).toDateString()
  for (const item of feeds.items || []) {
    const d = when(item), key = d.toDateString()
    if (out.at(-1)?.key !== key) {
      out.push({ key, items: [], label: key === today ? 'Heute' : key === yesterday ? 'Gestern' : d.toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long' }) })
    }
    out.at(-1).items.push({ item, p: parts(item), time: d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }) })
  }
  return out
})
const empty = computed(() => {
  if (feeds.q.trim()) return `Keine Meldung passt zu „${feeds.q.trim()}“.`
  if (feeds.tab === 'hits') return feeds.keywords?.length ? 'Noch keine Meldung passt zu deinen Schlüsselbegriffen.' : 'Es sind noch keine Schlüsselbegriffe eingerichtet.'
  return feeds.feeds.length ? 'Hier gibt es noch keine Meldungen.' : 'Es ist noch kein Feed eingerichtet.'
})
const setup = computed(() => !feeds.q.trim() && (feeds.tab === 'hits' ? !feeds.keywords?.length : !feeds.feeds.length))
</script>

<template>
  <main class="page">
    <h1>{{ headline }}</h1>
    <label class="search panel"><Ico name="search" :size="20" /><input v-model="feeds.q" type="search" enterkeyhint="search" autocomplete="off" aria-label="Meldungen durchsuchen" placeholder="Meldungen durchsuchen" @input="search" /></label>
    <Seg v-if="feeds.tab" v-model="tab" label="Art der Meldung" :options="[['hits', 'Treffer'], ['new', 'Neu'], ['update', 'Update'], ['all', 'Alle']]" />
    <div v-if="feeds.feeds.length > 1 || feeds.unread.all" class="tools">
      <label v-if="feeds.feeds.length > 1" class="pick"><select v-model="feeds.feed" aria-label="Feed" @change="loadItems()"><option value="">Alle Feeds</option><option v-for="f in feeds.feeds" :key="f.id" :value="f.id">{{ f.title }}</option></select><Ico name="down" :size="18" /></label>
      <button v-if="feeds.unread.all && feeds.readAt" class="all" @click="markAll().catch(() => {})">Alles gelesen</button>
    </div>
    <p v-if="feeds.failed" class="empty">Meldungen konnten nicht geladen werden. <button class="btn" @click="openFeeds">Erneut laden</button></p>
    <div v-else-if="!feeds.items" class="wait"><span class="spin"></span></div>
    <p v-else-if="!days.length" class="empty">{{ empty }} <a v-if="setup" class="setup" href="/rss" target="_blank" rel="noopener">In voller Oberfläche einrichten</a></p>
    <template v-else>
      <section v-for="d in days" :key="d.key" class="section">
        <h2>{{ d.label }}</h2>
        <ul class="rows">
          <li v-for="{ item, p, time } in d.items" :key="item.id">
            <router-link :to="`/feeds/${item.id}`" class="item" :class="{ read: item.read }">
              <span class="line sub"><i v-if="!item.read" role="img" aria-label="Ungelesen"></i><Einstufung :p="p" /><span class="time num">{{ time }}</span></span>
              <strong>{{ p.text }}</strong>
              <span class="line sub"><span class="feed">{{ item.feed }}</span><span v-if="item.keywords.length" class="hit">{{ item.keywords.join(', ') }}</span></span>
            </router-link>
          </li>
        </ul>
      </section>
      <button v-if="feeds.more" class="btn big" :disabled="feeds.loading" @click="loadItems(false)">Mehr laden</button>
    </template>
  </main>
</template>

<style scoped>
.tools { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin: -10px 0; min-height: 44px; font-size: 14px; font-weight: 600; color: var(--dim); }
.pick { position: relative; display: flex; align-items: center; min-width: 0; }
.pick select { appearance: none; min-width: 0; max-width: 100%; height: 44px; padding: 0 24px 0 0; border: 0; background: none; font-weight: 600; text-overflow: ellipsis; }
.pick option { background: var(--s1); color: var(--text); }
.pick svg { position: absolute; right: 0; pointer-events: none; }
.all { min-height: 44px; margin-left: auto; flex: none; color: var(--link); }
.setup { display: flex; align-items: center; min-height: 44px; color: var(--link); font-weight: 600; }
.item { display: flex; flex-direction: column; gap: 4px; padding: 13px 0; overflow-wrap: anywhere; }
.item strong { font-weight: 650; }
.item.read strong { font-weight: 400; color: var(--dim); }
.line { display: flex; align-items: center; gap: 8px; }
.line i { width: 8px; height: 8px; border-radius: 50%; background: var(--link); flex: none; }
.time, .hit { margin-left: auto; }
.feed { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hit { color: var(--link); font-weight: 600; text-align: right; max-width: 60%; flex: none; }
</style>
