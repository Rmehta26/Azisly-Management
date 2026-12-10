import { useState } from 'react'
import { api, fmtDate, STATUS_LABELS } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, Notice, useAsync } from '../components/ui'
import { LeadModal } from './Leads'

export default function FollowUps() {
  const { user, salesView } = useAuth()
  const isMgr = user.role !== 'employee'
  const mine = salesView ? user.employee_id : undefined  // "My sales view": only my follow-ups
  const [status, setStatus] = useState('pending')
  const [due, setDue] = useState('')
  const [open, setOpen] = useState(null)
  const list = useAsync(() => api('/follow-ups', { params: { status, due: due || undefined, employee_id: mine } }), [status, due, mine])
  const mark = async (id, s) => { await api(`/follow-ups/${id}`, { method: 'PATCH', body: { status: s } }); list.reload() }
  return (
    <div className="space-y-4">
      <h1 className="h1">Follow-ups</h1>
      <div className="card flex flex-wrap gap-3">
        <Field label="Status"><select className="input" value={status} onChange={(e) => setStatus(e.target.value)}><option value="pending">Pending</option><option value="done">Done</option><option value="cancelled">Cancelled</option><option value="all">All</option></select></Field>
        <Field label="Due"><select className="input" value={due} onChange={(e) => setDue(e.target.value)}><option value="">Any</option><option value="overdue">Overdue</option></select></Field>
      </div>
      <div className="card overflow-x-auto">
        <ErrorBox error={list.error} />
        <table className="table">
          <thead><tr><th>Due</th><th>Candidate</th><th>Contact</th><th>Lead status</th><th>Source</th><th>Notes</th><th>Status</th><th /></tr></thead>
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

const TRIGGERS = {
  opened_no_response: 'Opened the mail, no reply yet',
  clicked_no_conversion: 'Clicked a link, not converted',
  responded: 'Replied to the mail',
}
const ACTIONS = {
  mergo_export: 'Export list for Mergo (send from Gmail)',
  whatsapp: 'Send WhatsApp template',
  create_task: 'Create task for lead owner',
  send_email: 'Send email from platform (SMTP)',
}

function Rules({ onRun }) {
  const rules = useAsync(() => api('/follow-ups/rules'), [])
  const courses = useAsync(() => api('/courses'), [])
  const settings = useAsync(() => api('/settings'), [])
  const templates = settings.data?.whatsapp_templates || []
  const [edit, setEdit] = useState(null)
  const [eligible, setEligible] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const save = async () => {
    setErr(null)
    try {
      const params = Array.isArray(edit.whatsapp_params) ? edit.whatsapp_params : (edit.whatsapp_params || '').split(',').map((s) => s.trim()).filter(Boolean)
      const body = { ...edit, wait_days: Number(edit.wait_days), max_follow_ups: Number(edit.max_follow_ups), course_id: edit.course_id ? Number(edit.course_id) : null, whatsapp_params: params }
      if (edit.id) await api(`/follow-ups/rules/${edit.id}`, { method: 'PUT', body }); else await api('/follow-ups/rules', { method: 'POST', body })
      setEdit(null); rules.reload()
    } catch (e) { setErr(e.message) }
  }
  const exportMergo = async (r) => {
    setErr(null)
    try {
      const res = await api(`/follow-ups/rules/${r.id}/mergo-export`, { method: 'POST', raw: true })
      const n = Number(res.headers.get('X-Row-Count') || 0)
      if (!n) { setMsg(`${r.name}: nobody qualifies right now.`); return }
      const blob = await res.blob()
      const name = (res.headers.get('content-disposition') || '').match(/filename="?([^";]+)"?/)?.[1] || 'Mergo_followup.xlsx'
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; a.click()
      setMsg(`${r.name}: ${n} candidates exported for Mergo. Open the file as a Google Sheet and send with Mergo; they won't be exported again until the wait period passes (max ${r.max_follow_ups}).`)
      onRun()
    } catch (e) { setErr(e.message) }
  }
  const courseName = (id) => (courses.data || []).find((c) => c.id === id)?.name || 'All courses'
  return (
    <div className="card space-y-3">
      <div className="flex items-center justify-between">
        <h2 className="h2">Automated follow-up rules</h2>
        <button className="btn-secondary" onClick={() => setEdit({ name: '', trigger: 'opened_no_response', wait_days: 3, max_follow_ups: 1, action: 'mergo_export', email_subject: '', email_body: '', whatsapp_template: '', whatsapp_language: 'en', whatsapp_params: '', course_id: '', is_active: true })}>Add rule</button>
      </div>
      <p className="text-xs text-slate-500">Driven by the Mergo sheets you import (Integrations → Mergo). Only candidates who opened, clicked or replied qualify; unsubscribed candidates never do. Rules that export for Mergo need you to download the file; the others also run automatically every hour.</p>
      {msg && <Notice tone="green">{msg}</Notice>}
      <ErrorBox error={!edit ? err : null} />
      <div className="overflow-x-auto">
        <table className="table">
          <thead><tr><th>Rule</th><th>Who</th><th>Course</th><th>Wait (days)</th><th>Max</th><th>Action</th><th>Active</th><th /></tr></thead>
          <tbody>{(rules.data || []).map((r) => (
            <tr key={r.id}><td>{r.name}</td><td>{TRIGGERS[r.trigger]}</td><td>{courseName(r.course_id)}</td><td>{r.wait_days}</td><td>{r.max_follow_ups}</td><td>{ACTIONS[r.action]}</td><td>{r.is_active ? 'Yes' : 'No'}</td>
              <td className="space-x-1 whitespace-nowrap">
                <button className="btn-secondary" onClick={async () => setEligible(await api(`/follow-ups/rules/${r.id}/eligible`))}>Who qualifies</button>
                {r.action === 'mergo_export'
                  ? <button className="btn" onClick={() => exportMergo(r)}>Download Mergo file</button>
                  : <button className="btn-secondary" onClick={async () => { try { const x = await api(`/follow-ups/rules/${r.id}/run`, { method: 'POST' }); setMsg(`${r.name}: ${x.eligible} qualified, ${x.follow_ups_created} follow-ups, ${x.messages_sent} messages sent${x.skipped_daily_limit ? `, ${x.skipped_daily_limit} held by daily limit` : ''}.`); onRun() } catch (e) { setErr(e.message) } }}>Run now</button>}
                <button className="btn-secondary" onClick={() => setEdit({ ...r, course_id: r.course_id || '', whatsapp_params: (r.whatsapp_params || []).join(', ') })}>Edit</button>
              </td></tr>))}</tbody>
        </table>
      </div>
      {eligible && (
        <Modal title={`Who qualifies for “${eligible.rule.name}” (${eligible.count})`} onClose={() => setEligible(null)} wide>
          <table className="table"><thead><tr><th>Candidate</th><th>Email</th><th>Mobile</th><th>Lead status</th><th>Event at</th><th>Follow-ups so far</th></tr></thead>
            <tbody>{eligible.items.map((i) => <tr key={i.lead_id}><td>{i.student_name}</td><td>{i.email}</td><td>{i.mobile}</td><td>{STATUS_LABELS[i.status]}</td><td>{fmtDate(i.trigger_event_at)}</td><td>{i.follow_ups_so_far}</td></tr>)}</tbody></table>
        </Modal>
      )}
      {edit && (
        <Modal title={edit.id ? 'Edit rule' : 'Add rule'} onClose={() => setEdit(null)}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="md:col-span-2"><ErrorBox error={err} /></div>
            <Field label="Name"><input className="input" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
            <Field label="Who gets it"><select className="input" value={edit.trigger} onChange={(e) => setEdit({ ...edit, trigger: e.target.value })}>{Object.entries(TRIGGERS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <Field label="Course"><select className="input" value={edit.course_id} onChange={(e) => setEdit({ ...edit, course_id: e.target.value })}><option value="">All courses</option>{(courses.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Wait after the event (days)"><input className="input" type="number" value={edit.wait_days} onChange={(e) => setEdit({ ...edit, wait_days: e.target.value })} /></Field>
            <Field label="Maximum follow-ups per candidate"><input className="input" type="number" value={edit.max_follow_ups} onChange={(e) => setEdit({ ...edit, max_follow_ups: e.target.value })} /></Field>
            <Field label="What to do"><select className="input" value={edit.action} onChange={(e) => setEdit({ ...edit, action: e.target.value })}>{Object.entries(ACTIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <label className="text-sm"><input type="checkbox" checked={edit.is_active} onChange={(e) => setEdit({ ...edit, is_active: e.target.checked })} /> Active</label>
            {edit.action === 'send_email' && <>
              <div className="md:col-span-2"><Field label="Email subject"><input className="input" value={edit.email_subject || ''} onChange={(e) => setEdit({ ...edit, email_subject: e.target.value })} /></Field></div>
              <div className="md:col-span-2"><Field label="Email body ({{student_name}}, {{course_name}}, {{course_link}}…)"><textarea className="input" rows={4} value={edit.email_body || ''} onChange={(e) => setEdit({ ...edit, email_body: e.target.value })} /></Field></div>
            </>}
            {edit.action === 'whatsapp' && <>
              {templates.length ? (
                <Field label="Approved template"><select className="input" value={`${edit.whatsapp_template || ''}|${edit.whatsapp_language || 'en'}`} onChange={(e) => { const [n, l] = e.target.value.split('|'); setEdit({ ...edit, whatsapp_template: n, whatsapp_language: l }) }}>
                  <option value="|en">Select…</option>{templates.map((t) => <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>{t.name} ({t.params} params)</option>)}</select></Field>
              ) : <Field label="Template name"><input className="input" value={edit.whatsapp_template || ''} onChange={(e) => setEdit({ ...edit, whatsapp_template: e.target.value })} /></Field>}
              <Field label="Parameters (comma separated)"><input className="input" value={edit.whatsapp_params || ''} onChange={(e) => setEdit({ ...edit, whatsapp_params: e.target.value })} placeholder="{{student_name}}, {{course_name}}" /></Field>
            </>}
            {edit.action === 'mergo_export' && <p className="text-xs text-slate-500 md:col-span-2">You'll download a Mergo-ready file of the qualifying candidates from this page, open it as a Google Sheet and send with Mergo. Each candidate is exported at most "Maximum follow-ups" times.</p>}
            <button className="btn" onClick={save}>Save</button>
          </div>
        </Modal>
      )}
    </div>
  )
}
