import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, download, fmtDate } from '../api'
import { Badge, ErrorBox, Field, Notice, Pager, Stat, useAsync } from '../components/ui'

const ISSUES = { invalid_email: 'Invalid email', invalid_mobile: 'Invalid number', missing_qualification: 'Missing qualification',
  missing_batch: 'Missing batch', ambiguous_batch: 'Ambiguous batch', missing_name: 'Missing name', no_contact: 'No contact',
  email_corrected: 'Email corrected to @gmail.com', course_from_stream: 'Course set from stream',
  batch_from_file: 'Batch taken from file name / title' }
const INFO = ['email_corrected', 'course_from_stream', 'batch_from_file'] // notes, not problems

export default function Imports() {
  const jobs = useAsync(() => api('/imports'), [])
  const [jobId, setJobId] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)

  const upload = async (e) => {
    e.preventDefault()
    const file = e.target.file.files[0]
    if (!file) return
    const fd = new FormData()
    fd.append('file', file) // data source = the file name; Excel: first sheet (or sheets with the same columns)
    setBusy(true); setErr(null)
    try { const j = await api('/imports', { method: 'POST', form: fd }); setJobId(j.id); jobs.reload() } catch (x) { setErr(x.message) } finally { setBusy(false) }
  }

  return (
    <div className="space-y-4">
      <Link to="/students" className="text-sm text-brand-600">← Candidates</Link>
      <h1 className="h1">Import candidates</h1>
      <form onSubmit={upload} className="card grid gap-3 md:grid-cols-2 md:items-end">
        <Field label="File (.xlsx, .csv, .txt, .pdf — scanned PDFs use OCR)"><input name="file" type="file" accept=".xlsx,.xlsm,.csv,.txt,.pdf" className="input" /></Field>
        <button className="btn justify-center" disabled={busy}>{busy ? 'Uploading & extracting…' : 'Upload & preview'}</button>
        <div className="md:col-span-2"><ErrorBox error={err} /></div>
      </form>
      {jobId && <ImportJob id={jobId} onChange={jobs.reload} />}
      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Import history</h2>
        <table className="table">
          <thead><tr><th>File</th><th>Status</th><th>Total</th><th>Created</th><th>Duplicates</th><th>Uploaded</th><th /></tr></thead>
          <tbody>
            {(jobs.data || []).map((j) => (
              <tr key={j.id}>
                <td>{j.original_filename}</td><td><Badge value={j.status} /></td><td>{j.stats?.total_records ?? '—'}</td>
                <td>{j.stats?.committed_created ?? '—'}</td><td>{j.stats?.duplicates ?? '—'}</td><td>{fmtDate(j.created_at)}</td>
                <td className="whitespace-nowrap">
                  <button className="btn-secondary" onClick={() => setJobId(j.id)}>Open</button>
                  {['previewed', 'committed'].includes(j.status) && <button className="btn-secondary ml-2" title="The file converted to Excel (as read)" onClick={() => download(`/imports/${j.id}/excel`, {}, 'Converted.xlsx').catch((e) => setErr(e.message))}>Excel</button>}
                  {j.status === 'committed' && <button className="btn-secondary ml-2" title="Import report for checking (Excel)" onClick={() => download(`/imports/${j.id}/report`, {}, 'Import_report.xlsx').catch((e) => setErr(e.message))}>Report</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function ImportJob({ id, onChange }) {
  const [job, setJob] = useState(null)
  const [issue, setIssue] = useState('')
  const [page, setPage] = useState(1)
  const [rows, setRows] = useState(null)
  const [err, setErr] = useState(null)
  const [mapping, setMapping] = useState(null)
  const [toast, setToast] = useState(null)
  useEffect(() => {
    if (!toast) return
    const t = setTimeout(() => setToast(null), toast.ok ? 4000 : 8000)
    return () => clearTimeout(t)
  }, [toast])

  const load = async () => {
    const j = await api(`/imports/${id}`)
    setJob(j)
    setMapping(j.column_mapping)
    return j
  }
  useEffect(() => {
    let alive = true
    let timer
    const poll = async () => {
      try {
        const j = await load()
        if (alive && ['uploaded', 'committing'].includes(j.status)) timer = setTimeout(poll, 1500)
        else onChange?.()
      } catch (e) { setErr(e.message) }
    }
    poll()
    return () => { alive = false; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])
  useEffect(() => {
    if (!job || job.status === 'uploaded') return
    const dup = issue.startsWith('dup:') ? issue.slice(4) : undefined
    api(`/imports/${id}/rows`, { params: { issue: (!dup && issue) || undefined, duplicate: dup, page, page_size: 25 } }).then(setRows).catch((e) => setErr(e.message))
  }, [id, job, issue, page])

  if (!job) return <div className="card text-slate-500">Loading import…</div>
  const s = job.stats || {}
  const fix = async (row, updates, action) => {
    setErr(null)
    const who = row.data?.full_name || `row ${row.row_number}`
    try {
      const res = await api(`/imports/${id}/rows/${row.id}`, { method: 'PATCH', body: { updates, action } })
      await load()
      const left = (res.issues || []).length
      setToast({ ok: true, text: action ? `${who}: action set to ${action === 'update' ? 'fill blanks in existing' : action}.`
        : `${who}: changes saved${left ? ` (still to check: ${res.issues.map((i) => ISSUES[i] || i).join(', ')})` : ''}. They are used when you click Confirm import.` })
      return true
    } catch (e) {
      setToast({ ok: false, text: `${who}: not saved. ${e.message}` })
      return false
    }
  }
  const commit = async () => {
    setErr(null)
    try { await api(`/imports/${id}/commit`, { method: 'POST' }); const poll = async () => { const j = await load(); if (j.status === 'committing') setTimeout(poll, 1500); else onChange?.() }; poll() } catch (e) { setErr(e.message) }
  }
  const remap = async () => {
    try { await api(`/imports/${id}/mapping`, { method: 'POST', body: { column_mapping: mapping } }); await load() } catch (e) { setErr(e.message) }
  }
  return (
    <div className="card space-y-4">
      {toast && (
        <div role="status" className={`fixed bottom-6 right-6 z-50 max-w-md rounded-lg border px-4 py-3 text-sm shadow-lg ${toast.ok ? 'border-emerald-200 bg-emerald-50 text-emerald-800' : 'border-red-200 bg-red-50 text-red-700'}`}>
          <div className="flex items-start gap-3">
            <span>{toast.ok ? '✓' : '⚠'}</span><span className="flex-1">{toast.text}</span>
            <button className="text-slate-400 hover:text-slate-600" aria-label="Close" onClick={() => setToast(null)}>✕</button>
          </div>
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">{job.original_filename} <Badge value={job.status} /></h2>
          {job.available_sheets?.length > 0 && <div className="text-xs text-slate-500">Sheet: <b>{job.sheet_name || `${job.available_sheets[0]} (default)`}</b> · Sheets in file: {job.available_sheets.join(', ')}</div>}
        </div>
        <div className="flex flex-wrap gap-2">
          {['previewed', 'committed'].includes(job.status) && (
            <button className="btn-secondary" title="The file's table exactly as read (all its columns), as an Excel file"
              onClick={() => download(`/imports/${id}/excel`, {}, 'Converted.xlsx').catch((e) => setErr(e.message))}>
              Download as Excel
            </button>
          )}
          {['previewed', 'committed'].includes(job.status) && (
            <button className={job.status === 'committed' ? 'btn' : 'btn-secondary'} onClick={() => download(`/imports/${id}/report`, {}, 'Import_report.xlsx').catch((e) => setErr(e.message))}>
              {job.status === 'committed' ? 'Download import report (Excel)' : 'Download preview (Excel)'}
            </button>
          )}
          {job.status === 'previewed' && <button className="btn" onClick={commit}>Confirm import ({s.to_create} new, {s.to_update} updates)</button>}
        </div>
      </div>
      <ErrorBox error={rows ? job.error : (err || job.error)} />
      {job.status === 'committed' && <Notice tone="green">Imported: {s.committed_created} created, {s.committed_updated} updated, {s.committed_skipped} skipped, {s.committed_failed} failed. For checking, click <b>Download import report (Excel)</b>: every row with what happened and why.</Notice>}
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
        <Stat label="Total records" value={s.total_records} />
        <Stat label="New" value={s.new_records} tone="green" />
        <Stat label="Duplicates" value={s.duplicates} hint={`${s.duplicates_existing || 0} existing · ${s.duplicates_in_file || 0} in file`} tone="amber" />
        <Stat label="Invalid emails" value={s.invalid_emails} tone="red" />
        <Stat label="Invalid numbers" value={s.invalid_numbers} tone="red" />
        <Stat label="Missing qualification" value={s.missing_qualifications} />
        <Stat label="Missing batch" value={s.missing_batches} hint={s.batch_from_file ? `Batch ${s.batch_from_file} taken from the file name / title where a row has none` : null} />
        <Stat label="Needs review" value={s.requires_review} tone="amber" />
        <Stat label="Qualifications" value={Object.entries(s.qualification_breakdown || {}).map(([k, v]) => `${k}: ${v}`).join(' · ')} />
        <Stat label="Batches" value={Object.entries(s.batch_breakdown || {}).slice(0, 6).map(([k, v]) => `${k}: ${v}`).join(' · ')} />
      </div>
      {mapping && job.status === 'previewed' && (
        <details className="rounded-lg border border-slate-200 p-3">
          <summary className="cursor-pointer text-sm font-semibold">Column mapping (auto-detected — adjust if needed)</summary>
          <div className="mt-3 grid gap-2 md:grid-cols-3">
            {job.source_columns.map((col) => (
              <Field key={col} label={col}>
                <select className="input" value={mapping[col] || ''} onChange={(e) => setMapping({ ...mapping, [col]: e.target.value || null })}>
                  <option value="">(ignore)</option>
                  {job.standard_fields.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </Field>
            ))}
          </div>
          <button className="btn-secondary mt-3" onClick={remap}>Re-process with this mapping</button>
        </details>
      )}
      {rows && (
        <div>
          <div className="mb-2 flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold">Preview rows</span>
            <select className="input max-w-xs" value={issue} onChange={(e) => { setIssue(e.target.value); setPage(1) }}>
              <option value="">All rows</option>
              <option value="dup:any">Duplicates ({(s.duplicates_existing ?? 0) + (s.duplicates_in_file ?? 0)})</option>
              <option value="dup:existing">Duplicates: already in Azisly.ai ({s.duplicates_existing ?? 0})</option>
              <option value="dup:in_file">Duplicates: repeated in this file ({s.duplicates_in_file ?? 0})</option>
              {Object.entries(ISSUES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </div>
          {job.status === 'committed' && <p className="mb-2 text-sm text-slate-600">This file is already imported, so its rows can't be changed here. To correct a candidate now, open them on the <a className="text-brand-700 underline" href="/students">Candidates</a> page.</p>}
          {job.status === 'committing' && <p className="mb-2 text-sm text-slate-600">Importing… this page updates by itself.</p>}
          {err && <div className="mb-2"><ErrorBox error={err} /></div>}
          <div className="overflow-x-auto">
            <table className="table">
              <thead><tr><th>Row</th><th>Name</th><th>Email</th><th>Mobile</th><th>Qualification</th><th>Batch</th><th>Duplicate</th><th>Action</th></tr></thead>
              <tbody>
                {rows.items.map((r) => <PreviewRow key={r.id} r={r} editable={job.status === 'previewed'} onFix={fix} />)}
              </tbody>
            </table>
          </div>
          <Pager page={page} total={rows.total} pageSize={25} onPage={setPage} />
        </div>
      )}
    </div>
  )
}

function PreviewRow({ r, editable, onFix }) {
  const [open, setOpen] = useState(false)
  const [saving, setSaving] = useState(false)
  const [v, setV] = useState({ email: r.data.email || '', mobile: r.data.mobile || '', qualification: r.data.qualification_raw || '', passing_year: r.data.passing_year_raw || '' })
  const d = r.data
  const edit = open && editable // an imported file's rows are never editable, even if a row was open
  const save = async () => {
    setSaving(true)
    const ok = await onFix(r, v)
    setSaving(false)
    if (ok) setOpen(false) // on failure the row stays open with what was typed
  }
  return (
    <tr className={r.issues.some((i) => !INFO.includes(i)) ? 'bg-amber-50/50' : ''}
      title={r.issues.length ? r.issues.map((i) => ISSUES[i] || i).join(', ') : undefined}>
      <td>{r.row_number}</td>
      <td>{d.full_name || <span className="text-red-600">missing</span>}</td>
      <td>{edit ? <input className="input min-w-[11rem]" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} /> : <span className={d.email_valid ? '' : 'text-red-600'}>{d.email || '—'}</span>}</td>
      <td>{edit ? <input className="input min-w-[11rem]" value={v.mobile} onChange={(e) => setV({ ...v, mobile: e.target.value })} /> : <span className={d.mobile_valid ? '' : 'text-red-600'}>{d.mobile || '—'}</span>}</td>
      <td>{edit ? <input className="input min-w-[11rem]" value={v.qualification} onChange={(e) => setV({ ...v, qualification: e.target.value })} /> : <>{d.qualification}<div className="text-xs text-slate-400">{d.qualification_raw}</div></>}</td>
      <td>{edit ? <input className="input min-w-[11rem]" value={v.passing_year} onChange={(e) => setV({ ...v, passing_year: e.target.value })} /> : <>{d.passing_year || 'Unknown'}<div className="text-xs text-slate-400">{d.passing_year_raw}</div></>}</td>
      <td>{r.duplicate_type ? <span className="badge">{r.duplicate_type === 'existing' ? `Existing #${r.duplicate_student_id}` : 'In file'}</span> : ''}</td>
      <td className="whitespace-nowrap">
        {editable ? (
          <div className="flex flex-col gap-1">
            <select className="input min-w-[9rem]" value={r.action} onChange={(e) => onFix(r, {}, e.target.value)}>
              <option value="create" disabled={r.duplicate_type === 'existing'}>Create</option>
              <option value="update" disabled={r.duplicate_type !== 'existing'}>Fill blanks in existing</option>
              <option value="skip">Skip</option>
            </select>
            {edit ? (
              <div className="flex gap-1">
                <button className="btn flex-1" disabled={saving} onClick={save}>{saving ? 'Saving…' : 'Save'}</button>
                <button className="btn-secondary" disabled={saving} onClick={() => setOpen(false)}>Cancel</button>
              </div>
            ) : <button className="btn-secondary" onClick={() => setOpen(true)}>Correct</button>}
          </div>
        ) : (r.result || r.action)}
      </td>
    </tr>
  )
}
