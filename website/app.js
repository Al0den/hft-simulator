const apiBaseInput = document.getElementById('apiBase');
const sessionInfo = document.getElementById('sessionInfo');
const symbolsOut = document.getElementById('symbolsOut');
const bookOut = document.getElementById('bookOut');
const ordersOut = document.getElementById('ordersOut');
const portfolioOut = document.getElementById('portfolioOut');
const mdOut = document.getElementById('mdOut');
const unicastOut = document.getElementById('unicastOut');
const bookSymbolSelect = document.getElementById('bookSymbol');
const connectionStatus = document.getElementById('connectionStatus');
const connectionLog = document.getElementById('connectionLog');
const retryConnectBtn = document.getElementById('retryConnect');
const mdStreamState = document.getElementById('mdStreamState');
const bookStreamState = document.getElementById('bookStreamState');
const topOfBook = document.getElementById('topOfBook');

let sessionToken = null;
let mdSocket = null;
let unicastSocket = null;
let bookSocket = null;
let currentSymbol = null;

const serverCandidates = ['http://localhost:8080'];

function apiBase() {
  return apiBaseInput.value.replace(/\/$/, '');
}

async function api(path, options = {}) {
  if (!sessionToken && path !== '/login') {
    throw new Error('Call /login first to get a session token');
  }
  const headers = options.headers || {};
  if (sessionToken) {
    headers['X-Session'] = sessionToken;
  }
  const resp = await fetch(`${apiBase()}${path}`, {
    ...options,
    headers,
  });
  if (!resp.ok) {
    const detail = await safeJson(resp);
    throw new Error(detail?.detail || resp.statusText);
  }
  return resp.json();
}

async function safeJson(resp) {
  try {
    return await resp.json();
  } catch (err) {
    return null;
  }
}

function log(target, data) {
  const ts = new Date().toISOString();
  target.textContent = `[${ts}]\n${JSON.stringify(data, null, 2)}\n\n` + target.textContent;
}

async function handleLogin() {
  const result = await api('/login', { method: 'POST' });
  sessionToken = result.session;
  sessionInfo.textContent = `Gateway session: ${result.session} (market: ${result.market_session}, user: ${result.user})`;
  setBadge(connectionStatus, 'Connected', 'success');
}

async function loadSymbols() {
  const data = await api('/symbols');
  log(symbolsOut, data);
  populateSymbols(data || []);
}

async function placeOrder() {
  const payload = {
    sym: document.getElementById('orderSymbol').value.trim(),
    side: document.getElementById('orderSide').value,
    qty: Number(document.getElementById('orderQty').value || 0),
    type: document.getElementById('orderType').value,
    price: document.getElementById('orderPrice').value.trim() || undefined,
    tif: document.getElementById('orderTif').value,
  };
  const data = await api('/orders', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  log(ordersOut, data);
}

async function listOrders() {
  const data = await api('/orders');
  log(ordersOut, data);
}

async function cancelOrder() {
  const target = document.getElementById('cancelOrderId').value.trim();
  if (!target) return;
  const payload = target.startsWith('c_')
    ? { client_order_id: target }
    : { order_id: target };
  const data = await api('/orders/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  log(ordersOut, data);
}

async function loadPortfolio() {
  const data = await api('/portfolio');
  log(portfolioOut, data);
}

function connectMd(filterSymbol) {
  if (mdSocket) {
    mdSocket.close();
  }
  const url = new URL(apiBase().replace('http', 'ws') + '/ws/md');
  if (filterSymbol) url.searchParams.set('symbols', filterSymbol);
  mdSocket = new WebSocket(url);
  mdSocket.onopen = () => setBadge(mdStreamState, 'Live', 'success');
  mdSocket.onmessage = (evt) => log(mdOut, JSON.parse(evt.data));
  mdSocket.onclose = () => setBadge(mdStreamState, 'Idle', 'idle');
}

function connectBookStream(symbol) {
  currentSymbol = symbol;
  if (!symbol) {
    setBadge(bookStreamState, 'Idle', 'idle');
    return;
  }
  if (bookSocket) {
    bookSocket.close();
  }
  const url = new URL(apiBase().replace('http', 'ws') + '/ws/md');
  url.searchParams.set('symbols', symbol);
  bookSocket = new WebSocket(url);
  bookSocket.onopen = () => setBadge(bookStreamState, `Streaming ${symbol}`, 'success');
  bookSocket.onmessage = (evt) => {
    const payload = JSON.parse(evt.data);
    renderBook(symbol, payload);
  };
  bookSocket.onclose = () => setBadge(bookStreamState, 'Idle', 'idle');
}

function connectUnicast() {
  if (!sessionToken) {
    return;
  }
  if (unicastSocket) {
    unicastSocket.close();
  }
  const url = new URL(apiBase().replace('http', 'ws') + '/ws/unicast');
  url.searchParams.set('session', sessionToken);
  unicastSocket = new WebSocket(url);
  unicastSocket.onmessage = (evt) => log(unicastOut, JSON.parse(evt.data));
  unicastSocket.onclose = () => log(unicastOut, { event: 'unicast socket closed' });
}

function renderBook(symbol, payload) {
  log(bookOut, payload);
  const book = payload.book || payload;
  if (!book || !Array.isArray(book.bids) || !Array.isArray(book.asks)) {
    topOfBook.innerHTML = `<span class="pill muted">Waiting for book data for ${symbol}…</span>`;
    return;
  }
  const bestBid = book.bids[0];
  const bestAsk = book.asks[0];
  topOfBook.innerHTML = '';
  topOfBook.append(createPill('Bid', bestBid));
  topOfBook.append(createPill('Ask', bestAsk));
}

function createPill(label, level) {
  const pill = document.createElement('span');
  pill.className = 'pill';
  if (!level) {
    pill.textContent = `${label}: —`;
    return pill;
  }
  pill.innerHTML = `<strong>${label}</strong> ${level[0] || level.price || '?'} @ ${level[1] || level.qty || level.size || '?'} `;
  return pill;
}

function populateSymbols(symbols) {
  bookSymbolSelect.innerHTML = '';
  if (!symbols.length) {
    const opt = document.createElement('option');
    opt.textContent = 'No symbols available';
    bookSymbolSelect.append(opt);
    bookSymbolSelect.disabled = true;
    return;
  }
  bookSymbolSelect.disabled = false;
  for (const sym of symbols) {
    const opt = document.createElement('option');
    opt.value = sym;
    opt.textContent = sym;
    bookSymbolSelect.append(opt);
  }
  connectBookStream(symbols[0]);
}

async function autoConnect() {
  setBadge(connectionStatus, 'Connecting…', 'idle');
  log(connectionLog, { event: 'starting discovery', candidates: serverCandidates });
  for (const candidate of serverCandidates) {
    apiBaseInput.value = candidate;
    setBadge(connectionStatus, `Trying ${candidate}`, 'idle');
    try {
      await handleLogin();
      log(connectionLog, { event: 'connected', server: candidate });
      connectMd();
      connectUnicast();
      await loadSymbols();
      return;
    } catch (err) {
      log(connectionLog, { event: 'failed', server: candidate, error: err.message });
    }
  }
  setBadge(connectionStatus, 'Unable to reach any server', 'danger');
  sessionInfo.textContent = 'Connection failed. Retry or update the server list.';
}

function setBadge(el, text, state) {
  el.textContent = text;
  el.classList.remove('success', 'danger', 'idle', 'muted');
  if (state) el.classList.add(state);
}

// Wire up controls

document.getElementById('submitOrder').addEventListener('click', () => wrap(placeOrder));
document.getElementById('refreshOrders').addEventListener('click', () => wrap(listOrders));
document.getElementById('cancelOrder').addEventListener('click', () => wrap(cancelOrder));
document.getElementById('loadPortfolio').addEventListener('click', () => wrap(loadPortfolio));
bookSymbolSelect.addEventListener('change', (evt) => connectBookStream(evt.target.value));
retryConnectBtn.addEventListener('click', () => wrap(autoConnect));

wrap(autoConnect);

async function wrap(fn) {
  try {
    await fn();
  } catch (err) {
    alert(err.message || err);
  }
}
