import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { Card, Empty } from '../components/ui'

interface Row { id: number; at: string; actor: string; action: string; entity: string; entity_id: string; details: any; hash: string; prev_hash: string }

export default function Audit() {
  const [rows, setRows] = useState<Row[] | null>(null)
  const [check, setCheck] = useState<{ valid: boolean; checked: number; broken_at: number | null } | null>(null)
  const [err, setErr] = useState('')

  useEffect(() => { api<Row[]>('/api/audit?limit=300').then(setRows).catch(e => setErr(e.message)) }, [])

  return (
    <>
      <div className="page-h"><div><h1>Audit log</h1>
        <p className="muted">Append-only (the database rejects edits and deletes) and hash-chained: each entry includes the hash of the one before it.</p></div>
        <button className="btn primary" onClick={() => api('/api/audit/verify').then(setCheck).catch(e => setErr(e.message))}>Verify chain</button>
      </div>
      {check && <div className={`banner ${check.valid ? 'ok' : 'bad'}`}>
        {check.valid ? `Chain intact: all ${check.checked} entries verified.` : `Chain broken at entry ${check.broken_at}.`}</div>}
      {err && <div className="err">{err}</div>}
      <Card title="Recent entries">
        {!rows ? <Empty>Loading…</Empty> : (
          <table className="tbl">
            <thead><tr><th>#</th><th>Time (UTC)</th><th>Actor</th><th>Action</th><th>Entity</th><th>Details</th><th>Hash</th></tr></thead>
            <tbody>{rows.map(r => (
              <tr key={r.id}>
                <td>{r.id}</td><td className="small">{r.at.slice(0, 19)}</td><td>{r.actor}</td><td><code>{r.action}</code></td>
                <td>{r.entity === 'investigation' ? <Link to={`/cases/${r.entity_id}`}>{r.entity_id}</Link> : r.entity_id}</td>
                <td className="small muted details">{Object.entries(r.details || {}).filter(([, v]) => v != null && v !== '').map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ')}</td>
                <td className="mono small" title={`prev ${r.prev_hash}`}>{r.hash.slice(0, 10)}…</td>
              </tr>))}</tbody>
          </table>)}
      </Card>
    </>
  )
}
