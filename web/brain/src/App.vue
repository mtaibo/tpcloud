<script setup>
import { computed, onMounted } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import AppSidebar from '@ui/AppSidebar.vue'
import Icon from '@ui/Icon.vue'
import TabBar from '@ui/TabBar.vue'
import { api as rawApi, signOut } from '@ui/api.js'
import { syncLang, t } from '@ui/i18n.js'

import { go, route } from './router.js'
import { refreshStatus, state } from './state.js'
import Home from './views/Home.vue'
import Tasks from './views/Tasks.vue'
import Graph from './views/Graph.vue'
import Notes from './views/Notes.vue'
import Connections from './views/Connections.vue'
import Requests from './views/Requests.vue'
import Consent from './views/Consent.vue'
import Sources from './views/Sources.vue'
import Shares from './views/Shares.vue'
import Me from './views/Me.vue'

const mainScreens = computed(() => [
  { id: 'home', icon: 'house', name: t('Overview', 'Inicio') },
  { id: 'tasks', icon: 'check-circle', name: t('Tasks', 'Tareas'), badge: (state.status?.tasks_open || 0) + (state.status?.tasks_inbox || 0), dot: (state.status?.tasks_inbox || 0) > 0 },
  { id: 'graph', icon: 'network', name: t('Graph', 'Grafo') },
  { id: 'notes', icon: 'pages', name: t('Notes', 'Notas') },
  { id: 'me', icon: 'person', name: t('You', 'Yo'), wide: true },
])

const accessScreens = computed(() => [
  { id: 'sources', icon: 'server', name: t('Sources', 'Fuentes'), wide: true },
  { id: 'shares', icon: 'link', name: t('Links', 'Enlaces'), wide: true },
  { id: 'connections', icon: 'key', name: t('Connections', 'Conexiones'), wide: true },
  { id: 'requests', icon: 'bolt', name: t('Requests', 'Peticiones'), badge: state.status?.pending || 0 },
])

const allScreens = computed(() => [...mainScreens.value, ...accessScreens.value])
const mobileTabs = computed(() =>
  allScreens.value
    .filter(x => !x.wide)
    .map(s => ({ id: s.id, label: s.name, icon: s.icon, dot: s.dot ?? !!s.badge }))
)

const views = { home: Home, tasks: Tasks, graph: Graph, notes: Notes, me: Me, sources: Sources, shares: Shares, connections: Connections, requests: Requests }
const current = computed(() => views[route.view] || Home)
const activeId = computed(() => (views[route.view] ? route.view : 'home'))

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
    <AppSidebar
      :title="t('Brain', 'Cerebro')"
      brand-icon="brain"
      brand-gradient="linear-gradient(180deg, #c77dff, #8e44ec)"
      :user="state.user"
      :on-sign-out="signOut"
    >
      <div class="sb-group"><span>{{ t('Brain', 'Cerebro') }}</span></div>
      <button
        v-for="s in mainScreens"
        :key="s.id"
        type="button"
        class="sb-item"
        :class="{ active: activeId === s.id }"
        @click="go(s.id)"
      >
        <Icon :name="s.icon" :size="18" :weight="1.9" class="sb-icon" />
        <span class="sb-label">{{ s.name }}</span>
        <span v-if="s.badge" class="sb-badge">{{ s.badge }}</span>
      </button>

      <div class="sb-group"><span>{{ t('Access', 'Acceso') }}</span></div>
      <button
        v-for="s in accessScreens"
        :key="s.id"
        type="button"
        class="sb-item"
        :class="{ active: activeId === s.id }"
        @click="go(s.id)"
      >
        <Icon :name="s.icon" :size="18" :weight="1.9" class="sb-icon" />
        <span class="sb-label">{{ s.name }}</span>
        <span v-if="s.badge" class="sb-badge">{{ s.badge }}</span>
      </button>
    </AppSidebar>

    <main class="main">
      <component :is="current" :key="route.view" />
    </main>

    <TabBar :items="mobileTabs" :active="activeId" @select="go" />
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
.main { flex: 1; min-width: 0; overflow: auto; position: relative; }

@media (max-width: 767px) {
  .main { padding-bottom: 92px; }
}
</style>
