// Small typed wrapper around fetch. The JWT is kept in sessionStorage (cleared when the tab closes).

export type Role = 'analyst' | 'auditor' | 'admin' | 'customer'
export interface User { id: string; name: string; role: Role; customer_id?: string | null; must_change_password?: boolean; mfa_enabled?: boolean }

export interface Customer { id: string; name: string; email: string; home_country: string; card_last4: string; card_status: string }
export interface Txn {
  id: string; ts: string; amount: number; currency: string; merchant: string; category: string
  channel: string; country: string; is_recurring: boolean; age_days: number
}
export interface CaseRow {
  dispute_id: string; investigation_id: string; customer_id: string; transaction_id: string; reason: string
  recommendation: string; fraud_score: number | null; status: string; final_outcome: string | null
  priority: string; sla_due_at: string; created_at: string; dispute_status: string; run_number: number; channel: string
}
export interface Evidence {
  id: string; label: string; type: string; title: string; source_ref: string
  content: Record<string, any>; hash: string; intact: boolean
}
export interface Claim { text: string; evidence_ids: string[]; policy_ids: string[]; section: string }
export interface Investigation {
  investigation_id: string; dispute_id: string; customer_id: string; transaction_id: string; complaint_masked: string
  priority: string; sla_due_at: string; status: string; reason: string; reason_confidence: number
  fraud_score: number | null; model_version: string | null; signals: string[]; recommendation: string
  policy_section: string; explanation: string; final_outcome: string | null; llm_mode: string
  trace: { step: string; ms: number; detail: string }[]
  evidence: Evidence[]
  missing_info: MissingItem[]
  card_status_now: string | null
  dispute_status: string; run_number: number; is_latest: boolean; supplied: Record<string, any>
  runs: { investigation_id: string; run_number: number; status: string; recommendation: string; final_outcome: string | null; started_at: string }[]
  attachments: Attachment[]
  report: null | { content_md: string; claims: Claim[]; grounding: any; grounding_score: number; model: string; prompt_version: string }
  approval: null | { decision: string; final_outcome: string; note: string | null; reviewer: string; decided_at: string }
  ai_suggestions: AiSuggestion[]
}
export interface AiSuggestion { id: number; agree: boolean; outcome: string; reasoning: string; by: string; key_name: string; created_at: string }
export interface McpKey { id: number; name: string; prefix: string; created_at: string; last_used_at: string | null; revoked: boolean }

export interface ItemForm {
  label: string; kind: 'choice' | 'declaration' | 'amount' | 'file' | 'text' | 'transaction'
  options?: [string, string][]; text?: string; placeholder?: string; file_required?: boolean; file_optional?: boolean
}
export interface MissingItem {
  id?: number; item: string; reason?: string; policy?: string; status: string; form: ItemForm
  response?: { value: any; note: string | null; attachment_ids: string[] } | null; answered_at?: string | null
}
export interface Attachment { id: string; filename: string; content_type: string; size: number; sha256: string; missing_item: string | null; uploaded_by: string; created_at: string; scan_status: string; scan_engine: string | null }

const KEY = 'fip.session'

export function session(): { token: string; user: User } | null {
  const raw = sessionStorage.getItem(KEY)
  return raw ? JSON.parse(raw) : null
}
export function saveSession(s: { token: string; user: User } | null) {
  if (s) sessionStorage.setItem(KEY, JSON.stringify(s))
  else sessionStorage.removeItem(KEY)
}

export async function api<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const s = session()
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (s) headers.Authorization = `Bearer ${s.token}`
  const r = await fetch(path, { ...opts, headers: { ...headers, ...(opts.headers as any) } })
  if (r.status === 401 && s && !path.startsWith('/api/auth/')) {
    saveSession(null)
    window.location.href = '/login'
  }
  if (!r.ok) {
    let msg = r.statusText
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail) } catch { /* keep */ }
    throw new Error(msg)
  }
  const type = r.headers.get('content-type') || ''
  return (type.includes('application/json') ? r.json() : r.text()) as Promise<T>
}

/** multipart POST for answers + files */
export async function postForm<T = any>(path: string, form: FormData): Promise<T> {
  const s = session()
  const r = await fetch(path, { method: 'POST', body: form, headers: s ? { Authorization: `Bearer ${s.token}` } : {} })
  if (!r.ok) {
    let msg = r.statusText
    try { const j = await r.json(); msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail) } catch { /* keep */ }
    throw new Error(msg)
  }
  return r.json()
}

/** download a protected file (needs the auth header, so a plain link won't do) */
export async function download(a: { id: string; filename: string }) {
  const s = session()
  const r = await fetch(`/api/attachments/${a.id}`, { headers: s ? { Authorization: `Bearer ${s.token}` } : {} })
  if (!r.ok) throw new Error('Download failed')
  const url = URL.createObjectURL(await r.blob())
  const el = document.createElement('a'); el.href = url; el.download = a.filename; el.click()
  setTimeout(() => URL.revokeObjectURL(url), 2000)
}

export interface AppConfig { mfa_required_roles: string[]; virus_scan: string; demo_mode: boolean; llm_mode: string; max_upload_mb: number; email_enabled: boolean; sms_enabled: boolean }
let cfg: Promise<AppConfig> | null = null
export const appConfig = () => (cfg ??= fetch('/api/config').then(r => r.json()))

export const OUTCOMES = ['FRAUD_CONFIRMED', 'REFUND', 'MERCHANT_DISPUTE', 'REQUEST_INFO', 'DECLINE']

export const fmt = {
  money: (n: number | null | undefined) => (n == null ? '—' : n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })),
  pct: (n: number | null | undefined, d = 1) => (n == null ? '—' : `${(n * 100).toFixed(d)}%`),
  label: (s: string | null | undefined) => (s ? s.replace(/_/g, ' ') : '—'),
  date: (s: string) => s.replace('T', ' ').slice(0, 16),
  day: (s: string) => new Date(s).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }),
  size: (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(0)} KB` : `${(n / 1048576).toFixed(1)} MB`),
}
