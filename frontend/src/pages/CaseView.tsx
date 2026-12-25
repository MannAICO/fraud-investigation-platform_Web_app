import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, download, fmt, OUTCOMES, session, type Evidence, type Investigation } from '../api'
import AnswerForm from '../components/AnswerForm'
import { Card, Empty, Outcome, Score, Status } from '../components/ui'

interface Policy { section_id: string; title: string; text: string }

export default function CaseView() {
  const { id } = useParams()
  const [d, setD] = useState<Investigation | null>(null)
  const [policies, setPolicies] = useState<Record<string, Policy>>({})
  const [err, setErr] = useState('')
  const [hl, setHl] = useState<string | null>(null)

  useEffect(() => {
    api<Investigation>(`/api/investigations/${id}`).then(setD).catch(e => setErr(e.message))
    api<Policy[]>('/api/policies').then(ps => setPolicies(Object.fromEntries(ps.map(p => [p.section_id, p]))))
  }, [id])

  const ev = useMemo(() => Object.fromEntries((d?.evidence ?? []).map(e => [e.type, e])), [d])
  if (err) return <div className="err">{err}</div>
  if (!d) return <Empty>Loading investigation…</Empty>

  const ml = ev.ml_score?.content
  const pat = ev.pattern_findings?.content
  const txn = ev.transaction?.content
  const g = d.report?.grounding
  const sections = d.report ? [...new Set(d.report.claims.map(c => c.section))] : []
  const citedPolicies = d.report ? [...new Set(d.report.claims.flatMap(c => c.policy_ids))] : []

  function jump(label: string) {
    setHl(label)
    document.getElementById(`ev-${label}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  return (
    <>
      <div className="page-h">
        <div>
          <div className="crumbs"><Link to="/">Cases</Link> / {d.investigation_id}</div>
          <h1>{d.investigation_id} <Status value={d.status} /> {d.priority === 'high' && <span className="prio">high priority</span>}</h1>
          <p className="muted small">Dispute {d.dispute_id} · Customer {d.customer_id} · Transaction {d.transaction_id} ·
            decide by {d.sla_due_at.slice(0, 10)} · understanding: {d.llm_mode}</p>
        </div>
        {d.report && <a className="btn ghost" href={`data:text/markdown;charset=utf-8,${encodeURIComponent(d.report.content_md)}`}
          download={`${d.investigation_id}-report.md`}>Download report (.md)</a>}
      </div>

      {!d.is_latest && <div className="banner bad">This is an older run (superseded). <Link to={`/cases/${d.runs[d.runs.length - 1].investigation_id}`}>Open the latest run →</Link></div>}
      {d.dispute_status === 'awaiting_customer' && <div className="banner warn">Waiting for the customer to send the requested information. The case re-runs automatically when they reply.</div>}
      {d.run_number > 1 && <div className="banner info">Run {d.run_number}: re-run after the customer sent follow-up information ({Object.keys(d.supplied).map(fmt.label).join(', ')}).</div>}

      <div className="grid2">
        <Card title="AI recommendation" className="rec">
          <div className="rec-h"><Outcome value={d.recommendation} /><span className="chip-s">policy {d.policy_section}</span></div>
          <p>{d.explanation}</p>
          <p className="muted small">Reason understood: <b>{fmt.label(d.reason)}</b> ({fmt.pct(d.reason_confidence, 0)} confidence).
            Nothing happens until an analyst approves (DP-5.1).</p>
        </Card>
        <Decision d={d} onDone={setD} />
      </div>

      <div className="grid2">
        <Card title="Fraud model" right={ml?.model_version && <span className="muted small">{ml.model_version}</span>}>
          {!ml?.available ? <Empty>No transaction to score.</Empty> : (
            <>
              <div className="kv"><span>Fraud probability</span><Score p={ml.probability} threshold={ml.threshold} /></div>
              <div className="kv"><span>Threshold</span><b>{ml.threshold.toFixed(3)}</b></div>
              <div className="kv"><span>Verdict</span><b className={ml.flagged ? 'hot-t' : ''}>{ml.flagged ? 'Likely fraud' : 'Below threshold'}</b></div>
              <h3>Why this score</h3>
              {ml.top_factors.length === 0 ? <p className="muted small">No single factor stood out.</p> :
                ml.top_factors.map((f: any) => (
                  <div key={f.feature} className="factor"><span>{f.label}</span>
                    <div className="fbar"><i style={{ width: `${Math.min(100, f.impact * 100)}%` }} /></div>
                    <span className="small muted">−{f.impact.toFixed(2)}</span></div>))}
              <p className="muted small">Bar = how much the score drops if this factor were typical for the customer.</p>
            </>)}
        </Card>
        <Card title="Transaction & patterns">
          {txn ? (
            <div className="txn">
              <div><span>Amount</span><b>{fmt.money(txn.amount)} {txn.currency}</b></div>
              <div><span>Merchant</span><b>{txn.merchant}</b></div>
              <div><span>When</span><b>{txn.ts.slice(0, 16)} ({txn.age_days} days ago)</b></div>
              <div><span>Channel</span><b>{txn.channel} · {txn.country}{txn.ip_country ? ` · device in ${txn.ip_country}` : ''}</b></div>
              <div><span>Card</span><b>•••• {txn.card_last4} ({d.card_status_now ?? txn.card_status})</b>
                {d.card_status_now && d.card_status_now !== txn.card_status &&
                  <span className="small muted">was {txn.card_status} during the investigation</span>}</div>
            </div>) : <Empty>Transaction not found on this customer's account.</Empty>}
          {pat && (
            <>
              <h3>Fraud patterns (24 h either side)</h3>
              {pat.findings.length === 0 ? <p className="muted small">None found.</p> :
                <ul className="find">{pat.findings.map((f: any, i: number) => <li key={i}><b>{fmt.label(f.pattern)}</b>: {f.detail}</li>)}</ul>}
              {pat.linked_transactions.length > 0 && (
                <>
                  <p className="small">{pat.linked_count} linked transactions · episode total <b>{fmt.money(pat.episode_total)}</b></p>
                  <div className="scroll short"><table className="tbl">
                    <tbody>{pat.linked_transactions.map((t: any) => (
                      <tr key={t.id}><td className="small">{t.ts.slice(5, 16)}</td><td>{t.merchant}</td><td className="num">{fmt.money(t.amount)}</td><td>{t.country}</td></tr>))}
                    </tbody></table></div>
                </>)}
              {pat.duplicate_match && <p className="small">Possible duplicate: <b>{pat.duplicate_match.id}</b> on {pat.duplicate_match.ts.slice(0, 16)} for {fmt.money(pat.duplicate_match.amount)}</p>}
            </>)}
        </Card>
      </div>

      <div className="grid-r">
        <Card title="Investigation report" right={g && (
          <span className={`ground ${g.hallucination_rate === 0 ? 'ok' : 'bad'}`}>
            {g.supported_claims}/{g.total_claims} claims supported · hallucination {fmt.pct(g.hallucination_rate, 0)} · {d.report!.model}
          </span>)}>
          {!d.report ? <Empty>No report.</Empty> : sections.map(sec => (
            <div key={sec} className="rep-sec">
              <h3>{sec}</h3>
              <ul>{d.report!.claims.filter(c => c.section === sec).map((c, i) => (
                <li key={i}>{c.text}{' '}
                  {c.evidence_ids.map(e => <button key={e} className="cite" onClick={() => jump(e)}>{e}</button>)}
                  {c.policy_ids.map(p => <span key={p} className="cite pol" title={policies[p]?.title}>{p}</span>)}
                </li>))}</ul>
            </div>))}
          {g?.issues?.length > 0 && <div className="err small">Unsupported: {g.issues.map((i: any) => `claim ${i.claim} (${i.problems.join('; ')})`).join(' · ')}</div>}
        </Card>
        <div className="stack">
          <FollowUp d={d} onChange={setD} />
          {d.attachments.length > 0 && (
            <Card title="Customer files" right={<span className="muted small">check before approving (ATT-1.3)</span>}>
              {d.attachments.map(a => (
                <div key={a.id} className="file-row">
                  <button className="link" onClick={() => download(a)}>{a.filename}</button>
                  <span className="small muted">{fmt.size(a.size)} · {fmt.label(a.missing_item)} · {a.uploaded_by}</span>
                  <span className={`tiny ${a.scan_status === 'clean' ? 'okt' : 'muted'}`}>{a.scan_status === 'clean' ? `virus scan: clean (${a.scan_engine})` : `not virus-scanned (${a.scan_engine})`}</span>
                  <span className="mono tiny muted">sha256 {a.sha256.slice(0, 16)}…</span>
                </div>))}
            </Card>)}
          {d.runs.length > 1 && (
            <Card title="Investigation runs">
              {d.runs.map(r => (
                <div key={r.investigation_id} className="kv">
                  <span>{r.investigation_id === d.investigation_id ? <b>Run {r.run_number} (this one)</b> : <Link to={`/cases/${r.investigation_id}`}>Run {r.run_number}</Link>}</span>
                  <span><Outcome value={r.final_outcome ?? r.recommendation} /> <Status value={r.status} /></span>
                </div>))}
            </Card>)}
          <Card title="Complaint (stored masked)"><p className="quote">{d.complaint_masked}</p></Card>
          <Card title="Policies cited">
            {citedPolicies.map(p => policies[p] && (
              <details key={p} className="pol-d"><summary><b>{p}</b> {policies[p].title}</summary><pre>{policies[p].text}</pre></details>))}
          </Card>
        </div>
      </div>

      <div className="grid-r">
        <Card title="Evidence" right={<span className="muted small">SHA-256 checked on every load</span>}>
          {d.evidence.map(e => <EvidenceRow key={e.id} e={e} hl={hl === e.label} />)}
        </Card>
        <Card title="Agent steps">
          <ol className="trace">{d.trace.map((s, i) => (
            <li key={i}><b>{s.step}</b> <span className="muted small">{s.ms} ms</span><div className="small muted">{s.detail}</div></li>))}</ol>
        </Card>
      </div>
    </>
  )
}

function FollowUp({ d, onChange }: { d: Investigation; onChange: (d: Investigation) => void }) {
  const nav = useNavigate()
  const role = session()?.user.role
  const [record, setRecord] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const canAct = role !== 'auditor' && d.is_latest && d.dispute_status !== 'closed'
  const received = d.missing_info.filter(m => m.status === 'received')

  async function rerun() {
    setBusy(true); setErr('')
    try { const r = await api<Investigation>(`/api/disputes/${d.dispute_id}/rerun`, { method: 'POST' }); nav(`/cases/${r.investigation_id}`) }
    catch (e: any) { setErr(e.message) }
    setBusy(false)
  }

  return (
    <Card title="Missing information" right={canAct && d.missing_info.some(m => m.status !== 'received') &&
      <button className="link small" onClick={() => setRecord(!record)}>{record ? 'Cancel' : 'Record customer answer'}</button>}>
      {d.missing_info.length === 0 ? <p className="muted small">Nothing further needed from the customer.</p> : (
        <ul className="check">{d.missing_info.map(m => (
          <li key={m.item} className={m.status === 'received' ? 'got' : ''}>
            <b>{fmt.label(m.item)} {m.status === 'received' && <span className="okt small">received</span>}</b>
            <span className="small muted">{m.reason}{m.policy ? ` (${m.policy})` : ''}</span>
            {m.response && <span className="small">Answer: <b>{String(m.form?.options?.find(o => o[0] === m.response!.value)?.[1] ?? m.response.value)}</b>
              {m.response.note && <> · “{m.response.note}”</>}{m.response.attachment_ids.length > 0 && <> · {m.response.attachment_ids.length} file(s)</>}</span>}
          </li>))}</ul>)}
      {record && <div className="sub">
        <p className="small muted">Use this when the customer answered by phone, email or in branch. It is recorded under your name.</p>
        <AnswerForm endpoint={`/api/disputes/${d.dispute_id}/answers`} items={d.missing_info} submitLabel="Save answer"
          txnSource={`/api/customers/${d.customer_id}/transactions?limit=200`}
          onDone={r => { setRecord(false); if (r.rerun_investigation_id) nav(`/cases/${r.rerun_investigation_id}`); else api<Investigation>(`/api/investigations/${d.investigation_id}`).then(onChange) }} />
      </div>}
      {canAct && received.length > 0 && d.missing_info.some(m => m.status !== 'received') &&
        <div className="btns"><button className="btn ghost" disabled={busy} onClick={rerun}>Re-run now with what we have</button></div>}
      {err && <div className="err">{err}</div>}
    </Card>
  )
}

function EvidenceRow({ e, hl }: { e: Evidence; hl: boolean }) {
  const [open, setOpen] = useState(false)
  useEffect(() => { if (hl) setOpen(true) }, [hl])
  return (
    <div id={`ev-${e.label}`} className={`ev ${hl ? 'hl' : ''}`}>
      <button className="ev-h" onClick={() => setOpen(!open)}>
        <span className="cite">{e.label}</span><b>{e.title}</b>
        <span className="muted small">{e.source_ref}</span>
        <span className={`small ${e.intact ? 'okt' : 'hot-t'}`}>{e.intact ? 'intact' : 'ALTERED'}</span>
      </button>
      {open && <><pre>{JSON.stringify(e.content, null, 2)}</pre><div className="muted small mono">sha256 {e.hash}</div></>}
    </div>
  )
}

function Decision({ d, onDone }: { d: Investigation; onDone: (d: Investigation) => void }) {
  const s = session()
  const [mode, setMode] = useState<'idle' | 'reject'>('idle')
  const [outcome, setOutcome] = useState('REQUEST_INFO')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const canDecide = s?.user.role !== 'auditor'
  if (d.status === 'superseded') return (
    <Card title="Analyst decision"><p className="muted">Superseded by a newer run, so this one can't be decided.</p></Card>)

  async function send(approve: boolean) {
    setBusy(true); setErr('')
    try {
      onDone(await api(`/api/investigations/${d.investigation_id}/decision`, {
        method: 'POST', body: JSON.stringify({ approve, final_outcome: approve ? null : outcome, note: note || null }),
      }))
    } catch (e: any) { setErr(e.message) }
    setBusy(false)
  }

  if (d.approval) return (
    <Card title="Analyst decision">
      <div className="rec-h"><Outcome value={d.approval.final_outcome} /><Status value={d.status} /></div>
      <p>{d.approval.decision === 'approve' ? 'Approved' : 'Rejected'} by <b>{d.approval.reviewer}</b> on {fmt.date(d.approval.decided_at)}.</p>
      {d.approval.note && <p className="quote">{d.approval.note}</p>}
      {(d.ai_suggestions ?? []).length > 0 && <p className="tiny muted">The AI assistant had suggested: {d.ai_suggestions.map(sg => fmt.label(sg.outcome)).join(', ')}</p>}
    </Card>)

  const pending = d.ai_suggestions ?? []
  return (
    <Card title="Analyst decision">
      {pending.map(sg => (
        <div key={sg.id} className="ai-sug">
          <div className="small"><b>AI assistant suggests:</b> <Outcome value={sg.outcome} />{' '}
            {sg.agree ? <span className="okt">agrees with the recommendation</span> : <span className="hot-t">disagrees with the recommendation</span>}</div>
          <p className="small quote">{sg.reasoning}</p>
          <div className="tiny muted">via MCP · {sg.key_name} · {sg.by} · {fmt.date(sg.created_at)} · a suggestion only, nothing has been applied</div>
          {canDecide && !sg.agree && mode === 'idle' && (
            <button className="link small" onClick={() => { setOutcome(sg.outcome); setMode('reject') }}>Use this outcome…</button>)}
        </div>))}
      {!canDecide ? <p className="muted">Waiting for an analyst. Auditors can view but not decide.</p> : (
        <>
          <p className="small muted">Approving applies the recommendation{d.recommendation === 'FRAUD_CONFIRMED' ? ' and blocks the card' : ''}
            {d.recommendation === 'REQUEST_INFO' ? ' and asks the customer for the missing information' : ''}. The customer is notified. Every decision is audited.</p>
          <textarea rows={2} placeholder="Note (optional)" value={note} onChange={e => setNote(e.target.value)} />
          {mode === 'reject' && (
            <label className="small">Final outcome instead
              <select value={outcome} onChange={e => setOutcome(e.target.value)}>
                {OUTCOMES.filter(o => o !== d.recommendation).map(o => <option key={o} value={o}>{fmt.label(o)}</option>)}
              </select></label>)}
          <div className="btns">
            {mode === 'idle' ? <>
              <button className="btn approve" disabled={busy} onClick={() => send(true)}>Approve recommendation</button>
              <button className="btn reject" disabled={busy} onClick={() => setMode('reject')}>Reject…</button>
            </> : <>
              <button className="btn reject" disabled={busy} onClick={() => send(false)}>Confirm rejection</button>
              <button className="btn ghost" disabled={busy} onClick={() => setMode('idle')}>Cancel</button>
            </>}
          </div>
          {err && <div className="err">{err}</div>}
        </>)}
    </Card>
  )
}
