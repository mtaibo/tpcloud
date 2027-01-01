<script setup>
import { computed } from 'vue'
import { t } from './i18n.js'
import { skyAt } from './sky.js'

// A blind as the window it covers, 100 = open: the slats come down as far as it's closed, and it's
// dragged up and down. `target` is where it's been sent, while it still moves.
const props = defineProps({
  position: { type: Number, default: 0 },
  target: { type: Number, default: null },
  label: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['drag-start', 'drag-move', 'drag-end'])

const sky = skyAt()
const pane = { background: `linear-gradient(${sky.top}, ${sky.middle} 60%, ${sky.horizon})` }
const moving = computed(() => props.target !== null && Math.abs(props.target - props.position) > 1)

function at(e) {
  const box = e.currentTarget.getBoundingClientRect()
  return Math.max(0, Math.min(100, Math.round((1 - (e.clientY - box.top) / box.height) * 100)))
}
const held = e => e.currentTarget.hasPointerCapture(e.pointerId)
function down(e) {
  if (props.disabled) return
  e.currentTarget.setPointerCapture(e.pointerId)
  emit('drag-start', at(e))
}
function key(e) {
  const step = { ArrowUp: 10, ArrowDown: -10, Home: 100, End: -100 }[e.key]
  if (!step || props.disabled) return
  e.preventDefault()
  emit('drag-end', Math.max(0, Math.min(100, (props.target ?? props.position) + step)))
}
</script>

<template>
  <div
    class="window"
    :class="{ disabled }"
    :style="pane"
    role="slider"
    :tabindex="disabled ? -1 : 0"
    :aria-label="label || t('Blind', 'Persiana')"
    :aria-valuenow="Math.round(position)"
    aria-valuemin="0"
    aria-valuemax="100"
    aria-orientation="vertical"
    :aria-disabled="disabled"
    @pointerdown="down"
    @pointermove="held($event) && emit('drag-move', at($event))"
    @pointerup="held($event) && emit('drag-end', at($event))"
    @pointercancel="held($event) && emit('drag-end', at($event))"
    @keydown="key"
  >
    <div class="slats" :style="{ height: `${100 - position}%` }" />
    <div v-if="moving" class="target" :style="{ top: `${100 - target}%` }" />
  </div>
</template>

<style scoped>
.window {
  --frame: light-dark(#e4e2de, #3f3f45);
  position: relative;
  height: 200px;
  overflow: hidden;
  border: 5px solid var(--frame);
  border-radius: 12px;
  touch-action: none;
  cursor: ns-resize;
}
.window::before { content: ""; position: absolute; inset: 0 auto 0 calc(50% - 2px); width: 4px; background: var(--frame); }
.window.disabled { cursor: default; }
.slats {
  position: absolute;
  inset: 0 0 auto;
  background: repeating-linear-gradient(light-dark(#dedbd5, #8e8e95) 0 9px, light-dark(#c9c5be, #77777e) 9px 10.5px, light-dark(#aaa69e, #58585f) 10.5px 12px);
  box-shadow: inset 0 -6px 0 light-dark(#98948c, #4c4c52), 0 4px 9px rgba(0, 0, 0, 0.3);
}
.slats[style*="height: 0%"] { box-shadow: none; }
.target { position: absolute; left: 12%; right: 12%; height: 4px; margin-top: -2px; border-radius: 2px; background: var(--accent); }
</style>
