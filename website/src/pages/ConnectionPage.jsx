import React, { useState } from 'react'

export default function ConnectionPage({ uni, md, user, err, isAdmin, passkeyEnabled, passkeyBusy, passkeyMsg, onSubmitPasskey }) {
  const [passkey, setPasskey] = useState('')

  const onPasskeySubmit = async (e) => {
    e.preventDefault()
    if (!onSubmitPasskey) return
    try {
      await onSubmitPasskey(passkey)
      setPasskey('')
    } catch (_) {}
  }

  return (
    <div className="page">
      <div className="card">
        <h3>Connection Status</h3>
        <div className="status-grid">
          <div className="status-item">
            <span className={"dot " + (uni.connected? 'green' : 'red')}></span>
            <span>UNI: {uni.connected? 'Connected' : 'Disconnected'}</span>
          </div>
          <div className="status-item">
            <span className={"dot " + (md.connected? 'green' : 'red')}></span>
            <span>MD: {md.connected? 'Connected' : 'Disconnected'}</span>
          </div>
          <div className="status-item">
            <span>User:</span>
            <strong>{user || '-'}</strong>
          </div>
        </div>
        {err && <div className="note warn">{String(err)}</div>}
      </div>

      {passkeyEnabled && !isAdmin && (
        <div className="card">
          <h3>Request Admin Access</h3>
          <form onSubmit={onPasskeySubmit} className="row gap wrap">
            <label>Passkey <input type="password" value={passkey} onChange={e => setPasskey(e.target.value)} placeholder="Enter passkey" /></label>
            <button type="submit" disabled={passkeyBusy || !passkey.trim()}>Submit</button>
          </form>
          {passkeyMsg && <div className="note">{passkeyMsg}</div>}
          {!passkeyMsg && <small>Provide the shared admin passkey to elevate your user.</small>}
        </div>
      )}

      <div className="card">
        <h3>Tips</h3>
        <ul>
          <li>Connections auto-start on page load; login is automatic.</li>
          <li>Market directory and book update live via broadcast events.</li>
          <li>Use the Resync button in Market if you suspect missed updates.</li>
        </ul>
      </div>
    </div>
  )
}
