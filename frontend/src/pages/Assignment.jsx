import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, download, fmtDate, STATUS_LABELS } from '../api'
import { Badge, ErrorBox, Field, MultiSelect, Notice, useAsync } from '../components/ui'
import { EMPTY_FILTERS, StudentFilters, toSpec } from './Students'

const METHODS = [
  { value: 'equal', label: 'Equal distribution' },
  { value: 'round_robin', label: 'Round-robin' },
  { value: 'custom', label: 'Custom number per employee' },
  { value: 'bulk', label: 'Bulk (all to one employee)' },
]
const ENGAGED = ['opened', 'link_clicked', 'responded']

export default function Assignment() {
  const courses = useAsync(() => api('/courses', { params: { include_inactive: false } }), [])
  const employees = useAsync(() => api('/employees'), [])
  const notifs = useAsync(() => api('/assignments/notifications'), [])
  const settings = useAsync(() => api('/settings'), [])
  const engagedOnly = settings.data?.assign_engaged_only !== false
  const statusOptions = Object.entries(STATUS_LABELS)
    .filter(([value]) => !engagedOnly || ENGAGED.includes(value)).map(([value, label]) => ({ value, label }))
  const [courseId, setCourseId] = useState('')
  const [f, setF] = useState(EMPTY_FILTERS)
  const [statuses, setStatuses] = useState([])
  const [maxLeads, setMaxLeads] = useState('')
  const [createMissing, setCreateMissing] = useState(true)
  const [emps, setEmps] = useState([])
  const [method, setMethod] = useState('equal')
  const [counts, setCounts] = useState({})
  const [preview, setPreview] = useState(null)
  const [result, setResult] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const active = (employees.data || []).filter((e) => e.status === 'active')

  const req = () => {
    const spec = toSpec(f)
    return {
      course_id: Number(courseId), employee_ids: emps, method,
      student_filters: spec.conditions.length ? spec : null, statuses: statuses.length ? statuses : null,
      max_leads: maxLeads ? Number(maxLeads) : null, create_missing_leads: engagedOnly ? false : createMissing,
      custom_counts: method === 'custom' ? Object.fromEntries(emps.map((e) => [e, Number(counts[e] || 0)])) : null,
    }
  }
  const doPreview = async () => {
    setErr(null); setResult(null); setBusy(true)
    try { setPreview(await api('/assignments/preview', { method: 'POST', body: req() })) } catch (e) { setErr(e.message); setPreview(null) } finally { setBusy(false) }
  }
  const confirm = async () => {
    setErr(null); setBusy(true)
    try {
      const r = await api('/assignments/confirm', { method: 'POST', body: { ...req(), expected_total: preview.total_to_assign } })
      setResult(r); setPreview(null); notifs.reload(); employees.reload()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <Link to="/leads" className="text-sm text-brand-600">← Leads</Link>
      <h1 className="h1">Assign &amp; reassign leads</h1>
      <p className="text-sm text-slate-500">For new outreach use Course Outreach. Use this page to assign existing leads, reassign them, and resend notification emails.</p>
      <div className="card space-y-4">
        {engagedOnly && <Notice>Only candidates who <b>opened</b>, <b>clicked the link in</b> or <b>replied to</b> the course email (Mergo or Azisly.ai email) are assigned. Everyone else stays unassigned.</Notice>}
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="1. Course"><select className="input" value={courseId} onChange={(e) => { setCourseId(e.target.value); setPreview(null) }}>
            <option value="">Select course</option>{(courses.data || []).map((c) => <option key={c.id} value={c.id}>{c.name} ({c.lead_count} leads)</option>)}</select></Field>
          <Field label={engagedOnly ? 'Lead status (engaged only; empty = all three)' : 'Lead status (optional)'}><MultiSelect options={statusOptions} value={statuses} onChange={setStatuses} /></Field>
          <Field label="Maximum leads to assign (optional)"><input className="input" value={maxLeads} onChange={(e) => setMaxLeads(e.target.value)} placeholder="e.g. 1000" /></Field>
        </div>
        <details className="rounded-lg border border-slate-200 p-3" open>
          <summary className="cursor-pointer text-sm font-semibold">2. Candidate segment</summary>
          <div className="mt-3"><StudentFilters f={f} setF={setF} courses={[]} employees={[]} /></div>
          {!engagedOnly && <label className="mt-2 block text-sm"><input type="checkbox" checked={createMissing} onChange={(e) => setCreateMissing(e.target.checked)} /> Create course leads for matching candidates that don't have one yet</label>}
        </details>
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="3. Employees"><MultiSelect options={active.map((e) => ({ value: e.id, label: `${e.full_name} (${e.assigned_leads_count})` }))} value={emps} onChange={(v) => { setEmps(v); setPreview(null) }} /></Field>
          <Field label="4. Assignment method"><select className="input" value={method} onChange={(e) => { setMethod(e.target.value); setPreview(null) }}>{METHODS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select></Field>
        </div>
        {method === 'custom' && emps.length > 0 && (
          <div className="grid gap-3 md:grid-cols-4">
            {emps.map((id) => <Field key={id} label={active.find((e) => e.id === id)?.full_name}><input className="input" type="number" min="0" value={counts[id] || ''} onChange={(e) => setCounts({ ...counts, [id]: e.target.value })} /></Field>)}
          </div>
        )}
        <ErrorBox error={err} />
        <button className="btn" disabled={!courseId || !emps.length || busy} onClick={doPreview}>5. Preview distribution</button>
      </div>

      {preview && (
        <div className="card space-y-3">
          <h2 className="h2">Distribution preview</h2>
          <div className="flex flex-wrap gap-2 text-sm">
            <span className="badge">Eligible unassigned: {preview.eligible_unassigned}</span>
            <span className="badge">Already assigned (excluded): {preview.already_assigned_excluded}</span>
            <span className="badge bg-brand-100 text-brand-700">To assign: {preview.total_to_assign}</span>
            <span className="badge">Left unassigned: {preview.left_unassigned}</span>
          </div>
          <table className="table">
            <thead><tr><th>Employee</th><th>Notification email</th><th>Leads</th></tr></thead>
            <tbody>{preview.distribution.map((d) => <tr key={d.employee_id}><td>{d.employee_name}</td><td>{d.company_email}</td><td className="font-semibold">{d.count}</td></tr>)}</tbody>
          </table>
          <Notice>On confirm, each employee receives an email with an Excel file of only their assigned leads. Leads that already have an owner are never re-assigned automatically.</Notice>
          <button className="btn" disabled={busy || !preview.total_to_assign} onClick={confirm}>6. Confirm assignment</button>
        </div>
      )}

      {result && (
        <Notice tone="green">
          Batch #{result.id}: {result.total_leads} leads assigned ({Object.entries(result.plan).length} employees). Notifications: {result.notifications.length
            ? result.notifications.map((n) => `${n.employee_name} – ${n.status}`).join(', ') : 'processing in background'}.
        </Notice>
      )}

      <Reassign employees={active} onDone={() => notifs.reload()} />

      <PastAssignments courses={courses.data || []} employees={employees.data || []} onDone={() => { notifs.reload(); employees.reload() }} key={result?.id || 0} />

      <div className="card overflow-x-auto">
        <div className="mb-2 flex items-center justify-between"><h2 className="h2">Assignment notifications</h2><button className="btn-secondary" onClick={notifs.reload}>Refresh</button></div>
        <ErrorBox error={notifs.error} />
        <table className="table">
          <thead><tr><th>Created</th><th>Employee</th><th>Recipient</th><th>Course</th><th>Leads</th><th>Status</th><th>Attempts</th><th>Excel</th><th /></tr></thead>
          <tbody>
            {(notifs.data || []).map((n) => (
              <tr key={n.id}>
                <td>{fmtDate(n.created_at)}</td><td>{n.employee_name}</td><td>{n.recipient_email}</td><td>{n.course_name}</td><td>{n.lead_count}</td>
                <td><Badge value={n.status} label={n.status === 'simulated' ? 'Simulated (not delivered)' : n.status} />{n.last_error && <div className="text-xs text-red-600">{n.last_error}</div>}</td>
                <td>{n.attempts}</td>
                <td><button className="text-brand-600 hover:underline" onClick={() => download(`/assignments/notifications/${n.id}/excel`, null, n.excel_filename)}>{n.excel_filename}</button></td>
                <td><button className="btn-secondary" onClick={async () => { try { await api(`/assignments/notifications/${n.id}/resend`, { method: 'POST' }); notifs.reload() } catch (e) { alert(e.message) } }}>Resend</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// Every assignment made so far, with an Undo for mistakes (e.g. a whole course given to one person).
function PastAssignments({ courses, employees, onDone }) {
  const list = useAsync(() => api('/assignments/batches'), [])
  const [busy, setBusy] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const courseName = (id) => courses.find((c) => c.id === id)?.name || (id ? `Course #${id}` : 'Several')
  const names = (b) => {
    const ids = Object.keys(b.plan || {}).filter((k) => /^\d+$/.test(k))
    return ids.length ? ids.map((k) => `${employees.find((e) => String(e.id) === k)?.full_name || `#${k}`} (${b.plan[k]?.count ?? b.plan[k]})`).join(', ') : '—'
  }
  const undo = async (b) => {
    const reason = window.prompt(`Undo assignment #${b.id}?\n\n${b.still_assigned.toLocaleString()} lead(s) will become unassigned again (only leads still with the person this assignment gave them to). Their statuses, notes and follow-ups stay.\n\nType a reason to continue:`)
    if (!reason || !reason.trim()) return
    setErr(null); setMsg(null); setBusy(b.id)
    try {
      const r = await api(`/assignments/batches/${b.id}/undo`, { method: 'POST', body: { reason } })
      setMsg(`Assignment #${b.id} undone: ${r.undone_leads.toLocaleString()} lead(s) are unassigned again. Salespeople's Google Sheets update within 2 minutes.`)
      list.reload(); onDone()
    } catch (e) { setErr(e.message) } finally { setBusy(null) }
  }
  return (
    <div className="card overflow-x-auto">
      <div className="mb-2 flex items-center justify-between">
        <div><h2 className="h2">Past assignments</h2>
          <p className="text-xs text-slate-500">Undo gives the leads back to "unassigned" (e.g. if leads went to the wrong person). Leads reassigned since then are left alone. History is kept.</p></div>
        <button className="btn-secondary" onClick={list.reload}>Refresh</button>
      </div>
      <ErrorBox error={list.error || err} />
      {msg && <Notice tone="green">{msg}</Notice>}
      <table className="table">
        <thead><tr><th>#</th><th>When</th><th>Course</th><th>How</th><th>Given to</th><th>Leads</th><th>Still with them</th><th /></tr></thead>
        <tbody>{(list.data || []).map((b) => (
          <tr key={b.id}>
            <td>{b.id}</td><td className="whitespace-nowrap">{fmtDate(b.created_at)}</td><td>{courseName(b.course_id)}</td>
            <td>{b.method === 'round_robin' && !b.created_by ? 'Engaged (Mergo)' : b.method.replace('_', ' ')}</td>
            <td className="max-w-xs text-xs">{names(b)}</td><td>{b.total_leads.toLocaleString()}</td><td>{b.still_assigned.toLocaleString()}</td>
            <td>{b.undone ? <span className="text-xs text-slate-500">Undone {fmtDate(b.undone.at)}</span>
              : b.still_assigned > 0 && <button className="btn-secondary text-red-700" disabled={busy === b.id} onClick={() => undo(b)}>{busy === b.id ? 'Undoing…' : 'Undo'}</button>}</td>
          </tr>))}</tbody>
      </table>
    </div>
  )
}

function Reassign({ employees, onDone }) {
  const [ids, setIds] = useState('')
  const [to, setTo] = useState('')
  const [reason, setReason] = useState('')
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const submit = async () => {
    setErr(null); setMsg(null)
    const leadIds = ids.split(/[\s,]+/).map((x) => Number(x.replace(/\D/g, ''))).filter(Boolean)
    try {
      const r = await api('/assignments/reassign', { method: 'POST', body: { lead_ids: leadIds, to_employee_id: to ? Number(to) : null, reason } })
      setMsg(`${r.moved} lead(s) ${to ? 'reassigned' : 'unassigned'}. Previous assignment history preserved.`); onDone()
    } catch (e) { setErr(e.message) }
  }
  return (
    <details className="card">
      <summary className="cursor-pointer h2">Manual reassignment (Admin / Manager)</summary>
      <div className="mt-3 grid gap-3 md:grid-cols-3">
        <Field label="Lead IDs (comma separated, e.g. 12, LEAD-0000013)"><input className="input" value={ids} onChange={(e) => setIds(e.target.value)} /></Field>
        <Field label="New owner"><select className="input" value={to} onChange={(e) => setTo(e.target.value)}><option value="">— Unassign —</option>{employees.map((e) => <option key={e.id} value={e.id}>{e.full_name}</option>)}</select></Field>
        <Field label="Reason (required)"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <div className="md:col-span-3 space-y-2"><ErrorBox error={err} />{msg && <Notice tone="green">{msg}</Notice>}
          <button className="btn" disabled={!ids || !reason.trim()} onClick={submit}>Reassign</button></div>
      </div>
    </details>
  )
}
