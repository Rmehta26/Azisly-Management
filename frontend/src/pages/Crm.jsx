import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, Notice, useAsync } from '../components/ui'
import { LeadModal } from './Leads'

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
      <h1 className="h1">CRM</h1>
      <form className="card flex gap-2" onSubmit={(e) => { e.preventDefault(); setTerm(q) }}>
        <input className="input" placeholder="Search student by name, email or phone" value={q} onChange={(e) => setQ(e.target.value)} />
        <button className="btn">Search</button>
      </form>
      {user.role === 'employee' && <p className="text-sm text-slate-500">You can open profiles of students whose leads are assigned to you.</p>}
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
        <Field label={`Type the student's name to confirm: ${student.full_name}`}><input className="input" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></Field>
        <button className="btn-danger" disabled={!reason.trim() || confirm.trim() !== student.full_name.trim()} onClick={async () => {
          try { const r = await api(`/students/${student.id}/erase`, { method: 'POST', body: { reason, confirm_name: confirm } }); onDone(r) } catch (e) { setErr(e.message) }
        }}>Erase permanently</button>
      </div>
    </Modal>
  )
}

function Profile({ id }) {
  const { user } = useAuth()
  const st = useAsync(() => api(`/students/${id}`), [id])
  const [lead, setLead] = useState(null)
  const [erase, setErase] = useState(false)
  const [erased, setErased] = useState(null)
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
            {user.role === 'admin' && !s.erased_at && <button className="btn-secondary text-red-700" onClick={() => setErase(true)}>Erase personal data</button>}
            <span className={`badge ${s.email_opt_in ? 'bg-emerald-100 text-emerald-800' : 'bg-red-100 text-red-700'}`}>Email {s.email_opt_in ? 'opted in' : 'opted out'}</span>
            <span className={`badge ${s.whatsapp_opt_in ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-200'}`}>WhatsApp {s.whatsapp_opt_in ? 'opted in' : 'no opt-in'}</span>
          </div>
        </div>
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
        <h2 className="h2 mb-2">Azisly.ai course leads</h2>
        <table className="table">
          <thead><tr><th>Lead</th><th>Course</th><th>Status</th><th>Interest</th><th>Owner</th><th>Last contacted</th><th>Next follow-up</th><th>Converted</th><th /></tr></thead>
          <tbody>{s.leads.map((l) => <tr key={l.id}><td>{l.lead_code}</td><td className="font-medium">{l.course_name}</td><td><Badge value={l.status} /></td><td>{l.interest_level || '—'}</td><td>{l.assigned_employee_name || 'Unassigned'}</td><td>{fmtDate(l.last_contacted_at)}</td><td>{fmtDate(l.next_follow_up_at)}</td><td>{fmtDate(l.converted_at)}</td><td><button className="btn-secondary" onClick={() => setLead(l.id)}>Manage</button></td></tr>)}</tbody>
        </table>
        {!s.leads.length && <p className="text-sm text-slate-500">No course leads{user.role === 'employee' ? ' assigned to you' : ''}.</p>}
      </div>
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
