<script setup>
import { onMounted, onUpdated, ref } from 'vue'

// An app's own places (folders, albums, screens), in a panel beside its content. Going from one app
// to another is the bar's job (AppBar). On a phone they're a row of chips above the content, with the
// open one always in view.
const row = ref(null)
function show() {
  const nav = row.value
  const chip = nav?.querySelector('.active')
  if (chip && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = chip.offsetLeft - nav.offsetLeft - (nav.clientWidth - chip.offsetWidth) / 2
}
onMounted(show)
onUpdated(show)
</script>

<template>
  <aside class="pane app-sidebar">
    <nav ref="row"><slot /></nav>
    <slot name="footer" />
  </aside>
</template>

<style scoped>
.app-sidebar { width: 236px; flex-shrink: 0; display: flex; flex-direction: column; padding: 12px; overflow: visible; }
.app-sidebar nav { flex: 1; min-height: 0; overflow-y: auto; scrollbar-width: none; }
.app-sidebar nav::-webkit-scrollbar { display: none; }

@media (max-width: 767px) {
  .app-sidebar { width: auto; padding: 0; border-radius: 0; background: none; box-shadow: none; }
  .app-sidebar nav { flex: none; display: flex; gap: 6px; overflow: auto hidden; padding: 2px 14px 10px; }
  .app-sidebar :deep(.sb-item) { width: auto; height: 38px; flex-shrink: 0; gap: 8px; padding: 0 14px; border-radius: 999px; background: var(--fill-3); color: var(--label); }
  .app-sidebar :deep(.sb-item.active) { background: var(--label); color: light-dark(#fff, #161618); }
  .app-sidebar :deep(.sb-item.active :is(.sb-icon, .sb-count)) { color: inherit; }
  .app-sidebar :deep(:is(.sb-group, .sb-storage, .side-only)) { display: none; }
}
</style>
