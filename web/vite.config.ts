import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Port 8000 is often taken by another local app; override with BACKEND_URL if needed.
const target = process.env.BACKEND_URL ?? 'http://127.0.0.1:8010'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: Number(process.env.WEB_PORT ?? 3010),
    strictPort: true, // fail clearly instead of silently jumping to another port
    proxy: { '/api': target, '/agent': target, '/health': target },
  },
})
