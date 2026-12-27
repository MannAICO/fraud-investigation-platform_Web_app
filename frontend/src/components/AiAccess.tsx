import { useEffect, useState } from 'react'
import { api, fmt, type McpKey } from '../api'
import { Card } from './ui'

// Personal access keys that connect an AI assistant to the platform over MCP.
export default function AiAccess() {
  const [data, setData] = useState<{ endpoint: string; can_suggest: boolean; keys: McpKey[] } | null>(null)
  const [name, setName] = useState('AI assistant')
  const [made, setMade] = useState<{ key: string; endpoint: string } | null>(null)
  const [err, setErr] = useState('')
  const [copied, setCopied] = useState('')
  const load = () => api('/api/mcp/keys').then(setData).catch(e => setErr(e.message))
  useEffect(() => { load() }, [])

  async function create(e: React.FormEvent) {
    e.preventDefault(); setErr('')
    try {
      const r = await api('/api/mcp/keys', { method: 'POST', body: JSON.stringify({ name }) })
      setMade({ key: r.key, endpoint: `${window.location.origin}/mcp` }); load()
    }
    catch (ex: any) { setErr(ex.message) }
  }
  async function revoke(id: number) {
    if (!confirm('Revoke this key? Any AI assistant using it stops working straight away.')) return
    try { await api(`/api/mcp/keys/${id}`, { method: 'DELETE' }); load() } catch (ex: any) { setErr(ex.message) }
  }
  function copy(text: string, what: string) {
    navigator.clipboard?.writeText(text).then(() => { setCopied(what); setTimeout(() => setCopied(''), 1500) })
  }

  const active = data?.keys.filter(k => !k.revoked) ?? []
  const setup = made && JSON.stringify({ mcpServers: { 'fraud-platform': { type: 'http', url: made.endpoint, headers: { Authorization: `Bearer ${made.key}` } } } }, null, 2)
  return (
    <Card title="AI assistant (MCP)" className="narrow">
      <p className="small">Connect an AI assistant through the <b>Model Context Protocol</b>. It can list and open cases,
        search policies and <b>suggest</b> a decision. It can't approve, reject, block a card or refund: you still decide here.
        Customer names, emails, phone and card numbers are masked before anything is sent.</p>
      {data && !data.can_suggest && <p className="muted small">Your role is read-only, so your keys can't suggest decisions.</p>}
      {made ? (
        <div className="sub">
          <div className="banner warn small">Copy this key now. It won't be shown again.</div>
          <div className="keybox"><code className="key">{made.key}</code>
            <button type="button" className="btn ghost" onClick={() => copy(made.key, 'key')}>{copied === 'key' ? 'Copied' : 'Copy'}</button></div>
          <p className="small"><b>Server URL:</b> <code>{made.endpoint}</code></p>
          <p className="small"><b>Setup for your MCP client:</b> add this to its config</p>
          <div className="keybox"><code className="key wrap pre">{setup}</code>
            <button type="button" className="btn ghost" onClick={() => copy(setup!, 'cmd')}>{copied === 'cmd' ? 'Copied' : 'Copy'}</button></div>
          <p className="muted small">Other MCP clients: use Streamable HTTP with the header <code>Authorization: Bearer &lt;key&gt;</code>.</p>
          <button type="button" className="btn primary" onClick={() => setMade(null)}>I've saved it</button>
        </div>
      ) : (
        <form className="form-row" onSubmit={create}>
          <input value={name} maxLength={60} onChange={e => setName(e.target.value)} placeholder="Key name, e.g. assistant on my laptop" />
          <button className="btn primary" disabled={active.length >= 5}>Create key</button>
        </form>
      )}
      {err && <div className="err">{err}</div>}
      {active.length > 0 && (
        <table className="tbl">
          <thead><tr><th>Name</th><th>Key</th><th>Last used</th><th></th></tr></thead>
          <tbody>{active.map(k => (
            <tr key={k.id}><td>{k.name}</td><td className="mono small">{k.prefix}…</td>
              <td className="small">{k.last_used_at ? fmt.date(k.last_used_at) : 'never'}</td>
              <td><button className="link small" onClick={() => revoke(k.id)}>Revoke</button></td></tr>))}
          </tbody>
        </table>)}
    </Card>
  )
}
