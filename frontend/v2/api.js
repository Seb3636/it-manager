import { store, toast } from './store'

export class ApiError extends Error {}

export async function api(method, url, body, { silent = false, allCustomers = false } = {}) {
  const opts = { method, credentials: 'same-origin', headers: {} }
  if (store.customer && !allCustomers) opts.headers['X-Customer'] = String(store.customer)
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let r
  try {
    r = await fetch('/api' + url, opts)
  } catch {
    store.serverDown = true
    throw new ApiError('Server nicht erreichbar')
  }
  if ([502, 503, 504].includes(r.status)) {
    store.serverDown = true
    throw new ApiError('Server startet neu')
  }
  store.serverDown = false
  if (r.status === 401 && !url.startsWith('/auth/login')) {
    store.user = null
    throw new ApiError('Nicht angemeldet')
  }
  const ct = r.headers.get('content-type') || ''
  const data = ct.includes('json') ? await r.json() : await r.text()
  if (!r.ok) {
    let msg = data?.detail ?? data
    if (Array.isArray(msg)) msg = msg.map(d => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join(', ')
    if (!silent) toast(msg || `Fehler ${r.status}`, 'error')
    throw new ApiError(msg)
  }
  return data
}

// multipart upload of a single file (field "file"); fetch sets the multipart boundary itself
export async function upload(url, file, { silent = false } = {}) {
  const opts = { method: 'POST', credentials: 'same-origin', headers: {} }
  if (store.customer) opts.headers['X-Customer'] = String(store.customer)
  const fd = new FormData()
  fd.append('file', file, file.name || 'screenshot.png')
  opts.body = fd
  let r
  try { r = await fetch('/api' + url, opts) } catch { store.serverDown = true; throw new ApiError('Server nicht erreichbar') }
  store.serverDown = false
  if (r.status === 401) { store.user = null; throw new ApiError('Nicht angemeldet') }
  const ct = r.headers.get('content-type') || ''
  const data = ct.includes('json') ? await r.json() : await r.text()
  if (!r.ok) {
    let msg = data?.detail ?? data
    if (!silent) toast(msg || `Fehler ${r.status}`, 'error')
    throw new ApiError(msg)
  }
  return data
}

export const get = (u, o) => api('GET', u, undefined, o)
export const post = (u, b = {}, o) => api('POST', u, b, o)
export const put = (u, b, o) => api('PUT', u, b, o)
export const del = (u, o) => api('DELETE', u, undefined, o)
export const patch = (u, b, o) => api('PATCH', u, b, o)
