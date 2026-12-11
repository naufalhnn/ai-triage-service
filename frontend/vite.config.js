import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev server proxies /api to the FastAPI backend so the app uses relative URLs everywhere.
// changeOrigin stays false: the backend's CSRF guard accepts a PATCH/POST whose
// Origin matches the Host it receives, so Host must stay the dev server's own
// (e.g. localhost:5173), not be rewritten to the backend's address.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: process.env.VITE_PROXY_TARGET || 'http://localhost:8000',
        changeOrigin: false,
      },
    },
  },
})
