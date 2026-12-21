import { useEffect, useState } from 'react'
import { api, fmt } from '../api'
import { Card, Empty } from '../components/ui'

const MODELS = [['rules_baseline', 'Rules score (baseline)'], ['logistic_regression', 'Logistic regression'], ['gradient_boosting', 'Gradient boosting']]
const EVAL_ROWS: [string, string, (v: any) => string][] = [
  ['decision_accuracy', 'Decision accuracy', v => fmt.pct(v)],
  ['reason_accuracy', 'Complaint understanding accuracy', v => fmt.pct(v)],
  ['fraud_precision', 'Fraud detection precision (disputes)', v => fmt.pct(v)],
  ['fraud_recall', 'Fraud detection recall (disputes)', v => fmt.pct(v)],
  ['fraud_f1', 'Fraud detection F1 (disputes)', v => fmt.pct(v)],
  ['rag_recall_at_k', 'Policy retrieval recall@k', v => fmt.pct(v)],
  ['rag_mrr', 'Policy retrieval MRR', v => v?.toFixed(3)],
  ['missing_info_precision', 'Missing-info precision', v => fmt.pct(v)],
  ['missing_info_recall', 'Missing-info recall', v => fmt.pct(v)],
  ['hallucination_rate', 'Report hallucination rate', v => fmt.pct(v)],
  ['grounding_checker_recall', 'Checker catches planted hallucinations', v => fmt.pct(v)],
  ['pii_leak_rate', 'PII leak rate', v => fmt.pct(v)],
  ['latency_ms_p95', 'Latency p95', v => `${Math.round(v)} ms`],
]

export default function Metrics() {
  const [m, setM] = useState<any>(null)
  const [err, setErr] = useState('')
  useEffect(() => { api('/api/metrics').then(setM).catch(e => setErr(e.message)) }, [])
  if (err) return <div className="err">{err}</div>
  if (!m) return <Empty>Loading…</Empty>
  const s = m.model?.metrics

  return (
    <>
      <div className="page-h"><div><h1>Model &amp; evaluation</h1>
        <p className="muted">How well each part works, measured on data it was not tuned on.</p></div></div>
      {!s ? <Empty>No model trained yet.</Empty> : (
        <div className="grid2">
          <Card title="Fraud model: test set" right={<span className="muted small">{m.model.version}</span>}>
            <p className="small muted">Split by time: trained on the first 60% of the period, threshold chosen on the next 20%, tested on the last 20%
              ({s.split.test[2].toLocaleString()} transactions, {s.split.test[3]} fraud).</p>
            <table className="tbl">
              <thead><tr><th>Model</th><th className="num">Precision</th><th className="num">Recall</th><th className="num">F1</th><th className="num">PR-AUC</th></tr></thead>
              <tbody>{MODELS.map(([k, label]) => {
                const r = s.results[k].test
                return <tr key={k} className={k === s.algorithm ? 'sel' : ''}><td>{label}{k === s.algorithm && <span className="tag">chosen</span>}</td>
                  <td className="num">{fmt.pct(r.precision)}</td><td className="num">{fmt.pct(r.recall)}</td>
                  <td className="num">{fmt.pct(r.f1)}</td><td className="num">{r.pr_auc.toFixed(3)}</td></tr>
              })}</tbody>
            </table>
            <h3>Recall by fraud pattern</h3>
            {Object.entries(s.per_pattern_recall).map(([p, v]: any) => (
              <div key={p} className="factor"><span>{fmt.label(p)} <span className="muted small">({v.cases})</span></span>
                <div className="fbar"><i style={{ width: `${v.recall * 100}%` }} /></div><span className="small">{fmt.pct(v.recall, 0)}</span></div>))}
          </Card>
          <Card title="What the model relies on">
            {s.feature_importance.slice(0, 8).map((f: any) => (
              <div key={f.feature} className="factor"><span>{f.label}</span>
                <div className="fbar"><i style={{ width: `${Math.min(100, (f.importance / s.feature_importance[0].importance) * 100)}%` }} /></div>
                <span className="small muted">{f.importance.toFixed(3)}</span></div>))}
            <p className="muted small">Permutation importance: drop in PR-AUC when the feature is shuffled.</p>
          </Card>
        </div>)}
      <Card title="End-to-end evaluation on fictional dispute cases">
        {m.evals.length === 0 ? <Empty>Run <code>python -m evals.run_evals</code> to fill this in.</Empty> : (
          <table className="tbl">
            <thead><tr><th>Metric</th>{m.evals.map((e: any) => <th key={e.set} className="num">{e.set} ({e.metrics.cases} cases, {e.mode})</th>)}</tr></thead>
            <tbody>{EVAL_ROWS.map(([k, label, f]) => (
              <tr key={k}><td>{label}</td>{m.evals.map((e: any) => <td key={e.set} className="num">{e.metrics[k] == null ? '—' : f(e.metrics[k])}</td>)}</tr>))}</tbody>
          </table>)}
      </Card>
    </>
  )
}
