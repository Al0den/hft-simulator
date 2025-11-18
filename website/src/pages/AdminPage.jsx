import React, { useMemo, useState } from 'react'

export default function AdminPage({ isAdmin, addSymbol, removeSymbol, addPortfolio, grantLiquidity, notifyError }) {
  const [sym, setSym] = useState('')
  const [tick, setTick] = useState('0.01')
  const [minQty, setMinQty] = useState('1')
  const [lot, setLot] = useState('1')
  const [status, setStatus] = useState('open')
  const [force, setForce] = useState(false)
  const [rmSym, setRmSym] = useState('')
  const [rmReason, setRmReason] = useState('ui')
  const [pfUser, setPfUser] = useState('')
  const [pfSym, setPfSym] = useState('')
  const [pfQty, setPfQty] = useState('1')
  const [liqUser, setLiqUser] = useState('')
  const [liqAmt, setLiqAmt] = useState('1000')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const pfCanSubmit = useMemo(() => {
    const qtyVal = Number(pfQty)
    const hasTarget = pfUser.trim().length > 0
    return !busy && pfSym.trim().length > 0 && qtyVal > 0 && hasTarget
  }, [pfUser, pfSym, pfQty, busy])

  const liqCanSubmit = useMemo(() => {
    const userTrim = liqUser.trim()
    const amtVal = Number(liqAmt)
    return !busy && userTrim.length > 0 && Number.isFinite(amtVal) && amtVal !== 0
  }, [liqUser, liqAmt, busy])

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

  const onPortfolioAdd = async (e) => {
    e.preventDefault()
    setBusy(true); setMsg('')
    try {
      const payload = { sym: pfSym.trim(), qty: Number(pfQty) || 0 }
      const userTrim = pfUser.trim()
      if (!payload.sym) throw new Error('Symbol is required')
      if (!payload.qty || payload.qty <= 0) throw new Error('Quantity must be > 0')
      if (!userTrim) throw new Error('User ID is required')
      payload.user = userTrim
      const r = await addPortfolio(payload)
      setMsg('Portfolio updated: ' + JSON.stringify(r.payload || r))
    } catch (e2) { setMsg(String(e2.message || e2)); try { notifyError && notifyError(e2?.message || e2) } catch {} } finally { setBusy(false) }
  }

  const normalizeAmountToSubunits = (amtStr) => {
    const trimmed = (amtStr ?? '').trim()
    if (!trimmed) throw new Error('Amount is required')
    if (!/^[-+]?(?:\d+|\d*\.\d{1,2})$/.test(trimmed)) throw new Error('Amount must be a number with up to 2 decimals')
    const sign = trimmed.startsWith('-') ? -1 : 1
    const unsigned = trimmed.replace(/^[-+]/, '')
    const parts = unsigned.split('.')
    const dollars = Number(parts[0] || '0')
    if (!Number.isFinite(dollars)) throw new Error('Amount invalid')
    const centsPart = parts[1] ? parts[1].padEnd(2, '0') : '00'
    const cents = Number(centsPart)
    if (!Number.isFinite(cents)) throw new Error('Amount invalid')
    const subunits = sign * (dollars * 100 + cents)
    if (!Number.isFinite(subunits)) throw new Error('Amount invalid')
    return String(subunits)
  }

  const onGrantLiquidity = async (e) => {
    e.preventDefault()
    setBusy(true); setMsg('')
    try {
      const payload = {}
      const userTrim = liqUser.trim()
      if (!userTrim) throw new Error('User ID is required')
      payload.user = userTrim
      payload.amount_subunits = normalizeAmountToSubunits(liqAmt)
      const r = await grantLiquidity(payload)
      setMsg('Cash granted: ' + JSON.stringify(r.payload || r))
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

      <div className="card">
        <div className="card-header"><h3>Grant Holdings</h3></div>
        <form onSubmit={onPortfolioAdd} className="row gap wrap">
          <label>User ID <input value={pfUser} onChange={e=>setPfUser(e.target.value)} placeholder="u_1001" /></label>
          <label>Symbol <input value={pfSym} onChange={e=>setPfSym(e.target.value)} placeholder="AAPL" /></label>
          <label>Quantity <input value={pfQty} onChange={e=>setPfQty(e.target.value)} placeholder="10" /></label>
          <button type="submit" disabled={!pfCanSubmit}>Add to Portfolio</button>
        </form>
        <small>Provide the user id (e.g., u_1001) that should receive the shares.</small>
      </div>

      <div className="card">
        <div className="card-header"><h3>Grant Liquidity</h3></div>
        <form onSubmit={onGrantLiquidity} className="row gap wrap">
          <label>User ID <input value={liqUser} onChange={e=>setLiqUser(e.target.value)} placeholder="u_900001" /></label>
          <label>Amount (USD) <input value={liqAmt} onChange={e=>setLiqAmt(e.target.value)} placeholder="1000" /></label>
          <button type="submit" disabled={!liqCanSubmit}>Grant Cash</button>
        </form>
        <small>Adds cash to the selected account (positive grants, negative removes). Amount supports cents (e.g., 100.50).</small>
      </div>

      {msg && <div className="card"><div>{msg}</div></div>}
    </div>
  )
}
