<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, put, del } from '../api'
import { applyBranding, branding, FONTS, MODULES } from '../branding'
import Brand from '../components/Brand.vue'
import { store, toast } from '../store'

const draft = ref(null)
const saved = ref(null)
const busy = ref('')
const previewTheme = ref(store.theme)

const PRESETS = ['#3b82f6', '#6366f1', '#8b5cf6', '#ec4899', '#ef4444', '#f97316', '#eab308', '#22c55e', '#14b8a6', '#0ea5e9', '#64748b']
const UPLOADS = {
  logo: { label: 'Logo (hell / Standard)', hint: 'Für helles Theme bzw. für beide, wenn kein dunkles Logo gesetzt ist. SVG oder PNG mit transparentem Hintergrund.' },
  logo_dark: { label: 'Logo für dunkles Theme', hint: 'Optional, z.B. helle Schrift-Variante.' },
  favicon: { label: 'Favicon', hint: 'Quadratisch, PNG/SVG/ICO, z.B. 64×64.' },
  login_bg: { label: 'Hintergrundbild Login', hint: 'JPG/WebP, z.B. 1920×1080.' },
}

onMounted(async () => {
  saved.value = await get('/branding')
  draft.value = JSON.parse(JSON.stringify(saved.value))
})
// live preview across the whole app while editing
watch(draft, d => { if (d) { Object.assign(branding, d); applyBranding() } }, { deep: true })
onBeforeUnmount(() => { if (saved.value) { Object.assign(branding, saved.value); applyBranding() } })

const dirty = computed(() => draft.value && JSON.stringify(draft.value) !== JSON.stringify(saved.value))

async function save() {
  const { urls, ...data } = draft.value
  saved.value = await put('/branding', data)
  draft.value = JSON.parse(JSON.stringify(saved.value))
  toast('Erscheinungsbild gespeichert', 'success')
}
function reset() { draft.value = JSON.parse(JSON.stringify(saved.value)) }
function defaults() {
  if (!confirm('Alle Texte, Farben und Optionen auf Standard zurücksetzen? (Hochgeladene Bilder bleiben erhalten)')) return
  Object.assign(draft.value, { name: 'IT-Manager', short_name: 'IT', tagline: '', accent: '#3b82f6', sidebar_bg: '', sidebar_bg_light: '',
    logo_height: 28, show_name: true, radius: 8, font: 'system', default_theme: 'dark', login_title: '', login_subtitle: '',
    login_bg_color: '', footer: '', support_url: '', support_label: 'Support', custom_css: '', hidden_modules: [] })
}

async function upload(kind, e) {
  const file = e.target.files[0]
  e.target.value = ''
  if (!file) return
  busy.value = kind
  try {
    const fd = new FormData()
    fd.append('file', file)
    const r = await fetch(`/api/branding/upload/${kind}`, { method: 'POST', body: fd, credentials: 'same-origin' })
    const data = await r.json()
    if (!r.ok) throw new Error(data.detail)
    saved.value.urls = data.urls
    draft.value.urls = data.urls
    toast('Hochgeladen', 'success')
  } catch (err) {
    toast(err.message, 'error', 8000)
  } finally { busy.value = '' }
}
async function removeFile(kind) {
  const data = await del(`/branding/upload/${kind}`)
  saved.value.urls = data.urls
  draft.value.urls = data.urls
}
function toggleModule(m) {
  const s = new Set(draft.value.hidden_modules)
  s.has(m) ? s.delete(m) : s.add(m)
  draft.value.hidden_modules = [...s]
}
</script>

<template>
  <div class="page-head">
    <h1>Erscheinungsbild</h1>
    <span v-if="dirty" class="badge warn">Ungespeicherte Änderungen – Vorschau aktiv</span>
    <div class="spacer"></div>
    <button @click="defaults">Standard</button>
    <button :disabled="!dirty" @click="reset">Verwerfen</button>
    <button class="primary" :disabled="!dirty" @click="save">Speichern</button>
  </div>

  <div v-if="draft" class="grid" style="grid-template-columns: minmax(0, 1fr) minmax(300px, 420px); align-items: start">
    <div class="col" style="gap:16px">
      <div class="card">
        <h2>Name &amp; Texte</h2>
        <div class="form two">
          <label class="field"><span>Anwendungsname</span><input v-model="draft.name" maxlength="60" /></label>
          <label class="field"><span>Kürzel (ohne Logo)</span><input v-model="draft.short_name" maxlength="4" /></label>
          <label class="field full"><span>Untertitel unter dem Namen (optional)</span><input v-model="draft.tagline" maxlength="80" placeholder="z.B. IT-Hilfe Hansen" /></label>
          <label class="field"><span>Login-Überschrift</span><input v-model="draft.login_title" placeholder="z.B. Willkommen" /></label>
          <label class="field"><span>Login-Hinweistext</span><textarea v-model="draft.login_subtitle" style="min-height:38px" placeholder="z.B. Nur für autorisierte Mitarbeiter"></textarea></label>
          <label class="field full"><span>Fußzeile (Sidebar &amp; Login)</span><input v-model="draft.footer" placeholder="© 2026 IT-Hilfe Hansen" /></label>
          <label class="field"><span>Support-Link</span><input v-model="draft.support_url" placeholder="https://… oder mailto:…" /></label>
          <label class="field"><span>Beschriftung Support-Link</span><input v-model="draft.support_label" /></label>
        </div>
      </div>

      <div class="card">
        <h2>Logos &amp; Bilder</h2>
        <div class="grid g2">
          <div v-for="(u, kind) in UPLOADS" :key="kind" class="col" style="gap:6px">
            <strong class="small">{{ u.label }}</strong>
            <div class="row" style="min-height:64px;padding:8px;border:1px dashed var(--border);border-radius:var(--radius);justify-content:center"
              :style="{ background: kind === 'logo' ? '#f5f7fa' : kind === 'logo_dark' ? '#0d1117' : 'var(--bg)' }">
              <img v-if="draft.urls[kind]" :src="draft.urls[kind]" style="max-height:64px;max-width:100%;object-fit:contain" />
              <span v-else class="muted small">nicht gesetzt</span>
            </div>
            <div class="row">
              <label class="btn sm" style="padding:3px 8px;font-size:12px"><span v-if="busy === kind" class="spin"></span>Hochladen
                <input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml,image/x-icon,image/gif" hidden @change="upload(kind, $event)" /></label>
              <button v-if="draft.urls[kind]" class="sm danger" @click="removeFile(kind)">Entfernen</button>
            </div>
            <span class="hint">{{ u.hint }}</span>
          </div>
        </div>
        <div class="form two mt">
          <label class="field"><span>Logo-Höhe: {{ draft.logo_height }} px</span><input v-model.number="draft.logo_height" type="range" min="16" max="80" /></label>
          <label class="check" style="align-self:end"><input v-model="draft.show_name" type="checkbox" /> Namen neben dem Logo anzeigen</label>
        </div>
      </div>

      <div class="card">
        <h2>Farben &amp; Stil</h2>
        <div class="form two">
          <div class="field full"><span>Akzentfarbe</span>
            <div class="row">
              <button v-for="c in PRESETS" :key="c" type="button" :title="c" @click="draft.accent = c"
                :style="{ background: c, width: '26px', height: '26px', padding: 0, borderRadius: '50%', border: draft.accent === c ? '2px solid var(--text)' : '2px solid transparent' }"></button>
              <input v-model="draft.accent" type="color" style="width:44px;height:30px;padding:2px" />
              <input v-model="draft.accent" class="mono" style="width:100px" />
            </div>
          </div>
          <label class="field"><span>Sidebar-Farbe (dunkles Theme, leer = Standard)</span>
            <div class="row" style="flex-wrap:nowrap"><input v-model="draft.sidebar_bg" type="color" style="width:44px;height:30px;padding:2px" />
              <input v-model="draft.sidebar_bg" class="mono" placeholder="Standard" /><button class="sm ghost" @click="draft.sidebar_bg = ''">✕</button></div></label>
          <label class="field"><span>Sidebar-Farbe (helles Theme)</span>
            <div class="row" style="flex-wrap:nowrap"><input v-model="draft.sidebar_bg_light" type="color" style="width:44px;height:30px;padding:2px" />
              <input v-model="draft.sidebar_bg_light" class="mono" placeholder="Standard" /><button class="sm ghost" @click="draft.sidebar_bg_light = ''">✕</button></div></label>
          <label class="field"><span>Login-Hintergrundfarbe</span>
            <div class="row" style="flex-wrap:nowrap"><input v-model="draft.login_bg_color" type="color" style="width:44px;height:30px;padding:2px" />
              <input v-model="draft.login_bg_color" class="mono" placeholder="Standard" /><button class="sm ghost" @click="draft.login_bg_color = ''">✕</button></div></label>
          <label class="field"><span>Standard-Theme für neue Benutzer</span>
            <select v-model="draft.default_theme"><option value="dark">Dunkel</option><option value="light">Hell</option><option value="auto">Automatisch (Systemeinstellung)</option></select></label>
          <label class="field"><span>Schriftart</span>
            <select v-model="draft.font"><option value="system">System</option><option value="segoe">Segoe UI</option><option value="helvetica">Helvetica / Arial</option><option value="serif">Serif</option><option value="mono">Monospace</option></select></label>
          <label class="field"><span>Eckenradius: {{ draft.radius }} px</span><input v-model.number="draft.radius" type="range" min="0" max="16" /></label>
        </div>
      </div>

      <div class="card">
        <h2>Module</h2>
        <p class="muted small">Ausgeblendete Bereiche verschwinden aus dem Menü. Funktionen im Hintergrund (z.B. Zertifikatserneuerung) laufen weiter.</p>
        <div class="row">
          <label v-for="(label, key) in MODULES" :key="key" class="check badge">
            <input type="checkbox" :checked="!draft.hidden_modules.includes(key)" @change="toggleModule(key)" /> {{ label }}
          </label>
        </div>
      </div>

      <div class="card">
        <h2>Eigenes CSS</h2>
        <p class="muted small">Für Feinschliff, z.B. <code>:root { --bg: #0b0f14; }</code> oder <code>.sidebar { border-right: 3px solid var(--accent) }</code>. Verfügbare Variablen: --bg, --bg2, --bg3, --border, --text, --muted, --accent, --ok, --warn, --crit, --radius, --font, --sidebar.</p>
        <textarea v-model="draft.custom_css" class="code" style="min-height:160px" spellcheck="false"></textarea>
      </div>
    </div>

    <div class="col" style="gap:16px;position:sticky;top:16px">
      <div class="card">
        <div class="row between mb"><h2 style="margin:0">Vorschau Login</h2>
          <select v-model="previewTheme" style="width:auto"><option value="dark">Dunkel</option><option value="light">Hell</option></select></div>
        <div :data-theme="previewTheme" style="border-radius:var(--radius);overflow:hidden;border:1px solid var(--border)">
          <div class="login-wrap" style="min-height:300px;padding:24px" :style="{
            background: 'var(--bg)', backgroundColor: draft.login_bg_color || undefined,
            backgroundImage: draft.urls.login_bg ? `url(${draft.urls.login_bg})` : undefined, backgroundSize: 'cover', color: 'var(--text)' }">
            <div class="card login" style="max-width:260px;pointer-events:none">
              <Brand :theme="previewTheme" :b="draft" style="padding:0 0 10px" />
              <h3 v-if="draft.login_title" style="margin:0 0 2px">{{ draft.login_title }}</h3>
              <p v-if="draft.login_subtitle" class="muted small" style="margin:0 0 10px;white-space:pre-line">{{ draft.login_subtitle }}</p>
              <div class="form" style="gap:8px">
                <input placeholder="Benutzername" /><input placeholder="Passwort" type="password" />
                <button class="primary" style="justify-content:center">Anmelden</button>
              </div>
            </div>
          </div>
          <div v-if="draft.footer" class="small muted" style="text-align:center;padding:6px;background:var(--bg)">{{ draft.footer }}</div>
        </div>
      </div>
      <div class="card">
        <h2>Vorschau Elemente</h2>
        <div class="col">
          <div class="row"><button class="primary">Primär</button><button>Sekundär</button><button class="danger">Löschen</button></div>
          <div class="row"><span class="badge ok">Online</span><span class="badge warn">Warnung</span><span class="badge crit">Fehler</span><span class="badge running">Läuft</span></div>
          <div class="bar"><div style="width:62%"></div></div>
          <div class="tabs" style="margin:0"><button class="active">Aktiv</button><button>Tab</button></div>
          <p class="hint">Die komplette Oberfläche (Sidebar, Browser-Titel, Favicon) zeigt die Änderungen bereits live.</p>
        </div>
      </div>
    </div>
  </div>
  <div v-else class="empty"><span class="spin"></span></div>
</template>
