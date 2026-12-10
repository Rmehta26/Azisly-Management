// Email Status Tracking UI: Gmail connection card (Settings), Email Activity on a candidate profile,
// and the Email Tracking + Daily Follow-up Queue section of the dashboard.
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { LeadModal } from '../pages/Leads'
import { ErrorBox, Field, Modal, Notice, Stat, useAsync } from './ui'

const CHIP = {
  sent: 'bg-sky-100 text-sky-800', simulated: 'bg-violet-100 text-violet-800', failed: 'bg-red-100 text-red-700',
  unknown: 'bg-slate-100 text-slate-600', opened: 'bg-amber-100 text-amber-800', clicked: 'bg-orange-100 text-orange-800',
  responded: 'bg-emerald-100 text-emerald-800', bounced: 'bg-red-100 text-red-700', unsubscribed: 'bg-slate-200 text-slate-700',
}
const EVENT_LABEL = { sent: 'Sent (accepted by Gmail)', simulated: 'Test mode – kept in Test Outbox', failed: 'Sending failed',
  opened: 'Opened (estimated)', clicked: 'Clicked a link', responded: 'Replied', bounced: 'Bounced', unsubscribed: 'Unsubscribed' }
const Chip = ({ k, children }) => <span className={`badge ${CHIP[k] || ''}`}>{children}</span>

export function StatusChips({ m }) {
  return (
    <span className="flex flex-wrap gap-1">
      {m.send_status === 'sent' && <Chip k="sent">SENT</Chip>}
      {m.send_status === 'sent' && !m.bounced_at && <Chip k="unknown" title="Gmail accepted it; delivery can't be verified">DELIVERY UNKNOWN</Chip>}
      {m.send_status === 'simulated' && <Chip k="simulated">TEST MODE</Chip>}
      {m.send_status === 'failed' && <Chip k="failed">FAILED</Chip>}
      {m.open_count > 0 && <Chip k="opened">OPENED ×{m.open_count}</Chip>}
      {m.click_count > 0 && <Chip k="clicked">CLICKED ×{m.click_count}</Chip>}
      {m.reply_count > 0 && <Chip k="responded">REPLIED</Chip>}
      {m.bounced_at && <Chip k="bounced">BOUNCED</Chip>}
    </span>
  )
}

// ------------------------------------------------------------------ Settings: Gmail connection
export function GmailCard() {
  const { user } = useAuth()
  const st = useAsync(() => api('/gmail/status'), [])
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  const [report, setReport] = useState(null)
  const run = async (fn) => { setErr(null); setMsg(null); setBusy(true); try { await fn() } catch (e) { setErr(e.message) } finally { setBusy(false) } }
  const d = st.data
  return (
    <div className="card space-y-2 text-sm">
      <h2 className="h2">Gmail – email sending &amp; tracking</h2>
      <ErrorBox error={st.error || err} />
      {d && (
        <>
          {!d.configured && <Notice tone="amber">Google OAuth is not set up yet (GMAIL_CLIENT_ID / GMAIL_CLIENT_SECRET). Follow <b>docs/GMAIL_SETUP.md</b>, then restart Azisly.ai.</Notice>}
          <div>Account: {d.connected ? <b className="text-emerald-700">{d.email}</b> : <span className="text-slate-500">not connected</span>}
            {d.status === 'error' && <span className="ml-2 text-red-700">needs reconnecting</span>}</div>
          <div>Sending through: <b>{d.sending_through_gmail ? 'Gmail API' : `${d.email_mode} (set EMAIL_MODE=gmail to send through Gmail)`}</b> · effective mode <b>{d.effective_email_mode}</b></div>
          <div>Reply &amp; bounce detection: {d.connected ? <>mailbox read every {d.sync_minutes} min{d.pubsub_pull ? ' + instantly via Pub/Sub' : d.pubsub_topic ? ' + Pub/Sub push' : ''}; last read {d.last_sync_at ? fmtDate(d.last_sync_at) : 'not yet'}</> : '—'}</div>
          {d.last_error && <div className="text-xs text-red-700">{d.last_error}</div>}
          {d.missing_permissions?.length > 0 && <Notice tone="amber">Not allowed yet: <b>{d.missing_permissions.join(', ')}</b>. Click <b>Reconnect Gmail</b> (not "Check mailbox now"), sign in and tick every box on Google's page.</Notice>}
          {!d.tracking_public && <Notice tone="amber">Open / click tracking address is <code>{d.tracking_base_url}</code>. Candidates' mail apps can't reach this computer, so opens won't be detected and links only work on this PC. Set TRACKING_BASE_URL to Azisly.ai's public address before real use.</Notice>}
          <div className="flex flex-wrap gap-2">
            {user.role === 'admin' && d.configured && <button className="btn" disabled={busy} onClick={() => run(async () => { window.location.href = (await api('/gmail/connect')).url })}>{d.connected ? 'Reconnect Gmail' : 'Connect Gmail'}</button>}
            {d.connected && <button className="btn-secondary" disabled={busy} onClick={() => run(async () => { const r = await api('/gmail/sync', { method: 'POST' }); setMsg(r.sync.error ? null : `Mailbox read: ${r.sync.messages} new message(s), ${r.sync.replies} repl(ies), ${r.sync.bounces} bounce(s).`); if (r.sync.error) setErr(r.sync.error); st.reload() })}>Check mailbox now</button>}
            {d.connected && user.role === 'admin' && <button className="btn-secondary text-red-700" disabled={busy} onClick={() => run(async () => { await api('/gmail/disconnect', { method: 'POST' }); st.reload() })}>Disconnect</button>}
            <button className="btn-secondary" disabled={busy} onClick={() => run(async () => setReport(await api('/email-activity/daily-report')))}>Preview daily report</button>
          </div>
          <p className="text-xs text-slate-500">Only Gmail's acceptance is recorded as SENT – delivery stays unknown unless a bounce arrives. Opens come from a tracking image and are estimates. The refresh token is stored encrypted and never shown.</p>
          {msg && <Notice tone="green">{msg}</Notice>}
          {report && (
            <div className="rounded-lg border bg-slate-50 p-3">
              <div className="label">Emailed to admins &amp; managers every day at {report.hour}:00 India time</div>
              <div className="font-semibold">{report.subject}</div>
              <pre className="whitespace-pre-wrap font-sans text-xs">{report.body}</pre>
              {user.role === 'admin' && <button className="btn-secondary mt-2" disabled={busy} onClick={() => run(async () => { const r = await api('/email-activity/daily-report/send', { method: 'POST' }); setMsg(`Report sent to ${r.sent_to.join(', ') || 'nobody'}.`) })}>Send it now</button>}
            </div>
          )}
        </>
      )}
    </div>
  )
}

// ------------------------------------------------------------------ Candidate profile: Email Activity
function SendEmailModal({ student, onClose, onSent }) {
  const [leadId, setLeadId] = useState(student.leads[0]?.id ? String(student.leads[0].id) : '')
  const [subject, setSubject] = useState('')
  const [body, setBody] = useState(`Hi ${student.full_name?.split(' ')[0] || ''},\n\n\n\nRegards,\nAzisly.ai Team`)
  const [err, setErr] = useState(null)
  const [busy, setBusy] = useState(false)
  return (
    <Modal title={`Email ${student.full_name}`} onClose={onClose} wide>
      <div className="space-y-3 text-sm">
        <div className="text-slate-600">To: <b>{student.email}</b></div>
        <ErrorBox error={err} />
        {student.leads.length > 0 && (
          <Field label="About which course lead"><select className="input" value={leadId} onChange={(e) => setLeadId(e.target.value)}>
            <option value="">(not about a specific course)</option>
            {student.leads.map((l) => <option key={l.id} value={l.id}>{l.course_name} – {l.lead_code}</option>)}
          </select></Field>
        )}
        <Field label="Subject"><input className="input" value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
        <Field label="Message"><textarea className="input" rows={9} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
        <p className="text-xs text-slate-500">Links you paste (e.g. a course brochure) are tracked automatically. An unsubscribe link is added. Sent from the company Gmail account.</p>
        <button className="btn" disabled={busy || !subject.trim() || !body.trim()} onClick={async () => {
          setErr(null); setBusy(true)
          try { const m = await api(`/students/${student.id}/emails`, { method: 'POST', body: { subject, body, lead_id: leadId ? Number(leadId) : null } }); onSent(m) } catch (e) { setErr(e.message) } finally { setBusy(false) }
        }}>Send email</button>
      </div>
    </Modal>
  )
}

export function EmailActivity({ student, onChange }) {
  const list = useAsync(() => api(`/students/${student.id}/emails`), [student.id])
  const [send, setSend] = useState(false)
  const [open, setOpen] = useState(null)
  const [sent, setSent] = useState(null)
  const canEmail = student.email && student.email_valid && student.email_opt_in && !student.erased_at
  return (
    <div className="card space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">Email activity</h2>
          <p className="text-xs text-slate-500">Opens are estimates (tracking image); SENT means Gmail accepted it, not that it was delivered.</p>
        </div>
        <button className="btn" disabled={!canEmail} title={canEmail ? '' : 'No valid email, or the candidate opted out'} onClick={() => setSend(true)}>Send email</button>
      </div>
      {send && <SendEmailModal student={student} onClose={() => setSend(false)} onSent={(m) => { setSend(false); setSent(m); list.reload(); onChange?.() }} />}
      {sent && <Notice tone={sent.send_status === 'failed' ? 'amber' : 'green'}>{sent.send_status === 'sent' ? 'Sent – Gmail accepted the email.' : sent.send_status === 'simulated' ? 'Test mode: kept in the Test Outbox, the candidate was not contacted.' : `Sending failed: ${sent.error}`}</Notice>}
      <ErrorBox error={list.error} />
      <div className="overflow-x-auto">
        <table className="table">
          <thead><tr><th>Sent</th><th>Subject</th><th>To</th><th>By</th><th>Status</th><th>Opens (est.)</th><th>Clicks</th><th>Reply</th><th>Bounce</th><th>Next step</th><th /></tr></thead>
          <tbody>
            {(list.data || []).map((m) => [
              <tr key={m.id}>
                <td className="whitespace-nowrap">{fmtDate(m.sent_at || m.created_at)}</td><td className="font-medium">{m.subject}</td><td>{m.to}</td>
                <td>{m.sent_by || '—'}</td><td><StatusChips m={m} /></td><td>{m.open_count}</td><td>{m.click_count}</td>
                <td>{m.replied_at ? fmtDate(m.replied_at) : '—'}</td><td>{m.bounced_at ? <span className="text-red-700" title={m.bounce_reason}>{fmtDate(m.bounced_at)}</span> : '—'}</td>
                <td className="text-xs">{m.send_status === 'simulated' ? '—' : m.action}</td>
                <td><button className="btn-secondary" onClick={() => setOpen(open === m.id ? null : m.id)}>{open === m.id ? 'Hide' : 'Timeline'}</button></td>
              </tr>,
              open === m.id && (
                <tr key={`${m.id}-t`}><td colSpan={11} className="bg-slate-50">
                  <ol className="ml-4 space-y-1 text-xs">
                    {m.events.map((e, i) => <li key={i}><Chip k={e.type}>{EVENT_LABEL[e.type] || e.type}</Chip> <span className="text-slate-500">{fmtDate(e.at)}</span>{e.detail ? <span className="ml-1">– {e.detail}</span> : null}</li>)}
                  </ol>
                  {m.error && <div className="mt-1 text-xs text-red-700">{m.error}</div>}
                  <details className="mt-2 text-xs"><summary className="cursor-pointer text-slate-500">Message</summary><pre className="whitespace-pre-wrap font-sans">{m.body}</pre></details>
                </td></tr>
              ),
            ])}
          </tbody>
        </table>
        {list.data && !list.data.length && <p className="text-sm text-slate-500">No emails sent yet.</p>}
      </div>
    </div>
  )
}

// ------------------------------------------------------------------ Dashboard: Email Tracking + Daily Follow-up Queue
const PRESETS = [['today', 'Today'], ['yesterday', 'Yesterday'], ['7d', 'Last 7 days'], ['30d', 'Last 30 days'], ['custom', 'Custom']]

function FollowUpModal({ row, onClose, onDone }) {
  const tomorrow = new Date(Date.now() + 864e5); tomorrow.setHours(11, 0, 0, 0)
  const pad = (n) => String(n).padStart(2, '0')
  const [due, setDue] = useState(`${tomorrow.getFullYear()}-${pad(tomorrow.getMonth() + 1)}-${pad(tomorrow.getDate())}T11:00`)
  const [channel, setChannel] = useState(row.category === 'replied' ? 'call' : 'email')
  const [notes, setNotes] = useState(`${row.category_label}: ${row.action}`)
  const [err, setErr] = useState(null)
  return (
    <Modal title={`Follow-up for ${row.student_name}`} onClose={onClose}>
      <div className="space-y-3 text-sm">
        <ErrorBox error={err} />
        <Field label="When"><input type="datetime-local" className="input" value={due} onChange={(e) => setDue(e.target.value)} /></Field>
        <Field label="How"><select className="input" value={channel} onChange={(e) => setChannel(e.target.value)}>{['call', 'email', 'whatsapp', 'meeting'].map((c) => <option key={c}>{c}</option>)}</select></Field>
        <Field label="Note"><input className="input" value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
        <p className="text-xs text-slate-500">Added to Follow-ups (the reminder list) for the lead's owner.</p>
        <button className="btn" onClick={async () => {
          try { await api('/follow-ups', { method: 'POST', body: { lead_id: row.lead_id, due_at: new Date(due).toISOString(), channel, notes } }); onDone() } catch (e) { setErr(e.message) }
        }}>Add follow-up</button>
      </div>
    </Modal>
  )
}

export function EmailTrackingSection() {
  const { user, salesView } = useAuth()
  const isEmp = user.role === 'employee'
  const courses = useAsync(() => api('/courses'), [])
  const employees = useAsync(() => (isEmp ? Promise.resolve([]) : api('/employees')), [isEmp])
  const [preset, setPreset] = useState('today')
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const [f, setF] = useState({ course_id: '', employee_id: '', student_q: '', category: '' })
  const [applied, setApplied] = useState({ preset: 'today' })
  const [fu, setFu] = useState(null)
  const [lead, setLead] = useState(null)
  // "My sales view" of an admin who also sells: only their own candidates
  const params = { ...applied, course_id: applied.course_id || undefined, student_q: applied.student_q || undefined,
    employee_id: (salesView ? user.employee_id : applied.employee_id) || undefined, category: undefined }
  const sum = useAsync(() => api('/email-activity/summary', { params }), [JSON.stringify(applied), salesView])
  const q = useAsync(() => api('/email-activity/queue', { params: { ...params, category: applied.category || undefined } }), [JSON.stringify(applied), salesView])
  const apply = (p = preset) => setApplied({ preset: p, date_from: p === 'custom' ? from : undefined, date_to: p === 'custom' ? (to || from) : undefined, ...f })
  const s = sum.data
  const cats = q.data?.categories || {}
  return (
    <div className="card space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h2 className="h2">Email tracking</h2>
          <p className="text-xs text-slate-500">Emails sent from Azisly.ai, counted by when each event happened (India time). Opens are estimates.</p>
        </div>
        <div className="flex flex-wrap gap-1">
          {PRESETS.map(([k, label]) => <button key={k} className={`rounded-lg border px-2.5 py-1 text-sm ${preset === k ? 'border-brand-600 bg-brand-600 text-white' : 'border-slate-300 bg-white'}`} onClick={() => { setPreset(k); if (k !== 'custom') setApplied({ ...f, preset: k }) }}>{label}</button>)}
        </div>
      </div>
      <div className="flex flex-wrap items-end gap-2">
        {preset === 'custom' && <><Field label="From"><input type="date" className="input" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
          <Field label="To"><input type="date" className="input" value={to} onChange={(e) => setTo(e.target.value)} /></Field></>}
        <Field label="Course"><select className="input" value={f.course_id} onChange={(e) => setF({ ...f, course_id: e.target.value })}><option value="">All</option>{(courses.data || []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
        {!isEmp && <Field label="Sales employee"><select className="input" value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })}><option value="">All</option>{(employees.data || []).map((e) => <option key={e.id} value={e.id}>{e.full_name}</option>)}</select></Field>}
        <Field label="Candidate"><input className="input w-44" placeholder="name or email" value={f.student_q} onChange={(e) => setF({ ...f, student_q: e.target.value })} /></Field>
        <Field label="Email status"><select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}><option value="">All</option>{Object.entries(cats).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></Field>
        <button className="btn" disabled={preset === 'custom' && !from} onClick={() => apply()}>Apply</button>
      </div>
      <ErrorBox error={sum.error || q.error} />
      {s && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
          <Stat label="Emails sent" value={s.sent} hint={s.simulated ? `+${s.simulated} in Test Outbox (test mode)` : 'accepted by Gmail'} tone="blue" />
          <Stat label="Estimated opens" value={s.opened_emails} hint={s.open_events ? `${s.open_events} image loads` : 'estimate'} tone="amber" />
          <Stat label="Link clicks" value={s.clicks} />
          <Stat label="Replies" value={s.replies} tone="green" />
          <Stat label="Bounced" value={s.bounced} tone="red" />
          <Stat label="Failed" value={s.failed} tone="red" />
          <Stat label="Need follow-up" value={s.needs_follow_up} tone="amber" hint="no follow-up scheduled yet" />
        </div>
      )}
      {s && (
        <div className="flex flex-wrap gap-2 text-sm">
          {Object.entries(s.queue_counts).filter(([, n]) => n).map(([k, n]) => (
            <button key={k} className={`rounded-lg border px-3 py-1.5 ${applied.category === k ? 'border-brand-600 bg-brand-50' : 'border-slate-200 bg-white'}`}
              onClick={() => { const nf = { ...f, category: applied.category === k ? '' : k }; setF(nf); setApplied({ ...applied, category: nf.category }) }}>
              <b>{n}</b> {cats[k]?.label} → {cats[k]?.action}
            </button>
          ))}
        </div>
      )}
      <div className="overflow-x-auto">
        <h3 className="mb-1 font-semibold">Daily follow-up queue</h3>
        <table className="table">
          <thead><tr><th>Candidate</th><th>Course</th><th>Owner</th><th>Email</th><th>Activity</th><th>What to do</th><th>Lead status</th><th /></tr></thead>
          <tbody>{(q.data?.items || []).map((r) => (
            <tr key={r.student_id}>
              <td><Link className="font-medium text-brand-600" to={`/crm/${r.student_id}`}>{r.student_name}</Link><div className="text-xs text-slate-500">{r.email}</div></td>
              <td>{r.course_name || '—'}</td><td>{r.owner || 'Unassigned'}</td>
              <td className="max-w-xs"><div className="truncate">{r.subject}</div><div className="text-xs text-slate-500">{fmtDate(r.sent_at)}</div></td>
              <td><StatusChips m={{ ...r, bounced_at: r.bounced_at }} /></td>
              <td><b>{r.category_label}</b><div className="text-xs">{r.action}</div>{r.follow_up_scheduled && <div className="text-xs text-emerald-700">follow-up scheduled</div>}</td>
              <td>{r.lead_status || '—'}</td>
              <td className="space-x-1 whitespace-nowrap">
                {r.lead_id && <button className="btn-secondary" onClick={() => setFu(r)}>Add follow-up</button>}
                {r.lead_id && <button className="btn-secondary" onClick={() => setLead(r.lead_id)}>Update lead</button>}
              </td>
            </tr>))}</tbody>
        </table>
        {q.data && !q.data.items.length && <p className="text-sm text-slate-500">No email activity in this period.</p>}
      </div>
      {fu && <FollowUpModal row={fu} onClose={() => setFu(null)} onDone={() => { setFu(null); q.reload(); sum.reload() }} />}
      {lead && <LeadModal id={lead} onClose={() => { setLead(null); q.reload() }} />}
    </div>
  )
}
