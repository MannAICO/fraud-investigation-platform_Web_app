import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, fmt } from '../api'

interface Note { id: number; subject: string; body: string; link: string | null; read: boolean; at: string }

/** Bell with unread count; polls every 30 seconds. */
export default function Notifications() {
  const nav = useNavigate()
  const [data, setData] = useState<{ unread: number; items: Note[] }>({ unread: 0, items: [] })
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  const load = () => api('/api/notifications').then(setData).catch(() => {})
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t) }, [])
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('click', close)
    return () => document.removeEventListener('click', close)
  }, [])

  async function toggle() {
    setOpen(!open)
    if (!open && data.unread) { await api('/api/notifications/read', { method: 'POST' }); setData({ ...data, unread: 0 }) }
  }

  return (
    <div className="bell" ref={box}>
      <button className="bell-b" onClick={toggle} aria-label={`Notifications, ${data.unread} unread`}>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" /><path d="M13.7 21a2 2 0 0 1-3.4 0" /></svg>
        {data.unread > 0 && <em>{data.unread}</em>}
      </button>
      {open && (
        <div className="bell-menu">
          <div className="bell-h">Notifications</div>
          {data.items.length === 0 ? <div className="empty small">Nothing yet.</div> : data.items.map(n => (
            <button key={n.id} className={`bell-i ${n.read ? '' : 'unread'}`} onClick={() => { setOpen(false); if (n.link) nav(n.link) }}>
              <b>{n.subject}</b><span className="small muted">{n.body.split('\n')[0]}</span><span className="small muted">{fmt.date(n.at)}</span>
            </button>))}
        </div>)}
    </div>
  )
}
