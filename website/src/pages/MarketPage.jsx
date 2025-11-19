import React from 'react'
import Candles from '../components/Candles.jsx'

export default function MarketPage({
  selectedSym,
  setSelectedSym,
  symbols,
  tf,
  setTf,
  candleData,
  book,
  depth,
  setDepth,
  resyncAll,
  busy,
  user,
  tradeLines = [],
}) {
  const numericDepth = Math.max(1, Math.floor(Number(depth) || 1));
  const candleCapacity = Math.min(1000, numericDepth * 2);

  return (
    <div className="page">
      <div className="card">
        <div className="card-header">
          <h3>Market — {selectedSym || '-'}</h3>
          <div className="row gap">
            <button onClick={resyncAll} disabled={busy || !user}>Resync</button>
            <select value={selectedSym} onChange={(e)=>setSelectedSym(e.target.value)}>
              {symbols.map(s => <option key={s.sym} value={s.sym}>{s.sym} ({s.status})</option>)}
            </select>
            <label>Depth <input type="number" value={depth} min={1} max={50} onChange={(e)=>setDepth(Math.max(1, Math.min(50, Number(e.target.value)||0)))} /></label>
            <label>TF
              <select value={tf} onChange={(e)=>setTf(Number(e.target.value))}>
                <option value={1}>1s</option>
                <option value={5}>5s</option>
                <option value={15}>15s</option>
                <option value={60}>1m</option>
              </select>
            </label>
          </div>
        </div>
        <Candles data={candleData} height={360} dark capacity={candleCapacity} />
      </div>

      <div className="card">
        <h3>Order Book</h3>
        <div className="book">
          <div>
            <h4>Asks</h4>
            <table><thead><tr><th>Price</th><th>Qty</th></tr></thead><tbody>
              {(book.asks||[]).map((row,i)=>(<tr key={`a${i}`}><td className="side-sell">{row[0]}</td><td style={{textAlign:'right'}}>{row[1]}</td></tr>))}
            </tbody></table>
          </div>
          <div>
            <h4>Bids</h4>
            <table><thead><tr><th>Price</th><th>Qty</th></tr></thead><tbody>
              {(book.bids||[]).map((row,i)=>(<tr key={`b${i}`}><td className="side-buy">{row[0]}</td><td style={{textAlign:'right'}}>{row[1]}</td></tr>))}
            </tbody></table>
          </div>
        </div>
      </div>

      <div className="card">
        <h3>Recent Trades</h3>
        <div style={{fontSize:12, maxHeight:220, overflow:'auto', borderTop:'1px dashed #1b2636', paddingTop:8}}>{[...(tradeLines || [])].reverse().map((t, i) => (
          <div key={i}>{t}</div>
        ))}</div>
      </div>
    </div>
  )
}
