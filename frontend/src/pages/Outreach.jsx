import { useEffect, useMemo, useState } from 'react'
import { api, download, fmtDate } from '../api'
import { ErrorBox, Field, Notice, Pager, Stat, useAsync } from '../components/ui'
import { EMPTY_FILTERS, StudentFilters, toSpec } from './Students'

function TeamPicker({ emps, setEmps, activeEmps }) {
  return (
    <div className="flex flex-wrap gap-2">
      {activeEmps.map((e) => {
        const on = emps?.includes(e.id)
        return <button key={e.id} type="button" onClick={() => setEmps(on ? emps.filter((x) => x !== e.id) : [...(emps || []), e.id])}
          className={`rounded-full border px-3 py-1 text-sm ${on ? 'border-brand-600 bg-brand-600 text-white' : 'border-slate-300 bg-white'}`}>{e.full_name}</button>
      })}
    </div>
  )
}

// Link the Google Sheet Mergo sends from (read automatically) and choose who receives engaged candidates.
function EngagementPanel({ o, activeEmps, onChange }) {
  const info = useAsync(() => api('/mergo/sync-info'), [])
  const [url, setUrl] = useState('')
  const [team, setTeam] = useState(o.auto_assign?.employee_ids || [])
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => { setTeam(o.auto_assign?.employee_ids || []); setMsg(null); setErr(null) }, [o.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const run = async (fn) => { setErr(null); setMsg(null); setBusy(true); try { await fn() } catch (e) { setErr(e.message) } finally { setBusy(false) } }
  const said = (r) => {
    const s = r.sync
    if (!s) return
    setMsg(s.errors ? null : `Read ${s.sheets} sheet(s): ${s.status_updates} status update(s), ${s.assigned} lead(s) given to the team.`)
    onChange()
  }
  const sa = info.data?.service_account
  return (
    <div className="mt-4 space-y-4 rounded-lg border border-brand-200 p-4">
      <h3 className="font-semibold">{o.name}</h3>
      {o.email_campaign?.delivery === 'mergo' && <MergoSteps o={o} onChange={onChange} />}
      <div className="space-y-2">
        <div className="label">Mergo Google Sheet</div>
        {(o.mergo_sheets || []).map((s) => (
          <div key={s.url} className="flex flex-wrap items-center gap-2 text-sm">
            <a className="max-w-md truncate text-brand-600 underline" href={s.url} target="_blank" rel="noreferrer">{s.managed ? `Sheet made by Azisly.ai – ${s.tab}` : s.url}</a>
            <span className="text-xs text-slate-500">{s.synced_at ? `last read ${fmtDate(s.synced_at)}` : 'not read yet'}{s.waiting ? ' · waiting for Mergo to send' : ''}</span>
            {s.counts && <span className="text-xs">{Object.entries(s.counts).map(([k, v]) => `${k.toLowerCase().replaceAll('_', ' ')} ${v}`).join(' · ')}</span>}
            {s.error && <span className="text-xs text-red-700">{s.error}</span>}
            <button className="btn-secondary" disabled={busy} onClick={() => run(async () => { await api(`/outreach/${o.id}/mergo-sheets`, { method: 'DELETE', params: { url: s.url } }); onChange() })}>Unlink</button>
          </div>
        ))}
        <div className="flex flex-wrap gap-2">
          <input className="input max-w-xl" placeholder="https://docs.google.com/spreadsheets/d/…" value={url} onChange={(e) => setUrl(e.target.value)} />
          <button className="btn" disabled={busy || !url.trim()} onClick={() => run(async () => { said(await api(`/outreach/${o.id}/mergo-sheets`, { method: 'POST', body: { url } })); setUrl('') })}>Link sheet</button>
          {(o.mergo_sheets || []).length > 0 && <button className="btn-secondary" disabled={busy} onClick={() => run(async () => said(await api(`/outreach/${o.id}/mergo-sync`, { method: 'POST' })))}>Read now</button>}
        </div>
        <p className="text-xs text-slate-500">
          Read automatically every {info.data?.minutes || 10} minutes while Azisly.ai is running (Mergo itself refreshes the Merge status about hourly).{' '}
          {(o.mergo_sheets || []).some((s) => s.managed) && <>The sheet made by Azisly.ai needs no sharing. </>}
          Only for a sheet you link by hand below: {sa ? <>share it with <b>{sa}</b> as Viewer.</> : <>click Share → General access → <b>Anyone with the link</b> (Viewer) so Azisly.ai can read it.</>}
        </p>
      </div>
      <div className="space-y-2">
        <div className="label">Engaged candidates go in turn to</div>
        <TeamPicker emps={team} setEmps={setTeam} activeEmps={activeEmps} />
        <div className="flex flex-wrap gap-2">
          <button className="btn-secondary" disabled={busy || !team.length} onClick={() => run(async () => { await api(`/outreach/${o.id}/auto-assign`, { method: 'PUT', body: { employee_ids: team, active: true } }); setMsg('Team saved.'); onChange() })}>Save team</button>
          {o.auto_assign?.active && <button className="btn-secondary" disabled={busy} onClick={() => run(async () => { await api(`/outreach/${o.id}/auto-assign`, { method: 'PUT', body: { employee_ids: team, active: false } }); setMsg('Paused: engaged candidates wait unassigned until you resume.'); onChange() })}>Pause</button>}
        </div>
        {!o.auto_assign?.active && <p className="text-xs text-amber-700">Paused or not set: engaged candidates stay unassigned.</p>}
      </div>
      {msg && <Notice tone="green">{msg}</Notice>}
      <ErrorBox error={err} />
    </div>
  )
}

function Step({ n, title, children }) {
  return (
    <div className="card space-y-3">
      <h2 className="h2"><span className="mr-2 inline-flex h-6 w-6 items-center justify-center rounded-full bg-brand-600 text-xs text-white">{n}</span>{title}</h2>
      {children}
    </div>
  )
}

export default function Outreach() {
  const courses = useAsync(() => api('/courses', { params: { include_inactive: false } }), [])
  const employees = useAsync(() => api('/employees'), [])
  const settings = useAsync(() => api('/settings'), [])
  const history = useAsync(() => api('/outreach'), [])
  const activeEmps = (employees.data || []).filter((e) => e.status === 'active')
  const templates = settings.data?.whatsapp_templates || []

  const [courseId, setCourseId] = useState('')
  const [f, setF] = useState(EMPTY_FILTERS)
  const [spec, setSpec] = useState(null) // applied filter spec
  const [page, setPage] = useState(1)
  const [excluded, setExcluded] = useState([])
  const [emps, setEmps] = useState(null)
  const [openId, setOpenId] = useState(null) // past outreach whose Mergo sheet / team panel is open
  const [delivery, setDelivery] = useState('platform')
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState('')
  const [wa, setWa] = useState({ enabled: false, template: '', language: 'en', params: '' })
  const [testMail, setTestMail] = useState(null)
  const [preview, setPreview] = useState(null)
  const [result, setResult] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)

  const course = (courses.data || []).find((c) => String(c.id) === String(courseId))
  useEffect(() => { if (emps === null && activeEmps.length) setEmps(activeEmps.map((e) => e.id)) }, [activeEmps, emps])
  useEffect(() => {
    if (!course) return
    setSubject(course.email_subject || `{{student_name}}, explore the ${course.name} programme`)
    // Default avoids {{college_name}} / {{passing_year}}: many records don't have them, which would leave gaps.
    setBody(course.email_body || `Hi {{student_name}},\n\nWe'd like to introduce you to the ${course.name} programme at Azisly.ai.\n\nLearn more and apply: {{course_link}}\n\nRegards,\nAzisly.ai Team`)
    if (course.whatsapp_template) setWa((w) => ({ ...w, template: course.whatsapp_template, language: course.whatsapp_language || 'en', params: (course.whatsapp_params || []).join(', ') }))
    setPreview(null)
  }, [courseId]) // eslint-disable-line react-hooks/exhaustive-deps

  const list = useAsync(() => (spec ? api('/students/search', { method: 'POST', body: { filters: spec, page, page_size: 50 } }) : Promise.resolve(null)), [spec, page])
  const total = list.data?.total ?? 0
  const selectedCount = Math.max(0, total - excluded.length)

  const req = useMemo(() => ({
    name: course ? `${course.name} outreach` : undefined, course_id: Number(courseId), filters: spec || {}, excluded_student_ids: excluded,
    assign: emps?.length ? { employee_ids: emps, when: 'engaged' } : null,
    email: { delivery, subject, body },
    whatsapp: { enabled: wa.enabled, template: wa.template, language: wa.language, params: wa.params ? wa.params.split(',').map((s) => s.trim()) : [] },
  }), [course, courseId, spec, excluded, emps, delivery, subject, body, wa])

  const run = async (fn) => { setErr(null); setBusy(true); try { await fn() } catch (e) { setErr(e.message) } finally { setBusy(false) } }
  const toggle = (id) => setExcluded((x) => (x.includes(id) ? x.filter((i) => i !== id) : [...x, id]))

  return (
    <div className="space-y-4">
      <div>
        <h1 className="h1">Course Outreach</h1>
        <p className="text-sm text-slate-500">Pick a course and a candidate group, then in one go: create the leads, prepare the Mergo mail file and send WhatsApp. Candidates who open, click or reply are then given to the sales team automatically.</p>
      </div>

      <Step n="1" title="Course you are promoting">
        <select className="input max-w-md" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
          <option value="">Select course…</option>
          {(courses.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        {course && !course.application_link && <Notice tone="amber">{course.name} has no application link yet; set it in Course Management so {'{{course_link}}'} isn't blank.</Notice>}
      </Step>

      <Step n="2" title="Candidates (e.g. B.Tech, batch 2022)">
        <StudentFilters f={f} setF={setF} courses={courses.data || []} employees={activeEmps} />
        <button className="btn" onClick={() => { setSpec(toSpec(f)); setPage(1); setExcluded([]); setPreview(null); setResult(null) }}>Find candidates</button>
        {spec && (
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-3">
              <span className="text-lg font-semibold">{selectedCount.toLocaleString()} of {total.toLocaleString()} candidates selected</span>
              {excluded.length > 0 && <button className="btn-secondary" onClick={() => setExcluded([])}>Select all {total.toLocaleString()} again</button>}
              <span className="text-xs text-slate-500">All matching candidates are selected. Untick anyone to leave them out.</span>
            </div>
            <ErrorBox error={list.error} />
            <div className="max-h-96 overflow-auto rounded-lg border">
              <table className="table">
                <thead><tr><th /><th>Name</th><th>Email</th><th>Mobile</th><th>Qualification</th><th>Batch</th><th>College</th><th>WhatsApp consent</th></tr></thead>
                <tbody>
                  {(list.data?.items || []).map((s) => (
                    <tr key={s.id} className={excluded.includes(s.id) ? 'opacity-40' : ''}>
                      <td><input type="checkbox" checked={!excluded.includes(s.id)} onChange={() => toggle(s.id)} /></td>
                      <td className="whitespace-nowrap">{s.full_name}</td><td>{s.email || '—'}</td><td className="whitespace-nowrap">{s.mobile || '—'}</td>
                      <td>{s.qualification}</td><td>{s.passing_year || 'Unknown'}</td><td>{s.college || '—'}</td><td>{s.whatsapp_opt_in ? 'Yes' : 'No'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager page={page} total={total} pageSize={50} onPage={setPage} />
          </div>
        )}
      </Step>

      <Step n="3" title="Who gets the leads when a candidate engages">
        <TeamPicker emps={emps} setEmps={setEmps} activeEmps={activeEmps} />
        <Notice tone="blue">
          Leads are <b>not</b> given out at launch. A lead goes to the next person in turn only when the candidate
          <b> opens, clicks or replies</b> to the Mergo email. Azisly.ai reads the Mergo sheet by itself every few minutes once you link it (below, under Past outreach).
          Each person is emailed their new leads. A candidate who contacts us another way (phone, WhatsApp, walk-in) can be assigned by hand from their profile.
        </Notice>
      </Step>

      <Step n="4" title="Email">
        <div className="flex flex-wrap gap-4 text-sm">
          <label><input type="radio" checked={delivery === 'platform'} onChange={() => setDelivery('platform')} /> <b>Send from Azisly.ai (automatic)</b>: Azisly.ai sends every email itself (up to the daily limit, the rest the next days), with the brochure link; opens, clicks and replies come in by themselves and engaged candidates are assigned</label>
          <label><input type="radio" checked={delivery === 'mergo'} onChange={() => setDelivery('mergo')} /> Send with Mergo (manual: Azisly.ai makes the Google Sheet + Gmail draft; you click Send in Mergo)</label>
          <label><input type="radio" checked={delivery === 'none'} onChange={() => setDelivery('none')} /> No email</label>
        </div>
        {delivery !== 'none' && (
          <>
            <Field label="Subject"><input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
            <Field label="Sample mail"><textarea className="input" rows={7} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
            <p className="text-xs text-slate-500">Placeholders: {'{{student_name}} {{course_name}} {{course_link}} {{brochure_link}} {{college_name}} {{passing_year}}'}</p>
            {course && (course.brochure_filename
              ? <p className="text-sm text-emerald-700">{delivery === 'mergo' ? 'Brochure attached to the Gmail draft' : 'Brochure download link added to each email (a download counts as a click)'}: <b>{course.brochure_filename}</b></p>
              : <p className="text-sm text-amber-700">No brochure for {course.name} yet — upload one in Course Management to attach it.</p>)}
            <div className="flex flex-wrap gap-2">
              <button className="btn-secondary" disabled={!courseId} onClick={() => run(async () => setTestMail(await api('/outreach/test-email', { method: 'POST', body: { course_id: Number(courseId), subject, body, filters: spec || {} } })))}>Preview with a real candidate</button>
              <button className="btn-secondary" disabled={!courseId} onClick={() => run(async () => setTestMail(await api('/outreach/test-email', { method: 'POST', body: { course_id: Number(courseId), subject, body, filters: spec || {}, send: true } })))}>Send me a test email</button>
            </div>
            {testMail && (
              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded-lg border bg-slate-50 p-3 text-sm">
                  <div className="label">As {testMail.to_student} will see it{testMail.sent_to ? ` · test sent to ${testMail.sent_to} (${testMail.status})` : ''}</div>
                  <div className="font-semibold">{testMail.subject}</div><pre className="whitespace-pre-wrap font-sans">{testMail.body}</pre>
                </div>
                {delivery === 'mergo' && (
                  <div className="rounded-lg border bg-violet-50 p-3 text-sm">
                    <div className="label">Paste into your Gmail draft for Mergo (merge tags match the export columns)</div>
                    <div className="font-semibold">{testMail.mergo_subject}</div><pre className="whitespace-pre-wrap font-sans">{testMail.mergo_body}</pre>
                    <button className="btn-secondary mt-2" onClick={() => navigator.clipboard?.writeText(`${testMail.mergo_subject}\n\n${testMail.mergo_body}`)}>Copy</button>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </Step>

      <Step n="5" title="WhatsApp (same candidates, if they have a number and gave consent)">
        <label className="text-sm"><input type="checkbox" checked={wa.enabled} onChange={(e) => setWa({ ...wa, enabled: e.target.checked })} /> Also send a WhatsApp message</label>
        {wa.enabled && (
          <div className="grid gap-3 md:grid-cols-2">
            {templates.length ? (
              <Field label="Approved template">
                <select className="input" value={`${wa.template}|${wa.language}`} onChange={(e) => { const [t, l] = e.target.value.split('|'); setWa({ ...wa, template: t, language: l }) }}>
                  <option value="|en">Select…</option>
                  {templates.map((t) => <option key={`${t.name}|${t.language}`} value={`${t.name}|${t.language}`}>{t.name} ({t.params} params){t.description ? ` – ${t.description}` : ''}</option>)}
                </select>
              </Field>
            ) : <Field label="Template name (register approved templates in Settings)"><input className="input" value={wa.template} onChange={(e) => setWa({ ...wa, template: e.target.value })} /></Field>}
            <Field label="Template parameters (comma separated)"><input className="input" value={wa.params} placeholder="{{student_name}}, {{course_name}}" onChange={(e) => setWa({ ...wa, params: e.target.value })} /></Field>
          </div>
        )}
      </Step>

      <div className="card space-y-3">
        <ErrorBox error={err} />
        <button className="btn" disabled={!courseId || !spec || busy || !selectedCount} onClick={() => run(async () => { setResult(null); setPreview(await api('/outreach/preview', { method: 'POST', body: req })) })}>Review before launch</button>
        {preview && (
          <div className="space-y-3">
            {preview.warnings.length > 0 && <Notice tone="amber"><ul className="ml-4 list-disc">{preview.warnings.map((w) => <li key={w}>{w}</li>)}</ul></Notice>}
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <Stat label="Candidates" value={preview.students.toLocaleString()} />
              <Stat label="New leads" value={preview.leads_new.toLocaleString()} hint={`${preview.leads_existing} already existed`} />
              <Stat label="Waiting for engagement" value={preview.assignable.toLocaleString()} hint={preview.already_owned ? `${preview.already_owned} already have an owner` : 'assigned when they open / click / reply'} />
              {preview.email && <Stat label={preview.email.delivery === 'mergo' ? 'Mergo recipients' : 'Emails'} value={preview.email.eligible.toLocaleString()} hint={preview.email.delivery === 'mergo' ? `${preview.email.mergo_files} file(s) of up to ${preview.email.mergo_batch_size}` : `${preview.email.days} day(s) at ${preview.email.daily_limit}/day`} />}
              {preview.whatsapp && <Stat label="WhatsApp" value={preview.whatsapp.eligible.toLocaleString()} hint={Object.entries(preview.whatsapp.excluded).map(([k, v]) => `${v} ${k.replaceAll('_', ' ')}`).join(', ')} />}
            </div>
            {preview.engaged_team && (
              <p className="text-sm">Engaged candidates will go in turn to: <b>{preview.engaged_team.map((t) => t.employee_name).join(', ')}</b></p>
            )}
            {preview.distribution && (
              <table className="table max-w-xl"><thead><tr><th>Sales person</th><th>Notification to</th><th>New leads</th></tr></thead>
                <tbody>{preview.distribution.map((d) => <tr key={d.employee_id}><td>{d.employee_name}</td><td>{d.company_email}</td><td className="font-semibold">{d.count}</td></tr>)}</tbody></table>
            )}
            <button className="btn" disabled={busy} onClick={() => run(async () => { setResult(await api('/outreach/launch', { method: 'POST', body: req })); setPreview(null); history.reload() })}>Launch outreach</button>
          </div>
        )}
        {result && <OutreachResult o={result} />}
      </div>

      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Past outreach</h2>
        <table className="table">
          <thead><tr><th>When</th><th>Name</th><th>Candidates</th><th>Assigned</th><th>Email</th><th>WhatsApp</th><th /></tr></thead>
          <tbody>{(history.data || []).map((o) => (
            <tr key={o.id} className={openId === o.id ? 'bg-brand-50' : ''}>
              <td className="whitespace-nowrap">{fmtDate(o.created_at)}</td><td>{o.name}</td><td>{o.student_count}</td>
              <td>{o.engagement ? <span title="handed out after the candidate engaged / still waiting">{o.engagement.assigned} · <span className="text-slate-500">{o.engagement.waiting} waiting</span></span> : (o.summary?.assigned ?? '—')}</td>
              <td>{o.email_campaign ? Object.entries(o.email_campaign.stats).map(([k, v]) => `${k} ${v}`).join(', ') : '—'}</td>
              <td>{o.whatsapp_campaign ? Object.entries(o.whatsapp_campaign.stats).map(([k, v]) => `${k} ${v}`).join(', ') : '—'}</td>
              <td className="space-x-1 whitespace-nowrap">
                {o.email_campaign?.delivery === 'mergo' && <MergoButtons o={o} />}
                {o.email_campaign?.delivery === 'mergo' && <button className="btn-secondary" onClick={() => setOpenId(openId === o.id ? null : o.id)}>{openId === o.id ? 'Close' : 'Mergo sheet & team'}</button>}
              </td>
            </tr>))}</tbody>
        </table>
        {openId && (history.data || []).find((o) => o.id === openId) && (
          <EngagementPanel o={(history.data || []).find((o) => o.id === openId)} activeEmps={activeEmps} onChange={history.reload} />
        )}
      </div>
    </div>
  )
}

function MergoButtons({ o }) {
  const n = o.email_campaign?.mergo_files || 0
  return (
    <span className="space-x-1">
      {Array.from({ length: n }, (_, i) => (
        <button key={i} className="btn-secondary" onClick={() => download(`/campaigns/${o.email_campaign_id}/mergo-export`, { part: i + 1 }, `Mergo_part${i + 1}.xlsx`)}>
          Mergo file {n > 1 ? `${i + 1}/${n}` : ''}
        </button>
      ))}
    </span>
  )
}

// One-click Mergo: Azisly.ai made the Google Sheet (all recipients) + Gmail draft (message + brochure).
function MergoSteps({ o, onChange }) {
  const g = o.summary?.mergo_google
  const [cur, setCur] = useState(o)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  useEffect(() => setCur(o), [o])
  const mg = cur.summary?.mergo_google || g
  const redo = async () => {
    setErr(null); setBusy(true)
    try { const r = await api(`/outreach/${o.id}/mergo-google`, { method: 'POST' }); setCur(r); onChange?.() } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const ec = cur.email_campaign || {}
  const ready = mg && !mg.error && mg.sheet_url
  return (
    <div className="space-y-2 text-sm">
      <div className="font-semibold">Send the email with Mergo</div>
      {ec.mergo_test_only && <div className="rounded border border-amber-300 bg-amber-50 px-2 py-1 text-amber-800">Test mode: only your allowed test inboxes are in the Mergo sheet — no real candidate is in it.</div>}
      {ready ? (
        <>
          <p>Ready in <b>{mg.account}</b>: a Google Sheet with <b>{mg.recipients}</b> recipient(s) and a Gmail draft “{mg.draft_subject}”{mg.brochure ? <> with <b>{mg.brochure}</b> attached</> : ' (no brochure — add one in Course Management)'}.</p>
          <ol className="ml-5 list-decimal space-y-1">
            <li><a className="btn" href={mg.tabs?.[0]?.url || mg.sheet_url} target="_blank" rel="noreferrer">Open the Mergo Google Sheet</a>
              {mg.tabs?.length > 1 && <span className="ml-2 text-xs text-slate-500">Send one tab per day (Gmail's daily limit): {mg.tabs.map((t) => <a key={t.tab} className="mr-2 text-brand-600 underline" href={t.url} target="_blank" rel="noreferrer">{t.tab} ({t.rows})</a>)}</span>}</li>
            <li>In the sheet: <b>Extensions → Mergo → Start mail merge</b>.</li>
            <li>Pick the draft “{mg.draft_subject}”, check the recipient column is <b>Email Address</b>, and click <b>Send</b>.</li>
          </ol>
          <p className="text-xs text-slate-500">Azisly.ai reads this sheet's Merge status by itself, so opens, clicks and replies update the leads and engaged candidates go to the sales team. Nothing else to link.</p>
        </>
      ) : (
        <>
          {(mg?.error || ec.google_problem) && <Notice tone="amber">Azisly.ai couldn't prepare Mergo in Google by itself: {mg?.error || ec.google_problem}</Notice>}
          <p className="text-xs text-slate-500">Meanwhile, by hand: download the file <MergoButtons o={cur} />, open it with Google Sheets, create the Gmail draft, then Extensions → Mergo → send, and link the sheet under Past outreach → Mergo sheet &amp; team.</p>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        {!ec.google_problem && <button className="btn-secondary" disabled={busy} onClick={redo}>{busy ? 'Preparing…' : ready ? 'Make a fresh sheet + draft' : 'Prepare in Google now'}</button>}
      </div>
      <ErrorBox error={err} />
    </div>
  )
}

function OutreachResult({ o }) {
  useEffect(() => { // open the ready sheet straight away (browsers may block this; the button is always there)
    const url = o.summary?.mergo_google?.sheet_url
    if (url) window.open(url, '_blank', 'noopener')
  }, [o.id]) // eslint-disable-line react-hooks/exhaustive-deps
  const batch = useAsync(() => (o.assignment_batch_id ? api(`/assignments/batches/${o.assignment_batch_id}`) : Promise.resolve(null)), [o.assignment_batch_id])
  return (
    <div className="space-y-3 rounded-lg border border-emerald-200 bg-emerald-50 p-4 text-sm">
      <div className="text-base font-semibold text-emerald-800">Launched: {o.name}</div>
      <div>{o.summary.leads_created} new leads created · {o.summary.assign_when === 'engaged'
        ? <>leads go to <b>{(o.auto_assign_team || []).join(', ')}</b> as candidates open, click or reply</>
        : <>{o.summary.assigned} assigned{o.summary.assignment_note ? ` (${o.summary.assignment_note})` : ''}</>}</div>
      {batch.data && (
        <div>Sales team notified: {batch.data.notifications.length ? batch.data.notifications.map((n) => `${n.employee_name} (${n.lead_count} ${n.course_name} leads, ${n.status === 'simulated' ? 'simulated' : n.status})`).join(' · ') : 'sending in the background…'}</div>
      )}
      {o.email_campaign?.delivery === 'mergo' && <MergoSteps o={o} />}
      {o.whatsapp_campaign && <div>WhatsApp: {Object.entries(o.whatsapp_campaign.stats).map(([k, v]) => `${k} ${v}`).join(', ')}</div>}
    </div>
  )
}
