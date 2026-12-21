import { Fragment, useEffect, useState } from 'react'
import { api, fmt } from '../api'
import { Card, Empty } from '../components/ui'

interface Msg { id: number; channel: string; to: string; subject: string; body: string; status: string; error: string | null; dispute_id: string | null; created_at: string }

export default function Outbox() {
  const [data, setData] = useState<{ email_enabled: boolean; sms_enabled: boolean; redirect: boolean; messages: Msg[] } | null>(null)
  const [channel, setChannel] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [msg, setMsg] = useState('')
  const load = () => api(`/api/outbox?limit=200${channel ? `&channel=${channel}` : ''}`).then(setData)
  useEffect(() => { load() }, [channel])  // eslint-disable-line react-hooks/exhaustive-deps

  async function retry() {
    const r = await api('/api/outbox/retry', { method: 'POST' })
    setMsg(`${r.requeued} messages queued again.`); setTimeout(load, 1500)
  }

  return (
    <>
      <div className="page-h"><div><h1>Email &amp; SMS outbox</h1>
        <p className="muted">Every message to customers and staff. Delivery: email {data?.email_enabled ? <b className="okt">SMTP on</b> : <b>not configured (kept here)</b>},
          SMS {data?.sms_enabled ? <b className="okt">Twilio on</b> : <b>not configured (kept here)</b>}.</p></div>
        <button className="btn ghost" onClick={retry} disabled={!data?.email_enabled && !data?.sms_enabled}>Retry unsent</button></div>
      {msg && <div className="banner ok">{msg}</div>}
      <Card title="Messages" right={<select value={channel} onChange={e => setChannel(e.target.value)}><option value="">Email and SMS</option><option value="email">Email</option><option value="sms">SMS</option></select>}>
        {!data ? <Empty>Loading…</Empty> : data.messages.length === 0 ? <Empty>No messages yet.</Empty> : (
          <div className="tbl-wrap"><table className="tbl">
            <thead><tr><th>When</th><th>Channel</th><th>To</th><th>Subject</th><th>Status</th></tr></thead>
            <tbody>{data.messages.map(m => (<Fragment key={m.id}>
              <tr className="clickable" onClick={() => setOpen(open === m.id ? null : m.id)}>
                <td className="small">{fmt.date(m.created_at)}</td><td>{m.channel}</td><td className="mono small">{m.to}</td>
                <td>{m.subject}{m.dispute_id && <span className="tag">{m.dispute_id}</span>}</td>
                <td><span className={`status ${m.status === 'sent' ? 's-approved' : m.status === 'failed' ? 's-rejected' : ''}`} title={m.error ?? ''}>{m.status}</span></td>
              </tr>
              {open === m.id && <tr><td colSpan={5}><pre className="mail">{m.body}</pre>{m.error && <p className="small muted">{m.error}</p>}</td></tr>}
            </Fragment>))}</tbody></table></div>)}
      </Card>
      <p className="muted small">Customer addresses in the synthetic data use example.com, which can never receive mail. Set EMAIL_REDIRECT_TO to send demo emails to your own inbox.</p>
    </>
  )
}
