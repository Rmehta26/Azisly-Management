import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../api'
import { ErrorBox, Stat, useAsync } from '../components/ui'

export default function Analytics() {
  const emp = useAsync(() => api('/analytics/employees'), [])
  const asg = useAsync(() => api('/analytics/assignments'), [])
  const camp = useAsync(() => api('/analytics/campaigns'), [])
  const dash = useAsync(() => api('/analytics/dashboard'), [])
  const perf = emp.data?.performance || []
  return (
    <div className="space-y-6">
      <h1 className="h1">Analytics & Reports</h1>
      <ErrorBox error={emp.error || asg.error || camp.error} />
      {asg.data && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
          <Stat label="Total assignments" value={asg.data.total_assignments} />
          <Stat label="Active assignments" value={asg.data.active_assignments} />
          <Stat label="Reassigned leads" value={asg.data.reassigned_leads} tone="amber" />
          <Stat label="Unassigned leads" value={asg.data.unassigned_leads} tone="amber" />
          <Stat label="Notifications" value={Object.entries(asg.data.notification_status).map(([k, v]) => `${k}: ${v}`).join(' · ') || '—'} />
        </div>
      )}
      <div className="card">
        <h2 className="h2 mb-3">Employee performance</h2>
        <div className="h-72">
          <ResponsiveContainer>
            <BarChart data={perf}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} />
              <XAxis dataKey="employee_name" /><YAxis allowDecimals={false} /><Tooltip /><Legend />
              <Bar isAnimationActive={false} dataKey="assigned_leads" name="Assigned" fill="#2563eb" />
              <Bar isAnimationActive={false} dataKey="contacted" name="Contacted" fill="#0ea5e9" />
              <Bar isAnimationActive={false} dataKey="interested" name="Interested" fill="#16a34a" />
              <Bar isAnimationActive={false} dataKey="converted" name="Converted" fill="#059669" />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="overflow-x-auto">
          <table className="table mt-3">
            <thead><tr><th>Employee</th><th>Assigned (current)</th><th>Assigned (all-time)</th><th>Contacted</th><th>Interested</th><th>Follow-ups pending</th><th>Converted</th><th>Conversion rate</th></tr></thead>
            <tbody>{perf.map((p) => <tr key={p.employee_id}><td>{p.employee_name}</td><td>{p.assigned_leads}</td><td>{p.assigned_all_time}</td><td>{p.contacted}</td><td>{p.interested}</td><td>{p.pending_follow_ups}</td><td>{p.converted}</td><td>{p.conversion_rate}%</td></tr>)}</tbody>
          </table>
        </div>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card overflow-x-auto">
          <h2 className="h2 mb-2">Course-wise employee performance</h2>
          <table className="table"><thead><tr><th>Employee</th><th>Course</th><th>Leads</th><th>Converted</th></tr></thead>
            <tbody>{(emp.data?.course_matrix || []).map((r, i) => <tr key={i}><td>{r.employee}</td><td>{r.course}</td><td>{r.leads}</td><td>{r.converted}</td></tr>)}</tbody></table>
        </div>
        <div className="card overflow-x-auto">
          <h2 className="h2 mb-2">Course analytics</h2>
          <table className="table"><thead><tr><th>Course</th><th>Leads</th><th>Interested</th><th>Converted</th><th>Unassigned</th><th>Conv. %</th></tr></thead>
            <tbody>{(dash.data?.courses || []).map((c) => <tr key={c.course_id}><td>{c.course_name}</td><td>{c.total_leads}</td><td>{c.interested}</td><td>{c.converted}</td><td>{c.unassigned}</td><td>{c.conversion_rate}%</td></tr>)}</tbody></table>
          <h2 className="h2 mb-2 mt-4">Assignments by course / employee</h2>
          <div className="text-sm">{(asg.data?.by_course || []).map((r) => <span key={r.course} className="badge mr-1">{r.course}: {r.count}</span>)}</div>
          <div className="mt-1 text-sm">{(asg.data?.by_employee || []).map((r) => <span key={r.employee} className="badge mr-1">{r.employee}: {r.count}</span>)}</div>
        </div>
      </div>
      <div className="card overflow-x-auto">
        <h2 className="h2 mb-2">Campaign analytics</h2>
        <table className="table"><thead><tr><th>Campaign</th><th>Channel</th><th>Status</th><th>Recipients</th><th>Breakdown</th></tr></thead>
          <tbody>{(camp.data || []).map((c) => <tr key={c.campaign_id}><td>{c.name}</td><td>{c.channel}</td><td>{c.status}</td><td>{c.recipients}</td><td>{Object.entries(c.by_status).map(([k, v]) => `${k}: ${v}`).join(' · ')}</td></tr>)}</tbody></table>
      </div>
    </div>
  )
}
