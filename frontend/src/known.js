// IP addresses already present as network device or host – shared cache for "add as ping device" buttons in client lists
import { reactive } from 'vue'
import { get } from './api'

export const known = reactive({ byIp: {}, loaded: 0 })
let pending = null

export async function loadKnown(force = false) {
  if (!force && Date.now() - known.loaded < 30000) return known
  if (pending) return pending
  pending = Promise.all([get('/network/devices', { silent: true }).catch(() => []), get('/hosts', { silent: true }).catch(() => [])])
    .then(([devs, hosts]) => {
      const m = {}
      for (const h of hosts) if (h.address) m[h.address] = { name: h.name, link: `/hosts/${h.id}` }
      for (const d of devs) if (d.address) m[d.address] = { name: d.name, link: `/network/${d.id}` }
      known.byIp = m
      known.loaded = Date.now()
      return known
    }).finally(() => { pending = null })
  return pending
}
