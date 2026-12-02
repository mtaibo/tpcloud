<script setup>
import { computed } from 'vue'

// A tiny bar chart of the last weeks (commits per week), oldest left.
const props = defineProps({
  values: { type: Array, default: () => [] },
  tint: { type: String, default: 'purple' },
})
const max = computed(() => Math.max(1, ...props.values))
</script>

<template>
  <svg class="spark" :viewBox="`0 0 ${values.length * 6} 24`" preserveAspectRatio="none" aria-hidden="true">
    <rect v-for="(v, i) in values" :key="i" :x="i * 6 + 1" :y="24 - Math.max(2, (v / max) * 22)" width="4"
      :height="Math.max(2, (v / max) * 22)" rx="1.5" :fill="v ? `var(--${tint})` : 'var(--fill-2)'" :opacity="v ? 0.35 + 0.65 * (i / values.length) : 1" />
  </svg>
</template>

<style scoped>
.spark { width: 100%; height: 24px; display: block; }
</style>
