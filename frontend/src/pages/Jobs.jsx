import { useState } from 'react'
import { api, BATCHES, download, QUALIFICATIONS } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, MultiSelect, useAsync } from '../components/ui'

const BLANK = { title: '', company_name: '', description: '', location: '', qualifications: [], skills: '', passing_batches: [], application_deadline: '', application_link: '', status: 'active' }

export default function Jobs() {
  const { user } = useAuth()
  const isAdmin = user.role === 'admin'
  const list = useAsync(() => api('/jobs'), [])
  const [edit, setEdit] = useState(null)
  const [open, setOpen] = useState(null)
  const [err, setErr] = useState(null)
  const save = async () => {
    setErr(null)
    const body = { ...edit, passing_batches: edit.passing_batches.filter((b) => b !== 'Unknown').map(Number), application_deadline: edit.application_deadline || null }
    try {
      const j = edit.id ? await api(`/jobs/${edit.id}`, { method: 'PUT', body }) : await api('/jobs', { method: 'POST', body })
      if (edit._file) { const fd = new FormData(); fd.append('file', edit._file); await api(`/jobs/${j.id}/jd`, { method: 'POST', form: fd }) }
      setEdit(null); list.reload()
    } catch (e) { setErr(e.message) }
  }
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="h1">Job Posting</h1>
        {isAdmin && <button className="btn" onClick={() => setEdit(BLANK)}>New job posting</button>}
      </div>
      <p className="text-sm text-slate-500">Recruitment workflows are kept separate from course sales.</p>
      <div className="card overflow-x-auto">
        <ErrorBox error={list.error} />
        <table className="table">
          <thead><tr><th>Title</th><th>Company</th><th>Location</th><th>Qualifications</th><th>Batches</th><th>Deadline</th><th>Status</th><th /></tr></thead>
          <tbody>{(list.data || []).map((j) => (
            <tr key={j.id}><td className="font-medium">{j.title}</td><td>{j.company_name}</td><td>{j.location || '—'}</td><td>{j.qualifications.join(', ') || 'Any'}</td><td>{j.passing_batches.join(', ') || 'Any'}</td><td>{j.application_deadline || '—'}</td><td><Badge value={j.status} /></td>
              <td className="space-x-1 whitespace-nowrap">
                <button className="btn-secondary" onClick={() => setOpen(j)}>Candidates</button>
                {j.has_jd_file && <button className="btn-secondary" onClick={() => download(`/jobs/${j.id}/jd`, null, j.jd_original_name)}>JD</button>}
                {isAdmin && <button className="btn-secondary" onClick={() => setEdit({ ...BLANK, ...j, passing_batches: j.passing_batches.map(String), application_deadline: j.application_deadline || '' })}>Edit</button>}
              </td></tr>))}</tbody>
        </table>
      </div>
      {edit && (
        <Modal title={edit.id ? 'Edit job' : 'New job posting'} onClose={() => setEdit(null)} wide>
          <div className="grid gap-3 md:grid-cols-3">
            <div className="md:col-span-3"><ErrorBox error={err} /></div>
            {['title', 'company_name', 'location', 'application_link', 'skills'].map((k) => <Field key={k} label={k.replace('_', ' ')}><input className="input" value={edit[k] || ''} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></Field>)}
            <Field label="Application deadline"><input type="date" className="input" value={edit.application_deadline} onChange={(e) => setEdit({ ...edit, application_deadline: e.target.value })} /></Field>
            <Field label="Qualifications"><MultiSelect options={QUALIFICATIONS.filter((q) => q !== 'Unknown')} value={edit.qualifications} onChange={(v) => setEdit({ ...edit, qualifications: v })} /></Field>
            <Field label="Passing batches"><MultiSelect options={BATCHES.filter((b) => b !== 'Unknown')} value={edit.passing_batches} onChange={(v) => setEdit({ ...edit, passing_batches: v })} /></Field>
            <Field label="Status"><select className="input" value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}><option>active</option><option>inactive</option></select></Field>
            <div className="md:col-span-3"><Field label="Job description"><textarea className="input" rows={5} value={edit.description || ''} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field></div>
            <Field label="Upload JD (.pdf, .docx, .txt)"><input type="file" className="input" onChange={(e) => setEdit({ ...edit, _file: e.target.files[0] })} /></Field>
            <div className="md:col-span-3"><button className="btn" onClick={save}>Save</button></div>
          </div>
        </Modal>
      )}
      {open && <Candidates job={open} onClose={() => setOpen(null)} />}
    </div>
  )
}

function Candidates({ job, onClose }) {
  const el = useAsync(() => api(`/jobs/${job.id}/eligible-students`), [job.id])
  const apps = useAsync(() => api(`/jobs/${job.id}/applications`), [job.id])
  const [sel, setSel] = useState([])
  const shortlisted = new Set((apps.data || []).map((a) => a.student_id))
  return (
    <Modal title={`${job.title} — ${job.company_name}`} onClose={onClose} wide>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <div className="mb-2 flex items-center justify-between"><h3 className="h2">Eligible students</h3>
            <button className="btn" disabled={!sel.length} onClick={async () => { await api(`/jobs/${job.id}/applications`, { method: 'POST', body: { student_ids: sel } }); setSel([]); apps.reload() }}>Shortlist {sel.length}</button></div>
          <div className="max-h-96 overflow-auto"><table className="table"><tbody>{(el.data?.items || []).map((s) => (
            <tr key={s.id}><td><input type="checkbox" disabled={shortlisted.has(s.id)} checked={sel.includes(s.id)} onChange={() => setSel((x) => (x.includes(s.id) ? x.filter((i) => i !== s.id) : [...x, s.id]))} /></td><td>{s.full_name}</td><td>{s.qualification}</td><td>{s.passing_year || '—'}</td></tr>))}</tbody></table></div>
        </div>
        <div>
          <h3 className="h2 mb-2">Applications</h3>
          <div className="max-h-96 overflow-auto"><table className="table"><tbody>{(apps.data || []).map((a) => (
            <tr key={a.id}><td>{a.student_name}</td><td>
              <select className="input" value={a.status} onChange={async (e) => { await api(`/jobs/${job.id}/applications/${a.id}`, { method: 'PATCH', body: { status: e.target.value } }); apps.reload() }}>
                {['shortlisted', 'applied', 'interview', 'selected', 'rejected'].map((s) => <option key={s}>{s}</option>)}</select></td></tr>))}</tbody></table></div>
        </div>
      </div>
    </Modal>
  )
}
