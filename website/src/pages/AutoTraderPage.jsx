import React, { useEffect, useMemo, useRef, useState } from 'react'
import { usdToTicks, ticksToUsdString } from '../utils/tick.js'

export default function AutoTraderPage({
  // Connection/user
  cmd,
  user,
  // Market state
  symbols,
  selectedSym,
  setSelectedSym,
  candleData,
  book,
  // Controlled Auto settings
  enabled,
  setEnabled,
  strategy,
  setStrategy,
  qty,
  setQty,
  intervalMs,
  setIntervalMs,
  limitOffsetTicks,
  setLimitOffsetTicks,
  breakoutLookback,
  setBreakoutLookback,
}) {
  const strategies = [
    { key: 'momentum_atp', name: 'Momentum (ATP)', desc: 'Buys if last candle is green, sells if red (ATP, IOC).', uses: 'ATP' },
    { key: 'mean_rev_limit', name: 'Mean Reversion (Limit)', desc: 'Places passive limit near mid, alternating side.', uses: 'limit' },
    { key: 'breakout_atp', name: 'Breakout (ATP)', desc: 'If price breaks the recent high/low, trades in that direction.', uses: 'ATP' },
  ]

  const [strategyMsg, setStrategyMsg] = useState('')

  // Helpers
  const symMeta = useMemo(() => symbols.find(s => s.sym === selectedSym) || null, [symbols, selectedSym])
  const dec = Math.max(0, Number(symMeta?.tick_decimals) || 0)

  const lastCandle = useMemo(() => {
    const arr = Array.isArray(candleData) ? candleData : []
    return arr.length ? arr[arr.length - 1] : null
  }, [candleData])

  const midPx = useMemo(() => {
    try {
      const bestBid = (book?.bids?.length ? Number(book.bids[0][0]) : NaN)
      const bestAsk = (book?.asks?.length ? Number(book.asks[0][0]) : NaN)
      if (Number.isFinite(bestBid) && Number.isFinite(bestAsk)) {
        return Math.floor((bestBid + bestAsk) / 2)
      }
    } catch (_) {}
    return null
  }, [book])

  // Strategy evaluators return an order payload or null
  const evalStrategy = () => {
    if (!selectedSym || !symMeta) { setStrategyMsg('No symbol selected.'); return null }
    if (!user) { setStrategyMsg('Not logged in.'); return null }

    try {
      if (strategy === 'momentum_atp') {
        if (!lastCandle) { setStrategyMsg('No candles yet.'); return null }
        const dir = Number(lastCandle.close) - Number(lastCandle.open)
        if (dir === 0) { setStrategyMsg('Flat candle; skipping.'); return null }
        const side = dir > 0 ? 'buy' : 'sell'
        const p = { sym: selectedSym, side, qty: Math.max(1, Number(qty)||1), tif: 'IOC', type: 'ATP' }
        setStrategyMsg(`Momentum ${side.toUpperCase()} ATP (IOC)`)
        return p
      }
      if (strategy === 'mean_rev_limit') {
        if (midPx == null) { setStrategyMsg('No mid price; need book.'); return null }
        const offset = Math.max(0, Number(limitOffsetTicks)||0)
        const now = Date.now()
        const side = (Math.floor(now / (Number(intervalMs)||5000)) % 2 === 0) ? 'buy' : 'sell'
        const priceTicks = side === 'buy' ? midPx - offset : midPx + offset
        const p = {
          sym: selectedSym,
          side,
          qty: Math.max(1, Number(qty)||1),
          tif: 'IOC',
          type: 'limit',
          price_ticks: priceTicks,
          price: ticksToUsdString(priceTicks, symMeta),
        }
        setStrategyMsg(`MeanRev ${side.toUpperCase()} @ ${ticksToUsdString(priceTicks, symMeta)}`)
        return p
      }
      if (strategy === 'breakout_atp') {
        const look = Math.max(2, Number(breakoutLookback)||5)
        const arr = Array.isArray(candleData) ? candleData : []
        if (arr.length < look) { setStrategyMsg('Not enough candles yet.'); return null }
        const window = arr.slice(-look)
        const highs = window.map(c => Number(c.high))
        const lows = window.map(c => Number(c.low))
        const last = window[window.length - 1]
        const brokeHigh = Number(last.close) >= Math.max(...highs)
        const brokeLow = Number(last.close) <= Math.min(...lows)
        if (!brokeHigh && !brokeLow) { setStrategyMsg('No breakout.'); return null }
        const side = brokeHigh ? 'buy' : 'sell'
        const p = { sym: selectedSym, side, qty: Math.max(1, Number(qty)||1), tif: 'IOC', type: 'ATP' }
        setStrategyMsg(`Breakout ${side.toUpperCase()} ATP (IOC)`)        
        return p
      }
    } catch (e) { setStrategyMsg(String(e?.message || e)); }
    return null
  }

  return (
    <div className="page">
      <div className="card">
        <div className="card-header">
          <h3>Automatic Trader</h3>
        </div>
        <div className="row gap wrap">
          <label>Symbol
            <select value={selectedSym} onChange={(e)=>setSelectedSym(e.target.value)}>
              {symbols.map(s => <option key={s.sym} value={s.sym}>{s.sym}</option>)}
            </select>
          </label>
          <label>Strategy
            <select value={strategy} onChange={(e)=>setStrategy(e.target.value)}>
              {strategies.map(s => <option key={s.key} value={s.key}>{s.name}</option>)}
            </select>
          </label>
          <label>Qty <input type="number" min={1} step={1} value={qty} onChange={(e)=>setQty(Number(e.target.value)||1)} /></label>
          <label>Interval (ms) <input type="number" min={500} step={500} value={intervalMs} onChange={(e)=>setIntervalMs(Number(e.target.value)||5000)} /></label>
          {strategy === 'mean_rev_limit' && (
            <label>Offset (ticks) <input type="number" min={0} step={1} value={limitOffsetTicks} onChange={(e)=>setLimitOffsetTicks(Number(e.target.value)||0)} /></label>
          )}
          {strategy === 'breakout_atp' && (
            <label>Lookback (candles) <input type="number" min={2} step={1} value={breakoutLookback} onChange={(e)=>setBreakoutLookback(Number(e.target.value)||5)} /></label>
          )}
          <div style={{display:'inline-flex', gap:8}}>
            <button onClick={()=>setEnabled(true)} disabled={enabled || !user || !cmd?.connected} style={{ background:'#0f2418', borderColor:'#1f6f3a', color:'#bdf5cf' }}>ON</button>
            <button onClick={()=>setEnabled(false)} disabled={!enabled} style={{ background:'#2a0f12', borderColor:'#5b1e23', color:'#ffd6d9' }}>OFF</button>
          </div>
        </div>
        <div style={{marginTop:8, opacity:0.8}}>
          <div><strong>Status:</strong> {enabled ? 'Running' : 'Stopped'}</div>
          <div><strong>Info:</strong> {strategyMsg || strategies.find(s=>s.key===strategy)?.desc}</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h4>Strategies</h4>
        </div>
        <ul>
          {strategies.map(s => (
            <li key={s.key}><strong>{s.name}:</strong> {s.desc}</li>
          ))}
        </ul>
      </div>
    </div>
  )
}
