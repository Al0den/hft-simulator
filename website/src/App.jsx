import { useEffect, useMemo, useRef, useState } from 'react'
import './index.css'
import { NavLink, Routes, Route, useLocation } from 'react-router-dom'
import { resolveWsUrl } from './config.js'
import { apiLogin, apiSymbols, apiBookGet, apiOrderPlace, apiOrderCancel, apiOrders, apiCandles, apiPortfolio, apiAdminSymbolsAdd, apiAdminSymbolsRemove, apiAdminPortfolioAdd, apiAdminCashAdd, apiAdminPasskeyChallenge, apiAdminPasskeyVerify } from './api.js'
import ConnectionPage from './pages/ConnectionPage.jsx'
import MarketPage from './pages/MarketPage.jsx'
import TradePage from './pages/TradePage.jsx'
import HoldingsPage from './pages/HoldingsPage.jsx'
import AdminPage from './pages/AdminPage.jsx'

function Dot({ ok }) {
  return <span style={{width:10,height:10,borderRadius:'50%',display:'inline-block',marginLeft:8,background: ok? '#2ecc71':'#e74c3c'}} />
}

function useMdStream(enabled) {
  const [connected, setConnected] = useState(false);
  const [messages, setMessages] = useState([]);
  const wsRef = useRef(null);
  const stopRef = useRef(false);
  const backoffRef = useRef(0);
  useEffect(() => {
    stopRef.current = false;
    if (!enabled) return;
    const connect = () => {
      const wsUrl = resolveWsUrl('/ws/md');
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      ws.onopen = () => { setConnected(true); backoffRef.current = 0; };
      const scheduleReconnect = () => {
        setConnected(false);
        if (stopRef.current) return;
        const base = 250 * Math.pow(2, Math.min(4, backoffRef.current));
        const jitter = Math.floor(Math.random() * 100);
        const delay = Math.min(5000, base + jitter);
        backoffRef.current += 1;
        setTimeout(() => { if (!stopRef.current) connect(); }, delay);
      };
      ws.onclose = scheduleReconnect;
      ws.onerror = scheduleReconnect;
      ws.onmessage = (ev) => {
        setMessages((prev) => (prev.length > 200 ? prev.slice(1) : prev).concat(ev.data));
      };
    };
    connect();
    return () => { stopRef.current = true; try { wsRef.current?.close(); } catch {} };
  }, [enabled]);
  return { connected, messages };
}

function useUnicastWs(session, user) {
  const [connected, setConnected] = useState(false);
  const [events, setEvents] = useState([]);
  const wsRef = useRef(null);
  const stopRef = useRef(false);
  const backoffRef = useRef(0);

  useEffect(() => {
    stopRef.current = false;
    if (!session && !user) return;
    const connect = () => {
      const params = new URLSearchParams();
      if (session) params.set('session', session);
      if (user) params.set('user', user);
      const wsUrl = resolveWsUrl(`/ws/unicast?${params.toString()}`);
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;
      ws.onopen = () => { setConnected(true); backoffRef.current = 0; };
      const scheduleReconnect = () => {
        setConnected(false);
        if (stopRef.current) return;
        const base = 250 * Math.pow(2, Math.min(4, backoffRef.current));
        const jitter = Math.floor(Math.random() * 100);
        const delay = Math.min(5000, base + jitter);
        backoffRef.current += 1;
        setTimeout(() => { if (!stopRef.current) connect(); }, delay);
      };
      ws.onclose = scheduleReconnect;
      ws.onerror = scheduleReconnect;
      ws.onmessage = (ev) => {
        setEvents((prev) => (prev.length > 200 ? prev.slice(1) : prev).concat(ev.data));
      };
    };
    connect();
    return () => { stopRef.current = true; try { wsRef.current?.close(); } catch {} };
  }, [session, user]);

  return { connected, events };
}

const resolveCandleLimit = (value, fallbackLimit) => {
  const parsed = Number(value);
  let base;
  if (Number.isFinite(parsed) && parsed > 0) {
    base = Math.max(1, Math.floor(parsed));
  } else {
    const fallback = Number(fallbackLimit);
    if (Number.isFinite(fallback) && fallback > 0) {
      base = Math.max(1, Math.floor(fallback / 2));
    } else {
      base = 50;
    }
  }
  return Math.max(1, Math.min(1000, Math.floor(base * 2)));
};

export default function App() {
  const location = useLocation();
  // Toast notifications
  const [toasts, setToasts] = useState([]);
  const nextToastId = useRef(1);
  const dismissToast = (id) => setToasts(prev => prev.filter(t => t.id !== id));
  const notifyError = (msg) => {
    const id = nextToastId.current++;
    const text = String(msg || 'Request failed');
    setToasts(prev => prev.concat({ id, type: 'error', text }));
    setTimeout(() => dismissToast(id), 5000);
  };
  const [session, setSession] = useState('');
  const [gwIsAdmin, setGwIsAdmin] = useState(false);
  const [mdEnabled, setMdEnabled] = useState(true);
  const md = useMdStream(mdEnabled);
  const [unicastEnabled, setUnicastEnabled] = useState(false);
  const [user, setUser] = useState('');
  const [passkeyEnabled, setPasskeyEnabled] = useState(false);
  const [passkeyBusy, setPasskeyBusy] = useState(false);
  const [passkeyMsg, setPasskeyMsg] = useState('');
  const unicast = useUnicastWs(unicastEnabled ? session : '', unicastEnabled ? user : '');
  const [symbols, setSymbols] = useState([]);
  const [dirSeq, setDirSeq] = useState(0);
  const [selectedSym, setSelectedSym] = useState('');
  const [depth, setDepth] = useState(10);
  const [book, setBook] = useState({ bids: [], asks: [], sym: '', seq: 0, snap: '' });
  const bookStateRef = useRef({}); // sym -> { seq, bids: Map(price->qty), asks: Map(price->qty) }
  const [orders, setOrders] = useState([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [portfolio, setPortfolio] = useState({ cash_subunits: 0, reserved_cash_subunits: 0, positions: [] });

  const [side, setSide] = useState('buy');
  const [price, setPrice] = useState('');
  const [qty, setQty] = useState(1);
  const [tif, setTif] = useState('GTC');
  const [cancelOid, setCancelOid] = useState('');

  // No gateway handshake; direct login happens below

  // Enable unicast once logged in; MD is always on
  useEffect(() => {
    if (user && session) setUnicastEnabled(true);
  }, [user, session]);

  // Auto-login on mount
  const autoLoginRef = useRef(false);
  useEffect(() => {
    if (!autoLoginRef.current) {
      autoLoginRef.current = true;
      (async () => { try { await doLogin(); } catch (_) {} })();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (symbols.length && !symbols.find(s => s.sym === selectedSym)) {
      setSelectedSym(symbols[0]?.sym || '');
    }
  }, [symbols]);

  useEffect(() => {
    if (!user) {
      setPortfolio({ cash_subunits: 0, reserved_cash_subunits: 0, positions: [] });
      return;
    }
    (async () => { try { await refreshPortfolio({ quiet: true, force: true }); } catch (_) {} })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  // When symbol changes and CMD connected & authed, fetch a fresh snapshot to seed state
  useEffect(() => {
    (async () => {
      if (!selectedSym || !user) return;
      try {
        const p = await apiBookGet(selectedSym, Number(depth)||20, 'both');
        const bids = new Map((p.bids || []).map(([pp,qq])=>[String(pp), Number(qq)]));
        const asks = new Map((p.asks || []).map(([pp,qq])=>[String(pp), Number(qq)]));
        bookStateRef.current[p.sym] = { seq: Number(p.seq || 0), bids, asks, snap: p.snapshot_id || '' };
        setBook({ bids: p.bids || [], asks: p.asks || [], sym: p.sym, seq: Number(p.seq||0), snap: p.snapshot_id || '' });
        // Seed initial candles
        try { await refreshCandles(p.sym); } catch (_) {}
      } catch (_) {}
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedSym, user]);

  const doLogin = async () => {
    setBusy(true); setErr(''); setGwIsAdmin(false); setPasskeyEnabled(false); setPasskeyMsg('');
    try {
      const r = await apiLogin();
      const u = r.user || r.session || '';
      setUser(u);
      setSession(r.session || '');
      setGwIsAdmin(Boolean(r.is_admin));
      setPasskeyEnabled(Boolean(r.passkey_enabled));
      try { await refreshSymbols(); } catch (_) {}
      try { await refreshCandles(selectedSym || (symbols[0]?.sym || '')); } catch (_) {}
      try { await refreshOrdersQuiet(); } catch (_) {}
      try { await refreshPortfolio({ quiet: true, force: true }); } catch (_) {}
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  // Heartbeat removed (not available on bridge server)

  const refreshSymbols = async () => {
    setBusy(true); setErr('');
    try {
      const r = await apiSymbols();
      const arr = (r.symbols || []).map(o => ({
        sym: o.sym, tick: o.tick, min_qty: o.min_qty, lot: o.lot, status: o.status
      }));
      setSymbols(arr);
      const ds = Number(r.dir_seq || 0);
      if (ds) setDirSeq(ds);
      if (!selectedSym && arr.length) setSelectedSym(arr[0].sym);
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  const refreshBook = async (symOverride) => {
    const sym = symOverride || selectedSym;
    if (!sym || !user) return;
    setBusy(true); setErr('');
    try {
      const p = await apiBookGet(sym, Number(depth)||10, 'both');
      // seed local state too
      const bids = new Map((p.bids || []).map(([pp,qq])=>[String(pp), Number(qq)]));
      const asks = new Map((p.asks || []).map(([pp,qq])=>[String(pp), Number(qq)]));
      bookStateRef.current[p.sym] = { seq: Number(p.seq || 0), bids, asks, snap: p.snapshot_id || '' };
      setBook({ bids: p.bids || [], asks: p.asks || [], sym: p.sym, seq: Number(p.seq||0), snap: p.snapshot_id || '' });
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  const resyncAll = async () => {
    // One refresh: resync symbols snapshot and current book snapshot
    try {
      await refreshSymbols();
      const sym = selectedSym || (symbols[0]?.sym || '');
      if (sym) await refreshBook(sym);
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); }
  };

  const placeOrder = async (ev) => {
    ev.preventDefault();
    if (!selectedSym) return;
    setBusy(true); setErr('');
    try {
      const payload = { sym: selectedSym, side, type: 'limit', price, qty: Number(qty)||0, tif };
      const r = await apiOrderPlace(payload);
      await listOrders();
      if (r?.order_id) setCancelOid(r.order_id);
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  const adminAddSymbol = async (payload) => {
    return apiAdminSymbolsAdd(payload);
  };
  const adminRemoveSymbol = async (payload) => {
    return apiAdminSymbolsRemove(payload);
  };
  const adminAddPortfolio = async (payload) => {
    return apiAdminPortfolioAdd(payload);
  };
  const adminGrantLiquidity = async (payload) => {
    return apiAdminCashAdd(payload);
  };

  const computePasskeyProof = async (passkey, nonceB64) => {
    if (!(window.crypto && window.crypto.subtle)) throw new Error('WebCrypto unavailable');
    const enc = new TextEncoder();
    const key = await window.crypto.subtle.importKey('raw', enc.encode(passkey), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
    const nonceBytes = Uint8Array.from(atob(nonceB64), (c) => c.charCodeAt(0));
    const signature = await window.crypto.subtle.sign('HMAC', key, nonceBytes);
    const bytes = new Uint8Array(signature);
    let binary = '';
    bytes.forEach((b) => { binary += String.fromCharCode(b); });
    return btoa(binary);
  };

  const submitPasskey = async (passkey) => {
    setPasskeyBusy(true); setPasskeyMsg('');
    try {
      if (!passkey || !passkey.trim()) throw new Error('Passkey is required');
      const challenge = await apiAdminPasskeyChallenge();
      const proof = await computePasskeyProof(passkey.trim(), challenge.nonce);
      await apiAdminPasskeyVerify({ challenge_id: challenge.challenge_id, proof });
      setGwIsAdmin(true);
      setPasskeyMsg('Admin access granted.');
    } catch (e) {
      const message = String(e.message || e);
      setPasskeyMsg(message);
      notifyError(message);
    } finally {
      setPasskeyBusy(false);
    }
  };

  const cancelOrder = async () => {
    if (!cancelOid) return;
    setBusy(true); setErr('');
    try { await apiOrderCancel({ order_id: String(cancelOid) }); await listOrders(); }
    catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  // Quick actions for TradePage
  const cancelOrderById = async (oid) => {
    if (!oid) return;
    setBusy(true); setErr('');
    try { await apiOrderCancel({ order_id: String(oid) }); await listOrders(); }
    catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  // Background refresh without toggling global busy
  const refreshOrdersQuiet = async () => {
    try { const r = await apiOrders(); setOrders(r.orders || []); } catch (_) {}
  };

  const normalizePortfolio = (data = {}) => ({
    cash_subunits: Number(data.cash_subunits || 0),
    reserved_cash_subunits: Number(data.reserved_cash_subunits || 0),
    positions: Array.isArray(data.positions)
      ? data.positions.map((p) => ({ sym: p.sym, qty: Number(p.qty || 0), reserved_qty: Number(p.reserved_qty || 0) }))
      : [],
  });

  const refreshPortfolio = async (opts = {}) => {
    if (!user && !opts.force) return;
    try {
      const data = await apiPortfolio();
      setPortfolio(normalizePortfolio(data));
      return data;
    } catch (e) {
      if (!opts.quiet) notifyError(e?.message || e);
      throw e;
    }
  };

  const repeatOrderFrom = async (order) => {
    if (!order) return;
    setBusy(true); setErr('');
    try {
      const payload = {
        sym: order.sym,
        side: order.side,
        type: 'limit',
        price: order.price,
        qty: Number(order.qty) || 0,
        tif: order.tif || tif,
      };
      await apiOrderPlace(payload);
      await listOrders();
    } catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  const listOrders = async () => {
    setBusy(true); setErr('');
    try { const r = await apiOrders(); setOrders(r.orders || []); }
    catch (e) { setErr(String(e.message || e)); notifyError(e?.message || e); } finally { setBusy(false); }
  };

  const tradeLines = useMemo(() => {
    return md.messages.map((line) => {
      try { const o = JSON.parse(line); if (o.type==='event' && o.op==='trade.print') { const p=o.payload||{}; return `${p.sym||''} ${p.qty}@${p.price} ${p.side||''}`; } } catch {}
      return line;
    });
  }, [md.messages]);

  const formatCash = (subunits) => {
    const val = Number(subunits || 0) / 100;
    return val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };

  const availableCashSubunits = Number(portfolio.cash_subunits || 0) - Number(portfolio.reserved_cash_subunits || 0);

  // Watch CMD unicast events for order fills; refetch candles when filled
  useEffect(() => {
    if (!user || !unicast.events || unicast.events.length === 0) return;
    const line = unicast.events[unicast.events.length - 1];
    try {
      const o = JSON.parse(line);
      if (o?.op === 'portfolio.snapshot') {
        setPortfolio(normalizePortfolio(o.payload || {}));
        return;
      }
      if (o?.type === 'event' && o.op === 'order.update') {
        const p = o.payload || {};
        (async () => { try { await refreshOrdersQuiet(); } catch (_) {} })();
        if (p.status === 'filled') {
          (async () => { try { await refreshCandles(selectedSym); } catch (_) {} })();
        }
      }
    } catch {}
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [unicast.events]);

  // Candlesticks (OHLC) aggregation
  const [tf, setTf] = useState(5); // seconds per candle (resolution)
  const candlesRef = useRef({}); // sym -> Map(bucketSec -> {time,open,high,low,close,seq,completed,_start_ns,_end_ns})
  const [candleData, setCandleData] = useState([]);
  const candleCfgRef = useRef({
    interval_ms: 1000,
    depth: resolveCandleLimit(depth),
    firstStartNs: 0,
    lastFullSeq: 0,
    lastPartialEndNs: 0,
    sym: '',
  });
  const candlesReqGenRef = useRef(0); // bump to invalidate stale responses
  const lastFetchedEndNsRef = useRef(0); // avoid duplicate since-fetches for the same boundary

  // Fetch last `limit` candles each time (no client caching/merging)
  const refreshCandles = async (symOverride, _lastFullSeqHintIgnored = 0) => {
    const sym = symOverride || selectedSym;
    if (!sym || !user) return;
    try {
      const myGen = ++candlesReqGenRef.current;
      const interval_ms = Math.max(1, Math.floor(Number(tf) * 1000)) || 1000;
      const limit = resolveCandleLimit(depth);
      // Always request a full window of `limit` candles for initial/full refresh
      const resp = await apiCandles({ sym, interval_ms, limit });
      // Drop stale responses
      if (myGen !== candlesReqGenRef.current) return;
      const pl = resp || {};
      // Server may return helpful metadata even if there are no candles yet
      const srvIntervalMs = Number(pl.interval_ms ?? interval_ms) || interval_ms;
      const srvFirstStartNs = Number(pl.first_start_ns ?? pl.firstStartNs ?? 0) || 0;
      const srvLastPartialEndNs = Number(pl.last_partial_end_ns ?? pl.lastPartialEndNs ?? 0) || 0;
      const srvLastFullSeq = Number(pl.last_full_candle_seq ?? pl.lastFullCandleSeq ?? 0) || 0;
      const arr = Array.isArray(pl.candles) ? pl.candles : [];
      const out = arr.map(c => {
        try {
          const start_ns = Number(c.start_ns || 0);
          const end_ns = Number(c.end_ns || 0);
          const start = Math.floor(start_ns / 1_000_000_000);
          return {
            time: start,
            open: Number(c.open || 0),
            high: Number(c.high || 0),
            low: Number(c.low || 0),
            close: Number(c.close || 0),
            seq: Number(c.seq || 0),
            completed: !!c.completed,
            _start_ns: start_ns,
            _end_ns: end_ns,
          };
        } catch { return null; }
      }).filter(Boolean).slice(-limit);
      // Do not merge with prior state; rebuild window fresh each time
      const bySym = new Map();
      for (const c of out) bySym.set(Number(c.time), { ...c });
      // Keep only the most recent `limit` buckets
      const keys = Array.from(bySym.keys()).sort((a,b)=>a-b);
      const trimmed = keys.slice(-limit);
      const windowMap = new Map(trimmed.map(k => [k, bySym.get(k)]));
      candlesRef.current[sym] = windowMap;
      // Update candle config references (still useful for timers)
      const valuesArr = Array.from(windowMap.values());
      const first = valuesArr[0];
      const last = valuesArr[valuesArr.length - 1];
      const lastFull = [...valuesArr].reverse().find(c => c.completed);
      // Prefer server-provided metadata when candle array is empty to enable live updates via MD
      const anchorStartNs = srvFirstStartNs || candleCfgRef.current.firstStartNs || (first ? Number(first._start_ns || 0) : 0);
      candleCfgRef.current = {
        interval_ms: srvIntervalMs,
        depth: limit,
        firstStartNs: anchorStartNs,
        lastFullSeq: lastFull ? Number(lastFull.seq || 0) : (srvLastFullSeq || candleCfgRef.current.lastFullSeq || 0),
        lastPartialEndNs: last ? Number(last._end_ns || 0) : (srvLastPartialEndNs || candleCfgRef.current.lastPartialEndNs || 0),
        sym,
      };
      // reset since-fetch guard for new baseline
      lastFetchedEndNsRef.current = 0;
      if (sym === selectedSym) setCandleData(valuesArr);
    } catch (_) { /* ignore */ }
  };

  // Refresh orders when navigating to Trade page
  useEffect(() => {
    (async () => {
      if (!user) return;
      if (location.pathname.startsWith('/trade')) {
        try { await refreshOrdersQuiet(); } catch (_) {}
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname, user]);

  // Incremental fetch: get candles since the last full candle sequence and merge
  const refreshCandlesSince = async (symOverride) => {
    const sym = symOverride || selectedSym;
    if (!sym || !user) return;
    const lastSince = Number(candleCfgRef.current.lastFullSeq || 0) || 0;
    if (!lastSince) return; // need initial snapshot first
    try {
      const myGen = ++candlesReqGenRef.current;
      const interval_ms = Math.max(1, Math.floor(Number(tf) * 1000)) || 1000;
      const limit = resolveCandleLimit(depth);
      const resp = await apiCandles({ sym, interval_ms, limit, last_full_candle_seq: lastSince });
      if (myGen !== candlesReqGenRef.current) return; // stale
      const pl = resp || {};
      const srvIntervalMs = Number(pl.interval_ms ?? interval_ms) || interval_ms;
      const srvFirstStartNs = Number(pl.first_start_ns ?? pl.firstStartNs ?? 0) || 0;
      const srvLastPartialEndNs = Number(pl.last_partial_end_ns ?? pl.lastPartialEndNs ?? 0) || 0;
      const srvLastFullSeq = Number(pl.last_full_candle_seq ?? pl.lastFullCandleSeq ?? 0) || 0;
      const arr = Array.isArray(pl.candles) ? pl.candles : [];
      const incoming = arr.map(c => {
        try {
          const start_ns = Number(c.start_ns || 0);
          const end_ns = Number(c.end_ns || 0);
          const start = Math.floor(start_ns / 1_000_000_000);
          return {
            time: start,
            open: Number(c.open || 0),
            high: Number(c.high || 0),
            low: Number(c.low || 0),
            close: Number(c.close || 0),
            seq: Number(c.seq || 0),
            completed: !!c.completed,
            _start_ns: start_ns,
            _end_ns: end_ns,
          };
        } catch { return null; }
      }).filter(Boolean);

      // Merge into existing state window
      const bySym = candlesRef.current[sym] ? new Map(candlesRef.current[sym]) : new Map();
      for (const c of incoming) bySym.set(Number(c.time), { ...c });
      // Trim to depth
      const keys = Array.from(bySym.keys()).sort((a,b)=>a-b);
      const trimmed = keys.slice(-limit);
      const windowMap = new Map(trimmed.map(k => [k, bySym.get(k)]));
      candlesRef.current[sym] = windowMap;
      const valuesArr = Array.from(windowMap.values());
      const first = valuesArr[0];
      const last = valuesArr[valuesArr.length - 1];
      const lastFull = [...valuesArr].reverse().find(c => c.completed);
      const anchorStartNs = srvFirstStartNs || candleCfgRef.current.firstStartNs || (first ? Number(first._start_ns || 0) : 0);
      candleCfgRef.current = {
        interval_ms: srvIntervalMs,
        depth: limit,
        firstStartNs: anchorStartNs,
        lastFullSeq: lastFull ? Number(lastFull.seq || 0) : (srvLastFullSeq || candleCfgRef.current.lastFullSeq || 0),
        lastPartialEndNs: last ? Number(last._end_ns || 0) : (srvLastPartialEndNs || candleCfgRef.current.lastPartialEndNs || 0),
        sym,
      };
      if (sym === selectedSym) setCandleData(valuesArr);
    } catch (_) { /* ignore */ }
  };

  // Refresh candles when navigating to the Market page
  useEffect(() => {
    (async () => {
      if (!location.pathname.startsWith('/market')) return;
      try { await refreshCandles(selectedSym); } catch (_) {}
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  // Live partial updates from MD trade prints
  const pushTradeToCandles = (pl) => {
    try {
      const sym = pl?.sym;
      if (!sym) return;
      const cfg = candleCfgRef.current;
      const interval_ms = Math.max(1, Math.floor(Number(tf) * 1000)) || (cfg.interval_ms || 1000);
      const nsFrom = (o) => {
        const n = Number(
          o.ts_ns ?? o.time_ns ?? o.ts_unix_ns ?? o.trade_time_ns ?? o.timestamp_ns ?? 0
        );
        if (Number.isFinite(n) && n > 0) return n;
        const ms = Number(o.ts_ms ?? o.time_ms ?? o.ts ?? o.time ?? Date.now());
        return Math.floor(ms * 1_000_000);
      };
      const price = Number(pl.price);
      if (!Number.isFinite(price)) return;
      const ts_ns = nsFrom(pl);
      const bucketMs = interval_ms;
      const bucketNs = bucketMs * 1_000_000;
      const originNs = Number(cfg.firstStartNs || 0);
      let startNs;
      if (originNs > 0) {
        const offset = Math.max(0, ts_ns - originNs);
        const buckets = Math.floor(offset / bucketNs);
        startNs = originNs + buckets * bucketNs;
      } else {
        const tsMs = Math.floor(ts_ns / 1_000_000);
        const startMs = Math.floor(tsMs / bucketMs) * bucketMs;
        startNs = startMs * 1_000_000;
      }
      const endNs = startNs + bucketNs;
      const tSec = Math.floor(startNs / 1_000_000_000);
      const bySym = candlesRef.current[sym] || new Map();
      const cur = bySym.get(tSec) || {
        time: tSec,
        open: price,
        high: price,
        low: price,
        close: price,
        seq: 0,
        completed: false,
        _start_ns: startNs,
        _end_ns: endNs,
      };
      const next = {
        ...cur,
        high: Math.max(cur.high, price),
        low: Math.min(cur.low, price),
        close: price,
        // keep open
      };
      bySym.set(tSec, next);
      // trim to depth
      const limit = resolveCandleLimit(depth, cfg.depth || 0);
      const keys = Array.from(bySym.keys()).sort((a,b)=>a-b).slice(-limit);
      candlesRef.current[sym] = new Map(keys.map(k => [k, bySym.get(k)]));
      if (sym === selectedSym) setCandleData(Array.from(candlesRef.current[sym].values()));
      // Update rolling metadata if we extended the partial or still lack an anchor
      let nextCfg = cfg;
      let updated = false;
      if ((!cfg.firstStartNs || cfg.firstStartNs <= 0) && startNs > 0) {
        nextCfg = { ...nextCfg, firstStartNs: startNs };
        updated = true;
      }
      if (!cfg.lastPartialEndNs || endNs > cfg.lastPartialEndNs) {
        if (!updated) nextCfg = { ...nextCfg };
        nextCfg.lastPartialEndNs = endNs;
        updated = true;
      }
      if (updated) candleCfgRef.current = nextCfg;
    } catch {}
  };

  // When timeframe changes, reset aggregation for the selected symbol
  useEffect(() => {
    if (!selectedSym || !user) return;
    candlesRef.current[selectedSym] = new Map();
    lastFetchedEndNsRef.current = 0;
    candleCfgRef.current = {
      interval_ms: Math.max(1, Math.floor(Number(tf) * 1000)) || 1000,
      depth: resolveCandleLimit(depth, candleCfgRef.current.depth || 0),
      firstStartNs: 0,
      lastFullSeq: 0,
      lastPartialEndNs: 0,
      sym: selectedSym,
    };
    (async () => { try { await refreshCandles(selectedSym); } catch (_) {} })();
  }, [tf, selectedSym, depth, user]);

  // Helpers: apply book deltas from MD to local state and refresh UI if selected
  const applyBookDelta = async (pl) => {
    const sym = pl?.sym;
    if (!sym) return;
    const st = bookStateRef.current[sym];
    const prev = pl.prev_seq ?? 0;
    const snapId = pl.snapshot_id || '';
    // If no state, snapshot_id changed, or sequence gap, resync via snapshot
      if (!st || (st.seq !== 0 && prev !== st.seq) || (st && st.snap && snapId && snapId !== st.snap)) {
        try {
          if (!user) return; // wait until authed
          const snap = await apiBookGet(sym, 50, 'both');
          const bids = new Map((snap.bids || []).map(([p,q]) => [String(p), Number(q)]));
          const asks = new Map((snap.asks || []).map(([p,q]) => [String(p), Number(q)]));
          bookStateRef.current[sym] = { seq: Number(snap.seq || 0), bids, asks, snap: snap.snapshot_id || '' };
        } catch (e) { notifyError(e?.message || e); }
      }
    const cur = bookStateRef.current[sym] || { seq: 0, bids: new Map(), asks: new Map() };
    for (const [p, q] of (pl.bids_upsert || [])) cur.bids.set(String(p), Number(q));
    for (const [p, q] of (pl.asks_upsert || [])) cur.asks.set(String(p), Number(q));
    for (const p of (pl.bids_remove || [])) cur.bids.delete(String(p));
    for (const p of (pl.asks_remove || [])) cur.asks.delete(String(p));
    cur.seq = Number(pl.seq || (cur.seq+1));
    // Keep snapshot id in state when provided
    if (snapId) cur.snap = snapId;
    bookStateRef.current[sym] = cur;
    if (sym === selectedSym) {
      const bids = Array.from(cur.bids.entries()).map(([p,q])=>[p,q]).sort((a,b)=>parseFloat(b[0]) - parseFloat(a[0])).slice(0,20);
      const asks = Array.from(cur.asks.entries()).map(([p,q])=>[p,q]).sort((a,b)=>parseFloat(a[0]) - parseFloat(b[0])).slice(0,20);
      setBook({ bids, asks, sym, seq: cur.seq, snap: snapId || book.snap || '' });
    }
  };

  // Wire MD stream -> book updates + partial candle prediction
  useEffect(() => {
    if (!mdEnabled || md.messages.length === 0) return;
    const line = md.messages[md.messages.length - 1];
    try {
      const o = JSON.parse(line);
      if (o?.type === 'event' && o.op === 'book.delta') {
        applyBookDelta(o.payload || {});
      } else if (o?.type === 'event' && (o.op === 'TRANSACTION' || o.op === 'trade.print')) {
        const p = o.payload || {};
        // Only aggregate trades for currently tracked symbol(s)
        if (!p || !p.sym) return;
        // Push trade into partial candles; server will finalize on close
        pushTradeToCandles(p);
      } else if (o?.type === 'event' && o.op === 'symbols.dir.update') {
        const p = o.payload || {};
        const nextSeq = Number(p.dir_seq || 0);
        if (!nextSeq) return;
        if (dirSeq && nextSeq !== dirSeq + 1) {
          (async () => { try { await refreshSymbols(); } catch(_) {} })();
          return;
        }
        const change = p.change;
        const s = p.symbol || {};
        setSymbols(prev => {
          const list = [...prev];
          const ix = list.findIndex(x => x.sym === s.sym);
          if (change === 'remove') {
            if (ix >= 0) list.splice(ix,1);
          } else if (change === 'add') {
            const obj = { sym: s.sym, tick: s.tick, min_qty: s.min_qty, lot: s.lot, status: s.status };
            if (ix >= 0) list[ix] = obj; else list.push(obj);
          } else if (change === 'update') {
            if (ix >= 0) {
              const cur = list[ix];
              list[ix] = { ...cur, ...{ tick: s.tick||cur.tick, min_qty: s.min_qty||cur.min_qty, lot: s.lot||cur.lot, status: s.status||cur.status } };
            }
          }
          return list;
        });
        setDirSeq(nextSeq);
      }
    } catch {}
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [md.messages]);

  // On candle close, fetch new candles since last full using last_since
  useEffect(() => {
    const tickMs = 250;
    const id = setInterval(() => {
      try {
        const sym = selectedSym || candleCfgRef.current.sym;
        if (!sym || !user) return;
        const nowNs = Date.now() * 1_000_000;
        const endNs = Number(candleCfgRef.current.lastPartialEndNs || 0) || 0;
        if (endNs && nowNs >= endNs && endNs !== lastFetchedEndNsRef.current) {
          lastFetchedEndNsRef.current = endNs;
          (async () => { try { await refreshCandlesSince(sym); } catch (_) {} })();
        }
      } catch {}
    }, tickMs);
    return () => clearInterval(id);
  }, [tf, selectedSym, user]);

  // Debug candle logging removed

  return (
    <div className="app-shell">
      {/* Toasts */}
      <div className="toasts">
        {toasts.map(t => (
          <div key={t.id} className={`toast ${t.type}`}>
            <div>{t.text}</div>
            <div className="close" onClick={() => dismissToast(t.id)}>&times;</div>
          </div>
        ))}
      </div>
      <header className="topbar">
        <div className="brand">HFT Simulator</div>
        <nav className="nav">
          <NavLink to="/" end>Connection</NavLink>
          <NavLink to="/market">Market</NavLink>
          <NavLink to="/trade">Trade</NavLink>
          <NavLink to="/holdings">Holdings</NavLink>
          {gwIsAdmin && <NavLink to="/admin">Admin</NavLink>}
        </nav>
        <div className="meta">
          <a href="https://github.com/Al0den/hft-simulator" target="_blank" rel="noreferrer">GitHub Repo</a>
          <a href="https://github.com/Al0den" target="_blank" rel="noreferrer">@Al0den</a>
          {user && <span className="user">User: <strong>{user}</strong></span>}
          {user && (
            <span className="pill">Liquidity: <strong>${formatCash(availableCashSubunits)}</strong></span>
          )}
          <span className="pill"><Dot ok={unicast.connected}/> UNI</span>
          <span className="pill"><Dot ok={md.connected}/> MD</span>
        </div>
      </header>
      <main className="main">
        <Routes>
            <Route path="/" element={<ConnectionPage uni={unicast} md={md} user={user} err={err} isAdmin={gwIsAdmin} passkeyEnabled={passkeyEnabled} passkeyBusy={passkeyBusy} passkeyMsg={passkeyMsg} onSubmitPasskey={submitPasskey} />} />
          <Route path="/market" element={<MarketPage selectedSym={selectedSym} setSelectedSym={setSelectedSym} symbols={symbols} tf={tf} setTf={setTf} candleData={candleData} book={book} depth={depth} setDepth={setDepth} resyncAll={resyncAll} busy={busy} user={user} tradeLines={tradeLines} />} />
          <Route path="/trade" element={<TradePage selectedSym={selectedSym} setSelectedSym={setSelectedSym} symbols={symbols} side={side} setSide={setSide} price={price} setPrice={setPrice} qty={qty} setQty={setQty} tif={tif} setTif={setTif} placeOrder={placeOrder} listOrders={listOrders} cancelOid={cancelOid} setCancelOid={setCancelOid} cancelOrder={cancelOrder} cancelOrderById={cancelOrderById} repeatOrder={repeatOrderFrom} orders={orders} busy={busy} user={user} />} />
          <Route path="/holdings" element={<HoldingsPage portfolio={portfolio} formatCash={formatCash} />} />
          {gwIsAdmin && (
            <Route path="/admin" element={<AdminPage isAdmin={gwIsAdmin} addSymbol={adminAddSymbol} removeSymbol={adminRemoveSymbol} addPortfolio={adminAddPortfolio} grantLiquidity={adminGrantLiquidity} notifyError={notifyError} />} />
          )}
        </Routes>
      </main>
    </div>
  )
}
