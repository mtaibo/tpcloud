<script setup>
import { computed, ref } from 'vue'
import { t } from './i18n.js'
import { skyAt } from './sky.js'

// A blind as the window it covers, 100 = open. Dragging it doesn't move the slats, which are where the
// blind really is: it marks where they'll go (`target`), and they follow once it's let go.
const props = defineProps({
  position: { type: Number, default: 0 },
  target: { type: Number, default: null },
  label: { type: String, default: '' },
  disabled: { type: Boolean, default: false },
})
const emit = defineEmits(['set'])

const sky = skyAt()
const pane = { background: `linear-gradient(${sky.top}, ${sky.middle} 60%, ${sky.horizon})` }
const held = ref(null)
const goal = computed(() => held.value ?? props.target)
const marked = computed(() => goal.value !== null && Math.abs(goal.value - props.position) > 0.6)

function at(e) {
  const box = e.currentTarget.getBoundingClientRect()
  return Math.max(0, Math.min(100, (1 - (e.clientY - box.top) / box.height) * 100))
}
function down(e) {
  if (props.disabled) return
  e.currentTarget.setPointerCapture(e.pointerId)
  held.value = at(e)
}
function move(e) {
  if (held.value !== null) held.value = at(e)
}
function up(e) {
  if (held.value === null) return
  held.value = null
  emit('set', Math.round(at(e)))
}
function key(e) {
  const step = { ArrowUp: 10, ArrowDown: -10, Home: 100, End: -100 }[e.key]
  if (!step || props.disabled) return
  e.preventDefault()
  emit('set', Math.round(Math.max(0, Math.min(100, (props.target ?? props.position) + step))))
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
    @pointermove="move"
    @pointerup="up"
    @pointercancel="held = null"
    @keydown="key"
  >
    <div v-if="marked && goal < position" class="slats to-come" :style="{ transform: `translateY(${-goal}%)` }" />
    <div class="slats" :class="{ up: position > 99.9 }" :style="{ transform: `translateY(${-position}%)` }" />
    <div class="target" :class="{ marked }" :style="{ transform: `translateY(${-(goal ?? position)}%)` }" />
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
  inset: 0;
  will-change: transform;
  background: repeating-linear-gradient(light-dark(#dedbd5, #8e8e95) 0 9px, light-dark(#c9c5be, #77777e) 9px 10.5px, light-dark(#aaa69e, #58585f) 10.5px 12px);
  box-shadow: inset 0 -6px 0 light-dark(#98948c, #4c4c52), 0 4px 9px rgba(0, 0, 0, 0.3);
}
.slats.up { box-shadow: none; }
.slats.to-come { opacity: 0.38; box-shadow: none; }
/* As tall as the window, so its percentages are the blind's; the line is its bottom edge. */
.target { position: absolute; inset: 0 12%; opacity: 0; transition: opacity 0.25s; pointer-events: none; }
.target::after { content: ""; position: absolute; inset: auto 0 -2px; height: 4px; border-radius: 2px; background: var(--accent); }
.target.marked { opacity: 1; }
</style>
