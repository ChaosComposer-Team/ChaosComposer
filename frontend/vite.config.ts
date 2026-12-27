import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  test: { maxWorkers: 2 },
  server: {
    proxy: { '/api': 'http://127.0.0.1:7071' },
  },
})
