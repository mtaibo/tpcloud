<script setup>
import { computed } from 'vue'
import { t } from '@ui/i18n.js'

// A room as its lamps: framed like the windows beside it, each part of it lit by the lamp that hangs
// there. Touching a lamp turns it on or off.
const props = defineProps({
  name: { type: String, required: true },
  lamps: { type: Array, required: true }, // [{ id, name, on, usable, online }]
})
const emit = defineEmits(['set'])
const label = l => (props.lamps.length > 1 ? `${props.name}, ${l.name}` : props.name)
const says = computed(() => l => (!l.online ? t('offline', 'sin conexión') : l.on ? t('on', 'encendida') : t('off', 'apagada')))
</script>

<template>
  <div class="walls" role="group" :aria-label="t(`Lights, ${name}`, `Luces, ${name}`)">
    <button v-for="l in lamps" :key="l.id" type="button" :class="{ on: l.on, away: !l.online }" :aria-pressed="l.on" :aria-label="label(l)" :title="`${label(l)}: ${says(l)}`" :disabled="!l.usable" @click="emit('set', l, !l.on)">
      <i class="light" /><i class="cord" /><i class="shade" /><i class="bulb" />
      <span v-if="lamps.length > 1">{{ l.name }}</span>
    </button>
  </div>
</template>

<style scoped>
.walls { --frame: light-dark(#e4e2de, #3f3f45); display: flex; gap: 4px; overflow: hidden; border: 5px solid var(--frame); border-radius: 12px; background: var(--frame); }
button { position: relative; flex: 1; min-width: 0; overflow: hidden; background: light-dark(#d3d0cc, #232329); transition: background-color 0.35s; }
button:first-child { border-radius: 7px 0 0 7px; }
button:last-child { border-radius: 0 7px 7px 0; }
button:only-child { border-radius: 7px; }
button:focus-visible { outline-offset: -3px; }
button:hover:not(:disabled) { background: light-dark(#dcd9d5, #2b2b32); }
button.on, button.on:hover:not(:disabled) { background: light-dark(#e9c98f, #7d5a34); }
button:disabled { cursor: default; }
button.away { opacity: 0.55; }
i { position: absolute; left: 50%; }
.cord { top: 0; width: 2px; height: 24%; margin-left: -1px; background: light-dark(#98948c, #5d5d66); }
.shade { top: 24%; width: 30px; height: 15px; margin-left: -15px; border-radius: 15px 15px 3px 3px; background: light-dark(#fbfaf7, #8e8e95); }
.bulb { top: calc(24% + 13px); width: 12px; height: 6px; margin-left: -6px; border-radius: 0 0 6px 6px; background: light-dark(#aaa69e, #4c4c54); transition: background-color 0.25s; }
.on .bulb { background: #fff6dc; }
/* What the lamp gives: wider the further down. */
.light { inset: 0; opacity: 0; background: radial-gradient(ellipse 80% 78% at 50% calc(24% + 20px), #ffedbd 0, rgba(255, 214, 138, 0.72) 30%, rgba(255, 190, 105, 0.26) 66%, transparent); transition: opacity 0.35s; }
.on .light { opacity: 1; }
span { position: absolute; inset: auto 2px 6px; font-size: 12px; font-weight: 500; line-height: 1.2; text-align: center; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: light-dark(#2e2c31, #c3c3ca); }
.on span { color: #33220c; }
</style>
