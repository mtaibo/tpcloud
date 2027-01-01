<script setup>
import { computed, onMounted } from 'vue'
import AlertHost from '@ui/AlertHost.vue'
import AppBar from '@ui/AppBar.vue'
import AppSidebar from '@ui/AppSidebar.vue'
import Icon from '@ui/Icon.vue'
import { api as rawApi } from '@ui/api.js'
import { syncLang, t } from '@ui/i18n.js'

import { go, route } from './router.js'
import { refreshStatus, state } from './state.js'
import Graph from './views/Graph.vue'
import Tasks from './views/Tasks.vue'
import Calendar from './views/Calendar.vue'
import Notes from './views/Notes.vue'
import Activity from './views/Activity.vue'
import Connections from './views/Connections.vue'
import Requests from './views/Requests.vue'
import Consent from './views/Consent.vue'
import Sources from './views/Sources.vue'
import Shares from './views/Shares.vue'
import Custody from './views/Custody.vue'

// The notes first (its front page is the way in), then what has to be done, when, and what waits for
// an answer. What each AI can reach stays together underneath.
const main = computed(() => [
  { id: 'notes', icon: 'pages', name: t('Notes', 'Notas') },
  { id: 'tasks', icon: 'check-circle', name: t('Tasks', 'Tareas'), count: state.status?.tasks_open || 0 },
  { id: 'calendar', icon: 'calendar', name: t('Calendar', 'Calendario') },
  { id: 'requests', icon: 'questionmark', name: t('Questions', 'Preguntas'), badge: state.status?.pending || 0 },
  { id: 'graph', icon: 'network', name: t('Map', 'Mapa') },
  { id: 'activity', icon: 'chart', name: t('Activity', 'Actividad') },
])
const access = computed(() => [
  { id: 'connections', icon: 'key', name: t('Connections', 'Conexiones') },
  { id: 'shares', icon: 'link', name: t('Links', 'Enlaces') },
  { id: 'custody', icon: 'lock', name: t('Kept codes', 'Custodia') },
  { id: 'sources', icon: 'server', name: t('Sources', 'Fuentes') },
])

const views = { notes: Notes, tasks: Tasks, calendar: Calendar, requests: Requests, graph: Graph, activity: Activity, connections: Connections, shares: Shares, custody: Custody, sources: Sources }
const activeId = computed(() => (views[route.view] ? route.view : 'notes'))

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
  <template v-else>
    <AppBar :user="state.user" active="brain" wide />
    <div class="panels">
      <AppSidebar>
        <template v-for="(group, i) in [main, access]" :key="i">
          <div v-if="i" class="sb-group"><span>{{ t('The AIs', 'Las IA') }}</span></div>
          <button v-for="s in group" :key="s.id" type="button" class="sb-item" :class="{ active: activeId === s.id }" @click="go(s.id)">
            <Icon :name="s.icon" :size="18" :weight="1.9" class="sb-icon" />
            <span class="sb-label">{{ s.name }}</span>
            <span v-if="s.count" class="sb-count">{{ s.count }}</span>
            <span v-if="s.badge" class="sb-badge">{{ s.badge }}</span>
          </button>
        </template>
      </AppSidebar>
      <main><component :is="views[activeId]" :key="activeId" class="pane screen" /></main>
    </div>
  </template>
  <AlertHost />
</template>

<style>
/* A screen fills its panel and scrolls inside it. */
main > .screen.pane { flex: 1; width: auto; min-width: 0; max-width: none; min-height: 0; margin: 0; overflow-y: auto; }
main > .screen.pane.page { padding: 24px 28px calc(28px + var(--under-nav)); }
main > .screen.pane.page:not(.activity) > * { max-width: 780px; }
@media (max-width: 767px) { main > .screen.pane.page { padding: 10px 16px var(--under-nav); } }
</style>
