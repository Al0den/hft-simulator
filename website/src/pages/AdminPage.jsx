import React, { useState } from 'react'

export default function AdminPage({ isAdmin, addSymbol, removeSymbol, notifyError }) {
  const [sym, setSym] = useState('')
  const [tick, setTick] = useState('0.01')
  const [minQty, setMinQty] = useState('1')
  const [lot, setLot] = useState('1')
  const [status, setStatus] = useState('open')
  const [force, setForce] = useState(false)
  const [rmSym, setRmSym] = useState('')
  const [rmReason, setRmReason] = useState('ui')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  if (!isAdmin) {
    return (
      <div className="page"><div className="card"><h3>Admin</h3><div>Not authorized.</div></div></div>
    )
  }

  const onAdd = async (e) => {
    e.preventDefault()
    setBusy(true); setMsg('')
    try {
      const payload = { sym: sym.trim(), tick: tick.trim(), min_qty: minQty.trim(), lot: lot.trim(), status: status.trim() }
      if (force) payload.force = 'true'
      const r = await addSymbol(payload)
      setMsg('Added: ' + JSON.stringify(r.payload || r))
    } catch (e2) { setMsg(String(e2.message || e2)); try { notifyError && notifyError(e2?.message || e2) } catch {} } finally { setBusy(false) }
  }

  const onRemove = async (e) => {
    e.preventDefault()
    setBusy(true); setMsg('')
    try {
      const payload = { sym: rmSym.trim(), reason: rmReason.trim() }
      const r = await removeSymbol(payload)
      setMsg('Removed: ' + JSON.stringify(r.payload || r))
    } catch (e2) { setMsg(String(e2.message || e2)); try { notifyError && notifyError(e2?.message || e2) } catch {} } finally { setBusy(false) }
  }

  return (
    <div className="page">
      <div className="card">
        <div className="card-header"><h3>Admin — Symbols</h3></div>
        <form onSubmit={onAdd} className="row gap wrap">
          <label>Symbol <input value={sym} onChange={e=>setSym(e.target.value)} placeholder="AAPL"/></label>
          <label>Tick <input value={tick} onChange={e=>setTick(e.target.value)} placeholder="0.01"/></label>
          <label>Min Qty <input value={minQty} onChange={e=>setMinQty(e.target.value)} placeholder="1"/></label>
          <label>Lot <input value={lot} onChange={e=>setLot(e.target.value)} placeholder="1"/></label>
          <label>Status
            <select value={status} onChange={e=>setStatus(e.target.value)}>
              <option value="open">open</option>
              <option value="halted">halted</option>
            </select>
          </label>
          <label><input type="checkbox" checked={force} onChange={e=>setForce(e.target.checked)} /> Force</label>
          <button type="submit" disabled={busy || !sym}>Add/Update</button>
        </form>
      </div>

      <div className="card">
        <div className="card-header"><h3>Remove Symbol</h3></div>
        <form onSubmit={onRemove} className="row gap wrap">
          <label>Symbol <input value={rmSym} onChange={e=>setRmSym(e.target.value)} placeholder="AAPL"/></label>
          <label>Reason <input value={rmReason} onChange={e=>setRmReason(e.target.value)} placeholder="ui"/></label>
          <button type="submit" disabled={busy || !rmSym}>Remove</button>
        </form>
      </div>

      {msg && <div className="card"><div>{msg}</div></div>}
    </div>
  )
}
