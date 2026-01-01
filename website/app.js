const apiBaseInput = document.getElementById('apiBase');
const sessionInfo = document.getElementById('sessionInfo');
const symbolsOut = document.getElementById('symbolsOut');
const bookOut = document.getElementById('bookOut');
const ordersOut = document.getElementById('ordersOut');
const portfolioOut = document.getElementById('portfolioOut');
const mdOut = document.getElementById('mdOut');
const unicastOut = document.getElementById('unicastOut');

let sessionToken = null;
let mdSocket = null;
let unicastSocket = null;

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
}

async function loadSymbols() {
  const data = await api('/symbols');
  log(symbolsOut, data);
}

async function loadBook() {
  const sym = document.getElementById('bookSymbol').value.trim();
  if (!sym) return;
  const data = await api(`/book/${encodeURIComponent(sym)}`);
  log(bookOut, data);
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

function connectMd() {
  if (mdSocket) {
    mdSocket.close();
  }
  const filter = document.getElementById('mdSymbols').value.trim();
  const url = new URL(apiBase().replace('http', 'ws') + '/ws/md');
  if (filter) url.searchParams.set('symbols', filter);
  mdSocket = new WebSocket(url);
  mdSocket.onmessage = (evt) => log(mdOut, JSON.parse(evt.data));
  mdSocket.onclose = () => log(mdOut, { event: 'md socket closed' });
}

function connectUnicast() {
  if (!sessionToken) {
    alert('Login first');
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

// Wire up controls

document.getElementById('loginBtn').addEventListener('click', () => wrap(handleLogin));
document.getElementById('refreshSymbols').addEventListener('click', () => wrap(loadSymbols));
document.getElementById('loadBook').addEventListener('click', () => wrap(loadBook));
document.getElementById('submitOrder').addEventListener('click', () => wrap(placeOrder));
document.getElementById('refreshOrders').addEventListener('click', () => wrap(listOrders));
document.getElementById('cancelOrder').addEventListener('click', () => wrap(cancelOrder));
document.getElementById('loadPortfolio').addEventListener('click', () => wrap(loadPortfolio));
document.getElementById('connectMd').addEventListener('click', connectMd);
document.getElementById('connectUnicast').addEventListener('click', connectUnicast);

async function wrap(fn) {
  try {
    await fn();
  } catch (err) {
    alert(err.message || err);
  }
}
