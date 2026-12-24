import { useEffect, useState } from 'react'
import { api, fmt, session } from '../api'
import { Card, Empty } from '../components/ui'

interface FieldSpec { label: string; kind: 'num' | 'bool' | 'multi'; unit?: string; options?: string[] }
interface Cond { field: string; op: string; value: any }
interface Rule { name: string; match: 'all' | 'any'; conditions: Cond[] }
interface Scores {
  flagged: number; fraud_caught: number; fraud_missed: number; good_blocked: number; good_customers_blocked: number
  precision: number | null; recall: number | null; false_positive_rate: number | null
  fraud_amount_caught: number; fraud_amount_missed: number; alerts_per_day: number | null
}
interface Example { id: string; date: string; amount: number; merchant: string; category: string; channel: string; country: string; home_country: string; customer_id: string; model_score: number; pattern: string | null }
interface Result {
  id: number; description: string; caveat: string
  window: { days: number; start: string; end: string; transactions: number; fraud: number; fraud_amount: number; customers: number; unseen_by_model: boolean; test_period_start: string }
  model: { version: string; threshold: number }
  rule_results: Scores; model_results: Scores; combined_results: Scores
  added_by_rule: { extra_fraud_caught: number; extra_good_blocked: number; extra_fraud_amount: number }
  by_pattern: { pattern: string; cases: number; rule: number; model: number }[]
  examples: { good_blocked: Example[]; fraud_missed: Example[] }
  verdict: { level: 'good' | 'warn' | 'bad' | 'info'; text: string }
}
interface HistoryRow { id: number; name: string; description: string; window_days: number; by: string; at: string; summary: { fraud_caught: number; fraud_total: number; good_blocked: number; extra_fraud_caught: number; extra_good_blocked: number; verdict: string } }

const n = (v: number | null | undefined) => (v == null ? '—' : v.toLocaleString())
const pct = (v: number | null) => (v == null ? '—' : `${(v * 100).toFixed(v < 0.1 && v > 0 ? 1 : 0)}%`)
const NUM_OPS = ['>=', '>', '<=', '<', '=']

function defaultCond(field: string, spec: FieldSpec): Cond {
  if (spec.kind === 'num') return { field, op: '>=', value: field === 'amount' ? 500 : 1 }
  if (spec.kind === 'bool') return { field, op: 'is', value: true }
  return { field, op: 'in', value: [spec.options![0]] }
}

export default function RuleTester() {
  const canRun = session()?.user.role !== 'auditor'
  const [fields, setFields] = useState<Record<string, FieldSpec>>({})
  const [presets, setPresets] = useState<Rule[]>([])
  const [windows, setWindows] = useState<number[]>([30])
  const [rule, setRule] = useState<Rule>({ name: 'My rule', match: 'all', conditions: [] })
  const [windowDays, setWindowDays] = useState(30)
  const [result, setResult] = useState<Result | null>(null)
  const [history, setHistory] = useState<HistoryRow[]>([])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  const loadHistory = () => api<HistoryRow[]>('/api/rules/tests').then(setHistory).catch(() => {})
  useEffect(() => {
    api('/api/rules/fields').then(r => {
      setFields(r.fields); setPresets(r.presets); setWindows(r.windows); setWindowDays(r.default_window)
      setRule({ ...r.presets[0] })
    })
    loadHistory()
  }, [])

  const setCond = (i: number, c: Cond) => setRule({ ...rule, conditions: rule.conditions.map((x, j) => (j === i ? c : x)) })

  async function run(e?: React.FormEvent) {
    e?.preventDefault()
    setBusy(true); setErr('')
    try { setResult(await api<Result>('/api/rules/test', { method: 'POST', body: JSON.stringify({ ...rule, window_days: windowDays }) })); loadHistory() }
    catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }

  async function reopen(id: number) {
    const r = await api<Result & { rule: Rule }>(`/api/rules/tests/${id}`)
    setResult(r); setRule(r.rule); setWindowDays(r.window.days)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  return (
    <>
      <div className="page-h"><div><h1>Rule tester</h1>
        <p className="muted">Before switching on a new fraud rule, replay past payments to see how much fraud it would catch and how many good customers it would wrongly block.</p></div></div>

      <div className="grid-r">
        <Card title="1. Describe the rule">
          <form onSubmit={run} className="form-col">
            <div className="chips">{presets.map(p => <button type="button" key={p.name} className="chip" onClick={() => { setRule({ ...p }); setResult(null) }}>{p.name}</button>)}</div>
            <label>Rule name<input value={rule.name} maxLength={80} onChange={e => setRule({ ...rule, name: e.target.value })} /></label>
            <div className="inline small">Flag a payment when
              <select value={rule.match} onChange={e => setRule({ ...rule, match: e.target.value as 'all' | 'any' })}>
                <option value="all">all of these are true</option><option value="any">any of these is true</option></select></div>
            {rule.conditions.map((c, i) => {
              const spec = fields[c.field]
              if (!spec) return null
              return (
                <div key={i} className="cond">
                  <select value={c.field} onChange={e => setCond(i, defaultCond(e.target.value, fields[e.target.value]))}>
                    {Object.entries(fields).map(([k, f]) => <option key={k} value={k}>{f.label}</option>)}</select>
                  {spec.kind === 'num' && <>
                    <select className="op" value={c.op} onChange={e => setCond(i, { ...c, op: e.target.value })}>{NUM_OPS.map(o => <option key={o}>{o}</option>)}</select>
                    <input className="val" type="number" step="any" value={c.value} onChange={e => setCond(i, { ...c, value: e.target.value === '' ? '' : Number(e.target.value) })} />
                    {spec.unit && <span className="small muted">{spec.unit}</span>}
                  </>}
                  {spec.kind === 'bool' && (
                    <select className="op" value={String(c.value)} onChange={e => setCond(i, { ...c, value: e.target.value === 'true' })}>
                      <option value="true">yes</option><option value="false">no</option></select>)}
                  {spec.kind === 'multi' && <>
                    <select className="op" value={c.op} onChange={e => setCond(i, { ...c, op: e.target.value })}>
                      <option value="in">is one of</option><option value="not_in">is not one of</option></select>
                    <div className="opts">{spec.options!.map(o => (
                      <label key={o} className="radio small"><input type="checkbox" checked={c.value.includes(o)}
                        onChange={e => setCond(i, { ...c, value: e.target.checked ? [...c.value, o] : c.value.filter((x: string) => x !== o) })} />{fmt.label(o)}</label>))}</div>
                  </>}
                  <button type="button" className="link small" aria-label="Remove condition" onClick={() => setRule({ ...rule, conditions: rule.conditions.filter((_, j) => j !== i) })}>Remove</button>
                </div>)
            })}
            {rule.conditions.length < 10 && Object.keys(fields).length > 0 &&
              <button type="button" className="btn ghost sm" onClick={() => setRule({ ...rule, conditions: [...rule.conditions, defaultCond('amount', fields.amount)] })}>+ Add condition</button>}
            <label>Replay the last
              <select value={windowDays} onChange={e => setWindowDays(Number(e.target.value))}>{windows.map(w => <option key={w} value={w}>{w} days</option>)}</select></label>
            {err && <div className="err">{err}</div>}
            {canRun ? <button className="btn primary" disabled={busy || rule.conditions.length === 0}>{busy ? 'Replaying payments…' : 'Test this rule'}</button>
              : <p className="muted small">Auditors can view past tests. Analysts and admins can run new ones.</p>}
            <p className="muted small">The first test after a restart takes a few seconds while past payments are loaded. Testing never changes anything: it is a safe sandbox.</p>
          </form>
        </Card>

        <Card title="Past tests">
          {history.length === 0 ? <p className="muted small">No tests yet.</p> : (
            <div className="plist">{history.map(h => (
              <button key={h.id} className="pitem hist" onClick={() => reopen(h.id)}>
                <div><b>{h.name}</b><div className="small muted">{h.summary.fraud_caught}/{h.summary.fraud_total} fraud · {n(h.summary.good_blocked)} good blocked · {h.window_days} days</div>
                  <div className="small muted">{h.by} · {fmt.date(h.at)}</div></div>
                <span className={`status v-${h.summary.verdict}`}>{h.summary.verdict === 'good' ? 'promising' : h.summary.verdict === 'warn' ? 'mixed' : h.summary.verdict === 'bad' ? 'too noisy' : 'no gain'}</span>
              </button>))}</div>)}
        </Card>
      </div>

      {result ? <Results r={result} /> : <Card><Empty>Pick a preset or build a rule, then click <b>Test this rule</b>.</Empty></Card>}
    </>
  )
}

function Results({ r }: { r: Result }) {
  const R = r.rule_results, M = r.model_results, C = r.combined_results, A = r.added_by_rule
  return (
    <>
      <div className={`banner verdict ${r.verdict.level}`}><b>{r.description}</b><br />{r.verdict.text}</div>
      <p className="small muted">Replayed {r.window.transactions.toLocaleString()} payments from {r.window.customers} customers ({r.window.start} to {r.window.end}), including {r.window.fraud} confirmed fraud worth {fmt.money(r.window.fraud_amount)}.
        {r.window.unseen_by_model ? ' The fraud model never saw these payments in training, so the comparison is fair.'
          : ` Part of this window is before ${r.window.test_period_start}, which the model trained on, so the model's numbers here look better than they really are.`}</p>

      <div className="stats rt">
        <div><b>{n(R.fraud_caught)} / {n(r.window.fraud)}</b><span>fraud caught ({pct(R.recall)})</span></div>
        <div><b>{fmt.money(R.fraud_amount_caught)}</b><span>fraud money stopped</span></div>
        <div className={R.good_blocked > 0 ? 'badstat' : ''}><b>{n(R.good_blocked)}</b><span>good payments wrongly blocked ({n(R.good_customers_blocked)} customers)</span></div>
        <div><b>{R.alerts_per_day ?? '—'}</b><span>alerts per day for analysts</span></div>
      </div>

      <div className="grid2">
        <Card title="Compared with the current fraud model">
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th></th><th>Fraud caught</th><th>Good blocked</th><th>Precision</th><th>Alerts / day</th></tr></thead>
            <tbody>
              <tr><td>This rule alone</td><td>{R.fraud_caught} ({pct(R.recall)})</td><td>{n(R.good_blocked)}</td><td>{pct(R.precision)}</td><td>{R.alerts_per_day}</td></tr>
              <tr><td>Current model <span className="small muted">(score ≥ {r.model.threshold})</span></td><td>{M.fraud_caught} ({pct(M.recall)})</td><td>{n(M.good_blocked)}</td><td>{pct(M.precision)}</td><td>{M.alerts_per_day}</td></tr>
              <tr className="em"><td>Model + this rule</td><td>{C.fraud_caught} ({pct(C.recall)})</td><td>{n(C.good_blocked)}</td><td>{pct(C.precision)}</td><td>{C.alerts_per_day}</td></tr>
            </tbody></table></div>
          <p className="small">Adding the rule would catch <b>{A.extra_fraud_caught}</b> more fraud ({fmt.money(A.extra_fraud_amount)}) and block <b>{n(A.extra_good_blocked)}</b> more good payments.</p>
        </Card>
        <Card title="Fraud caught, by type">
          {r.by_pattern.map(p => (
            <div key={p.pattern} className="pat">
              <div className="pat-h"><b>{fmt.label(p.pattern)}</b><span className="small muted">{p.cases} cases</span></div>
              <div className="pat-row"><span className="small">Rule</span><div className="bar"><i style={{ width: `${(100 * p.rule) / p.cases}%` }} /></div><span className="small">{p.rule}</span></div>
              <div className="pat-row"><span className="small">Model</span><div className="bar m"><i style={{ width: `${(100 * p.model) / p.cases}%` }} /></div><span className="small">{p.model}</span></div>
            </div>))}
        </Card>
      </div>

      <div className="grid2">
        <ExampleList title="Good customers it would block" rows={r.examples.good_blocked} empty="None in this period." />
        <ExampleList title="Fraud it would miss" rows={r.examples.fraud_missed} empty="It caught every fraud in this period." />
      </div>
      <p className="muted small">{r.caveat} Model {r.model.version}. Saved as test #{r.id} and written to the audit log.</p>
    </>
  )
}

function ExampleList({ title, rows, empty }: { title: string; rows: Example[]; empty: string }) {
  return (
    <Card title={title} right={<span className="small muted">biggest first</span>}>
      {rows.length === 0 ? <p className="muted small">{empty}</p> : (
        <div className="tbl-wrap"><table className="tbl">
          <thead><tr><th>When</th><th>Merchant</th><th>Amount</th><th>Where</th><th>Model</th></tr></thead>
          <tbody>{rows.map(x => (
            <tr key={x.id}><td className="small">{x.date}</td><td>{x.merchant}<div className="small muted">{x.channel}{x.pattern ? ` · ${fmt.label(x.pattern)}` : ''}</div></td>
              <td>{fmt.money(x.amount)}</td><td className="small">{x.country}{x.country !== x.home_country ? ` (home ${x.home_country})` : ''}</td><td className="small">{x.model_score}</td></tr>))}</tbody>
        </table></div>)}
    </Card>
  )
}
