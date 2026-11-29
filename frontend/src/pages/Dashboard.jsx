import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api, STATUS_LABELS } from '../api'
import { useAuth } from '../App'
import { ErrorBox, Stat, useAsync } from '../components/ui'

export default function Dashboard() {
  const { user } = useAuth()
  const { data, error, loading } = useAsync(() => api('/analytics/dashboard'), [])
  if (loading) return <div className="text-slate-500">Loading…</div>
  if (error) return <ErrorBox error={error} />
  const o = data.overview
  const sb = o.status_breakdown || {}
  const isEmp = data.scope === 'employee'
  return (
    <div className="space-y-6">
      <div>
        <h1 className="h1">{isEmp ? `Welcome, ${user.full_name}` : 'Dashboard'}</h1>
        <p className="text-sm text-slate-500">{isEmp ? 'Your assigned leads only' : 'Live figures from the database'}</p>
      </div>
      {isEmp ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
          <Stat label="Assigned" value={o.total_course_leads} />
          <Stat label="New" value={(sb.new || 0) + (sb.not_contacted || 0)} tone="blue" />
          <Stat label="Contacted" value={(sb.contacted || 0) + (sb.email_sent || 0) + (sb.opened || 0) + (sb.link_clicked || 0) + (sb.responded || 0)} />
          <Stat label="Interested" value={sb.interested || 0} tone="green" />
          <Stat label="Follow-ups pending" value={o.pending_follow_ups} tone="amber" hint={o.overdue_follow_ups ? `${o.overdue_follow_ups} overdue` : null} />
          <Stat label="Converted" value={sb.converted || 0} tone="green" />
          <Stat label="Lost" value={(sb.lost || 0) + (sb.not_interested || 0)} tone="red" />
        </div>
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
