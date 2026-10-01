import { reactive } from 'vue'

export const FONTS = {
  system: 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  segoe: '"Segoe UI", Tahoma, Geneva, Verdana, sans-serif',
  helvetica: '"Helvetica Neue", Helvetica, Arial, sans-serif',
  serif: 'Georgia, "Times New Roman", serif',
  mono: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
}

export const MODULES = {
  alerts: 'Überwachung (Alarme, Checks & Benachrichtigungen)', hosts: 'Hosts', network: 'Netzwerk (Switches & Ping-Geräte)', certificates: 'Zertifikate (inkl. DNS & Verteilziele)',
  automation: 'Automatisierung (Skripte, Zeitpläne, Ausführungen)', backup: 'Backups', audit: 'Audit-Log',
}

export const branding = reactive({ name: 'IT-Manager', short_name: 'IT', accent: '#3b82f6', urls: {}, hidden_modules: [], default_theme: 'dark' })

export async function loadBranding() {
  try {
    const r = await fetch('/api/branding')
    if (r.ok) Object.assign(branding, await r.json())
  } catch {}
  applyBranding()
}

let styleEl
export function applyBranding(b = branding) {
  const root = document.documentElement.style
  root.setProperty('--accent', b.accent || '#3b82f6')
  root.setProperty('--radius', `${b.radius ?? 8}px`)
  root.setProperty('--font', FONTS[b.font] || FONTS.system)
  const theme = document.documentElement.dataset.theme
  const sidebar = theme === 'light' ? b.sidebar_bg_light : b.sidebar_bg
  sidebar ? root.setProperty('--sidebar', sidebar) : root.removeProperty('--sidebar')
  document.title = b.name
  const fav = b.urls?.favicon
  if (fav) {
    let link = document.querySelector('link[rel=icon]')
    if (!link) { link = document.createElement('link'); link.rel = 'icon'; document.head.appendChild(link) }
    link.href = fav
  }
  styleEl ||= Object.assign(document.createElement('style'), { id: 'custom-css' })
  if (!styleEl.isConnected) document.head.appendChild(styleEl)
  styleEl.textContent = b.custom_css || ''
}

export function logoFor(theme, b = branding) {
  return (theme === 'light' ? b.urls?.logo : b.urls?.logo_dark) || b.urls?.logo || b.urls?.logo_dark || null
}
