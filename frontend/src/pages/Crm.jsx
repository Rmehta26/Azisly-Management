import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, Notice, useAsync } from '../components/ui'
import { LeadModal } from './Leads'
import { EmailActivity } from '../components/EmailTracking'

// Candidate details, mobile number and consent (opt-ins are recorded in the consent history).
function ContactModal({ student, onClose, onSaved }) {
  const [v, setV] = useState({
    full_name: student.full_name || '', qualification: student.qualification_raw || (student.qualification !== 'Unknown' ? student.qualification : '') || '',
    passing_year: student.passing_year_raw || student.passing_year || '', college: student.college || '',
    mobile: student.mobile || '', email_opt_in: student.email_opt_in, whatsapp_opt_in: student.whatsapp_opt_in,
  })
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const t = (x) => String(x ?? '').trim() || null
  const save = async () => {
    setErr(null); setBusy(true)
    try {
      await api(`/students/${student.id}`, { method: 'PATCH', body: { ...v, full_name: t(v.full_name) || student.full_name, qualification: t(v.qualification), passing_year: t(v.passing_year), college: t(v.college), mobile: t(v.mobile) } })
      onSaved()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal title={`Candidate details — ${student.full_name}`} onClose={onClose}>
      <div className="space-y-3 text-sm">
        <ErrorBox error={err} />
        <Field label="Full name"><input className="input" value={v.full_name} onChange={(e) => setV({ ...v, full_name: e.target.value })} /></Field>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Qualification"><input className="input" value={v.qualification} placeholder="e.g. B.Tech, MBA" onChange={(e) => setV({ ...v, qualification: e.target.value })} /></Field>
          <Field label="Batch (passing year)"><input className="input" value={v.passing_year} placeholder="e.g. 2025" onChange={(e) => setV({ ...v, passing_year: e.target.value })} /></Field>
        </div>
        <Field label="College"><input className="input" value={v.college} onChange={(e) => setV({ ...v, college: e.target.value })} /></Field>
        <Field label="Mobile / WhatsApp number"><input className="input" value={v.mobile} placeholder="e.g. 9876543210" onChange={(e) => setV({ ...v, mobile: e.target.value })} /></Field>
        <label className="block"><input type="checkbox" checked={v.whatsapp_opt_in} onChange={(e) => setV({ ...v, whatsapp_opt_in: e.target.checked })} /> Agreed to receive WhatsApp messages</label>
        <label className="block"><input type="checkbox" checked={v.email_opt_in} onChange={(e) => setV({ ...v, email_opt_in: e.target.checked })} /> Agreed to receive emails</label>
        <button className="btn" disabled={busy} onClick={save}>Save</button>
      </div>
    </Modal>
  )
}

export default function Crm() {
  const { studentId } = useParams()
  return studentId ? <Profile id={studentId} /> : <Search />
}

function Search() {
  const { user } = useAuth()
  const [q, setQ] = useState('')
  const [term, setTerm] = useState('')
  const nav = useNavigate()
  const res = useAsync(() => (term ? api('/leads', { params: { q: term, page_size: 50 } }) : Promise.resolve(null)), [term])
  const students = {}
  ;(res.data?.items || []).forEach((l) => { (students[l.student_id] ||= { ...l, courses: [] }).courses.push(l) })
  return (
    <div className="space-y-4">
      <h1 className="h1">Candidate profiles</h1>
      <form className="card flex gap-2" onSubmit={(e) => { e.preventDefault(); setTerm(q) }}>
        <input className="input" placeholder="Search candidate by name, email or phone" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn">Search</button>
      </form>
      {user.role === 'employee' && <p className="text-sm text-slate-500">You can open profiles of candidates whose leads are assigned to you.</p>}
      <ErrorBox error={res.error} />
      <div className="grid gap-3 md:grid-cols-2">
        {Object.values(students).map((s) => (
          <button key={s.student_id} className="card text-left hover:border-brand-500" onClick={() => nav(`/crm/${s.student_id}`)}>
            <div className="font-semibold">{s.student_name}</div>
            <div className="text-sm text-slate-500">{s.email} · {s.mobile}</div>
            <div className="mt-1 text-sm">{s.qualification} · {s.passing_year || 'Unknown'} · {s.college || '—'}</div>
            <div className="mt-2 flex flex-wrap gap-1">{s.courses.map((c) => <span key={c.id} className="badge">{c.course_name}: {c.status_label}</span>)}</div>
          </button>
        ))}
      </div>
    </div>
  )
}

function EraseModal({ student, onClose, onDone }) {
  const [reason, setReason] = useState('')
  const [confirm, setConfirm] = useState('')
  const [err, setErr] = useState(null)
  return (
    <Modal title="Erase personal data (DPDP)" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <Notice tone="amber">This permanently removes <b>{student.full_name}</b>'s name, email, phone, college, location, skills, message
          contents and the copies held in import previews. Anonymous lead statistics and the audit record are kept, and opt-outs keep
          being honoured. <b>This cannot be undone.</b></Notice>
        <ErrorBox error={err} />
        <Field label="Reason (e.g. erasure request received on …)"><input className="input" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
        <Field label={`Type the candidate's name to confirm: ${student.full_name}`}><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
        <button className="btn-danger" disabled={!reason.trim() || confirm.trim() !== student.full_name.trim()} onClick={async () => {
          try { const r = await api(`/students/${student.id}/erase`, { method: 'POST', body: { reason, confirm_name: confirm } }); onDone(r) } catch (e) { setErr(e.message) }
        }}>Erase permanently</button>
      </div>
    </Modal>
  )
}

const CONTACT_WAYS = ['Phone call', 'WhatsApp message', 'Walk-in', 'Email reply', 'Website / form', 'Referral', 'Social media', 'Other']

// Candidates who reach us outside the Mergo email (call, WhatsApp, walk-in...) are assigned by hand.
function ManualAssignModal({ student, onClose, onDone }) {
  const courses = useAsync(() => api('/courses', { params: { include_inactive: false } }), [])
  const employees = useAsync(() => api('/employees'), [])
  const first = student.leads.find((l) => !l.assigned_employee_name) || student.leads[0]
  const [courseId, setCourseId] = useState(first ? String(first.course_id) : '')
  const [emp, setEmp] = useState('')
  const [way, setWay] = useState(CONTACT_WAYS[0])
  const [note, setNote] = useState('')
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const existing = student.leads.find((l) => String(l.course_id) === courseId)
  const save = async () => {
    setErr(null); setBusy(true)
    try {
      let leadId = existing?.id
      if (!leadId) {  // no lead for this course yet: create it first
        await api('/leads/from-students', { method: 'POST', body: { course_id: Number(courseId), student_ids: [student.id], source: `contacted us: ${way}` } })
        const fresh = await api(`/students/${student.id}`)
        leadId = fresh.leads.find((l) => String(l.course_id) === courseId)?.id
      }
      await api('/assignments/reassign', { method: 'POST', body: { lead_ids: [leadId], to_employee_id: Number(emp), notify: true,
        reason: `Contacted us via ${way.toLowerCase()}${note.trim() ? `: ${note.trim()}` : ''}` } })
      onDone()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <Modal title="Assign a candidate who contacted us" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <p className="text-slate-600">Use this when {student.full_name} reached us another way than the Mergo email. Leads from the email are assigned automatically when the candidate opens, clicks or replies.</p>
        <ErrorBox error={err} />
        <Field label="Course"><select className="input" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
          <option value="">Select…</option>
          {(courses.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select></Field>
        {existing?.assigned_employee_name && <Notice tone="amber">This lead is already with {existing.assigned_employee_name}; saving moves it.</Notice>}
        <Field label="Give to"><select className="input" value={emp} onChange={(e) => setEmp(e.target.value)}>
          <option value="">Select…</option>
          {(employees.data || []).filter((e) => e.status === 'active').map((e) => <option key={e.id} value={e.id}>{e.full_name}</option>)}
        </select></Field>
        <Field label="How did they contact us?"><select className="input" value={way} onChange={(e) => setWay(e.target.value)}>{CONTACT_WAYS.map((w) => <option key={w}>{w}</option>)}</select></Field>
        <Field label="Note (optional)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. called asking about fees" /></Field>
        <button className="btn" disabled={busy || !courseId || !emp} onClick={save}>Assign</button>
      </div>
    </Modal>
  )
}

function Profile({ id }) {
  const { user } = useAuth()
  const st = useAsync(() => api(`/students/${id}`), [id])
  const [lead, setLead] = useState(null)
  const [assign, setAssign] = useState(false)
  const [erase, setErase] = useState(false)
  const [erased, setErased] = useState(null)
  const [editContact, setEditContact] = useState(false)
  if (st.error) return <ErrorBox error={st.error} />
  if (!st.data) return <div className="text-slate-500">Loading…</div>
  const s = st.data
  return (
    <div className="space-y-4">
      <Link to={user.role === 'employee' ? '/leads' : '/students'} className="text-sm text-brand-600">← Back</Link>
      <div className="card">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div><h1 className="h1">{s.full_name}</h1><div className="text-sm text-slate-500">{s.student_code} · added {fmtDate(s.created_at)} · source {s.data_source || '—'}</div></div>
          <div className="flex flex-wrap items-center gap-1">
            {s.erased_at && <span className="badge bg-red-100 text-red-700">Personal data erased {fmtDate(s.erased_at)}</span>}
            {user.role !== 'employee' && !s.erased_at && <button className="btn-secondary" onClick={() => setEditContact(true)}>Edit details</button>}
            {user.role === 'admin' && !s.erased_at && <button className="btn-secondary text-red-700" onClick={() => setErase(true)}>Erase personal data</button>}
            <span className={`badge ${s.email_opt_in ? 'bg-emerald-100 text-emerald-800' : 'bg-red-100 text-red-700'}`}>Email {s.email_opt_in ? 'opted in' : 'opted out'}</span>
            <span className={`badge ${s.whatsapp_opt_in ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200'}`}>WhatsApp {s.whatsapp_opt_in ? 'opted in' : 'no opt-in'}</span>
          </div>
        </div>
        {editContact && <ContactModal student={s} onClose={() => setEditContact(false)} onSaved={() => { setEditContact(false); st.reload() }} />}
        <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2 xl:grid-cols-4 [&_dd]:break-all">
          <div><dt className="label">Email</dt><dd className={s.email_valid ? '' : 'text-red-600'}>{s.email || '—'}</dd></div>
          <div><dt className="label">Mobile</dt><dd className={s.mobile_valid ? '' : 'text-red-600'}>{s.mobile || '—'}</dd></div>
          <div><dt className="label">Academic qualification</dt><dd>{s.qualification} <span className="text-xs text-slate-400">{s.qualification_raw}</span></dd></div>
          <div><dt className="label">Graduation batch</dt><dd>{s.passing_year || 'Unknown'}</dd></div>
          <div><dt className="label">College</dt><dd>{s.college || '—'}</dd></div>
          <div><dt className="label">Location</dt><dd>{s.location || '—'}</dd></div>
          <div className="md:col-span-2"><dt className="label">Skills</dt><dd>{s.skills || '—'}</dd></div>
        </dl>
      </div>
      <div className="card overflow-x-auto">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <h2 className="h2">Azisly.ai course leads</h2>
          {user.role !== 'employee' && !s.erased_at && <button className="btn-secondary" onClick={() => setAssign(true)}>Assign (contacted us directly)</button>}
        </div>
        {assign && <ManualAssignModal student={s} onClose={() => setAssign(false)} onDone={() => { setAssign(false); st.reload() }} />}
        <table className="table">
          <thead><tr><th>Lead</th><th>Course</th><th>Status</th><th>Interest</th><th>Owner</th><th>Last contacted</th><th>Next follow-up</th><th>Converted</th><th /></tr></thead>
          <tbody>{s.leads.map((l) => <tr key={l.id}><td>{l.lead_code}</td><td className="font-medium">{l.course_name}</td><td><Badge value={l.status} /></td><td>{l.interest_level || '—'}</td><td>{l.assigned_employee_name || 'Unassigned'}</td><td>{fmtDate(l.last_contacted_at)}</td><td>{fmtDate(l.next_follow_up_at)}</td><td>{fmtDate(l.converted_at)}</td><td><button className="btn-secondary" onClick={() => setLead(l.id)}>Manage</button></td></tr>)}</tbody>
        </table>
        {!s.leads.length && <p className="text-sm text-slate-500">No course leads{user.role === 'employee' ? ' assigned to you' : ''}.</p>}
      </div>
      <EmailActivity student={s} onChange={st.reload} />
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="card lg:col-span-2">
          <h2 className="h2 mb-2">Communication history</h2>
          <ul className="max-h-96 space-y-2 overflow-auto text-sm">
            {s.communications.map((c) => <li key={c.id} className="rounded border p-2"><span className="badge mr-1">{c.channel}</span>{c.direction && <span className="badge mr-1">{c.direction}</span>}{c.simulated && <span className="badge mr-1 bg-violet-100 text-violet-800">simulated</span>}<span className="text-xs text-slate-500">{fmtDate(c.created_at)}</span><div className="whitespace-pre-wrap">{c.subject ? <b>{c.subject} </b> : null}{c.content}</div></li>)}
            {!s.communications.length && <li className="text-slate-400">No communication yet</li>}
          </ul>
        </div>
        <div className="card space-y-3">
          <div><h2 className="h2 mb-1">Email engagement</h2>{s.email_events.map((e, i) => <div key={i} className="text-sm">{e.event} · {e.campaign || ''} <span className="text-xs text-slate-500">{fmtDate(e.at)}</span></div>)}{!s.email_events.length && <div className="text-sm text-slate-400">None</div>}</div>
          <div><h2 className="h2 mb-1">WhatsApp</h2>{s.whatsapp_events.map((e, i) => <div key={i} className="text-sm">{e.direction} {e.event}{e.simulated ? ' (simulated)' : ''} {e.text ? `“${e.text}”` : ''} <span className="text-xs text-slate-500">{fmtDate(e.at)}</span></div>)}{!s.whatsapp_events.length && <div className="text-sm text-slate-400">None</div>}</div>
          <div><h2 className="h2 mb-1">Consent records</h2>{s.consents.map((c, i) => <div key={i} className="text-sm">{c.channel}: {c.status} ({c.source}) <span className="text-xs text-slate-500">{fmtDate(c.at)}</span></div>)}</div>
        </div>
      </div>
      {lead && <LeadModal id={lead} onClose={() => { setLead(null); st.reload() }} />}
      {erase && <EraseModal student={s} onClose={() => setErase(false)} onDone={(r) => { setErase(false); setErased(r); st.reload() }} />}
      {erased && <Notice tone="green">Erased. {erased.import_rows_cleared} import preview rows and {erased.communications_cleared} message records cleared. {erased.note}</Notice>}
    </div>
  )
}
