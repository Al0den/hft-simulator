// Quantity alignment helpers based on directory fields
// min_qty: smallest allowed quantity
// lot: order quantity must be a multiple of lot

export function parseIntSafe(v, def = 0) {
  const n = Number(v)
  return Number.isFinite(n) ? Math.trunc(n) : def
}

export function isQtyAligned(qty, sym) {
  const q = parseIntSafe(qty)
  const lot = Math.max(1, parseIntSafe(sym?.lot, 1))
  const minQ = Math.max(1, parseIntSafe(sym?.min_qty, 1))
  if (q < minQ) return false
  return q % lot === 0
}

// Round down to the nearest valid lot multiple; ensure not below min_qty when q>0
export function normalizeQty(qty, sym) {
  const q0 = Math.max(0, parseIntSafe(qty))
  const lot = Math.max(1, parseIntSafe(sym?.lot, 1))
  const minQ = Math.max(1, parseIntSafe(sym?.min_qty, 1))
  if (q0 === 0) return 0
  const q = Math.floor(q0 / lot) * lot
  return q < minQ ? minQ : q
}

