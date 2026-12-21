import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, appConfig, saveSession } from '../api'
import MfaSetup from '../components/MfaSetup'

const DEMO = [
  { email: 'analyst@demo.bank', label: 'Analyst', note: 'investigates and approves' },
  { email: 'auditor@demo.bank', label: 'Auditor', note: 'read-only, audit log' },
  { email: 'admin@demo.bank', label: 'Admin', note: 'everything, users, outbox' },
  { email: 'customer@demo.bank', label: 'Customer', note: 'disputes portal' },
]

export default function Login() {
  const nav = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [demo, setDemo] = useState(false)
  const [step, setStep] = useState<{ kind: 'code' | 'setup'; token: string } | null>(null)
  const [code, setCode] = useState('')
  const [recovery, setRecovery] = useState(false)

  useEffect(() => { appConfig().then(c => setDemo(c.demo_mode)).catch(() => {}) }, [])

  async function submit(e: React.FormEvent, override?: { email: string; password: string }) {
    e.preventDefault()
    setBusy(true); setErr('')
    try {
      const r = await api('/api/auth/login', { method: 'POST', body: JSON.stringify(override ?? { email, password }) })
      if (r.mfa_required) setStep({ kind: 'code', token: r.mfa_token })
      else if (r.mfa_setup_required) setStep({ kind: 'setup', token: r.mfa_token })
      else done(r)
    } catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }

  function done(r: any) {
    saveSession({ token: r.token, user: r.user })
    nav(r.user.role === 'customer' ? '/portal' : '/')
  }

  async function verify(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr('')
    try { done(await api('/api/auth/mfa/verify', { method: 'POST', body: JSON.stringify({ mfa_token: step!.token, code }) })) }
    catch (ex: any) {
      setErr(ex.message)
      if (/expired|sign in again/i.test(ex.message)) { setStep(null); setCode('') }
    }
    setBusy(false)
  }

  if (step?.kind === 'setup') return (
    <div className="login">
      <div className="login-card">
        <img src="/favicon.svg" alt="" width={40} />
        <h1>Set up two-factor sign-in</h1>
        <p className="muted small">Your role needs a code from an authenticator app as well as your password.</p>
        <MfaSetup mfaToken={step.token} onDone={done} />
        <button className="link small" onClick={() => setStep(null)}>Cancel</button>
      </div>
    </div>)

  if (step?.kind === 'code') return (
    <div className="login">
      <form className="login-card" onSubmit={verify}>
        <img src="/favicon.svg" alt="" width={40} />
        <h1>Enter your code</h1>
        <p className="muted small">{recovery ? 'Enter one of the recovery codes you saved when you set up two-factor.' : 'Open your authenticator app and enter the 6-digit code.'}</p>
        <label>{recovery ? 'Recovery code' : 'Code'}
          <input autoFocus inputMode={recovery ? 'text' : 'numeric'} autoComplete="one-time-code" required value={code} onChange={e => setCode(e.target.value)} /></label>
        {err && <div className="err">{err}</div>}
        <button className="btn primary" disabled={busy}>{busy ? 'Checking…' : 'Sign in'}</button>
        <div className="login-links small">
          <button type="button" className="link" onClick={() => { setRecovery(!recovery); setCode(''); setErr('') }}>{recovery ? 'Use the app code' : 'Lost your phone? Use a recovery code'}</button>
          <button type="button" className="link" onClick={() => { setStep(null); setCode(''); setErr('') }}>Back</button>
        </div>
      </form>
    </div>)

  return (
    <div className="login">
      <form className="login-card" onSubmit={submit}>
        <img src="/favicon.svg" alt="" width={44} />
        <h1>Fraud Investigation Platform</h1>
        <p className="muted">AI-assisted dispute and fraud investigation with human approval.</p>
        <label>Email<input type="email" value={email} onChange={e => setEmail(e.target.value)} autoComplete="username" required /></label>
        <label>Password<input type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" required /></label>
        {err && <div className="err">{err}</div>}
        <button className="btn primary" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'}</button>
        <div className="login-links small">
          <Link to="/forgot">Forgot password?</Link>
          <Link to="/activate">Customer? Set up online access</Link>
        </div>
        {demo && (
          <div className="demo">
            <div className="muted small">Demo accounts (synthetic data, password <code>demo1234</code>):</div>
            {DEMO.map(d => (
              <button type="button" key={d.email} className="btn ghost" disabled={busy}
                onClick={e => submit(e, { email: d.email, password: 'demo1234' })}>
                <b>{d.label}</b> <span className="muted small">{d.note}</span>
              </button>
            ))}
          </div>)}
      </form>
    </div>
  )
}
