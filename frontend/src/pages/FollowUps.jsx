import { useState } from 'react'
import { api, fmtDate, STATUS_LABELS } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, Notice, useAsync } from '../components/ui'
import { LeadModal } from './Leads'

export default function FollowUps() {
  const { user } = useAuth()
  const isMgr = user.role !== 'employee'
  const [status, setStatus] = useState('pending')
  const [due, setDue] = useState('')
  const [open, setOpen] = useState(null)
  const list = useAsync(() => api('/follow-ups', { params: { status, due: due || undefined } }), [status, due])
  const mark = async (id, s) => { await api(`/follow-ups/${id}`, { method: 'PATCH', body: { status: s } }); list.reload() }
  return (
    <div className="space-y-4">
      <h1 className="h1">Follow-up Management</h1>
      <div className="card flex flex-wrap gap-3">
        <Field label="Status"><select className="input" value={status} onChange={(e) => setStatus(e.target.value)}><option value="pending">Pending</option><option value="done">Done</option><option value="cancelled">Cancelled</option><option value="all">All</option></select></Field>
        <Field label="Due"><select className="input" value={due} onChange={(e) => setDue(e.target.value)}><option value="">Any</option><option value="overdue">Overdue</option></select></Field>
      </div>
      <div className="card overflow-x-auto">
        <ErrorBox error={list.error} />
        <table className="table">
          <thead><tr><th>Due</th><th>Student</th><th>Contact</th><th>Lead status</th><th>Source</th><th>Notes</th><th>Status</th><th /></tr></thead>
          <tbody>
            {(list.data || []).map((f) => (
              <tr key={f.id}>
                <td className={new Date(f.due_at) < new Date() && f.status === 'pending' ? 'font-semibold text-red-600' : ''}>{fmtDate(f.due_at)}</td>
                <td><button className="text-brand-600 hover:underline" onClick={() => setOpen(f.lead_id)}>{f.student_name}</button></td>
                <td>{f.email}<div className="text-xs">{f.mobile}</div></td><td>{STATUS_LABELS[f.lead_status]}</td><td>{f.source}</td><td>{f.notes}</td><td><Badge value={f.status} /></td>
                <td className="whitespace-nowrap space-x-1">{f.status === 'pending' && <><button className="btn-secondary" onClick={() => mark(f.id, 'done')}>Done</button><button className="btn-secondary" onClick={() => mark(f.id, 'cancelled')}>Cancel</button></>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {isMgr && <Rules onRun={list.reload} />}
      {open && <LeadModal id={open} onClose={() => { setOpen(null); list.reload() }} />}
    </div>
  )
}

const TRIGGERS = { opened_no_response: 'Opened but not responded', clicked_no_conversion: 'Link clicked but not converted' }

function Rules({ onRun }) {
  const rules = useAsync(() => api('/follow-ups/rules'), [])
  const [edit, setEdit] = useState(null)
  const [eligible, setEligible] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const save = async () => {
    try {
      const body = { ...edit, wait_days: Number(edit.wait_days), max_follow_ups: Number(edit.max_follow_ups), course_id: edit.course_id || null }
      if (edit.id) await api(`/follow-ups/rules/${edit.id}`, { method: 'PUT', body }); else await api('/follow-ups/rules', { method: 'POST', body })
      setEdit(null); rules.reload()
    } catch (e) { setErr(e.message) }
  }
  return (
    <div className="card space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="h2">Automated follow-up rules</h2>
        <button className="btn-secondary" onClick={() => setEdit({ name: '', trigger: 'opened_no_response', wait_days: 3, max_follow_ups: 2, action: 'create_task', email_subject: '', email_body: '', is_active: true })}>Add rule</button>
      </div>
      <p className="text-xs text-slate-500">Driven by Margo engagement data. Students who responded or unsubscribed are excluded automatically.</p>
      {msg && <Notice tone="green">{msg}</Notice>}
      <table className="table">
        <thead><tr><th>Rule</th><th>Trigger</th><th>Wait (days)</th><th>Max</th><th>Action</th><th>Active</th><th /></tr></thead>
        <tbody>{(rules.data || []).map((r) => (
          <tr key={r.id}><td>{r.name}</td><td>{TRIGGERS[r.trigger]}</td><td>{r.wait_days}</td><td>{r.max_follow_ups}</td><td>{r.action === 'send_email' ? 'Send email' : 'Create task for owner'}</td><td>{r.is_active ? 'Yes' : 'No'}</td>
            <td className="space-x-1 whitespace-nowrap">
              <button className="btn-secondary" onClick={async () => setEligible(await api(`/follow-ups/rules/${r.id}/eligible`))}>Eligible leads</button>
              <button className="btn-secondary" onClick={async () => { const x = await api(`/follow-ups/rules/${r.id}/run`, { method: 'POST' }); setMsg(`${r.name}: ${x.eligible} eligible, ${x.follow_ups_created} follow-ups created, ${x.emails_sent} emails.`); onRun() }}>Run now</button>
              <button className="btn-secondary" onClick={() => setEdit(r)}>Edit</button>
            </td></tr>))}</tbody>
      </table>
      {eligible && (
        <Modal title={`Eligible for “${eligible.rule.name}” (${eligible.count})`} onClose={() => setEligible(null)} wide>
          <table className="table"><thead><tr><th>Student</th><th>Email</th><th>Lead status</th><th>Event at</th><th>Follow-ups so far</th></tr></thead>
            <tbody>{eligible.items.map((i) => <tr key={i.lead_id}><td>{i.student_name}</td><td>{i.email}</td><td>{STATUS_LABELS[i.status]}</td><td>{fmtDate(i.trigger_event_at)}</td><td>{i.follow_ups_so_far}</td></tr>)}</tbody></table>
        </Modal>
      )}
      {edit && (
        <Modal title={edit.id ? 'Edit rule' : 'Add rule'} onClose={() => setEdit(null)}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="md:col-span-2"><ErrorBox error={err} /></div>
            <Field label="Name"><input className="input" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            <Field label="Trigger"><select className="input" value={edit.trigger} onChange={(e) => setEdit({ ...edit, trigger: e.target.value })}>{Object.entries(TRIGGERS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <Field label="Wait days"><input className="input" type="number" value={edit.wait_days} onChange={(e) => setEdit({ ...edit, wait_days: e.target.value })} /></Field>
            <Field label="Maximum follow-ups"><input className="input" type="number" value={edit.max_follow_ups} onChange={(e) => setEdit({ ...edit, max_follow_ups: e.target.value })} /></Field>
            <Field label="Action"><select className="input" value={edit.action} onChange={(e) => setEdit({ ...edit, action: e.target.value })}><option value="create_task">Create task for lead owner</option><option value="send_email">Send follow-up email</option></select></Field>
            <label className="text-sm"><input type="checkbox" checked={edit.is_active} onChange={(e) => setEdit({ ...edit, is_active: e.target.checked })} /> Active</label>
            {edit.action === 'send_email' && <>
              <div className="md:col-span-2"><Field label="Email subject"><input className="input" value={edit.email_subject || ''} onChange={(e) => setEdit({ ...edit, email_subject: e.target.value })} /></Field></div>
              <div className="md:col-span-2"><Field label="Email body ({{student_name}}, {{course_name}}, {{course_link}}…)"><textarea className="input" rows={4} value={edit.email_body || ''} onChange={(e) => setEdit({ ...edit, email_body: e.target.value })} /></Field></div>
            </>}
            <button className="btn" onClick={save}>Save</button>
          </div>
        </Modal>
      )}
    </div>
  )
}
