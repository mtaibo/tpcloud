<script setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@ui/Icon.vue'
import { t } from '@ui/i18n.js'

// One of the account's screens: the way back, then its title.
defineProps({
  title: { type: String, required: true },
  subtitle: { type: String, default: '' },
})

const route = useRoute()
const router = useRouter()
const parent = computed(() => route.meta.parent || '/')
const parentName = computed(() => ({ '/sessions': t('Devices', 'Dispositivos'), '/server': t('Server', 'Servidor') }[parent.value] || t('Account', 'Cuenta')))

function back() {
  if (window.history.state?.back === parent.value) router.back()
  else router.push(parent.value)
}
</script>

<template>
  <div class="page">
    <nav class="top">
      <button type="button" @click="back"><Icon name="chevron-left" :size="18" :weight="2.2" />{{ parentName }}</button>
      <slot name="toolbar" />
    </nav>
    <header class="page-header">
      <slot name="header">
        <h1 class="large-title">{{ title }}</h1>
        <p v-if="subtitle" class="secondary">{{ subtitle }}</p>
      </slot>
    </header>
    <slot />
  </div>
</template>

<style scoped>
.top { display: flex; align-items: center; justify-content: space-between; min-height: 40px; margin: 0 0 10px -10px; }
.top > button:first-child { display: flex; align-items: center; gap: 4px; height: 38px; padding: 0 14px 0 8px; border-radius: 999px; font-size: 15px; font-weight: 500; color: var(--label-2); }
.top > button:first-child:hover { background: var(--fill-3); color: var(--label); }
</style>
