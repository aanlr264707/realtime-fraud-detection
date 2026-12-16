import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// The dashboard calls the alerts API under /api (REST and the live WebSocket).
// In development Vite forwards that to the API on :3000; in Docker, nginx does.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:3000', ws: true, rewrite: (path) => path.replace(/^\/api/, '') },
    },
  },
  test: { environment: 'node' },
})
