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
import Integrations from './pages/Integrations'
import Settings from './pages/Settings'
import Outreach from './pages/Outreach'
import Outbox from './pages/Outbox'

const AuthCtx = createContext(null)
export const useAuth = () => useContext(AuthCtx)

const NAV = [
  { to: '/', label: 'Dashboard', roles: ['admin', 'manager', 'employee'] },
  { to: '/outreach', label: 'Course Outreach', roles: ['admin', 'manager'] },
  { to: '/students', label: 'Student Database', roles: ['admin', 'manager'] },
  { to: '/imports', label: 'Data Import', roles: ['admin', 'manager'] },
  { to: '/courses', label: 'Course Management', roles: ['admin', 'manager'] },
  { to: '/jobs', label: 'Job Posting', roles: ['admin', 'manager'] },
  { to: '/leads', label: 'Lead Management', roles: ['admin', 'manager', 'employee'], employeeLabel: 'My Leads' },
  { to: '/assignment', label: 'Lead Assignment', roles: ['admin', 'manager'] },
  { to: '/employees', label: 'Employee Management', roles: ['admin', 'manager'] },
  { to: '/campaigns', label: 'Campaign Management', roles: ['admin', 'manager'] },
  { to: '/email', label: 'Email Automation', roles: ['admin', 'manager'] },
  { to: '/whatsapp', label: 'WhatsApp Automation', roles: ['admin', 'manager'] },
  { to: '/crm', label: 'CRM', roles: ['admin', 'manager', 'employee'] },
  { to: '/follow-ups', label: 'Follow-up Management', roles: ['admin', 'manager', 'employee'] },
  { to: '/analytics', label: 'Analytics & Reports', roles: ['admin', 'manager'] },
  { to: '/integrations', label: 'Integrations', roles: ['admin', 'manager'] },
  { to: '/outbox', label: 'Test Outbox', roles: ['admin', 'manager'] },
  { to: '/settings', label: 'Settings', roles: ['admin', 'manager', 'employee'] },
]

function TestModeBanner() {
  const { sending, user } = useAuth()
  if (!sending?.test_mode) return null
  const live = sending.email_mode === 'test_allowlist'
  return (
    <div className="bg-violet-700 px-4 py-1.5 text-center text-xs font-medium text-white">
      TEST MODE · {live
        ? <>emails are delivered only to {sending.allowed_test_recipients.join(' and ')}; nobody else is contacted</>
        : <>no emails or WhatsApp messages leave this computer</>}
      {user.role !== 'employee' && <> · <NavLink to="/outbox" className="underline">see Test Outbox</NavLink></>}
    </div>
  )
}

function Layout({ children }) {
  const { user, tenant, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const items = NAV.filter((n) => n.roles.includes(user.role))
  return (
    <div className="min-h-screen md:flex">
      <aside className={`${open ? 'block' : 'hidden'} md:block w-full md:w-60 shrink-0 bg-brand-900 text-slate-100 md:min-h-screen`}>
        <div className="px-4 py-4">
          <div className="text-lg font-bold">Azisly.ai CRM</div>
          <div className="text-xs text-slate-300">{tenant?.name}</div>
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
            {user.full_name} <span className="badge ml-1 capitalize">{user.role}</span>
          </div>
          <button className="btn-secondary" onClick={logout}>Log out</button>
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

  const ctx = {
    ...auth,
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
        <Route path="/outbox" element={<Protected roles={M}><Outbox /></Protected>} />
        <Route path="/outreach" element={<Protected roles={M}><Outreach /></Protected>} />
        <Route path="/students" element={<Protected roles={M}><Students /></Protected>} />
        <Route path="/imports" element={<Protected roles={M}><Imports /></Protected>} />
        <Route path="/courses" element={<Protected roles={M}><Courses /></Protected>} />
        <Route path="/jobs" element={<Protected roles={M}><Jobs /></Protected>} />
        <Route path="/leads" element={<Protected><Leads /></Protected>} />
        <Route path="/assignment" element={<Protected roles={M}><Assignment /></Protected>} />
        <Route path="/employees" element={<Protected roles={M}><Employees /></Protected>} />
        <Route path="/campaigns" element={<Protected roles={M}><Campaigns /></Protected>} />
        <Route path="/email" element={<Protected roles={M}><Campaigns channel="email" /></Protected>} />
        <Route path="/whatsapp" element={<Protected roles={M}><Campaigns channel="whatsapp" /></Protected>} />
        <Route path="/crm" element={<Protected><Crm /></Protected>} />
        <Route path="/crm/:studentId" element={<Protected><Crm /></Protected>} />
        <Route path="/follow-ups" element={<Protected><FollowUps /></Protected>} />
        <Route path="/analytics" element={<Protected roles={M}><Analytics /></Protected>} />
        <Route path="/integrations" element={<Protected roles={M}><Integrations /></Protected>} />
        <Route path="/settings" element={<Protected><Settings /></Protected>} />
        <Route path="*" element={<Navigate to="/" />} />
      </Routes>
    </AuthCtx.Provider>
  )
}
