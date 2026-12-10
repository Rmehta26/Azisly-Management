import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, BATCHES, download, QUALIFICATIONS, STATUS_LABELS } from '../api'
import { ErrorBox, Field, Modal, MultiSelect, Notice, Pager, useAsync } from '../components/ui'

const EMPTY = { q: '', qualification: [], passing_year: [], college: '', location: '', course_interest: [], lead_status: [],
  assigned_employee: [], has_email: '', has_phone: '', year_from: '', year_to: '' }

export function toSpec(f) {
  const c = []
  if (f.q) c.push({ field: 'search', value: f.q })
  if (f.qualification.length) c.push({ field: 'qualification', value: f.qualification })
  if (f.passing_year.length) c.push({ field: 'passing_year', value: f.passing_year })
  if (f.year_from || f.year_to) c.push({ field: 'passing_year', operator: 'between', value: [f.year_from || null, f.year_to || null] })
  if (f.college) c.push({ field: 'college', operator: 'contains', value: f.college })
  if (f.location) c.push({ field: 'location', operator: 'contains', value: f.location })
  if (f.course_interest.length) c.push({ field: 'course_interest', value: f.course_interest })
  if (f.lead_status.length) c.push({ field: 'lead_status', value: f.lead_status })
  if (f.assigned_employee.length) c.push({ field: 'assigned_employee', value: f.assigned_employee })
  if (f.has_email !== '') c.push({ field: 'has_email', value: f.has_email === 'yes' })
  if (f.has_phone !== '') c.push({ field: 'has_phone', value: f.has_phone === 'yes' })
  return { op: f.op || 'and', conditions: c }
}

export function StudentFilters({ f, setF, courses = [], employees = [] }) {
  const set = (k) => (v) => setF({ ...f, [k]: v })
  return (
    <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
      <Field label="Search name / email / phone"><input className="input" value={f.q} onChange={(e) => set('q')(e.target.value)} /></Field>
      <Field label="College contains"><input className="input" value={f.college} onChange={(e) => set('college')(e.target.value)} /></Field>
      <Field label="Location contains"><input className="input" value={f.location} onChange={(e) => set('location')(e.target.value)} /></Field>
      <Field label="Academic qualification"><MultiSelect options={QUALIFICATIONS} value={f.qualification} onChange={set('qualification')} /></Field>
      <Field label="Passing batch"><MultiSelect options={BATCHES} value={f.passing_year} onChange={set('passing_year')} /></Field>
      <Field label="Custom batch range">
        <div className="flex gap-2">
          <input className="input" placeholder="From" value={f.year_from} onChange={(e) => set('year_from')(e.target.value)} />
          <input className="input" placeholder="To" value={f.year_to} onChange={(e) => set('year_to')(e.target.value)} />
        </div>
      </Field>
      <Field label="Azisly.ai course interest">
        <MultiSelect options={[...courses.map((c) => ({ value: String(c.id), label: c.name })), { value: 'multiple', label: 'Multiple courses' }, { value: 'not_assigned', label: 'Not assigned' }]}
          value={f.course_interest} onChange={set('course_interest')} />
      </Field>
      <Field label="Lead status"><MultiSelect options={Object.entries(STATUS_LABELS).map(([value, label]) => ({ value, label }))} value={f.lead_status} onChange={set('lead_status')} /></Field>
      <Field label="Assigned employee">
        <MultiSelect options={[...employees.map((e) => ({ value: String(e.id), label: e.full_name })), { value: 'unassigned', label: 'Unassigned' }]}
          value={f.assigned_employee} onChange={set('assigned_employee')} />
      </Field>
      <Field label="Email available">
        <select className="input" value={f.has_email} onChange={(e) => set('has_email')(e.target.value)}><option value="">Any</option><option value="yes">Yes</option><option value="no">No</option></select>
      </Field>
      <Field label="Phone available">
        <select className="input" value={f.has_phone} onChange={(e) => set('has_phone')(e.target.value)}><option value="">Any</option><option value="yes">Yes</option><option value="no">No</option></select>
      </Field>
      <Field label="Combine filters with">
        <select className="input" value={f.op || 'and'} onChange={(e) => set('op')(e.target.value)}><option value="and">AND (all must match)</option><option value="or">OR (any matches)</option></select>
      </Field>
    </div>
  )
}

export default function Students() {
  const [f, setF] = useState(EMPTY)
  const [applied, setApplied] = useState(EMPTY)
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState([])
  const [modal, setModal] = useState(null)
  const [msg, setMsg] = useState(null)
  const courses = useAsync(() => api('/courses'), [])
  const employees = useAsync(() => api('/employees'), [])
  const list = useAsync(() => api('/students/search', { method: 'POST', body: { filters: toSpec(applied), page, page_size: 50 } }), [applied, page])
  const items = list.data?.items || []
  const toggle = (id) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]))

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="h1">Students</h1>
        <div className="flex flex-wrap gap-2">
          <Link to="/imports" className="btn-secondary">Import students</Link>
          <button className="btn-secondary" onClick={() => setModal('segment')}>Save as segment</button>
          <button className="btn-secondary" onClick={async () => { const r = await api('/students/export', { method: 'POST', body: { filters: toSpec(applied) }, raw: true }); const b = await r.blob(); const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = 'Azisly_Students.xlsx'; a.click() }}>Export to Excel</button>
          <button className="btn-secondary" onClick={() => setModal('duplicates')}>Duplicates</button>
          <button className="btn-secondary" onClick={() => setModal('create')}>Add student</button>
        </div>
      </div>
      <div className="card space-y-3">
        <StudentFilters f={f} setF={setF} courses={courses.data || []} employees={employees.data || []} />
        <div className="flex gap-2">
          <button className="btn" onClick={() => { setApplied(f); setPage(1); setSelected([]) }}>Apply filters</button>
          <button className="btn-secondary" onClick={() => { setF(EMPTY); setApplied(EMPTY); setPage(1) }}>Reset</button>
        </div>
      </div>
      {msg && <Notice tone="green">{msg}</Notice>}
      <div className="card">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="text-sm text-slate-600">{selected.length} selected</span>
          <button className="btn" disabled={!selected.length && !list.data?.total} onClick={() => setModal('leads')}>Create course leads</button>
          <button className="btn-secondary" disabled={!selected.length} onClick={() => setModal('bulk')}>Bulk update</button>
        </div>
        <ErrorBox error={list.error} />
        <div className="overflow-x-auto">
          <table className="table">
            <thead><tr><th><input type="checkbox" onChange={(e) => setSelected(e.target.checked ? items.map((s) => s.id) : [])} /></th>
              <th>Name</th><th>Email</th><th>Mobile</th><th>Qualification</th><th>Batch</th><th>College</th><th>Location</th><th>Course leads</th></tr></thead>
            <tbody>
              {items.map((s) => (
                <tr key={s.id} className={s.needs_review ? 'bg-amber-50' : ''}>
                  <td><input type="checkbox" checked={selected.includes(s.id)} onChange={() => toggle(s.id)} /></td>
                  <td><Link className="font-medium text-brand-600 hover:underline" to={`/crm/${s.id}`}>{s.full_name}</Link><div className="text-xs text-slate-400">{s.student_code}</div></td>
                  <td className={s.email_valid ? '' : 'text-red-600'}>{s.email || '—'}</td>
                  <td className={s.mobile_valid ? '' : 'text-red-600'}>{s.mobile || '—'}</td>
                  <td>{s.qualification}</td><td>{s.passing_year || 'Unknown'}</td><td>{s.college || '—'}</td><td>{s.location || '—'}</td>
                  <td>{s.leads.map((l) => <div key={l.id} className="text-xs"><span className="font-medium">{l.course_name}</span>: {l.status_label}{l.assigned_employee_name ? ` · ${l.assigned_employee_name}` : ''}</div>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Pager page={page} total={list.data?.total} pageSize={50} onPage={setPage} />
      </div>
      {modal === 'leads' && <CreateLeadsModal courses={courses.data || []} selected={selected} spec={toSpec(applied)} total={list.data?.total} onClose={() => setModal(null)} onDone={(m) => { setMsg(m); setModal(null); list.reload() }} />}
      {modal === 'bulk' && <BulkModal selected={selected} onClose={() => setModal(null)} onDone={(m) => { setMsg(m); setModal(null); list.reload() }} />}
      {modal === 'segment' && <SegmentModal spec={toSpec(applied)} courses={courses.data || []} employees={employees.data || []} onClose={() => setModal(null)} onDone={(m) => { setMsg(m); setModal(null) }} />}
      {modal === 'duplicates' && <DuplicatesModal onClose={() => setModal(null)} />}
      {modal === 'create' && <CreateStudentModal onClose={() => setModal(null)} onDone={(m) => { setMsg(m); setModal(null); list.reload() }} />}
    </div>
  )
}

function CreateLeadsModal({ courses, selected, spec, total, onClose, onDone }) {
  const [courseId, setCourseId] = useState(courses.find((c) => c.status === 'active')?.id || '')
  const [scope, setScope] = useState(selected.length ? 'selected' : 'all')
  const [err, setErr] = useState(null)
  const submit = async () => {
    try {
      const body = { course_id: Number(courseId), ...(scope === 'selected' ? { student_ids: selected } : { filters: spec }) }
      const r = await api('/leads/from-students', { method: 'POST', body })
      onDone(`${r.created} new ${r.course} leads created (${r.already_existing} already existed).`)
    } catch (e) { setErr(e.message) }
  }
  return (
    <Modal title="Create course-specific leads" onClose={onClose}>
      <div className="space-y-3">
        <ErrorBox error={err} />
        <Field label="Azisly.ai course"><select className="input" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
          {courses.filter((c) => c.status === 'active').map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        <Field label="Students">
          <select className="input" value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="selected" disabled={!selected.length}>Selected students ({selected.length})</option>
            <option value="all">All students matching filters ({total})</option>
          </select>
        </Field>
        <p className="text-xs text-slate-500">The student's academic qualification is not changed. Existing leads for the same course are skipped.</p>
        <button className="btn" onClick={submit} disabled={!courseId}>Create leads</button>
      </div>
    </Modal>
  )
}

function BulkModal({ selected, onClose, onDone }) {
  const [field, setField] = useState('location')
  const [value, setValue] = useState('')
  const [err, setErr] = useState(null)
  const submit = async () => {
    let v = value
    if (['email_opt_in', 'whatsapp_opt_in', 'needs_review'].includes(field)) v = value === 'true'
    try {
      const r = await api('/students/bulk-update', { method: 'POST', body: { student_ids: selected, updates: { [field]: v } } })
      onDone(`${r.updated} students updated.`)
    } catch (e) { setErr(e.message) }
  }
  return (
    <Modal title={`Bulk update ${selected.length} students`} onClose={onClose}>
      <div className="space-y-3">
        <ErrorBox error={err} />
        <Field label="Field"><select className="input" value={field} onChange={(e) => setField(e.target.value)}>
          {['qualification', 'college', 'passing_year', 'location', 'data_source', 'skills', 'email_opt_in', 'whatsapp_opt_in', 'needs_review'].map((x) => <option key={x}>{x}</option>)}</select></Field>
        <Field label="Value">{['email_opt_in', 'whatsapp_opt_in', 'needs_review'].includes(field)
          ? <select className="input" value={value} onChange={(e) => setValue(e.target.value)}><option value="">—</option><option value="true">Yes</option><option value="false">No</option></select>
          : <input className="input" value={value} onChange={(e) => setValue(e.target.value)} />}</Field>
        <button className="btn" onClick={submit}>Apply</button>
      </div>
    </Modal>
  )
}

// The applied filters in plain words, e.g. "Academic qualification: B.Tech, MBA".
function describeFilters(spec, courses, employees) {
  const course = Object.fromEntries(courses.map((c) => [String(c.id), c.name]))
  const emp = Object.fromEntries(employees.map((e) => [String(e.id), e.full_name]))
  const list = (v, names) => [].concat(v).map((x) => (x === null || x === 'none' ? 'not assigned' : names?.[String(x)] || STATUS_LABELS[x] || x)).join(', ')
  const label = {
    search: 'Search', qualification: 'Academic qualification', college: 'College contains', location: 'Location contains',
    course_interest: 'Course interest', lead_status: 'Lead status', assigned_employee: 'Assigned employee',
  }
  return spec.conditions.map((c) => {
    if (c.field === 'passing_year' && c.operator === 'between') return `Batch from ${c.value[0] || 'any'} to ${c.value[1] || 'any'}`
    if (c.field === 'passing_year') return `Passing batch: ${list(c.value)}`
    if (c.field === 'has_email') return c.value ? 'Has an email' : 'No email'
    if (c.field === 'has_phone') return c.value ? 'Has a phone number' : 'No phone number'
    return `${label[c.field] || c.field}: ${list(c.value, c.field === 'course_interest' ? course : c.field === 'assigned_employee' ? emp : null)}`
  })
}

// A segment = a saved set of Student filters, offered on the Campaigns page so the same filters need not be set again.
function SegmentModal({ spec, courses = [], employees = [], onClose, onDone }) {
  const [name, setName] = useState('')
  const [err, setErr] = useState(null)
  const lines = describeFilters(spec, courses, employees)
  return (
    <Modal title="Save these filters as a segment" onClose={onClose}>
      <div className="space-y-3 text-sm">
        <ErrorBox error={err} />
        <p className="text-slate-600">A segment keeps the filters below under a name, so you can pick it on the Campaigns page instead of setting them again. Optional: Course Outreach doesn't need it.</p>
        {lines.length ? (
          <>
            <Field label="Segment name"><input className="input" value={name} placeholder="e.g. B.Tech 2025 Delhi" onChange={(e) => setName(e.target.value)} /></Field>
            <div className="rounded-lg bg-slate-50 p-3">
              <div className="label mb-1">Students matching {spec.op === 'or' ? 'ANY' : 'ALL'} of:</div>
              <ul className="list-disc space-y-0.5 pl-5">{lines.map((l) => <li key={l}>{l}</li>)}</ul>
            </div>
            <button className="btn" disabled={!name.trim()} onClick={async () => { try { await api('/segments', { method: 'POST', body: { name: name.trim(), filters: spec } }); onDone(`Segment "${name.trim()}" saved.`) } catch (e) { setErr(e.message) } }}>Save segment</button>
          </>
        ) : <p className="rounded-lg bg-amber-50 p-3 text-amber-800">No filters are applied, so this would just be "all students". Choose filters above and click <b>Apply filters</b> first.</p>}
      </div>
    </Modal>
  )
}

function DuplicatesModal({ onClose }) {
  const { data, error } = useAsync(() => api('/students/duplicates'), [])
  return (
    <Modal title="Possible duplicates (same mobile number)" onClose={onClose} wide>
      <ErrorBox error={error} />
      {data?.groups?.length === 0 && <p className="text-sm text-slate-500">No duplicates found. Emails are unique per student by database constraint.</p>}
      {data?.groups?.map((g) => (
        <div key={g.key} className="mb-3">
          <div className="text-sm font-semibold">{g.key} ({g.count})</div>
          {g.students.map((s) => <div key={s.id} className="text-sm"><Link className="text-brand-600" to={`/crm/${s.id}`}>{s.full_name}</Link> · {s.email} · {s.qualification} {s.passing_year}</div>)}
        </div>
      ))}
    </Modal>
  )
}

function CreateStudentModal({ onClose, onDone }) {
  const [s, setS] = useState({ full_name: '', email: '', mobile: '', qualification: '', college: '', passing_year: '', location: '', email_opt_in: true, whatsapp_opt_in: false })
  const [err, setErr] = useState(null)
  const set = (k) => (e) => setS({ ...s, [k]: e.target.type === 'checkbox' ? e.target.checked : e.target.value })
  return (
    <Modal title="Add student" onClose={onClose}>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="md:col-span-2"><ErrorBox error={err} /></div>
        {['full_name', 'email', 'mobile', 'qualification', 'college', 'passing_year', 'location'].map((k) => (
          <Field key={k} label={k.replace('_', ' ')}><input className="input" value={s[k]} onChange={set(k)} /></Field>
        ))}
        <label className="text-sm"><input type="checkbox" checked={s.email_opt_in} onChange={set('email_opt_in')} /> Email consent</label>
        <label className="text-sm"><input type="checkbox" checked={s.whatsapp_opt_in} onChange={set('whatsapp_opt_in')} /> WhatsApp opt-in</label>
        <div className="md:col-span-2"><button className="btn" onClick={async () => { try { await api('/students', { method: 'POST', body: s }); onDone('Student added.') } catch (e) { setErr(e.message) } }}>Save</button></div>
      </div>
    </Modal>
  )
}

export { EMPTY as EMPTY_FILTERS, download }
