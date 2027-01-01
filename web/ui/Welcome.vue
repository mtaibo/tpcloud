<script setup>
import Landscape from './Landscape.vue'

// The pages you see before you're inside (signing in, setting it up, a shared link's password): one
// card over the same hills as Home. Where the desktop shows through, the desktop is the picture.
defineProps({ wide: Boolean })
</script>

<template>
  <main class="welcome">
    <Landscape class="view" />
    <div class="card-in" :class="{ wide }"><slot /></div>
    <footer v-if="$slots.footer"><slot name="footer" /></footer>
  </main>
</template>

<style scoped>
.welcome { position: relative; min-height: 100dvh; display: flex; flex-direction: column; align-items: center; padding: calc(20px + env(safe-area-inset-top)) 16px calc(16px + env(safe-area-inset-bottom)); }
.view { position: fixed; inset: 0; width: 100%; height: 100%; }
.card-in { position: relative; width: 100%; max-width: 460px; margin: auto; padding: 34px 32px 30px; border-radius: 28px; background: light-dark(#fff, #1f1f22); transition: max-width 0.3s var(--ease); }
.card-in.wide { max-width: 860px; }
.card-in :deep(:is(.card, .section-card)) { background: var(--fill-4); box-shadow: none; }
footer { position: relative; padding-top: 16px; font-size: 14px; text-align: center; color: #fff; text-shadow: 0 1px 8px rgba(0, 0, 0, 0.45); }
footer :deep(a) { color: inherit; font-weight: 600; text-decoration: none; }
:root.see-through .view { display: none; }
:root.see-through .card-in { background: rgba(36, 36, 40, 0.86); box-shadow: inset 0 0 0 1px var(--rim); }
@media (max-width: 767px) { .welcome { padding-inline: 10px; } .card-in { margin-bottom: 0; padding: 26px 20px 22px; } }
</style>
