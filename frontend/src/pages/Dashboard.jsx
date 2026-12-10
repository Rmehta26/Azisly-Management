import { useEffect, useState } from 'react'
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

// The salesperson's own Google Sheet (kept in step with Azisly.ai both ways) + Excel upload as the fallback.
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
            {s ? <>Update the orange columns there (dropdowns; double-click a date cell for the calendar). Azisly.ai saves your changes every 2 minutes, or now with Sync now.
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
      {s?.problems > 0 && <p className="text-sm text-amber-700">{s.problems} row(s) in your sheet weren't saved — see the "Check" column.</p>}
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
          <p className="text-xs text-slate-500">Each candidate belongs to only one salesperson. You also get this Excel by email whenever new leads are assigned to you.</p>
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
            <thead><tr><th>Candidate</th><th>Email</th><th>Mobile</th><th>Course</th><th>Status</th><th>Assigned on</th></tr></thead>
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

// ------------------------------------------------------------------ presentation dashboard (admins / managers)
const STEP_LABEL = { reached: 'Emails reached', opened: 'Opened', clicked: 'Clicked link', replied: 'Replied', interested: 'Interested', converted: 'Converted' }
const STEP_COLOR = { reached: 'bg-slate-400', opened: 'bg-sky-500', clicked: 'bg-blue-600', replied: 'bg-indigo-600', interested: 'bg-emerald-500', converted: 'bg-emerald-700' }
const pct = (a, b) => (b ? Math.round((1000 * a) / b) / 10 : 0)
const num = (n) => (n ?? 0).toLocaleString('en-IN')

function Kpi({ label, value, now, before, tone = 'text-slate-900', sub }) {
  const diff = now != null ? now - (before || 0) : null
  return (
    <div className="card min-w-0">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 text-3xl font-bold tabular-nums ${tone}`}>{num(value)}</div>
      <div className="mt-1 text-xs text-slate-500">
        {now != null && <span className={diff > 0 ? 'font-semibold text-emerald-600' : diff < 0 ? 'font-semibold text-red-600' : ''}>{num(now)} in last 7 days{diff ? ` (${diff > 0 ? '▲' : '▼'} ${num(Math.abs(diff))})` : ''}</span>}
        {sub && <span>{now != null ? ' · ' : ''}{sub}</span>}
      </div>
    </div>
  )
}

function Funnel({ funnel }) {
  const [courseId, setCourseId] = useState('')
  const row = courseId ? funnel.courses.find((c) => String(c.course_id) === courseId) : funnel.total
  if (!row) return null
  const top = row.reached || 1
  return (
    <div className="card space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="h2">Engagement funnel</h2>
          <p className="text-xs text-slate-500">Mergo and Azisly.ai emails together. Each candidate counts at the furthest step they reached.</p>
        </div>
        <select className="input w-auto" value={courseId} onChange={(e) => setCourseId(e.target.value)}>
          <option value="">All courses</option>
          {funnel.courses.map((c) => <option key={c.course_id} value={c.course_id}>{c.course_name}</option>)}
        </select>
      </div>
      <div className="space-y-2">
        {funnel.steps.map((s, i) => {
          const v = row[s] || 0
          const prev = i ? row[funnel.steps[i - 1]] || 0 : null
          return (
            <div key={s} className="grid grid-cols-[9rem_1fr_7.5rem] items-center gap-3 text-sm">
              <div className="font-medium text-slate-700">{STEP_LABEL[s]}</div>
              <div className="h-7 rounded-md bg-slate-100">
                <div className={`flex h-7 items-center rounded-md px-2 text-xs font-semibold text-white ${STEP_COLOR[s]}`}
                  style={{ width: `${Math.max(v ? 3 : 0, (100 * v) / top)}%`, minWidth: v ? '2.5rem' : 0 }}>{num(v)}</div>
              </div>
              <div className="text-right text-xs text-slate-500">{i === 0 ? 'candidates' : <><b className="text-slate-700">{pct(v, row.reached)}%</b> of reached{prev ? ` · ${pct(v, prev)}% step` : ''}</>}</div>
            </div>
          )
        })}
      </div>
      <div className="flex flex-wrap gap-3 border-t border-slate-100 pt-3 text-sm">
        <span className="rounded-full bg-emerald-50 px-3 py-1 text-emerald-800">Engaged and with a salesperson: <b>{num(row.engaged_assigned)}</b></span>
        <span className={`rounded-full px-3 py-1 ${row.engaged_unassigned ? 'bg-amber-50 text-amber-800' : 'bg-slate-50 text-slate-600'}`}>Engaged, waiting for assignment: <b>{num(row.engaged_unassigned)}</b></span>
      </div>
    </div>
  )
}

function TeamTable({ team }) {
  return (
    <div className="card overflow-x-auto">
      <h2 className="h2 mb-3">Team performance</h2>
      <table className="table">
        <thead><tr><th>Salesperson</th><th className="text-right">Leads</th><th className="text-right">Engaged</th><th className="text-right">Interested</th><th className="text-right">Converted</th><th className="text-right">Conv. %</th><th className="text-right">Overdue</th></tr></thead>
        <tbody>{team.map((e) => (
          <tr key={e.employee_id}>
            <td className="font-medium">{e.employee_name}</td>
            <td className="text-right tabular-nums">{num(e.assigned_leads)}</td>
            <td className="text-right tabular-nums">{num(e.engaged_waiting)}</td>
            <td className="text-right tabular-nums text-emerald-700">{num(e.interested)}</td>
            <td className="text-right tabular-nums font-semibold text-emerald-700">{num(e.converted)}</td>
            <td className="text-right tabular-nums">{e.conversion_rate}%</td>
            <td className={`text-right tabular-nums ${e.overdue_follow_ups ? 'font-semibold text-red-600' : 'text-slate-400'}`}>{num(e.overdue_follow_ups)}</td>
          </tr>))}</tbody>
      </table>
      <p className="mt-2 text-xs text-slate-500">Engaged = candidates with this person who opened, clicked or replied and haven't been worked on yet.</p>
    </div>
  )
}

const ACT = {
  opened: ['👁', 'opened the email', 'text-sky-700'], link_clicked: ['🔗', 'clicked the course link', 'text-blue-700'],
  responded: ['✉️', 'replied', 'text-indigo-700'], interested: ['⭐', 'is interested', 'text-emerald-700'],
  converted: ['🎓', 'converted', 'text-emerald-800'], assigned: ['➜', 'assigned to', 'text-slate-700'], reassigned: ['⇄', 'moved to', 'text-slate-700'],
}
const ago = (iso) => {
  if (!iso) return ''
  const s = (Date.now() - new Date(iso.endsWith('Z') || iso.includes('+') ? iso : `${iso}Z`)) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return `${Math.floor(s / 86400)} d ago`
}

function ActivityFeed({ items }) {
  return (
    <div className="card">
      <h2 className="h2 mb-3">Live activity</h2>
      {!items.length && <p className="text-sm text-slate-500">Nothing yet. Opens, clicks, replies and assignments appear here as they happen.</p>}
      <ul className="max-h-96 space-y-2 overflow-y-auto pr-1">
        {items.map((a, i) => {
          const [icon, text, tone] = ACT[a.kind] || ['•', a.kind, 'text-slate-700']
          const isAssign = a.kind === 'assigned' || a.kind === 'reassigned'
          return (
            <li key={i} className="flex gap-3 rounded-lg border border-slate-100 px-3 py-2 text-sm">
              <span className="w-5 text-center">{icon}</span>
              <div className="min-w-0 flex-1">
                <Link className="font-medium text-brand-700 hover:underline" to={`/crm/${a.student_id}`}>{a.student}</Link>{' '}
                <span className={tone}>{text}{isAssign ? <> <b>{a.employee || '—'}</b></> : null}</span>
                <div className="text-xs text-slate-500">{a.course}{isAssign ? ` · ${a.source === 'auto' ? 'automatic (engaged)' : 'by an admin'}` : a.source && a.source !== 'manual' ? ` · via ${a.source}` : ''}{!isAssign && a.employee ? ` · with ${a.employee}` : ''}</div>
              </div>
              <span className="shrink-0 text-xs text-slate-400">{ago(a.at)}</span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}

function PresentationDashboard() {
  const eng = useAsync(() => api('/analytics/engagement'), [])
  const [stamp, setStamp] = useState(new Date())
  const { reload } = eng
  useEffect(() => {
    const t = setInterval(() => { reload(); setStamp(new Date()) }, 60000)
    return () => clearInterval(t)
  }, [reload])
  if (eng.error) return <ErrorBox error={eng.error} />
  if (!eng.data) return <div className="card text-sm text-slate-500">Loading engagement…</div>
  const { funnel, trend, team, activity } = eng.data
  const t = funnel.total
  const c = trend.current, p = trend.previous
  return (
    <>
      <div className="flex items-center gap-2 text-xs text-slate-500">
        <span className="relative flex h-2 w-2"><span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" /><span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500" /></span>
        Live · refreshes every minute · updated {stamp.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-5">
        <Kpi label="Candidates reached" value={t.reached} sub="by course emails" />
        <Kpi label="Engaged" value={t.opened} now={c.opened + c.clicked + c.replied} before={p.opened + p.clicked + p.replied} tone="text-sky-700" sub={`${pct(t.opened, t.reached)}% of reached`} />
        <Kpi label="Replied" value={t.replied} now={c.replied} before={p.replied} tone="text-indigo-700" />
        <Kpi label="With a salesperson" value={t.engaged_assigned} tone="text-brand-600" sub={t.engaged_unassigned ? `${num(t.engaged_unassigned)} waiting` : 'none waiting'} />
        <Kpi label="Converted" value={t.converted} now={c.converted} before={p.converted} tone="text-emerald-700" />
      </div>
      <Funnel funnel={funnel} />
      <div className="grid gap-4 lg:grid-cols-5">
        <div className="lg:col-span-3"><TeamTable team={team} /></div>
        <div className="lg:col-span-2"><ActivityFeed items={activity} /></div>
      </div>
    </>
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
      ) : <PresentationDashboard />}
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
      {!isEmp && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
          <Stat label="Total candidates" value={o.total_students?.toLocaleString('en-IN')} />
          <Stat label="Course leads" value={o.total_course_leads?.toLocaleString('en-IN')} />
          <Stat label="Unassigned leads" value={o.unassigned_leads?.toLocaleString('en-IN')} tone="amber" />
          <Stat label="Emails sent" value={o.emails_sent?.toLocaleString('en-IN')} hint={o.emails_simulated ? `+${o.emails_simulated} simulated (not delivered)` : null} />
          <Stat label="WhatsApp messages" value={o.whatsapp_sent} hint={o.whatsapp_simulated ? `+${o.whatsapp_simulated} simulated` : null} />
          <Stat label="Pending follow-ups" value={o.pending_follow_ups} tone="amber" hint={o.overdue_follow_ups ? `${o.overdue_follow_ups} overdue` : null} />
        </div>
      )}
      {!isEmp && data.mine && <MyLeadsSection mine={data.mine} />}
      <details className="card">
        <summary className="cursor-pointer text-sm font-semibold text-slate-700">System status: Gmail connection and email tracking</summary>
        <div className="mt-3"><EmailTrackingSection /></div>
      </details>
    </div>
  )
}
