import React, { useCallback, useEffect, useMemo, useRef, useState } from 'https://esm.sh/react@18.2.0';
import { createRoot } from 'https://esm.sh/react-dom@18.2.0/client';
import {
  HashRouter,
  Routes,
  Route,
  Link,
  Navigate,
  useNavigate,
  useLocation,
} from 'https://esm.sh/react-router-dom@6.22.3';

const GatewayContext = React.createContext(null);
const DEFAULT_SERVER = 'http://localhost:8080';

function GatewayProvider({ children }) {
  const [baseUrl, setBaseUrl] = useState(DEFAULT_SERVER);
  const [sessionToken, setSessionToken] = useState(null);
  const [sessionMeta, setSessionMeta] = useState(null);
  const [connectionState, setConnectionState] = useState('idle');
  const [connectionError, setConnectionError] = useState(null);
  const [logs, setLogs] = useState([]);
  const [latestEvent, setLatestEvent] = useState(null);
  const unicastRef = useRef(null);

  const log = useCallback((entry) => {
    setLogs((prev) => [{ ts: new Date().toISOString(), ...entry }, ...prev].slice(0, 200));
  }, []);

  const api = useCallback(
    async (path, options = {}) => {
      if (!sessionToken && path !== '/login') {
        throw new Error('Connect first to create a session.');
      }
      const headers = new Headers(options.headers || {});
      if (sessionToken) headers.set('X-Session', sessionToken);
      const resp = await fetch(`${baseUrl.replace(/\/$/, '')}${path}`, {
        ...options,
        headers,
      });
      const detail = await safeJson(resp);
      if (!resp.ok) {
        throw new Error(detail?.detail || resp.statusText);
      }
      return detail;
    },
    [baseUrl, sessionToken],
  );

  const connect = useCallback(
    async (targetBaseUrl) => {
      const normalized = (targetBaseUrl || baseUrl || '').replace(/\/$/, '');
      setBaseUrl(normalized || DEFAULT_SERVER);
      setConnectionState('connecting');
      setConnectionError(null);
      log({ level: 'info', message: `Connecting to ${normalized || DEFAULT_SERVER}…` });
      try {
        const resp = await fetch(`${normalized || DEFAULT_SERVER}/login`, { method: 'POST' });
        if (!resp.ok) {
          const detail = await safeJson(resp);
          throw new Error(detail?.detail || resp.statusText);
        }
        const data = await resp.json();
        setSessionToken(data.session);
        setSessionMeta({
          marketSession: data.market_session,
          user: data.user,
          baseUrl: normalized || DEFAULT_SERVER,
        });
        setConnectionState('connected');
        log({ level: 'success', message: 'Session established', data });
      } catch (err) {
        setConnectionState('error');
        setConnectionError(err.message || 'Unable to connect');
        log({ level: 'error', message: err.message || 'Unable to connect' });
        throw err;
      }
    },
    [baseUrl, log],
  );

  const openUnicast = useCallback(
    (token, targetBaseUrl) => {
      if (!token) return;
      if (unicastRef.current) {
        unicastRef.current.close();
      }
      const url = new URL((targetBaseUrl || baseUrl).replace('http', 'ws') + '/ws/unicast');
      url.searchParams.set('session', token);
      const ws = new WebSocket(url);
      unicastRef.current = ws;
      ws.onopen = () => log({ level: 'info', message: 'Unicast stream connected' });
      ws.onmessage = (evt) => {
        try {
          const parsed = JSON.parse(evt.data);
          setLatestEvent(parsed);
          log({ level: 'event', message: parsed.op || 'event', data: parsed });
        } catch (err) {
          log({ level: 'error', message: 'Failed to parse unicast event', data: evt.data });
        }
      };
      ws.onclose = () => log({ level: 'warn', message: 'Unicast stream closed' });
    },
    [baseUrl, log],
  );

  useEffect(() => {
    if (sessionToken) {
      openUnicast(sessionToken, baseUrl);
    }
  }, [sessionToken, baseUrl, openUnicast]);

  useEffect(() => {
    connect(baseUrl).catch(() => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const value = useMemo(
    () => ({
      baseUrl,
      setBaseUrl,
      sessionToken,
      sessionMeta,
      connectionState,
      connectionError,
      logs,
      latestEvent,
      api,
      connect,
    }),
    [baseUrl, sessionToken, sessionMeta, connectionState, connectionError, logs, latestEvent, api, connect],
  );

  return <GatewayContext.Provider value={value}>{children}</GatewayContext.Provider>;
}

function useGateway() {
  const ctx = React.useContext(GatewayContext);
  if (!ctx) throw new Error('useGateway must be used within GatewayProvider');
  return ctx;
}

function App() {
  return (
    <HashRouter>
      <GatewayProvider>
        <Layout />
      </GatewayProvider>
    </HashRouter>
  );
}

function Layout() {
  const { sessionToken, sessionMeta, connectionState } = useGateway();
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">HFT Simulator</div>
        <nav>
          <Link to="/" className="nav-link">
            Connection
          </Link>
          <Link to="/market" className={`nav-link ${!sessionToken ? 'disabled' : ''}`}>
            Market
          </Link>
        </nav>
        <div className="status-block">
          <div className={`badge ${connectionState}`}>{connectionState}</div>
          {sessionMeta && (
            <div className="session-meta">
              <div>Session: {sessionMeta.marketSession}</div>
              <div>User: {sessionMeta.user}</div>
            </div>
          )}
        </div>
      </aside>
      <main className="content">
        <Routes>
          <Route path="/" element={<ConnectionPage />} />
          <Route path="/market" element={<MarketPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}

function ConnectionPage() {
  const { baseUrl, setBaseUrl, sessionToken, connectionState, connectionError, sessionMeta, connect, logs } = useGateway();
  const [isSubmitting, setSubmitting] = useState(false);
  const handleSubmit = async (evt) => {
    evt.preventDefault();
    setSubmitting(true);
    try {
      await connect(baseUrl);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h1>Connect to gateway</h1>
          <p>Start a session and stream updates. The UI will auto-connect to the default gateway if reachable.</p>
        </div>
        <ConnectionBadge state={connectionState} />
      </div>
      <form className="connection-form" onSubmit={handleSubmit}>
        <label>
          Gateway URL
          <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="http://localhost:8080" />
        </label>
        <button type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Connecting…' : 'Connect'}
        </button>
      </form>
      {connectionError && <div className="alert danger">{connectionError}</div>}
      {sessionToken && sessionMeta && (
        <div className="session-card">
          <div className="pill success">Session ready</div>
          <div>Gateway session: {sessionToken}</div>
          <div>Market session: {sessionMeta.marketSession}</div>
          <div>User: {sessionMeta.user}</div>
        </div>
      )}
      <div className="logs">
        <div className="panel-subheader">Connection log</div>
        <div className="log-feed">
          {logs.map((entry, idx) => (
            <div key={idx} className={`log-entry ${entry.level || 'info'}`}>
              <div className="log-meta">{entry.ts}</div>
              <div className="log-message">{entry.message}</div>
              {entry.data && <pre>{JSON.stringify(entry.data, null, 2)}</pre>}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

function ConnectionBadge({ state }) {
  const color = state === 'connected' ? 'success' : state === 'error' ? 'danger' : 'idle';
  return <div className={`pill ${color}`}>{state}</div>;
}

function MarketPage() {
  const { sessionToken } = useGateway();
  const navigate = useNavigate();
  const location = useLocation();

  useEffect(() => {
    if (!sessionToken) {
      navigate('/', { state: { from: location }, replace: true });
    }
  }, [sessionToken, navigate, location]);

  if (!sessionToken) return null;
  return (
    <div className="market-grid">
      <MarketOverview />
      <OrderEntry />
      <OrderBookPanel />
      <OrdersPanel />
      <PortfolioPanel />
      <EventStream />
    </div>
  );
}

function useSymbols() {
  const { api, latestEvent } = useGateway();
  const [symbols, setSymbols] = useState([]);
  useEffect(() => {
    api('/symbols')
      .then((data) => {
        const list = Array.isArray(data) ? data : Array.isArray(data?.symbols) ? data.symbols : [];
        setSymbols(list);
      })
      .catch(() => setSymbols([]));
  }, [api]);

  useEffect(() => {
    if (latestEvent?.op === 'symbols.dir.update') {
      api('/symbols')
        .then((data) => {
          const list = Array.isArray(data) ? data : Array.isArray(data?.symbols) ? data.symbols : [];
          setSymbols(list);
        })
        .catch(() => {});
    }
  }, [latestEvent, api]);

  return symbols;
}

function MarketOverview() {
  const symbols = useSymbols();
  const [selected, setSelected] = useState(null);
  const [topOfBook, setTopOfBook] = useState(null);
  const { baseUrl } = useGateway();
  const bookSocket = useRef(null);

  useEffect(() => {
    if (symbols.length && !selected) {
      setSelected(symbols[0]);
    }
  }, [symbols, selected]);

  useEffect(() => {
    if (!selected) return;
    if (bookSocket.current) bookSocket.current.close();
    const url = new URL(baseUrl.replace('http', 'ws') + '/ws/md');
    url.searchParams.set('symbols', selected);
    const ws = new WebSocket(url);
    bookSocket.current = ws;
    ws.onmessage = (evt) => {
      const payload = JSON.parse(evt.data);
      const book = payload.book || payload;
      setTopOfBook({
        bids: Array.isArray(book.bids) ? book.bids : [],
        asks: Array.isArray(book.asks) ? book.asks : [],
        sym: selected,
      });
    };
    return () => ws.close();
  }, [selected, baseUrl]);

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Live symbols & book</h2>
          <p>Books stream automatically via WebSocket.</p>
        </div>
        <SymbolSelect symbols={symbols} value={selected} onChange={setSelected} />
      </div>
      {selected ? <TopOfBookDisplay top={topOfBook} /> : <div className="muted">No symbols available</div>}
    </div>
  );
}

function SymbolSelect({ symbols, value, onChange }) {
  return (
    <label className="symbol-select">
      Active symbol
      <select value={value || ''} onChange={(e) => onChange(e.target.value || null)} disabled={!symbols.length}>
        <option value="" disabled>
          Select a symbol
        </option>
        {symbols.map((sym) => (
          <option key={sym} value={sym}>
            {sym}
          </option>
        ))}
      </select>
    </label>
  );
}

function TopOfBookDisplay({ top }) {
  if (!top) return <div className="muted">Waiting for data…</div>;
  const bestBid = top?.bids?.[0];
  const bestAsk = top?.asks?.[0];
  return (
    <div className="top-of-book">
      <BookBadge label="Best Bid" level={bestBid} highlight="bid" />
      <BookBadge label="Best Ask" level={bestAsk} highlight="ask" />
    </div>
  );
}

function BookBadge({ label, level, highlight }) {
  const className = `pill ${highlight}`;
  if (!level) return <span className={className}>{label}: —</span>;
  const price = level[0] || level.price || '?';
  const qty = level[1] || level.qty || level.size || '?';
  return (
    <span className={className}>
      <strong>{label}</strong> {price} @ {qty}
    </span>
  );
}

function OrderEntry() {
  const symbols = useSymbols();
  const [form, setForm] = useState({ sym: '', side: 'buy', qty: 100, price: '', type: 'limit', tif: 'GTC' });
  const { api } = useGateway();
  const [status, setStatus] = useState(null);

  useEffect(() => {
    if (symbols.length && !form.sym) {
      setForm((f) => ({ ...f, sym: symbols[0] }));
    }
  }, [symbols, form.sym]);

  const handleSubmit = async (evt) => {
    evt.preventDefault();
    setStatus('Submitting…');
    try {
      const payload = { ...form, qty: Number(form.qty) };
      if (!payload.price) delete payload.price;
      const resp = await api('/orders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      setStatus(`Accepted: ${resp.order_id || 'order placed'}`);
    } catch (err) {
      setStatus(err.message || 'Unable to place order');
    }
  };

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Order entry</h2>
          <p>Submit limit or ATP orders directly to the market.</p>
        </div>
        {status && <div className="pill muted">{status}</div>}
      </div>
      <form className="order-form" onSubmit={handleSubmit}>
        <label>
          Symbol
          <select value={form.sym} onChange={(e) => setForm({ ...form, sym: e.target.value })}>
            {symbols.map((sym) => (
              <option key={sym} value={sym}>
                {sym}
              </option>
            ))}
          </select>
        </label>
        <label>
          Side
          <select value={form.side} onChange={(e) => setForm({ ...form, side: e.target.value })}>
            <option value="buy">Buy</option>
            <option value="sell">Sell</option>
          </select>
        </label>
        <label>
          Quantity
          <input type="number" value={form.qty} min="1" onChange={(e) => setForm({ ...form, qty: e.target.value })} />
        </label>
        <label>
          Type
          <select value={form.type} onChange={(e) => setForm({ ...form, type: e.target.value })}>
            <option value="limit">Limit</option>
            <option value="ATP">ATP (At-The-Price)</option>
          </select>
        </label>
        {form.type === 'limit' && (
          <label>
            Price
            <input type="text" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} />
          </label>
        )}
        <label>
          TIF
          <select value={form.tif} onChange={(e) => setForm({ ...form, tif: e.target.value })}>
            <option value="GTC">GTC</option>
            <option value="IOC">IOC</option>
            <option value="FOK">FOK</option>
          </select>
        </label>
        <button type="submit">Send order</button>
      </form>
    </div>
  );
}

function OrderBookPanel() {
  const symbols = useSymbols();
  const { baseUrl } = useGateway();
  const [symbol, setSymbol] = useState(null);
  const [book, setBook] = useState({ bids: [], asks: [] });
  const wsRef = useRef(null);

  useEffect(() => {
    if (symbols.length && !symbol) setSymbol(symbols[0]);
  }, [symbols, symbol]);

  useEffect(() => {
    if (!symbol) return;
    if (wsRef.current) wsRef.current.close();
    const url = new URL(baseUrl.replace('http', 'ws') + '/ws/md');
    url.searchParams.set('symbols', symbol);
    const ws = new WebSocket(url);
    wsRef.current = ws;
    ws.onmessage = (evt) => {
      const payload = JSON.parse(evt.data);
      const incoming = payload.book || payload;
      setBook({
        sym: symbol,
        bids: Array.isArray(incoming.bids) ? incoming.bids : [],
        asks: Array.isArray(incoming.asks) ? incoming.asks : [],
      });
    };
    return () => ws.close();
  }, [symbol, baseUrl]);

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Order book</h2>
          <p>Live depth for the active symbol.</p>
        </div>
        <SymbolSelect symbols={symbols} value={symbol} onChange={setSymbol} />
      </div>
      {symbol ? <OrderBookTable book={book} /> : <div className="muted">No symbols available</div>}
    </div>
  );
}

function OrderBookTable({ book }) {
  const depth = Math.max(book?.bids?.length || 0, book?.asks?.length || 0);
  const rows = Array.from({ length: depth || 10 });
  return (
    <div className="book-table">
      <div className="book-head">
        <div>Ask Qty</div>
        <div>Ask Price</div>
        <div>Bid Price</div>
        <div>Bid Qty</div>
      </div>
      <div className="book-body">
        {rows.map((_, idx) => {
          const ask = book?.asks?.[idx];
          const bid = book?.bids?.[idx];
          return (
            <div key={idx} className="book-row">
              <div className="ask">{ask ? ask[1] : ''}</div>
              <div className="ask">{ask ? ask[0] : ''}</div>
              <div className="bid">{bid ? bid[0] : ''}</div>
              <div className="bid">{bid ? bid[1] : ''}</div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function OrdersPanel() {
  const { api, latestEvent } = useGateway();
  const [orders, setOrders] = useState([]);

  const refresh = useCallback(() => {
    api('/orders')
      .then((data) => setOrders(data?.orders || []))
      .catch(() => setOrders([]));
  }, [api]);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, [refresh]);

  useEffect(() => {
    if (!latestEvent) return;
    if (latestEvent.op === 'order.update' || latestEvent.op === 'trade') {
      refresh();
    }
  }, [latestEvent, refresh]);

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Orders</h2>
          <p>Live order status and completion ratios.</p>
        </div>
      </div>
      <div className="table">
        <div className="table-head">
          <div>Order ID</div>
          <div>Symbol</div>
          <div>Side</div>
          <div>Price</div>
          <div>Qty</div>
          <div>Filled</div>
          <div>Completion</div>
          <div>Status</div>
        </div>
        <div className="table-body">
          {orders.map((order) => {
            const completion = order.qty ? Math.min(1, (order.filled || 0) / order.qty) : 0;
            return (
              <div key={order.order_id} className="table-row">
                <div className="mono">{order.order_id}</div>
                <div>{order.sym}</div>
                <div className={order.side === 'buy' ? 'pill bid' : 'pill ask'}>{order.side}</div>
                <div>{order.price || '—'}</div>
                <div>{order.qty}</div>
                <div>{order.filled ?? 0}</div>
                <div>
                  <Progress value={completion} />
                </div>
                <div className={`pill ${statusClass(order.status)}`}>{order.status}</div>
              </div>
            );
          })}
          {!orders.length && <div className="muted">No live orders yet.</div>}
        </div>
      </div>
    </div>
  );
}

function statusClass(status) {
  if (status === 'filled') return 'success';
  if (status === 'cancelled') return 'danger';
  if (status === 'partially_filled') return 'bid';
  return 'idle';
}

function Progress({ value }) {
  const pct = Math.round((value || 0) * 100);
  return (
    <div className="progress">
      <div className="progress-bar" style={{ width: `${pct}%` }} />
      <span className="progress-label">{pct}%</span>
    </div>
  );
}

function PortfolioPanel() {
  const { api, latestEvent } = useGateway();
  const [portfolio, setPortfolio] = useState(null);

  const refresh = useCallback(() => {
    api('/portfolio')
      .then(setPortfolio)
      .catch(() => setPortfolio(null));
  }, [api]);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 4000);
    return () => clearInterval(id);
  }, [refresh]);

  useEffect(() => {
    if (!latestEvent) return;
    if (latestEvent.op === 'order.update' || latestEvent.op === 'trade') {
      refresh();
    }
  }, [latestEvent, refresh]);

  const positions = portfolio?.positions || [];
  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Portfolio</h2>
          <p>Auto-refreshing cash, reserves, and positions.</p>
        </div>
      </div>
      {portfolio ? (
        <div className="portfolio-grid">
          <div className="stat">
            <div className="label">Cash</div>
            <div className="value">{portfolio.cash_subunits}</div>
          </div>
          <div className="stat">
            <div className="label">Reserved cash</div>
            <div className="value">{portfolio.reserved_cash_subunits}</div>
          </div>
          <div className="positions">
            <div className="label">Positions</div>
            {positions.length ? (
              positions.map((pos) => (
                <div key={pos.sym} className="position-row">
                  <div>{pos.sym}</div>
                  <div>Qty: {pos.qty}</div>
                  <div>Reserved: {pos.reserved_qty}</div>
                </div>
              ))
            ) : (
              <div className="muted">No open positions yet.</div>
            )}
          </div>
        </div>
      ) : (
        <div className="muted">Loading portfolio…</div>
      )}
    </div>
  );
}

function EventStream() {
  const { logs, latestEvent } = useGateway();
  const [mdEvents, setMdEvents] = useState([]);
  const { baseUrl } = useGateway();
  const wsRef = useRef(null);

  useEffect(() => {
    const url = new URL(baseUrl.replace('http', 'ws') + '/ws/md');
    const ws = new WebSocket(url);
    wsRef.current = ws;
    ws.onmessage = (evt) => {
      try {
        const parsed = JSON.parse(evt.data);
        setMdEvents((prev) => [parsed, ...prev].slice(0, 100));
      } catch {}
    };
    return () => ws.close();
  }, [baseUrl]);

  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>Event stream</h2>
          <p>Latest market data and unicast events.</p>
        </div>
      </div>
      <div className="logs compact">
        <div className="panel-subheader">Unicast</div>
        <div className="log-feed">
          {latestEvent ? <pre>{JSON.stringify(latestEvent, null, 2)}</pre> : <div className="muted">Waiting…</div>}
        </div>
        <div className="panel-subheader">Market data</div>
        <div className="log-feed">
          {mdEvents.map((evt, idx) => (
            <pre key={idx}>{JSON.stringify(evt, null, 2)}</pre>
          ))}
        </div>
      </div>
    </div>
  );
}

async function safeJson(resp) {
  try {
    return await resp.json();
  } catch {
    return null;
  }
}

createRoot(document.getElementById('root')).render(<App />);
