import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The gateway owns the /api/<service>/ routing table.
const gateway = process.env.API_GATEWAY_URL || 'http://localhost:3000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: gateway, changeOrigin: true }
    }
  }
})
