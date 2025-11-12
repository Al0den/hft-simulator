// Lightweight connection logger with masking helpers

function nowTs() {
  try {
    const d = new Date();
    const pad = (n, w=2) => String(n).padStart(w, '0');
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(),3)}`;
  } catch (_) { return String(Date.now()); }
}

export function maskToken(tok) {
  const s = String(tok || '');
  if (!s) return '';
  if (s.length <= 8) return `${s[0]}***${s[s.length-1]}`;
  return `${s.slice(0,4)}***${s.slice(-4)}`;
}

export function fmtUrl(url) {
  try {
    const u = new URL(url);
    if (u.searchParams.has('token')) {
      const t = u.searchParams.get('token') || '';
      u.searchParams.set('token', maskToken(t));
    }
    return u.toString();
  } catch (_) {
    // Fallback simple masking
    return String(url).replace(/(token=)([^&]+)/i, (_, a, b) => a + maskToken(b));
  }
}

function baseLog(level, args) {
  const prefix = `[CONN ${nowTs()}]`;
  // eslint-disable-next-line no-console
  (console[level] || console.log).apply(console, [prefix, ...args]);
}

export const connLog = (...args) => baseLog('log', args);
export const connInfo = (...args) => baseLog('info', args);
export const connWarn = (...args) => baseLog('warn', args);
export const connError = (...args) => baseLog('error', args);

