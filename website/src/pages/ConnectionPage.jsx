import React from 'react'

export default function ConnectionPage({ uni, md, user, err }) {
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
