import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Dev-only: accept any tunnel host (ngrok, localtunnel, cloudflared).
    // Vite otherwise refuses non-localhost Host headers as an XSS defence.
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        ws: true,
        rewrite: p => p.replace(/^\/api/, ''),
      },
    },
  }
})
