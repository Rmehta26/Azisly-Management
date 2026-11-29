import { useState } from 'react'
import { api, fmtDate } from '../api'
import { ErrorBox, Notice, useAsync } from '../components/ui'

export default function Integrations() {
  const s = useAsync(() => api('/integrations'), [])
  const sup = useAsync(() => api('/suppression'), [])
  const [res, setRes] = useState(null)
  const [err, setErr] = useState(null)
  const importMargo = async (e) => {
    e.preventDefault()
    const file = e.target.file.files[0]
    if (!file) return
    const fd = new FormData(); fd.append('file', file)
    setErr(null)
    try { setRes(await api('/margo/import', { method: 'POST', form: fd })); sup.reload() } catch (x) { setErr(x.message) }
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
            <h2 className="h2">Margo</h2>
            <div>Mode: <b>{d.margo.mode}</b></div>
            <div>Webhook: <code className="break-all">{d.margo.webhook_url}</code> (header X-Margo-Secret)</div>
            <p className="text-xs text-slate-500">{d.margo.note}</p>
          </div>
        </div>
      )}
      <form onSubmit={importMargo} className="card space-y-2">
        <h2 className="h2">Import Margo engagement report (.xlsx / .csv)</h2>
        <p className="text-xs text-slate-500">Either an event column (Email, Event, Timestamp, Campaign) or per-event columns (Email, Opened, Clicked, Bounced, Unsubscribed…). Duplicate events are ignored.</p>
        <div className="flex gap-2"><input type="file" name="file" accept=".xlsx,.csv" className="input" /><button className="btn">Import</button></div>
        <ErrorBox error={err} />
        {res && <Notice tone="green">Received {res.received}, applied {res.applied}, duplicates {res.duplicates}, unknown emails {res.unknown_email}, lead status updates {res.status_updates}, unsubscribed {res.unsubscribed}, bounced {res.bounced}, rule follow-ups cancelled {res.follow_ups_cancelled}.</Notice>}
      </form>
      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Suppression list</h2>
        <table className="table"><thead><tr><th>Channel</th><th>Value</th><th>Reason</th><th>Added</th></tr></thead>
          <tbody>{(sup.data || []).map((r, i) => <tr key={i}><td>{r.channel}</td><td>{r.value}</td><td>{r.reason}</td><td>{fmtDate(r.at)}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
