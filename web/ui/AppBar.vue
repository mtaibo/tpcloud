<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import './glass.js'
import CommandPalette from './CommandPalette.vue'
import Icon from './Icon.vue'
import { ownAddress, signOut as defaultSignOut } from './api.js'
import { initials } from './format.js'
import { t } from './i18n.js'
import { places } from './places.js'
import { away, go, tellAsked } from './reach.js'

// The bar every app shares: TPCloud, the apps, search, and the person's menu. It shows the apps that
// fit, the everyday ones first, and the rest are behind «More», however many get added. On a phone the
// apps go to the bottom; an app with a tab bar of its own there (`own-tabs`) hides this one.
const props = defineProps({
  user: { type: Object, default: null },
  active: { type: String, default: '' }, // home | store | photos | house | brain | account | the path of an external module
  wide: { type: Boolean, default: false }, // as wide as the window, for the apps that fill it
  ownTabs: { type: Boolean, default: false },
  menu: { type: Array, default: () => [] }, // the app's own entries: [{ label, icon, action }]
  onSignOut: { type: Function, default: null },
})

const all = computed(() => places(props.user))
watch(all, list => tellAsked(list), { immediate: true })
const width = ref(window.innerWidth)
const onSize = () => { width.value = window.innerWidth }
const phone = computed(() => width.value < 768)
const MOST = 8 // more than this reads as a list, not as a bar
const ICON = 50
const wordy = p => ICON + 2 + p.name.length * 8.4 // about what it takes with its name
const bar = computed(() => {
  const main = all.value.filter(p => p.main)
  const others = all.value.filter(p => !p.main)
  if (phone.value) return { shown: main, rest: others, names: false }
  const room = (props.wide ? width.value : Math.min(width.value, 1272)) - 330
  const sum = list => list.reduce((w, p) => w + wordy(p), 0)
  const names = sum(main) + (others.length ? ICON : 0) <= room
  let shown = main
  if (names) for (const p of others) {
    const next = [...shown, p]
    if (next.length > MOST || sum(next) + (next.length < all.value.length ? ICON : 0) > room) break
    shown = next
  }
  return { shown, rest: all.value.filter(p => !shown.includes(p)), names }
})
const inRest = computed(() => bar.value.rest.some(p => p.id === props.active))

const searching = ref(false)
const open = ref('') // me | more
const button = ref(null)
const moreButton = ref(null)
const from = ref(0) // the middle of «More», which its panel opens under
const panel = ref(null)
const entries = computed(() => [
  { label: t('Account and settings', 'Cuenta y ajustes'), icon: 'person', href: '/accounts' },
  ...props.menu.filter(Boolean).map((m, i) => ({ ...m, line: i === 0 })),
  !ownAddress && { label: t('Log out', 'Cerrar sesión'), icon: 'sign-out', danger: true, line: true, action: () => (props.onSignOut || defaultSignOut)() },
].filter(Boolean))

async function toggle(which) {
  if (which === 'more') {
    const r = moreButton.value.getBoundingClientRect()
    from.value = r.left + r.width / 2 - moreButton.value.closest('header').getBoundingClientRect().left
  }
  open.value = open.value === which ? '' : which
  if (!open.value) return
  await nextTick()
  panel.value?.querySelector('a, button')?.focus({ preventScroll: true })
}
function run(e) {
  open.value = ''
  e.action?.()
}
function onDown(e) {
  if (open.value && !panel.value?.contains(e.target) && !button.value?.contains(e.target) && !moreButton.value?.contains(e.target)) open.value = ''
}
function onKey(e) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    open.value = ''
    searching.value = true
  } else if (open.value && e.key === 'Escape') {
    const from = open.value === 'more' ? moreButton : button
    open.value = ''
    from.value?.focus()
  } else if (open.value && ['ArrowDown', 'ArrowUp'].includes(e.key)) {
    e.preventDefault()
    const items = [...panel.value.querySelectorAll('a, button')]
    items.at((items.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)) % items.length)?.focus()
  }
}
onMounted(() => {
  window.addEventListener('resize', onSize)
  document.addEventListener('pointerdown', onDown, true)
  document.addEventListener('keydown', onKey)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onSize)
  document.removeEventListener('pointerdown', onDown, true)
  document.removeEventListener('keydown', onKey)
})
</script>

<template>
  <header class="bar" :class="{ wide, 'own-tabs': ownTabs, brief: !bar.names }">
    <a href="/" class="brand" :aria-label="t('TPCloud, home', 'TPCloud, inicio')">
      <svg width="22" height="23" viewBox="200 250 624 640" fill="currentColor" aria-hidden="true">
        <rect x="224" y="272" width="576" height="128" rx="64" /><circle cx="512" cy="592" r="96" /><circle cx="512" cy="800" r="70" />
      </svg>
      <span>TPCloud</span>
    </a>

    <nav class="pill apps" :aria-label="t('Apps', 'Apps')">
      <a v-for="p in bar.shown" :key="p.id" :href="p.href" class="app-tab" :aria-label="p.name" :title="p.name" :aria-current="p.id === active ? 'page' : undefined" @click="go(p, $event)">
        <Icon :name="p.icon" :size="19" :weight="1.9" fallback="app" /><span>{{ p.name }}</span>
      </a>
      <button v-if="bar.rest.length" ref="moreButton" type="button" class="app-tab more" :class="{ here: inRest }" aria-haspopup="menu" :aria-expanded="open === 'more'" :aria-label="t('More apps', 'Más apps')" :title="t('More apps', 'Más apps')" @click="toggle('more')"><Icon name="ellipsis" :size="19" :weight="2.2" /></button>
    </nav>

    <div class="pill end">
      <button type="button" class="round" :aria-label="t('Search', 'Buscar')" :title="t('Search (Ctrl K)', 'Buscar (Ctrl K)')" @click="searching = true"><Icon name="magnifyingglass" :size="19" :weight="1.9" /></button>
      <button ref="button" type="button" class="round me" aria-haspopup="menu" :aria-expanded="open === 'me'" :aria-label="t('Your account', 'Tu cuenta')" @click="toggle('me')">{{ initials(user?.display_name || '?') }}</button>
    </div>

    <Transition name="drop">
      <div v-if="open === 'more'" ref="panel" class="menu launcher" role="menu" :style="{ '--from': `${from}px` }">
        <a v-for="p in bar.rest" :key="p.id" :href="p.href" role="menuitem" :aria-current="p.id === active ? 'page' : undefined" @click="open = '', go(p, $event)"><Icon :name="p.icon" :size="26" :weight="1.7" fallback="app" /><span>{{ p.name }}</span></a>
      </div>
      <div v-else-if="open === 'me'" ref="panel" class="menu" role="menu">
        <p class="name">{{ user?.display_name }}</p>
        <template v-for="e in entries" :key="e.label">
          <i v-if="e.line" />
          <component :is="e.href ? 'a' : 'button'" :href="e.href" :type="e.href ? undefined : 'button'" role="menuitem" :class="{ danger: e.danger }" @click="run(e)">
            <Icon v-if="typeof e.icon === 'string'" :name="e.icon" :size="18" fallback="app" />
            <component :is="e.icon" v-else :size="18" :stroke-width="1.8" />
            {{ e.label }}
          </component>
        </template>
      </div>
    </Transition>
    <div class="away" role="status">
      <Transition name="drop">
        <button v-if="away" type="button" :title="t('Close', 'Cerrar')" @click="away = ''">
          <Icon name="network" :size="20" />
          <span><b>{{ t(`${away} doesn’t open from here`, `${away} no se abre desde aquí`) }}</b>{{ t('Only at home or through Tailscale.', 'Solo en casa o a través de Tailscale.') }}</span>
        </button>
      </Transition>
    </div>
  </header>
  <CommandPalette v-model:open="searching" :user="user" />
</template>

<style scoped>
.bar {
  position: fixed;
  inset: 0 0 auto;
  z-index: 60;
  display: grid;
  grid-template-columns: 1fr auto 1fr;
  align-items: center;
  gap: 12px;
  width: 100%;
  max-width: 1272px;
  height: var(--bar);
  margin: 0 auto;
  padding: 0 16px;
  pointer-events: none;
}
.bar.wide { max-width: none; }
.bar > * { pointer-events: auto; }
.brand { justify-self: start; display: flex; align-items: center; gap: 10px; padding: 8px 4px; font-size: 18px; font-weight: 700; letter-spacing: -0.02em; }
.pill {
  display: flex;
  align-items: center;
  gap: 2px;
  height: 48px;
  padding: 5px;
  border-radius: 999px;
  background: var(--glass-strong);
  -webkit-backdrop-filter: blur(24px);
  backdrop-filter: blur(24px);
  box-shadow: inset 0 0 0 1px var(--rim), inset 0 1px 0 var(--shine);
}
.end { justify-self: end; }
.app-tab { display: flex; align-items: center; gap: 8px; height: 38px; padding: 0 15px; border-radius: 999px; font-size: 15px; font-weight: 500; color: var(--label-2); white-space: nowrap; }
.app-tab:hover { color: var(--label); background: var(--fill-4); }
.app-tab[aria-current] { background: var(--accent); color: var(--on-accent); font-weight: 600; }
.round { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 50%; color: var(--label-2); }
.round:hover { background: var(--fill-3); color: var(--label); }
.round.me { font-size: 14px; font-weight: 600; color: #fff; background: linear-gradient(140deg, #6f93c9, #2f4d86); }

.menu { position: absolute; right: 16px; top: calc(var(--bar) - 6px); width: 250px; padding: 8px; border-radius: 20px; background: var(--float); -webkit-backdrop-filter: blur(30px); backdrop-filter: blur(30px); box-shadow: var(--sheet-shadow); }
.menu .name { padding: 7px 12px 9px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.menu a, .menu button { display: flex; align-items: center; gap: 12px; width: 100%; height: 40px; padding: 0 12px; border-radius: 12px; font-size: 15px; text-align: left; }
.menu a:hover, .menu button:hover { background: var(--fill-3); }
.menu .icon, .menu svg { color: var(--label-2); flex-shrink: 0; }
.menu .danger, .menu .danger .icon { color: var(--red); }
.menu i { display: block; height: 1px; margin: 6px 12px; background: var(--separator); }
.drop-enter-active, .drop-leave-active { transition: opacity 0.14s, transform 0.18s var(--ease); }
.drop-enter-from, .drop-leave-to { opacity: 0; transform: translateY(-6px); }

/* Told in passing, under the apps: nobody is taken anywhere. */
.away { position: absolute; top: calc(var(--bar) - 4px); left: 0; right: 0; display: flex; justify-content: center; padding: 0 12px; pointer-events: none; }
.away button { display: flex; align-items: center; gap: 13px; padding: 11px 20px 11px 16px; border-radius: 20px; font-size: 15px; line-height: 1.3; text-align: left; color: var(--label-2); background: var(--float); -webkit-backdrop-filter: blur(30px); backdrop-filter: blur(30px); box-shadow: var(--sheet-shadow); pointer-events: auto; }
.away .icon { flex-shrink: 0; color: var(--accent); }
.away b { display: block; font-weight: 600; color: var(--label); }

/* The apps that didn't fit, as big as on a phone's screen and as many as there are. */
.app-tab.here { color: var(--accent); }
.menu.launcher { right: auto; left: var(--from); width: min(400px, 100vw - 24px); max-height: min(460px, 100dvh - 180px); overflow-y: auto; display: grid; grid-template-columns: repeat(3, 1fr); gap: 4px; padding: 10px; border-radius: 24px; transform: translateX(-50%); }
.menu.launcher a { flex-direction: column; justify-content: center; gap: 9px; height: 96px; padding: 8px; border-radius: 16px; font-weight: 500; text-align: center; }
.menu.launcher a[aria-current] { background: var(--fill-3); }
.menu.launcher a[aria-current] .icon { color: var(--accent); }
.menu.launcher span { max-width: 100%; line-height: 1.2; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
.launcher.drop-enter-from, .launcher.drop-leave-to { transform: translate(-50%, -6px); }
.brief .app-tab:not([aria-current]) span { display: none; }
@media (max-width: 767px) {
  .bar { position: absolute; grid-template-columns: 1fr auto; padding: env(safe-area-inset-top) 14px 0; height: calc(68px + env(safe-area-inset-top)); }
  .bar.own-tabs { display: none; }
  .round { width: 40px; height: 40px; }
  .apps { position: fixed; left: 12px; right: 12px; bottom: calc(12px + env(safe-area-inset-bottom)); justify-content: space-between; height: 60px; background: var(--float); box-shadow: var(--glass-shadow); }
  .app-tab { height: 50px; padding: 0 12px; }
  .menu { top: calc(64px + env(safe-area-inset-top)); }
  .away { position: fixed; top: auto; bottom: calc(84px + env(safe-area-inset-bottom)); }
  .menu.launcher { position: fixed; left: 50%; top: auto; bottom: calc(82px + env(safe-area-inset-bottom)); }
}
</style>
