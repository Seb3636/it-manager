<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import { toast } from '../store'
import { loadCatalog } from '../../src/utils'
import Modal from '../components/Modal.vue'

const data = ref({ kinds: [], tags: [], colors: [] })
const loading = ref(true)
const kindEdit = ref(null)
const tagEdit = ref(null)
const removeKind = ref(null)
const tagFilter = ref('')

const ICONS = ['●', '◆', '■', '▲', '★', '☎', '⌨', '⎙', '◉', '◎', '⌂', '▤', '▦', '⊞', '⇄', '⇆', '⛨', 'ϟ', '☁', '⚙', '✉', '⏻', '⌚', '⚿', '⛁']
const USAGE = { hosts: 'Hosts', devices: 'Geräte', checks: 'Checks', rules: 'Alarmregeln', routes: 'Benachrichtigungen', jobs: 'Zeitpläne' }

async function load() { try { data.value = await get('/catalog'); loadCatalog() } finally { loading.value = false } }
onMounted(load)

function openKind(k) { kindEdit.value = k ? { ...k } : { key: null, label: '', icon: '●' } }
async function saveKind() {
  const k = kindEdit.value
  if (!k.label?.trim()) { toast('Name fehlt', 'error'); return }
  try { k.key ? await put(`/catalog/kinds/${k.key}`, k) : await post('/catalog/kinds', k); kindEdit.value = null; toast('Gespeichert', 'success'); load() } catch {}
}
async function resetKind(k) { if (!confirm(`Name und Symbol von „${k.label}“ auf Standard zurücksetzen?`)) return; try { await del(`/catalog/kinds/${k.key}`); load() } catch {} }
async function doRemoveKind() {
  const { kind, replace } = removeKind.value
  try { const r = await del(`/catalog/kinds/${kind.key}?replace=${replace}`); removeKind.value = null; toast(`Gelöscht${r.moved ? ` – ${r.moved} Gerät(e) umgestellt` : ''}`, 'success'); load() } catch {}
}

const tags = computed(() => data.value.tags.filter(t => !tagFilter.value || t.name.toLowerCase().includes(tagFilter.value.toLowerCase())))
function openTag(t) { tagEdit.value = t ? { ...t, original: t.name } : { original: null, name: '', color: '', description: '' } }
async function saveTag() {
  const t = tagEdit.value
  if (!t.name?.trim()) { toast('Name fehlt', 'error'); return }
  if (t.original && t.name !== t.original) {
    const merge = data.value.tags.some(x => x.name === t.name)
    if (!confirm(merge ? `„${t.original}" mit dem vorhandenen Tag „${t.name}" zusammenführen?` : `„${t.original}" überall in „${t.name}" umbenennen?`)) return
  }
  try { const r = t.original ? await put(`/catalog/tags/${encodeURIComponent(t.original)}`, t) : await post('/catalog/tags', t); tagEdit.value = null; toast(r.changed ? `Gespeichert – ${r.changed} Einträge angepasst` : 'Gespeichert', 'success'); load() } catch {}
}
async function deleteTag(t) { if (!confirm(`Tag „${t.name}" löschen?${t.total ? ` Er wird bei ${t.total} Einträgen entfernt.` : ''}`)) return; try { await del(`/catalog/tags/${encodeURIComponent(t.name)}`); load() } catch {} }
const usageText = t => Object.entries(t.usage).filter(([, n]) => n).map(([k, n]) => `${n} ${USAGE[k]}`).join(' · ') || 'nicht verwendet'
const tagStyle = c => c ? { background: `color-mix(in srgb, ${c} 18%, transparent)`, borderColor: `color-mix(in srgb, ${c} 55%, transparent)`, color: 'var(--text)' } : {}
</script>

<template>
  <div style="margin-bottom:14px">
    <h2 style="margin:0;font-size:20px">Listen & Typen</h2>
    <div class="muted small" style="margin-top:2px">Stammdaten für Anzeige und Ordnung – Änderungen wirken sofort überall.</div>
  </div>

  <div v-if="loading" class="card"><div class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div></div>

  <div v-else class="grid" style="grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap:18px; align-items:start">
    <div class="card">
      <div class="row" style="margin-bottom:8px"><h3 style="margin:0;font-size:16px">Gerätetypen</h3><button class="btn sm right" @click="openKind()">+ Gerätetyp</button></div>
      <table class="cat">
        <tr v-for="k in data.kinds" :key="k.key">
          <td style="font-size:18px;text-align:center;width:36px">{{ k.icon }}</td>
          <td><strong>{{ k.label }}</strong> <span v-if="k.builtin" class="badge">Standard</span><div class="muted small mono">{{ k.key }}</div></td>
          <td class="small">{{ k.count || '–' }}</td>
          <td class="right nowrap"><button class="btn sm ghost" @click="openKind(k)">✎</button>
            <button v-if="k.builtin" class="btn sm ghost" title="zurücksetzen" @click="resetKind(k)">↺</button>
            <button v-else class="btn sm ghost" style="color:var(--crit)" @click="removeKind = { kind: k, replace: 'other' }">✕</button></td>
        </tr>
      </table>
      <div class="muted small" style="margin-top:8px">Standard-Typen können umbenannt, aber nicht gelöscht werden.</div>
    </div>

    <div class="card">
      <div class="row" style="margin-bottom:8px;gap:8px"><h3 style="margin:0;font-size:16px">Tags</h3>
        <input v-model="tagFilter" placeholder="Suchen …" class="right" style="width:130px" /><button class="btn sm" @click="openTag()">+ Tag</button></div>
      <table class="cat">
        <tr v-for="t in tags" :key="t.name">
          <td><span class="badge" :style="tagStyle(t.color)">{{ t.name }}</span><div v-if="t.description" class="muted small">{{ t.description }}</div></td>
          <td class="small" :class="{ muted: !t.total }">{{ usageText(t) }}</td>
          <td class="right nowrap"><button class="btn sm ghost" @click="openTag(t)">✎</button> <button class="btn sm ghost" style="color:var(--crit)" @click="deleteTag(t)">✕</button></td>
        </tr>
        <tr v-if="!tags.length"><td colspan="3" class="muted" style="padding:14px">Keine Tags</td></tr>
      </table>
      <div class="muted small" style="margin-top:8px">Vorab angelegte Tags erscheinen beim Tippen als Vorschlag. Umbenennen auf einen vorhandenen Namen führt beide zusammen.</div>
    </div>
  </div>

  <Modal v-if="kindEdit" :title="kindEdit.key ? 'Gerätetyp bearbeiten' : 'Neuer Gerätetyp'" @close="kindEdit = null">
    <label class="field"><span>Name</span><input v-model="kindEdit.label" placeholder="z. B. Telefon" /></label>
    <label class="field"><span>Symbol</span><input v-model="kindEdit.icon" maxlength="4" style="max-width:90px;font-size:18px;text-align:center" /></label>
    <div class="row wrap" style="gap:4px"><button v-for="i in ICONS" :key="i" type="button" class="btn sm ghost" :class="{ '': kindEdit.icon !== i }" :style="kindEdit.icon === i ? 'outline:2px solid var(--accent)' : ''" style="font-size:16px;min-width:34px" @click="kindEdit.icon = i">{{ i }}</button></div>
    <template #foot><button class="btn ghost" @click="kindEdit = null">Abbrechen</button><button class="btn" @click="saveKind">Speichern</button></template>
  </Modal>

  <Modal v-if="removeKind" :title="`Gerätetyp ${removeKind.kind.label} löschen`" @close="removeKind = null">
    <p v-if="removeKind.kind.count">{{ removeKind.kind.count }} Gerät(e) haben diesen Typ. Sie werden umgestellt auf:</p>
    <p v-else>Der Typ wird von keinem Gerät verwendet.</p>
    <select v-if="removeKind.kind.count" v-model="removeKind.replace"><option v-for="k in data.kinds.filter(x => x.key !== removeKind.kind.key)" :key="k.key" :value="k.key">{{ k.icon }} {{ k.label }}</option></select>
    <template #foot><button class="btn ghost" @click="removeKind = null">Abbrechen</button><button class="btn" style="color:var(--crit)" @click="doRemoveKind">Löschen</button></template>
  </Modal>

  <Modal v-if="tagEdit" :title="tagEdit.original ? 'Tag bearbeiten' : 'Neuer Tag'" @close="tagEdit = null">
    <label class="field"><span>Name</span><input v-model="tagEdit.name" /></label>
    <div class="field"><span>Farbe</span>
      <div class="row wrap" style="gap:6px">
        <button v-for="c in data.colors" :key="c" type="button" class="color-dot" :class="{ sel: tagEdit.color === c }" :style="{ background: c || 'var(--surface-2)' }" :title="c || 'ohne Farbe'" @click="tagEdit.color = c">{{ c ? '' : '∅' }}</button>
        <input v-model="tagEdit.color" type="color" style="width:40px;height:28px;padding:0;border:none;background:none" />
      </div></div>
    <label class="field"><span>Beschreibung (optional)</span><input v-model="tagEdit.description" placeholder="z. B. Kunde Meier GmbH" /></label>
    <div class="small">Vorschau: <span class="badge" :style="tagStyle(tagEdit.color)">{{ tagEdit.name || 'Tag' }}</span></div>
    <template #foot><button class="btn ghost" @click="tagEdit = null">Abbrechen</button><button class="btn" @click="saveTag">Speichern</button></template>
  </Modal>
</template>

<style scoped>
table.cat { width: 100%; border-collapse: collapse; }
table.cat td { padding: 7px 6px; border-bottom: 1px solid var(--border); vertical-align: top; }
.color-dot { width: 26px; height: 26px; border-radius: 50%; padding: 0; border: 2px solid transparent; font-size: 12px; color: var(--muted); cursor: pointer; }
.color-dot.sel { border-color: var(--text); }
</style>
