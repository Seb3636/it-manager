// Android/Chrome bietet die Installation einmalig beim Laden an – merken, bis der Nutzer unter „Mehr“ darauf tippt
import { reactive } from 'vue'

export const install = reactive({
  event: null,
  async prompt() { const e = install.event; install.event = null; await e?.prompt() },
})
addEventListener('beforeinstallprompt', e => { e.preventDefault(); install.event = e })
addEventListener('appinstalled', () => { install.event = null })
