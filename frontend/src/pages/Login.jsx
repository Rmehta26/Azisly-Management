import { useState } from 'react'
import { useAuth } from '../App'
import { ErrorBox } from '../components/ui'

export default function Login() {
  const { login } = useAuth()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await login(email, password) } catch (err) { setError(err.message) } finally { setBusy(false) }
  }
  return (
    <div className="flex min-h-screen items-center justify-center bg-brand-900 px-4">
      <form onSubmit={submit} className="card w-full max-w-sm space-y-3">
        <div>
          <h1 className="h1">Azisly.ai CRM</h1>
          <p className="text-sm text-slate-500">Sales, course marketing & lead distribution</p>
        </div>
        <ErrorBox error={error} />
        <label className="block"><span className="label">Email</span>
          <input className="input" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus /></label>
        <label className="block"><span className="label">Password</span>
          <input className="input" type="password" value={password} onChange={(e) => setPassword(e.target.value)} required /></label>
        <button className="btn w-full justify-center" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </div>
  )
}
