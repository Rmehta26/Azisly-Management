import { useState } from 'react'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { ErrorBox, Notice, useAsync } from '../components/ui'
import { GmailCard } from '../components/EmailTracking'

// Each salesperson's own Google Sheet of assigned leads, synced both ways with Azisly.ai.
function LeadSheetsCard() {
  const { user } = useAuth()
  const ov = useAsync(() => api('/lead-sheets'), [])
  const [busy, setBusy] = useState(null)
  const [err, setErr] = useState(null)
  const run = async (key, fn) => {
    setErr(null); setBusy(key)
    try { await fn(); ov.reload() } catch (e) { setErr(e.message) } finally { setBusy(null) }
  }
  const d = ov.data
  return (
    <div className="card space-y-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">Google Sheets for salespeople</h2>
          <p className="text-xs text-slate-500">Each salesperson gets their own Google Sheet of assigned leads (shared with their company email), with dropdowns and a date calendar.
            Their edits are saved to Azisly.ai every 2 minutes, so the admin and employee dashboards update by themselves. New leads appear in the sheet, reassigned leads leave it.</p>
        </div>
        {d && user.role === 'admin' && (d.enabled
          ? <button className="btn-secondary" disabled={!!busy} onClick={() => run('off', () => api('/lead-sheets/disable', { method: 'POST' }))}>Switch off</button>
          : <button className="btn" disabled={!!busy || !!d.problem} onClick={() => run('on', () => api('/lead-sheets/enable', { method: 'POST' }))}>{busy === 'on' ? 'Creating sheets…' : 'Switch on'}</button>)}
      </div>
      <ErrorBox error={ov.error || err} />
      {d?.problem && <Notice tone="amber">{d.problem}</Notice>}
      {d && (
        <div className="overflow-x-auto">
          <table className="table">
            <thead><tr><th>Salesperson</th><th>Leads</th><th>Sheet</th><th>Last synced</th><th>Rows not saved</th><th></th></tr></thead>
            <tbody>{d.employees.map((e) => (
              <tr key={e.employee_id}>
                <td>{e.employee_name}<div className="text-xs text-slate-400">{e.email}</div></td>
                <td>{e.leads}</td>
                <td>{e.sheet ? <><a className="text-brand-700 hover:underline" href={e.sheet.url} target="_blank" rel="noreferrer">Open</a>
                  {e.sheet.status === 'error' && <div className="text-xs text-red-700">{e.sheet.last_error}</div>}</> : <span className="text-slate-400">—</span>}</td>
                <td>{e.sheet?.last_synced_at ? fmtDate(e.sheet.last_synced_at) : '—'}</td>
                <td>{e.sheet ? e.sheet.problems : '—'}</td>
                <td><button className="btn-secondary" disabled={!!busy || !!d.problem} onClick={() => run(e.employee_id, () => api(`/lead-sheets/employee/${e.employee_id}/sync`, { method: 'POST' }))}>
                  {busy === e.employee_id ? 'Syncing…' : e.sheet ? 'Sync now' : 'Create sheet'}</button></td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
    </div>
  )
}

export default function Integrations() {
  const s = useAsync(() => api('/integrations'), [])
  const sup = useAsync(() => api('/suppression'), [])
  const [res, setRes] = useState(null)
  const [err, setErr] = useState(null)
  const importMergo = async (e) => {
    e.preventDefault()
    const file = e.target.file.files[0]
    if (!file) return
    const fd = new FormData(); fd.append('file', file)
    setErr(null)
    try { setRes(await api('/mergo/import', { method: 'POST', form: fd })); sup.reload() } catch (x) { setErr(x.message) }
  }
  const d = s.data
  return (
    <div className="space-y-4">
      <h1 className="h1">Integrations</h1>
      <ErrorBox error={s.error} />
      {d && (
        <div className="grid gap-4 md:grid-cols-3">
          <div className="card space-y-1 text-sm">
            <h2 className="h2">Email provider</h2>
            <div>Mode: <b className={d.email.mode === 'simulation' ? 'text-violet-700' : 'text-emerald-700'}>{d.email.mode}</b></div>
            <div>From: {d.email.from_address}</div>
            <div>SMTP host: {d.email.smtp_host || '—'}</div>
            <p className="text-xs text-slate-500">{d.email.note} Credentials are set via environment variables (EMAIL_MODE, SMTP_*), never in the database.</p>
          </div>
          <div className="card space-y-1 text-sm">
            <h2 className="h2">WhatsApp Business Cloud API</h2>
            <div>Mode: <b className={d.whatsapp.mode === 'simulation' ? 'text-violet-700' : 'text-emerald-700'}>{d.whatsapp.mode}</b></div>
            <div>Credentials configured: {d.whatsapp.configured ? 'Yes' : 'No'}</div>
            <div>Test numbers allowed: {d.whatsapp.test_numbers}</div>
            <p className="text-xs text-slate-500">{d.whatsapp.mode === 'test_allowlist'
              ? 'Test mode: only the numbers in TEST_ALLOWED_WHATSAPP get real WhatsApp messages; all other candidates\' messages are only recorded as simulated.'
              : d.whatsapp.mode === 'simulation' ? 'Simulation: no WhatsApp message leaves Azisly.ai (see docs/WHATSAPP_SETUP.md to test with your own number).' : 'Live: messages go to candidates.'}</p>
            <div>Webhook URL: <code className="break-all">{d.whatsapp.webhook_url}</code></div>
            <div>Verify token set: {d.whatsapp.verify_token_set ? 'Yes' : 'No'}</div>
          </div>
          <div className="card space-y-1 text-sm">
            <h2 className="h2">Mergo (Gmail mail merge)</h2>
            <div>Works through: <b>Google Sheets</b> (Mergo has no API)</div>
            <p className="text-xs text-slate-500">{d.mergo.note}</p>
          </div>
        </div>
      )}
      <GmailCard />
      <LeadSheetsCard />
      <form onSubmit={importMergo} className="card space-y-2">
        <h2 className="h2">Import Mergo results</h2>
        <p className="text-xs text-slate-500">Easiest: link the sheet once in Course Outreach → Past outreach → <b>Mergo sheet &amp; team</b> and Azisly.ai reads it by itself every few minutes. Or by hand: in Google Sheets, open your Mergo campaign sheet and use File → Download → Microsoft Excel (.xlsx) or CSV, then import it here.
          Mergo's <b>Merge status</b> column (OPENED, CLICKED, RESPONDED, BOUNCED, UNSUBSCRIBED…) updates each candidate's lead status, opts out unsubscribers and drives the follow-up rules.
          Mergo refreshes statuses hourly; re-importing the same sheet later only adds what changed.</p>
        <div className="flex gap-2"><input type="file" name="file" accept=".xlsx,.csv" className="input" /><button className="btn">Import</button></div>
        <ErrorBox error={err} />
        {res?.merge_status_counts && <Notice>Mergo sheet detected. Merge status counts: {Object.entries(res.merge_status_counts).map(([k, v]) => `${k} ${v}`).join(' · ')}</Notice>}
        {res && <Notice tone="green">Events received {res.received}, new {res.applied}, duplicates {res.duplicates}, unknown emails {res.unknown_email}, lead status updates {res.status_updates}, unsubscribed {res.unsubscribed}, bounced {res.bounced}, rule follow-ups cancelled {res.follow_ups_cancelled}. Engaged candidates given to the sales team: {res.auto_assigned ?? 0}{res.engaged_waiting_for_team ? ` (${res.engaged_waiting_for_team} engaged but their course has no team set in Course Outreach)` : ''}.</Notice>}
      </form>
      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Suppression list</h2>
        <table className="table"><thead><tr><th>Channel</th><th>Value</th><th>Reason</th><th>Added</th></tr></thead>
          <tbody>{(sup.data || []).map((r, i) => <tr key={i}><td>{r.channel}</td><td>{r.value}</td><td>{r.reason}</td><td>{fmtDate(r.at)}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
