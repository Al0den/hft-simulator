import React from 'react'

export default function TradePage({
  selectedSym,
  setSelectedSym,
  symbols,
  side,
  setSide,
  price,
  setPrice,
  qty,
  setQty,
  tif,
  setTif,
  placeOrder,
  listOrders,
  cancelOid,
  setCancelOid,
  cancelOrder,
  cancelOrderById,
  repeatOrder,
  orders,
  busy,
  user,
}) {
  return (
    <div className="page">
      <div className="card">
        <div className="card-header">
          <h3>Order Entry</h3>
        </div>
        <form onSubmit={placeOrder}>
          <div className="row gap wrap">
            <label>Symbol
              <select value={selectedSym} onChange={(e)=>setSelectedSym(e.target.value)}>
                {symbols.map(s => <option key={s.sym} value={s.sym}>{s.sym}</option>)}
              </select>
            </label>
            <label>Side
              <select value={side} onChange={(e)=>setSide(e.target.value)}>
                <option value="buy">Buy</option>
                <option value="sell">Sell</option>
              </select>
            </label>
            <label>Type
              <select value="limit" disabled><option value="limit">Limit</option></select>
            </label>
            <label>Price <input value={price} onChange={(e)=>setPrice(e.target.value)} placeholder="e.g. 186.50" /></label>
            <label>Qty <input type="number" value={qty} min={1} step={1} onChange={(e)=>setQty(e.target.value)} /></label>
            <label>TIF
              <select value={tif} onChange={(e)=>setTif(e.target.value)}>
                <option value="GTC">GTC</option>
                <option value="IOC">IOC</option>
                <option value="FOK">FOK</option>
              </select>
            </label>
            <button type="submit" disabled={busy || !user || !selectedSym}>Place Order</button>
          </div>
        </form>
      </div>

      <div className="card">
        <div className="card-header">
          <h3>My Orders</h3>
          <div className="row gap">
            <button onClick={listOrders} disabled={busy || !user}>Refresh</button>
            <label>Cancel OID <input value={cancelOid} onChange={(e)=>setCancelOid(e.target.value)} placeholder="order_id" /></label>
            <button onClick={cancelOrder} disabled={busy || !user || !cancelOid}>Cancel</button>
          </div>
        </div>
        <table className="table">
          <thead>
            <tr><th>OID</th><th>Sym</th><th>Side</th><th>Px</th><th>Qty</th><th>Filled</th><th>Remain</th><th>Status</th><th>Actions</th></tr>
          </thead>
        <tbody>
          {orders.map((o)=>{
            const filled = o.filled ?? o.filled_qty ?? 0;
            const remain = o.remain ?? o.remain_qty ?? ((o.qty != null && (o.filled ?? o.filled_qty) != null) ? (Number(o.qty) - Number(o.filled ?? o.filled_qty)) : '');
            const status = o.status || '';
            const canRepeat = status.toLowerCase() === 'filled';
            const canCancel = status.toLowerCase() !== 'filled' && status.toLowerCase() !== 'canceled';
            return (
              <tr key={o.order_id}>
                <td>{o.order_id}</td>
                <td>{o.sym}</td>
                <td className={o.side==='buy'?'side-buy':'side-sell'}>{o.side}</td>
                <td>{o.price}</td>
                <td>{o.qty}</td>
                <td>{filled}</td>
                <td>{remain}</td>
                <td>{status}</td>
                <td>
                  {canRepeat && (
                    <button onClick={() => repeatOrder && repeatOrder(o)} disabled={busy || !user}>Repeat</button>
                  )}
                  {canCancel && (
                    <button onClick={() => cancelOrderById ? cancelOrderById(o.order_id) : (setCancelOid(o.order_id), cancelOrder())} disabled={busy || !user} style={{marginLeft: 6}}>Cancel</button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
        </table>
      </div>
    </div>
  )
}
