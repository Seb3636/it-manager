// Brücke zur Android-App (android/): Die App stellt auf dieser Seite das Objekt CockpitNative bereit.
// Im Browser und in der PWA fehlt es, dann bleibt alles beim bisherigen Weg.
const port = window.CockpitNative
export const native = !!port

let seq = 0
const open = new Map()
if (port) {
  port.onmessage = e => {
    const { id, error, data } = JSON.parse(e.data)
    const p = open.get(id)
    open.delete(id)
    error ? p?.reject(new Error(error)) : p?.resolve(data)
  }
  // Zurück-Taste: zuerst ein offenes Sheet schließen, sonst geht die App eine Seite zurück
  window.cockpitBack = () => {
    const d = [...document.querySelectorAll('dialog[open]')].at(-1)
    d?.dispatchEvent(new Event('cancel', { cancelable: true }))
    return !!d
  }
}

export function call(type, data = {}) {
  if (!port) return Promise.resolve(null)
  return new Promise((resolve, reject) => {
    open.set(++seq, { resolve, reject })
    port.postMessage(JSON.stringify({ id: seq, type, ...data }))
  })
}

/** Farben der Systemleisten an die Seite angleichen: oben Hintergrund, unten der dort liegende Balken. */
export function paintBars(theme, bottomVar) {
  const css = getComputedStyle(document.documentElement)
  const c = v => css.getPropertyValue(v).trim()
  call('bars', { top: c('--bg'), bottom: c(bottomVar), light: theme === 'light' }).catch(() => {})
}
