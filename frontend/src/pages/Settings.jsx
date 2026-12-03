import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { ErrorBox, Field, Notice, useAsync } from '../components/ui'
import Integrations from './Integrations'
import Outbox from './Outbox'

const TABS = [
  { key: 'general', label: 'General' },
  { key: 'integrations', label: 'Integrations & Mergo' },
  { key: 'outbox', label: 'Test Outbox' },
]

export default function Settings() {
  const { user } = useAuth()
  const [params, setParams] = useSearchParams()
  const isStaff = user.role !== 'employee'
  const tab = isStaff && TABS.some((t) => t.key === params.get('tab')) ? params.get('tab') : 'general'
  return (
    <div className="space-y-4">
      {isStaff && (
        <div className="flex flex-wrap gap-1 border-b border-slate-200">
          {TABS.map((t) => (
            <button key={t.key} onClick={() => setParams(t.key === 'general' ? {} : { tab: t.key })}
              className={`-mb-px rounded-t-lg border px-4 py-2 text-sm font-medium ${tab === t.key ? 'border-slate-200 border-b-white bg-white text-brand-700' : 'border-transparent text-slate-500 hover:text-slate-800'}`}>
              {t.label}
            </button>
          ))}
        </div>
      )}
      {tab === 'integrations' && <Integrations />}
      {tab === 'outbox' && <Outbox />}
      {tab === 'general' && (
        <>
          <h1 className="h1">Settings</h1>
          {isStaff && <TenantSettings readOnly={user.role !== 'admin'} />}
          {isStaff && <WhatsAppTemplates readOnly={user.role !== 'admin'} />}
          <Password />
          {user.role === 'admin' && <Audit />}
        </>
      )}
    </div>
  )
}

function TenantSettings({ readOnly }) {
  const s = useAsync(() => api('/settings'), [])
  const [v, setV] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => { if (s.data) setV(s.data) }, [s.data])
  if (!v) return null
  const save = async () => {
    setErr(null)
    try {
      await api('/settings', { method: 'PATCH', body: { daily_email_limit: Number(v.daily_email_limit), provider_daily_quota: v.provider_daily_quota ? Number(v.provider_daily_quota) : null,
        whatsapp_daily_limit: Number(v.whatsapp_daily_limit), notification_grouping: v.notification_grouping,
        assignment_notifications_enabled: v.assignment_notifications_enabled, employees_can_export: v.employees_can_export } })
      setMsg('Settings saved.')
    } catch (e) { setErr(e.message) }
  }
  return (
    <div className="card space-y-3">
      <h2 className="h2">Platform settings</h2>
      <ErrorBox error={err} />{msg && <Notice tone="green">{msg}</Notice>}
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Daily email limit"><input className="input" type="number" disabled={readOnly} value={v.daily_email_limit} onChange={(e) => setV({ ...v, daily_email_limit: e.target.value })} /></Field>
        <Field label="Email provider daily quota (if lower)"><input className="input" type="number" disabled={readOnly} value={v.provider_daily_quota || ''} onChange={(e) => setV({ ...v, provider_daily_quota: e.target.value })} /></Field>
        <Field label="Daily WhatsApp limit"><input className="input" type="number" disabled={readOnly} value={v.whatsapp_daily_limit} onChange={(e) => setV({ ...v, whatsapp_daily_limit: e.target.value })} /></Field>
        <Field label="Assignment notification grouping">
          <select className="input" disabled={readOnly} value={v.notification_grouping} onChange={(e) => setV({ ...v, notification_grouping: e.target.value })}>
            <option value="per_course">Separate email + Excel per course</option><option value="combined">One email, one sheet per course</option>
          </select>
        </Field>
        <label className="text-sm"><input type="checkbox" disabled={readOnly} checked={v.assignment_notifications_enabled} onChange={(e) => setV({ ...v, assignment_notifications_enabled: e.target.checked })} /> Send assignment notifications</label>
        <label className="text-sm"><input type="checkbox" disabled={readOnly} checked={v.employees_can_export} onChange={(e) => setV({ ...v, employees_can_export: e.target.checked })} /> Employees can export their own leads</label>
      </div>
      {!readOnly && <button className="btn" onClick={save}>Save settings</button>}
    </div>
  )
}

function WhatsAppTemplates({ readOnly }) {
  const s = useAsync(() => api('/settings'), [])
  const [rows, setRows] = useState(null)
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  useEffect(() => { if (s.data) setRows(s.data.whatsapp_templates || []) }, [s.data])
  if (!rows) return null
  const set = (i, k, v) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)))
  const save = async () => {
    setErr(null); setMsg(null)
    try {
      const r = await api('/settings', { method: 'PATCH', body: { whatsapp_templates: rows.map((t) => ({ ...t, params: Number(t.params || 0) })) } })
      setRows(r.whatsapp_templates); setMsg('Templates saved.')
    } catch (e) { setErr(e.message) }
  }
  return (
    <div className="card space-y-3">
      <h2 className="h2">Approved WhatsApp templates</h2>
      <p className="text-xs text-slate-500">Register templates exactly as approved in Meta WhatsApp Manager (name, language, number of body parameters). Once at least one is listed, WhatsApp campaigns can only use these.</p>
      <ErrorBox error={err} />{msg && <Notice tone="green">{msg}</Notice>}
      <div className="overflow-x-auto">
        <table className="table">
          <thead><tr><th>Template name</th><th>Language</th><th>Body parameters</th><th>Description</th>{!readOnly && <th />}</tr></thead>
          <tbody>
            {rows.map((t, i) => (
              <tr key={i}>
                <td><input className="input min-w-[12rem]" disabled={readOnly} value={t.name} onChange={(e) => set(i, 'name', e.target.value)} placeholder="course_intro" /></td>
                <td><input className="input w-20" disabled={readOnly} value={t.language} onChange={(e) => set(i, 'language', e.target.value)} /></td>
                <td><input className="input w-20" type="number" min="0" max="20" disabled={readOnly} value={t.params} onChange={(e) => set(i, 'params', e.target.value)} /></td>
                <td><input className="input min-w-[14rem]" disabled={readOnly} value={t.description} onChange={(e) => set(i, 'description', e.target.value)} placeholder="What the template says" /></td>
                {!readOnly && <td><button className="btn-secondary" onClick={() => setRows(rows.filter((_, j) => j !== i))}>Remove</button></td>}
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={5} className="text-slate-400">No templates registered yet.</td></tr>}
          </tbody>
        </table>
      </div>
      {!readOnly && <div className="flex gap-2">
        <button className="btn-secondary" onClick={() => setRows([...rows, { name: '', language: 'en', params: 0, description: '' }])}>Add template</button>
        <button className="btn" onClick={save}>Save templates</button>
      </div>}
    </div>
  )
}

function Password() {
  const [cur, setCur] = useState('')
  const [nw, setNw] = useState('')
  const [msg, setMsg] = useState(null)
  const [err, setErr] = useState(null)
  return (
    <div className="card space-y-3">
      <h2 className="h2">Change password</h2>
      <ErrorBox error={err} />{msg && <Notice tone="green">{msg}</Notice>}
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Current password"><input className="input" type="password" value={cur} onChange={(e) => setCur(e.target.value)} /></Field>
        <Field label="New password (min 10 characters)"><input className="input" type="password" value={nw} onChange={(e) => setNw(e.target.value)} /></Field>
      </div>
      <button className="btn" disabled={nw.length < 10} onClick={async () => { setErr(null); try { await api('/auth/change-password', { method: 'POST', body: { current_password: cur, new_password: nw } }); setMsg('Password changed.'); setCur(''); setNw('') } catch (e) { setErr(e.message) } }}>Update password</button>
    </div>
  )
}

function Audit() {
  const logs = useAsync(() => api('/audit-logs', { params: { limit: 200 } }), [])
  return (
    <div className="card overflow-x-auto">
      <h2 className="h2 mb-2">Audit log</h2>
      <table className="table"><thead><tr><th>When</th><th>User</th><th>Action</th><th>Entity</th><th>Details</th></tr></thead>
        <tbody>{(logs.data || []).map((l) => <tr key={l.id}><td className="whitespace-nowrap">{fmtDate(l.at)}</td><td>{l.user_id}</td><td>{l.action}</td><td>{l.entity_type} {l.entity_id}</td><td className="max-w-md truncate text-xs">{JSON.stringify(l.details)}</td></tr>)}</tbody></table>
    </div>
  )
}
