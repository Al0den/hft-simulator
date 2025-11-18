// Lightweight REST client for Market Bridge Server
// Endpoints:
//  POST /login
//  GET  /symbols
//  GET  /book/{sym}
//  POST /order.place
//  POST /order.cancel
//  GET  /orders
//  GET  /order.history
//  GET  /portfolio
//  GET  /candles

import { resolveUrl } from './config.js'

async function http(method, path, body, query) {
  const url = new URL(resolveUrl(path), window.location.origin)
  if (query && typeof query === 'object') {
    Object.entries(query).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, String(v))
    })
  }
  const res = await fetch(url.toString(), {
    method,
    headers: body ? { 'content-type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let detail = ''
    try { const e = await res.json(); detail = e?.error || JSON.stringify(e) } catch {}
    throw new Error(`HTTP ${res.status}: ${detail || res.statusText}`)
  }
  try { return await res.json() } catch { return {} }
}

export async function apiLogin() {
  return http('POST', '/login')
}

export async function apiSymbols() {
  return http('GET', '/symbols')
}

export async function apiBookGet(sym, depth = 10, side = 'both') {
  return http('GET', `/book/${encodeURIComponent(sym)}`, undefined, { depth, side })
}

export async function apiOrderPlace(payload) {
  return http('POST', '/order.place', payload)
}

export async function apiOrderCancel(payload) {
  return http('POST', '/order.cancel', payload)
}

export async function apiOrders() {
  return http('GET', '/orders')
}

export async function apiOrderHistory(query) {
  return http('GET', '/order.history', undefined, query)
}

export async function apiPortfolio() {
  return http('GET', '/portfolio')
}

export async function apiCandles(query) {
  // Expected keys: sym, interval_ms, since_ns, until_ns, limit, last_full_candle_seq
  return http('GET', '/candles', undefined, query)
}

export async function apiAdminSymbolsAdd(payload) {
  return http('POST', '/admin/symbols.add', payload)
}

export async function apiAdminSymbolsRemove(payload) {
  return http('POST', '/admin/symbols.remove', payload)
}

export async function apiAdminPortfolioAdd(payload) {
  return http('POST', '/admin/portfolio.add', payload)
}

export async function apiAdminCashAdd(payload) {
  return http('POST', '/admin/cash.add', payload)
}

export async function apiAdminPasskeyChallenge() {
  return http('POST', '/admin/passkey.challenge')
}

export async function apiAdminPasskeyVerify(payload) {
  return http('POST', '/admin/passkey.verify', payload)
}
