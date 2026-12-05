<script setup>
import { computed } from 'vue'
import { Compass, House, Images, Users } from 'lucide-vue-next'
import TabBar from '@ui/TabBar.vue'
import { homePath, navigate, store } from '../store.js'
import { transferSummary } from '../transferSummary.js'
import { t as tr } from '@ui/i18n.js'

// The phone's floating tab bar (iOS 26), and the pill above it while something is uploading.
const emit = defineEmits(['transfers'])
const summary = transferSummary()

const tabs = computed(() => [
  { id: 'home', label: tr('Home', 'Inicio'), icon: House },
  { id: 'shared', label: tr('Shared', 'Compartido'), icon: Users },
  { id: 'gallery', label: tr('Photos', 'Galería'), icon: Images },
  { id: 'browse', label: tr('Browse', 'Explorar'), icon: Compass },
])

const active = computed(() => {
  if (store.panel === 'browse') return 'browse'
  if (store.path === 'shared' || store.path.startsWith('shared/')) return 'shared'
  return 'home'
})

function pick(id) {
  if (id === 'browse') store.panel = 'browse'
  else if (id === 'gallery') window.location.href = '/photos/'
  else if (id === 'shared') navigate('external', 'shared')
  else navigate('external', homePath.value)
}
</script>

<template>
  <TabBar :items="tabs" :active="active" @select="pick">
    <template #above>
      <Transition name="pill">
        <button v-if="summary.count" type="button" class="pill glass" @click="emit('transfers')">
          <svg class="ring" viewBox="0 0 20 20" aria-hidden="true">
            <circle cx="10" cy="10" r="8" class="track" />
            <circle cx="10" cy="10" r="8" class="fill" :style="{ strokeDashoffset: 50.3 * (1 - summary.progress) }" />
          </svg>
          {{ summary.label }}
        </button>
      </Transition>
    </template>
  </TabBar>
</template>

<style scoped>
.pill { display: flex; align-items: center; gap: 8px; height: 40px; padding: 0 16px 0 12px; border-radius: 999px; font-size: 14px; font-weight: 600; color: var(--label); }
.ring { width: 18px; height: 18px; transform: rotate(-90deg); }
.track { fill: none; stroke: var(--fill); stroke-width: 2.6; }
.fill { fill: none; stroke: var(--accent); stroke-width: 2.6; stroke-linecap: round; stroke-dasharray: 50.3; transition: stroke-dashoffset 0.4s; }
.pill-enter-active { transition: transform 0.4s var(--spring), opacity 0.2s; }
.pill-leave-active { transition: transform 0.25s, opacity 0.2s; }
.pill-enter-from, .pill-leave-to { transform: translateY(12px) scale(0.9); opacity: 0; }
</style>
