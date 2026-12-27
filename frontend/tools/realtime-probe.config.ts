// Opt-in localhost-only verification against the existing deployed backend.
import { defineConfig } from 'vite'
import process from 'node:process'

export default defineConfig({
  server: {
    host: '127.0.0.1', port: 4187, strictPort: true,
    proxy: { '/api': { target: process.env.CC_PROBE_API_ORIGIN, changeOrigin: true } },
  },
})
