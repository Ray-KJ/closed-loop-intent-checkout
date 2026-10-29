import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'CORE_PROXY_')
  const collectionTarget = process.env.CORE_PROXY_COLLECTION_TARGET || env.CORE_PROXY_COLLECTION_TARGET
  return {
    plugins: [react()],
    server: {
      port: 5173,
      strictPort: true,
      allowedHosts: ['frontend'],
      proxy: {
        ...(collectionTarget ? { '/api/intents/collect': {
          target: collectionTarget,
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        } } : {}),
        '/api': {
          target: process.env.CORE_PROXY_TARGET || env.CORE_PROXY_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})
