import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// What external modules take from this server as they open, at /ui/: the look (tpcloud.css) and the
// bar (bar.js). Both are a line that names the real file, which has a hash in its name: the line is
// never cached and the file always is (the gateway's `caching`), so a new look shows at once.
const stubs = {
  name: 'stubs',
  enforce: 'post',
  generateBundle(_, bundle) {
    const named = ext => Object.values(bundle).find(f => f.fileName.endsWith(ext)).fileName
    this.emitFile({ type: 'asset', fileName: 'tpcloud.css', source: `@import "./${named('.css')}";\n` })
    this.emitFile({ type: 'asset', fileName: 'bar.js', source: `export { mount } from './${named('.js')}'\n` })
  },
}

export default defineConfig({
  base: './',
  plugins: [vue(), stubs],
  resolve: {
    alias: { '@ui': fileURLToPath(new URL('../ui', import.meta.url)) },
    dedupe: ['vue'],
  },
  build: {
    cssCodeSplit: false,
    modulePreload: false,
    rollupOptions: { input: 'src/bar.js', preserveEntrySignatures: 'strict' },
  },
})
