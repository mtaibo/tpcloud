<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'
import { signOut as defaultSignOut } from './api.js'
import { initials } from './format.js'
import { t } from './i18n.js'

// Shared macOS 26 floating glass sidebar used by every TPCloud web app:
// brand header linking back to TPCloud, scrollable navigation slot, optional footer slot
// (storage meter, connection status, transfers…) and the unified user menu at the bottom.
const props = defineProps({
  title: { type: String, required: true },
  href: { type: String, default: '/' },
  brandIcon: { type: String, default: 'cloud' },
  brandGradient: { type: String, default: 'linear-gradient(180deg, #4aa8ff, #0a7cff)' },
  user: { type: Object, default: null },
  inAccounts: { type: Boolean, default: false },
  extraMenuItems: { type: Array, default: () => [] },
  onSignOut: { type: Function, default: null },
})

const userBtn = ref(null)
const menuEl = ref(null)
const menuOpen = ref(false)
const menuPos = ref({ left: '8px', bottom: '56px' })

const userInitials = computed(() => initials(props.user?.display_name || '?'))

const menuItems = computed(() => {
  const items = []
  if (!props.inAccounts) {
    items.push({ label: t('Your account', 'Tu cuenta'), icon: 'person', action: () => { window.location.href = '/accounts' } })
  }
  items.push({ label: t('Back to TPCloud', 'Volver a TPCloud'), icon: 'cloud', action: () => { window.location.href = '/' } })
  const extras = (props.extraMenuItems || []).filter(Boolean)
  if (extras.length) {
    items.push({ separator: true })
    items.push(...extras)
  }
  items.push({ separator: true })
  items.push({
    label: t('Log out', 'Cerrar sesión'),
    icon: 'sign-out',
    danger: true,
    action: () => (props.onSignOut ? props.onSignOut() : defaultSignOut()),
  })
  return items
})

async function toggleMenu() {
  if (menuOpen.value) {
    menuOpen.value = false
    return
  }
  menuOpen.value = true
  await nextTick()
  const btn = userBtn.value?.getBoundingClientRect()
  if (!btn) return
  const left = Math.max(8, Math.min(btn.left, window.innerWidth - 246))
  const bottom = Math.max(8, window.innerHeight - btn.top + 6)
  menuPos.value = { left: `${left}px`, bottom: `${bottom}px` }
}

function runItem(item) {
  if (item.disabled) return
  menuOpen.value = false
  item.action?.()
}

function onDocDown(e) {
  if (!menuOpen.value) return
  if (menuEl.value?.contains(e.target) || userBtn.value?.contains(e.target)) return
  menuOpen.value = false
}
function onKey(e) { if (e.key === 'Escape') menuOpen.value = false }
function close() { menuOpen.value = false }

onMounted(() => {
  document.addEventListener('pointerdown', onDocDown, true)
  document.addEventListener('keydown', onKey)
  window.addEventListener('resize', close)
  window.addEventListener('blur', close)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onDocDown, true)
  document.removeEventListener('keydown', onKey)
  window.removeEventListener('resize', close)
  window.removeEventListener('blur', close)
})
</script>

<template>
  <aside class="app-sidebar">
    <a :href="href" class="brand" :title="t('Back to TPCloud', 'Volver a TPCloud')">
      <span class="brand-icon" :style="{ background: brandGradient }">
        <slot name="brand-icon">
          <Icon :name="brandIcon" :size="15" :weight="2.2" />
        </slot>
      </span>
      <span class="brand-title">{{ title }}</span>
    </a>

    <nav class="sb-nav">
      <slot />
    </nav>

    <slot name="footer" />

    <button
      v-if="user"
      ref="userBtn"
      type="button"
      class="user"
      :class="{ open: menuOpen }"
      :aria-expanded="menuOpen"
      aria-haspopup="menu"
      @click="toggleMenu"
    >
      <span class="avatar" style="width: 30px; height: 30px; font-size: 12px">{{ userInitials }}</span>
      <span class="user-name">{{ user.display_name }}</span>
      <Icon name="chevron-up" :size="14" :weight="2.4" class="user-chevron" />
    </button>

    <Teleport to="body">
      <Transition name="sb-menu">
        <div
          v-if="menuOpen"
          ref="menuEl"
          class="user-menu"
          :style="menuPos"
          role="menu"
          @contextmenu.prevent
        >
          <template v-for="(item, i) in menuItems" :key="i">
            <div v-if="item.separator" class="um-sep" />
            <button
              v-else
              type="button"
              role="menuitem"
              class="um-item"
              :class="{ danger: item.danger }"
              :disabled="item.disabled"
              @click="runItem(item)"
            >
              <span class="um-label">{{ item.label }}</span>
              <Icon v-if="typeof item.icon === 'string'" :name="item.icon" :size="16" :weight="1.9" class="um-icon" />
              <component :is="item.icon" v-else-if="item.icon" :size="16" :stroke-width="1.9" class="um-icon" />
            </button>
          </template>
        </div>
      </Transition>
    </Teleport>
  </aside>
</template>

<style scoped>
.app-sidebar {
  width: 248px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  margin: 8px 0 8px 8px;
  padding: 10px 10px 8px;
  border-radius: 20px;
  background: color-mix(in srgb, var(--cell) 70%, transparent);
  -webkit-backdrop-filter: blur(30px) saturate(180%);
  backdrop-filter: blur(30px) saturate(180%);
  box-shadow: 0 0 0 0.5px var(--separator), 0 8px 30px rgba(0, 0, 0, 0.06);
}
@media (prefers-color-scheme: dark) {
  .app-sidebar {
    background: rgba(44, 44, 46, 0.55);
    box-shadow: 0 0 0 0.5px rgba(255, 255, 255, 0.08);
  }
}
@media (max-width: 767px) {
  .app-sidebar { display: none; }
}

.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px 10px;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: -0.2px;
  color: var(--label);
  text-decoration: none;
  border-radius: 10px;
}
.brand:hover { background: var(--fill-4); }
.brand-icon {
  width: 24px;
  height: 24px;
  flex-shrink: 0;
  display: grid;
  place-items: center;
  border-radius: 7px;
  color: #fff;
}
.brand-title {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.sb-nav {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: none;
}
.sb-nav::-webkit-scrollbar { display: none; }

.user {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  margin-top: 4px;
  padding: 6px 8px;
  border-radius: 12px;
  text-align: left;
  color: var(--label);
  transition: background-color 0.15s;
}
.user:hover, .user.open { background: var(--fill-4); }
.user-name {
  flex: 1;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.user-chevron {
  flex-shrink: 0;
  color: var(--label-3);
  transition: transform 0.2s var(--ease);
}
.user.open .user-chevron { transform: rotate(180deg); }

.user-menu {
  position: fixed;
  z-index: 300;
  width: 228px;
  padding: 6px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.66);
  -webkit-backdrop-filter: blur(28px) saturate(190%);
  backdrop-filter: blur(28px) saturate(190%);
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.16), 0 0 0 0.5px rgba(0, 0, 0, 0.1), inset 0 0.5px 0 var(--glass-edge);
  transform-origin: bottom left;
}
@media (prefers-color-scheme: dark) {
  .user-menu {
    background: rgba(44, 44, 46, 0.56);
    box-shadow: 0 12px 40px rgba(0, 0, 0, 0.5), 0 0 0 0.5px rgba(255, 255, 255, 0.14), inset 0 0.5px 0 rgba(255, 255, 255, 0.12);
  }
}
.um-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 32px;
  padding: 4px 10px;
  border-radius: 8px;
  font-size: 14px;
  letter-spacing: -0.15px;
  text-align: left;
  color: var(--label);
}
.um-item:hover:not(:disabled), .um-item:focus-visible { background: var(--accent); color: #fff; outline: none; }
.um-item:hover:not(:disabled) .um-icon { color: #fff; }
.um-item.danger { color: var(--red); }
.um-item.danger:hover { background: var(--red); color: #fff; }
.um-label { flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.um-icon { flex-shrink: 0; color: var(--label-2); }
.um-item.danger .um-icon { color: inherit; }
.um-sep { height: 0.5px; margin: 5px 10px; background: var(--separator); }

.sb-menu-enter-active { transition: opacity 0.12s, transform 0.2s var(--spring); }
.sb-menu-leave-active { transition: opacity 0.12s, transform 0.12s; }
.sb-menu-enter-from, .sb-menu-leave-to { opacity: 0; transform: translateY(6px) scale(0.95); }
</style>
