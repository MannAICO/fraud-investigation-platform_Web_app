import { useEffect, useState } from 'react'
import { Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api, saveSession, session } from './api'
import Notifications from './components/Notifications'
import { Account, Activate, Forgot, Reset } from './pages/AccountPages'
import Audit from './pages/Audit'
import CaseView from './pages/CaseView'
import Cases from './pages/Cases'
import Login from './pages/Login'
import Metrics from './pages/Metrics'
import NewDispute from './pages/NewDispute'
import Outbox from './pages/Outbox'
import RuleTester from './pages/RuleTester'
import { PortalDispute, PortalHome, PortalNew } from './pages/Portal'
import Users from './pages/Users'

/** Shared frame: sidebar on desktop, slide-in drawer with a menu button on phones. */
function Frame({ nav, foot, title }: { nav: React.ReactNode; foot: string; title: string }) {
  const s = session()!
  const go = useNavigate()
  const loc = useLocation()
  const [open, setOpen] = useState(false)
  useEffect(() => setOpen(false), [loc.pathname])
  return (
    <div className={`shell ${open ? 'drawer-open' : ''}`}>
      <aside className="side" aria-label="Main menu">
        <div className="brand"><img src="/favicon.svg" alt="" /> <span>{title}<br /><small>{s.user.role === 'customer' ? 'Disputes portal' : 'Platform'}</small></span></div>
        <nav>{nav}</nav>
        <div className="side-foot">{foot}</div>
      </aside>
      <div className="scrim" onClick={() => setOpen(false)} />
      <div className="main">
        <header className="top">
          <button className="menu-b" aria-label="Open menu" onClick={() => setOpen(true)}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M3 6h18M3 12h18M3 18h18" /></svg>
          </button>
          <span className="top-title">{title}</span>
          <div className="who">
            <Notifications />
            <span className="who-name">{s.user.name}</span><span className="role">{s.user.role}</span>
            <button className="link" onClick={() => { saveSession(null); go('/login') }}>Sign out</button>
          </div>
        </header>
        {s.user.must_change_password && <div className="banner bad slim">Please choose a new password in <NavLink to={s.user.role === 'customer' ? '/portal/account' : '/account'}>Account</NavLink>.</div>}
        <main className="content"><Outlet /></main>
      </div>
    </div>
  )
}

function StaffLayout() {
  const s = session()
  const [pending, setPending] = useState(0)
  useEffect(() => {
    if (s && s.user.role !== 'customer')
      api<any[]>('/api/disputes?status=pending_approval&limit=500').then(r => setPending(r.length)).catch(() => {})
  }, [])  // eslint-disable-line react-hooks/exhaustive-deps
  if (!s) return <Navigate to="/login" replace />
  if (s.user.role === 'customer') return <Navigate to="/portal" replace />
  const role = s.user.role
  return <Frame title="Fraud Investigation" foot="Synthetic data only" nav={<>
    <NavLink to="/" end>Cases</NavLink>
    {role !== 'auditor' && <NavLink to="/new">New dispute</NavLink>}
    <NavLink to="/queue">Approval queue {pending > 0 && <em>{pending}</em>}</NavLink>
    <NavLink to="/waiting">Waiting for customer</NavLink>
    {role !== 'analyst' && <NavLink to="/audit">Audit log</NavLink>}
    <NavLink to="/rules">Rule tester</NavLink>
    <NavLink to="/metrics">Model &amp; evaluation</NavLink>
    {role === 'admin' && <><div className="nav-sep">Admin</div><NavLink to="/users">Users</NavLink><NavLink to="/outbox">Email &amp; SMS outbox</NavLink></>}
    <div className="nav-sep" /><NavLink to="/account">Account</NavLink>
  </>} />
}

function PortalLayout() {
  const s = session()
  if (!s) return <Navigate to="/login" replace />
  if (s.user.role !== 'customer') return <Navigate to="/" replace />
  return <Frame title="Card Disputes" foot="Demo bank · synthetic data" nav={<>
    <NavLink to="/portal" end>My disputes</NavLink>
    <NavLink to="/portal/new">Dispute a payment</NavLink>
    <NavLink to="/portal/account">Account</NavLink>
  </>} />
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/forgot" element={<Forgot />} />
      <Route path="/reset" element={<Reset />} />
      <Route path="/activate" element={<Activate />} />
      <Route element={<StaffLayout />}>
        <Route path="/" element={<Cases />} />
        <Route path="/queue" element={<Cases queue />} />
        <Route path="/waiting" element={<Cases waiting />} />
        <Route path="/new" element={<NewDispute />} />
        <Route path="/cases/:id" element={<CaseView />} />
        <Route path="/audit" element={<Audit />} />
        <Route path="/metrics" element={<Metrics />} />
        <Route path="/rules" element={<RuleTester />} />
        <Route path="/users" element={<Users />} />
        <Route path="/outbox" element={<Outbox />} />
        <Route path="/account" element={<Account />} />
      </Route>
      <Route element={<PortalLayout />}>
        <Route path="/portal" element={<PortalHome />} />
        <Route path="/portal/new" element={<PortalNew />} />
        <Route path="/portal/disputes/:id" element={<PortalDispute />} />
        <Route path="/portal/account" element={<Account />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
