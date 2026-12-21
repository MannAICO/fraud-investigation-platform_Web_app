import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, fmt, type CaseRow } from '../api'
import { Card, Empty, Outcome, Status } from '../components/ui'

export default function Cases({ queue = false, waiting = false }: { queue?: boolean; waiting?: boolean }) {
  const [rows, setRows] = useState<CaseRow[] | null>(null)
  const initial = queue ? 'pending_approval' : waiting ? 'awaiting_customer' : ''
  const [filter, setFilter] = useState(initial)
  const [err, setErr] = useState('')

  useEffect(() => { setFilter(initial) }, [initial])
  useEffect(() => {
    setRows(null)
    api<CaseRow[]>(`/api/disputes?limit=300${filter ? `&status=${filter}` : ''}`).then(setRows).catch(e => setErr(e.message))
  }, [filter])

  const list = rows && (queue ? [...rows].sort((a, b) => (a.priority === 'high' ? -1 : 1) - (b.priority === 'high' ? -1 : 1) || a.sla_due_at.localeCompare(b.sla_due_at)) : rows)
  const count = (s: string) => rows?.filter(r => r.status === s).length ?? 0
  const isList = !queue && !waiting

  return (
    <>
      <div className="page-h">
        <div>
          <h1>{queue ? 'Approval queue' : waiting ? 'Waiting for customer' : 'Cases'}</h1>
          <p className="muted">{queue ? 'Every recommendation waits here until an analyst approves or rejects it (policy DP-5).'
            : waiting ? 'Cases where we asked the customer for more information. They re-run automatically when the customer replies.'
            : 'All disputes, showing the latest investigation run of each.'}</p>
        </div>
        <Link to="/new" className="btn primary">New dispute</Link>
      </div>
      {isList && rows && (
        <div className="stats">
          <div><b>{rows.length}</b><span>shown</span></div>
          <div><b>{count('pending_approval')}</b><span>awaiting approval</span></div>
          <div><b>{count('approved')}</b><span>approved</span></div>
          <div><b>{rows.filter(r => r.dispute_status === 'awaiting_customer').length}</b><span>waiting for customer</span></div>
        </div>
      )}
      <Card right={isList && (
        <select value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="">All statuses</option><option value="pending_approval">Awaiting approval</option>
          <option value="approved">Approved</option><option value="rejected">Rejected</option><option value="awaiting_customer">Waiting for customer</option>
        </select>)} title={queue ? 'Waiting for a decision' : waiting ? 'Waiting for the customer' : 'Disputes'}>
        {err && <div className="err">{err}</div>}
        {!list ? <Empty>Loading…</Empty> : list.length === 0 ? <Empty>No cases yet. Raise one from <Link to="/new">New dispute</Link>.</Empty> : (
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>Case</th><th>Customer</th><th>Reason</th><th>Fraud score</th><th>Recommendation</th><th>Status</th><th>Priority</th><th>Decide by</th></tr></thead>
            <tbody>
              {list.map(r => (
                <tr key={r.investigation_id}>
                  <td><Link to={`/cases/${r.investigation_id}`}>{r.investigation_id}</Link>
                    {r.run_number > 1 && <span className="tag">run {r.run_number}</span>}{r.channel === 'portal' && <span className="tag">portal</span>}
                    <div className="muted small">{r.transaction_id}</div></td>
                  <td>{r.customer_id}</td>
                  <td>{fmt.label(r.reason)}</td>
                  <td className="num">{r.fraud_score == null ? '—' : r.fraud_score.toFixed(3)}</td>
                  <td><Outcome value={r.final_outcome ?? r.recommendation} /></td>
                  <td><Status value={r.dispute_status === 'awaiting_customer' ? 'awaiting_customer' : r.status} /></td>
                  <td>{r.priority === 'high' ? <span className="prio">high</span> : 'normal'}</td>
                  <td className="small">{r.sla_due_at.slice(0, 10)}</td>
                </tr>))}
            </tbody>
          </table></div>)}
      </Card>
    </>
  )
}
