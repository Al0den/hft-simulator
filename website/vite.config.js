import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig(() => {
  // Use VITE_API_BASE if provided, else default to bridge server on 8080
  const httpTarget = process.env.VITE_API_BASE || 'http://localhost:8080'
  const wsTarget = httpTarget.replace(/^http/i, 'ws')
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        '/auth': { target: httpTarget, changeOrigin: true },
        '/api': { target: httpTarget, changeOrigin: true },
        '/login': { target: httpTarget, changeOrigin: true },
        '/symbols': { target: httpTarget, changeOrigin: true },
        '/book': { target: httpTarget, changeOrigin: true },
        '/order.place': { target: httpTarget, changeOrigin: true },
        '/order.cancel': { target: httpTarget, changeOrigin: true },
        '/orders': { target: httpTarget, changeOrigin: true },
        '/order.history': { target: httpTarget, changeOrigin: true },
        '/portfolio': { target: httpTarget, changeOrigin: true },
        '/candles': { target: httpTarget, changeOrigin: true },
        '/admin': { target: httpTarget, changeOrigin: true },
        '/ws': { target: wsTarget, ws: true, changeOrigin: true },
      },
    },
  }
})
