import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  // Served at the root of a local name over plain http (http://cloud.local) by the gateway.
  base: '/',
  plugins: [vue()],
  resolve: {
    alias: { '@ui': fileURLToPath(new URL('../ui', import.meta.url)) },
    dedupe: ['vue'],
  },
  server: {
    fs: { allow: ['..'] },
    proxy: { '/auth': 'http://localhost:8401' },
  },
})
