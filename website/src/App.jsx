import { useEffect, useMemo, useState } from 'react'
import './App.css'

const API_BASE = import.meta.env.VITE_API_BASE || ''

async function api(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    },
    ...options,
  })

  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    const message = detail?.detail || detail?.error || res.statusText
    throw new Error(message)
  }
  return res.json()
}

export default function App() {
  const [session, setSession] = useState(null)
  const [usernameInput, setUsernameInput] = useState('')
  const [symbols, setSymbols] = useState([])
  const [quotes, setQuotes] = useState([])
  const [orders, setOrders] = useState([])
  const [side, setSide] = useState('buy')
  const [symbol, setSymbol] = useState('AAPL')
  const [quantity, setQuantity] = useState(10)
  const [price, setPrice] = useState('100')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const loggedIn = Boolean(session)

  const fetchSession = async () => {
    try {
      const data = await api('/api/session')
      setSession(data)
      setError('')
    } catch {
      setSession(null)
    }
  }

  const fetchSymbols = async () => {
    try {
      const data = await api('/api/symbols')
      setSymbols(data.symbols || [])
      if (!symbol && data.symbols?.length) {
        setSymbol(data.symbols[0].symbol)
      }
    } catch (err) {
      setError(err.message)
    }
  }

  const fetchQuotes = async () => {
    try {
      const data = await api('/api/quotes')
      setQuotes(data.quotes || [])
    } catch (err) {
      setError(err.message)
    }
  }

  const fetchOrders = async () => {
    if (!loggedIn) return
    try {
      const data = await api('/api/orders')
      setOrders(data.orders || [])
    } catch (err) {
      setError(err.message)
    }
  }

  useEffect(() => {
    fetchSession()
    fetchSymbols()
    fetchQuotes()
  }, [])

  useEffect(() => {
    if (!loggedIn) return
    const interval = setInterval(() => {
      fetchQuotes()
      fetchOrders()
    }, 6000)
    return () => clearInterval(interval)
  }, [loggedIn])

  const handleLogin = async (evt) => {
    evt.preventDefault()
    if (!usernameInput.trim()) {
      setError('Please provide a username')
      return
    }
    try {
      setBusy(true)
      const data = await api('/api/login', {
        method: 'POST',
        body: JSON.stringify({ username: usernameInput.trim() }),
      })
      setSession(data)
      setError('')
      setUsernameInput('')
      fetchSymbols()
      fetchQuotes()
      fetchOrders()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleLogout = async () => {
    try {
      await api('/api/logout', { method: 'POST' })
    } catch (err) {
      setError(err.message)
    }
    setSession(null)
    setOrders([])
  }

  const handlePlaceOrder = async (evt) => {
    evt.preventDefault()
    if (!loggedIn) {
      setError('Log in to place orders')
      return
    }
    try {
      setBusy(true)
      const data = await api('/api/order', {
        method: 'POST',
        body: JSON.stringify({
          symbol,
          side,
          quantity: Number(quantity),
          price: Number(price),
        }),
      })
      setOrders((prev) => [data.order, ...prev])
      setError('')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const handleCancel = async (id) => {
    try {
      setBusy(true)
      const data = await api(`/api/order/${id}`, { method: 'DELETE' })
      setOrders((prev) => prev.map((o) => (o.id === id ? data.order : o)))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const selectedQuote = useMemo(
    () => quotes.find((q) => q.symbol === symbol),
    [quotes, symbol],
  )

  return (
    <div className="app-shell">
      <header className="app-header">
        <div>
          <h1>HFT Simulator</h1>
          <p className="sub">Lightweight trading demo with session cookies.</p>
        </div>
        <div className="session-box">
          {loggedIn ? (
            <div>
              <div className="pill">Signed in as {session.username}</div>
              <button className="ghost" onClick={handleLogout} disabled={busy}>
                Log out
              </button>
            </div>
          ) : (
            <form className="login-form" onSubmit={handleLogin}>
              <input
                value={usernameInput}
                onChange={(e) => setUsernameInput(e.target.value)}
                placeholder="Username"
                autoComplete="username"
              />
              <button type="submit" disabled={busy}>Log in</button>
            </form>
          )}
        </div>
      </header>

      {error ? <div className="alert">{error}</div> : null}

      <main className="grid">
        <section className="panel">
          <div className="panel-head">
            <h2>Trade</h2>
            {selectedQuote ? (
              <span className="muted">Mid {selectedQuote.mid.toFixed(2)}</span>
            ) : null}
          </div>
          <form className="form" onSubmit={handlePlaceOrder}>
            <label>
              Symbol
              <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
                {symbols.map((s) => (
                  <option key={s.symbol} value={s.symbol}>
                    {s.symbol}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Side
              <div className="side-buttons">
                <button
                  type="button"
                  className={side === 'buy' ? 'primary' : 'ghost'}
                  onClick={() => setSide('buy')}
                  disabled={busy}
                >
                  Buy
                </button>
                <button
                  type="button"
                  className={side === 'sell' ? 'danger' : 'ghost'}
                  onClick={() => setSide('sell')}
                  disabled={busy}
                >
                  Sell
                </button>
              </div>
            </label>
            <label>
              Quantity
              <input
                type="number"
                min="1"
                value={quantity}
                onChange={(e) => setQuantity(e.target.value)}
              />
            </label>
            <label>
              Price
              <input
                type="number"
                step="0.01"
                min="0"
                value={price}
                onChange={(e) => setPrice(e.target.value)}
              />
            </label>
            <button type="submit" disabled={busy || !loggedIn}>Place order</button>
          </form>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>Quotes</h2>
            <button className="ghost" onClick={fetchQuotes} disabled={busy}>
              Refresh
            </button>
          </div>
          <div className="table">
            <div className="table-head">
              <span>Symbol</span>
              <span className="right">Bid</span>
              <span className="right">Ask</span>
              <span className="right">Mid</span>
            </div>
            {quotes.map((q) => (
              <div key={q.symbol} className="table-row">
                <span>{q.symbol}</span>
                <span className="right">{q.bid.toFixed(2)}</span>
                <span className="right">{q.ask.toFixed(2)}</span>
                <span className="right">{q.mid.toFixed(2)}</span>
              </div>
            ))}
          </div>
        </section>

        <section className="panel orders">
          <div className="panel-head">
            <h2>Your Orders</h2>
            <button className="ghost" onClick={fetchOrders} disabled={busy || !loggedIn}>
              Refresh
            </button>
          </div>
          {!loggedIn ? (
            <p className="muted">Log in to see your orders.</p>
          ) : orders.length === 0 ? (
            <p className="muted">No orders yet. Submit one from the Trade panel.</p>
          ) : (
            <div className="table">
              <div className="table-head">
                <span>ID</span>
                <span>Symbol</span>
                <span>Side</span>
                <span className="right">Qty</span>
                <span className="right">Price</span>
                <span>Status</span>
                <span className="right">Action</span>
              </div>
              {orders.map((o) => (
                <div key={o.id} className="table-row">
                  <span>#{o.id}</span>
                  <span>{o.symbol}</span>
                  <span className={o.side === 'buy' ? 'text-buy' : 'text-sell'}>{o.side}</span>
                  <span className="right">{o.quantity}</span>
                  <span className="right">{o.price.toFixed(2)}</span>
                  <span className="status-pill">{o.status}</span>
                  <span className="right">
                    <button
                      className="ghost"
                      onClick={() => handleCancel(o.id)}
                      disabled={busy || o.status === 'cancelled'}
                    >
                      Cancel
                    </button>
                  </span>
                </div>
              ))}
            </div>
          )}
        </section>
      </main>
    </div>
  )
}
