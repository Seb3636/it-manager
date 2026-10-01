<script setup>
import { computed, onMounted, ref } from 'vue'
import { del, get, post, put } from '../api'
import Modal from './Modal.vue'
import Tag from './Tag.vue'
import { toast } from '../store'
import { loadCatalog } from '../utils'

// Display-only master data: device types and tags
const data = ref({ kinds: [], tags: [], colors: [] })
const kindEdit = ref(null)
const tagEdit = ref(null)
const removeKind = ref(null)
const tagFilter = ref('')

async function load() {
  data.value = await get('/catalog')
  loadCatalog()
}
onMounted(load)

// a few monochrome symbols to pick from (any character can be typed)
const ICONS = ['●', '◆', '■', '▲', '★', '☎', '✆', '⌨', '🖵', '⎙', '◉', '◎', '⌂', '▤', '▦', '⊞', '⇄', '⇆', '⛨', 'ϟ', '☁', '⚙', '✉', '♪', '⏻', '⌚', '⚿', '⛁']
const USAGE = { hosts: 'Hosts', devices: 'Geräte', checks: 'Checks', rules: 'Alarmregeln', routes: 'Benachrichtigungen', jobs: 'Zeitpläne' }

function openKind(k) { kindEdit.value = k ? { ...k } : { key: null, label: '', icon: '●' } }
async function saveKind() {
  const k = kindEdit.value
  k.key ? await put(`/catalog/kinds/${k.key}`, k) : await post('/catalog/kinds', k)
  kindEdit.value = null
  toast('Gespeichert', 'success')
  load()
}
async function resetKind(k) {
  if (!confirm(`Name und Symbol von „${k.label}“ auf Standard zurücksetzen?`)) return
  await del(`/catalog/kinds/${k.key}`)
  load()
}
async function doRemoveKind() {
  const { kind, replace } = removeKind.value
  const r = await del(`/catalog/kinds/${kind.key}?replace=${replace}`)
  removeKind.value = null
  toast(`Gelöscht${r.moved ? ` – ${r.moved} Gerät(e) umgestellt` : ''}`, 'success')
  load()
}

const tags = computed(() => data.value.tags.filter(t => !tagFilter.value || t.name.toLowerCase().includes(tagFilter.value.toLowerCase())))
function openTag(t) { tagEdit.value = t ? { ...t, original: t.name } : { original: null, name: '', color: '', description: '' } }
async function saveTag() {
  const t = tagEdit.value
  if (t.original && t.name !== t.original) {
    const merge = data.value.tags.some(x => x.name === t.name)
    if (!confirm(merge ? `„${t.original}“ mit dem vorhandenen Tag „${t.name}“ zusammenführen?` : `„${t.original}“ überall in „${t.name}“ umbenennen?`)) return
  }
  const r = t.original ? await put(`/catalog/tags/${encodeURIComponent(t.original)}`, t) : await post('/catalog/tags', t)
  tagEdit.value = null
  toast(r.changed ? `Gespeichert – ${r.changed} Einträge angepasst` : 'Gespeichert', 'success')
  load()
}
async function deleteTag(t) {
  if (!confirm(`Tag „${t.name}“ löschen?${t.total ? ` Er wird bei ${t.total} Einträgen entfernt.` : ''}`)) return
  await del(`/catalog/tags/${encodeURIComponent(t.name)}`)
  load()
}
const usageText = t => Object.entries(t.usage).filter(([, n]) => n).map(([k, n]) => `${n} ${USAGE[k]}`).join(' · ') || 'nicht verwendet'
</script>

<template>
  <p class="muted">Einträge, die nur der Anzeige und Ordnung dienen. Änderungen wirken sofort überall.</p>
  <div class="grid g2" style="align-items:start">
    <div class="card">
      <div class="row between mb"><h2 style="margin:0">Gerätetypen</h2><button class="primary sm" @click="openKind()">+ Gerätetyp</button></div>
      <table>
        <thead><tr><th style="width:36px"></th><th>Name</th><th>Geräte</th><th></th></tr></thead>
        <tr v-for="k in data.kinds" :key="k.key">
          <td style="font-size:18px;text-align:center">{{ k.icon }}</td>
          <td><strong>{{ k.label }}</strong> <span v-if="k.builtin" class="badge small">Standard</span><div class="muted small mono">{{ k.key }}</div></td>
          <td class="small">{{ k.count || '–' }}</td>
          <td class="right nowrap"><button class="sm" @click="openKind(k)">Bearbeiten</button>
            <button v-if="k.builtin" class="sm ghost" title="Name/Symbol zurücksetzen" @click="resetKind(k)">↺</button>
            <button v-else class="sm danger" @click="removeKind = { kind: k, replace: 'other' }">✕</button></td>
        </tr>
      </table>
      <p class="hint">Standard-Typen können umbenannt, aber nicht gelöscht werden (sie steuern z.B. Vorschläge beim Netzwerk-Scan).</p>
    </div>

    <div class="card">
      <div class="row between mb"><h2 style="margin:0">Tags</h2>
        <div class="row" style="flex-wrap:nowrap"><input v-model="tagFilter" placeholder="Suchen…" style="width:140px" /><button class="primary sm nowrap" @click="openTag()">+ Tag</button></div></div>
      <table>
        <thead><tr><th>Tag</th><th>Verwendet</th><th></th></tr></thead>
        <tr v-for="t in tags" :key="t.name">
          <td><Tag :name="t.name" /><div v-if="t.description" class="muted small">{{ t.description }}</div></td>
          <td class="small" :class="{ muted: !t.total }">{{ usageText(t) }}</td>
          <td class="right nowrap"><button class="sm" @click="openTag(t)">Bearbeiten</button> <button class="sm danger" @click="deleteTag(t)">✕</button></td>
        </tr>
        <tr v-if="!tags.length"><td colspan="3" class="empty">Keine Tags</td></tr>
      </table>
      <p class="hint">Vorab angelegte Tags erscheinen beim Tippen als Vorschlag, auch wenn sie noch nirgends verwendet werden.
        Umbenennen auf einen vorhandenen Namen führt beide Tags zusammen.</p>
    </div>
  </div>

  <Modal v-if="kindEdit" :title="kindEdit.key ? 'Gerätetyp bearbeiten' : 'Neuer Gerätetyp'" @close="kindEdit = null">
    <form class="form" @submit.prevent="saveKind">
      <label class="field"><span>Name</span><input v-model="kindEdit.label" required placeholder="z.B. Telefon" /></label>
      <label class="field"><span>Symbol</span><input v-model="kindEdit.icon" maxlength="4" style="max-width:90px;font-size:18px;text-align:center" /></label>
      <div class="row" style="gap:4px"><button v-for="i in ICONS" :key="i" type="button" class="sm" :class="{ primary: kindEdit.icon === i }"
        style="font-size:16px;min-width:34px" @click="kindEdit.icon = i">{{ i }}</button></div>
    </form>
    <template #foot><button @click="kindEdit = null">Abbrechen</button><button class="primary" @click="saveKind">Speichern</button></template>
  </Modal>

  <Modal v-if="removeKind" :title="`Gerätetyp „${removeKind.kind.label}“ löschen`" @close="removeKind = null">
    <p v-if="removeKind.kind.count">{{ removeKind.kind.count }} Gerät(e) haben diesen Typ. Sie werden umgestellt auf:</p>
    <p v-else>Der Typ wird von keinem Gerät verwendet.</p>
    <select v-if="removeKind.kind.count" v-model="removeKind.replace">
      <option v-for="k in data.kinds.filter(x => x.key !== removeKind.kind.key)" :key="k.key" :value="k.key">{{ k.icon }} {{ k.label }}</option></select>
    <template #foot><button @click="removeKind = null">Abbrechen</button><button class="danger" @click="doRemoveKind">Löschen</button></template>
  </Modal>

  <Modal v-if="tagEdit" :title="tagEdit.original ? 'Tag bearbeiten' : 'Neuer Tag'" @close="tagEdit = null">
    <form class="form" @submit.prevent="saveTag">
      <label class="field"><span>Name</span><input v-model="tagEdit.name" required /></label>
      <div class="field"><span>Farbe</span>
        <div class="row" style="gap:6px">
          <button v-for="c in data.colors" :key="c" type="button" class="color-dot" :class="{ sel: tagEdit.color === c }"
            :style="{ background: c || 'var(--bg3)' }" :title="c || 'ohne Farbe'" @click="tagEdit.color = c">{{ c ? '' : '∅' }}</button>
          <input v-model="tagEdit.color" type="color" style="width:40px;height:28px;padding:0;border:none;background:none" title="eigene Farbe" />
        </div></div>
      <label class="field"><span>Beschreibung (optional)</span><input v-model="tagEdit.description" placeholder="z.B. Kunde Meier GmbH, Standort Kiel" /></label>
      <div class="small">Vorschau: <span :style="{ display: 'inline-block' }"><span class="tag" :style="tagEdit.color ? { background: `color-mix(in srgb, ${tagEdit.color} 18%, transparent)`, borderColor: `color-mix(in srgb, ${tagEdit.color} 55%, transparent)`, color: 'var(--text)' } : {}">{{ tagEdit.name || 'Tag' }}</span></span></div>
    </form>
    <template #foot><button @click="tagEdit = null">Abbrechen</button><button class="primary" @click="saveTag">Speichern</button></template>
  </Modal>
</template>

<style scoped>
.color-dot { width: 26px; height: 26px; border-radius: 50%; padding: 0; border: 2px solid transparent; font-size: 12px; color: var(--muted); }
.color-dot.sel { border-color: var(--text); }
</style>
