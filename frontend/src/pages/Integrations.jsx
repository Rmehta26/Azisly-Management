import { useState } from 'react'
import { api, fmtDate } from '../api'
import { ErrorBox, Notice, useAsync } from '../components/ui'
import { GmailCard } from '../components/EmailTracking'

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
      <form onSubmit={importMergo} className="card space-y-2">
        <h2 className="h2">Import Mergo results</h2>
        <p className="text-xs text-slate-500">Easiest: link the sheet once in Course Outreach → Past outreach → <b>Mergo sheet &amp; team</b> and the CRM reads it by itself every few minutes. Or by hand: in Google Sheets, open your Mergo campaign sheet and use File → Download → Microsoft Excel (.xlsx) or CSV, then import it here.
          Mergo's <b>Merge status</b> column (OPENED, CLICKED, RESPONDED, BOUNCED, UNSUBSCRIBED…) updates each student's lead status, opts out unsubscribers and drives the follow-up rules.
          Mergo refreshes statuses hourly; re-importing the same sheet later only adds what changed.</p>
        <div className="flex gap-2"><input type="file" name="file" accept=".xlsx,.csv" className="input" /><button className="btn">Import</button></div>
        <ErrorBox error={err} />
        {res?.merge_status_counts && <Notice>Mergo sheet detected. Merge status counts: {Object.entries(res.merge_status_counts).map(([k, v]) => `${k} ${v}`).join(' · ')}</Notice>}
        {res && <Notice tone="green">Events received {res.received}, new {res.applied}, duplicates {res.duplicates}, unknown emails {res.unknown_email}, lead status updates {res.status_updates}, unsubscribed {res.unsubscribed}, bounced {res.bounced}, rule follow-ups cancelled {res.follow_ups_cancelled}. Engaged students given to the sales team: {res.auto_assigned ?? 0}{res.engaged_waiting_for_team ? ` (${res.engaged_waiting_for_team} engaged but their course has no team set in Course Outreach)` : ''}.</Notice>}
      </form>
      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Suppression list</h2>
        <table className="table"><thead><tr><th>Channel</th><th>Value</th><th>Reason</th><th>Added</th></tr></thead>
          <tbody>{(sup.data || []).map((r, i) => <tr key={i}><td>{r.channel}</td><td>{r.value}</td><td>{r.reason}</td><td>{fmtDate(r.at)}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
