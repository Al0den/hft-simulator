// Runtime-resolved API base.
// Precedence: window.APP_API_BASE (runtime override) -> VITE_API_BASE (build-time) -> window.location.origin.

const normalizeBase = (base) => (base || '').replace(/\/$/, '');

const runtimeBase = typeof window !== 'undefined' && window.APP_API_BASE ? window.APP_API_BASE : '';
const envBase = typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_BASE ? import.meta.env.VITE_API_BASE : '';
const fallbackBase = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'http://localhost';

function getBase() {
  return normalizeBase(runtimeBase || envBase || fallbackBase);
}

export function resolveUrl(path) {
  // Always return an absolute URL so the app can talk to gateways on a different port/host.
  return new URL(path, getBase()).toString();
}

export function resolveWsUrl(path) {
  // Derive WS URL from the HTTP base, preserving host/port and upgrading the scheme.
  const base = getBase().replace(/^http/i, 'ws'); // http->ws, https->wss
  return new URL(path, base).toString();
}

export const API_BASE_URL = getBase();
