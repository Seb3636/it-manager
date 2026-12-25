<script>
// Einheitlicher Strich-Icon-Satz für die Seitenleiste (Lucide-Stil).
// Über h() gerendert, damit die SVG-Kindelemente im korrekten SVG-Namespace landen
// (v-html würde sie im HTML-Namespace erzeugen und nicht darstellen).
import { h } from 'vue'

const ICONS = {
  // Übersicht
  grid: [
    ['rect', { x: 3, y: 3, width: 7, height: 7, rx: 1 }],
    ['rect', { x: 14, y: 3, width: 7, height: 7, rx: 1 }],
    ['rect', { x: 14, y: 14, width: 7, height: 7, rx: 1 }],
    ['rect', { x: 3, y: 14, width: 7, height: 7, rx: 1 }],
  ],
  // RSS
  rss: [
    ['path', { d: 'M4 11a9 9 0 0 1 9 9' }],
    ['path', { d: 'M4 4a16 16 0 0 1 16 16' }],
    ['circle', { cx: 5, cy: 19, r: 1 }],
  ],
  // Kunden (Gebäude)
  building: [
    ['path', { d: 'M3 21h18' }],
    ['path', { d: 'M6 21V4a1 1 0 0 1 1-1h7a1 1 0 0 1 1 1v17' }],
    ['path', { d: 'M15 21V8h3a1 1 0 0 1 1 1v12' }],
    ['path', { d: 'M9 7h2M9 11h2M9 15h2' }],
  ],
  // Dokumente
  file: [
    ['path', { d: 'M14 3v4a1 1 0 0 0 1 1h4' }],
    ['path', { d: 'M17 21H7a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h7l5 5v11a2 2 0 0 1-2 2Z' }],
    ['path', { d: 'M9 13h6M9 17h6' }],
  ],
  // Hosts (Monitor)
  monitor: [
    ['rect', { x: 3, y: 4, width: 18, height: 12, rx: 2 }],
    ['path', { d: 'M8 20h8M12 16v4' }],
  ],
  // Netzwerkgeräte
  network: [
    ['rect', { x: 9, y: 3, width: 6, height: 6, rx: 1 }],
    ['rect', { x: 3, y: 15, width: 6, height: 6, rx: 1 }],
    ['rect', { x: 15, y: 15, width: 6, height: 6, rx: 1 }],
    ['path', { d: 'M12 9v3M6 15v-3h12v3' }],
  ],
  // Virtueller Browser (Globus)
  globe: [
    ['circle', { cx: 12, cy: 12, r: 9 }],
    ['path', { d: 'M3 12h18' }],
    ['path', { d: 'M12 3c2.5 2.6 2.5 15.4 0 18M12 3c-2.5 2.6-2.5 15.4 0 18' }],
  ],
  // Zertifikate (Siegel/Band)
  certificate: [
    ['circle', { cx: 12, cy: 9, r: 6 }],
    ['path', { d: 'M8.5 13.6 7 21l5-2.6L17 21l-1.5-7.4' }],
    ['path', { d: 'm9.5 9 1.7 1.7L15 7' }],
  ],
  // Alarme (Warndreieck)
  alert: [
    ['path', { d: 'M10.3 4 2.7 17a1.5 1.5 0 0 0 1.3 2.3h16a1.5 1.5 0 0 0 1.3-2.3L13.7 4a1.5 1.5 0 0 0-2.6 0Z' }],
    ['path', { d: 'M12 9v4M12 17h.01' }],
  ],
  // Tickets
  ticket: [
    ['path', { d: 'M3 8a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v2a2 2 0 0 0 0 4v2a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-2a2 2 0 0 0 0-4Z' }],
    ['path', { d: 'M15 6v12' }],
  ],
  // Checks (Prüfliste)
  checks: [
    ['path', { d: 'M11 6h9M11 12h9M11 18h9' }],
    ['path', { d: 'm3.5 6 1.2 1.2L7 5M3.5 12l1.2 1.2L7 11M3.5 18l1.2 1.2L7 17' }],
  ],
  // Web-Sicherheit (Schild)
  shield: [
    ['path', { d: 'M12 3 5 6v5c0 4.5 3 7.6 7 9 4-1.4 7-4.5 7-9V6l-7-3Z' }],
  ],
  // Datenleck-Überwachung (offenes Schloss)
  unlock: [
    ['rect', { x: 5, y: 11, width: 14, height: 10, rx: 2 }],
    ['path', { d: 'M8 11V7a4 4 0 0 1 7.6-1.7' }],
    ['path', { d: 'M12 15v2' }],
  ],
  // Benachrichtigungen (E-Mail)
  mail: [
    ['rect', { x: 3, y: 5, width: 18, height: 14, rx: 2 }],
    ['path', { d: 'm3.5 7 8.5 6 8.5-6' }],
  ],
  // Mitteilungen (Sprechblase)
  message: [
    ['path', { d: 'M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2Z' }],
  ],
  // Skripte (Code)
  code: [
    ['path', { d: 'm8 8-4 4 4 4M16 8l4 4-4 4M14 5l-4 14' }],
  ],
  // Zeitpläne (Uhr)
  clock: [
    ['circle', { cx: 12, cy: 12, r: 9 }],
    ['path', { d: 'M12 7v5l3.5 2' }],
  ],
  // Ausführungen (Play)
  play: [
    ['circle', { cx: 12, cy: 12, r: 9 }],
    ['path', { d: 'M10 8.5 16 12l-6 3.5Z' }],
  ],
  // Backups (Datenbank)
  database: [
    ['ellipse', { cx: 12, cy: 5, rx: 8, ry: 3 }],
    ['path', { d: 'M4 5v6c0 1.7 3.6 3 8 3s8-1.3 8-3V5' }],
    ['path', { d: 'M4 11v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6' }],
  ],
  // Benutzer
  users: [
    ['circle', { cx: 9, cy: 8, r: 3.5 }],
    ['path', { d: 'M2.5 20a6.5 6.5 0 0 1 13 0' }],
    ['path', { d: 'M15 4.6a3.5 3.5 0 0 1 0 6.8' }],
    ['path', { d: 'M16.8 20a6.5 6.5 0 0 0-1.3-4' }],
  ],
  // Einstellungen (Schieberegler)
  gear: [
    ['path', { d: 'M4 6h8M16 6h4' }],
    ['circle', { cx: 14, cy: 6, r: 2 }],
    ['path', { d: 'M4 12h4M12 12h8' }],
    ['circle', { cx: 10, cy: 12, r: 2 }],
    ['path', { d: 'M4 18h8M16 18h4' }],
    ['circle', { cx: 14, cy: 18, r: 2 }],
  ],
  // Audit-Log (Klemmbrett)
  clipboard: [
    ['rect', { x: 5, y: 4, width: 14, height: 17, rx: 2 }],
    ['path', { d: 'M9 4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v1a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1Z' }],
    ['path', { d: 'M9 11h6M9 15h4' }],
  ],
  // Abmelden
  logout: [
    ['path', { d: 'M9 21H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3' }],
    ['path', { d: 'M16 16l4-4-4-4M20 12H9' }],
  ],
  // Hell/Dunkel
  theme: [
    ['circle', { cx: 12, cy: 12, r: 8 }],
    ['path', { d: 'M12 4a8 8 0 0 0 0 16Z', fill: 'currentColor', stroke: 'none' }],
  ],
  // Docker (gestapelte Container-Boxen auf der Welle)
  docker: [
    ['rect', { x: 3, y: 10, width: 3.2, height: 3.2, rx: 0.5 }],
    ['rect', { x: 7, y: 10, width: 3.2, height: 3.2, rx: 0.5 }],
    ['rect', { x: 11, y: 10, width: 3.2, height: 3.2, rx: 0.5 }],
    ['rect', { x: 7, y: 6, width: 3.2, height: 3.2, rx: 0.5 }],
    ['path', { d: 'M15 11.6h4.2a2.2 2.2 0 0 0 1.8-1' }],
    ['path', { d: 'M2 15c1.6 1 3.4 1.5 5.6 1.5 5 0 8.6-2.3 10-6.4' }],
  ],
  // Klassische Oberfläche (externer Link)
  classic: [
    ['path', { d: 'M14 4h6v6' }],
    ['path', { d: 'M20 4 11 13' }],
    ['path', { d: 'M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4' }],
  ],
}

const SVG = {
  viewBox: '0 0 24 24', width: '1em', height: '1em', fill: 'none',
  stroke: 'currentColor', 'stroke-width': 1.75, 'stroke-linecap': 'round',
  'stroke-linejoin': 'round', 'aria-hidden': 'true',
}

export default {
  name: 'Icon',
  props: { name: { type: String, required: true } },
  render() {
    const spec = ICONS[this.name] || []
    return h('svg', SVG, spec.map(([tag, attrs]) => h(tag, attrs)))
  },
}
</script>
