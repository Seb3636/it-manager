// IP addresses already present as network device or host – shared cache for "add as ping device" buttons in client lists
import { reactive } from 'vue'
import { get } from './api'
import { store } from './store'

// keyed by "customer|ip": the same private address can exist at several customers
export const known = reactive({ byIp: {}, loaded: 0, scope: null })
export const knownKey = (customerId, ip) => `${customerId || ''}|${ip}`
let pending = null

export async function loadKnown(force = false) {
  if (!force && Date.now() - known.loaded < 30000 && known.scope === store.customer) return known
  if (pending) return pending
  pending = Promise.all([get('/network/devices', { silent: true }).catch(() => []), get('/hosts', { silent: true }).catch(() => [])])
    .then(([devs, hosts]) => {
      const m = {}
      for (const h of hosts) if (h.address) m[knownKey(h.customer_id, h.address)] = { name: h.name, link: `/hosts/${h.id}` }
      for (const d of devs) if (d.address) m[knownKey(d.customer_id, d.address)] = { name: d.name, link: `/network/${d.id}` }
      known.byIp = m
      known.loaded = Date.now()
      known.scope = store.customer
      return known
    }).finally(() => { pending = null })
  return pending
}
