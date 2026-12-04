import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api, download, fmtDate, STATUS_LABELS } from '../api'
import { useAuth } from '../App'
import { EmailTrackingSection } from '../components/EmailTracking'
import { ErrorBox, Stat, useAsync } from '../components/ui'
import { ExcelUpdateModal } from './Leads'

// Personal lead tiles: used for a sales employee's dashboard and the "My leads" section of selling admins.
function MyLeadTiles({ o }) {
  const sb = o.status_breakdown || {}
  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
      <Stat label="Assigned" value={o.total_course_leads} />
      <Stat label="New" value={(sb.new || 0) + (sb.not_contacted || 0)} tone="blue" />
      <Stat label="Contacted" value={(sb.contacted || 0) + (sb.email_sent || 0) + (sb.opened || 0) + (sb.link_clicked || 0) + (sb.responded || 0)} />
      <Stat label="Interested" value={sb.interested || 0} tone="green" />
      <Stat label="Follow-ups pending" value={o.pending_follow_ups} tone="amber" hint={o.overdue_follow_ups ? `${o.overdue_follow_ups} overdue` : null} />
      <Stat label="Converted" value={sb.converted || 0} tone="green" />
      <Stat label="Lost" value={(sb.lost || 0) + (sb.not_interested || 0)} tone="red" />
    </div>
  )
}

// The salesperson's own Google Sheet (kept in step with the CRM both ways) + Excel upload as the fallback.
function MySheetCard({ onChanged }) {
  const sheet = useAsync(() => api('/lead-sheets/mine'), [])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [info, setInfo] = useState(null)
  const [upload, setUpload] = useState(false)
  const s = sheet.data?.sheet
  const syncNow = async () => {
    setErr(null); setInfo(null); setBusy(true)
    try {
      const r = await api('/lead-sheets/mine/sync', { method: 'POST' })
      setInfo(r.last_changes ? `${r.last_changes} lead(s) updated from your sheet.` : 'Your sheet is up to date.')
      sheet.reload(); onChanged()
    } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  return (
    <div className="card space-y-2 border-green-200 bg-green-50/40">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">My Google Sheet</h2>
          <p className="text-xs text-slate-500">
            {s ? <>Update the orange columns there (dropdowns; double-click a date cell for the calendar). The CRM saves your changes every 2 minutes, or now with Sync now.
              {s.last_synced_at && <> Last synced {fmtDate(s.last_synced_at)}.</>}</>
              : sheet.data?.available ? 'Your sheet appears here once an admin switches on Google Sheets.'
                : 'Google Sheets isn\'t set up yet. Meanwhile, download the Excel, edit the orange columns and upload it here.'}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {s && <a className="btn" href={s.url} target="_blank" rel="noreferrer">Open my Google Sheet</a>}
          {s && <button className="btn-secondary" disabled={busy} onClick={syncNow}>{busy ? 'Syncing…' : 'Sync now'}</button>}
          <button className="btn-secondary" onClick={() => setUpload(true)}>Upload updated Excel</button>
        </div>
      </div>
      {s?.status === 'error' && <ErrorBox error={`Sheet sync problem: ${s.last_error}`} />}
      {s?.problems > 0 && <p className="text-sm text-amber-700">{s.problems} row(s) in your sheet weren't saved — see the "CRM check" column.</p>}
      <ErrorBox error={err} />
      {info && <p className="text-sm text-green-700">{info}</p>}
      {upload && <ExcelUpdateModal onClose={() => setUpload(false)} onApplied={onChanged} />}
    </div>
  )
}

// The salesperson's own assigned leads: latest 20 on the dashboard + the full list as an Excel download.
function MyAssignedLeads({ employeeId }) {
  const params = employeeId ? { assigned_employee_id: [employeeId] } : {}
  const { data, error, loading, reload } = useAsync(() => api('/leads', { params: { ...params, page_size: 20 } }), [employeeId])
  return (
    <>
    <MySheetCard onChanged={reload} />
    <div className="card space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">My assigned leads{data ? ` (${data.total})` : ''}</h2>
          <p className="text-xs text-slate-500">Each student belongs to only one salesperson. You also get this Excel by email whenever new leads are assigned to you.</p>
        </div>
        <div className="flex gap-2">
          <button className="btn" disabled={!data?.total} onClick={() => download('/leads/export', params, 'My_Leads.xlsx')}>Download my leads (Excel)</button>
          <Link className="btn-secondary" to={employeeId ? `/leads?assigned_employee_id=${employeeId}` : '/leads'}>Open all</Link>
        </div>
      </div>
      {loading && <p className="text-sm text-slate-500">Loading…</p>}
      {error && <ErrorBox error={error} />}
      {data && (data.total ? (
        <div className="overflow-x-auto">
          <table className="table">
            <thead><tr><th>Student</th><th>Email</th><th>Mobile</th><th>Course</th><th>Status</th><th>Assigned on</th></tr></thead>
            <tbody>{data.items.map((l) => (
              <tr key={l.id}>
                <td><Link className="font-medium text-brand-700 hover:underline" to={`/crm/${l.student_id}`}>{l.student_name}</Link></td>
                <td>{l.email || '—'}</td><td>{l.mobile || '—'}</td><td>{l.course_name}</td>
                <td><span className="badge">{l.status_label}</span></td><td>{fmtDate(l.assigned_at)}</td>
              </tr>))}</tbody>
          </table>
          {data.total > data.items.length && <p className="mt-2 text-xs text-slate-500">Showing the latest {data.items.length}. Download the Excel or open all to see every lead.</p>}
        </div>
      ) : <p className="text-sm text-slate-500">No leads are assigned to you yet.</p>)}
    </div>
    </>
  )
}

function MyLeadsSection({ mine }) {
  const rows = mine.courses.filter((c) => c.total_leads > 0)
  return (
    <div className="card space-y-3 border-brand-200 bg-brand-50/40">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">My leads</h2>
          <p className="text-xs text-slate-500">Leads assigned to you as a salesperson</p>
        </div>
        <Link className="btn-secondary" to={`/leads?assigned_employee_id=${mine.employee_id}`}>View my leads</Link>
      </div>
      <MyLeadTiles o={mine.overview} />
      {rows.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="table">
            <thead><tr><th>Course</th><th>My leads</th><th>New</th><th>Contacted</th><th>Interested</th><th>Converted</th><th>Lost</th><th>Conv. %</th></tr></thead>
            <tbody>{rows.map((c) => (
              <tr key={c.course_id}><td className="font-medium">{c.course_name}</td><td>{c.total_leads}</td><td>{c.new}</td><td>{c.contacted}</td>
                <td>{c.interested}</td><td>{c.converted}</td><td>{c.lost}</td><td>{c.conversion_rate}%</td></tr>))}</tbody>
          </table>
        </div>
      ) : <p className="text-sm text-slate-500">No leads are assigned to you yet.</p>}
      <MyAssignedLeads employeeId={mine.employee_id} />
    </div>
  )
}

export default function Dashboard() {
  const { user, salesView } = useAuth()
  const { data: raw, error, loading } = useAsync(() => api('/analytics/dashboard'), [salesView])
  if (loading) return <div className="text-slate-500">Loading…</div>
  if (error) return <ErrorBox error={error} />
  // "My sales view": show the personal numbers exactly like a sales employee's dashboard
  const data = salesView && raw.mine ? { scope: 'employee', overview: raw.mine.overview, courses: raw.mine.courses } : raw
  const o = data.overview
  const sb = o.status_breakdown || {}
  const isEmp = data.scope === 'employee'
  return (
    <div className="space-y-6">
      <div>
        <h1 className="h1">{isEmp ? `Welcome, ${user.full_name}` : 'Dashboard'}</h1>
        <p className="text-sm text-slate-500">{isEmp ? 'Your assigned leads only' : 'Company-wide figures, live from the database'}</p>
      </div>
      {isEmp ? (
        <>
          <MyLeadTiles o={o} />
          <MyAssignedLeads employeeId={salesView ? user.employee_id : undefined} />
        </>
      ) : (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
          <Stat label="Total students" value={o.total_students?.toLocaleString()} />
          <Stat label="Course leads" value={o.total_course_leads?.toLocaleString()} />
          <Stat label="Unassigned leads" value={o.unassigned_leads?.toLocaleString()} tone="amber" />
          <Stat label="Active campaigns" value={o.active_campaigns} tone="blue" />
          <Stat label="Emails sent" value={o.emails_sent} hint={o.emails_simulated ? `+${o.emails_simulated} simulated (not delivered)` : null} />
          <Stat label="WhatsApp messages" value={o.whatsapp_sent} hint={o.whatsapp_simulated ? `+${o.whatsapp_simulated} simulated` : null} />
          <Stat label="Interested" value={o.total_interested} tone="green" />
          <Stat label="Conversions" value={o.total_conversions} tone="green" />
          <Stat label="Pending follow-ups" value={o.pending_follow_ups} tone="amber" hint={o.overdue_follow_ups ? `${o.overdue_follow_ups} overdue` : null} />
        </div>
      )}
      {!isEmp && data.mine && <MyLeadsSection mine={data.mine} />}
      <EmailTrackingSection />
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card">
          <h2 className="h2 mb-3">Course-wise leads</h2>
          <div className="h-64">
            <ResponsiveContainer>
              <BarChart data={data.courses}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} />
                <XAxis dataKey="course_name" tick={{ fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 12 }} />
                <Tooltip />
                <Legend />
                <Bar isAnimationActive={false} dataKey="total_leads" name="Leads" fill="#2563eb" />
                <Bar isAnimationActive={false} dataKey="interested" name="Interested" fill="#16a34a" />
                <Bar isAnimationActive={false} dataKey="converted" name="Converted" fill="#059669" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card overflow-x-auto">
          <h2 className="h2 mb-3">Course breakdown</h2>
          <table className="table">
            <thead><tr><th>Course</th><th>Leads</th><th>New</th><th>Contacted</th><th>Interested</th><th>Converted</th><th>Lost</th>{!isEmp && <th>Unassigned</th>}<th>Conv. %</th></tr></thead>
            <tbody>
              {data.courses.map((c) => (
                <tr key={c.course_id}>
                  <td className="font-medium">{c.course_name}</td><td>{c.total_leads}</td><td>{c.new}</td><td>{c.contacted}</td>
                  <td>{c.interested}</td><td>{c.converted}</td><td>{c.lost}</td>{!isEmp && <td>{c.unassigned}</td>}<td>{c.conversion_rate}%</td>
                </tr>
              ))}
            </tbody>
          </table>
          <h2 className="h2 mb-2 mt-4">Lead status</h2>
          <div className="flex flex-wrap gap-2">
            {Object.entries(sb).map(([k, v]) => <span key={k} className="badge">{STATUS_LABELS[k] || k}: {v}</span>)}
          </div>
        </div>
      </div>
    </div>
  )
}
