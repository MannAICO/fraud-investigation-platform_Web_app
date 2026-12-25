import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, appConfig, saveSession, session } from '../api'
import AiAccess from '../components/AiAccess'
import MfaSetup from '../components/MfaSetup'
import { Card } from '../components/ui'

function Shell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="login">
      <div className="login-card">
        <img src="/favicon.svg" alt="" width={40} />
        <h1>{title}</h1>
        {children}
        <div className="login-links small"><Link to="/login">Back to sign in</Link></div>
      </div>
    </div>
  )
}

const RULES = 'At least 10 characters, with letters and numbers.'

export function Forgot() {
  const [email, setEmail] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true)
    try { setMsg((await api('/api/auth/forgot', { method: 'POST', body: JSON.stringify({ email }) })).message) }
    catch (ex: any) { setMsg(ex.message) }
    setBusy(false)
  }
  return (
    <Shell title="Reset your password">
      {msg ? <div className="banner ok">{msg}</div> : (
        <form onSubmit={submit} className="form-col">
          <p className="muted small">We'll email you a link that works once and expires in 30 minutes.</p>
          <label>Email<input type="email" required value={email} onChange={e => setEmail(e.target.value)} autoComplete="username" /></label>
          <button className="btn primary" disabled={busy}>Send reset link</button>
        </form>)}
    </Shell>
  )
}

export function Reset() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const activating = params.get('activate') === '1'
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [err, setErr] = useState('')
  const [done, setDone] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (pw !== pw2) { setErr('The two passwords are different'); return }
    setBusy(true); setErr('')
    try {
      const r = await api('/api/auth/reset', { method: 'POST', body: JSON.stringify({ token, password: pw }) })
      setDone(r.email)
    } catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }
  return (
    <Shell title={activating ? 'Choose your password' : 'Set a new password'}>
      {!token ? <div className="err">This link is missing its token. Use the link from your email.</div> :
        done ? <div className="banner ok">Password saved for {done}. You can now <Link to="/login">sign in</Link>.</div> : (
          <form onSubmit={submit} className="form-col">
            <label>New password<input type="password" required value={pw} onChange={e => setPw(e.target.value)} autoComplete="new-password" /></label>
            <label>Repeat it<input type="password" required value={pw2} onChange={e => setPw2(e.target.value)} autoComplete="new-password" /></label>
            <p className="muted small">{RULES}</p>
            {err && <div className="err">{err}</div>}
            <button className="btn primary" disabled={busy}>Save password</button>
          </form>)}
    </Shell>
  )
}

export function Activate() {
  const [customerId, setCustomerId] = useState('')
  const [email, setEmail] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true)
    try { setMsg((await api('/api/auth/activate', { method: 'POST', body: JSON.stringify({ customer_id: customerId, email }) })).message) }
    catch (ex: any) { setMsg(ex.message) }
    setBusy(false)
  }
  return (
    <Shell title="Set up online access">
      {msg ? <div className="banner ok">{msg}</div> : (
        <form onSubmit={submit} className="form-col">
          <p className="muted small">Enter your customer number and the email address we have on file. We'll email you a link to choose a password.</p>
          <label>Customer number<input required placeholder="CUST-0001" value={customerId} onChange={e => setCustomerId(e.target.value)} /></label>
          <label>Email on file<input type="email" required value={email} onChange={e => setEmail(e.target.value)} /></label>
          <button className="btn primary" disabled={busy}>Email me a link</button>
        </form>)}
    </Shell>
  )
}

export function Account() {
  const s = session()!
  const [cur, setCur] = useState('')
  const [pw, setPw] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setMsg(null)
    try {
      await api('/api/auth/change-password', { method: 'POST', body: JSON.stringify({ current_password: cur, new_password: pw }) })
      saveSession({ ...s, user: { ...s.user, must_change_password: false } })
      setMsg({ ok: true, text: 'Password changed.' }); setCur(''); setPw('')
    } catch (ex: any) { setMsg({ ok: false, text: ex.message }) }
    setBusy(false)
  }
  return (
    <>
      <div className="page-h"><div><h1>Account</h1><p className="muted">{s.user.name} · {s.user.role}{s.user.customer_id ? ` · ${s.user.customer_id}` : ''}</p></div></div>
      <Card title="Change password" className="narrow">
        <form onSubmit={submit} className="form-col">
          <label>Current password<input type="password" required value={cur} onChange={e => setCur(e.target.value)} autoComplete="current-password" /></label>
          <label>New password<input type="password" required value={pw} onChange={e => setPw(e.target.value)} autoComplete="new-password" /></label>
          <p className="muted small">{RULES}</p>
          {msg && <div className={msg.ok ? 'banner ok' : 'err'}>{msg.text}</div>}
          <button className="btn primary" disabled={busy}>Change password</button>
        </form>
      </Card>
      <TwoFactor />
      {s.user.role !== 'customer' && <AiAccess />}
    </>
  )
}

function TwoFactor() {
  const s = session()!
  const [on, setOn] = useState<boolean>(!!s.user.mfa_enabled)
  const [required, setRequired] = useState(false)
  const [mode, setMode] = useState<'idle' | 'setup' | 'disable'>('idle')
  const [pw, setPw] = useState('')
  const [code, setCode] = useState('')
  const [err, setErr] = useState('')
  useEffect(() => {
    api('/api/auth/me').then(m => setOn(m.mfa_enabled)).catch(() => {})
    appConfig().then(c => setRequired((c as any).mfa_required_roles?.includes(s.user.role))).catch(() => {})
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  const save = (v: boolean) => { setOn(v); saveSession({ ...s, user: { ...s.user, mfa_enabled: v } }) }

  async function disable(e: React.FormEvent) {
    e.preventDefault(); setErr('')
    try { await api('/api/auth/mfa/disable', { method: 'POST', body: JSON.stringify({ password: pw, code }) }); save(false); setMode('idle'); setPw(''); setCode('') }
    catch (ex: any) { setErr(ex.message) }
  }

  return (
    <Card title="Two-factor sign-in" className="narrow" right={on ? <span className="status s-approved">on</span> : <span className="status">off</span>}>
      {mode === 'setup' ? <MfaSetup onDone={() => { save(true); setMode('idle') }} /> :
        mode === 'disable' ? (
          <form className="form-col" onSubmit={disable}>
            <label>Password<input type="password" required value={pw} onChange={e => setPw(e.target.value)} autoComplete="current-password" /></label>
            <label>Code from your app (or a recovery code)<input required value={code} onChange={e => setCode(e.target.value)} autoComplete="one-time-code" /></label>
            {err && <div className="err">{err}</div>}
            <div className="btns"><button className="btn reject">Turn off</button><button type="button" className="btn ghost" onClick={() => setMode('idle')}>Cancel</button></div>
          </form>) : (
          <>
            <p className="small">{on ? 'Signing in needs your password and a code from your authenticator app.'
              : 'Add a second step to signing in: a code from an authenticator app on your phone.'}</p>
            {on ? (required ? <p className="muted small">Required for your role, so it can't be turned off. If you lose your phone, use a recovery code or ask an admin to reset it.</p>
              : <button className="btn ghost" onClick={() => setMode('disable')}>Turn off</button>)
              : <button className="btn primary" onClick={() => setMode('setup')}>Set up two-factor</button>}
          </>)}
    </Card>
  )
}
