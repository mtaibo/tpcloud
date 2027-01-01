<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'
import { closeMenu, menuState } from './menu.js'

// The menu of whatever was right-clicked, long-pressed or opened from a button (menu.js).

const el = ref(null)
const pos = ref({ left: '0px', top: '0px' })

watch(() => [menuState.open, menuState.x, menuState.y], async () => {
  if (!menuState.open) return
  pos.value = { left: '-9999px', top: '-9999px' }
  await nextTick()
  const rect = el.value.getBoundingClientRect()
  let x = menuState.anchor ? menuState.x - rect.width : menuState.x
  let y = menuState.y
  x = Math.max(8, Math.min(x, window.innerWidth - rect.width - 8))
  if (y + rect.height > window.innerHeight - 8) y = Math.max(8, (menuState.anchor ? menuState.anchor.top - 6 : y) - rect.height)
  pos.value = { left: `${x}px`, top: `${y}px` }
})

function run(item) {
  if (item.disabled) return
  closeMenu()
  item.action?.()
}

function onDown(e) {
  if (menuState.open && el.value && !el.value.contains(e.target)) closeMenu()
}
function onKey(e) { if (e.key === 'Escape') closeMenu() }

onMounted(() => {
  document.addEventListener('pointerdown', onDown, true)
  document.addEventListener('keydown', onKey)
  window.addEventListener('resize', closeMenu)
  window.addEventListener('blur', closeMenu)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDown, true)
  document.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', closeMenu)
  window.removeEventListener('blur', closeMenu)
})
</script>

<template>
  <Teleport to="body">
    <Transition name="menu">
      <div v-if="menuState.open" ref="el" class="menu" :style="pos" role="menu" @contextmenu.prevent>
        <p v-if="menuState.title" class="menu-title">{{ menuState.title }}</p>
        <template v-for="(item, i) in menuState.items" :key="i">
          <div v-if="item.separator" class="menu-sep" />
          <button
            v-else
            type="button"
            role="menuitem"
            class="menu-item"
            :class="{ danger: item.danger }"
            :disabled="item.disabled"
            @click="run(item)"
          >
            <span class="check"><Icon v-if="item.checked" name="checkmark" :size="15" :weight="2.6" /></span>
            <span class="menu-label">{{ item.label }}</span>
            <component :is="item.icon" v-if="item.icon" class="menu-icon" :size="17" :stroke-width="1.8" />
          </button>
        </template>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.menu {
  position: fixed;
  z-index: 300;
  min-width: 230px;
  max-width: 310px;
  max-height: calc(100dvh - 16px);
  overflow-y: auto;
  padding: 7px;
  border-radius: 18px;
  background: var(--float);
  -webkit-backdrop-filter: blur(30px);
  backdrop-filter: blur(30px);
  box-shadow: var(--sheet-shadow);
}
.menu-title { padding: 7px 12px; font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.menu-item { display: flex; align-items: center; gap: 8px; width: 100%; min-height: 36px; padding: 5px 12px 5px 6px; border-radius: 11px; font-size: 15px; text-align: left; }
.menu-item:hover:not(:disabled), .menu-item:focus-visible { background: var(--fill-3); outline: none; }
.menu-item:disabled { opacity: 0.35; cursor: default; }
.menu-item.danger, .menu-item.danger .menu-icon { color: var(--red); }
.check { width: 18px; flex-shrink: 0; display: grid; place-items: center; color: var(--accent); }
.menu-label { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.menu-icon { flex-shrink: 0; color: var(--label-2); }
.menu-sep { height: 1px; margin: 6px 12px; background: var(--separator); }
@media (pointer: coarse) { .menu { min-width: 260px; } .menu-item { min-height: 46px; font-size: 16px; } }
.menu-enter-active { transition: opacity 0.12s, transform 0.16s var(--ease); }
.menu-leave-active { transition: opacity 0.1s; }
.menu-enter-from { opacity: 0; transform: translateY(-5px); }
.menu-leave-to { opacity: 0; }
</style>
