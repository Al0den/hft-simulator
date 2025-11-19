import { useEffect, useMemo, useRef, useState } from 'react'
import {
  CandlestickSeries,
  Chart,
  ChartCanvas,
  CrossHairCursor,
  EdgeIndicator,
  MouseCoordinateX,
  MouseCoordinateY,
  OHLCTooltip,
  XAxis,
  YAxis,
  discontinuousTimeScaleProviderBuilder,
} from 'react-financial-charts'

const baseMargin = { left: 48, right: 24, top: 16, bottom: 24 }

const formatY = (value) => {
  if (!Number.isFinite(value)) return '-'
  const abs = Math.abs(value)
  if (abs >= 1000) return value.toFixed(0)
  if (abs >= 10) return value.toFixed(2)
  if (abs >= 1) return value.toFixed(3)
  return value.toFixed(5)
}

const formatTime = (() => {
  const formatter = new Intl.DateTimeFormat(undefined, {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
  return (date) => (date instanceof Date && !Number.isNaN(date.getTime()) ? formatter.format(date) : '-')
})()

export default function Candles({ data = [], height = 360, dark = true, capacity }) {
  const containerRef = useRef(null)
  const [width, setWidth] = useState(0)

  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const resize = () => {
      const rect = el.getBoundingClientRect()
      setWidth(Math.max(50, Math.floor(rect.width)))
    }
    const ro = new ResizeObserver(resize)
    ro.observe(el)
    resize()
    return () => { ro.disconnect() }
  }, [])

  const normalized = useMemo(() => {
    const arr = Array.isArray(data) ? data : []
    const limit = Math.max(1, Math.floor(Number(capacity)) || arr.length || 1)
    return arr
      .map((c) => {
        const timeSec = Number(c.time)
        const open = Number(c.open)
        const high = Number(c.high)
        const low = Number(c.low)
        const close = Number(c.close)
        if (![timeSec, open, high, low, close].every(Number.isFinite)) return null
        return {
          ...c,
          date: new Date(timeSec * 1000),
          open,
          high,
          low,
          close,
        }
      })
      .filter(Boolean)
      .slice(-limit)
  }, [data, capacity])

  const scaleProvider = useMemo(
    () => discontinuousTimeScaleProviderBuilder().inputDateAccessor((d) => d.date),
    [],
  )

  const { data: chartData, xScale, xAccessor, displayXAccessor } = useMemo(
    () => scaleProvider(normalized),
    [normalized, scaleProvider],
  )

  const xExtents = useMemo(() => {
    if (!chartData.length) return []
    const visible = Math.max(1, Math.floor(Number(capacity)) || chartData.length)
    const startIdx = Math.max(0, chartData.length - visible)
    const start = chartData[startIdx]
    const end = chartData[chartData.length - 1]
    if (!start || !end) return []
    return [xAccessor(start), xAccessor(end)]
  }, [chartData, capacity, xAccessor])

  const hPx = Math.max(160, Math.floor(Number(height) || 360))
  const ratio = typeof window !== 'undefined' ? Math.max(1, window.devicePixelRatio || 1) : 1
  const ready = width > 0 && chartData.length > 0 && xExtents.length === 2
  const colors = dark
    ? {
        bg: '#060b12',
        text: '#d6e2f1',
        grid: '#1c283a',
        axis: '#2b3b53',
        up: '#2ecc71',
        down: '#e74c3c',
      }
    : {
        bg: '#ffffff',
        text: '#1d2433',
        grid: '#d9e2ef',
        axis: '#9ba9bf',
        up: '#2ecc71',
        down: '#e74c3c',
      }

  return (
    <div
      ref={containerRef}
      style={{
        width: '100%',
        height: hPx,
        background: colors.bg,
        borderRadius: 8,
        position: 'relative',
        border: `1px solid ${dark ? '#101827' : '#d6deeb'}`,
        overflow: 'hidden',
      }}
    >
      {ready ? (
        <ChartCanvas
          data={chartData}
          ratio={ratio}
          width={width}
          height={hPx}
          margin={baseMargin}
          seriesName="candles"
          xScale={xScale}
          xAccessor={xAccessor}
          displayXAccessor={displayXAccessor}
          xExtents={xExtents}
          clamp
          disablePan
          disableZoom
          disableInteraction={false}
          zoomMultiplier={1.2}
          style={{ background: colors.bg, maxWidth: '100%' }}
        >
          <Chart id={1} yExtents={(d) => [d.high, d.low]}>
            <XAxis
              stroke={colors.axis}
              tickStroke={colors.text}
              gridLinesStrokeStyle={colors.grid}
              showGridLines
            />
            <YAxis
              stroke={colors.axis}
              tickStroke={colors.text}
              ticks={5}
              gridLinesStrokeStyle={colors.grid}
              showGridLines
            />
            <CandlestickSeries
              fill={{ up: colors.up, down: colors.down }}
              stroke={{ up: colors.up, down: colors.down }}
              wickStroke={{ up: colors.up, down: colors.down }}
              widthRatio={0.8}
            />
            <MouseCoordinateX
              displayFormat={formatTime}
              fill={dark ? '#131c2b' : '#f5f7fb'}
              stroke={colors.axis}
            />
            <MouseCoordinateY
              displayFormat={formatY}
              fill={dark ? '#131c2b' : '#f5f7fb'}
              stroke={colors.axis}
            />
            <EdgeIndicator
              itemType="last"
              orient="right"
              edgeAt="right"
              yAccessor={(d) => d.close}
              lineStroke={colors.axis}
              fill={(d) => (d.close >= d.open ? colors.up : colors.down)}
              displayFormat={formatY}
            />
            <OHLCTooltip
              origin={[-14, 0]}
              textFill={colors.text}
              labelFill={colors.text}
              displayTexts={{ o: 'O', h: 'H', l: 'L', c: 'C' }}
            />
            <CrossHairCursor stroke={colors.axis} />
          </Chart>
        </ChartCanvas>
      ) : (
        <div
          style={{
            color: colors.text,
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 14,
            opacity: 0.7,
          }}
        >
          {width <= 0 ? 'Sizing chart…' : 'Waiting for candles…'}
        </div>
      )}
    </div>
  )
}
