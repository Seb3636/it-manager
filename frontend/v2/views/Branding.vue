<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { get, put, del } from '../api'
import { applyBranding, branding, MODULES } from '../../src/branding'
import { store, toast } from '../store'
import Brand from '../../src/components/Brand.vue'

const draft = ref(null)
const saved = ref(null)
const busy = ref('')
const previewTheme = ref(store.theme === 'light' ? 'light' : 'dark')

const PRESETS = ['#3b82f6', '#6366f1', '#8b5cf6', '#ec4899', '#ef4444', '#f97316', '#eab308', '#22c55e', '#14b8a6', '#0ea5e9', '#64748b']
const UPLOADS = {
  logo: { label: 'Logo (hell / Standard)', hint: 'SVG oder PNG mit transparentem Hintergrund.' },
  logo_dark: { label: 'Logo für dunkles Theme', hint: 'Optional, z. B. helle Variante.' },
  favicon: { label: 'Favicon', hint: 'Quadratisch, PNG/SVG/ICO.' },
  login_bg: { label: 'Hintergrundbild Login', hint: 'JPG/WebP, z. B. 1920×1080.' },
}

onMounted(async () => { saved.value = await get('/branding'); draft.value = JSON.parse(JSON.stringify(saved.value)) })
watch(draft, d => { if (d) { Object.assign(branding, d); applyBranding() } }, { deep: true })
onBeforeUnmount(() => { if (saved.value) { Object.assign(branding, saved.value); applyBranding() } })
const dirty = computed(() => draft.value && JSON.stringify(draft.value) !== JSON.stringify(saved.value))

async function save() {
  const { urls, ...data } = draft.value
  try { saved.value = await put('/branding', data); draft.value = JSON.parse(JSON.stringify(saved.value)); toast('Erscheinungsbild gespeichert', 'success') } catch {}
}
function reset() { draft.value = JSON.parse(JSON.stringify(saved.value)) }
function defaults() {
  if (!confirm('Alle Texte, Farben und Optionen auf Standard zurücksetzen? (Hochgeladene Bilder bleiben erhalten)')) return
  Object.assign(draft.value, { name: 'IT-Manager', short_name: 'IT', tagline: '', accent: '#3b82f6', sidebar_bg: '', sidebar_bg_light: '',
    logo_height: 28, show_name: true, radius: 8, font: 'system', default_theme: 'dark', login_title: '', login_subtitle: '',
    login_bg_color: '', footer: '', support_url: '', support_label: 'Support', custom_css: '', hidden_modules: [] })
}
async function upload(kind, e) {
  const file = e.target.files[0]; e.target.value = ''
  if (!file) return
  busy.value = kind
  try {
    const fd = new FormData(); fd.append('file', file)
    const r = await fetch(`/api/branding/upload/${kind}`, { method: 'POST', body: fd, credentials: 'same-origin' })
    const data = await r.json(); if (!r.ok) throw new Error(data.detail)
    saved.value.urls = data.urls; draft.value.urls = data.urls; toast('Hochgeladen', 'success')
  } catch (err) { toast(err.message, 'error', 8000) } finally { busy.value = '' }
}
async function removeFile(kind) { const data = await del(`/branding/upload/${kind}`); saved.value.urls = data.urls; draft.value.urls = data.urls }
function toggleModule(m) { const s = new Set(draft.value.hidden_modules); s.has(m) ? s.delete(m) : s.add(m); draft.value.hidden_modules = [...s] }
</script>

<template>
  <div class="row wrap" style="margin-bottom:16px;gap:10px">
    <h2 style="margin:0;font-size:20px">Erscheinungsbild</h2>
    <span v-if="dirty" class="badge warn">Ungespeichert – Vorschau aktiv</span>
    <div class="right row" style="gap:6px">
      <button class="btn sm ghost" @click="defaults">Standard</button>
      <button class="btn sm ghost" :disabled="!dirty" @click="reset">Verwerfen</button>
      <button class="btn sm" :disabled="!dirty" @click="save">Speichern</button>
    </div>
  </div>

  <div v-if="!draft" class="card"><div class="row" style="justify-content:center;padding:40px"><span class="spin"></span></div></div>

  <div v-else class="brand-grid">
    <div style="display:flex;flex-direction:column;gap:16px">
      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Name & Texte</h3>
        <div class="fg2">
          <label class="field"><span>Anwendungsname</span><input v-model="draft.name" maxlength="60" /></label>
          <label class="field"><span>Kürzel (ohne Logo)</span><input v-model="draft.short_name" maxlength="4" /></label>
          <label class="field" style="grid-column:1/-1"><span>Untertitel (optional)</span><input v-model="draft.tagline" maxlength="80" placeholder="z. B. IT-Hilfe Hansen" /></label>
          <label class="field"><span>Login-Überschrift</span><input v-model="draft.login_title" placeholder="z. B. Willkommen" /></label>
          <label class="field"><span>Login-Hinweistext</span><textarea v-model="draft.login_subtitle" style="min-height:38px"></textarea></label>
          <label class="field" style="grid-column:1/-1"><span>Fußzeile (Sidebar & Login)</span><input v-model="draft.footer" placeholder="© 2026 IT-Hilfe Hansen" /></label>
          <label class="field"><span>Support-Link</span><input v-model="draft.support_url" placeholder="https://… oder mailto:…" /></label>
          <label class="field"><span>Beschriftung Support-Link</span><input v-model="draft.support_label" /></label>
        </div>
      </div>

      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Logos & Bilder</h3>
        <div class="fg2">
          <div v-for="(u, kind) in UPLOADS" :key="kind" style="display:flex;flex-direction:column;gap:6px">
            <strong class="small">{{ u.label }}</strong>
            <div class="row" style="min-height:64px;padding:8px;border:1px dashed var(--border);border-radius:10px;justify-content:center"
              :style="{ background: kind === 'logo' ? '#f5f7fa' : kind === 'logo_dark' ? '#0d1117' : 'var(--surface-2)' }">
              <img v-if="draft.urls[kind]" :src="draft.urls[kind]" style="max-height:64px;max-width:100%;object-fit:contain" />
              <span v-else class="muted small">nicht gesetzt</span>
            </div>
            <div class="row" style="gap:6px">
              <label class="btn sm ghost"><span v-if="busy === kind" class="spin" style="width:12px;height:12px;border-width:2px"></span>Hochladen
                <input type="file" accept="image/png,image/jpeg,image/webp,image/svg+xml,image/x-icon,image/gif" hidden @change="upload(kind, $event)" /></label>
              <button v-if="draft.urls[kind]" class="btn sm ghost" style="color:var(--crit)" @click="removeFile(kind)">Entfernen</button>
            </div>
            <span class="muted small">{{ u.hint }}</span>
          </div>
        </div>
        <div class="fg2" style="margin-top:12px">
          <label class="field"><span>Logo-Höhe: {{ draft.logo_height }} px</span><input v-model.number="draft.logo_height" type="range" min="16" max="80" /></label>
          <label class="row" style="gap:6px;align-self:end"><input v-model="draft.show_name" type="checkbox" style="width:auto" /> Namen neben dem Logo anzeigen</label>
        </div>
      </div>

      <div class="card">
        <h3 style="margin:0 0 10px;font-size:15px">Farben & Stil</h3>
        <div class="field"><span>Akzentfarbe</span>
          <div class="row wrap" style="gap:6px">
            <button v-for="c in PRESETS" :key="c" type="button" :title="c" @click="draft.accent = c"
              :style="{ background: c, width: '26px', height: '26px', padding: 0, borderRadius: '50%', border: draft.accent === c ? '2px solid var(--text)' : '2px solid transparent' }"></button>
            <input v-model="draft.accent" type="color" style="width:44px;height:30px;padding:2px" />
            <input v-model="draft.accent" class="mono" style="width:100px" />
          </div>
        </div>
        <div class="fg2">
          <label class="field"><span>Sidebar-Farbe (dunkel, leer = Standard)</span>
            <div class="row" style="flex-wrap:nowrap;gap:5px"><input v-model="draft.sidebar_bg" type="color" style="width:40px;height:30px;padding:2px" /><input v-model="draft.sidebar_bg" class="mono" placeholder="Standard" /><button class="icon-btn sm" @click="draft.sidebar_bg = ''">✕</button></div></label>
          <label class="field"><span>Sidebar-Farbe (hell)</span>
            <div class="row" style="flex-wrap:nowrap;gap:5px"><input v-model="draft.sidebar_bg_light" type="color" style="width:40px;height:30px;padding:2px" /><input v-model="draft.sidebar_bg_light" class="mono" placeholder="Standard" /><button class="icon-btn sm" @click="draft.sidebar_bg_light = ''">✕</button></div></label>
          <label class="field"><span>Login-Hintergrundfarbe</span>
            <div class="row" style="flex-wrap:nowrap;gap:5px"><input v-model="draft.login_bg_color" type="color" style="width:40px;height:30px;padding:2px" /><input v-model="draft.login_bg_color" class="mono" placeholder="Standard" /><button class="icon-btn sm" @click="draft.login_bg_color = ''">✕</button></div></label>
          <label class="field"><span>Standard-Theme für neue Benutzer</span>
            <select v-model="draft.default_theme"><option value="dark">Dunkel</option><option value="light">Hell</option><option value="auto">Automatisch</option></select></label>
          <label class="field"><span>Schriftart</span>
            <select v-model="draft.font"><option value="system">System</option><option value="segoe">Segoe UI</option><option value="helvetica">Helvetica / Arial</option><option value="serif">Serif</option><option value="mono">Monospace</option></select></label>
          <label class="field"><span>Eckenradius: {{ draft.radius }} px</span><input v-model.number="draft.radius" type="range" min="0" max="16" /></label>
        </div>
      </div>

      <div class="card">
        <h3 style="margin:0 0 6px;font-size:15px">Module</h3>
        <p class="muted small" style="margin:0 0 8px">Ausgeblendete Bereiche verschwinden aus dem Menü. Hintergrundfunktionen laufen weiter.</p>
        <div class="row wrap" style="gap:5px">
          <label v-for="(label, key) in MODULES" :key="key" class="badge link" :class="{ ok: !draft.hidden_modules.includes(key) }" style="cursor:pointer">
            <input type="checkbox" :checked="!draft.hidden_modules.includes(key)" style="display:none" @change="toggleModule(key)" /> {{ label }}</label>
        </div>
      </div>

      <div class="card">
        <h3 style="margin:0 0 6px;font-size:15px">Eigenes CSS</h3>
        <p class="muted small" style="margin:0 0 8px">Variablen: --bg, --bg2, --border, --text, --muted, --accent, --ok, --warn, --crit, --radius, --font.</p>
        <textarea v-model="draft.custom_css" class="code-block" spellcheck="false" style="width:100%;min-height:140px;white-space:pre;overflow:auto"></textarea>
      </div>
    </div>

    <div class="brand-aside" style="position:sticky;top:16px">
      <div class="card">
        <div class="row" style="margin-bottom:10px"><h3 style="margin:0;font-size:15px">Vorschau Login</h3>
          <select v-model="previewTheme" class="right" style="width:auto"><option value="dark">Dunkel</option><option value="light">Hell</option></select></div>
        <div :data-theme="previewTheme" style="border-radius:12px;overflow:hidden;border:1px solid var(--border)">
          <div style="min-height:280px;padding:24px;display:grid;place-items:center" :style="{ background: 'var(--bg)', backgroundColor: draft.login_bg_color || undefined,
            backgroundImage: draft.urls.login_bg ? `url(${draft.urls.login_bg})` : undefined, backgroundSize: 'cover', color: 'var(--text)' }">
            <div class="card" style="max-width:240px;pointer-events:none;width:100%">
              <Brand :theme="previewTheme" :b="draft" style="padding:0 0 10px" />
              <h3 v-if="draft.login_title" style="margin:0 0 2px">{{ draft.login_title }}</h3>
              <p v-if="draft.login_subtitle" class="muted small" style="margin:0 0 10px;white-space:pre-line">{{ draft.login_subtitle }}</p>
              <div style="display:flex;flex-direction:column;gap:8px">
                <input placeholder="Benutzername" /><input placeholder="Passwort" type="password" />
                <button class="btn" style="justify-content:center">Anmelden</button>
              </div>
            </div>
          </div>
          <div v-if="draft.footer" class="small muted" style="text-align:center;padding:6px;background:var(--bg)">{{ draft.footer }}</div>
        </div>
        <p class="muted small" style="margin-top:10px">Sidebar, Browser-Titel und Favicon zeigen die Änderungen bereits live.</p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.brand-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(280px, 400px); align-items: start; gap: 18px; }
.fg2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 560px) { .fg2 { grid-template-columns: 1fr; } }
/* on narrow screens the form + live preview stack instead of squeezing the form to 0 width */
@media (max-width: 760px) {
  .brand-grid { grid-template-columns: 1fr; }
  .brand-aside { position: static !important; }
}
</style>
