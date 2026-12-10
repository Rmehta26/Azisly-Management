import { useState } from 'react'
import { api, download, fmtDate } from '../api'
import { useAuth } from '../App'
import { ErrorBox, Modal, Notice, useAsync } from '../components/ui'

export default function Outbox() {
  const { sending } = useAuth()
  const list = useAsync(() => api('/outbox'), [])
  const [open, setOpen] = useState(null)
  const items = list.data?.items || []
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="h1">Test Outbox</h1>
        <button className="btn-secondary" onClick={list.reload}>Refresh</button>
      </div>
      {sending?.test_mode && (
        <Notice tone="violet">
          <b>Test mode is on.</b> Every email the platform would send is listed here.
          {sending.email_mode === 'test_allowlist'
            ? <> Only these test inboxes really receive mail: <b>{sending.allowed_test_recipients.join(', ')}</b>. Everyone else (real candidates, other staff) is never contacted.</>
            : <> Nothing leaves this computer. Real sending to your test inboxes starts once the mail account password is set in the server config.</>}
        </Notice>
      )}
      <ErrorBox error={list.error} />
      <div className="card overflow-x-auto">
        <table className="table">
          <thead><tr><th>When</th><th>Type</th><th>To</th><th>Subject</th><th>Attachments</th><th>Delivered?</th></tr></thead>
          <tbody>
            {items.map((m) => (
              <tr key={m.id} className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(m.id)}>
                <td className="whitespace-nowrap">{fmtDate(m.at)}</td><td>{m.kind}</td><td>{m.to}</td>
                <td className="text-brand-600">{m.subject}</td><td>{m.attachments.join(', ') || '—'}</td>
                <td>{m.delivered ? <span className="badge bg-emerald-100 text-emerald-800">Delivered to test inbox</span> : <span className="badge bg-violet-100 text-violet-800">Not sent</span>}</td>
              </tr>
            ))}
            {!items.length && !list.loading && <tr><td colSpan={6} className="text-slate-400">No messages yet.</td></tr>}
          </tbody>
        </table>
      </div>
      {open && <Message id={open} onClose={() => setOpen(null)} />}
    </div>
  )
}

function Message({ id, onClose }) {
  const m = useAsync(() => api(`/outbox/${id}`), [id])
  const d = m.data
  return (
    <Modal title={d?.subject || 'Message'} onClose={onClose} wide>
      <ErrorBox error={m.error} />
      {d && (
        <div className="space-y-3 text-sm">
          <div className="grid gap-1 md:grid-cols-2">
            <div><span className="label">From</span>{d.from}</div>
            <div><span className="label">To</span>{d.to} {d.delivered ? '(delivered: test inbox)' : '(not sent)'}</div>
            <div><span className="label">When</span>{fmtDate(d.at)}</div>
            <div><span className="label">Type</span>{d.kind}</div>
          </div>
          <pre className="whitespace-pre-wrap rounded-lg border bg-slate-50 p-3 font-sans">{d.body}</pre>
          {d.attachments.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {d.attachments.map((a, i) => <button key={a + i} className="btn-secondary" onClick={() => download(`/outbox/${id}/attachments/${i}`, null, a)}>Download {a}</button>)}
            </div>
          )}
        </div>
      )}
    </Modal>
  )
}
