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

// Four things to do here (Miguel, 2026-12-12): look at the brain (the graph, first), the tasks, read
// the notes, see the activity; and the access, which is what matters most and stays on its own.
const mainScreens = computed(() => [
  { id: 'graph', icon: 'network', name: t('Graph', 'Grafo') },
  { id: 'tasks', icon: 'check-circle', name: t('Tasks', 'Tareas'), badge: state.status?.tasks_open || 0 },
  { id: 'calendar', icon: 'calendar', name: t('Calendar', 'Calendario') },
  { id: 'notes', icon: 'pages', name: t('Notes', 'Notas') },
  { id: 'activity', icon: 'chart', name: t('Activity', 'Actividad') },
])

// Access is being redesigned separately (pending with Miguel): its screens stay as they were.
const accessScreens = computed(() => [
  { id: 'connections', icon: 'key', name: t('Connections', 'Conexiones') },
  { id: 'requests', icon: 'bolt', name: t('Requests', 'Peticiones'), badge: state.status?.pending || 0, alert: true },
  { id: 'shares', icon: 'link', name: t('Links', 'Enlaces') },
  { id: 'custody', icon: 'lock', name: t('Custody', 'Custodia') },
  { id: 'sources', icon: 'server', name: t('Sources', 'Fuentes') },
])

// On a phone the bar holds the four main screens; the activity and the access go in "More".
const asTab = s => ({ id: s.id, label: s.name, icon: s.icon })
const mobileTabs = computed(() => mainScreens.value.slice(0, 4).map(asTab))
const mobileMore = computed(() => [
  { items: mainScreens.value.slice(4).map(asTab) },
  { header: t('Access', 'Acceso'), items: accessScreens.value.map(s => ({ ...asTab(s), value: s.badge ? String(s.badge) : '', dot: Boolean(s.alert && s.badge) })) },
])

const views = { graph: Graph, tasks: Tasks, calendar: Calendar, notes: Notes, activity: Activity, sources: Sources, shares: Shares, custody: Custody, connections: Connections, requests: Requests }
const current = computed(() => views[route.view] || Graph)
const activeId = computed(() => (views[route.view] ? route.view : 'graph'))
const fullBleed = computed(() => ['graph', 'notes'].includes(activeId.value))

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
        <span v-if="s.badge" class="sb-badge" :class="{ pending: s.alert }">{{ s.badge }}</span>
      </button>
    </AppSidebar>

    <main class="main" :class="{ bleed: fullBleed }">
      <component :is="current" :key="route.view" />
    </main>

    <TabBar :items="mobileTabs" :more="mobileMore" :active="activeId" :user="state.user" :on-sign-out="signOut" @select="go" />
  </div>
  <AlertHost />
</template>

<style>
:root { --accent: var(--purple); }
body { background: var(--bg); }
.main > .page { padding-top: 34px; }
@media (max-width: 767px) { .main > .page { padding-top: calc(20px + env(safe-area-inset-top)); } }
.sb-badge.pending { background: var(--red); color: #fff; }
</style>

<style scoped>
.shell { display: flex; height: 100dvh; overflow: hidden; }
.main { flex: 1; min-width: 0; overflow: auto; position: relative; }
.main.bleed { overflow: hidden; }

@media (max-width: 767px) {
  .main { padding-bottom: calc(72px + env(safe-area-inset-bottom)); }
  .main.bleed { padding-bottom: 0; }
}
</style>
