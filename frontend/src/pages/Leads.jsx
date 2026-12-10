import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, BATCHES, download, fmtDate, QUALIFICATIONS, STATUS_LABELS } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, MultiSelect, Notice, Pager, useAsync } from '../components/ui'

export default function Leads() {
  const { user, salesView } = useAuth()
  const isEmp = user.role === 'employee'
  // "My sales view" (admin who also sells): always limit to their own leads
  const mineOnly = salesView ? { assigned_employee_id: [user.employee_id] } : {}
  const courses = useAsync(() => api('/courses'), [])
  const employees = useAsync(() => (isEmp ? Promise.resolve([]) : api('/employees')), [])
  const [params] = useSearchParams()
  const [f, setF] = useState(() => ({
    course_id: params.getAll('course_id').map(Number), status: params.getAll('status'),
    assigned_employee_id: params.getAll('assigned_employee_id').map(Number), unassigned: params.get('unassigned') === 'true',
    q: params.get('q') || '', qualification: params.getAll('qualification'), passing_year: params.getAll('passing_year'),
  }))
  const [applied, setApplied] = useState(f)
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(null)
  const [upload, setUpload] = useState(false)
  const list = useAsync(() => api('/leads', { params: { ...applied, ...mineOnly, unassigned: applied.unassigned || undefined, page, page_size: 50 } }), [applied, page, salesView])
  const set = (k) => (v) => setF({ ...f, [k]: v })
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="h1">{isEmp ? 'My Leads' : 'Leads'}</h1>
        <div className="flex flex-wrap gap-2">
          <button className="btn-secondary" onClick={() => download('/leads/export', { course_id: applied.course_id, status: applied.status, ...mineOnly })}>Export to Excel</button>
          <button className="btn" onClick={() => setUpload(true)}>Upload updated Excel</button>
          {!isEmp && <Link className="btn-secondary" to="/assignment">Assign / reassign leads</Link>}
        </div>
      </div>
      {upload && <ExcelUpdateModal onClose={() => setUpload(false)} onApplied={() => list.reload()} />}
      <div className="card grid gap-3 md:grid-cols-2 lg:grid-cols-3">
        <Field label="Search"><input className="input" value={f.q} onChange={(e) => set('q')(e.target.value)} /></Field>
        <Field label="Course"><MultiSelect options={(courses.data || []).map((c) => ({ value: c.id, label: c.name }))} value={f.course_id} onChange={set('course_id')} /></Field>
        <Field label="Status"><MultiSelect options={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))} value={f.status} onChange={set('status')} /></Field>
        <Field label="Qualification"><MultiSelect options={QUALIFICATIONS} value={f.qualification} onChange={set('qualification')} /></Field>
        <Field label="Passing batch"><MultiSelect options={BATCHES} value={f.passing_year} onChange={set('passing_year')} /></Field>
        {!isEmp && <Field label="Assigned employee">
          <MultiSelect options={(employees.data || []).map((e) => ({ value: e.id, label: e.full_name }))} value={f.assigned_employee_id} onChange={set('assigned_employee_id')} />
          <label className="mt-1 block text-sm"><input type="checkbox" checked={f.unassigned} onChange={(e) => set('unassigned')(e.target.checked)} /> Unassigned only</label>
        </Field>}
        <div className="flex gap-2 md:col-span-3"><button className="btn" onClick={() => { setApplied(f); setPage(1) }}>Apply</button></div>
      </div>
      <div className="card overflow-x-auto">
        <ErrorBox error={list.error} />
        <table className="table">
          <thead><tr><th>Candidate</th><th>Email</th><th>Phone</th><th>Qualification</th><th>Batch</th><th>Azisly.ai course</th><th>Status</th>{!isEmp && <th>Owner</th>}<th>Assigned</th><th>Last contacted</th><th>Next follow-up</th></tr></thead>
          <tbody>
            {(list.data?.items || []).map((l) => (
              <tr key={l.id} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(l.id)}>
                <td className="whitespace-nowrap font-medium text-brand-600">{l.student_name}<div className="text-xs text-slate-400">{l.lead_code}</div></td>
                <td>{l.email || '—'}</td><td>{l.mobile || '—'}</td><td>{l.qualification}</td><td>{l.passing_year || 'Unknown'}</td>
                <td>{l.course_name}</td><td><Badge value={l.status} /></td>{!isEmp && <td>{l.assigned_employee_name || <span className="text-amber-600">Unassigned</span>}</td>}
                <td>{fmtDate(l.assigned_at)}</td><td>{fmtDate(l.last_contacted_at)}</td><td>{fmtDate(l.next_follow_up_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <Pager page={page} total={list.data?.total} pageSize={50} onPage={setPage} />
      </div>
      {open && <LeadModal id={open} onClose={() => { setOpen(null); list.reload() }} />}
    </div>
  )
}

export function ExcelUpdateModal({ onClose, onApplied }) {
  const [file, setFile] = useState(null)
  const [preview, setPreview] = useState(null)
  const [done, setDone] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const send = async (apply) => {
    setErr(null); setBusy(true)
    try {
      const fd = new FormData(); fd.append('file', file)
      const r = await api('/leads/excel-update', { method: 'POST', form: fd, params: { apply } })
      if (apply) { setDone(r); onApplied() } else setPreview(r)
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal title="Upload updated leads Excel" onClose={onClose} wide>
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">Use the Excel you received by email or exported here. Change the <b>orange</b> columns (Lead Status, Interest Level, Last Contacted + Contacted Via, Next Follow-up + Follow-up Via, Notes) using the dropdowns and dates, save, and upload it. You'll see the changes before anything is saved.</p>
        <ErrorBox error={err} />
        {!done && (
          <div className="flex flex-wrap gap-2">
            <input type="file" accept=".xlsx" className="input max-w-md" onChange={(e) => { setFile(e.target.files[0]); setPreview(null) }} />
            <button className="btn-secondary" disabled={!file || busy} onClick={() => send(false)}>Check changes</button>
          </div>
        )}
        {preview && !done && (
          <div className="space-y-2">
            {preview.errors.length > 0 && (
              <Notice tone="amber"><b>{preview.errors.length} row(s) will be skipped:</b>
                <ul className="ml-4 list-disc">{preview.errors.slice(0, 20).map((e, i) => <li key={i}>{e.sheet} row {e.row} ({e.lead || '—'}): {e.error}</li>)}</ul></Notice>
            )}
            {preview.changes.length ? (
              <>
                <div className="font-semibold">{preview.changes.length} change(s) to {preview.leads_changed} lead(s):</div>
                <div className="max-h-72 overflow-auto rounded-lg border">
                  <table className="table">
                    <thead><tr><th>Row</th><th>Candidate</th><th>Course</th><th>Field</th><th>From</th><th>To</th></tr></thead>
                    <tbody>{preview.changes.map((c, i) => <tr key={i}><td>{c.row}</td><td>{c.student}</td><td>{c.course}</td><td>{c.field}</td><td className="text-slate-500">{c.old}</td><td className="font-medium">{c.new}</td></tr>)}</tbody>
                  </table>
                </div>
                <button className="btn" disabled={busy} onClick={() => send(true)}>Apply {preview.changes.length} change(s)</button>
              </>
            ) : <Notice>No changes found in this file ({preview.rows} rows checked).</Notice>}
          </div>
        )}
        {done && <Notice tone="green">Saved: {done.updated_leads} lead(s) updated. Your dashboard and the lead history now show the changes.{done.errors.length ? ` ${done.errors.length} row(s) were skipped.` : ''}</Notice>}
      </div>
    </Modal>
  )
}

export function LeadModal({ id, onClose }) {
  const { user } = useAuth()
  const lead = useAsync(() => api(`/leads/${id}`), [id])
  const [status, setStatus] = useState('')
  const [note, setNote] = useState('')
  const [fu, setFu] = useState('')
  const [act, setAct] = useState({ channel: 'call', content: '', outcome: '' })
  const [msg, setMsg] = useState({ channel: 'email', subject: '', body: '', whatsapp_template: '', whatsapp_language: 'en', whatsapp_params: '' })
  const waTemplates = useAsync(() => api('/whatsapp/templates'), [])
  const [info, setInfo] = useState(null)
  const [err, setErr] = useState(null)
  const l = lead.data
  const run = async (fn, okMsg) => { setErr(null); try { await fn(); setInfo(okMsg); lead.reload() } catch (e) { setErr(e.message) } }
  if (!l) return <Modal title="Lead" onClose={onClose}><ErrorBox error={lead.error} />Loading…</Modal>
  return (
    <Modal title={`${l.student_name} — ${l.course_name}`} onClose={onClose} wide>
      <div className="space-y-4">
        <ErrorBox error={err} />
        {info && <Notice tone="green">{info}</Notice>}
        <div className="grid gap-2 text-sm md:grid-cols-4">
          <div><span className="label">Lead</span>{l.lead_code}</div>
          <div><span className="label">Status</span><Badge value={l.status} /></div>
          <div><span className="label">Owner</span>{l.assigned_employee_name || 'Unassigned'}</div>
          <div><span className="label">Candidate profile</span><Link className="text-brand-600" to={`/crm/${l.student_id}`}>Open candidate profile</Link></div>
          <div><span className="label">Email</span>{l.email || '—'}</div><div><span className="label">Phone</span>{l.mobile || '—'}</div>
          <div><span className="label">Qualification</span>{l.qualification} · {l.passing_year || 'Unknown'}</div><div><span className="label">College</span>{l.college || '—'}</div>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <div className="space-y-2 rounded-lg border p-3">
            <div className="h2">Update status</div>
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="">— choose —</option>{Object.entries(STATUS_LABELS).map(([v, lb]) => <option key={v} value={v}>{lb}</option>)}
            </select>
            <textarea className="input" rows={2} placeholder="Note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
            <Field label="Schedule follow-up"><input type="datetime-local" className="input" value={fu} onChange={(e) => setFu(e.target.value)} /></Field>
            <button className="btn" disabled={!status && !note && !fu} onClick={() => run(() => api(`/leads/${id}`, { method: 'PATCH', body: { status: status || undefined, note: note || undefined, next_follow_up_at: fu ? new Date(fu).toISOString() : undefined } }), 'Lead updated')}>Save</button>
          </div>
          <div className="space-y-2 rounded-lg border p-3">
            <div className="h2">Record call / conversation</div>
            <select className="input" value={act.channel} onChange={(e) => setAct({ ...act, channel: e.target.value })}>
              {['call', 'meeting', 'note', 'email', 'whatsapp'].map((c) => <option key={c}>{c}</option>)}</select>
            <textarea className="input" rows={2} placeholder="What was discussed" value={act.content} onChange={(e) => setAct({ ...act, content: e.target.value })} />
            <input className="input" placeholder="Outcome" value={act.outcome} onChange={(e) => setAct({ ...act, outcome: e.target.value })} />
            <button className="btn" disabled={!act.content} onClick={() => run(() => api(`/leads/${id}/activities`, { method: 'POST', body: act }), 'Activity recorded')}>Record</button>
          </div>
          <div className="space-y-2 rounded-lg border p-3 md:col-span-2">
            <div className="h2">Send message (consent enforced)</div>
            <div className="flex gap-2">
              <select className="input max-w-[10rem]" value={msg.channel} onChange={(e) => setMsg({ ...msg, channel: e.target.value })}><option value="email">Email</option><option value="whatsapp">WhatsApp</option></select>
              {msg.channel === 'email'
                ? <input className="input" placeholder="Subject" value={msg.subject} onChange={(e) => setMsg({ ...msg, subject: e.target.value })} />
                : waTemplates.data?.length
                  ? <select className="input" value={`${msg.whatsapp_template}|${msg.whatsapp_language}`} onChange={(e) => { const [n, lang] = e.target.value.split('|'); setMsg({ ...msg, whatsapp_template: n, whatsapp_language: lang }) }}>
                      <option value="|en">Choose an approved template…</option>
                      {waTemplates.data.map((t) => <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>{t.name} ({t.language}){t.description ? ` — ${t.description}` : ''}</option>)}</select>
                  : <>
                      <input className="input" placeholder="Approved template name" value={msg.whatsapp_template} onChange={(e) => setMsg({ ...msg, whatsapp_template: e.target.value })} />
                      <input className="input max-w-[7rem]" placeholder="Language" value={msg.whatsapp_language} onChange={(e) => setMsg({ ...msg, whatsapp_language: e.target.value })} />
                    </>}
            </div>
            {msg.channel === 'email'
              ? <textarea className="input" rows={3} value={msg.body} onChange={(e) => setMsg({ ...msg, body: e.target.value })} />
              : (() => {
                  const t = (waTemplates.data || []).find((x) => x.name === msg.whatsapp_template && x.language === msg.whatsapp_language)
                  return t && t.params === 0 ? <p className="text-xs text-slate-500">This template has no fields to fill in.</p>
                    : <input className="input" placeholder={t ? `${t.params} value(s) for the template, comma separated` : 'Template parameters, comma separated'} value={msg.whatsapp_params} onChange={(e) => setMsg({ ...msg, whatsapp_params: e.target.value })} />
                })()}
            <button className="btn" onClick={() => run(async () => {
              const r = await api(`/leads/${id}/send`, { method: 'POST', body: { ...msg, whatsapp_params: msg.whatsapp_params ? msg.whatsapp_params.split(',').map((s) => s.trim()) : [] } })
              if (r.status === 'failed') throw new Error(r.error)
              setInfo(r.simulated ? 'Not sent to the candidate (test mode) — recorded in the history as simulated.' : 'Accepted by the provider.')
            }, null)}>Send</button>
          </div>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <div>
            <div className="h2 mb-1">Communication history</div>
            <ul className="max-h-60 space-y-1 overflow-auto text-sm">
              {l.communications.map((c) => <li key={c.id} className="rounded border p-2"><span className="badge mr-1">{c.channel}</span>{c.simulated && <span className="badge mr-1 bg-violet-100 text-violet-800">simulated</span>}<span className="text-xs text-slate-500">{fmtDate(c.at)}</span><div className="whitespace-pre-wrap">{c.subject ? `${c.subject}: ` : ''}{c.content}</div></li>)}
              {!l.communications.length && <li className="text-slate-400">None yet</li>}
            </ul>
          </div>
          <div>
            <div className="h2 mb-1">Status history & follow-ups</div>
            <ul className="max-h-60 space-y-1 overflow-auto text-sm">
              {l.status_history.map((h, i) => <li key={i}>{fmtDate(h.at)}: {STATUS_LABELS[h.old] || h.old || '—'} → <b>{STATUS_LABELS[h.new]}</b> <span className="text-xs text-slate-500">({h.source}){h.note ? ` — ${h.note}` : ''}</span></li>)}
              {l.follow_ups.map((f) => <li key={`f${f.id}`}>Follow-up {fmtDate(f.due_at)} <Badge value={f.status} /> {f.notes}</li>)}
            </ul>
            {user.role !== 'employee' && l.assignments && (
              <>
                <div className="h2 mb-1 mt-3">Assignment history</div>
                <ul className="text-sm">
                  {l.assignments.map((a, i) => <li key={i}>{a.employee_name} · {fmtDate(a.assigned_at)} {a.is_active ? <Badge value="active" /> : `→ ended ${fmtDate(a.ended_at)} (${a.end_reason})`}</li>)}
                </ul>
              </>
            )}
          </div>
        </div>
      </div>
    </Modal>
  )
}
