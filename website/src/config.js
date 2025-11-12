// Runtime-resolved API base: force same-origin to avoid mixed content and cert mismatches.
// We intentionally ignore ENV/RUNTIME overrides (VITE_API_BASE, window.APP_API_BASE).

export function resolveUrl(path) {
  // Use relative path so fetch() hits same origin; cookies are sent automatically
  return path;
}

export function resolveWsUrl(path) {
  // WebSocket requires absolute URL; build from current origin with correct scheme
  const origin = (typeof window !== 'undefined' && window.location && window.location.origin)
    ? window.location.origin
    : 'http://localhost';
  const wsBase = origin.replace(/^http/i, 'ws'); // http->ws, https->wss
  return wsBase.replace(/\/$/, '') + path;
}

export const API_BASE_URL = '';
