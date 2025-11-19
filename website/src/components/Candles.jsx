import { useEffect, useRef } from 'react'

// Minimal, dependency-free candlestick renderer using Canvas2D.
// Expects `data` as [{ time: seconds, open, high, low, close }].
export default function Candles({ data = [], height = 320, dark = true, capacity, intervalSec }) {
  const wrapRef = useRef(null)
  const canvasRef = useRef(null)
  const sizeRef = useRef({ w: 0, h: 0 })

  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    // Create canvas once
    let canvas = canvasRef.current
    if (!canvas) {
      canvas = document.createElement('canvas')
      canvasRef.current = canvas
      wrap.appendChild(canvas)
    }

    const ctx = canvas.getContext('2d')
    const dpr = Math.max(1, window.devicePixelRatio || 1)

    const resize = () => {
      const rect = wrap.getBoundingClientRect()
      const w = Math.max(50, Math.floor(rect.width))
      const h = Math.max(100, Math.floor(height))
      sizeRef.current = { w, h }
      canvas.style.width = `${w}px`
      canvas.style.height = `${h}px`
      canvas.width = Math.floor(w * dpr)
      canvas.height = Math.floor(h * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      draw()
    }

    const ro = new ResizeObserver(resize)
    ro.observe(wrap)
    resize()

    return () => {
      ro.disconnect()
    }

    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height])

  useEffect(() => {
    draw()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, dark, capacity, intervalSec])

  const draw = () => {
    const canvas = canvasRef.current
    const wrap = wrapRef.current
    if (!canvas || !wrap) return
    const ctx = canvas.getContext('2d')
    const { w, h } = sizeRef.current

    // Background
    ctx.fillStyle = dark ? '#0b0f14' : '#ffffff'
    ctx.fillRect(0, 0, w, h)

    // Early exit
    const arr = Array.isArray(data) ? [...data] : []
    if (!arr.length) return
    arr.sort((a,b)=>Number(a.time)-Number(b.time))

    // Padding and colors
    const padL = 36, padR = 8, padT = 8, padB = 18
    const innerW = Math.max(1, w - padL - padR)
    const innerH = Math.max(1, h - padT - padB)
    const up = '#2ecc71', down = '#e74c3c'
    const axis = dark ? '#1b2636' : '#ddd'
    const grid = dark ? '#142034' : '#eee'
    const text = dark ? '#d6e2f1' : '#333'

    // Compute price scale
    let minP = Infinity, maxP = -Infinity
    for (const c of arr) {
      const lo = Number(c.low), hi = Number(c.high)
      if (Number.isFinite(lo)) minP = Math.min(minP, lo)
      if (Number.isFinite(hi)) maxP = Math.max(maxP, hi)
    }
    if (!Number.isFinite(minP) || !Number.isFinite(maxP)) return
    if (minP === maxP) { minP -= 1; maxP += 1 }
    // Add 10% headroom above candles
    const range = Math.max(1e-9, maxP - minP)
    const maxPadded = maxP + range * 0.10
    const yFor = (p) => padT + (maxPadded - p) * (innerH / (maxPadded - minP))

    // Grid lines (5)
    ctx.strokeStyle = grid
    ctx.lineWidth = 1
    ctx.beginPath()
    for (let i = 0; i <= 4; i++) {
      const y = padT + (innerH * i) / 4
      ctx.moveTo(padL, y + 0.5)
      ctx.lineTo(padL + innerW, y + 0.5)
    }
    ctx.stroke()

    // Y axis labels
    ctx.fillStyle = text
    ctx.font = '11px system-ui, -apple-system, Segoe UI, Roboto, Arial'
    ctx.textAlign = 'right'
    ctx.textBaseline = 'middle'
    for (let i = 0; i <= 4; i++) {
      const val = maxPadded - ((maxPadded - minP) * i) / 4
      const y = padT + (innerH * i) / 4
      ctx.fillText(String(Math.round(val * 100) / 100), padL - 6, y)
    }

    // X scale with fixed capacity and right alignment
    const n = arr.length
    const cap = Math.max(1, Number(capacity) || n)
    const step = innerW / cap
    const candleW = Math.max(1, Math.floor(step * 0.6))

    // Draw candles
    // Determine slot index function
    let slotIndexFor
    if (Number(intervalSec) > 0) {
      const tf = Number(intervalSec)
      const last = arr[n - 1]
      const lastStart = Number(last?.time) || 0
      slotIndexFor = (t) => {
        const dt = Math.max(0, Math.floor((lastStart - Number(t)) / tf))
        // Rightmost index is cap-1 for lastStart
        return cap - 1 - dt
      }
    } else {
      // Fallback: pack contiguously but right-aligned
      const offset = cap - n
      slotIndexFor = (_t, i) => offset + i
    }

    for (let i = 0; i < n; i++) {
      const c = arr[i]
      const o = Number(c.open), hi = Number(c.high), lo = Number(c.low), cl = Number(c.close)
      if (![o, hi, lo, cl].every(Number.isFinite)) continue
      const idx = slotIndexFor(c.time, i)
      if (!Number.isFinite(idx) || idx < 0 || idx >= cap) continue // draw nothing for out-of-window buckets
      const x = padL + idx * step + step / 2
      const yO = yFor(o)
      const yC = yFor(cl)
      const yH = yFor(hi)
      const yL = yFor(lo)
      const color = cl >= o ? up : down

      // Wick
      ctx.strokeStyle = color
      ctx.beginPath()
      ctx.moveTo(x, yH)
      ctx.lineTo(x, yL)
      ctx.stroke()

      // Body
      const top = Math.min(yO, yC)
      const bot = Math.max(yO, yC)
      const bw = candleW
      const bx = Math.round(x - bw / 2)
      const by = Math.round(top)
      const bh = Math.max(1, Math.round(bot - top))
      ctx.fillStyle = color
      ctx.fillRect(bx, by, bw, bh)
    }

    // Axes
    ctx.strokeStyle = axis
    ctx.beginPath()
    ctx.moveTo(padL - 0.5, padT)
    ctx.lineTo(padL - 0.5, padT + innerH)
    ctx.moveTo(padL, padT + innerH + 0.5)
    ctx.lineTo(padL + innerW, padT + innerH + 0.5)
    ctx.stroke()
  }

  return <div ref={wrapRef} style={{ width: '100%', height }} />
}
