import { useEffect, useState, useCallback } from 'react'
import { STATUS_LABELS } from '../api'

export function useAsync(fn, deps = []) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const run = useCallback(async () => {
    setState((s) => ({ ...s, loading: true, error: null }))
    try { setState({ data: await fn(), error: null, loading: false }) }
    catch (e) { setState({ data: null, error: e.message, loading: false }) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  useEffect(() => { run() }, [run])
  return { ...state, reload: run }
}

export function Stat({ label, value, hint, tone = 'slate' }) {
  const tones = { slate: 'text-slate-900', green: 'text-emerald-600', amber: 'text-amber-600', red: 'text-red-600', blue: 'text-brand-600' }
  return (
    <div className="card min-w-0">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 break-words font-bold tabular-nums ${typeof value === 'string' && value.length > 8 ? 'text-sm' : 'text-2xl'} ${tones[tone]}`}>{value ?? '—'}</div>
      {hint && <div className="mt-1 text-xs text-slate-500">{hint}</div>}
    </div>
  )
}

const STATUS_TONE = {
  converted: 'bg-emerald-100 text-emerald-800', interested: 'bg-green-100 text-green-800',
  responded: 'bg-teal-100 text-teal-800', lost: 'bg-red-100 text-red-700', not_interested: 'bg-red-50 text-red-700',
  follow_up_required: 'bg-amber-100 text-amber-800', new: 'bg-blue-100 text-blue-800',
  sent: 'bg-emerald-100 text-emerald-800', simulated: 'bg-violet-100 text-violet-800', failed: 'bg-red-100 text-red-700',
  pending: 'bg-amber-100 text-amber-800', active: 'bg-emerald-100 text-emerald-800', inactive: 'bg-slate-200 text-slate-600',
  running: 'bg-blue-100 text-blue-800', completed: 'bg-emerald-100 text-emerald-800', draft: 'bg-slate-100 text-slate-700',
  skipped: 'bg-slate-200 text-slate-600', queued: 'bg-amber-100 text-amber-800',
}

export function Badge({ value, label }) {
  return <span className={`badge ${STATUS_TONE[value] || ''}`}>{label || STATUS_LABELS[value] || value}</span>
}

export function ErrorBox({ error }) {
  if (!error) return null
  return <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">{error}</div>
}

export function Notice({ children, tone = 'blue' }) {
  const t = { blue: 'border-blue-200 bg-blue-50 text-blue-800', violet: 'border-violet-200 bg-violet-50 text-violet-800',
    green: 'border-emerald-200 bg-emerald-50 text-emerald-800', amber: 'border-amber-200 bg-amber-50 text-amber-800' }
  return <div className={`rounded-lg border px-3 py-2 text-sm ${t[tone]}`}>{children}</div>
}

export function Modal({ title, onClose, children, wide }) {
  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-slate-900/40 p-4" onClick={onClose}>
      <div className={`card mt-10 w-full ${wide ? 'max-w-5xl' : 'max-w-xl'}`} onClick={(e) => e.stopPropagation()}>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="h2">{title}</h2>
          <button className="text-slate-400 hover:text-slate-700" onClick={onClose} aria-label="Close">✕</button>
        </div>
        {children}
      </div>
    </div>
  )
}

export function MultiSelect({ options, value = [], onChange }) {
  const toggle = (v) => onChange(value.includes(v) ? value.filter((x) => x !== v) : [...value, v])
  return (
    <div className="flex flex-wrap gap-1">
      {options.map((o) => {
        const v = typeof o === 'object' ? o.value : o
        const l = typeof o === 'object' ? o.label : o
        const on = value.includes(v)
        return (
          <button type="button" key={v} onClick={() => toggle(v)}
            className={`rounded-full border px-2 py-0.5 text-xs ${on ? 'border-brand-600 bg-brand-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}>
            {l}
          </button>
        )
      })}
    </div>
  )
}

export function Field({ label, children }) {
  return <label className="block"><span className="label">{label}</span>{children}</label>
}

export function Pager({ page, total, pageSize, onPage }) {
  const pages = Math.max(1, Math.ceil((total || 0) / pageSize))
  return (
    <div className="mt-3 flex items-center justify-between text-sm text-slate-600">
      <span>{total ?? 0} records</span>
      <div className="flex items-center gap-2">
        <button className="btn-secondary" disabled={page <= 1} onClick={() => onPage(page - 1)}>Prev</button>
        <span>Page {page} / {pages}</span>
        <button className="btn-secondary" disabled={page >= pages} onClick={() => onPage(page + 1)}>Next</button>
      </div>
    </div>
  )
}
