<script setup>
// Globaler RSS-Feed-Bereich (nicht Tenant-gebunden): abonnierte Feeds verwalten + archivierte
// Einträge durchsuchen. Einträge werden serverseitig dauerhaft gespeichert (Aufbewahrung >½ Jahr).
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { get, post, del, patch } from '../api'
import { can, toast } from '../store'
import { ago } from '../../src/utils'

const feeds = ref([])
const items = ref([])
const feedFilter = ref('')
const q = ref('')
const marker = ref('')                                              // '' | new | update
const hitFilter = ref(useRoute().query.treffer ? 'hits' : '')       // '' | hits | Begriff-ID (Link aus Benachrichtigungen)
const keywords = ref([])
const suggestions = ref([])
const newTerm = ref('')
const newNotify = ref('all')
const addingTerm = ref(false)
const showTerms = ref(false)                                        // Verwaltung zugeklappt, damit viele Begriffe die Einträge nicht verdrängen
const MARKERS = [['', 'Alle'], ['new', 'Neu'], ['update', 'Update']]
const NOTIFY = { all: 'Alles melden', new: 'Nur [NEU] melden', update: 'Nur [UPDATE] melden', off: 'Nur markieren' }
const newUrl = ref('')
const newTitle = ref('')
const adding = ref(false)
const busy = ref({})
const offset = ref(0)
const PAGE = 50
const hasMore = ref(false)
const loading = ref(false)
const unread = ref({ all: 0 })                                      // Gelesen-Status liegt am Konto (auch in der Handy-App)

async function markRead(it) {
  if (it.read) return
  await post(`/rss/items/${it.id}/read`, {}, { silent: true }).then(() => { it.read = true; unread.value.all-- }).catch(() => {})
}
async function markAll() {
  await post('/rss/read-all', { until: unread.value.at }).then(() => loadItems(true)).catch(() => {})
}

async function loadFeeds() { feeds.value = await get('/rss/feeds').catch(() => []) }

async function loadKeywords() {
  keywords.value = await get('/rss/keywords').catch(() => [])
  if (can('operator')) suggestions.value = await get('/rss/keywords/suggestions', { silent: true }).catch(() => [])
}

async function addKeyword(term) {
  if (!term.trim() || addingTerm.value) return
  addingTerm.value = true
  try {
    const r = await post('/rss/keywords', { term, notify: newNotify.value })
    if (term === newTerm.value) newTerm.value = ''
    toast(`„${term.trim()}“: ${r.hits} Treffer im Archiv`, 'success')
    await loadKeywords(); await loadItems(true)
  } catch (e) { /* api zeigt Fehler */ } finally { addingTerm.value = false }
}

async function setNotify(k, notify) {
  await patch(`/rss/keywords/${k.id}`, { notify }).catch(() => {})
  await loadKeywords()
}

async function removeKeyword(k) {
  if (!confirm(`Schlüsselbegriff „${k.term}“ löschen?`)) return
  await del(`/rss/keywords/${k.id}`).catch(() => {})
  if (hitFilter.value === k.id) hitFilter.value = ''
  await loadKeywords(); await loadItems(true)
}

async function loadItems(reset = true) {
  if (reset) offset.value = 0
  loading.value = true
  const p = new URLSearchParams({ limit: PAGE, offset: offset.value })
  if (feedFilter.value) p.set('feed_id', feedFilter.value)
  if (q.value) p.set('q', q.value)
  if (marker.value) p.set('marker', marker.value)
  if (hitFilter.value === 'hits') p.set('hits', 'true')
  else if (hitFilter.value) p.set('keyword_id', hitFilter.value)
  if (reset) unread.value = await get('/rss/unread', { silent: true }).catch(() => ({ all: 0 }))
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
    setTimeout(() => { loadFeeds(); loadKeywords(); loadItems(true) }, 2500)   // erster Abruf braucht einen Moment
  } catch (e) { /* api zeigt Fehler */ } finally { adding.value = false }
}

async function refreshFeed(f) {
  busy.value = { ...busy.value, [f.id]: true }
  try {
    const r = await post(`/rss/feeds/${f.id}/refresh`, {})
    toast(`${f.title}: ${r.new} neue Einträge`, 'success')
    await loadFeeds(); await loadKeywords(); await loadItems(true)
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
  await loadFeeds(); await loadKeywords(); await loadItems(true)
}

function fmt(d) { if (!d) return ''; const x = new Date(d); return isNaN(x) ? '' : x.toLocaleString('de-DE', { dateStyle: 'medium', timeStyle: 'short' }) }

onMounted(() => { loadFeeds(); loadKeywords(); loadItems(true) })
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

  <!-- Schlüsselbegriffe -->
  <div class="card" style="margin-bottom:18px">
    <div class="row">
      <strong>Schlüsselbegriffe</strong>
      <span class="muted small">{{ keywords.length || 'keine' }}</span>
      <button class="btn sm ghost right" :aria-expanded="showTerms" @click="showTerms = !showTerms">{{ showTerms ? 'Zuklappen' : can('operator') ? 'Verwalten' : 'Anzeigen' }}</button>
    </div>
    <template v-if="showTerms">
    <div class="muted small" style="margin:4px 0 12px">
      Neue Einträge mit einem dieser Begriffe in Titel, Text oder Kategorie werden markiert und gemeldet. Mehrere Wörter müssen alle
      vorkommen; ein * am Ende findet auch längere Wörter (Forti* findet FortiGate). Wer die Meldung bekommt, steht unter
      <router-link to="/notifications">Benachrichtigungen</router-link>.
    </div>

    <div v-if="can('operator')" class="row wrap addrow" style="gap:8px;margin-bottom:12px">
      <input v-model="newTerm" class="search url-in" maxlength="120" placeholder="Begriff, z. B. Proxmox oder Microsoft Exchange" @keyup.enter="addKeyword(newTerm)" />
      <select v-model="newNotify" class="notify-in" aria-label="Meldeart">
        <option v-for="(l, v) in NOTIFY" :key="v" :value="v">{{ l }}</option>
      </select>
      <button class="btn sm add-btn" :disabled="addingTerm || !newTerm.trim()" @click="addKeyword(newTerm)">＋ Hinzufügen</button>
    </div>
    <div v-if="suggestions.length" class="row wrap" style="gap:6px;margin-bottom:12px">
      <span class="muted small">Bei dir im Einsatz:</span>
      <button v-for="s in suggestions" :key="s" class="badge sugg" :disabled="addingTerm" @click="addKeyword(s)">＋ {{ s }}</button>
    </div>

    <div v-if="!keywords.length" class="muted small">Noch keine Begriffe.</div>
    <div v-else class="kws">
    <div v-for="k in keywords" :key="k.id" class="row kw">
      <a href="#" class="kw-term" title="Treffer anzeigen" @click.prevent="hitFilter = k.id; loadItems(true)">{{ k.term }}</a>
      <span class="badge">{{ k.hits }}</span>
      <select v-if="can('operator')" class="kw-notify" :value="k.notify" :aria-label="`Meldeart für ${k.term}`" @change="setNotify(k, $event.target.value)">
        <option v-for="(l, v) in NOTIFY" :key="v" :value="v">{{ l }}</option>
      </select>
      <span v-else class="muted small">{{ NOTIFY[k.notify] }}</span>
      <button v-if="can('operator')" class="icon-btn sm" title="Löschen" style="color:var(--crit)" @click="removeKeyword(k)">✕</button>
    </div>
    </div>
    </template>
  </div>

  <!-- Einträge -->
  <div class="card">
    <div class="row wrap itemfilter" style="gap:8px;align-items:center;margin-bottom:12px">
      <strong>Einträge</strong>
      <span class="muted small">{{ unread.all ? `${unread.all} ungelesen` : '' }}</span>
      <button v-if="unread.all" class="btn sm ghost" @click="markAll">Alles gelesen</button>
      <span style="margin-right:auto"></span>
      <div class="pill-picker">
        <button v-for="[v, l] in MARKERS" :key="v" :class="{ active: marker === v }" @click="marker = v; loadItems(true)">{{ l }}</button>
      </div>
      <select v-model="hitFilter" class="fsel" aria-label="Schlüsselbegriff" @change="loadItems(true)">
        <option value="">Mit und ohne Treffer</option>
        <option value="hits">Nur Treffer</option>
        <option v-for="k in keywords" :key="k.id" :value="k.id">Begriff: {{ k.term }}</option>
      </select>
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
          <span v-if="!it.read" class="unread" role="img" aria-label="Ungelesen" title="Ungelesen"></span>
          <a :href="it.link" target="_blank" rel="noopener" class="item-title" @click="markRead(it)" @auxclick="markRead(it)">{{ it.title || '(ohne Titel)' }}</a>
        </div>
        <div class="row wrap item-meta muted small" style="gap:8px">
          <span class="badge">{{ it.feed }}</span>
          <span v-if="it.published">{{ fmt(it.published) }}</span>
          <span v-if="it.author">· {{ it.author }}</span>
          <span v-if="it.keywords.length" class="hit" :title="it.keywords.join(', ')">{{ it.keywords.slice(0, 2).join(', ') }}{{ it.keywords.length > 2 ? ` +${it.keywords.length - 2}` : '' }}</span>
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
.addrow .notify-in { flex: 0 0 auto; width: auto; }
.itemfilter .fsel { width: auto; max-width: 220px; }
.unread { width: 8px; height: 8px; border-radius: 50%; background: var(--accent); flex: none; align-self: center; }
.itemfilter .qsearch { max-width: 260px; min-width: 160px; }

.sugg { cursor: pointer; }
.kws { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 400px), 1fr)); gap: 0 28px; max-height: 340px; overflow-y: auto; }
.kw { padding: 5px 0; border-top: 1px solid var(--border); }
.hit { color: var(--accent); }
.kw-term { flex: 1; min-width: 0; font-weight: 600; color: var(--text); text-decoration: none; overflow-wrap: anywhere; }
.kw-term:hover { color: var(--accent); }
.kw-notify { width: auto; padding: 6px 10px; font-size: 13px; }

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
  .addrow .url-in, .addrow .title-in, .addrow .notify-in, .addrow .add-btn { flex: 1 1 100%; width: 100%; max-width: none; }
  .itemfilter .qsearch { max-width: none; min-width: 0; flex: 1 1 100%; }
  .itemfilter .fsel { flex: 1 1 100%; width: 100%; max-width: none; }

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
