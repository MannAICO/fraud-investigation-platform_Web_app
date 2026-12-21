import QRCode from 'qrcode'
import { useEffect, useState } from 'react'
import { api } from '../api'

/** Set up an authenticator app: QR code (or key to type), confirm with a code, then show recovery codes once.
 *  With `mfaToken` it runs as part of a sign-in that requires two-factor; otherwise from the Account page. */
export default function MfaSetup({ mfaToken, onDone }: { mfaToken?: string; onDone: (r: any) => void }) {
  const [setup, setSetup] = useState<{ secret: string; otpauth_uri: string } | null>(null)
  const [qr, setQr] = useState('')
  const [code, setCode] = useState('')
  const [result, setResult] = useState<any>(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api('/api/auth/mfa/setup', { method: 'POST', body: JSON.stringify({ mfa_token: mfaToken ?? null }) })
      .then(async s => { setSetup(s); setQr(await QRCode.toDataURL(s.otpauth_uri, { width: 200, margin: 1 })) })
      .catch(e => setErr(e.message))
  }, [mfaToken])

  async function confirm(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr('')
    try { setResult(await api('/api/auth/mfa/enable', { method: 'POST', body: JSON.stringify({ code, mfa_token: mfaToken ?? null }) })) }
    catch (ex: any) { setErr(ex.message) }
    setBusy(false)
  }

  if (result) return (
    <div className="form-col">
      <div className="banner ok">Two-factor authentication is on.</div>
      <p className="small">Save these recovery codes somewhere safe. Each one works once if you lose your phone. <b>They won't be shown again.</b></p>
      <div className="codes">{result.recovery_codes.map((c: string) => <code key={c}>{c}</code>)}</div>
      <div className="btns">
        <button type="button" className="btn ghost" onClick={() => navigator.clipboard?.writeText(result.recovery_codes.join('\n'))}>Copy codes</button>
        <button type="button" className="btn primary" onClick={() => onDone(result)}>I've saved them, continue</button>
      </div>
    </div>)

  return (
    <form className="form-col" onSubmit={confirm}>
      <p className="small">1. Open an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…) and scan this code.</p>
      {!setup ? <p className="muted small">{err || 'Preparing…'}</p> : <>
        <img src={qr} alt="QR code for your authenticator app" width={180} height={180} className="qr" />
        <details className="small"><summary>Can't scan? Type this key instead</summary><code className="key">{setup.secret.replace(/(.{4})/g, '$1 ').trim()}</code></details>
      </>}
      <label>2. Enter the 6-digit code the app shows
        <input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9 ]{6,7}" maxLength={7} required value={code} onChange={e => setCode(e.target.value)} /></label>
      {err && setup && <div className="err">{err}</div>}
      <button className="btn primary" disabled={busy || !setup}>Turn on two-factor</button>
    </form>
  )
}
