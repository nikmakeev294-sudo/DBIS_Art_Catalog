import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const proxy = {
    '/api': {
      target: env.API_TARGET || 'http://127.0.0.1:8000',
      changeOrigin: true,
    },
  }
  const server = { host: '127.0.0.1', port: 5173, strictPort: true, proxy }
  return { plugins: [react()], server, preview: server }
})
