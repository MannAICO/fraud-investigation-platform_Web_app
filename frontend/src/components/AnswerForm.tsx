import { useEffect, useState } from 'react'
import { api, appConfig, fmt, postForm, type MissingItem } from '../api'

interface TxnOption { id: string; label: string }

/** One form for every requested item. Used in the customer portal and by analysts recording an answer
 *  the customer gave by phone. Sends answers + files as one multipart request. */
export default function AnswerForm({ endpoint, items, txnSource, submitLabel = 'Send', onDone }: {
  endpoint: string; items: MissingItem[]; txnSource?: string; submitLabel?: string
  onDone: (r: { saved: string[]; remaining: string[]; rerun_investigation_id: string | null }) => void
}) {
  const open = items.filter(i => i.status !== 'received')
  const [values, setValues] = useState<Record<string, any>>({})
  const [notes, setNotes] = useState<Record<string, string>>({})
  const [files, setFiles] = useState<Record<string, File[]>>({})
  const [txns, setTxns] = useState<TxnOption[]>([])
  const [maxMb, setMaxMb] = useState(5)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => { appConfig().then(c => setMaxMb(c.max_upload_mb)).catch(() => {}) }, [])
  useEffect(() => {
    if (!txnSource || !open.some(i => i.form.kind === 'transaction')) return
    api<any[]>(txnSource).then(rows => setTxns(rows.map(t => ({
      id: t.id, label: `${(t.date ?? t.ts).slice(0, 10)} · ${t.merchant} · ${fmt.money(t.amount)} ${t.currency}`,
    })))).catch(() => {})
  }, [txnSource])  // eslint-disable-line react-hooks/exhaustive-deps

  if (open.length === 0) return <p className="muted small">Everything requested has been received.</p>

  function pick(item: string, list: FileList | null) {
    const chosen = Array.from(list ?? [])
    const tooBig = chosen.find(f => f.size > maxMb * 1024 * 1024)
    if (tooBig) { setErr(`${tooBig.name} is larger than ${maxMb} MB`); return }
    setErr('')
    setFiles({ ...files, [item]: chosen.slice(0, 3) })
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true); setErr('')
    const answers: Record<string, any> = {}
    for (const i of open) {
      if (values[i.item] !== undefined && values[i.item] !== '' || notes[i.item]) answers[i.item] = { value: values[i.item] ?? '', note: notes[i.item] || null }
    }
    const form = new FormData()
    form.append('answers', JSON.stringify(answers))
    const order: string[] = []
    for (const [item, list] of Object.entries(files)) for (const f of list) { form.append('files', f); order.push(item) }
    form.append('file_items', JSON.stringify(order))
    try {
      onDone(await postForm(endpoint, form))
      setValues({}); setNotes({}); setFiles({})
    } catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }

  return (
    <form className="answers" onSubmit={submit}>
      {open.map(i => {
        const f = i.form
        const set = (v: any) => setValues({ ...values, [i.item]: v })
        return (
          <fieldset key={i.item} className="answer">
            <legend>{f.label}</legend>
            {f.kind === 'choice' && f.options?.map(([v, label]) => (
              <label key={v} className="radio"><input type="radio" name={i.item} checked={values[i.item] === v} onChange={() => set(v)} /> {label}</label>))}
            {f.kind === 'declaration' && <>
              <p className="small quote">{f.text}</p>
              <input placeholder="Full name" value={values[i.item] ?? ''} onChange={e => set(e.target.value)} autoComplete="name" />
            </>}
            {f.kind === 'amount' && <input inputMode="decimal" placeholder="e.g. 49.99" value={values[i.item] ?? ''} onChange={e => set(e.target.value)} />}
            {f.kind === 'text' && <textarea rows={2} placeholder={f.placeholder ?? 'A few words'} value={values[i.item] ?? ''} onChange={e => set(e.target.value)} />}
            {f.kind === 'transaction' && (
              <select value={values[i.item] ?? ''} onChange={e => set(e.target.value)}>
                <option value="">Choose the transaction…</option>
                {txns.map(t => <option key={t.id} value={t.id}>{t.label}</option>)}
              </select>)}
            {(f.kind === 'file' || f.file_optional) && (
              <label className="file">
                <span>{f.kind === 'file' ? 'Attach file' : 'Attach a file (optional)'} — PDF, PNG, JPEG or text, up to {maxMb} MB</span>
                <input type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.txt,.eml,application/pdf,image/png,image/jpeg,text/plain"
                  onChange={e => pick(i.item, e.target.files)} />
                {(files[i.item] ?? []).map(x => <span key={x.name} className="small muted">{x.name} · {fmt.size(x.size)}</span>)}
              </label>)}
            {f.kind !== 'text' && f.kind !== 'file' && f.kind !== 'declaration' && (
              <input className="note" placeholder="Anything to add? (optional)" value={notes[i.item] ?? ''}
                onChange={e => setNotes({ ...notes, [i.item]: e.target.value })} />)}
          </fieldset>)
      })}
      {err && <div className="err">{err}</div>}
      <button className="btn primary" disabled={busy}>{busy ? 'Sending…' : submitLabel}</button>
      <p className="muted small">When everything requested is in, the investigation runs again automatically and an investigator reviews it.</p>
    </form>
  )
}
