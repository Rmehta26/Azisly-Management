const TOKEN_KEY = 'azisly_token'

const OLD_TOKEN_KEY = 'azi' + 'zly_token' // name used before the spelling fix; migrated once

export function getToken() {
  try {
    let t = localStorage.getItem(TOKEN_KEY)
    const old = localStorage.getItem(OLD_TOKEN_KEY)
    if (!t && old) { t = old; localStorage.setItem(TOKEN_KEY, old) }
    if (old) localStorage.removeItem(OLD_TOKEN_KEY)
    return t
  } catch { return null }
}
export function setToken(t) {
  try { t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY) } catch { /* storage unavailable */ }
}

function qs(params) {
  if (!params) return ''
  const sp = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return
    if (Array.isArray(v)) v.forEach((x) => sp.append(k, x))
    else sp.append(k, v)
  })
  const s = sp.toString()
  return s ? `?${s}` : ''
}

export async function api(path, { method = 'GET', body, params, form, raw } = {}) {
  // Version tag: lets the server tell outdated cached copies of the app to clear themselves.
  const headers = { 'X-App-Client': '2' }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  let payload
  if (form) payload = form
  else if (body !== undefined) { headers['Content-Type'] = 'application/json'; payload = JSON.stringify(body) }
  const res = await fetch(`/api${path}${qs(params)}`, { method, headers, body: payload })
  if (res.status === 401 && token) { setToken(null); window.location.href = '/login'; return }
  if (raw) {
    if (!res.ok) throw new Error(`Download failed (${res.status})`)
    return res
  }
  const data = res.headers.get('content-type')?.includes('json') ? await res.json() : await res.text()
  if (!res.ok) {
    const detail = data?.detail
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail || data))
  }
  return data
}

export async function download(path, params, fallbackName = 'export.xlsx') {
  const res = await api(path, { params, raw: true })
  const cd = res.headers.get('content-disposition') || ''
  const m = cd.match(/filename="?([^";]+)"?/)
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = m ? m[1] : fallbackName
  a.click()
  URL.revokeObjectURL(url)
}

export const STATUS_LABELS = {
  new: 'New', not_contacted: 'Not Contacted', contacted: 'Contacted', email_sent: 'Email Sent', opened: 'Opened',
  link_clicked: 'Link Clicked', responded: 'Responded', interested: 'Interested',
  follow_up_required: 'Follow-up Required', not_interested: 'Not Interested', converted: 'Converted', lost: 'Lost',
}
export const QUALIFICATIONS = ['B.Tech', 'MBA', 'BCA', 'BBA', 'MCA', 'Others', 'Unknown']
export const BATCHES = ['2022', '2023', '2024', '2025', '2026', '2027', 'Unknown']
export const fmtDate = (d) => {
  if (!d) return '—'
  if (d.length === 10) return d
  const hasTz = /Z$|[+-]\d\d:\d\d$/.test(d)
  return new Date(hasTz ? d : `${d}Z`).toLocaleString()
}
