<script setup>
// One figure with its bar: how much of something is in use.
defineProps({
  label: { type: String, required: true },
  value: { type: String, default: '' },
  detail: { type: String, default: '' },
  percent: { type: Number, default: 0 },
  tint: { type: String, default: '' },
})
</script>

<template>
  <div class="meter-row">
    <div class="meter-top">
      <span class="meter-label">{{ label }}</span>
      <span class="meter-value">{{ value }}</span>
    </div>
    <span class="bar" role="meter" :aria-label="label" :aria-valuenow="Math.round(percent)" aria-valuemin="0" aria-valuemax="100">
      <i :style="{ width: `${Math.min(100, Math.max(0, percent))}%`, background: `var(--${tint || (percent >= 90 ? 'red' : 'blue')})` }" />
    </span>
    <span v-if="detail || $slots.default" class="footnote secondary"><slot>{{ detail }}</slot></span>
  </div>
</template>

<style scoped>
.meter-row { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
.meter-top { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
.meter-label { overflow-wrap: anywhere; min-width: 0; }
.meter-value { flex-shrink: 0; color: var(--label-2); font-variant-numeric: tabular-nums; }
.bar { height: 6px; border-radius: 999px; background: var(--fill-3); overflow: hidden; }
.bar i { display: block; height: 100%; border-radius: inherit; transition: width 0.5s var(--ease); }
</style>
