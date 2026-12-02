import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  // Served under /brain/ by the gateway.
  base: '/brain/',
  plugins: [vue()],
  resolve: {
    // The shared look (ui/) lives outside this app; its imports of vue resolve from here.
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
      '@ui': fileURLToPath(new URL('../ui', import.meta.url)),
    },
    dedupe: ['vue'],
  },
  build: {
    // The graph (sigma + graphology) is its own chunk, loaded when the graph is opened.
    chunkSizeWarningLimit: 700,
  },
  server: {
    fs: { allow: ['..'] },
    proxy: {
      '/auth': 'http://localhost:8000',
      '/brain/api': { target: 'http://localhost:8404', rewrite: p => p.replace(/^\/brain/, '') },
      '/brain/oauth': { target: 'http://localhost:8404', rewrite: p => p.replace(/^\/brain/, '') },
    },
  },
})
