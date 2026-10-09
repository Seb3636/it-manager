import { checkServer, markServerDown, store, toast } from './store'

export class ApiError extends Error {}

export async function api(method, url, body, { silent = false, allCustomers = false } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} }
  if (store.customer && !allCustomers) opts.headers['X-Customer'] = String(store.customer) // lists show only the selected customer
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let r
  try {
    r = await fetch('/api' + url, opts)
  } catch {
    checkServer() // banner only if the server really does not answer
    throw new ApiError('Server nicht erreichbar')
  }
  // 502/503/504 come from the reverse proxy while the container restarts
  if ([502, 503, 504].includes(r.status)) {
    markServerDown()
    throw new ApiError('Server startet neu')
  }
  if (r.status === 401 && !url.startsWith('/auth/login')) {
    store.user = null
    throw new ApiError('Nicht angemeldet')
  }
  const ct = r.headers.get('content-type') || ''
  const data = ct.includes('json') ? await r.json() : await r.text()
  if (!r.ok) {
    let msg = data?.detail ?? data
    if (Array.isArray(msg)) msg = msg.map(d => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join(', ')
    if (!silent && !store.serverDown) toast(msg || `Fehler ${r.status}`, 'error', 8000)
    throw new ApiError(msg)
  }
  return data
}

export const get = (u, o) => api('GET', u, undefined, o)
export const post = (u, b = {}, o) => api('POST', u, b, o)
export const put = (u, b, o) => api('PUT', u, b, o)
export const del = (u, o) => api('DELETE', u, undefined, o)
