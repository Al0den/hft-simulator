// Tick/decimals/subunit conversion helpers
// Symbol fields expected:
// - tick: string decimal (e.g., "0.01", "0.25", "1")
// - tick_decimals: integer >= 0
// - cash_subunits_per_tick: integer >= 1

// Parse a USD string to integer subunits (10^tickDecimals), without float error
export function usdToSubunits(usdStr, tickDecimals) {
  const dec = Math.max(0, Number(tickDecimals) || 0)
  const s = String(usdStr ?? '').trim()
  if (!s) return 0
  const negative = s.startsWith('-')
  const t = negative ? s.slice(1) : s
  const [whole = '0', fracRaw = ''] = t.split('.')
  const frac = (fracRaw + '0'.repeat(dec)).slice(0, dec)
  const digits = whole.replace(/\D/g, '')
  const subunits = Number(digits || '0') * 10 ** dec + Number(frac || '0')
  return negative ? -subunits : subunits
}

// Convert integer subunits to formatted USD string with tickDecimals places
export function subunitsToUsd(subunits, tickDecimals) {
  const dec = Math.max(0, Number(tickDecimals) || 0)
  const neg = Number(subunits) < 0
  const n = Math.abs(Number(subunits) || 0)
  const whole = Math.floor(n / 10 ** dec)
  const frac = String(n % 10 ** dec).padStart(dec, '0')
  return dec === 0 ? `${neg ? '-' : ''}${whole}` : `${neg ? '-' : ''}${whole}.${frac}`
}

// Compute ticks from a USD price string; rounds down to the nearest valid tick step
export function usdToTicks(usdStr, sym) {
  const dec = Math.max(0, Number(sym?.tick_decimals) || 0)
  const unitsPerTick = Math.max(1, Number(sym?.cash_subunits_per_tick) || 1)
  const sub = usdToSubunits(usdStr, dec)
  // floor toward -inf for negatives; use Math.trunc for toward 0 – we want floor
  const ticks = sub >= 0 ? Math.floor(sub / unitsPerTick) : Math.ceil(sub / unitsPerTick)
  return ticks
}

// Convert integer ticks to USD string
export function ticksToUsdString(ticks, sym) {
  const dec = Math.max(0, Number(sym?.tick_decimals) || 0)
  const unitsPerTick = Math.max(1, Number(sym?.cash_subunits_per_tick) || 1)
  const sub = Number(ticks || 0) * unitsPerTick
  return subunitsToUsd(sub, dec)
}

// Validate whether a USD string aligns exactly to ticks
export function isTickAligned(usdStr, sym) {
  const dec = Math.max(0, Number(sym?.tick_decimals) || 0)
  const unitsPerTick = Math.max(1, Number(sym?.cash_subunits_per_tick) || 1)
  const sub = usdToSubunits(usdStr, dec)
  return sub % unitsPerTick === 0
}

// Derive cash_subunits_per_tick if missing, based on tick and tick_decimals
export function deriveUnitsPerTick(tick, tickDecimals) {
  const dec = Math.max(0, Number(tickDecimals) || 0)
  const sub = usdToSubunits(String(tick ?? '0'), dec)
  return Math.max(1, Number(sub) || 1)
}

