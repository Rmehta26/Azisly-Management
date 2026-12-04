import { useState } from 'react'
import { api, download, fmtDate } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, useAsync } from '../components/ui'

const BLANK = { code: '', name: '', description: '', duration: '', price: '', eligibility: '', application_link: '', status: 'active' }

export default function Courses() {
  const { user } = useAuth()
  const list = useAsync(() => api('/courses'), [])
  const [edit, setEdit] = useState(null)
  const [err, setErr] = useState(null)
  const isAdmin = user.role === 'admin'
  const save = async (c) => {
    const body = { ...c, price: c.price === '' || c.price === null ? null : Number(c.price),
      whatsapp_params: Array.isArray(c.whatsapp_params) ? c.whatsapp_params : (c.whatsapp_params || '').split(',').map((s) => s.trim()).filter(Boolean) }
    Object.keys(body).forEach((k) => body[k] === '' && (body[k] = null))
    try {
      if (c.id) await api(`/courses/${c.id}`, { method: 'PATCH', body })
      else await api('/courses', { method: 'POST', body })
      setEdit(null); list.reload()
    } catch (e) { setErr(e.message) }
  }
  const [busyId, setBusyId] = useState(null)
  const brochure = async (c, file) => {
    setErr(null); setBusyId(c.id)
    try {
      if (file) { const fd = new FormData(); fd.append('file', file); await api(`/courses/${c.id}/brochure`, { method: 'POST', form: fd }) }
      else await api(`/courses/${c.id}/brochure`, { method: 'DELETE' })
      list.reload()
    } catch (e) { setErr(e.message) } finally { setBusyId(null) }
  }
  const remove = async (c) => {
    if (!window.confirm(`Remove ${c.name}? Courses with leads are archived instead of deleted.`)) return
    try { const r = await api(`/courses/${c.id}`, { method: 'DELETE' }); alert(`Course ${r.result}.`); list.reload() } catch (e) { setErr(e.message) }
  }
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="h1">Courses</h1>
        {isAdmin && <button className="btn" onClick={() => setEdit(BLANK)}>Add course</button>}
      </div>
      <ErrorBox error={err || list.error} />
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {(list.data || []).map((c) => (
          <div key={c.id} className="card space-y-2">
            <div className="flex items-start justify-between">
              <div><div className="text-lg font-semibold">{c.name}</div><div className="text-xs text-slate-500">ID {c.id} · {c.code}</div></div>
              <Badge value={c.status} />
            </div>
            <dl className="grid grid-cols-[6.5rem_1fr] gap-x-2 gap-y-1 text-sm [&>dd]:min-w-0">
              <dt className="text-slate-500">Description</dt><dd>{c.description || <em className="text-slate-400">Not set</em>}</dd>
              <dt className="text-slate-500">Duration</dt><dd>{c.duration || <em className="text-slate-400">Not set</em>}</dd>
              <dt className="text-slate-500">Price</dt><dd>{c.price != null ? `₹${c.price.toLocaleString()}` : <em className="text-slate-400">Not set</em>}</dd>
              <dt className="text-slate-500">Eligibility</dt><dd>{c.eligibility || <em className="text-slate-400">Not set</em>}</dd>
              <dt className="text-slate-500">Link</dt><dd className="break-all">{c.application_link || <em className="text-slate-400">Not set</em>}</dd>
              <dt className="text-slate-500">Brochure</dt><dd className="break-all">{c.brochure_filename
                ? <><button className="text-brand-700 hover:underline" onClick={() => download(`/courses/${c.id}/brochure`, {}, c.brochure_filename)}>{c.brochure_filename}</button>
                  {isAdmin && <button className="ml-2 text-xs text-red-700 hover:underline" onClick={() => brochure(c, null)}>remove</button>}</>
                : <em className="text-slate-400">Not set</em>}
                {isAdmin && <label className="mt-1 block cursor-pointer text-xs text-brand-700 hover:underline">{busyId === c.id ? 'Uploading…' : c.brochure_filename ? 'Replace brochure' : 'Upload brochure (PDF, up to 20 MB)'}
                  <input type="file" className="hidden" accept=".pdf,.doc,.docx,.ppt,.pptx,.png,.jpg,.jpeg" onChange={(e) => { const f = e.target.files[0]; e.target.value = ''; if (f) brochure(c, f) }} /></label>}
                <div className="text-xs text-slate-400">Attached to the Gmail draft for Mergo</div></dd>
              <dt className="text-slate-500">Leads</dt><dd>{c.lead_count}</dd>
              <dt className="text-slate-500">Created</dt><dd>{fmtDate(c.created_at)}</dd>
            </dl>
            {isAdmin && (
              <div className="flex flex-wrap gap-2">
                <button className="btn-secondary" onClick={() => setEdit({ ...BLANK, ...c, price: c.price ?? '' })}>Edit</button>
                <button className="btn-secondary" onClick={() => save({ ...c, status: c.status === 'active' ? 'inactive' : 'active' })}>{c.status === 'active' ? 'Deactivate' : 'Activate'}</button>
                <button className="btn-danger" onClick={() => remove(c)}>Remove</button>
              </div>
            )}
          </div>
        ))}
      </div>
      {edit && (
        <Modal title={edit.id ? `Edit ${edit.name}` : 'Add course'} onClose={() => setEdit(null)}>
          <div className="grid gap-3 md:grid-cols-2">
            {['code', 'name', 'duration', 'price', 'application_link'].map((k) => (
              <Field key={k} label={k.replace('_', ' ')}><input className="input" value={edit[k] ?? ''} onChange={(e) => setEdit({ ...edit, [k]: e.target.value })} /></Field>
            ))}
            <Field label="status"><select className="input" value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}><option>active</option><option>inactive</option></select></Field>
            <div className="md:col-span-2"><Field label="description"><textarea className="input" rows={3} value={edit.description ?? ''} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></Field></div>
            <div className="md:col-span-2"><Field label="eligibility criteria"><textarea className="input" rows={2} value={edit.eligibility ?? ''} onChange={(e) => setEdit({ ...edit, eligibility: e.target.value })} /></Field></div>
            <div className="md:col-span-2 border-t pt-3"><div className="h2">Sample outreach messages</div>
              <p className="text-xs text-slate-500">Used to pre-fill Course Outreach. Placeholders: {'{{student_name}} {{course_name}} {{course_link}} {{college_name}} {{passing_year}}'}</p></div>
            <div className="md:col-span-2"><Field label="sample mail subject"><input className="input" value={edit.email_subject ?? ''} onChange={(e) => setEdit({ ...edit, email_subject: e.target.value })} /></Field></div>
            <div className="md:col-span-2"><Field label="sample mail"><textarea className="input" rows={6} value={edit.email_body ?? ''} onChange={(e) => setEdit({ ...edit, email_body: e.target.value })} /></Field></div>
            <Field label="WhatsApp template"><input className="input" value={edit.whatsapp_template ?? ''} onChange={(e) => setEdit({ ...edit, whatsapp_template: e.target.value })} placeholder="course_intro" /></Field>
            <Field label="WhatsApp parameters (comma separated)"><input className="input" value={Array.isArray(edit.whatsapp_params) ? edit.whatsapp_params.join(', ') : (edit.whatsapp_params ?? '')} onChange={(e) => setEdit({ ...edit, whatsapp_params: e.target.value })} placeholder="{{student_name}}, {{course_name}}" /></Field>
            <button className="btn" onClick={() => save(edit)}>Save</button>
          </div>
        </Modal>
      )}
    </div>
  )
}
