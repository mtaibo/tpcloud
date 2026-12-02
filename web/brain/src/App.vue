<script setup>
import { computed, onMounted } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import Icon from '@ui/Icon.vue'
import { api as rawApi, signOut } from '@ui/api.js'
import { syncLang, t } from '@ui/i18n.js'

import { go, route } from './router.js'
import { refreshStatus, state } from './state.js'
import Home from './views/Home.vue'
import Graph from './views/Graph.vue'
import Notes from './views/Notes.vue'
import Connections from './views/Connections.vue'
import Requests from './views/Requests.vue'
import Consent from './views/Consent.vue'
import Sources from './views/Sources.vue'
import Shares from './views/Shares.vue'
import Me from './views/Me.vue'

const screens = computed(() => [
  { id: 'home', icon: 'house', name: t('Overview', 'Inicio') },
  { id: 'graph', icon: 'network', name: t('Graph', 'Grafo') },
  { id: 'notes', icon: 'pages', name: t('Notes', 'Notas') },
  { id: 'me', icon: 'person', name: t('You', 'Yo'), wide: true },
  { id: 'sources', icon: 'server', name: t('Sources', 'Fuentes'), wide: true },
  { id: 'shares', icon: 'link', name: t('Links', 'Enlaces'), wide: true },
  { id: 'connections', icon: 'key', name: t('Connections', 'Conexiones') },
  { id: 'requests', icon: 'bolt', name: t('Requests', 'Peticiones'), badge: state.status?.pending || 0 },
])
const views = { home: Home, graph: Graph, notes: Notes, me: Me, sources: Sources, shares: Shares, connections: Connections, requests: Requests }
const current = computed(() => views[route.view] || Home)

onMounted(async () => {
  try {
    state.user = await rawApi('/auth/passkey/me')
    syncLang(state.user)
  } catch { /* signed out: api() already sends to sign-in */ }
  refreshStatus()
})
</script>

<template>
  <Consent v-if="route.view === 'connect'" />
  <div v-else class="shell">
    <aside class="sidebar">
      <a href="/" class="brand" :title="t('Back to TPCloud', 'Volver a TPCloud')">
        <span class="brand-icon"><Icon name="brain" :size="16" :weight="2.2" /></span>
        <span>{{ t('Brain', 'Cerebro') }}</span>
      </a>
      <nav class="nav">
        <button v-for="s in screens" :key="s.id" type="button" class="item" :class="{ active: route.view === s.id || (s.id === 'home' && !views[route.view]) }" @click="go(s.id)">
          <Icon :name="s.icon" :size="18" :weight="1.9" class="item-icon" />
          <span class="item-label">{{ s.name }}</span>
          <span v-if="s.badge" class="count">{{ s.badge }}</span>
        </button>
      </nav>
      <div class="foot">
        <a href="/" class="item"><Icon name="cloud" :size="18" :weight="1.9" class="item-icon" /><span class="item-label">TPCloud</span></a>
        <button type="button" class="item" @click="signOut"><Icon name="sign-out" :size="18" :weight="1.9" class="item-icon" /><span class="item-label">{{ t('Log out', 'Cerrar sesión') }}</span></button>
        <p v-if="state.user" class="who">{{ state.user.display_name }}</p>
      </div>
    </aside>

    <main class="main">
      <component :is="current" :key="route.view" />
    </main>

    <nav class="tabbar glass">
      <button v-for="s in screens.filter(x => !x.wide)" :key="s.id" type="button" :class="{ active: route.view === s.id }" @click="go(s.id)">
        <Icon :name="s.icon" :size="22" :weight="1.9" />
        <span>{{ s.name }}</span>
        <i v-if="s.badge" class="dot" />
      </button>
    </nav>
  </div>
  <AlertHost />
</template>

<style>
:root { --accent: var(--purple); }
body { background: var(--bg); }
.main > .page { padding-top: 34px; }
</style>

<style scoped>
.shell { display: flex; height: 100dvh; overflow: hidden; }
.sidebar {
  width: 236px; flex-shrink: 0; display: flex; flex-direction: column;
  margin: 8px 0 8px 8px; padding: 10px 10px 8px; border-radius: 20px;
  background: color-mix(in srgb, var(--cell) 70%, transparent);
  backdrop-filter: blur(30px) saturate(180%); -webkit-backdrop-filter: blur(30px) saturate(180%);
  box-shadow: 0 0 0 0.5px var(--separator), 0 8px 30px rgba(0, 0, 0, 0.06);
}
@media (prefers-color-scheme: dark) {
  .sidebar { background: rgba(44, 44, 46, 0.55); box-shadow: 0 0 0 0.5px rgba(255, 255, 255, 0.08); }
}
.brand { display: flex; align-items: center; gap: 8px; padding: 6px 10px 12px; font-size: 14px; font-weight: 700; letter-spacing: -0.2px; color: var(--label); text-decoration: none; }
.brand-icon { width: 24px; height: 24px; display: grid; place-items: center; border-radius: 7px; color: #fff; background: linear-gradient(180deg, #c77dff, #8e44ec); }
.nav { flex: 1; overflow-y: auto; }
.item { display: flex; align-items: center; gap: 9px; width: 100%; height: 32px; padding: 0 10px; border-radius: 9px; font-size: 13.5px; letter-spacing: -0.1px; text-align: left; color: var(--label); text-decoration: none; cursor: default; }
.item:hover { background: var(--fill-4); }
.item.active { background: var(--fill-2); font-weight: 600; }
.item-icon { flex-shrink: 0; color: var(--accent); }
.item-label { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.count { min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--red); color: #fff; font-size: 11px; font-weight: 700; display: grid; place-items: center; }
.foot { border-top: 0.5px solid var(--separator); padding-top: 6px; }
.who { padding: 6px 10px 2px; font-size: 11.5px; color: var(--label-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.main { flex: 1; min-width: 0; overflow: auto; position: relative; }
.tabbar { display: none; }

@media (max-width: 820px) {
  .sidebar { display: none; }
  .main { padding-bottom: 84px; }
  .tabbar {
    display: flex; position: fixed; left: 12px; right: 12px; bottom: calc(10px + env(safe-area-inset-bottom)); z-index: 40;
    height: 62px; border-radius: 31px; padding: 0 6px; justify-content: space-around; align-items: center;
  }
  .tabbar button { position: relative; flex: 1; display: flex; flex-direction: column; align-items: center; gap: 2px; font-size: 10px; font-weight: 600; color: var(--label-2); }
  .tabbar button.active { color: var(--accent); }
  .tabbar .dot { position: absolute; top: 2px; right: calc(50% - 16px); width: 8px; height: 8px; border-radius: 50%; background: var(--red); }
}
</style>
