import { createApp } from 'vue'
import './noZoom.js'

// An external module's page. Its index.html links /ui/tpcloud.css, this server's look, so it changes
// with TPCloud and not with the module. Where there's none (an older TPCloud, or working on the
// module by itself) it uses the copy it was built with; ModuleBar.vue does the same with the bar.
export async function startModule(App) {
  const served = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()
  if (!served) await import('./styles.css')
  await import('./glass.js')
  createApp(App).mount('#app')
}
