// Gemeinsamer Stand des Selbst-Updates für Banner (App.vue) und Update-Seite.
// Solange ein Update läuft, wird überall weiter abgefragt – auch über den Neustart des Servers hinweg.
import { computed, reactive } from 'vue'
import { get } from './api'
import { toast } from './store'

const FLAG = 'itm-update-running'  // überlebt das Neuladen der Seite, damit das Ergebnis danach gemeldet wird
const flag = {
  get: () => { try { return sessionStorage.getItem(FLAG) } catch { return null } },
  set: () => { try { sessionStorage.setItem(FLAG, '1') } catch {} },
  clear: () => { try { sessionStorage.removeItem(FLAG) } catch {} },
}

export const upd = reactive({
  st: null,
  needReload: false,  // Update fertig, dieser Tab zeigt noch die alte Oberfläche
  result: null,       // { ok, text } – Ergebnis des gerade beendeten Vorgangs
})
export const updRunning = computed(() => ['backup', 'running'].includes(upd.st?.update?.state))

let timer = null
let seenRunning = false  // Vorgang lief schon, während dieser Tab offen war
let onDone = null        // die Update-Seite lädt nach Erfolg selbst neu, andere Seiten nur auf Klick

/** nach dem Start aufrufen: auch ein Vorgang, der schon vor der ersten Abfrage endet, wird dann gemeldet */
export function markUpdateStarted() {
  seenRunning = true
  upd.result = null
  flag.set()
}

export function setUpdateDoneHandler(fn) { onDone = fn }

export async function loadUpdateStatus({ silent = true } = {}) {
  clearTimeout(timer)
  try {
    upd.st = await get('/update/status', { silent })
    evaluate()
  } catch { /* Server startet gerade neu – unten wird weiter abgefragt */ }
  clearTimeout(timer)
  if (updRunning.value) timer = setTimeout(loadUpdateStatus, 3000)
}

function evaluate() {
  const u = upd.st.update || {}
  if (updRunning.value) {
    seenRunning = true
    upd.result = null
    upd.needReload = false
    flag.set()
    return
  }
  if (!flag.get() || !['done', 'failed'].includes(u.state)) return
  if (u.state === 'done' && seenRunning) {
    // Markierung bleibt stehen: gemeldet wird nach dem Neuladen, dann mit der neuen Oberfläche
    seenRunning = false
    upd.needReload = true
    onDone?.()
    return
  }
  if (upd.needReload) return
  seenRunning = false
  flag.clear()
  const cur = upd.st.current
  if (u.state === 'failed') {
    upd.result = { ok: false, text: `Update fehlgeschlagen. ${u.error || 'Einzelheiten stehen im Protokoll.'}` }
  } else if (cur.known && u.commit && u.commit !== 'unknown' && u.commit !== cur.commit) {
    upd.result = { ok: false, text: `Update durchgelaufen, aber es läuft noch Version ${cur.short} statt ${u.commit.slice(0, 10)}. Einzelheiten stehen im Protokoll.` }
  } else {
    upd.result = { ok: true, text: `Update abgeschlossen. Version ${cur.short} läuft jetzt.` }
  }
  toast(upd.result.text, upd.result.ok ? 'success' : 'error', 10000)
}

export function resetUpdate() {
  clearTimeout(timer)
  upd.st = null
}
