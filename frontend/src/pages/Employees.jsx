import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmtDate } from '../api'
import { useAuth } from '../App'
import { Badge, ErrorBox, Field, Modal, Notice, useAsync } from '../components/ui'

export default function Employees() {
  const { user } = useAuth()
  const isAdmin = user.role === 'admin'
  const list = useAsync(() => api('/employees'), [])
  const [edit, setEdit] = useState(null)
  const [history, setHistory] = useState(null)
  const [pw, setPw] = useState(null)
  const [err, setErr] = useState(null)
  const save = async () => {
    setErr(null)
    try {
      if (edit.id) {
        const { full_name, company_email, department, designation, role, status, email_verified } = edit
        await api(`/employees/${edit.id}`, { method: 'PATCH', body: { full_name, company_email, department, designation, role, status, email_verified } })
      } else await api('/employees', { method: 'POST', body: { ...edit, password: edit.password || null } })
      setEdit(null); list.reload()
    } catch (e) { setErr(e.message) }
  }
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="h1">Employee Management</h1>
        {isAdmin && <button className="btn" onClick={() => setEdit({ full_name: '', company_email: '', department: 'Sales', designation: 'Sales Executive', role: 'employee', password: '' })}>Add employee</button>}
      </div>
      <Notice tone="amber">Company emails are initial configuration data. Mark each as verified once confirmed — assignment notifications are sent to these addresses.</Notice>
      <ErrorBox error={list.error} />
      <div className="card overflow-x-auto">
        <table className="table">
          <thead><tr><th>ID</th><th>Name</th><th>Company email</th><th>Department</th><th>Designation</th><th>Role</th><th>Status</th><th>Assigned</th><th>Active</th><th>Converted</th><th>Conv. %</th><th>Pending FU</th><th>Created</th><th /></tr></thead>
          <tbody>
            {(list.data || []).map((e) => (
              <tr key={e.id}>
                <td className="whitespace-nowrap">{e.employee_code}</td><td className="font-medium">{e.full_name}</td>
                <td>{e.company_email} {e.email_verified ? <span className="badge bg-emerald-100 text-emerald-800">verified</span> : <span className="badge bg-amber-100 text-amber-800">unverified</span>}</td>
                <td>{e.department}</td><td>{e.designation}</td><td className="capitalize">{e.role}</td><td><Badge value={e.status} /></td>
                <td>{e.assigned_leads_count ?? 0}</td><td>{e.active_leads_count ?? 0}</td><td>{e.converted_leads_count ?? 0}</td><td>{e.conversion_rate ?? 0}%</td><td>{e.pending_follow_ups ?? 0}</td>
                <td>{fmtDate(e.created_at)}</td>
                <td className="whitespace-nowrap space-x-1">
                  <Link className="btn-secondary" to={`/leads?assigned_employee_id=${e.id}`}>Leads</Link>
                  <button className="btn-secondary" onClick={() => setHistory(e)}>History</button>
                  {isAdmin && <button className="btn-secondary" onClick={() => setEdit(e)}>Edit</button>}
                  {isAdmin && <button className="btn-secondary" onClick={() => setPw(e)}>{e.has_login ? 'Reset login' : 'Create login'}</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {edit && (
        <Modal title={edit.id ? `Edit ${edit.full_name}` : 'Add employee'} onClose={() => setEdit(null)}>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="md:col-span-2"><ErrorBox error={err} /></div>
            {['full_name', 'company_email', 'department', 'designation'].map((k) => <Field key={k} label={k.replace('_', ' ')}><input className="input" value={edit[k] || ''} onChange={(ev) => setEdit({ ...edit, [k]: ev.target.value })} /></Field>)}
            <Field label="Role"><select className="input" value={edit.role} onChange={(ev) => setEdit({ ...edit, role: ev.target.value })}><option value="employee">Sales Employee</option><option value="manager">Sales Manager</option><option value="admin">Admin</option></select></Field>
            {edit.id ? (
              <>
                <Field label="Status"><select className="input" value={edit.status} onChange={(ev) => setEdit({ ...edit, status: ev.target.value })}><option>active</option><option>inactive</option></select></Field>
                <label className="text-sm"><input type="checkbox" checked={!!edit.email_verified} onChange={(ev) => setEdit({ ...edit, email_verified: ev.target.checked })} /> Company email verified</label>
              </>
            ) : <Field label="Login password (min 10 chars, optional)"><input className="input" type="password" value={edit.password} onChange={(ev) => setEdit({ ...edit, password: ev.target.value })} /></Field>}
            <div className="md:col-span-2"><button className="btn" onClick={save}>Save</button></div>
          </div>
        </Modal>
      )}
      {pw && <PasswordModal emp={pw} onClose={() => { setPw(null); list.reload() }} />}
      {history && <HistoryModal emp={history} employees={list.data} onClose={() => setHistory(null)} />}
    </div>
  )
}

function PasswordModal({ emp, onClose }) {
  const [p, setP] = useState('')
  const [err, setErr] = useState(null)
  const [ok, setOk] = useState(false)
  return (
    <Modal title={`Dashboard login for ${emp.full_name}`} onClose={onClose}>
      <div className="space-y-3">
        <p className="text-sm text-slate-600">Login email: {emp.company_email}</p>
        <ErrorBox error={err} />{ok && <Notice tone="green">Password set. Share it with the employee through a secure channel.</Notice>}
        <Field label="New password (min 10 characters)"><input className="input" type="password" value={p} onChange={(e) => setP(e.target.value)} /></Field>
        <button className="btn" disabled={p.length < 10} onClick={async () => { try { await api(`/employees/${emp.id}/login`, { method: 'POST', body: { password: p } }); setOk(true) } catch (e) { setErr(e.message) } }}>Set password</button>
      </div>
    </Modal>
  )
}

function HistoryModal({ emp, employees, onClose }) {
  const { data, error } = useAsync(() => api(`/employees/${emp.id}/assignment-history`), [emp.id])
  const name = (id) => employees?.find((e) => e.id === id)?.full_name || (id ? `#${id}` : '—')
  return (
    <Modal title={`Assignment history — ${emp.full_name}`} onClose={onClose} wide>
      <ErrorBox error={error} />
      <div className="max-h-[60vh] overflow-auto">
        <table className="table">
          <thead><tr><th>When</th><th>Lead</th><th>Action</th><th>From</th><th>To</th><th>Reason</th><th>Batch</th></tr></thead>
          <tbody>{(data?.items || []).map((h, i) => <tr key={i}><td>{fmtDate(h.at)}</td><td>{h.lead_id}</td><td>{h.action}</td><td>{name(h.from_employee_id)}</td><td>{name(h.to_employee_id)}</td><td>{h.reason || '—'}</td><td>{h.batch_id || '—'}</td></tr>)}</tbody>
        </table>
      </div>
    </Modal>
  )
}
