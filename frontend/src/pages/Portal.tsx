import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api, download, fmt, type Attachment, type MissingItem } from '../api'
import AnswerForm from '../components/AnswerForm'
import { Card, Empty } from '../components/ui'

interface Summary {
  dispute_id: string; transaction_id: string; status: string; status_text: string; created_at: string; reply_by: string
  outcome: string | null; outcome_text: string | null; needs_answer: number; run_number: number
}
interface Detail extends Summary {
  transaction: { id: string; date: string; amount: number; currency: string; merchant: string } | null
  complaint: string; items: MissingItem[]; attachments: Attachment[]; messages: { subject: string; body: string; at: string }[]
}
interface PTxn { id: string; date: string; amount: number; currency: string; merchant: string; category: string; channel: string; country: string; disputed: boolean; can_dispute: boolean }

/** Progress steps. "Your reply" is ticked once the customer has answered (a re-run exists), shown as current
 *  while we wait for them, and marked "not needed" if the case was decided without asking. */
function steps(d: Summary): [string, string][] {
  const replied = d.run_number > 1
  const closed = d.status === 'closed'
  const waiting = d.status === 'awaiting_customer'
  return [
    ['Received', 'done'],
    ['Under review', closed || waiting || replied ? 'done' : 'now'],
    [replied || waiting || !closed ? 'Your reply' : 'Your reply (not needed)', replied ? 'done' : waiting ? 'now' : closed ? 'skip' : ''],
    ['Decided', closed ? 'done' : ''],
  ]
}

function StatusPill({ s }: { s: Summary }) {
  const cls = s.status === 'awaiting_customer' ? 's-pending_approval' : s.status === 'closed' ? 's-approved' : 's-running'
  return <span className={`status ${cls}`}>{s.status === 'awaiting_customer' ? 'Action needed' : s.status_text}</span>
}

export function PortalHome() {
  const [me, setMe] = useState<any>(null)
  const [ds, setDs] = useState<Summary[] | null>(null)
  const [txns, setTxns] = useState<PTxn[]>([])
  useEffect(() => {
    api('/api/portal/me').then(setMe)
    api<Summary[]>('/api/portal/disputes').then(setDs)
    api<PTxn[]>('/api/portal/transactions?limit=8').then(setTxns)
  }, [])
  const action = ds?.filter(d => d.status === 'awaiting_customer' || d.needs_answer > 0) ?? []
  return (
    <>
      <div className="page-h">
        <div><h1>Hello{me ? `, ${me.name.split(' ')[0]}` : ''}</h1>
          <p className="muted">{me?.cards.map((c: any) => `Card ending ${c.last4} (${c.status})`).join(' · ')}</p></div>
        <Link className="btn primary" to="/portal/new">Dispute a payment</Link>
      </div>
      {action.map(d => (
        <Link key={d.dispute_id} to={`/portal/disputes/${d.dispute_id}`} className="banner warn block">
          We need a little more information for dispute {d.dispute_id}. Tap to reply →
        </Link>))}
      <Card title="My disputes">
        {!ds ? <Empty>Loading…</Empty> : ds.length === 0 ? <Empty>No disputes yet.</Empty> : (
          <div className="plist">{ds.map(d => (
            <Link key={d.dispute_id} to={`/portal/disputes/${d.dispute_id}`} className="pitem">
              <div><b>{d.dispute_id}</b><span className="muted small"> · opened {fmt.day(d.created_at)}</span></div>
              <div className="pitem-r">{d.outcome_text ? <span className="small"><b>{d.outcome_text}</b></span> : <StatusPill s={d} />}</div>
            </Link>))}</div>)}
      </Card>
      <Card title="Recent payments" right={<Link to="/portal/new" className="small">See all</Link>}>
        <div className="plist">{txns.map(t => (
          <div key={t.id} className="pitem static">
            <div><b>{t.merchant}</b><div className="muted small">{t.date} · {t.channel}{t.country ? ` · ${t.country}` : ''}</div></div>
            <div className="pitem-r"><b>{fmt.money(t.amount)} {t.currency}</b>
              {t.disputed ? <span className="small muted">disputed</span> : t.can_dispute && <Link className="small" to={`/portal/new?txn=${t.id}`}>Dispute</Link>}</div>
          </div>))}</div>
      </Card>
    </>
  )
}

const TEMPLATES = [
  { label: "I don't recognise it", text: "I don't recognise this payment and I didn't make it." },
  { label: 'Charged twice', text: 'I was charged twice for the same purchase.' },
  { label: 'Cancelled subscription', text: 'I cancelled this subscription but I was still charged.' },
  { label: 'Never arrived', text: 'I paid for this order but it never arrived.' },
  { label: 'Wrong amount', text: 'I was charged more than the agreed price.' },
]

export function PortalNew() {
  const nav = useNavigate()
  const [params] = useSearchParams()
  const [txns, setTxns] = useState<PTxn[] | null>(null)
  const [sel, setSel] = useState<string>(params.get('txn') ?? '')
  const [q, setQ] = useState('')
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  useEffect(() => { api<PTxn[]>('/api/portal/transactions?limit=200').then(setTxns) }, [])
  const list = (txns ?? []).filter(t => !q || t.merchant.toLowerCase().includes(q.toLowerCase()) || String(t.amount).includes(q))
  const chosen = txns?.find(t => t.id === sel)

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr('')
    try {
      const r = await api('/api/portal/disputes', { method: 'POST', body: JSON.stringify({ transaction_id: sel, complaint: text }) })
      nav(`/portal/disputes/${r.dispute_id}`)
    } catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }

  return (
    <>
      <div className="page-h"><div><div className="crumbs"><Link to="/portal">My disputes</Link> / new</div><h1>Dispute a payment</h1>
        <p className="muted">Disputes can be raised up to 120 days after the payment.</p></div></div>
      <form onSubmit={submit} className="grid2">
        <Card title="1. Choose the payment">
          <input placeholder="Search merchant or amount" value={q} onChange={e => setQ(e.target.value)} />
          <div className="list tall">
            {!txns ? <Empty>Loading…</Empty> : list.map(t => (
              <button type="button" key={t.id} disabled={t.disputed || !t.can_dispute}
                className={`row ${sel === t.id ? 'sel' : ''}`} onClick={() => setSel(t.id)}>
                <span><b>{t.merchant}</b> · {fmt.money(t.amount)} {t.currency}</span>
                <span className="small muted">{t.date} · {t.channel}{t.disputed ? ' · already disputed' : !t.can_dispute ? ' · too old to dispute' : ''}</span>
              </button>))}
          </div>
        </Card>
        <Card title="2. Tell us what happened">
          {chosen ? <p className="small">Payment: <b>{chosen.merchant}</b>, {fmt.money(chosen.amount)} {chosen.currency} on {chosen.date}</p>
            : <p className="muted small">Pick a payment on the left.</p>}
          <div className="chips">{TEMPLATES.map(t => <button type="button" key={t.label} className="chip" onClick={() => setText(t.text)}>{t.label}</button>)}</div>
          <textarea rows={5} required minLength={10} maxLength={3000} placeholder="Describe the problem in your own words"
            value={text} onChange={e => setText(e.target.value)} />
          <p className="muted small">Please don't include your full card number or PIN. If you do, we hide them automatically.</p>
          {err && <div className="err">{err}</div>}
          <button className="btn primary big" disabled={busy || !sel || text.length < 10}>{busy ? 'Sending…' : 'Submit dispute'}</button>
        </Card>
      </form>
    </>
  )
}

export function PortalDispute() {
  const { id } = useParams()
  const [d, setD] = useState<Detail | null>(null)
  const [err, setErr] = useState('')
  const [flash, setFlash] = useState('')
  const load = () => api<Detail>(`/api/portal/disputes/${id}`).then(setD).catch(e => setErr(e.message))
  useEffect(() => { load() }, [id])  // eslint-disable-line react-hooks/exhaustive-deps
  if (err) return <div className="err">{err}</div>
  if (!d) return <Empty>Loading…</Empty>
  const open = d.items.filter(i => i.status !== 'received')

  return (
    <>
      <div className="page-h"><div>
        <div className="crumbs"><Link to="/portal">My disputes</Link> / {d.dispute_id}</div>
        <h1>Dispute {d.dispute_id} <StatusPill s={d} /></h1>
        <p className="muted small">Opened {fmt.day(d.created_at)}{d.status !== 'closed' && ` · we aim to reply by ${fmt.day(d.reply_by)}`}</p>
      </div></div>
      {flash && <div className="banner ok">{flash}</div>}
      <ol className="steps">
        {steps(d).map(([label, state]) => <li key={label} className={state}>{label}</li>)}
      </ol>
      {d.outcome_text && <Card title="Decision"><p className="big-t">{d.outcome_text}</p>
        {d.messages[0] && <p className="muted">{d.messages[0].body}</p>}</Card>}
      <div className="grid2">
        <div className="stack">
          {open.length > 0 && (
            <Card title="We need from you">
              <AnswerForm endpoint={`/api/portal/disputes/${d.dispute_id}/answers`} items={d.items} txnSource="/api/portal/transactions?limit=200"
                onDone={r => { setFlash(r.rerun_investigation_id ? 'Thank you. An investigator will review your dispute again.' : 'Saved. Please answer the remaining questions.'); load() }} />
            </Card>)}
          <Card title="Payment">
            {d.transaction ? <div className="txn">
              <div><span>Merchant</span><b>{d.transaction.merchant}</b></div>
              <div><span>Amount</span><b>{fmt.money(d.transaction.amount)} {d.transaction.currency}</b></div>
              <div><span>Date</span><b>{d.transaction.date}</b></div>
              <div><span>Reference</span><b className="mono small">{d.transaction.id}</b></div>
            </div> : <p className="muted">We couldn't find this payment on your account.</p>}
            <h3>What you told us</h3><p className="quote">{d.complaint}</p>
          </Card>
        </div>
        <div className="stack">
          <Card title="Your files">
            {d.attachments.length === 0 ? <p className="muted small">No files yet.</p> : d.attachments.map(a => (
              <div key={a.id} className="file-row"><button className="link" onClick={() => download(a)}>{a.filename}</button>
                <span className="small muted">{fmt.size(a.size)} · {fmt.day(a.created_at)}</span></div>))}
          </Card>
          <Card title="Messages">
            {d.messages.length === 0 ? <p className="muted small">No messages yet.</p> : d.messages.map((m, i) => (
              <div key={i} className="msg"><b>{m.subject}</b><span className="small muted">{fmt.date(m.at)}</span><p>{m.body}</p></div>))}
          </Card>
        </div>
      </div>
    </>
  )
}
