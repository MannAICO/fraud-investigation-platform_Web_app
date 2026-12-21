import { useEffect, useState } from 'react'
import { api, session } from '../api'
import { Card, Empty } from '../components/ui'

interface U { id: string; name: string; email: string; role: string; active: boolean; customer_id: string | null; locked: boolean; mfa_enabled: boolean }

export default function Users() {
  const me = session()!.user
  const [rows, setRows] = useState<U[] | null>(null)
  const [q, setQ] = useState('')
  const [role, setRole] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [form, setForm] = useState({ name: '', email: '', role: 'analyst', customer_id: '' })
  const [busy, setBusy] = useState(false)

  const load = () => api<U[]>(`/api/users?q=${encodeURIComponent(q)}${role ? `&role=${role}` : ''}`).then(setRows).catch(e => setMsg({ ok: false, text: e.message }))
  useEffect(() => { load() }, [role])  // eslint-disable-line react-hooks/exhaustive-deps

  async function act(fn: () => Promise<any>, ok: string) {
    setBusy(true); setMsg(null)
    try { await fn(); setMsg({ ok: true, text: ok }); await load() } catch (e: any) { setMsg({ ok: false, text: e.message }) }
    setBusy(false)
  }

  function create(e: React.FormEvent) {
    e.preventDefault()
    act(() => api('/api/users', { method: 'POST', body: JSON.stringify({ ...form, customer_id: form.role === 'customer' ? form.customer_id : null }) })
      .then(() => setForm({ name: '', email: '', role: 'analyst', customer_id: '' })),
    `Account created. An activation email was sent to ${form.email}.`)
  }

  return (
    <>
      <div className="page-h"><div><h1>Users</h1><p className="muted">Staff and customer logins. New users receive an email to choose their own password.</p></div></div>
      {msg && <div className={msg.ok ? 'banner ok' : 'err'}>{msg.text}</div>}
      <div className="grid-r">
        <Card title="Accounts" right={<div className="inline">
          <input placeholder="Search" value={q} onChange={e => setQ(e.target.value)} onKeyDown={e => e.key === 'Enter' && load()} />
          <select value={role} onChange={e => setRole(e.target.value)}><option value="">All roles</option>
            {['analyst', 'auditor', 'admin', 'customer'].map(r => <option key={r}>{r}</option>)}</select></div>}>
          {!rows ? <Empty>Loading…</Empty> : <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>Name</th><th>Role</th><th>Status</th><th>2FA</th><th>Actions</th></tr></thead>
            <tbody>{rows.map(u => (
              <tr key={u.id}>
                <td><b>{u.name}</b><div className="muted small">{u.email}{u.customer_id ? ` · ${u.customer_id}` : ''}</div></td>
                <td>{u.role === 'customer' || u.id === me.id ? u.role : (
                  <select value={u.role} disabled={busy} onChange={e => act(() => api(`/api/users/${u.id}`, { method: 'PATCH', body: JSON.stringify({ role: e.target.value }) }), `${u.name} is now ${e.target.value}.`)}>
                    {['analyst', 'auditor', 'admin'].map(r => <option key={r}>{r}</option>)}</select>)}</td>
                <td>{!u.active ? <span className="status s-rejected">disabled</span> : u.locked ? <span className="status s-pending_approval">locked</span> : <span className="status s-approved">active</span>}</td>
                <td>{u.mfa_enabled ? <span className="okt small">on</span> : <span className="muted small">off</span>}</td>
                <td className="btns tight">
                  <button className="btn ghost sm" disabled={busy} onClick={() => act(() => api(`/api/users/${u.id}/reset`, { method: 'POST' }), `Reset link sent to ${u.email}.`)}>Send reset</button>
                  {u.mfa_enabled && u.id !== me.id && <button className="btn ghost sm" disabled={busy}
                    onClick={() => act(() => api(`/api/users/${u.id}/mfa-reset`, { method: 'POST' }), `Two-factor reset for ${u.name}. They set it up again at their next sign-in.`)}>Reset 2FA</button>}
                  {u.id !== me.id && <button className="btn ghost sm" disabled={busy}
                    onClick={() => act(() => api(`/api/users/${u.id}`, { method: 'PATCH', body: JSON.stringify({ active: !u.active }) }), `${u.name} ${u.active ? 'disabled' : 'enabled'}.`)}>
                    {u.active ? 'Disable' : 'Enable'}</button>}
                </td>
              </tr>))}</tbody></table></div>}
        </Card>
        <Card title="Add user">
          <form onSubmit={create} className="form-col">
            <label>Name<input required minLength={2} value={form.name} onChange={e => setForm({ ...form, name: e.target.value })} /></label>
            <label>Email<input type="email" required value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} /></label>
            <label>Role<select value={form.role} onChange={e => setForm({ ...form, role: e.target.value })}>
              <option value="analyst">Analyst: investigates and approves</option><option value="auditor">Auditor: read-only and audit log</option>
              <option value="admin">Admin: everything</option><option value="customer">Customer: disputes portal</option></select></label>
            {form.role === 'customer' && <label>Customer number<input required placeholder="CUST-0002" value={form.customer_id} onChange={e => setForm({ ...form, customer_id: e.target.value.toUpperCase() })} /></label>}
            <button className="btn primary" disabled={busy}>Create and email invite</button>
            <p className="muted small">Passwords are never shown or emailed. Accounts lock for 15 minutes after 5 wrong passwords.</p>
          </form>
        </Card>
      </div>
      <p className="muted small">Every change here is written to the audit log.</p>
    </>
  )
}
