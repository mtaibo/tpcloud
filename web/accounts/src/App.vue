<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AlertHost from '@ui/AlertHost.vue'
import AppBar from '@ui/AppBar.vue'
import Spinner from '@ui/Spinner.vue'
import { store } from './store.js'

const route = useRoute()
const router = useRouter()
const failed = ref('')

const bare = computed(() => route.meta.bare)
const ready = computed(() => store.profile || (bare.value && store.me))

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

  <template v-else>
    <AppBar :user="store.me" active="account" />
    <main>
      <router-view v-slot="{ Component, route: r }">
        <Transition name="push" mode="out-in">
          <component :is="Component" :key="r.path" />
        </Transition>
      </router-view>
    </main>
  </template>

  <AlertHost />
</template>

<style scoped>
.splash { min-height: 100dvh; display: grid; place-items: center; }
main { padding-top: var(--bar); }
@media (max-width: 767px) { main { padding: calc(68px + env(safe-area-inset-top)) 0 calc(84px + env(safe-area-inset-bottom)); } }
</style>
