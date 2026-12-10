import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, download, fmtDate } from '../api'
import { Badge, ErrorBox, Field, Modal, Notice, Stat, useAsync } from '../components/ui'
import { EMPTY_FILTERS, StudentFilters, toSpec } from './Students'

const TITLES = { email: 'Email Automation', whatsapp: 'WhatsApp Automation' }

export default function Campaigns({ channel }) {
  const list = useAsync(() => api('/campaigns'), [])
  const quota = useAsync(() => api('/campaigns/quota/today'), [])
  const integ = useAsync(() => api('/integrations'), [])
  const [create, setCreate] = useState(false)
  const [open, setOpen] = useState(null)
  const [msg, setMsg] = useState(null)
  const items = (list.data || []).filter((c) => !channel || c.channel === channel)
  const mode = channel && integ.data?.[channel]?.mode
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="h1">{TITLES[channel] || 'Campaigns'}</h1>
        <div className="flex flex-wrap gap-2">
          <Link className="btn-secondary" to="/settings?tab=integrations">Import Mergo results</Link>
          <button className="btn-secondary" onClick={async () => { const r = await api('/campaigns/process-queue', { method: 'POST' }); setMsg(`Queue processed: ${r.sent} sent, ${r.simulated} simulated, ${r.failed} failed${r.limit_reached ? ' — daily limit reached' : ''}.`); list.reload(); quota.reload() }}>Run sending queue now</button>
          <button className="btn" onClick={() => setCreate(true)}>New campaign</button>
        </div>
      </div>
      {mode === 'simulation' && <Notice tone="violet">{channel === 'email' ? 'Email' : 'WhatsApp'} is in <b>simulation mode</b>: messages are recorded but not delivered. Configure credentials to go live.</Notice>}
      {channel === 'whatsapp' && <Notice>Only candidates with WhatsApp opt-in receive messages, using Meta-approved templates. Webhook: <code>/api/webhooks/whatsapp</code>. Replies of STOP opt the candidate out.</Notice>}
      {msg && <Notice tone="green">{msg}</Notice>}
      {quota.data && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <Stat label="Emails today" value={`${quota.data.email.used} / ${quota.data.email.limit}`} hint="Daily limit (configurable in Settings)" />
          <Stat label="WhatsApp today" value={`${quota.data.whatsapp.used} / ${quota.data.whatsapp.limit}`} />
        </div>
      )}
      <div className="card overflow-x-auto">
        <ErrorBox error={list.error} />
        <table className="table">
          <thead><tr><th>Name</th><th>Channel</th><th>Type</th><th>Status</th><th>Queued</th><th>Sent</th><th>Simulated</th><th>Failed</th><th>Skipped</th><th>Created</th><th /></tr></thead>
          <tbody>
            {items.map((c) => (
              <tr key={c.id}>
                <td className="font-medium">{c.name}</td><td>{c.channel}</td><td>{c.campaign_type}</td><td><Badge value={c.status} /></td>
                <td>{c.stats?.queued || 0}</td><td>{c.stats?.sent || 0}</td><td>{c.stats?.simulated || 0}</td><td>{c.stats?.failed || 0}</td><td>{c.stats?.skipped || 0}</td>
                <td>{fmtDate(c.created_at)}</td><td><button className="btn-secondary" onClick={() => setOpen(c.id)}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {create && <CreateCampaign channel={channel} onClose={() => setCreate(false)} onDone={(id) => { setCreate(false); list.reload(); setOpen(id) }} />}
      {open && <CampaignModal id={open} onClose={() => { setOpen(null); list.reload(); quota.reload() }} />}
    </div>
  )
}

function CreateCampaign({ channel, onClose, onDone }) {
  const courses = useAsync(() => api('/courses', { params: { include_inactive: false } }), [])
  const jobs = useAsync(() => api('/jobs'), [])
  const segments = useAsync(() => api('/segments'), [])
  const ph = useAsync(() => api('/campaigns/placeholders'), [])
  const tenantSettings = useAsync(() => api('/settings'), [])
  const templates = tenantSettings.data?.whatsapp_templates || []
  const [c, setC] = useState({ name: '', channel: channel || 'email', campaign_type: 'course', course_id: '', job_id: '', segment_id: '', subject: '', body: '', whatsapp_template: '', whatsapp_language: 'en', whatsapp_params: '', scheduled_at: '', delivery: 'mergo' })
  const [f, setF] = useState(EMPTY_FILTERS)
  const [err, setErr] = useState(null)
  const set = (k) => (e) => setC({ ...c, [k]: e.target.value })
  const submit = async () => {
    setErr(null)
    try {
      const body = { ...c, delivery: c.channel === 'email' ? c.delivery : 'platform', course_id: c.course_id ? Number(c.course_id) : null, job_id: c.job_id ? Number(c.job_id) : null,
        segment_id: c.segment_id ? Number(c.segment_id) : null, filters: c.segment_id ? {} : toSpec(f),
        whatsapp_params: c.whatsapp_params ? c.whatsapp_params.split(',').map((s) => s.trim()) : [],
        scheduled_at: c.scheduled_at ? new Date(c.scheduled_at).toISOString() : null }
      const r = await api('/campaigns', { method: 'POST', body })
      onDone(r.id)
    } catch (e) { setErr(e.message) }
  }
  return (
    <Modal title="New campaign" onClose={onClose} wide>
      <div className="space-y-3">
        <ErrorBox error={err} />
        <div className="grid gap-3 md:grid-cols-4">
          <Field label="Name"><input className="input" value={c.name} onChange={set('name')} /></Field>
          <Field label="Channel"><select className="input" value={c.channel} onChange={set('channel')} disabled={!!channel}><option value="email">Email</option><option value="whatsapp">WhatsApp</option></select></Field>
          <Field label="Type"><select className="input" value={c.campaign_type} onChange={set('campaign_type')}><option value="course">Course</option><option value="job">Job opportunity</option></select></Field>
          {c.campaign_type === 'course'
            ? <Field label="Course"><select className="input" value={c.course_id} onChange={set('course_id')}><option value="">Select</option>{(courses.data || []).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></Field>
            : <Field label="Job"><select className="input" value={c.job_id} onChange={set('job_id')}><option value="">Select</option>{(jobs.data || []).map((x) => <option key={x.id} value={x.id}>{x.title} – {x.company_name}</option>)}</select></Field>}
        </div>
        <Field label="Saved segment (or define filters below)"><select className="input" value={c.segment_id} onChange={set('segment_id')}><option value="">— none —</option>{(segments.data || []).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
        {!c.segment_id && <div className="rounded-lg border p-3"><StudentFilters f={f} setF={setF} courses={courses.data || []} employees={[]} /></div>}
        {c.channel === 'email' ? (
          <>
            <div className="flex flex-wrap gap-4 text-sm">
              <label><input type="radio" checked={c.delivery === 'mergo'} onChange={() => setC({ ...c, delivery: 'mergo' })} /> Send with <b>Mergo</b>: export a file, send from Gmail</label>
              <label><input type="radio" checked={c.delivery === 'platform'} onChange={() => setC({ ...c, delivery: 'platform' })} /> Send from this platform (SMTP, daily limit)</label>
            </div>
            <Field label="Subject"><input className="input" value={c.subject} onChange={set('subject')} /></Field>
            <Field label="Body"><textarea className="input" rows={6} value={c.body} onChange={set('body')} /></Field>
            <p className="text-xs text-slate-500">Placeholders: {(ph.data || []).map((p) => `{{${p}}}`).join(' ')}. An unsubscribe link is added automatically if missing.</p>
          </>
        ) : (
          <div className="grid gap-3 md:grid-cols-3">
            {templates.length ? (
              <Field label="Approved template">
                <select className="input" value={`${c.whatsapp_template}|${c.whatsapp_language}`} onChange={(e) => { const [n, l] = e.target.value.split('|'); setC({ ...c, whatsapp_template: n, whatsapp_language: l }) }}>
                  <option value="|en">Select…</option>
                  {templates.map((t) => <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>{t.name} ({t.language}, {t.params} params){t.description ? ` – ${t.description}` : ''}</option>)}
                </select>
              </Field>
            ) : <Field label="Approved template name (register templates in Settings)"><input className="input" value={c.whatsapp_template} onChange={set('whatsapp_template')} /></Field>}
            <Field label="Language code"><input className="input" value={c.whatsapp_language} onChange={set('whatsapp_language')} /></Field>
            <Field label="Body parameters (comma separated, placeholders allowed)"><input className="input" value={c.whatsapp_params} onChange={set('whatsapp_params')} placeholder="{{student_name}}, {{course_name}}" /></Field>
          </div>
        )}
        <Field label="Schedule (optional)"><input type="datetime-local" className="input max-w-xs" value={c.scheduled_at} onChange={set('scheduled_at')} /></Field>
        <button className="btn" onClick={submit}>Create draft</button>
      </div>
    </Modal>
  )
}

function CampaignModal({ id, onClose }) {
  const c = useAsync(() => api(`/campaigns/${id}`), [id])
  const [prev, setPrev] = useState(null)
  const [recips, setRecips] = useState(null)
  const [err, setErr] = useState(null)
  const [selected, setSelected] = useState(null)
  const act = async (path, body) => { setErr(null); try { await api(`/campaigns/${id}/${path}`, { method: 'POST', body }); c.reload() } catch (e) { setErr(e.message) } }
  if (!c.data) return <Modal title="Campaign" onClose={onClose}>Loading…</Modal>
  const d = c.data
  return (
    <Modal title={d.name} onClose={onClose} wide>
      <div className="space-y-3">
        <ErrorBox error={err} />
        <div className="flex flex-wrap gap-2">
          <Badge value={d.status} /><span className="badge">{d.channel}{d.delivery === 'mergo' ? ' · Mergo' : ''}</span>
          {Object.entries(d.stats || {}).map(([k, v]) => <span key={k} className="badge">{k}: {v}</span>)}
        </div>
        <div className="flex flex-wrap gap-2">
          <button className="btn-secondary" onClick={async () => { try { setPrev(await api(`/campaigns/${id}/preview`, { method: 'POST' })); setSelected(null) } catch (e) { setErr(e.message) } }}>Preview recipients</button>
          {['draft', 'paused', 'scheduled'].includes(d.status) && <button className="btn" onClick={() => act('launch', { student_ids: selected })}>{selected ? `Launch to ${selected.length} selected` : 'Launch to all eligible'}</button>}
          {['running', 'scheduled'].includes(d.status) && <button className="btn-secondary" onClick={() => act('pause')}>Pause</button>}
          {d.status === 'paused' && <button className="btn-secondary" onClick={() => act('resume')}>Resume</button>}
          {!['completed', 'cancelled'].includes(d.status) && <button className="btn-danger" onClick={() => act('cancel')}>Cancel</button>}
          <button className="btn-secondary" onClick={async () => setRecips(await api(`/campaigns/${id}/recipients`, { params: { page_size: 200 } }))}>View recipients</button>
          {d.delivery === 'mergo' && d.status === 'exported' && <button className="btn" onClick={() => download(`/campaigns/${id}/mergo-export`, null, 'Mergo_recipients.xlsx')}>Download Mergo file (all)</button>}
        </div>
        {prev && (
          <div className="space-y-2 rounded-lg border p-3 text-sm">
            {prev.warnings?.length > 0 && <Notice tone="amber"><b>Check before launching:</b><ul className="ml-4 list-disc">{prev.warnings.map((w) => <li key={w}>{w}</li>)}</ul></Notice>}
            <div><b>{prev.matching_students}</b> matching, <b>{prev.eligible}</b> eligible. Excluded: {Object.entries(prev.excluded).map(([k, v]) => `${k} ${v}`).join(', ') || 'none'}</div>
            <div>Daily limit {prev.daily_limit}: {prev.schedule.map((s) => `Day ${s.day}: ${s.count}`).join(' · ')}</div>
            {prev.rendered_example && <pre className="whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs"><b>{prev.rendered_example.subject}</b>{'\n'}{prev.rendered_example.body}</pre>}
            <table className="table">
              <thead><tr><th><input type="checkbox" onChange={(e) => setSelected(e.target.checked ? prev.sample.map((s) => s.id) : null)} /></th><th>Name</th><th>Email</th><th>Mobile</th><th>Qualification</th><th>Batch</th></tr></thead>
              <tbody>{prev.sample.map((s) => <tr key={s.id}><td><input type="checkbox" checked={!!selected?.includes(s.id)} onChange={() => setSelected((x) => { const cur = x || []; return cur.includes(s.id) ? cur.filter((i) => i !== s.id) : [...cur, s.id] })} /></td><td>{s.full_name}</td><td>{s.email}</td><td>{s.mobile}</td><td>{s.qualification}</td><td>{s.passing_year}</td></tr>)}</tbody>
            </table>
            <p className="text-xs text-slate-500">Showing first {prev.sample.length}. Leave all unchecked to send to every eligible candidate.</p>
          </div>
        )}
        {recips && (
          <div className="max-h-80 overflow-auto">
            <table className="table">
              <thead><tr><th>Candidate</th><th>Email</th><th>Status</th><th>Reason / error</th><th>Send date</th></tr></thead>
              <tbody>{recips.map((r) => <tr key={r.id}><td>{r.student_name}</td><td>{r.email}</td><td><Badge value={r.status} /></td><td>{r.skip_reason || r.error || ''}</td><td>{r.send_date || ''}</td></tr>)}</tbody>
            </table>
          </div>
        )}
      </div>
    </Modal>
  )
}
