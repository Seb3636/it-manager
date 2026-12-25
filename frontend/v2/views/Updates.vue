<script setup>
// Selbst-Update des IT-Managers: Version prüfen, installieren (mit Pre-Update-Backup), Backups herunterladen.
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { post, ApiError } from '../api'
import { toast } from '../store'
import { ago, dt } from '../../src/utils'
import { loadUpdateStatus, markUpdateStarted, setUpdateDoneHandler, upd, updRunning as running } from '../update'

const st = computed(() => upd.st)
const loading = ref(true)
const checking = ref(false)
const starting = ref(false)
const sizeKB = n => (n ? `${(n / 1024 / 1024).toFixed(1)} MB` : '–')

const reload = () => location.reload()
onMounted(async () => {
  setUpdateDoneHandler(reload)
  if (upd.needReload) return reload()  // Update wurde fertig, während eine andere Seite offen war
  await loadUpdateStatus({ silent: false })
  loading.value = false
  // Stand älter als eine Minute oder noch von vor dem letzten Update: gleich selbst prüfen
  const at = st.value?.last_check?.at
  if (st.value && !running.value && (st.value.check_stale || !at || Date.now() - new Date(at) > 60000)) {
    checking.value = true
    try { await post('/update/check', {}, { silent: true }); await loadUpdateStatus() } catch {} finally { checking.value = false }
  }
})
onUnmounted(() => setUpdateDoneHandler(null))

async function check() {
  checking.value = true
  try {
    const r = await post('/update/check')
    toast(r.available ? 'Update verfügbar!' : r.ok && r.current === 'unknown' ? 'Installierte Version unbekannt – bitte einmal aktualisieren' : (r.ok ? 'IT-Manager ist aktuell' : `Check fehlgeschlagen: ${r.error || ''}`),
      r.available ? 'warn' : (r.ok ? 'success' : 'error'))
    await loadUpdateStatus()
  } catch {} finally { checking.value = false }
}

async function start(force = false) {
  if (!force && !confirm('Update jetzt installieren?\n\nEs wird zuerst ein Komplett-Backup erstellt, dann die neueste Version gezogen, gebaut und der Container neu gestartet. Die Oberfläche ist dabei kurz nicht erreichbar.'))
    return
  starting.value = true
  try {
    await post(`/update/start${force ? '?force=1' : ''}`)
    markUpdateStarted()
    toast('Update gestartet – Backup läuft, danach Neustart.', 'success')
    await loadUpdateStatus()
  } catch (e) {
    loadUpdateStatus()  // auch nach einem Fehler: evtl. läuft bereits ein Vorgang
    if (e instanceof ApiError && /laufende|erzwingen/i.test(e.message)) {
      if (confirm(`${e.message}\n\nTrotzdem starten?`)) return start(true)
    }
  } finally { starting.value = false }
}
</script>

<template>
  <div style="margin-bottom:16px">
    <h2 style="margin:0;font-size:20px">Update</h2>
    <div class="muted small" style="margin-top:2px;max-width:80ch">Neueste Version aus dem Repository ziehen und installieren. Vor jedem Update wird automatisch ein Komplett-Backup erstellt, das hier heruntergeladen werden kann. Danach lädt die Seite neu und meldet das Ergebnis.</div>
  </div>

  <div v-if="loading" class="grid cards"><div v-for="i in 2" :key="i" class="skeleton" style="height:140px"></div></div>

  <template v-else-if="st">
    <div v-if="upd.result" class="card" role="status" style="margin-bottom:18px;font-weight:600"
      :style="{ borderColor: upd.result.ok ? 'var(--ok)' : 'var(--crit)' }">{{ upd.result.text }}</div>
    <div class="card" style="margin-bottom:18px">
      <div class="row" style="align-items:flex-start;gap:16px;flex-wrap:wrap">
        <div class="grow" style="min-width:260px">
          <div class="row" style="gap:10px;align-items:center;margin-bottom:6px">
            <h3 style="margin:0;font-size:16px">Version</h3>
            <span v-if="running" class="badge warn">Update läuft …</span>
            <span v-else-if="checking" class="badge">wird geprüft …</span>
            <span v-else-if="st.available" class="badge warn">Update verfügbar</span>
            <span v-else-if="st.current.known && !st.check_stale" class="badge ok">aktuell</span>
          </div>
          <div class="small">Installiert: <code class="mono">{{ st.current.short }}</code>
            <span v-if="st.current.build_time" class="muted"> · gebaut {{ dt(st.current.build_time) }}</span></div>
          <div class="small" style="margin-top:4px">Neueste (<code class="mono">{{ st.branch }}</code>):
            <template v-if="st.latest"><code class="mono">{{ st.latest.short }}</code> – {{ st.latest.message }}
              <span class="muted">· {{ dt(st.latest.date) }}</span></template>
            <span v-else class="muted">unbekannt</span></div>
          <div class="meta muted" style="margin-top:6px">
            Repo: {{ st.repo }}<template v-if="st.last_check?.at"> · zuletzt geprüft {{ ago(st.last_check.at) }}</template>
            <template v-if="st.last_check?.error"> · <span style="color:var(--crit)">Fehler: {{ st.last_check.error }}</span></template>
          </div>
          <div v-if="!st.current.known" class="meta" style="color:var(--warn);margin-top:6px">
            Aktuelle Version nicht ermittelbar (Image ohne Versionsstempel) – bitte einmal über diese Funktion aktualisieren.
          </div>
        </div>
        <div class="row" style="gap:8px">
          <button class="btn ghost" :disabled="checking || running" @click="check">{{ checking ? 'Prüfe …' : 'Jetzt prüfen' }}</button>
          <button class="btn primary" :disabled="starting || running || checking || (st.current.known && !st.available)" @click="start(false)">
            {{ running ? 'Läuft …' : 'Update installieren' }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="st.update?.state" class="card" style="margin-bottom:18px">
      <div class="row" style="align-items:center;gap:10px;margin-bottom:8px">
        <h3 style="margin:0;font-size:16px">Letzter Update-Vorgang</h3>
        <span class="badge" :class="st.update.state === 'done' ? 'ok' : st.update.state === 'failed' ? 'crit' : 'warn'">
          {{ { backup: 'Backup läuft', running: 'läuft …', done: 'erfolgreich', failed: 'fehlgeschlagen' }[st.update.state] || st.update.state }}
        </span>
        <span v-if="running" class="spin" style="width:16px;height:16px;border-width:2px"></span>
      </div>
      <div class="meta muted" style="margin-bottom:8px">
        <template v-if="st.update.started">gestartet {{ dt(st.update.started) }}</template>
        <template v-if="st.update.finished"> · beendet {{ dt(st.update.finished) }}</template>
        <template v-if="st.update.commit && st.update.commit !== 'unknown'"> · neu: <code class="mono">{{ st.update.commit.slice(0,10) }}</code></template>
      </div>
      <div v-if="st.update.state === 'failed' && st.update.error" class="small" style="color:var(--crit);margin-bottom:8px">{{ st.update.error }}</div>
      <pre v-if="st.log" class="code-block" style="max-height:320px;white-space:pre-wrap;overflow:auto;margin:0">{{ st.log }}</pre>
      <div v-if="running" class="meta muted" style="margin-top:8px">Der Container wird gleich neu gestartet – die Seite lädt sich danach selbst neu und meldet das Ergebnis.</div>
    </div>

    <div class="card">
      <h3 style="margin:0 0 10px;font-size:16px">Pre-Update-Backups</h3>
      <div class="list">
        <div v-for="b in st.backups" :key="b.name" class="list-row" style="padding:9px 2px">
          <div class="grow" style="min-width:0">
            <div class="ellipsis mono small">{{ b.name }}</div>
            <div class="meta muted">{{ dt(b.created) }} · {{ sizeKB(b.size) }}</div>
          </div>
          <a class="btn sm ghost" :href="`/api/update/backups/${b.name}`">Herunterladen</a>
        </div>
        <div v-if="!st.backups.length" class="empty" style="padding:24px">Noch keine Backups (werden vor dem ersten Update erstellt)</div>
      </div>
      <div class="meta muted" style="margin-top:10px">Unverschlüsseltes Voll-Archiv von <code>/data</code> (Datenbank, Schlüssel, Zertifikate, Branding). Nur über den Admin-Login erreichbar.</div>
    </div>
  </template>
</template>
