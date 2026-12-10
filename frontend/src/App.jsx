import { createContext, useContext, useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useNavigate } from 'react-router-dom'
import { api, setToken, getToken } from './api'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import Students from './pages/Students'
import Imports from './pages/Imports'
import Courses from './pages/Courses'
import Jobs from './pages/Jobs'
import Leads from './pages/Leads'
import Assignment from './pages/Assignment'
import Employees from './pages/Employees'
import Campaigns from './pages/Campaigns'
import Crm from './pages/Crm'
import FollowUps from './pages/FollowUps'
import Analytics from './pages/Analytics'
import Settings from './pages/Settings'
import Outreach from './pages/Outreach'

const AuthCtx = createContext(null)
export const useAuth = () => useContext(AuthCtx)

// One menu item per job. Related pages are reached from inside these (e.g. Import from Candidates,
// Assign/Reassign from Leads, Integrations & Test Outbox as Settings tabs).
const NAV = [
  { to: '/', label: 'Dashboard', roles: ['admin', 'manager', 'employee'] },
  { to: '/students', label: 'Candidates', roles: ['admin', 'manager'] },
  { to: '/outreach', label: 'Course Outreach', roles: ['admin', 'manager'] },
  { to: '/leads', label: 'Leads', roles: ['admin', 'manager', 'employee'], employeeLabel: 'My Leads' },
  { to: '/follow-ups', label: 'Follow-ups', roles: ['admin', 'manager', 'employee'] },
  { to: '/campaigns', label: 'Campaigns', roles: ['admin', 'manager'] },
  { to: '/courses', label: 'Courses', roles: ['admin', 'manager'] },
  { to: '/employees', label: 'Team', roles: ['admin', 'manager'] },
  { to: '/analytics', label: 'Reports', roles: ['admin', 'manager'] },
  { to: '/jobs', label: 'Jobs', roles: ['admin', 'manager'] },
  { to: '/settings', label: 'Settings', roles: ['admin', 'manager', 'employee'] },
]

function TestModeBanner() {
  const { sending, user } = useAuth()
  if (!sending?.test_mode) return null
  const live = sending.email_mode === 'test_allowlist'
  // team addresses (company domain) vs the test lead(s), so staff are not mistaken for test candidates
  const all = sending.allowed_test_recipients || []
  const team = all.filter((e) => e.toLowerCase().endsWith('@azisly.ai'))
  const testLeads = all.filter((e) => !team.includes(e))
  return (
    <div className="bg-violet-700 px-4 py-1.5 text-center text-xs font-medium text-white">
      TEST MODE · {live
        ? <>emails reach only the test lead {testLeads.join(', ') || '(none)'}{team.length > 0 && <> and the team&apos;s own inboxes</>}; no other candidate is contacted</>
        : <>no emails or WhatsApp messages leave this computer</>}
      {user.role !== 'employee' && <> · <NavLink to="/settings?tab=outbox" className="underline">see Test Outbox</NavLink></>}
    </div>
  )
}

function Layout({ children }) {
  const { user, tenant, logout, canSwitchView, salesView, switchView } = useAuth()
  const [open, setOpen] = useState(false)
  const items = NAV.filter((n) => n.roles.includes(user.role))
  return (
    <div className="min-h-screen md:flex">
      <aside className={`${open ? 'block' : 'hidden'} md:block w-full md:w-60 shrink-0 bg-brand-900 text-slate-100 md:min-h-screen`}>
        <div className="px-4 py-4">
          <div className="text-lg font-bold">Azisly.ai</div>
          {tenant?.name && tenant.name !== 'Azisly.ai' && <div className="text-xs text-slate-300">{tenant.name}</div>}
        </div>
        <nav className="px-2 pb-4">
          {items.map((n) => (
            <NavLink key={n.to} to={n.to} end={n.to === '/'} onClick={() => setOpen(false)}
              className={({ isActive }) => `block rounded-lg px-3 py-1.5 text-sm ${isActive ? 'bg-brand-600 text-white' : 'text-slate-200 hover:bg-white/10'}`}>
              {user.role === 'employee' && n.employeeLabel ? n.employeeLabel : n.label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="min-w-0 flex-1">
        <TestModeBanner />
        <header className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-2">
          <button className="btn-secondary md:hidden" onClick={() => setOpen(!open)}>Menu</button>
          <div className="text-sm text-slate-600">
            {user.full_name} <span className="badge ml-1 capitalize">{salesView ? 'sales view' : user.role}</span>
          </div>
          <div className="flex items-center gap-2">
            {canSwitchView && (
              <div className="flex overflow-hidden rounded-lg border border-slate-300 text-sm" role="group" aria-label="Switch view">
                <button onClick={() => switchView(false)} className={`px-3 py-1.5 ${!salesView ? 'bg-brand-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}>Admin view</button>
                <button onClick={() => switchView(true)} className={`px-3 py-1.5 ${salesView ? 'bg-brand-600 text-white' : 'bg-white text-slate-600 hover:bg-slate-50'}`}>My sales view</button>
              </div>
            )}
            <button className="btn-secondary" onClick={logout}>Log out</button>
          </div>
        </header>
        <main className="p-4 md:p-6">{children}</main>
      </div>
    </div>
  )
}

function Protected({ roles, children }) {
  const { user } = useAuth()
  if (!user) return <Navigate to="/login" replace />
  if (roles && !roles.includes(user.role)) return <Navigate to="/" replace />
  return <Layout>{children}</Layout>
}

export default function App() {
  const [auth, setAuth] = useState({ user: null, tenant: null, ready: false })
  const navigate = useNavigate()

  useEffect(() => {
    if (!getToken()) { setAuth({ user: null, tenant: null, ready: true }); return }
    api('/auth/me').then((d) => setAuth({ ...d, ready: true })).catch(() => setAuth({ user: null, tenant: null, ready: true }))
  }, [])

  // Admins/managers who are also on the sales team can switch to the sales employee screens ("My sales view").
  // In that view the app treats them as an employee (menu, pages, permissions) and pages filter to their own leads.
  const realUser = auth.user
  const canSwitch = !!realUser && realUser.role !== 'employee' && !!realUser.employee_id
  const viewKey = realUser ? `azisly_view_${realUser.id}` : null
  const [salesView, setSalesView] = useState(false)
  useEffect(() => {
    if (!viewKey) return
    try { setSalesView(localStorage.getItem(viewKey) === 'sales') } catch { /* storage unavailable */ }
  }, [viewKey])
  const switchView = (sales) => {
    setSalesView(sales)
    try { sales ? localStorage.setItem(viewKey, 'sales') : localStorage.removeItem(viewKey) } catch { /* ignore */ }
    navigate('/')
  }
  const inSalesView = canSwitch && salesView
  const ctx = {
    ...auth,
    user: realUser ? { ...realUser, role: inSalesView ? 'employee' : realUser.role, realRole: realUser.role } : null,
    canSwitchView: canSwitch,
    salesView: inSalesView,
    switchView,
    login: async (email, password) => {
      const d = await api('/auth/login', { method: 'POST', body: { email, password } })
      setToken(d.access_token)
      const me = await api('/auth/me').catch(() => null)  // includes test-mode / sending status
      setAuth({ user: d.user, tenant: d.tenant, sending: me?.sending, ready: true })
      navigate('/')
    },
    logout: () => { setToken(null); setAuth({ user: null, tenant: null, ready: true }); navigate('/login') },
  }
  if (!auth.ready) return <div className="p-8 text-slate-500">Loading…</div>
  const M = ['admin', 'manager']
  return (
    <AuthCtx.Provider value={ctx}>
      <Routes>
        <Route path="/login" element={auth.user ? <Navigate to="/" /> : <Login />} />
        <Route path="/" element={<Protected><Dashboard /></Protected>} />
        <Route path="/outreach" element={<Protected roles={M}><Outreach /></Protected>} />
        <Route path="/students" element={<Protected roles={M}><Students /></Protected>} />
        <Route path="/imports" element={<Protected roles={M}><Imports /></Protected>} />
        <Route path="/courses" element={<Protected roles={M}><Courses /></Protected>} />
        <Route path="/jobs" element={<Protected roles={M}><Jobs /></Protected>} />
        <Route path="/leads" element={<Protected><Leads /></Protected>} />
        <Route path="/assignment" element={<Protected roles={M}><Assignment /></Protected>} />
        <Route path="/employees" element={<Protected roles={M}><Employees /></Protected>} />
        <Route path="/campaigns" element={<Protected roles={M}><Campaigns /></Protected>} />
        <Route path="/crm/:studentId" element={<Protected><Crm /></Protected>} />
        <Route path="/follow-ups" element={<Protected><FollowUps /></Protected>} />
        <Route path="/analytics" element={<Protected roles={M}><Analytics /></Protected>} />
        <Route path="/settings" element={<Protected><Settings /></Protected>} />
        {/* old addresses from the previous menu forward to where those features live now */}
        <Route path="/email" element={<Navigate to="/campaigns" replace />} />
        <Route path="/whatsapp" element={<Navigate to="/campaigns" replace />} />
        <Route path="/crm" element={<Navigate to={auth.user?.role === 'employee' ? '/leads' : '/students'} replace />} />
        <Route path="/integrations" element={<Navigate to="/settings?tab=integrations" replace />} />
        <Route path="/outbox" element={<Navigate to="/settings?tab=outbox" replace />} />
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
    </AuthCtx.Provider>
  )
}
