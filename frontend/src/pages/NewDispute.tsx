import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmt, type Customer, type Txn } from '../api'
import { Card, Empty } from '../components/ui'

interface Example { label: string; customer_id: string; transaction_id: string; complaint: string }

const PHRASES = [
  ["Don't recognise", "I don't recognise this payment and I still have my card."],
  ['Charged twice', 'I was charged twice for the same purchase.'],
  ['Cancelled', 'I cancelled this subscription on 2 November and have the confirmation email, but I was still charged.'],
  ['Never arrived', 'My order never arrived. I emailed the seller twice and got no reply.'],
  ['Overcharged', 'I was overcharged. The agreed price was 20.00.'],
]

export default function NewDispute() {
  const nav = useNavigate()
  const [q, setQ] = useState('')
  const [customers, setCustomers] = useState<Customer[]>([])
  const [customer, setCustomer] = useState('')
  const [txns, setTxns] = useState<Txn[] | null>(null)
  const [txn, setTxn] = useState('')
  const [complaint, setComplaint] = useState('')
  const [examples, setExamples] = useState<Example[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => { api<Example[]>('/api/examples').then(setExamples).catch(() => {}) }, [])
  useEffect(() => {
    const t = setTimeout(() => api<Customer[]>(`/api/customers?limit=50&q=${encodeURIComponent(q)}`).then(setCustomers), 200)
    return () => clearTimeout(t)
  }, [q])
  useEffect(() => {
    if (!customer) { setTxns(null); return }
    setTxns(null)
    api<Txn[]>(`/api/customers/${customer}/transactions?limit=300`).then(setTxns)
  }, [customer])

  async function useExample(e: Example) {
    setQ(e.customer_id); setCustomer(e.customer_id); setTxn(e.transaction_id); setComplaint(e.complaint)
  }

  async function submit() {
    setBusy(true); setErr('')
    try {
      const r = await api('/api/disputes', { method: 'POST', body: JSON.stringify({ customer_id: customer, transaction_id: txn, complaint }) })
      nav(`/cases/${r.investigation_id}`)
    } catch (e: any) { setErr(e.message); setBusy(false) }
  }

  useEffect(() => {
    if (txn && txns) document.getElementById(`t-${txn}`)?.scrollIntoView({ block: 'nearest' })
  }, [txn, txns])

  return (
    <>
      <div className="page-h"><div><h1>New dispute</h1>
        <p className="muted">Personal data in the complaint is masked before anything is stored or sent to a model.</p></div></div>
      {examples.length > 0 && (
        <div className="chips"><span className="muted small">Try a real scenario:</span>
          {examples.map(e => <button key={e.label} className="chip" onClick={() => useExample(e)}>{e.label}</button>)}
        </div>)}
      <div className="grid2">
        <Card title="1 · Customer">
          <input placeholder="Search by name or customer id" value={q} onChange={e => setQ(e.target.value)} />
          <div className="list">
            {customers.map(c => (
              <button key={c.id} className={`row ${customer === c.id ? 'sel' : ''}`} onClick={() => { setCustomer(c.id); setTxn('') }}>
                <b>{c.name}</b><span className="muted small">{c.id} · {c.home_country} · card •••• {c.card_last4}{c.card_status === 'blocked' ? ' · blocked' : ''}</span>
              </button>))}
          </div>
        </Card>
        <Card title="2 · Transaction">
          {!customer ? <Empty>Pick a customer first.</Empty> : !txns ? <Empty>Loading…</Empty> : (
            <div className="scroll">
              <table className="tbl pick">
                <thead><tr><th>Date</th><th>Merchant</th><th className="num">Amount</th><th>Channel</th><th>Country</th></tr></thead>
                <tbody>
                  {txns.map(t => (
                    <tr key={t.id} id={`t-${t.id}`} className={txn === t.id ? 'sel' : ''} onClick={() => setTxn(t.id)}>
                      <td className="small">{t.ts.slice(0, 16)}</td><td>{t.merchant}{t.is_recurring && <span className="tag">recurring</span>}</td>
                      <td className="num">{fmt.money(t.amount)}</td><td>{t.channel}</td><td>{t.country}</td>
                    </tr>))}
                </tbody>
              </table>
            </div>)}
        </Card>
      </div>
      <Card title="3 · Customer's complaint">
        <textarea rows={4} value={complaint} onChange={e => setComplaint(e.target.value)}
          placeholder="Describe the problem the way the customer would. Card numbers, emails and phone numbers will be masked." />
        <div className="chips">{PHRASES.map(([l, t]) => <button key={l} className="chip" onClick={() => setComplaint(t)}>{l}</button>)}</div>
        {err && <div className="err">{err}</div>}
        <button className="btn primary big" disabled={busy || !customer || !txn || complaint.trim().length < 10} onClick={submit}>
          {busy ? 'Investigating…' : 'Run investigation'}
        </button>
      </Card>
    </>
  )
}
