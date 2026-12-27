<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '@ui/Icon.vue'
import { api } from '@ui/api.js'
import { t } from '@ui/i18n.js'
import { modeName, stateName, stateTint, uses } from '@ui/machines.js'

// The dashboard's look at the computers: which are on and in which mode. Stays away if Machines
// doesn't answer.
const machines = ref([])

async function load() {
  if (document.hidden) return
  try {
    machines.value = await api('/machines/api/machines')
  } catch {
    machines.value = []
  }
}
const doing = m => modeName(m) || uses(m)[0]?.text || ''

let timer = null
onMounted(() => {
  load()
  timer = setInterval(load, 10000)
  document.addEventListener('visibilitychange', load)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', load)
})
</script>

<template>
  <section v-if="machines.length" class="machines-card">
    <a v-for="m in machines" :key="m.id" :href="`/machines/${encodeURIComponent(m.id)}`" class="cell">
      <span class="cell-icon"><Icon :name="m.host ? 'server' : m.report?.kind === 'laptop' ? 'laptop' : 'desktop'" :size="20" :weight="2" /></span>
      <span class="cell-text">
        <span class="subheadline name">{{ m.name }}</span>
        <span class="footnote secondary state"><i :style="{ background: `var(--${stateTint(m)})` }" />{{ [stateName(m), doing(m)].filter(Boolean).join(' · ') }}</span>
      </span>
    </a>
  </section>
</template>

<style scoped>
.machines-card {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
  padding: 14px;
  border-radius: var(--radius-card);
  background: var(--cell);
}
.cell { display: flex; align-items: center; gap: 12px; padding: 12px 14px; border-radius: 18px; background: var(--fill-4); min-width: 0; }
.cell:hover { background: var(--fill-3); }
.cell-icon { color: var(--label-2); flex-shrink: 0; }
.cell-text { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.name { font-weight: 600; overflow-wrap: anywhere; }
.state { display: flex; align-items: center; gap: 6px; }
.state i { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
</style>
