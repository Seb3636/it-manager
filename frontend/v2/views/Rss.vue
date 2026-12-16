<script setup>
// Globaler RSS-Feed-Bereich (nicht Tenant-gebunden): abonnierte Feeds verwalten + archivierte
// Einträge durchsuchen. Einträge werden serverseitig dauerhaft gespeichert (Aufbewahrung >½ Jahr).
import { onMounted, ref } from 'vue'
import { get, post, del, patch } from '../api'
import { can, toast } from '../store'
import { ago } from '../../src/utils'

const feeds = ref([])
const items = ref([])
const feedFilter = ref('')
const q = ref('')
const newUrl = ref('')
const newTitle = ref('')
const adding = ref(false)
const busy = ref({})
const offset = ref(0)
const PAGE = 50
const hasMore = ref(false)
const loading = ref(false)

async function loadFeeds() { feeds.value = await get('/rss/feeds').catch(() => []) }

async function loadItems(reset = true) {
  if (reset) offset.value = 0
  loading.value = true
  const p = new URLSearchParams({ limit: PAGE, offset: offset.value })
  if (feedFilter.value) p.set('feed_id', feedFilter.value)
  if (q.value) p.set('q', q.value)
  const rows = await get(`/rss/items?${p}`).catch(() => [])
  items.value = reset ? rows : items.value.concat(rows)
  hasMore.value = rows.length === PAGE
  loading.value = false
}
function more() { offset.value += PAGE; loadItems(false) }

let t
function onSearch() { clearTimeout(t); t = setTimeout(() => loadItems(true), 350) }

async function addFeed() {
  const url = newUrl.value.trim()
  if (!url) return
  adding.value = true
  try {
    await post('/rss/feeds', { url, title: newTitle.value.trim() || null })
    newUrl.value = ''; newTitle.value = ''
    toast('Feed hinzugefügt – wird im Hintergrund abgerufen', 'success')
    await loadFeeds()
    setTimeout(() => { loadFeeds(); loadItems(true) }, 2500)   // erster Abruf braucht einen Moment
  } catch (e) { /* api zeigt Fehler */ } finally { adding.value = false }
}

async function refreshFeed(f) {
  busy.value = { ...busy.value, [f.id]: true }
  try {
    const r = await post(`/rss/feeds/${f.id}/refresh`, {})
    toast(`${f.title}: ${r.new} neue Einträge`, 'success')
    await loadFeeds(); await loadItems(true)
  } catch (e) { /* */ } finally { busy.value = { ...busy.value, [f.id]: false } }
}

async function toggleFeed(f) {
  await patch(`/rss/feeds/${f.id}`, { enabled: !f.enabled }).catch(() => {})
  await loadFeeds()
}

async function removeFeed(f) {
  if (!confirm(`Feed „${f.title}" und alle archivierten Einträge löschen?`)) return
  await del(`/rss/feeds/${f.id}`).catch(() => {})
  if (String(feedFilter.value) === String(f.id)) feedFilter.value = ''
  await loadFeeds(); await loadItems(true)
}

function fmt(d) { if (!d) return ''; const x = new Date(d); return isNaN(x) ? '' : x.toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' }) }

onMounted(() => { loadFeeds(); loadItems(true) })
</script>

<template>
  <div class="row wrap" style="gap:14px;margin-bottom:18px;align-items:flex-end">
    <div>
      <h2 style="margin:0;font-size:22px;letter-spacing:-.01em">RSS-Feeds</h2>
      <div class="muted" style="font-size:13.5px">Zentrale Feed-Sammlung (alle Kunden) · Einträge dauerhaft archiviert</div>
    </div>
  </div>

  <!-- Feeds verwalten -->
  <div class="card" style="margin-bottom:18px">
    <div class="row wrap" style="justify-content:space-between;align-items:center;margin-bottom:10px">
      <strong>Abonnierte Feeds</strong>
      <span class="muted small">{{ feeds.length }} Feed(s)</span>
    </div>

    <div v-if="can('operator')" class="row wrap addrow" style="gap:8px;margin-bottom:12px">
      <input v-model="newUrl" class="search url-in" placeholder="Feed-URL (https://…/rss)" @keyup.enter="addFeed" />
      <input v-model="newTitle" class="search title-in" placeholder="Titel (optional)" @keyup.enter="addFeed" />
      <button class="btn sm add-btn" :disabled="adding || !newUrl.trim()" @click="addFeed">＋ Hinzufügen</button>
    </div>

    <div v-if="!feeds.length" class="muted small">Noch keine Feeds. Oben eine Feed-URL hinzufügen.</div>
    <table v-else class="feeds">
      <tbody>
        <tr v-for="f in feeds" :key="f.id" :class="{ off: !f.enabled }">
          <td class="f-title">
            <div class="row" style="gap:6px;align-items:center">
              <span class="dot" :class="f.enabled ? (f.last_status && f.last_status.startsWith('ok') ? 'ok' : 'warn') : ''"></span>
              <strong>{{ f.title }}</strong>
            </div>
            <a :href="f.url" target="_blank" rel="noopener" class="muted small url">{{ f.url }}</a>
          </td>
          <td class="f-count"><span class="badge">{{ f.items }}</span></td>
          <td class="f-status muted small">
            <div v-if="f.last_fetch">{{ ago(f.last_fetch) }}</div>
            <div :style="f.last_status && !f.last_status.startsWith('ok') ? 'color:var(--warn)' : ''">{{ f.last_status || 'noch nicht abgerufen' }}</div>
          </td>
          <td class="f-actions">
            <template v-if="can('operator')">
              <button class="icon-btn sm" title="Jetzt abrufen" :disabled="busy[f.id]" @click="refreshFeed(f)">
                <span v-if="busy[f.id]" class="spin" style="width:13px;height:13px;border-width:2px"></span><span v-else>↻</span>
              </button>
              <button class="icon-btn sm" :title="f.enabled ? 'Deaktivieren' : 'Aktivieren'" @click="toggleFeed(f)">{{ f.enabled ? '⏸' : '▶' }}</button>
              <button class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="removeFeed(f)">✕</button>
            </template>
          </td>
        </tr>
      </tbody>
    </table>
  </div>

  <!-- Einträge -->
  <div class="card">
    <div class="row wrap itemfilter" style="gap:8px;align-items:center;margin-bottom:12px">
      <strong style="margin-right:auto">Einträge</strong>
      <select v-model="feedFilter" class="fsel" @change="loadItems(true)">
        <option value="">Alle Feeds</option>
        <option v-for="f in feeds" :key="f.id" :value="f.id">{{ f.title }}</option>
      </select>
      <input v-model="q" class="search qsearch" placeholder="Einträge durchsuchen …" @input="onSearch" />
    </div>

    <div v-if="!items.length && !loading" class="muted small" style="padding:20px 0">Keine Einträge.</div>
    <div class="items">
      <article v-for="it in items" :key="it.id" class="item">
        <div class="row wrap" style="gap:8px;align-items:baseline">
          <a :href="it.link" target="_blank" rel="noopener" class="item-title">{{ it.title || '(ohne Titel)' }}</a>
        </div>
        <div class="row wrap item-meta muted small" style="gap:8px">
          <span class="badge">{{ it.feed }}</span>
          <span v-if="it.published">{{ fmt(it.published) }}</span>
          <span v-if="it.author">· {{ it.author }}</span>
          <span v-for="c in it.categories.slice(0, 4)" :key="c" class="tag">{{ c }}</span>
        </div>
        <p v-if="it.summary" class="item-sum">{{ it.summary }}</p>
      </article>
    </div>

    <div v-if="hasMore" class="row" style="justify-content:center;margin-top:12px">
      <button class="btn sm ghost" :disabled="loading" @click="more">Mehr laden</button>
    </div>
  </div>
</template>

<style scoped>
/* Desktop-Breiten der Eingabefelder */
.addrow .url-in { flex: 2 1 320px; }
.addrow .title-in { flex: 1 1 160px; }
.itemfilter .fsel { width: auto; }
.itemfilter .qsearch { max-width: 260px; }

.feeds { width: 100%; border-collapse: collapse; }
.feeds td { padding: 8px 6px; border-top: 1px solid var(--border); vertical-align: top; }
.feeds tr:first-child td { border-top: 0; }
.feeds tr.off { opacity: .5; }
.f-title { width: 100%; }
.f-title .url { display: inline-block; max-width: 420px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
.f-count, .f-status { white-space: nowrap; }
.f-actions { display: flex; gap: 4px; justify-content: flex-end; white-space: nowrap; }

.items { display: flex; flex-direction: column; }
.item { padding: 12px 0; border-top: 1px solid var(--border); }
.item:first-child { border-top: 0; }
.item-title { font-size: 15px; font-weight: 600; color: var(--text); text-decoration: none; }
.item-title:hover { color: var(--accent); text-decoration: underline; }
.item-meta { margin: 4px 0; }
/* langer Feed-Name darf die Zeile nicht sprengen → kürzen */
.item-meta .badge { max-width: 100%; display: inline-block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.item-sum { margin: 6px 0 0; color: var(--muted); font-size: 13px; line-height: 1.5;
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.tag { font-size: 11px; padding: 1px 7px; border-radius: 10px; background: var(--surface-2); color: var(--muted); }

/* ---- Handy: nichts breiter als der Bildschirm (iPhone 17 ≈ 402px) ---- */
@media (max-width: 680px) {
  /* Eingabefelder voll breit, Button eigene Zeile */
  .addrow .url-in, .addrow .title-in, .addrow .add-btn { flex: 1 1 100%; width: 100%; max-width: none; }
  .itemfilter .qsearch { max-width: none; flex: 1 1 100%; }
  .itemfilter .fsel { flex: 1 1 100%; width: 100%; }

  /* Feeds-Tabelle → gestapelte Blöcke (kein horizontales Scrollen) */
  .feeds, .feeds tbody, .feeds tr, .feeds td { display: block; width: auto; max-width: 100%; }
  .feeds tr { padding: 10px 0; border-top: 1px solid var(--border); }
  .feeds tr:first-child { border-top: 0; }
  .feeds td { border: 0; padding: 2px 0; }
  .f-title .url { max-width: 100%; }
  .f-actions { justify-content: flex-start; margin-top: 8px; }

  /* lange Titel/Links umbrechen statt überlaufen */
  .item-title { overflow-wrap: anywhere; }
}
</style>
