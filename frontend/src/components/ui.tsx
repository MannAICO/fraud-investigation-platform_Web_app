import type { ReactNode } from 'react'
import { fmt } from '../api'

const OUTCOME_CLASS: Record<string, string> = {
  FRAUD_CONFIRMED: 'b-fraud', REFUND: 'b-refund', MERCHANT_DISPUTE: 'b-merchant', REQUEST_INFO: 'b-info', DECLINE: 'b-decline',
}

export function Outcome({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="muted">—</span>
  return <span className={`badge ${OUTCOME_CLASS[value] ?? ''}`}>{fmt.label(value)}</span>
}

export function Status({ value }: { value: string }) {
  return <span className={`status s-${value}`}>{fmt.label(value)}</span>
}

export function Card({ title, right, children, className = '' }: { title?: ReactNode; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || right) && <header className="card-h"><h2>{title}</h2>{right}</header>}
      {children}
    </section>
  )
}

export function Score({ p, threshold }: { p: number | null; threshold?: number }) {
  if (p == null) return <span className="muted">not scored</span>
  const flagged = threshold != null && p >= threshold
  return (
    <div className="score">
      <div className="score-bar">
        <i style={{ width: `${Math.max(2, p * 100)}%` }} className={flagged ? 'hot' : ''} />
        {threshold != null && <b style={{ left: `${threshold * 100}%` }} title={`threshold ${threshold.toFixed(3)}`} />}
      </div>
      <span className={flagged ? 'hot-t' : ''}>{p.toFixed(3)}</span>
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>
}
