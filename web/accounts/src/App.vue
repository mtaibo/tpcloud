<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AlertHost from '@ui/AlertHost.vue'
import AppSidebar from '@ui/AppSidebar.vue'
import Icon from '@ui/Icon.vue'
import Spinner from '@ui/Spinner.vue'
import { signOut } from '@ui/api.js'
import { ask } from '@ui/dialog.js'
import { lang, t } from '@ui/i18n.js'
import { store, wide } from './store.js'

const route = useRoute()
const router = useRouter()
const failed = ref('')

const bare = computed(() => route.meta.bare)
const ready = computed(() => store.profile || (bare.value && store.me))
const profile = computed(() => store.profile)

const otherSessions = computed(() => (profile.value?.sessions.length ?? 1) - 1)
const securityValue = computed(() => {
  const p = profile.value
  if (!p) return ''
  const n = p.passkeys.length
  return n ? `${n}` : p.totp_enabled ? '2FA' : ''
})

const accountItems = computed(() => [
  { to: '/profile', icon: 'person', label: t('Profile', 'Perfil') },
  { to: '/security', icon: 'shield', label: t('Security', 'Seguridad'), count: securityValue.value },
  { to: '/sessions', icon: 'laptop', label: t('Devices', 'Dispositivos'), count: otherSessions.value > 0 ? String(otherSessions.value + 1) : '' },
  { to: '/activity', icon: 'history', label: t('Activity', 'Actividad') },
  { to: '/language', icon: 'globe', label: t('Language', 'Idioma'), count: lang.value === 'es' ? 'ES' : 'EN' },
])

const adminItems = computed(() => [
  { to: '/users', icon: 'person-2', label: t('Users', 'Usuarios') },
  { to: '/all-sessions', icon: 'network', label: t('All sessions', 'Todas las sesiones') },
  { to: '/server', icon: 'server', label: t('Server', 'Servidor') },
])

const isActive = path => route.path === path || route.path.startsWith(`${path}/`)

async function confirmSignOut() {
  const ok = await ask({
    title: t('Log out?', '¿Cerrar sesión?'),
    message: t("You'll have to sign in again on this browser.", 'Tendrás que volver a iniciar sesión en este navegador.'),
    actions: [
      { label: t('Cancel', 'Cancelar'), role: 'cancel', value: false },
      { label: t('Log out', 'Cerrar sesión'), role: 'destructive', value: true },
    ],
  })
  if (ok) signOut()
}

// On a wide screen the sidebar is always on the left, so the root shows the profile next to it.
router.isReady().then(() => watch([wide, () => route.path], ([isWide, path]) => {
  if (isWide && path === '/') router.replace('/profile')
}, { immediate: true }))

watch([() => route.meta.admin, () => store.me], ([admin, me]) => {
  if (admin && me && !me.is_admin) router.replace('/')
})

onMounted(async () => {
  if (window.location.pathname === '/accounts/' || window.location.pathname === '/accounts') {
    window.history.replaceState(window.history.state, '', '/accounts')
  }
  try {
    await store.load()
  } catch (e) {
    if (e.status !== 401) failed.value = e.message
  }
})
</script>

<template>
  <div v-if="!ready" class="splash">
    <Spinner v-if="!failed" :size="26" />
    <p v-else class="secondary">{{ failed }}</p>
  </div>

  <router-view v-else-if="bare" />

  <div v-else class="split" :class="{ wide }">
    <AppSidebar
      v-if="wide"
      class="accounts-sidebar"
      :title="t('Account', 'Cuenta')"
      brand-icon="person"
      brand-gradient="linear-gradient(180deg, #98989f, #636366)"
      :user="profile"
      in-accounts
      :on-sign-out="confirmSignOut"
    >
      <div class="sb-group"><span>{{ t('Account', 'Cuenta') }}</span></div>
      <router-link
        v-for="item in accountItems"
        :key="item.to"
        :to="item.to"
        class="sb-item"
        :class="{ active: isActive(item.to) }"
      >
        <Icon :name="item.icon" :size="18" :weight="1.9" class="sb-icon" />
        <span class="sb-label">{{ item.label }}</span>
        <span v-if="item.count" class="sb-count">{{ item.count }}</span>
      </router-link>

      <template v-if="profile?.is_admin">
        <div class="sb-group"><span>{{ t('Administration', 'Administración') }}</span></div>
        <router-link
          v-for="item in adminItems"
          :key="item.to"
          :to="item.to"
          class="sb-item"
          :class="{ active: isActive(item.to) }"
        >
          <Icon :name="item.icon" :size="18" :weight="1.9" class="sb-icon" />
          <span class="sb-label">{{ item.label }}</span>
        </router-link>
      </template>
    </AppSidebar>

    <main class="detail">
      <router-view v-slot="{ Component, route: r }">
        <Transition name="push" mode="out-in">
          <component :is="Component" :key="r.path" />
        </Transition>
      </router-view>
    </main>
  </div>

  <AlertHost />
</template>

<style scoped>
.splash { min-height: 100dvh; display: grid; place-items: center; }
.split.wide { display: flex; align-items: flex-start; min-height: 100dvh; }
.accounts-sidebar { position: sticky; top: 8px; height: calc(100dvh - 16px); }
.detail { flex: 1; min-width: 0; }
.split.wide .detail :deep(.page) { padding-top: 4px; }
</style>
