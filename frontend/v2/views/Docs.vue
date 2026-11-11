<script setup>
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { GROUPS, SECTIONS } from '../../src/docs/interfaces'

const route = useRoute()
const q = ref('')
const showPossible = ref(true)
const active = ref(SECTIONS[0].id)

const norm = s => String(s ?? '').toLowerCase()
const hit = (row, t) => row.some(c => norm(c).includes(t))

const view = computed(() => {
  const t = norm(q.value.trim())
  return SECTIONS.map(s => {
    if (!t) return { ...s, matches: null }
    const own = norm(s.title).includes(t) || norm(s.summary).includes(t)
    const facts = (s.facts || []).filter(r => own || hit(r, t))
    const tables = (s.tables || []).map(tb => ({ ...tb, rows: own ? tb.rows : tb.rows.filter(r => hit(r, t)) })).filter(tb => tb.rows.length)
    const possible = (s.possible || []).filter(r => own || hit(r, t))
    const matches = facts.length + tables.reduce((n, tb) => n + tb.rows.length, 0) + possible.length + (own ? 1 : 0)
    return { ...s, facts, tables, possible, matches }
  }).filter(s => s.matches === null || s.matches > 0)
})
const toc = computed(() => GROUPS.map(g => ({ g, items: view.value.filter(s => s.group === g) })).filter(x => x.items.length))
const totals = computed(() => ({
  queried: SECTIONS.reduce((n, s) => n + (s.tables || []).reduce((m, t) => m + t.rows.length, 0), 0),
  possible: SECTIONS.reduce((n, s) => n + (s.possible || []).length, 0),
}))
function go(id) {
  active.value = id
  document.getElementById(`doc-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  history.replaceState(null, '', `#${id}`)
}
const tech = c => /^(GET|POST|\/|\d+\.\d+\.|\.\d|[A-Z][A-Za-z0-9_-]*\d? [A-Z]|WALK|https?:)/.test(c) || /\d+\.\d+\.\d+\.\d+/.test(c)

onMounted(async () => {
  const id = (route.hash || '').slice(1)
  if (id) { await nextTick(); go(id) }
  const obs = new IntersectionObserver(es => {
    const v = es.filter(e => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0]
    if (v) active.value = v.target.id.slice(4)
  }, { rootMargin: '-10% 0px -70% 0px' })
  document.querySelectorAll('.doc-sec').forEach(el => obs.observe(el))
})
</script>

<template>
  <div class="row" style="margin-bottom:14px"><h2 style="margin:0;font-size:20px">Dokumentation</h2>
    <span class="muted small right">Schnittstellen · {{ totals.queried }} Werte/Endpunkte · {{ totals.possible }} weitere Möglichkeiten</span></div>

  <div class="doc-layout">
    <aside class="doc-toc card">
      <input v-model="q" type="search" placeholder="Suchen: OID, Endpunkt, Wert …" style="margin-bottom:8px" />
      <label class="row small" style="gap:6px;margin-bottom:8px"><input v-model="showPossible" type="checkbox" style="width:auto" /> „Möglich, nicht abgefragt" zeigen</label>
      <template v-for="grp in toc" :key="grp.g">
        <div class="toc-group">{{ grp.g }}</div>
        <a v-for="s in grp.items" :key="s.id" :class="{ on: active === s.id }" :href="`#${s.id}`" @click.prevent="go(s.id)">
          {{ s.title }}<span v-if="s.matches" class="badge">{{ s.matches }}</span></a>
      </template>
      <p v-if="!toc.length" class="muted small">Keine Treffer</p>
    </aside>

    <div class="doc-main">
      <section v-for="s in view" :id="`doc-${s.id}`" :key="s.id" class="doc-sec card" style="margin-bottom:16px">
        <div class="row"><h2 style="margin:0;font-size:17px">{{ s.title }}</h2><span class="badge">{{ s.group }}</span>
          <a v-if="s.link" :href="s.link.href" target="_blank" rel="noopener" class="small right">{{ s.link.label }} ↗</a></div>
        <p class="summary">{{ s.summary }}</p>

        <dl v-if="s.facts?.length" class="facts">
          <template v-for="[k, v] in s.facts" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></template>
        </dl>

        <div v-if="s.requirements?.length" class="req">
          <strong class="small">Voraussetzungen</strong>
          <ul><li v-for="r in s.requirements" :key="r">{{ r }}</li></ul>
        </div>

        <div v-for="t in s.tables" :key="t.title" class="doc-table">
          <h3>{{ t.title }}</h3>
          <div style="overflow:auto"><table>
            <thead><tr><th v-for="c in t.cols" :key="c">{{ c }}</th></tr></thead>
            <tr v-for="(r, i) in t.rows" :key="i"><td v-for="(c, j) in r" :key="j" :class="{ mono: j === 1 && tech(c) }">{{ c }}</td></tr>
          </table></div>
        </div>

        <div v-if="showPossible && s.possible?.length" class="doc-table possible">
          <h3>Möglich, aber nicht abgefragt <span class="badge">{{ s.possible.length }}</span></h3>
          <div style="overflow:auto"><table>
            <thead><tr><th>Wert</th><th>Quelle</th><th>Möglicher Nutzen</th></tr></thead>
            <tr v-for="(r, i) in s.possible" :key="i"><td>{{ r[0] }}</td><td :class="{ mono: tech(r[1]) }">{{ r[1] }}</td><td>{{ r[2] }}</td></tr>
          </table></div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.doc-layout { display: grid; grid-template-columns: 250px minmax(0, 1fr); gap: 18px; align-items: start; }
.doc-toc { position: sticky; top: 12px; max-height: calc(100vh - 24px); overflow: auto; display: flex; flex-direction: column; }
.doc-toc input[type=search] { width: 100%; }
.doc-toc a { display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 5px 8px; border-radius: 6px; color: var(--text); text-decoration: none; font-size: 13px; cursor: pointer; }
.doc-toc a:hover { background: var(--surface-2); }
.doc-toc a.on { background: var(--surface-2); color: var(--accent); }
.toc-group { font-size: 11px; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); margin: 12px 0 4px 8px; }
.doc-sec { scroll-margin-top: 12px; }
.summary { margin: 8px 0 14px; line-height: 1.5; max-width: 900px; overflow-wrap: anywhere; }
.facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 18px; margin: 0 0 14px; font-size: 13px; }
.facts dt { color: var(--muted); }
.facts dd { margin: 0; overflow-wrap: anywhere; }
.req { margin-bottom: 14px; font-size: 13px; }
.req ul { margin: 4px 0 0; padding-left: 20px; }
.doc-table { margin-top: 14px; }
.doc-table h3 { font-size: 14px; margin: 0 0 6px; display: flex; gap: 8px; align-items: center; }
.doc-table table { width: 100%; border-collapse: collapse; font-size: 13px; }
.doc-table th, .doc-table td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
.doc-table th { color: var(--muted); font-weight: 600; font-size: 12px; }
.doc-table td.mono { font-size: 12px; word-break: break-word; }
.possible { border-left: 3px solid var(--warn); padding-left: 12px; }
@media (max-width: 900px) {
  .doc-layout { grid-template-columns: minmax(0, 1fr); }
  .doc-toc { position: static; max-height: none; }
  .facts { grid-template-columns: 1fr; }
}
</style>
